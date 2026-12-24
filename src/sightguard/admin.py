"""Operator actions behind the ``sightguard access|users|assets|reviews`` commands (M13b, M14).

Each function runs on a connection with the admin role, inside one transaction the caller owns,
and writes an audit event (transport ``cli``). Emails are normalised here, so the CLI can pass what
the operator typed. There is deliberately no web admin surface: these run on the server only.
"""

from __future__ import annotations

from dataclasses import dataclass

import psycopg

from sightguard.accounts.service import normalize_email
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import is_ulid
from sightguard.storage.access import AccessEntry, InviteRepository
from sightguard.storage.accounts import AdminUserRepository, UserRecord, UserRepository
from sightguard.storage.blobs import AssetBlobs
from sightguard.storage.repositories import (
    AssetRepository,
    AuditEvent,
    AuditRepository,
    JobRepository,
)
from sightguard.storage.reviews import OpenReview, ReviewRepository

TRANSPORT = "cli"


@dataclass(frozen=True, slots=True)
class InviteResult:
    email: str
    created: bool  # False: the address was already invited


def _audit(conn: psycopg.Connection, action: str, owner_id: str | None = None) -> None:
    AuditRepository(conn).insert(AuditEvent(action, "ok", TRANSPORT, owner_id=owner_id))


def _user(conn: psycopg.Connection, email: str) -> UserRecord:
    user = UserRepository(conn).find_by_email(email)
    if user is None:
        raise SightGuardError(ErrorCode.NOT_FOUND, f"no account for {email}")
    return user


def list_access(conn: psycopg.Connection) -> list[AccessEntry]:
    """Open invites and pending access requests, newest first."""
    return InviteRepository(conn).list_all()


def invite(conn: psycopg.Connection, raw_email: str) -> InviteResult:
    """Invite an address (approving its request, if any). Refused if it already has an account."""
    email = normalize_email(raw_email)
    if UserRepository(conn).find_by_email(email) is not None:
        raise SightGuardError(ErrorCode.CONFLICT, f"{email} already has an account")
    created = InviteRepository(conn).add(email)
    _audit(conn, "access.invite")
    return InviteResult(email, created)


def revoke_access(conn: psycopg.Connection, raw_email: str) -> str:
    """Withdraw an unused invite or drop a pending request; returns the normalised address."""
    email = normalize_email(raw_email)
    if not InviteRepository(conn).remove(email):
        raise SightGuardError(ErrorCode.NOT_FOUND, f"no invite or request for {email}")
    _audit(conn, "access.revoke")
    return email


def list_users(conn: psycopg.Connection) -> list[UserRecord]:
    return AdminUserRepository(conn).list_all()


def set_disabled(conn: psycopg.Connection, raw_email: str, *, disabled: bool) -> UserRecord:
    """Disable an account (ending its sessions and revoking its keys) or enable it again."""
    email = normalize_email(raw_email)
    user = AdminUserRepository(conn).set_disabled(email, disabled=disabled)
    if user is None:
        raise SightGuardError(ErrorCode.NOT_FOUND, f"no account for {email}")
    _audit(conn, "user.disable" if disabled else "user.enable", user.owner_id)
    return user


def delete_user(conn: psycopg.Connection, raw_email: str, blobs: AssetBlobs) -> int:
    """Erase an account and everything it owns, as a user's own deletion does; returns how many
    images went. Refused while one of its agent runs is active."""
    user = _user(conn, normalize_email(raw_email))
    erased = UserRepository(conn).delete_account(user.id)
    if erased is None:
        raise SightGuardError(ErrorCode.CONFLICT, "an agent run is active: try again shortly")
    for asset_id in erased:
        blobs.delete_all(asset_id)
    _audit(conn, "account.delete", user.owner_id)
    return len(erased)


def remove_asset(conn: psycopg.Connection, asset_id: str, blobs: AssetBlobs) -> str:
    """Take one image down, whoever owns it (moderation); returns the owner ID."""
    if not is_ulid(asset_id):
        raise SightGuardError(ErrorCode.INVALID_REQUEST, "asset IDs are 26-character ULIDs")
    repo = AssetRepository(conn)
    owner_id = repo.owner_of(asset_id)
    if owner_id is None or not repo.delete(owner_id, asset_id):
        raise SightGuardError(ErrorCode.NOT_FOUND, "asset not found")
    blobs.delete_all(asset_id)
    AuditRepository(conn).insert(
        AuditEvent("asset.delete", "ok", TRANSPORT, owner_id=owner_id, asset_id=asset_id)
    )
    return owner_id


def rescan_asset(conn: psycopg.Connection, asset_id: str) -> str:
    """Queue a rescan of one quarantined image (M14); returns the owner ID. The worker scans its
    stored PNG again and releases it if it is now clean."""
    if not is_ulid(asset_id):
        raise SightGuardError(ErrorCode.INVALID_REQUEST, "asset IDs are 26-character ULIDs")
    owner_id = AssetRepository(conn).owner_of(asset_id)
    if owner_id is None:
        raise SightGuardError(ErrorCode.NOT_FOUND, "asset not found")
    if not JobRepository(conn).queue_rescan(asset_id):
        raise SightGuardError(
            ErrorCode.CONFLICT, "asset is not quarantined, or a job for it is queued or running"
        )
    _audit_rescan(conn, owner_id, asset_id)
    return owner_id


def rescan_quarantined(conn: psycopg.Connection) -> list[str]:
    """Queue a rescan of every quarantined image not already queued, e.g. after a scanner fix;
    returns their IDs."""
    queued = JobRepository(conn).queue_all_rescans()
    for asset_id, owner_id in queued:
        _audit_rescan(conn, owner_id, asset_id)
    return [asset_id for asset_id, _ in queued]


def _audit_rescan(conn: psycopg.Connection, owner_id: str, asset_id: str) -> None:
    AuditRepository(conn).insert(
        AuditEvent("asset.rescan", "queued", TRANSPORT, owner_id=owner_id, asset_id=asset_id)
    )


def list_reviews(conn: psycopg.Connection) -> list[OpenReview]:
    """Owners' open review requests, oldest first."""
    return ReviewRepository(conn).list_open()
