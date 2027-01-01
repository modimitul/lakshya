"""Backup & restore: download the whole environment to your laptop (passphrase-locked) and restore it —
on this server or on a new one after a crash. Administrator only. See core/backup.py."""

import hashlib

import pandas as pd
import streamlit as st

from core import backup, state

st.title("Backup & restore")

if not state.is_admin():
    st.info("Only the administrator can take or restore backups.")
    st.stop()

for _flash in st.session_state.pop("backup_flash", []):
    st.success(_flash)

if backup.sqlite_path() is None:
    st.warning("This server keeps its data in another database (set in LAKSHYA_DB_URL) — back that up with its own "
               "tools. This page handles Lakshya's built-in database.")
    st.stop()


def _mb(n) -> str:
    n = float(n or 0)
    return f"{n / 1024 / 1024:,.1f} MB" if n >= 1024 * 1024 else f"{n / 1024:,.0f} KB"


def _when(iso) -> str:
    t = pd.to_datetime(iso, errors="coerce")
    return f"{t:%d-%b-%Y %H:%M}" if pd.notna(t) else "—"


# ----------------------------------------------------------------- download --
st.subheader("1 · Download a backup to your laptop")
st.markdown(
    "One file with **everything**: every login and password, all books and dashboards, settings, the stock "
    "list, synced prices and the saved broker token — plus the encryption key that reads them. Take one before "
    "each update and every week or so.")
st.caption(
    f"The file is locked with a passphrase you choose (at least {backup.MIN_PASSPHRASE} characters). Nobody — "
    "you included — can open it without that passphrase, and it can't be recovered, so write it down somewhere "
    "safe (not in the same folder as the file). Keep the file private: it holds your financial records.")
with st.form("backup_make", clear_on_submit=True, border=True):
    c1, c2 = st.columns(2)
    pw1 = c1.text_input("Passphrase", type="password", placeholder="e.g. a short sentence only you know")
    pw2 = c2.text_input("Repeat the passphrase", type="password")
    make = st.form_submit_button("Prepare backup", type="primary")
if make:
    try:
        with st.spinner("Taking a snapshot of the database and locking it…"):
            blob, man = backup.make_backup(pw1, pw2)
        st.session_state["backup_ready"] = {"name": backup.backup_filename(), "data": blob, "manifest": man}
    except backup.BackupError as exc:
        st.session_state.pop("backup_ready", None)
        st.error(str(exc))
ready = st.session_state.get("backup_ready")
if ready:
    man = ready["manifest"]
    st.success(f"Ready: **{ready['name']}** ({_mb(len(ready['data']))}) — {man.get('logins', 0)} login(s), "
               f"{man.get('saved_tables', 0)} saved tables"
               + ("" if str(man.get("key", "")).startswith("file") else
                  " · the key comes from the server's LAKSHYA_SECRET_KEY setting and is **not** in the file — "
                  "keep that value too") + ".")
    st.download_button("⬇️ Download the backup", data=ready["data"], file_name=ready["name"],
                       mime="application/octet-stream", type="primary", on_click="ignore", key="backup_download")

st.divider()

# ------------------------------------------------------------------ restore --
st.subheader("2 · Restore from a backup")
st.markdown(
    "Replaces **all data on this server** with the backup — logins, books, settings, everything. A copy of the "
    "current data is kept on the server first, so a restore can be undone (section 3).")
st.caption("Only restore files you made yourself with this page. Ask anyone else using Lakshya to close it while "
           "you restore — you'll be asked to log in again afterwards.")
kept = backup.copies()
# a fresh upload box after every restore or undo (the newest copy's name changes each time)
up = st.file_uploader("Backup file (.lakshya-backup)", key=f"restore_file_{kept[0].name if kept else 0}",
                      max_upload_size=300,
                      help="The file you downloaded in section 1 (from this server or an earlier one).")
checked = st.session_state.get("restore_checked")
if up is None:
    st.session_state.pop("restore_checked", None)
    checked = None
else:
    raw = up.getvalue()
    fid = hashlib.sha256(raw).hexdigest()
    if checked and checked.get("fid") != fid:
        st.session_state.pop("restore_checked", None)
        checked = None
    if checked is None:
        with st.form("restore_check", border=False):
            pw = st.text_input("Passphrase of this backup", type="password")
            go = st.form_submit_button("Check this backup", type="primary")
        if go:
            try:
                with st.spinner("Unlocking and checking every part of the backup…"):
                    contents = backup.open_backup(raw, pw)
                st.session_state["restore_checked"] = {"fid": fid, "contents": contents}
                st.rerun()
            except backup.BackupError as exc:
                st.error(str(exc))
if checked:
    s = checked["contents"].summary
    st.success("Backup unlocked and checked — every file matches its checksum and the database is intact.")
    st.dataframe(pd.DataFrame({
        "": ["Made on", "Made by", "Logins", "Saved tables · settings", "Database", "Encryption key"],
        "This backup": [_when(s.get("created")), f"Lakshya v{s.get('app_version', '?')}",
                        f"{len(s.get('logins', []))}: " + ", ".join(s.get("logins", [])),
                        f"{s.get('saved_tables', 0)} · {s.get('settings', 0)}", _mb(s.get("db_bytes")),
                        "included" if s.get("key_included") else "not in the file (server setting)"],
    }), hide_index=True, width="stretch")
    sure = st.checkbox("I understand this replaces all data on this server with this backup", key="restore_sure")
    if st.button("Restore now", type="primary", disabled=not sure, key="restore_go"):
        try:
            with st.spinner("Restoring…"):
                res = backup.restore(checked["contents"])
        except backup.BackupError as exc:
            st.error(str(exc))
        else:
            st.cache_data.clear()
            st.cache_resource.clear()
            for k in ("restore_checked", "restore_sure", "backup_ready"):
                st.session_state.pop(k, None)
            msg = (f"Restored the backup made on {_when(s.get('created'))}. The data from before is kept on the "
                   "server (section 3 can put it back).")
            state.after_restore(msg)
            st.rerun()

st.divider()

# ---------------------------------------------------------------------- undo --
st.subheader("3 · Undo a restore")
kept = backup.copies()
if not kept:
    st.caption("No restore has been done on this server yet. A copy of the data is kept here before each restore "
               f"(newest {backup.KEEP_COPIES}).")
else:
    st.caption(f"Copies of the data as it was before each restore or undo (newest {backup.KEEP_COPIES} are kept, "
               "on this server only).")
    st.dataframe(pd.DataFrame({
        "Copy": [p.name for p in kept],
        "Taken": [f"{pd.Timestamp(p.stat().st_mtime, unit='s', tz='UTC').tz_convert('Asia/Kolkata'):%d-%b-%Y %H:%M}"
                  for p in kept],
        "Size": [_mb((p / backup.DB_NAME).stat().st_size) for p in kept]}), hide_index=True, width="stretch")
    u1, u2 = st.columns([3, 1])
    sure_u = u1.checkbox(f"Put back the newest copy ({kept[0].name}) — replaces the current data", key="undo_sure")
    if u2.button("Undo", disabled=not sure_u, key="undo_go", width="stretch"):
        try:
            res = backup.undo_last()
        except backup.BackupError as exc:
            st.error(str(exc))
        else:
            st.cache_data.clear()
            st.cache_resource.clear()
            st.session_state.pop("undo_sure", None)
            state.after_restore(f"Put back the data from {kept[0].name}.")
            st.rerun()

st.divider()
with st.expander("If the server itself is lost — setting up a new one from a backup"):
    st.markdown(
        """
1. In AWS Lightsail create a new **Ubuntu** instance in Mumbai, attach a static IP and open the same port as
   before (TCP 8501, or 80 + 443 with a domain).
2. On your laptop, in the folder with the files:
   ```
   scp lakshya.zip lakshya-backup-<date>.lakshya-backup ubuntu@<new-ip>:~/
   ssh ubuntu@<new-ip>
   unzip -o ~/lakshya.zip -d ~/ && ZIP_PATH=~/lakshya.zip APP_PASSWORD='your-password' bash ~/lakshya/deploy/setup-lightsail.sh
   ```
3. Restore — **either** open the app, log in as the administrator with the `APP_PASSWORD`, go to
   **Settings → Backup & restore** and use section 2; **or**, still in the SSH window:
   ```
   bash ~/lakshya/deploy/restore-lakshya.sh ~/lakshya-backup-<date>.lakshya-backup
   ```
4. Log in with your usual login (it came back with the backup).
5. If the server's IP address changed: in the Kotak Neo app → **Trade API**, add the new IP to the whitelisted
   IPs, then press **Test** in Scans → 🔄 Daily sync.
""")
    st.caption("Server-side copies: `bash ~/lakshya/deploy/backup-lakshya.sh` still keeps dated copies in "
               "~/lakshya-backups on the server itself — useful, but they are lost with the server. The file from "
               "section 1 is the one that survives a crash.")
