"""SightGuard command-line client (replaces the original interactive client).

    sightguard transform in.jpg -o out.png --op rotate:90 --op grayscale --thumbnail 128x128
    sightguard keys create --scope transform --expires-days 90          # stateless: env record
    sightguard db migrate                                               # storage mode (admin)
    sightguard keys create --db --owner alice --scope assets:read --scope assets:write
    sightguard keys revoke 0123456789ab
    sightguard ask "when is the report due?"                            # RAG over REST (M6)
    sightguard ask                                                      # one question per line
    sightguard agent "thumbnail my whiteboard" --output-dir out/        # tool-calling agent (M7)
    sightguard access list | invite EMAIL [--no-email] | revoke EMAIL   # invite-only sign-up
    sightguard users list | disable EMAIL | enable EMAIL | delete EMAIL --yes
    sightguard assets remove ASSET_ID                                   # moderation takedown
    sightguard assets rescan ASSET_ID | --quarantined                   # re-check quarantines
    sightguard reviews list                                             # owners' review requests

The API key is read from SIGHTGUARD_API_KEY, never from arguments (which leak into shell history
and process listings). Database commands use SIGHTGUARD_ADMIN_DATABASE_URL: the admin role owns
the schema and is the only one allowed to create or revoke keys; the servers never get it.
The operator commands (access, users, assets, reviews) use it too; those that delete images also
need SIGHTGUARD_BLOB_DIR, and ``access invite`` emails the invitee with the API's mail settings.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import grpc
import psycopg

from sightguard import admin
from sightguard.accounts import messages
from sightguard.accounts.mail import SmtpMailer
from sightguard.accounts.settings import NotifySettings
from sightguard.agent.cli import AgentCliError, build_agent
from sightguard.agent.cli import run as run_agent
from sightguard.api.grpc.server import ERROR_CODE_KEY
from sightguard.auth import Scope, generate_key
from sightguard.client import DEFAULT_URL, ApiClient, ApiError
from sightguard.errors import SightGuardError
from sightguard.ids import is_ulid
from sightguard.rag.answer import sanitize
from sightguard.storage.blobs import AssetBlobs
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
ASK_TIMEOUT_SECONDS = 180  # the server bounds generation itself; this only stops a hung socket
ADMIN_URL_ENV = "SIGHTGUARD_ADMIN_DATABASE_URL"
BLOB_DIR_ENV = "SIGHTGUARD_BLOB_DIR"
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

    agent = sub.add_parser("agent", help="let a model use SightGuard tools for a task")
    agent.add_argument("task", nargs="?", help="omit to give several, one per line")
    agent.add_argument("--url", default=os.environ.get("SIGHTGUARD_URL", DEFAULT_URL))
    agent.add_argument("--ca-cert", type=Path, help="trust this CA certificate (PEM) for https")
    agent.add_argument(
        "--output-dir", type=Path, help="where image tools save PNGs; without it they are off"
    )
    agent.add_argument("-v", "--verbose", action="store_true", help="log every tool call")

    db = sub.add_parser("db", help="database administration").add_subparsers(
        dest="action", required=True
    )
    db.add_parser("migrate", help="apply pending schema migrations")

    _operator_commands(sub)
    return parser


def _operator_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """The admin-role commands: access, users, assets and reviews."""
    access = sub.add_parser("access", help="invite-only sign-up (admin)").add_subparsers(
        dest="action", required=True
    )
    access.add_parser("list", help="open invites and pending access requests")
    inv = access.add_parser("invite", help="invite an address (approves its request) and email it")
    inv.add_argument("email")
    inv.add_argument("--no-email", action="store_true", help="record the invite only")
    access.add_parser("revoke", help="withdraw an unused invite or drop a request").add_argument(
        "email"
    )

    users = sub.add_parser("users", help="manage accounts (admin)").add_subparsers(
        dest="action", required=True
    )
    users.add_parser("list", help="every account, oldest first")
    users.add_parser("disable", help="block sign-in, end sessions, revoke keys").add_argument(
        "email"
    )
    users.add_parser("enable", help="allow a disabled account to sign in again").add_argument(
        "email"
    )
    delete = users.add_parser("delete", help="erase an account and all its images")
    delete.add_argument("email")
    delete.add_argument("--yes", action="store_true", help="confirm: this cannot be undone")

    assets = sub.add_parser("assets", help="moderation (admin)").add_subparsers(
        dest="action", required=True
    )
    assets.add_parser("remove", help="take one image down, whoever owns it").add_argument(
        "asset_id"
    )
    rescan = assets.add_parser("rescan", help="scan quarantined images again; release if clean")
    which = rescan.add_mutually_exclusive_group(required=True)
    which.add_argument("asset_id", nargs="?", help="one quarantined image")
    which.add_argument("--quarantined", action="store_true", help="every quarantined image")

    reviews = sub.add_parser("reviews", help="owners' quarantine review requests (admin)")
    reviews.add_subparsers(dest="action", required=True).add_parser(
        "list", help="open requests, oldest first"
    )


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


def _client(args: argparse.Namespace, scope: str) -> ApiClient:
    """An API client for ``--url`` with the key from the environment."""
    key = os.environ.get("SIGHTGUARD_API_KEY")
    if not key:
        raise _CliError(f"set SIGHTGUARD_API_KEY (a key with the {scope} scope)")
    try:
        return ApiClient(args.url, key, ca_cert=args.ca_cert, timeout=ASK_TIMEOUT_SECONDS)
    except ValueError as err:
        raise _CliError(str(err)) from err


def _ask(args: argparse.Namespace) -> int:
    client = _client(args, "'ask'")
    if args.question is not None:
        _print_answer(client.post_json("/v1/ask", {"question": args.question}))
        return 0
    while True:  # each question is answered on its own: no conversation memory
        try:
            question = input("ask> ").strip()
        except EOFError:
            return 0
        if not question:
            return 0
        try:
            _print_answer(client.post_json("/v1/ask", {"question": question}))
        except ApiError as err:
            print(f"error: {err}", file=sys.stderr)


def _agent(args: argparse.Namespace) -> int:
    key = os.environ.get("SIGHTGUARD_API_KEY")
    if not key:
        raise _CliError(
            "set SIGHTGUARD_API_KEY (the agent's own key, e.g. scopes search, assets:read)"
        )
    agent = build_agent(args.url, args.ca_cert, args.output_dir, key)
    return run_agent(agent, args.task, args.verbose)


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


def _blobs() -> AssetBlobs:
    """The blob store the API and worker share, for commands that delete images."""
    root = os.environ.get(BLOB_DIR_ENV)
    if not root:
        raise _CliError(f"set {BLOB_DIR_ENV} (the API's blob directory)")
    return AssetBlobs.local(Path(root))


def _when(moment: datetime | None) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M") if moment else "-"


def _access_list(_: argparse.Namespace) -> int:
    with _admin_connect() as conn:
        entries = admin.list_access(conn)
    if not entries:
        print("no open invites or pending requests")
    for entry in entries:
        print(f"{entry.kind:<10} {_when(entry.since)}  {entry.email}")
    return 0


def _notify_invitee(email: str) -> None:
    """Email the invite; the invite itself is already saved, so a failure is only a warning."""
    settings = NotifySettings()
    site, contact = settings.web.public_url, settings.web.contact_email
    if settings.mail.host is None or site is None:
        print("note: mail or web.public_url is not configured; tell them yourself", file=sys.stderr)
        return
    message = messages.invited(site, contact)
    try:
        SmtpMailer(settings.mail).send(email, message.subject, message.body)
    except SightGuardError:
        print(
            "warning: the invite is saved but the email failed; tell them yourself", file=sys.stderr
        )
        return
    print(f"emailed {email}")


def _access_invite(args: argparse.Namespace) -> int:
    with _admin_connect() as conn:
        result = admin.invite(conn, args.email)
    print(f"invited {result.email}" if result.created else f"{result.email} was already invited")
    if not args.no_email:
        _notify_invitee(result.email)
    return 0


def _access_revoke(args: argparse.Namespace) -> int:
    with _admin_connect() as conn:
        email = admin.revoke_access(conn, args.email)
    print(f"removed the invite or request for {email}")
    return 0


def _users_list(_: argparse.Namespace) -> int:
    with _admin_connect() as conn:
        users = admin.list_users(conn)
    if not users:
        print("no accounts")
    for user in users:
        state = f"disabled {_when(user.disabled_at)}" if user.disabled_at else "active"
        print(f"{_when(user.created_at)}  {state:<26} {user.email}")
    return 0


def _users_set_disabled(args: argparse.Namespace, *, disabled: bool) -> int:
    with _admin_connect() as conn:
        user = admin.set_disabled(conn, args.email, disabled=disabled)
    if disabled:
        print(f"disabled {user.email}: sessions ended, API keys revoked")
    else:
        print(f"enabled {user.email}: they can sign in again (old keys stay revoked)")
    return 0


def _users_delete(args: argparse.Namespace) -> int:
    if not args.yes:
        return _fail("this erases the account and all its images: add --yes to confirm")
    blobs = _blobs()
    with _admin_connect() as conn:
        erased = admin.delete_user(conn, args.email, blobs)
    print(f"deleted the account and {erased} image(s)")
    return 0


def _assets_remove(args: argparse.Namespace) -> int:
    blobs = _blobs()
    with _admin_connect() as conn:
        owner_id = admin.remove_asset(conn, args.asset_id, blobs)
    print(f"removed {args.asset_id} (owner {owner_id})")
    return 0


def _assets_rescan(args: argparse.Namespace) -> int:
    with _admin_connect() as conn:
        if args.quarantined:
            queued = admin.rescan_quarantined(conn)
        else:
            admin.rescan_asset(conn, args.asset_id)
            queued = [args.asset_id]
    if not queued:
        print("no quarantined images to rescan")
    for asset_id in queued:
        print(f"queued a rescan of {asset_id}")
    return 0


def _reviews_list(_: argparse.Namespace) -> int:
    with _admin_connect() as conn:
        reviews = admin.list_reviews(conn)
    if not reviews:
        print("no open review requests")
    for review in reviews:
        print(
            f"{_when(review.requested_at)}  {review.asset_id}  owner {review.owner_id}  "
            f"risk {review.risk_score:.2f}  {review.scanner_version}"
        )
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
    handlers: dict[tuple[str, str | None], Callable[[argparse.Namespace], int]] = {
        ("transform", None): _transform,
        ("ask", None): _ask,
        ("agent", None): _agent,
        ("keys", "create"): _keys_create,
        ("keys", "revoke"): _keys_revoke,
        ("db", "migrate"): lambda _: _db_migrate(),
        ("access", "list"): _access_list,
        ("access", "invite"): _access_invite,
        ("access", "revoke"): _access_revoke,
        ("users", "list"): _users_list,
        ("users", "disable"): partial(_users_set_disabled, disabled=True),
        ("users", "enable"): partial(_users_set_disabled, disabled=False),
        ("users", "delete"): _users_delete,
        ("assets", "remove"): _assets_remove,
        ("assets", "rescan"): _assets_rescan,
        ("reviews", "list"): _reviews_list,
    }
    try:
        return handlers[args.command, getattr(args, "action", None)](args)
    except (_CliError, AgentCliError, ApiError, SightGuardError) as err:
        return _fail(str(err))
