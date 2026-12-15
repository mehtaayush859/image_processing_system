"""SQL for web accounts (M10): users, one-time login tokens, sessions and user-managed keys.

Each repository wraps one connection inside the caller's transaction. Secrets never arrive here:
callers pass SHA-256 digests, and every query that reads by an owner filters by it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import psycopg

from sightguard.auth import ApiKeyRecord, Scope
from sightguard.ids import new_ulid


@dataclass(frozen=True, slots=True)
class UserRecord:
    id: str
    owner_id: str
    email: str
    created_at: datetime
    disabled_at: datetime | None


@dataclass(frozen=True, slots=True)
class SessionRecord:
    """A session joined with its user: everything one authenticated request needs."""

    id: str
    secret_hash: str
    expires_at: datetime
    user: UserRecord


@dataclass(frozen=True, slots=True)
class KeyInfo:
    """What a user may see about their own keys: never the hash."""

    id: str
    name: str | None
    scopes: frozenset[Scope]
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None


_USER_COLUMNS = "u.id, u.owner_id, u.email, u.created_at, u.disabled_at"
# Disabling keeps the first disabled_at; enabling clears it.
_SET_DISABLED = (
    "UPDATE users SET disabled_at = CASE WHEN %s THEN coalesce(disabled_at, now()) END "
    "WHERE email = %s RETURNING id, owner_id, email, created_at, disabled_at"
)


def _user(row: tuple[object, ...]) -> UserRecord:
    id_, owner_id, email, created_at, disabled_at = row
    return UserRecord(
        str(id_),
        str(owner_id),
        str(email),
        created_at,  # type: ignore[arg-type]
        disabled_at,  # type: ignore[arg-type]
    )


class LoginTokenRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def insert(self, token_hash: str, email: str, expires_at: datetime) -> None:
        self._conn.execute(
            "INSERT INTO login_tokens (token_hash, email, expires_at) VALUES (%s, %s, %s)",
            (token_hash, email, expires_at),
        )

    def consume(self, token_hash: str) -> str | None:
        """Mark an unused, unexpired token used and return its email; None otherwise.

        One statement, so two concurrent uses of the same link cannot both succeed."""
        row = self._conn.execute(
            "UPDATE login_tokens SET used_at = now() "
            "WHERE token_hash = %s AND used_at IS NULL AND expires_at > now() RETURNING email",
            (token_hash,),
        ).fetchone()
        return None if row is None else str(row[0])


class UserRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def find_by_email(self, email: str) -> UserRecord | None:
        row = self._conn.execute(
            f"SELECT {_USER_COLUMNS} FROM users u WHERE u.email = %s",  # noqa: S608  (constant)
            (email,),
        ).fetchone()
        return None if row is None else _user(row)

    def get_or_create(self, email: str) -> tuple[UserRecord, bool]:
        """Return the user for ``email``, creating it and its owner on first sign-in.

        A savepoint covers the insert: if a concurrent sign-in created the same user first, the
        unique violation rolls back only the savepoint and the existing row is returned."""
        existing = self.find_by_email(email)
        if existing is not None:
            return existing, False
        owner_id, user_id = new_ulid(), new_ulid()
        try:
            with self._conn.transaction():
                self._conn.execute(
                    "INSERT INTO owners (id, name) VALUES (%s, %s)",
                    (owner_id, f"u.{owner_id.lower()}"),
                )
                self._conn.execute(
                    "INSERT INTO users (id, owner_id, email) VALUES (%s, %s, %s)",
                    (user_id, owner_id, email),
                )
        except psycopg.errors.UniqueViolation:
            raced = self.find_by_email(email)
            if raced is None:
                raise
            return raced, False
        created = self.find_by_email(email)
        if created is None:  # pragma: no cover  (inserted in this transaction just above)
            raise RuntimeError("user insert not visible")
        return created, True

    def delete_account(self, user_id: str) -> list[str] | None:
        """Erase the user and everything its owner holds (migration 0010); return the erased
        asset IDs, whose blob files the caller removes. None while an agent run is active."""
        try:
            with self._conn.transaction():  # savepoint: a refusal leaves the caller's work
                rows = self._conn.execute("SELECT delete_user_account(%s)", (user_id,)).fetchall()
        except psycopg.errors.ObjectInUse:
            return None
        return [str(r[0]) for r in rows]


class AdminUserRepository:
    """Operator-only account actions (the admin role): list, disable, enable."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def list_all(self) -> list[UserRecord]:
        rows = self._conn.execute(
            f"SELECT {_USER_COLUMNS} FROM users u ORDER BY u.created_at, u.id"  # noqa: S608  (constant)
        ).fetchall()
        return [_user(row) for row in rows]

    def set_disabled(self, email: str, *, disabled: bool) -> UserRecord | None:
        """Disable (or re-enable) the account for ``email``; None if there is none.

        Disabling also ends every session and revokes every active API key, because keys are
        checked against the key table only: a disabled user must lose access everywhere at once.
        Re-enabling restores sign-in; revoked keys stay revoked."""
        row = self._conn.execute(_SET_DISABLED, (disabled, email)).fetchone()
        if row is None:
            return None
        user = _user(row)
        if disabled:
            self._conn.execute("DELETE FROM sessions WHERE user_id = %s", (user.id,))
            self._conn.execute(
                "UPDATE api_keys SET revoked_at = now() WHERE owner_id = %s AND revoked_at IS NULL",
                (user.owner_id,),
            )
        return user


class SessionRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def insert(self, session_id: str, user_id: str, secret_hash: str, expires_at: datetime) -> None:
        self._conn.execute(
            "INSERT INTO sessions (id, user_id, secret_hash, expires_at) VALUES (%s, %s, %s, %s)",
            (session_id, user_id, secret_hash, expires_at),
        )

    def find(self, session_id: str) -> SessionRecord | None:
        row = self._conn.execute(
            f"SELECT s.id, s.secret_hash, s.expires_at, {_USER_COLUMNS} "  # noqa: S608  (constant)
            "FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.id = %s",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        id_, secret_hash, expires_at, *user = row
        return SessionRecord(str(id_), str(secret_hash), expires_at, _user(tuple(user)))

    def delete(self, session_id: str) -> None:
        self._conn.execute("DELETE FROM sessions WHERE id = %s", (session_id,))

    def delete_for_user(self, user_id: str) -> int:
        cur = self._conn.execute("DELETE FROM sessions WHERE user_id = %s", (user_id,))
        return cur.rowcount


class UserKeyRepository:
    """API keys as their owner manages them from the web app."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def insert(self, record: ApiKeyRecord, name: str) -> None:
        self._conn.execute(
            "INSERT INTO api_keys (id, owner_id, key_hash, scopes, expires_at, name) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (
                record.id,
                record.owner_id,
                record.hash,
                sorted(record.scopes),
                record.expires_at,
                name,
            ),
        )

    def for_owner(self, owner_id: str) -> list[KeyInfo]:
        rows = self._conn.execute(
            "SELECT id, name, scopes, created_at, expires_at, revoked_at FROM api_keys "
            "WHERE owner_id = %s ORDER BY created_at DESC, id",
            (owner_id,),
        ).fetchall()
        return [
            KeyInfo(
                str(id_),
                name,
                frozenset(Scope(s) for s in scopes),
                created_at,
                expires_at,
                revoked_at,
            )
            for id_, name, scopes, created_at, expires_at, revoked_at in rows
        ]

    def lock_owner(self, owner_id: str) -> None:
        """Serialise key creation per owner until commit, so the key cap cannot be raced."""
        self._conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (owner_id,))

    def count_active(self, owner_id: str) -> int:
        row = self._conn.execute(
            "SELECT count(*) FROM api_keys WHERE owner_id = %s AND revoked_at IS NULL "
            "AND (expires_at IS NULL OR expires_at > now())",
            (owner_id,),
        ).fetchone()
        return 0 if row is None else int(row[0])

    def revoke(self, owner_id: str, key_id: str) -> bool:
        """Revoke one of ``owner_id``'s active keys; False if it is not theirs or not active."""
        cur = self._conn.execute(
            "UPDATE api_keys SET revoked_at = now() "
            "WHERE id = %s AND owner_id = %s AND revoked_at IS NULL",
            (key_id, owner_id),
        )
        return cur.rowcount == 1


@dataclass(frozen=True, slots=True)
class PurgedCredentials:
    login_tokens: int
    sessions: int


def purge_expired_credentials(conn: psycopg.Connection) -> PurgedCredentials:
    """Delete login tokens and sessions past their expiry; returns how many of each went.

    Run by the ingest worker's role, which can see ``expires_at`` and nothing else in either
    table (migration 0008). An expired row is already refused at sign-in, so this only keeps the
    tables small and the hashes from lingering.
    """
    tokens = conn.execute("DELETE FROM login_tokens WHERE expires_at < now()").rowcount
    sessions = conn.execute("DELETE FROM sessions WHERE expires_at < now()").rowcount
    return PurgedCredentials(login_tokens=tokens, sessions=sessions)
