"""SightGuard command-line client (replaces the original interactive client).

    sightguard transform in.jpg -o out.png --op rotate:90 --op grayscale --thumbnail 128x128
    sightguard keys create --scope transform --expires-days 90

The API key is read from SIGHTGUARD_API_KEY, never from arguments (which leak into shell history
and process listings).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import grpc

from sightguard.api.grpc.server import ERROR_CODE_KEY
from sightguard.auth import Scope, generate_key
from sightguard.v1 import image_service_pb2 as pb
from sightguard.v1 import image_service_pb2_grpc as pb_grpc

DEFAULT_TARGET = "localhost:50052"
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
    create = keys.add_parser("create", help="print a new key and its server-side record")
    create.add_argument("--scope", type=Scope, action="append", default=[], dest="scopes")
    create.add_argument("--expires-days", type=int)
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


def _keys_create(args: argparse.Namespace) -> int:
    pepper = os.environ.get("SIGHTGUARD_API_KEY_PEPPER")
    if not pepper:
        return _fail("set SIGHTGUARD_API_KEY_PEPPER (the same value the server uses)")
    expires = datetime.now(UTC) + timedelta(days=args.expires_days) if args.expires_days else None
    key, record = generate_key(pepper, args.scopes, expires)
    print(json.dumps({"key": key, "record": record.model_dump(mode="json")}, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "transform":
        return _transform(args)
    return _keys_create(args)
