"""Backup and restore of the whole Lakshya environment — the database (every login, book, setting, the stock
list and synced prices) and the encryption key that reads it — as one passphrase-locked file the
administrator keeps on their laptop.

File format (``.lakshya-backup``)::

    MAGIC (16 bytes) | salt (16) | nonce (12) | AES-256-GCM ciphertext and tag
    key = scrypt(passphrase, salt, n=2**15, r=8, p=1, length=32); MAGIC is authenticated with the data

The plaintext is a zip of ``manifest.json``, ``lakshya.db`` (a consistent snapshot, taken with SQLite's
``VACUUM INTO`` while the app runs) and ``.secret.key`` (when the key is a file; a key given in the
LAKSHYA_SECRET_KEY setting is never written into a file). Without the passphrase the file is unreadable —
a lost passphrase cannot be recovered.

Restore checks everything before live data is touched: the passphrase (GCM tag), the file list, each
file's SHA-256 against the manifest, SQLite's integrity check, the expected tables, and that the key
really decrypts the data. It then keeps a copy of the current data on the server
(``<data dir>/backups/before-restore-<time>/``, newest 5 kept), copies the backup into the live database
with SQLite's online-backup API (safe while the app runs), writes the key, and clears caches. Any error
puts that copy back. ``undo_last()`` restores the newest copy.

Only restore files you made yourself: the database holds Python pickles, so a file from someone else can
run code on the server.

Command line (the web page does the same)::

    python -m core.backup make  <file>              # asks for a passphrase twice
    python -m core.backup check <file>              # dry run: shows what is inside, changes nothing
    python -m core.backup restore <file> [--yes]    # stop the app first: sudo systemctl stop lakshya
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import secrets
import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"LAKSHYA-BACKUP1\n"          # 16 bytes; also the authenticated associated data
SALT_LEN, NONCE_LEN = 16, 12
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 1
MIN_PASSPHRASE = 8
EXT = ".lakshya-backup"
DB_NAME, KEY_NAME, MANIFEST = "lakshya.db", ".secret.key", "manifest.json"
ALLOWED = {DB_NAME, KEY_NAME, MANIFEST}
MAX_UNPACKED = 2 * 1024 ** 3          # refuse a zip that would unpack to more than 2 GB
REQUIRED_TABLES = {"owners", "meta", "frames_enc"}
KEEP_COPIES = 5
FORMAT = 1


class BackupError(RuntimeError):
    """Shown to the person as is (never contains a passphrase or key)."""


@dataclass
class Contents:
    """A backup that passed every check, ready to restore."""
    manifest: dict
    db: bytes
    key: bytes | None
    summary: dict = field(default_factory=dict)


# ------------------------------------------------------------------ paths --
def _store():
    from . import store
    return store


def sqlite_path() -> Path | None:
    """The live SQLite file, or None when the app uses another database (LAKSHYA_DB_URL)."""
    url = _store().db_url()
    if not url.startswith("sqlite:///"):
        return None
    return Path(url[len("sqlite:///"):])


def key_file() -> Path:
    return _store().data_dir() / KEY_NAME


def key_from_env() -> bool:
    return bool(os.environ.get("LAKSHYA_SECRET_KEY", "").strip())


def copies_dir() -> Path:
    return _store().data_dir() / "backups"


def _current_key() -> bytes:
    from . import crypto
    return crypto._load_key()


def _ist_now() -> dt.datetime:
    from zoneinfo import ZoneInfo
    return dt.datetime.now(ZoneInfo("Asia/Kolkata")).replace(microsecond=0)


def backup_filename(now: dt.datetime | None = None) -> str:
    return f"lakshya-backup-{(now or _ist_now()):%Y-%m-%d_%H%M}{EXT}"


# ------------------------------------------------------------- encryption --
def _derive(passphrase: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(passphrase.encode("utf-8"))


def check_passphrase(passphrase: str, repeat: str | None = None) -> None:
    if len(passphrase or "") < MIN_PASSPHRASE:
        raise BackupError(f"Choose a passphrase of at least {MIN_PASSPHRASE} characters (a short sentence is "
                          "easiest to remember).")
    if repeat is not None and passphrase != repeat:
        raise BackupError("The two passphrases don't match.")


def encrypt(plain: bytes, passphrase: str) -> bytes:
    salt, nonce = secrets.token_bytes(SALT_LEN), secrets.token_bytes(NONCE_LEN)
    return MAGIC + salt + nonce + AESGCM(_derive(passphrase, salt)).encrypt(nonce, plain, MAGIC)


def decrypt(blob: bytes, passphrase: str) -> bytes:
    if not blob.startswith(MAGIC):
        raise BackupError("This isn't a Lakshya backup file (pick the .lakshya-backup file you downloaded).")
    head = len(MAGIC)
    salt = blob[head:head + SALT_LEN]
    nonce = blob[head + SALT_LEN:head + SALT_LEN + NONCE_LEN]
    body = blob[head + SALT_LEN + NONCE_LEN:]
    if len(salt) < SALT_LEN or len(nonce) < NONCE_LEN or len(body) < 16:
        raise BackupError("The backup file is cut short (damaged or not fully downloaded).")
    try:
        return AESGCM(_derive(passphrase or "", salt)).decrypt(nonce, body, MAGIC)
    except InvalidTag:
        raise BackupError("Wrong passphrase — or the file is damaged.") from None


# ---------------------------------------------------------------- snapshot --
def snapshot_db(dest: Path) -> None:
    """A consistent, compact copy of the live database at dest (the app may keep running)."""
    src_path = sqlite_path()
    if src_path is None:
        raise BackupError("This server keeps its data in another database (LAKSHYA_DB_URL) — back that up with "
                          "its own tools; this page handles the built-in SQLite database only.")
    if not src_path.exists():
        raise BackupError("There is no database yet — nothing to back up.")
    dest = Path(dest)
    if dest.exists():
        dest.unlink()
    src = sqlite3.connect(str(src_path), timeout=30)
    try:
        try:
            src.execute("VACUUM INTO ?", (str(dest),))
        except sqlite3.Error:
            if dest.exists():
                dest.unlink()
            dst = sqlite3.connect(str(dest))
            try:
                with dst:
                    src.backup(dst)
            finally:
                dst.close()
    finally:
        src.close()


def _db_summary(path: Path) -> dict:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        out = {"tables": sorted(tables)}
        if "owners" in tables:
            out["logins"] = [r[0] for r in con.execute("SELECT name FROM owners ORDER BY name")]
        if "frames_enc" in tables:
            out["saved_tables"] = con.execute("SELECT COUNT(*) FROM frames_enc").fetchone()[0]
        if "meta" in tables:
            out["settings"] = con.execute("SELECT COUNT(*) FROM meta").fetchone()[0]
        return out
    finally:
        con.close()


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# -------------------------------------------------------------------- make --
def make_backup(passphrase: str, repeat: str | None = None, *, now: dt.datetime | None = None) -> tuple[bytes, dict]:
    """(encrypted file bytes, manifest). The manifest holds no secrets."""
    from . import APP_VERSION

    check_passphrase(passphrase, repeat)
    now = now or _ist_now()
    with tempfile.TemporaryDirectory(prefix="lakshya-bak-") as tmp:
        snap = Path(tmp) / DB_NAME
        snapshot_db(snap)
        db = snap.read_bytes()
        summary = _db_summary(snap)
    files = {DB_NAME: db}
    if not key_from_env():
        kf = key_file()
        if not kf.exists():
            raise BackupError("The encryption key file is missing — without it a backup can't be read.")
        files[KEY_NAME] = kf.read_bytes().strip()
    manifest = {
        "format": FORMAT, "app": "Lakshya", "app_version": APP_VERSION, "created": now.isoformat(),
        "key": "file" if KEY_NAME in files else "LAKSHYA_SECRET_KEY setting (not in the file)",
        "files": {n: {"sha256": _sha(b), "bytes": len(b)} for n, b in files.items()},
        "logins": len(summary.get("logins", [])), "saved_tables": summary.get("saved_tables", 0),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr(MANIFEST, json.dumps(manifest, indent=2))
        for n, b in files.items():
            z.writestr(n, b)
    return encrypt(buf.getvalue(), passphrase), manifest


# -------------------------------------------------------------------- open --
def _key_reads(db_path: Path, key: bytes) -> bool | None:
    """True/False: whether key decrypts a stored table; None when there is nothing encrypted to test."""
    from cryptography.fernet import Fernet, InvalidToken

    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT payload FROM frames_enc LIMIT 1").fetchone()
    except sqlite3.Error:
        row = None
    finally:
        con.close()
    if not row or not row[0]:
        return None
    try:
        Fernet(key).decrypt(str(row[0]).encode("ascii"))
        return True
    except (InvalidToken, ValueError, TypeError):
        return False


def open_backup(blob: bytes, passphrase: str) -> Contents:
    """Decrypt and check a backup completely, without changing anything. Raises BackupError."""
    plain = decrypt(blob, passphrase)
    try:
        z = zipfile.ZipFile(io.BytesIO(plain))
    except zipfile.BadZipFile:
        raise BackupError("The backup opened but its contents are damaged.") from None
    with z:
        infos = z.infolist()
        names = [i.filename for i in infos]
        bad = [n for n in names if n not in ALLOWED]
        if bad or len(set(names)) != len(names):
            raise BackupError("The backup holds unexpected files — it wasn't made by Lakshya; not restored.")
        if sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise BackupError("The backup would unpack to more than 2 GB — not restored.")
        if MANIFEST not in names or DB_NAME not in names:
            raise BackupError("The backup is missing its database or manifest — not restored.")
        try:
            manifest = json.loads(z.read(MANIFEST))
        except (ValueError, UnicodeDecodeError):
            raise BackupError("The backup's manifest is damaged — not restored.") from None
        if not isinstance(manifest, dict) or manifest.get("app") != "Lakshya":
            raise BackupError("The backup's manifest isn't Lakshya's — not restored.")
        if int(manifest.get("format") or 0) > FORMAT:
            raise BackupError("This backup was made by a newer Lakshya — update the app first, then restore.")
        data = {n: z.read(n) for n in names if n != MANIFEST}
    listed = manifest.get("files") or {}
    for n, b in data.items():
        want = (listed.get(n) or {}).get("sha256")
        if not want or want != _sha(b):
            raise BackupError(f"{n} in the backup doesn't match its checksum (damaged) — not restored.")
    db, key = data[DB_NAME], data.get(KEY_NAME)
    with tempfile.TemporaryDirectory(prefix="lakshya-chk-") as tmp:
        p = Path(tmp) / DB_NAME
        p.write_bytes(db)
        try:
            con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
            try:
                ok = con.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                con.close()
        except sqlite3.Error:
            ok = "unreadable"
        if ok != "ok":
            raise BackupError("The database in the backup failed SQLite's integrity check — not restored.")
        summary = _db_summary(p)
        missing = REQUIRED_TABLES - set(summary["tables"])
        if missing:
            raise BackupError("The database in the backup is missing Lakshya's tables — not restored.")
        # the key that will be in force after the restore must read the data
        if key_from_env():
            use, where = _current_key(), "this server's LAKSHYA_SECRET_KEY setting"
        elif key is not None:
            use, where = key, "the key in the backup"
        else:
            use, where = (key_file().read_bytes().strip() if key_file().exists() else b""), "this server's key file"
        reads = _key_reads(p, use) if use else False
        if reads is False:
            raise BackupError(
                f"The data in the backup can't be read with {where}."
                + (" The backup was made on a server whose key is in the LAKSHYA_SECRET_KEY setting — set the same "
                   "value here first." if key is None else
                   " This server takes its key from the LAKSHYA_SECRET_KEY setting — remove that setting (so the "
                   "backup's key file is used) and try again." if key_from_env() else ""))
    summary.update(db_bytes=len(db), key_included=key is not None, created=manifest.get("created"),
                   app_version=manifest.get("app_version"))
    return Contents(manifest=manifest, db=db, key=key, summary=summary)


# ----------------------------------------------------------------- restore --
def _copy_into_live(src: Path, live: Path) -> None:
    """Overwrite the live database with src using SQLite's online-backup API (waits for readers)."""
    live.parent.mkdir(parents=True, exist_ok=True)
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    d = sqlite3.connect(str(live), timeout=30)
    try:
        s.backup(d)
        d.commit()
    finally:
        s.close()
        d.close()


def _write_key(key: bytes) -> None:
    kf = key_file()
    kf.parent.mkdir(parents=True, exist_ok=True)
    tmp = kf.with_name(kf.name + ".new")
    tmp.write_bytes(key)
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    os.replace(tmp, kf)


def reset_caches() -> None:
    """Forget the cached key and database engine, so the next call reads the restored ones (and runs the
    column upgrades on an older backup)."""
    from . import crypto

    crypto._fernets.clear()
    store = _store()
    eng = store._engines.pop(store.db_url(), None)
    if eng is not None:
        eng.dispose()


def safety_copy(tag: str = "before-restore") -> Path:
    """Copy the current database and key into <data dir>/backups/<tag>-<time>/ (newest KEEP_COPIES kept)."""
    root = copies_dir()
    root.mkdir(parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    dest = root / f"{tag}-{_ist_now():%Y%m%d-%H%M%S}"
    n = 1
    while dest.exists():
        dest = root / f"{tag}-{_ist_now():%Y%m%d-%H%M%S}-{n}"
        n += 1
    dest.mkdir(mode=0o700)
    live = sqlite_path()
    if live is not None and live.exists():
        snapshot_db(dest / DB_NAME)
    if key_file().exists():
        shutil.copy2(key_file(), dest / KEY_NAME)
        try:
            (dest / KEY_NAME).chmod(0o600)
        except OSError:
            pass
    old = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in old[KEEP_COPIES:]:
        shutil.rmtree(p, ignore_errors=True)
    return dest


def copies() -> list[Path]:
    """Server-side copies kept before each restore, newest first."""
    root = copies_dir()
    if not root.exists():
        return []
    return sorted((p for p in root.iterdir() if p.is_dir() and (p / DB_NAME).exists()),
                  key=lambda p: p.stat().st_mtime, reverse=True)


def _apply(db_path: Path, key: bytes | None) -> bool:
    """Put db_path (and key) live. Returns whether the key changed."""
    store = _store()
    live = sqlite_path()
    if live is None:
        raise BackupError("This server keeps its data in another database (LAKSHYA_DB_URL) — restore it with "
                          "that database's own tools.")
    old_key = key_file().read_bytes().strip() if key_file().exists() else None
    with store._write_lock:
        _copy_into_live(db_path, live)
        changed = False
        if key is not None and not key_from_env() and key.strip() != old_key:
            _write_key(key.strip())
            changed = True
        reset_caches()
    return changed


def restore(contents: Contents) -> dict:
    """Replace the live data with a checked backup. A copy of the current data is kept first, and put back
    if anything fails. Returns {"copy": path of that copy, "key_changed": bool}."""
    if sqlite_path() is None:
        raise BackupError("This server keeps its data in another database (LAKSHYA_DB_URL) — restore it with "
                          "that database's own tools.")
    copy = safety_copy("before-restore")
    with tempfile.TemporaryDirectory(prefix="lakshya-rst-") as tmp:
        p = Path(tmp) / DB_NAME
        p.write_bytes(contents.db)
        try:
            changed = _apply(p, contents.key)
        except Exception as exc:  # noqa: BLE001 - put the old data back, then report
            try:
                _rollback(copy)
            except Exception:  # noqa: BLE001
                raise BackupError(f"The restore failed ({type(exc).__name__}) and the old data couldn't be put back "
                                  f"automatically. A copy of it is on the server at {copy}.") from exc
            raise BackupError(f"The restore failed ({type(exc).__name__}: {exc}); nothing was changed — the old data "
                              "is back in place.") from exc
    return {"copy": str(copy), "key_changed": changed}


def _rollback(copy: Path) -> None:
    key = (copy / KEY_NAME).read_bytes() if (copy / KEY_NAME).exists() else None
    _apply(copy / DB_NAME, key)


def undo_last() -> dict:
    """Put back the data as it was before the last restore (itself kept as a copy first)."""
    got = copies()
    if not got:
        raise BackupError("There is no earlier copy to go back to.")
    src = got[0]
    copy = safety_copy("before-undo")
    key = (src / KEY_NAME).read_bytes() if (src / KEY_NAME).exists() else None
    changed = _apply(src / DB_NAME, key)
    return {"restored_from": str(src), "copy": str(copy), "key_changed": changed}


# --------------------------------------------------------------------- CLI --
def _describe(c: Contents) -> str:
    s = c.summary
    when = s.get("created") or "?"
    return (f"Made on {when[:16].replace('T', ' ')} by Lakshya v{s.get('app_version', '?')}\n"
            f"Logins ({len(s.get('logins', []))}): {', '.join(s.get('logins', [])) or '—'}\n"
            f"Saved tables: {s.get('saved_tables', 0)} · settings: {s.get('settings', 0)} · "
            f"database {s.get('db_bytes', 0) / 1024 / 1024:.1f} MB · key included: "
            f"{'yes' if s.get('key_included') else 'no'}")


def main(argv: list[str] | None = None) -> int:
    import argparse
    import getpass
    import sys

    ap = argparse.ArgumentParser(prog="python -m core.backup", description="Lakshya backup and restore.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make", help="write a passphrase-locked backup file")
    m.add_argument("file", nargs="?", help=f"output file (default: {backup_filename()})")
    c = sub.add_parser("check", help="dry run: show what a backup holds, change nothing")
    c.add_argument("file")
    r = sub.add_parser("restore", help="replace this server's data with a backup (stop the app first)")
    r.add_argument("file")
    r.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "make":
            pw = getpass.getpass("Passphrase for the backup: ")
            pw2 = getpass.getpass("Repeat the passphrase: ")
            blob, man = make_backup(pw, pw2)
            out = Path(a.file or backup_filename())
            out.write_bytes(blob)
            try:
                out.chmod(0o600)
            except OSError:
                pass
            print(f"Backup written: {out} ({len(blob) / 1024 / 1024:.1f} MB, {man['logins']} logins). Keep the "
                  "passphrase safe — without it the file can't be opened.")
            return 0
        blob = Path(a.file).read_bytes()
        contents = open_backup(blob, getpass.getpass("Passphrase of the backup: "))
        print("Backup checked — everything in it is intact.\n" + _describe(contents))
        if a.cmd == "check":
            print("Dry run: nothing was changed.")
            return 0
        if not a.yes:
            ans = input("This REPLACES all data on this server with the backup. Type RESTORE to continue: ")
            if ans.strip() != "RESTORE":
                print("Not restored.")
                return 1
        res = restore(contents)
        print(f"Restored. The previous data was kept at {res['copy']}."
              + (" The encryption key was replaced too." if res["key_changed"] else ""))
        print("If you stopped the app for this, start it again: sudo systemctl start lakshya")
        return 0
    except BackupError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"Error: file not found: {exc.filename}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["make_backup", "open_backup", "restore", "undo_last", "copies", "safety_copy", "backup_filename",
           "check_passphrase", "BackupError", "Contents", "EXT", "MIN_PASSPHRASE"]
