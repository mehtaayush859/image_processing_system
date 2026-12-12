"""Spans at SightGuard's own boundaries, on the OpenTelemetry API.

Without the ``otel`` extra or an endpoint, the API is a no-op: every call here costs almost
nothing and records nothing. ``configure_tracing`` installs the SDK when both are present.

Rules that keep traces free of user content (SR-40):

* attributes are IDs, hashes, counts, codes and durations; never text from images or users,
* spans never record exception messages: ``mark_error`` sets a status of one error code, and an
  exception escaping a span adds only its code and class name (OpenTelemetry's own handling
  would copy ``str(exc)`` into the status),
* only W3C ``traceparent``/``tracestate`` are read or written (no baggage, which is free text),
* an incoming context is a link unless explicitly trusted (``TelemetrySettings``).
"""

from __future__ import annotations

import re
import threading
import weakref
from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from typing import Final

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import Link, Span, SpanKind, Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from opentelemetry.util.types import AttributeValue

from sightguard import __version__
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.telemetry.settings import TelemetrySettings
from sightguard.telemetry.stages import Stage

TRACER: Final = trace.get_tracer("sightguard", __version__)  # resolves once a provider is set
TRACEPARENT_RE: Final = re.compile(r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}")
ERROR_CODE_ATTRIBUTE: Final = "sightguard.error_code"
ERROR_TYPE_ATTRIBUTE: Final = "error.type"
_PROPAGATOR: Final = TraceContextTextMapPropagator()
_MARKED: Final[weakref.WeakSet[Span]] = weakref.WeakSet()  # spans that already have an error code
_MARKED_LOCK: Final = threading.Lock()

type Attributes = Mapping[str, AttributeValue]


class TelemetryConfigError(RuntimeError):
    """Export was asked for but cannot be set up (e.g. the ``otel`` extra is missing)."""


def configure_tracing(settings: TelemetrySettings, service: str) -> bool:
    """Export spans of this process (named ``service``) if an endpoint is set. True if on."""
    if settings.otlp_endpoint is None:
        return False
    try:
        from sightguard.telemetry.export import install  # noqa: PLC0415  # optional extra
    except ImportError as err:
        raise TelemetryConfigError(
            "SIGHTGUARD_TELEMETRY__OTLP_ENDPOINT is set but the 'otel' extra is not installed "
            "(uv sync --extra otel)"
        ) from err
    install(settings, service, __version__)
    return True


@contextmanager
def _started(
    name: str,
    *,
    context: Context | None = None,
    kind: SpanKind = SpanKind.INTERNAL,
    links: Sequence[Link] = (),
    attributes: Attributes | None = None,
) -> Iterator[Span]:
    with TRACER.start_as_current_span(
        name,
        context=context,
        kind=kind,
        links=links,
        attributes=attributes,
        record_exception=False,
        set_status_on_exception=False,
    ) as current:
        try:
            yield current
        except Exception as exc:  # re-raised: only observed here
            _escaped(current, exc)
            raise


def span(
    name: str,
    attributes: Attributes | None = None,
    *,
    kind: SpanKind = SpanKind.INTERNAL,
    links: Sequence[Link] = (),
) -> AbstractContextManager[Span]:
    """A child span of the current one; usable as ``with span(...) as s:``."""
    return _started(name, kind=kind, links=links, attributes=attributes)


def mark_error(target: Span, code: str) -> None:
    """Fail ``target`` with a bounded error code, never an exception message.

    The first code wins (as the SDK keeps the first error status): a later exception that
    escapes the span does not replace the more specific code set here.
    """
    target.set_attribute(ERROR_CODE_ATTRIBUTE, code)
    target.set_status(Status(StatusCode.ERROR, code))
    if target.is_recording():
        with _MARKED_LOCK:
            _MARKED.add(target)


def _escaped(target: Span, exc: Exception) -> None:
    """Record an exception leaving ``target`` as its class name and error code."""
    target.set_attribute(ERROR_TYPE_ATTRIBUTE, type(exc).__qualname__)
    with _MARKED_LOCK:
        marked = target in _MARKED
    if not marked:
        code = exc.code if isinstance(exc, SightGuardError) else ErrorCode.INTERNAL
        mark_error(target, code.value)


def _remote_context(carrier: Mapping[str, str]) -> Context:
    return _PROPAGATOR.extract({k: v for k, v in carrier.items() if k in _PROPAGATOR.fields})


@contextmanager
def server_span(
    name: str, carrier: Mapping[str, str], *, trust_incoming: bool, attributes: Attributes
) -> Iterator[Span]:
    """The span for one incoming request. ``carrier`` holds lower-case header names.

    An untrusted ``traceparent`` starts a new trace with a link to the caller's span, so the
    trace can still be found from the client side but the client controls nothing on ours.
    """
    remote = _remote_context(carrier)
    caller = trace.get_current_span(remote).get_span_context()
    links: Sequence[Link] = ()
    if trust_incoming:
        parent = remote
    else:
        parent = Context()
        links = (Link(caller),) if caller.is_valid else ()
    with _started(
        name, context=parent, kind=SpanKind.SERVER, links=links, attributes=attributes
    ) as current:
        yield current


def inject_headers() -> dict[str, str]:
    """W3C trace headers for an outgoing request from the current span (empty when off)."""
    headers: dict[str, str] = {}
    _PROPAGATOR.inject(headers)
    return headers


def current_traceparent() -> str | None:
    """The current span as a ``traceparent`` value, to store with a queued job."""
    value = inject_headers().get("traceparent")
    return value if value is not None and TRACEPARENT_RE.fullmatch(value) else None


def links_to(traceparent: str | None) -> Sequence[Link]:
    """A link to a stored span (asynchronous hop: the upload request ended long ago)."""
    if traceparent is None or not TRACEPARENT_RE.fullmatch(traceparent):
        return ()
    stored = trace.get_current_span(_remote_context({"traceparent": traceparent}))
    context = stored.get_span_context()
    return (Link(context),) if context.is_valid else ()


def replay_stages(stages: Sequence[Stage]) -> None:
    """Emit ``stages`` (timed in the sandbox child) as children of the current span.

    A stage that lies inside an earlier-starting one becomes its child, so "scan" contains its
    OCR views in the trace view.
    """
    created: list[tuple[Stage, Span]] = []
    enclosing: list[tuple[Stage, Span]] = []  # stack of stages that may contain the next one
    for stage in sorted(stages, key=lambda s: (s.start_ns, -s.end_ns)):
        while enclosing and enclosing[-1][0].end_ns < stage.end_ns:
            enclosing.pop()
        parent = trace.set_span_in_context(enclosing[-1][1]) if enclosing else None
        child = TRACER.start_span(f"ingest.{stage.name}", context=parent, start_time=stage.start_ns)
        created.append((stage, child))
        enclosing.append((stage, child))
    for stage, child in created:
        child.end(end_time=stage.end_ns)
