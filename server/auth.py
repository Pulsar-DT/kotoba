"""Multi-user authentication, signup control, and per-user KotobaDB pooling."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from server.db import KotobaDB

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_AUTH_DB_PATH = Path(os.environ.get("KOTOBA_AUTH_DB_PATH", str(ROOT / "data" / "auth.db")))
DEFAULT_USERS_DIR = Path(os.environ.get("KOTOBA_USERS_DIR", str(ROOT / "data" / "users")))

VALID_SIGNUP_MODES = ("open", "invite", "closed")
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
_SAFE_USER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_utc(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).astimezone(timezone.utc).isoformat()


def _parse_utc(ts: str) -> datetime:
    raw = (ts or "").strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def hash_password(password: str) -> str:
    """Hash a password with scrypt and a 16-byte random salt."""
    if not isinstance(password, str) or not password:
        raise ValueError("Password must be a non-empty string.")
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt$n={_SCRYPT_N}$r={_SCRYPT_R}$p={_SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash using constant-time comparison."""
    if not isinstance(password, str) or not isinstance(stored_hash, str):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        if not (parts[1].startswith("n=") and parts[2].startswith("r=") and parts[3].startswith("p=")):
            return False
        n = int(parts[1][2:])
        r = int(parts[2][2:])
        p = int(parts[3][2:])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
        if not salt or not expected:
            return False
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(derived, expected)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _sanitize_user_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "is_admin": bool(row["is_admin"]),
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
        "last_login_at": row["last_login_at"],
    }


def _row_to_invite(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "code": row["code"],
        "created_by": row["created_by"],
        "max_uses": int(row["max_uses"]),
        "uses": int(row["uses"]),
        "expires_at": row["expires_at"],
        "created_at": row["created_at"],
    }


class AuthStore:
    """SQLite-backed authentication, session, and invite-code store."""

    def __init__(self, path: Path | str | None = None):
        if path is None:
            resolved = Path(os.environ.get("KOTOBA_AUTH_DB_PATH", str(DEFAULT_AUTH_DB_PATH)))
        else:
            resolved = Path(path)
        self.path = resolved
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        env_mode = (os.environ.get("KOTOBA_SIGNUP_MODE", "open") or "open").strip().lower()
        if env_mode not in VALID_SIGNUP_MODES:
            env_mode = "open"
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    is_admin INTEGER NOT NULL DEFAULT 0,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_login_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS user_sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    device_label TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS invite_codes (
                    code TEXT PRIMARY KEY,
                    created_by TEXT NOT NULL,
                    max_uses INTEGER NOT NULL DEFAULT 1,
                    uses INTEGER NOT NULL DEFAULT 0,
                    expires_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS auth_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO auth_settings(key, value) VALUES('signup_mode', ?)",
                (env_mode,),
            )
            self._conn.commit()

    def has_any_users(self) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
            return row is not None

    def get_signup_mode(self) -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM auth_settings WHERE key = 'signup_mode'"
            ).fetchone()
            if row and row["value"] in VALID_SIGNUP_MODES:
                return str(row["value"])
            return "open"

    def set_signup_mode(self, mode: str) -> str:
        normalized = (mode or "").strip().lower()
        if normalized not in VALID_SIGNUP_MODES:
            raise ValueError(f"Invalid signup mode: {mode!r}. Expected one of {VALID_SIGNUP_MODES}.")
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO auth_settings(key, value) VALUES('signup_mode', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (normalized,),
            )
            self._conn.commit()
            return normalized

    def ensure_env_admin(self) -> dict[str, Any] | None:
        """Create an admin user from KOTOBA_ADMIN_USER / KOTOBA_ADMIN_PASSWORD if set and missing."""
        username = (os.environ.get("KOTOBA_ADMIN_USER") or "").strip()
        password = os.environ.get("KOTOBA_ADMIN_PASSWORD") or ""
        if not username or not password:
            return None
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM users WHERE username = ? COLLATE NOCASE",
                (username,),
            ).fetchone()
            if existing is not None:
                return None
            return self.register_user(
                username=username,
                password=password,
                display_name=username,
                force_admin=True,
            )

    def register_user(
        self,
        username: str,
        password: str,
        display_name: str = "",
        invite_code: str = "",
        force_admin: bool = False,
    ) -> dict[str, Any]:
        clean_username = (username or "").strip()
        if not _USERNAME_RE.match(clean_username):
            raise ValueError(
                "Username must be 3-32 characters and contain only letters, numbers, '_', '.', or '-'."
            )
        if not isinstance(password, str) or len(password) < 6:
            raise ValueError("Password must be at least 6 characters long.")
        clean_display = (display_name or "").strip()

        with self._lock:
            existing = self._conn.execute(
                "SELECT 1 FROM users WHERE username = ? COLLATE NOCASE",
                (clean_username,),
            ).fetchone()
            if existing is not None:
                raise ValueError("Username already exists.")

            first_user = not self.has_any_users()
            is_admin = bool(first_user or force_admin)
            consumed_code: str | None = None

            if not first_user and not force_admin:
                mode = self.get_signup_mode()
                if mode == "closed":
                    raise PermissionError("Signups are closed. Ask an admin for an account.")
                if mode == "invite":
                    code = (invite_code or "").strip()
                    if not code:
                        raise PermissionError("An invite code is required to sign up.")
                    inv = self._conn.execute(
                        "SELECT * FROM invite_codes WHERE code = ?",
                        (code,),
                    ).fetchone()
                    if inv is None:
                        raise PermissionError("Invalid invite code.")
                    if int(inv["uses"]) >= int(inv["max_uses"]):
                        raise PermissionError("Invite code has already been exhausted.")
                    if inv["expires_at"]:
                        if _parse_utc(inv["expires_at"]) <= _utc_now():
                            raise PermissionError("Invite code has expired.")
                    consumed_code = code

            user_id = f"u_{uuid.uuid4().hex[:16]}"
            now_iso = _iso_utc()
            pw_hash = hash_password(password)

            if consumed_code is not None:
                self._conn.execute(
                    "UPDATE invite_codes SET uses = uses + 1 WHERE code = ?",
                    (consumed_code,),
                )

            self._conn.execute(
                """
                INSERT INTO users(
                    id, username, password_hash, display_name,
                    is_admin, is_active, created_at, last_login_at
                )
                VALUES(?, ?, ?, ?, ?, 1, ?, '')
                """,
                (user_id, clean_username, pw_hash, clean_display, int(is_admin), now_iso),
            )
            self._conn.commit()

            row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return _sanitize_user_row(row)

    def authenticate(
        self,
        username: str,
        password: str,
        device_label: str = "",
        ttl_days: int = 30,
    ) -> dict[str, Any]:
        clean_username = (username or "").strip()
        if not clean_username or not isinstance(password, str):
            raise PermissionError("Invalid username or password.")

        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE username = ? COLLATE NOCASE",
                (clean_username,),
            ).fetchone()
            if row is None or not verify_password(password, row["password_hash"]):
                raise PermissionError("Invalid username or password.")
            if not bool(row["is_active"]):
                raise PermissionError("Account is disabled.")

            now = _utc_now()
            now_iso = _iso_utc(now)
            expires_iso = _iso_utc(now + timedelta(days=max(1, int(ttl_days))))
            raw_token = secrets.token_urlsafe(32)
            token_hash = _hash_token(raw_token)

            self._conn.execute(
                """
                INSERT INTO user_sessions(token_hash, user_id, device_label, created_at, expires_at)
                VALUES(?, ?, ?, ?, ?)
                """,
                (token_hash, row["id"], (device_label or "").strip(), now_iso, expires_iso),
            )
            self._conn.execute(
                "UPDATE users SET last_login_at = ? WHERE id = ?",
                (now_iso, row["id"]),
            )
            self._conn.commit()

            updated = self._conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
            return {
                "token": raw_token,
                "expires_at": expires_iso,
                "user": _sanitize_user_row(updated),
            }

    def verify_session_token(self, raw_token: str) -> dict[str, Any] | None:
        if not raw_token or not isinstance(raw_token, str):
            return None
        token_hash = _hash_token(raw_token.strip())
        with self._lock:
            row = self._conn.execute(
                """
                SELECT s.expires_at, u.*
                FROM user_sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if row is None:
                return None
            if _parse_utc(row["expires_at"]) <= _utc_now():
                self._conn.execute("DELETE FROM user_sessions WHERE token_hash = ?", (token_hash,))
                self._conn.commit()
                return None
            if not bool(row["is_active"]):
                return None
            return _sanitize_user_row(row)

    def revoke_session_token(self, raw_token: str) -> bool:
        if not raw_token or not isinstance(raw_token, str):
            return False
        token_hash = _hash_token(raw_token.strip())
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM user_sessions WHERE token_hash = ?",
                (token_hash,),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def create_invite_code(
        self,
        created_by_user_id: str,
        max_uses: int = 1,
        expires_days: int = 7,
    ) -> dict[str, Any]:
        if int(max_uses) < 1:
            raise ValueError("max_uses must be at least 1.")
        now = _utc_now()
        now_iso = _iso_utc(now)
        expires_iso = (
            _iso_utc(now + timedelta(days=int(expires_days)))
            if expires_days is not None and int(expires_days) > 0
            else ""
        )
        code = secrets.token_hex(6).upper()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO invite_codes(code, created_by, max_uses, uses, expires_at, created_at)
                VALUES(?, ?, ?, 0, ?, ?)
                """,
                (code, str(created_by_user_id), int(max_uses), expires_iso, now_iso),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM invite_codes WHERE code = ?",
                (code,),
            ).fetchone()
            return _row_to_invite(row)

    def list_invite_codes(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM invite_codes ORDER BY created_at DESC"
            ).fetchall()
            return [_row_to_invite(r) for r in rows]

    def delete_invite_code(self, code: str) -> bool:
        clean = (code or "").strip()
        if not clean:
            return False
        with self._lock:
            cur = self._conn.execute("DELETE FROM invite_codes WHERE code = ?", (clean,))
            self._conn.commit()
            return cur.rowcount > 0

    def list_users(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
            return [_sanitize_user_row(r) for r in rows]

    def set_user_active(self, user_id: str, is_active: bool) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET is_active = ? WHERE id = ?",
                (int(bool(is_active)), user_id),
            )
            if cur.rowcount == 0:
                return None
            if not is_active:
                self._conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return _sanitize_user_row(row) if row is not None else None

    def set_user_admin(self, user_id: str, is_admin: bool) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET is_admin = ? WHERE id = ?",
                (int(bool(is_admin)), user_id),
            )
            if cur.rowcount == 0:
                return None
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return _sanitize_user_row(row) if row is not None else None

    def change_password(self, user_id: str, old_password: str, new_password: str) -> bool:
        if not isinstance(new_password, str) or len(new_password) < 6:
            raise ValueError("New password must be at least 6 characters long.")
        with self._lock:
            row = self._conn.execute(
                "SELECT password_hash FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if row is None or not verify_password(old_password, row["password_hash"]):
                return False
            self._conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (hash_password(new_password), user_id),
            )
            self._conn.commit()
            return True


class UserDBPool:
    """Thread-safe pool managing per-user KotobaDB SQLite instances."""

    def __init__(
        self,
        default_db: KotobaDB,
        users_dir: Path | str | None = None,
    ):
        self.default_db = default_db
        self.users_dir = (
            Path(users_dir)
            if users_dir is not None
            else Path(os.environ.get("KOTOBA_USERS_DIR", str(DEFAULT_USERS_DIR)))
        )
        self._lock = threading.RLock()
        self._pool: dict[str, KotobaDB] = {}

    def get_db_for_user(self, user_id: str | None) -> KotobaDB:
        if user_id is None or user_id == "" or user_id == "local":
            return self.default_db
        safe_user_id = str(user_id).strip()
        if not _SAFE_USER_ID_RE.match(safe_user_id):
            raise ValueError(f"Invalid user_id: {user_id!r}")
        with self._lock:
            db = self._pool.get(safe_user_id)
            if db is None:
                self.users_dir.mkdir(parents=True, exist_ok=True)
                db = KotobaDB(self.users_dir / f"{safe_user_id}.db")
                self._pool[safe_user_id] = db
            return db

    def close_all(self) -> None:
        with self._lock:
            for db in self._pool.values():
                db.close()
            self._pool.clear()
