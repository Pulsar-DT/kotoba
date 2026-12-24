"""WAL-safe SQLite backup export and verified restore utilities for Kotoba."""
from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BACKUP_FORMAT = "kotoba-backup"
BACKUP_VERSION = 1
DB_ARCHIVE_NAME = "kotoba.db"
MANIFEST_ARCHIVE_NAME = "manifest.json"


def _collect_table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )
    tables = [row[0] for row in cur.fetchall()]
    for table in tables:
        safe_name = table.replace('"', '""')
        row = conn.execute(f'SELECT COUNT(*) FROM "{safe_name}"').fetchone()
        counts[table] = int(row[0]) if row else 0
    return counts


def _sqlite_backup_file(src_path: Path, dst_path: Path) -> None:
    """Create a consistent WAL-safe snapshot of ``src_path`` at ``dst_path``."""
    src_conn = sqlite3.connect(str(src_path))
    try:
        dst_conn = sqlite3.connect(str(dst_path))
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()
    finally:
        src_conn.close()


def _verify_sqlite_integrity(db_file: Path) -> None:
    """Verify ``db_file`` is a valid SQLite database passing PRAGMA integrity_check."""
    try:
        conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise ValueError(f"Backup database could not be opened: {exc}") from exc

    try:
        rows = conn.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.Error as exc:
        raise ValueError(f"SQLite integrity check failed: {exc}") from exc
    finally:
        conn.close()

    if not rows or rows != [("ok",)]:
        details = "; ".join(str(r[0]) for r in rows[:5]) if rows else "empty result"
        raise ValueError(f"SQLite integrity check failed: {details}")


def export_backup_zip(db_path: Path, extra_meta: dict[str, Any] | None = None) -> bytes:
    """Safely snapshot ``db_path`` using ``sqlite3.Connection.backup()`` and return
    an in-memory ``.zip`` archive containing ``kotoba.db`` and ``manifest.json``."""
    source = Path(db_path)
    if not source.is_file():
        raise FileNotFoundError(f"Database file does not exist: {source}")

    tmp_dir = Path(tempfile.mkdtemp(prefix="kotoba_backup_export_"))
    snap_path = tmp_dir / DB_ARCHIVE_NAME
    try:
        _sqlite_backup_file(source, snap_path)

        snap_conn = sqlite3.connect(f"file:{snap_path}?mode=ro", uri=True)
        try:
            table_counts = _collect_table_counts(snap_conn)
        finally:
            snap_conn.close()

        db_bytes = snap_path.read_bytes()
        manifest: dict[str, Any] = {
            "format": BACKUP_FORMAT,
            "version": BACKUP_VERSION,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "db_filename": DB_ARCHIVE_NAME,
            "db_size_bytes": len(db_bytes),
            "tables": table_counts,
        }
        if extra_meta:
            manifest["extra"] = dict(extra_meta)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(DB_ARCHIVE_NAME, db_bytes)
            zf.writestr(MANIFEST_ARCHIVE_NAME, json.dumps(manifest, indent=2, ensure_ascii=False))
        return buf.getvalue()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def restore_backup_zip(zip_bytes: bytes, db_path: Path) -> dict[str, Any]:
    """Validate and restore a Kotoba backup ``.zip`` onto ``db_path``.

    Verifies the embedded SQLite database with ``PRAGMA integrity_check``, creates a
    ``.bak`` snapshot of any existing database before swapping, clears stale WAL/SHM
    sidecars, and returns ``{ "ok": True, "manifest": ..., "restored_bytes": int }``.
    """
    if not zip_bytes:
        raise ValueError("Backup zip payload is empty")

    target = Path(db_path)
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Invalid zip archive: {exc}") from exc

    tmp_dir = Path(tempfile.mkdtemp(prefix="kotoba_backup_restore_"))
    try:
        with zf:
            names = zf.namelist()
            db_member = DB_ARCHIVE_NAME if DB_ARCHIVE_NAME in names else None
            if db_member is None:
                db_candidates = [n for n in names if n.endswith(".db") and "/" not in n and "\\" not in n]
                if len(db_candidates) == 1:
                    db_member = db_candidates[0]
            if db_member is None:
                raise ValueError(f"Backup archive is missing '{DB_ARCHIVE_NAME}'")

            db_bytes = zf.read(db_member)
            if not db_bytes:
                raise ValueError("Backup database file inside archive is empty")

            manifest: dict[str, Any] = {}
            if MANIFEST_ARCHIVE_NAME in names:
                try:
                    parsed = json.loads(zf.read(MANIFEST_ARCHIVE_NAME).decode("utf-8"))
                    if isinstance(parsed, dict):
                        manifest = parsed
                except Exception:
                    manifest = {}

        # Extract to temp file and verify SQLite integrity before touching live DB
        staged_tmp = tmp_dir / DB_ARCHIVE_NAME
        staged_tmp.write_bytes(db_bytes)
        _verify_sqlite_integrity(staged_tmp)

        target.parent.mkdir(parents=True, exist_ok=True)

        # Create .bak copy of existing DB before swapping
        bak_path: Path | None = None
        if target.exists():
            bak_path = Path(f"{target}.bak")
            try:
                _sqlite_backup_file(target, bak_path)
            except sqlite3.Error:
                shutil.copy2(target, bak_path)

        # Stage in target directory for atomic os.replace on same filesystem
        fd, swap_name = tempfile.mkstemp(prefix=".kotoba_restore_", suffix=".db", dir=str(target.parent))
        os.close(fd)
        swap_path = Path(swap_name)
        try:
            shutil.copy2(staged_tmp, swap_path)
            # Remove stale WAL/SHM files so old WAL frames cannot replay onto restored DB
            for suffix in ("-wal", "-shm"):
                sidecar = Path(f"{target}{suffix}")
                if sidecar.exists():
                    sidecar.unlink()
            os.replace(swap_path, target)
        except Exception:
            if swap_path.exists():
                swap_path.unlink(missing_ok=True)
            raise

        return {
            "ok": True,
            "manifest": manifest,
            "restored_bytes": len(db_bytes),
            "backup_path": str(bak_path) if bak_path else None,
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
