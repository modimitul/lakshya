"""F&O lot sizes (shares per lot), shared by every owner.

Where a lot size comes from, best first:
1. **typed by you** — in the strategy builder or Stocks Management → F&O stocks (kept until you clear it);
2. **the synced NSE prices** for that stock and month (Kotak Neo / Upstox sync saves the lot with the chain);
3. **saved earlier from Kotak Neo / Upstox** (the evening sync and "Fetch lot sizes" keep them here);
4. **asked from Kotak Neo now** (one quick call, when its token is saved) — then saved for next time.
NSE revises lot sizes a few times a year; the evening sync refreshes them.
"""

from __future__ import annotations

import pandas as pd

from . import store

SHARED = "_shared"
LOTS_JSON = "lot_sizes"
YOU = "you"


def all_lots() -> dict:
    return store.load_json(SHARED, LOTS_JSON, {}) or {}


def _key(stock: str) -> str:
    return str(stock).strip().upper()


def get(stock: str) -> tuple[float, str]:
    """(lot, source) saved for a stock, or (nan, '')."""
    e = all_lots().get(_key(stock)) or {}
    v = pd.to_numeric(e.get("lot"), errors="coerce")
    return (float(v), str(e.get("src") or "")) if pd.notna(v) and v > 0 else (float("nan"), "")


def set_lot(stock: str, lot, src: str = YOU) -> None:
    """Save a lot size. Yours (src=YOU) sits over the broker's, which is kept to go back to."""
    v = pd.to_numeric(lot, errors="coerce")
    if pd.isna(v) or v <= 0:
        return
    d = all_lots()
    k = _key(stock)
    e = dict(d.get(k) or {})
    n = int(round(float(v)))
    now = pd.Timestamp.now().isoformat()
    if src == YOU:
        e.update(lot=n, src=YOU, at=now)
    else:
        e = {"lot": n, "src": src, "at": now, "broker_lot": n, "broker_src": src}
    d[k] = e
    store.save_json(SHARED, LOTS_JSON, d)


def clear(stock: str) -> None:
    """Forget a lot size you typed (back to the broker's, if one was saved); a broker's one is removed."""
    d = all_lots()
    k = _key(stock)
    e = d.get(k)
    if e is None:
        return
    if e.get("src") == YOU and e.get("broker_lot"):
        d[k] = {"lot": e["broker_lot"], "src": e.get("broker_src") or "saved", "at": e.get("at"),
                "broker_lot": e["broker_lot"], "broker_src": e.get("broker_src")}
    else:
        d.pop(k, None)
    store.save_json(SHARED, LOTS_JSON, d)


def remember_many(lots: dict, src: str) -> int:
    """Save broker lot sizes {stock: lot}. One you typed stays in use (the broker's is kept behind it).
    Returns how many lot sizes in use changed."""
    d = all_lots()
    n = 0
    dirty = False
    for stock, lot in (lots or {}).items():
        v = pd.to_numeric(lot, errors="coerce")
        if pd.isna(v) or v <= 0:
            continue
        k = _key(stock)
        m = int(round(float(v)))
        e = dict(d.get(k) or {})
        if e.get("broker_lot") != m or e.get("broker_src") != src:
            e.update(broker_lot=m, broker_src=src)
            dirty = True
        if e.get("src") != YOU and (e.get("lot") != m or e.get("src") != src):
            e.update(lot=m, src=src, at=pd.Timestamp.now().isoformat())
            n += 1
            dirty = True
        d[k] = e
    if dirty:
        store.save_json(SHARED, LOTS_JSON, d)
    return n


def from_kotak(stock: str, stock_list: pd.DataFrame | None = None, http=None, quick: bool = True) -> float:
    """Ask Kotak Neo for a stock's lot size (expiries, then a narrow chain of the nearest one) and save it.
    Returns nan when there is no token or Kotak cannot answer."""
    from . import kotak

    if not kotak.has_token():
        return float("nan")
    sym = kotak.symbol_for(stock, stock_list)
    try:
        emap = kotak.fetch_expiry_map(sym, http=http, quick=quick)
        if not emap:
            return float("nan")
        first = min(emap)
        _t, info = kotak.fetch_chain(sym, first, http=http, count=10, quick=quick, raw_expiry=emap[first],
                                     nearest=True)
    except kotak.KotakError:
        return float("nan")
    lot = info.get("lot", float("nan"))
    if lot == lot and lot > 0:
        remember_many({stock: lot}, kotak.SOURCE)
        return float(lot)
    return float("nan")


def best(stock: str, *, chain_lot=None, stock_list: pd.DataFrame | None = None, live: bool = True,
         http=None) -> tuple[float, str]:
    """(lot, where it came from) by the order in the module notes; (nan, '') when nobody knows."""
    saved, src = get(stock)
    if src == YOU:
        return saved, "typed by you"
    c = pd.to_numeric(chain_lot, errors="coerce")
    if pd.notna(c) and c > 0:
        if saved != float(c):
            remember_many({stock: c}, "synced NSE prices")
        return float(c), "synced NSE prices"
    if saved == saved:
        return saved, src or "saved"
    if live:
        v = from_kotak(stock, stock_list, http=http, quick=True)
        if v == v:
            return v, "Kotak Neo (just now)"
    return float("nan"), ""


__all__ = ["all_lots", "get", "set_lot", "clear", "remember_many", "from_kotak", "best", "YOU"]
