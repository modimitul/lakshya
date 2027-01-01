"""Last strikes typed by hand — for a stock and month whose NSE prices are not loaded (Kotak Neo had none,
or is not connected). Shared by every owner; the loaded NSE prices always win over these."""

from __future__ import annotations

import datetime as dt

import pandas as pd

from . import store

SHARED = "_shared"
JSON = "last_strikes"


def _key(stock: str, expiry: dt.date) -> str:
    return f"{str(stock).strip().upper()}|{pd.Timestamp(expiry).date().isoformat()}"


def get(stock: str, expiry: dt.date) -> dict:
    """{'put': (strike, premium|nan) or None, 'call': ..., 'at': iso} typed for this stock and month."""
    e = (store.load_json(SHARED, JSON, {}) or {}).get(_key(stock, expiry)) or {}
    out = {"at": e.get("at")}
    for side in ("put", "call"):
        k = pd.to_numeric(e.get(side), errors="coerce")
        p = pd.to_numeric(e.get(f"{side}_premium"), errors="coerce")
        out[side] = (float(k), float(p) if pd.notna(p) and p > 0 else float("nan")) if pd.notna(k) and k > 0 else None
    return out


def save(stock: str, expiry: dt.date, *, put=None, put_premium=None, call=None, call_premium=None) -> None:
    d = store.load_json(SHARED, JSON, {}) or {}
    e = {"at": pd.Timestamp.now().isoformat()}
    for side, k, p in (("put", put, put_premium), ("call", call, call_premium)):
        kv, pv = pd.to_numeric(k, errors="coerce"), pd.to_numeric(p, errors="coerce")
        if pd.notna(kv) and kv > 0:
            e[side] = float(kv)
            if pd.notna(pv) and pv > 0:
                e[f"{side}_premium"] = float(pv)
    key = _key(stock, expiry)
    if len(e) > 1:
        d[key] = e
    else:
        d.pop(key, None)
    # months that have expired are dropped
    today = pd.Timestamp.now().date()
    d = {k: v for k, v in d.items() if pd.to_datetime(k.split("|")[-1], errors="coerce") is not pd.NaT
         and pd.to_datetime(k.split("|")[-1]).date() >= today}
    store.save_json(SHARED, JSON, d)


def clear(stock: str, expiry: dt.date) -> None:
    save(stock, expiry)


__all__ = ["get", "save", "clear"]
