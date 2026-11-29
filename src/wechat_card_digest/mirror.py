from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .config import Config
from .util import atomic_write_json, iso_timestamp

SQLITE_HEADER = b"SQLite format 3\x00"
IV_SIZE = 16
SALT_SIZE = 16


class MirrorError(RuntimeError):
    pass


def _decrypt_page(key: bytes, iv: bytes, data: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return decryptor.update(data) + decryptor.finalize()


def _fingerprint(paths: list[Path]) -> dict[str, dict[str, int] | None]:
    result: dict[str, dict[str, int] | None] = {}
    for path in paths:
        if path.exists():
            stat = path.stat()
            result[str(path)] = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
        else:
            result[str(path)] = None
    return result


def load_key(keys_file: Path, key_name: str) -> bytes:
    if not keys_file.is_file():
        raise MirrorError(f"key file not found: {keys_file}")
    try:
        data = json.loads(keys_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MirrorError("key file is not valid JSON") from exc
    item = data.get(key_name) if isinstance(data, dict) else None
    if isinstance(item, dict):
        encoded = str(item.get("enc_key") or "").strip()
    elif isinstance(item, str):
        encoded = item.strip()
    else:
        encoded = ""
    try:
        key = bytes.fromhex(encoded)
    except ValueError as exc:
        raise MirrorError(f"key entry is not valid hexadecimal: {key_name}") from exc
    if len(key) != 32:
        raise MirrorError(f"key must be 32 bytes, got {len(key)}")
    return key


def decrypt_database(
    source: Path,
    target: Path,
    key: bytes,
    *,
    page_size: int = 4096,
    reserve_size: int = 80,
) -> int:
    if page_size <= SALT_SIZE + reserve_size + IV_SIZE:
        raise MirrorError("page size is too small for the configured page layout")
    if not source.is_file():
        raise MirrorError(f"source database not found: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as probe:
        already_plain = probe.read(len(SQLITE_HEADER)) == SQLITE_HEADER
    if already_plain:
        fd, temporary_name = tempfile.mkstemp(prefix=".card-mirror-", dir=target.parent)
        os.close(fd)
        try:
            shutil.copyfile(source, temporary_name)
            os.replace(temporary_name, target)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)
        return target.stat().st_size // page_size

    fd, temporary_name = tempfile.mkstemp(prefix=".card-mirror-", dir=target.parent)
    page_count = 0
    try:
        with source.open("rb") as reader, os.fdopen(fd, "wb") as writer:
            page_number = 1
            while True:
                page = reader.read(page_size)
                if not page:
                    break
                if len(page) < page_size:
                    page += b"\x00" * (page_size - len(page))
                payload_end = page_size - reserve_size
                iv = page[payload_end : payload_end + IV_SIZE]
                if page_number == 1:
                    plain = _decrypt_page(key, iv, page[SALT_SIZE:payload_end])
                    writer.write(SQLITE_HEADER + plain + b"\x00" * reserve_size)
                else:
                    writer.write(
                        _decrypt_page(key, iv, page[:payload_end])
                        + b"\x00" * reserve_size
                    )
                page_number += 1
                page_count += 1
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(temporary_name, target)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)
    return page_count


def refresh_mirror(config: Config, *, force: bool = False) -> dict[str, Any]:
    paths = config.paths
    if not paths.encrypted_source or not paths.key_file:
        raise MirrorError("encrypted mirror mode is not configured")
    source = paths.encrypted_source
    wal = Path(str(source) + "-wal")
    tracked = [source, wal, paths.key_file]
    current = _fingerprint(tracked)
    previous: dict[str, Any] = {}
    if paths.refresh_state.is_file():
        try:
            previous = json.loads(paths.refresh_state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
    if (
        not force
        and previous.get("fingerprint") == current
        and paths.mirror_database.is_file()
    ):
        return {
            "status": "unchanged",
            "target": str(paths.mirror_database),
            "updated_at": previous.get("updated_at", ""),
        }

    key = load_key(paths.key_file, paths.key_name)
    pages = decrypt_database(
        source,
        paths.mirror_database,
        key,
        page_size=config.discovery.encrypted_page_size,
        reserve_size=config.discovery.encrypted_reserve_size,
    )
    conn = sqlite3.connect(
        f"file:{paths.mirror_database}?mode=ro", uri=True, timeout=10
    )
    try:
        integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
        tables = int(
            conn.execute(
                "SELECT COUNT(*) FROM sqlite_master "
                "WHERE type='table' AND name LIKE 'Msg_%'"
            ).fetchone()[0]
        )
    finally:
        conn.close()
    if integrity != "ok":
        raise MirrorError(f"mirror integrity check failed: {integrity}")
    state = {
        "fingerprint": current,
        "updated_at": iso_timestamp(),
        "pages": pages,
        "tables": tables,
        "integrity_check": integrity,
    }
    atomic_write_json(paths.refresh_state, state)
    return {"status": "success", "target": str(paths.mirror_database), **state}
