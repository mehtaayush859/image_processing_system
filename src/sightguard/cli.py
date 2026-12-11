"""SightGuard command-line client (replaces the original interactive client).

    sightguard transform in.jpg -o out.png --op rotate:90 --op grayscale --thumbnail 128x128
    sightguard keys create --scope transform --expires-days 90          # stateless: env record
    sightguard db migrate                                               # storage mode (admin)
    sightguard keys create --db --owner alice --scope assets:read --scope assets:write
    sightguard keys revoke 0123456789ab
    sightguard ask "when is the report due?"                            # RAG over REST (M6)
    sightguard ask                                                      # one question per line

The API key is read from SIGHTGUARD_API_KEY, never from arguments (which leak into shell history
and process listings). Database commands use SIGHTGUARD_ADMIN_DATABASE_URL: the admin role owns
the schema and is the only one allowed to create or revoke keys; the servers never get it.
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import grpc
import psycopg

from sightguard.api.grpc.server import ERROR_CODE_KEY
from sightguard.auth import Scope, generate_key
from sightguard.ids import is_ulid
from sightguard.netutil import build_opener, is_loopback
from sightguard.rag.answer import sanitize
from sightguard.storage.migrate import MigrationError, migrate
from sightguard.storage.repositories import (
    OWNER_NAME_RE,
    AuditEvent,
    AuditRepository,
    KeyRepository,
    OwnerRepository,
)
from sightguard.v1 import image_service_pb2 as pb
from sightguard.v1 import image_service_pb2_grpc as pb_grpc

DEFAULT_TARGET = "localhost:50052"
DEFAULT_URL = "http://127.0.0.1:8000"
ASK_TIMEOUT_SECONDS = 180  # the server bounds generation itself; this only stops a hung socket
MAX_REPLY_BYTES = 64 * 1024
ADMIN_URL_ENV = "SIGHTGUARD_ADMIN_DATABASE_URL"
_OP_HELP = "use flip:horizontal|vertical, rotate:DEG, grayscale or resize:WxH"
_FLIP_AXES = {"horizontal": pb.Flip.AXIS_HORIZONTAL, "vertical": pb.Flip.AXIS_VERTICAL}


def _size(text: str) -> tuple[int, int]:
    width, sep, height = text.partition("x")
    if not sep or not width.isdigit() or not height.isdigit():
        raise argparse.ArgumentTypeError(f"expected WIDTHxHEIGHT, got {text!r}")
    return int(width), int(height)


def parse_op(text: str) -> pb.Op:
    """flip:horizontal|vertical, rotate:DEGREES_CW, grayscale, resize:WxH."""
    name, _, arg = text.partition(":")
    match name:
        case "flip" if arg in _FLIP_AXES:
            return pb.Op(flip=pb.Flip(axis=_FLIP_AXES[arg]))
        case "rotate" if arg.lstrip("-").isdigit():
            return pb.Op(rotate=pb.Rotate(degrees_cw=int(arg)))
        case "grayscale" if not arg:
            return pb.Op(grayscale=pb.Grayscale())
        case "resize":
            width, height = _size(arg)
            return pb.Op(resize=pb.Resize(width=width, height=height))
        case _:
            raise argparse.ArgumentTypeError(f"invalid op {text!r}; {_OP_HELP}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sightguard")
    sub = parser.add_subparsers(dest="command", required=True)

    tr = sub.add_parser("transform", help="transform an image via the gRPC API")
    tr.add_argument("input", type=Path)
    tr.add_argument("-o", "--output", type=Path, required=True)
    tr.add_argument("--op", type=parse_op, action="append", default=[], dest="ops")
    tr.add_argument("--thumbnail", type=_size, metavar="WxH", help="also write OUTPUT.thumb.png")
    tr.add_argument("--target", default=os.environ.get("SIGHTGUARD_TARGET", DEFAULT_TARGET))
    tr.add_argument("--ca-cert", type=Path, help="use TLS, trusting this CA certificate (PEM)")
    tr.add_argument("--force", action="store_true", help="overwrite existing output files")

    keys = sub.add_parser("keys", help="manage API keys").add_subparsers(
        dest="action", required=True
    )
    create = keys.add_parser("create", help="create a key (env record, or stored with --db)")
    create.add_argument("--scope", type=Scope, action="append", default=[], dest="scopes")
    create.add_argument("--expires-days", type=int)
    create.add_argument(
        "--db", action="store_true", help=f"store it in Postgres (${ADMIN_URL_ENV})"
    )
    create.add_argument("--owner", help="owner (tenant) name, created on first use; needs --db")
    revoke = keys.add_parser("revoke", help="revoke a stored key; takes effect immediately")
    revoke.add_argument("key_id", help="the 12 hex characters after 'sg_'")

    ask = sub.add_parser("ask", help="ask about your images via the REST API (scope 'ask')")
    ask.add_argument("question", nargs="?", help="omit to ask several, one per line")
    ask.add_argument("--url", default=os.environ.get("SIGHTGUARD_URL", DEFAULT_URL))
    ask.add_argument("--ca-cert", type=Path, help="trust this CA certificate (PEM) for https")

    db = sub.add_parser("db", help="database administration").add_subparsers(
        dest="action", required=True
    )
    db.add_parser("migrate", help="apply pending schema migrations")
    return parser


def rpc_error_code(err: grpc.RpcError) -> str:
    """SightGuard's error code from trailing metadata, else the gRPC status name."""
    if not isinstance(err, grpc.Call):
        return "unknown"
    for key, value in err.trailing_metadata() or ():
        if key == ERROR_CODE_KEY and isinstance(value, str):
            return value
    return err.code().name.lower()


def describe_rpc_error(err: grpc.RpcError) -> str:
    details = err.details() if isinstance(err, grpc.Call) else None
    return f"{rpc_error_code(err)}: {details or 'request failed'}"


def _fail(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 1


def _transform(args: argparse.Namespace) -> int:
    key = os.environ.get("SIGHTGUARD_API_KEY")
    if not key:
        return _fail("set SIGHTGUARD_API_KEY")
    output: Path = args.output
    thumb_path = output.with_suffix(".thumb.png")
    targets = [output, thumb_path] if args.thumbnail else [output]
    if not args.force and (existing := [p for p in targets if p.exists()]):
        return _fail(f"{existing[0]} exists; use --force to overwrite")

    try:
        image = args.input.read_bytes()
    except OSError as err:
        return _fail(f"cannot read {args.input}: {err.strerror}")
    request = pb.TransformRequest(image=image, ops=args.ops)
    if args.thumbnail:
        request.thumbnail.CopyFrom(
            pb.Thumbnail(max_width=args.thumbnail[0], max_height=args.thumbnail[1])
        )
    if args.ca_cert:
        creds = grpc.ssl_channel_credentials(root_certificates=args.ca_cert.read_bytes())
        channel = grpc.secure_channel(args.target, creds)
    else:
        channel = grpc.insecure_channel(args.target)
    with channel:
        try:
            resp = pb_grpc.ImageServiceStub(channel).Transform(
                request, metadata=(("authorization", f"Bearer {key}"),), timeout=60
            )
        except grpc.RpcError as err:
            return _fail(describe_rpc_error(err))

    output.write_bytes(resp.image)
    print(f"wrote {output} ({resp.width}x{resp.height})")
    if args.thumbnail:
        thumb_path.write_bytes(resp.thumbnail)
        print(f"wrote {thumb_path}")
    return 0


class _CliError(Exception):
    """A message for the user; printed without a traceback."""


def _api_base(url: str) -> str:
    """The API's base URL. Plain http only to loopback: the API key would travel in clear."""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise _CliError(f"--url must be an http(s) URL, got {url!r}")
    if parts.scheme == "http" and not is_loopback(parts.hostname):
        raise _CliError("--url must use https unless the host is loopback")
    return url.rstrip("/")


def _post_json(
    opener: urllib.request.OpenerDirector, url: str, key: str, body: dict[str, str]
) -> dict[str, object]:
    """POST JSON with the API key; the reply, or ``_CliError`` with the server's error code."""
    request = urllib.request.Request(  # noqa: S310  (scheme checked in _api_base)
        url,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener.open(request, timeout=ASK_TIMEOUT_SECONDS) as response:
            raw: bytes = response.read(MAX_REPLY_BYTES)
    except urllib.error.HTTPError as err:
        with err:
            raw = err.read(MAX_REPLY_BYTES)
        raise _CliError(_error_text(raw, err.code)) from err
    except (OSError, ValueError) as err:  # refused, timed out, TLS failure, bad URL
        raise _CliError(f"cannot reach {url}: {err}") from err
    try:
        reply = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise _CliError("the server sent a malformed reply") from err
    if not isinstance(reply, dict):
        raise _CliError("the server sent a malformed reply")
    return reply


def _error_text(raw: bytes, status: int) -> str:
    try:
        error = json.loads(raw)["error"]
        return sanitize(f"{error['code']}: {error['message']}")
    except UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError:
        return f"HTTP {status}"


def _print_answer(reply: dict[str, object]) -> None:
    """Plain text only. The server already sanitised the answer; this repeats it, so a
    compromised or impersonated server still cannot drive the terminal (SR-24)."""
    answer = reply.get("answer")
    citations = reply.get("citations")
    print(sanitize(answer) if isinstance(answer, str) else "(no answer)")
    if isinstance(citations, list):
        valid = [c for c in citations if isinstance(c, str) and is_ulid(c)]
        if valid:
            print("Sources: " + ", ".join(valid))


def _ask(args: argparse.Namespace) -> int:
    key = os.environ.get("SIGHTGUARD_API_KEY")
    if not key:
        return _fail("set SIGHTGUARD_API_KEY (a key with the 'ask' scope)")
    url = _api_base(args.url) + "/v1/ask"
    tls = ssl.create_default_context(cafile=str(args.ca_cert)) if args.ca_cert else None
    opener = build_opener(tls)
    if args.question is not None:
        _print_answer(_post_json(opener, url, key, {"question": args.question}))
        return 0
    while True:  # each question is answered on its own: no conversation memory
        try:
            question = input("ask> ").strip()
        except EOFError:
            return 0
        if not question:
            return 0
        try:
            _print_answer(_post_json(opener, url, key, {"question": question}))
        except _CliError as err:
            print(f"error: {err}", file=sys.stderr)


def _admin_connect() -> psycopg.Connection:
    """Connect with the admin URL (migrations and key administration, never the servers)."""
    url = os.environ.get(ADMIN_URL_ENV)
    if not url:
        raise _CliError(f"set {ADMIN_URL_ENV}")
    try:
        return psycopg.connect(url)
    except psycopg.OperationalError as err:
        raise _CliError("cannot connect to the database") from err


def _keys_create(args: argparse.Namespace) -> int:
    pepper = os.environ.get("SIGHTGUARD_API_KEY_PEPPER")
    if not pepper:
        return _fail("set SIGHTGUARD_API_KEY_PEPPER (the same value the server uses)")
    if args.db != bool(args.owner):
        return _fail("--db and --owner go together")
    expires = datetime.now(UTC) + timedelta(days=args.expires_days) if args.expires_days else None
    if not args.db:
        key, record = generate_key(pepper, args.scopes, expires)
        print(json.dumps({"key": key, "record": record.model_dump(mode="json")}, indent=2))
        return 0
    if not OWNER_NAME_RE.fullmatch(args.owner):
        return _fail("owner names are 1-64 chars of a-z, 0-9, '_', '.', '-'")
    with _admin_connect() as conn:
        owner_id = OwnerRepository(conn).ensure(args.owner)
        key, record = generate_key(pepper, args.scopes, expires, owner_id)
        KeyRepository(conn).insert(record)
        AuditRepository(conn).insert(
            AuditEvent("key.issue", "ok", "cli", key_id=record.id, owner_id=owner_id)
        )
    print(
        json.dumps(
            {
                "key": key,
                "key_id": record.id,
                "owner": args.owner,
                "owner_id": owner_id,
                "scopes": sorted(record.scopes),
                "expires_at": expires.isoformat() if expires else None,
            },
            indent=2,
        )
    )
    return 0


def _keys_revoke(args: argparse.Namespace) -> int:
    with _admin_connect() as conn:
        owner_id = KeyRepository(conn).revoke(args.key_id)
        if owner_id is None:
            return _fail(f"no active key {args.key_id!r}")
        AuditRepository(conn).insert(
            AuditEvent("key.revoke", "ok", "cli", key_id=args.key_id, owner_id=owner_id)
        )
    print(f"revoked {args.key_id}")
    return 0


def _db_migrate() -> int:
    with _admin_connect() as conn:
        try:
            applied = migrate(conn)
        except MigrationError as err:
            return _fail(str(err))
    print(f"applied {applied}" if applied else "database is up to date")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        match (args.command, getattr(args, "action", None)):
            case ("transform", _):
                return _transform(args)
            case ("ask", _):
                return _ask(args)
            case ("keys", "create"):
                return _keys_create(args)
            case ("keys", "revoke"):
                return _keys_revoke(args)
            case _:
                return _db_migrate()
    except _CliError as err:
        return _fail(str(err))
