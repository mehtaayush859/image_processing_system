"""Small network helpers shared by settings, the LLM adapter and the CLI."""

from __future__ import annotations

import ipaddress
import ssl
import urllib.request


def is_loopback(host: str) -> bool:
    """True for ``localhost`` and loopback IP literals; plaintext is only allowed to these."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect could carry a request (a prompt, an API key) to another host: refuse it."""

    def redirect_request(  # noqa: PLR0913, PLR0917  (urllib's signature)
        self,
        req: urllib.request.Request,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> None:
        return None


def build_opener(tls: ssl.SSLContext | None = None) -> urllib.request.OpenerDirector:
    """No proxies from the environment, no redirects. TLS is verified: with ``tls`` (e.g. a
    private CA) or else the system's default trust store."""
    handlers: list[urllib.request.BaseHandler] = [
        urllib.request.ProxyHandler({}),
        _RefuseRedirects(),
    ]
    if tls is not None:
        handlers.append(urllib.request.HTTPSHandler(context=tls))
    return urllib.request.build_opener(*handlers)
