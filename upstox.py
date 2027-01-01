"""Daily sync of real NSE option prices from Upstox (read-only Analytics Token).

How it works
- The person generates a free **Analytics Token** on Upstox's Developer Apps page (Analytics tab).
  It is read-only (cannot place orders), valid for one year and needs no daily login. It is pasted into
  Lakshya once and stored **encrypted** on the server (core/crypto); it is never shown again.
- Upstox's public instruments file (NSE.json.gz) maps each F&O underlying symbol to the
  ``underlying_key`` the option-chain call needs (``NSE_EQ|<ISIN>`` for stocks, ``NSE_INDEX|…`` for
  indices) and lists its expiries. The map is cached in the database and refreshed weekly.
- For every F&O stock in the scans and each expiry month shown, ``GET /v2/option/chain`` returns
  every strike with last traded price, bid, ask and IV for calls and puts, plus the spot. The rows are
  saved in the same table as uploaded screenshots/CSVs, so every scan uses them.

Endpoints and response fields follow Upstox's API documentation (Put/Call Option Chain, Instruments,
Analytics Token). This module could not be run against Upstox from the build machine (no network
access there); the tests use recorded-shape fake responses, and the Scans page has a **Test** button that
checks one call against the real API.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import logging
import time

import pandas as pd

from . import crypto, option_sync, store
from .chain_reader import CHAIN_COLUMNS

log = logging.getLogger(__name__)

INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
CHAIN_URL = "https://api.upstox.com/v2/option/chain"
SHARED = "_shared"
SETTINGS_JSON = "upstox_settings"
SOURCE = "Upstox"
MAP_FRAME = "upstox_instruments"
MAP_MAX_AGE_DAYS = 7
TIMEOUT = 20
RETRIES = 3

INDEX_SYMBOLS = option_sync.INDEX_SYMBOLS


class UpstoxError(RuntimeError):
    """Shown to the person (no token or secrets in the message)."""


# ------------------------------------------------------------------ token --
def settings() -> dict:
    return store.load_json(SHARED, SETTINGS_JSON, {}) or {}


def has_token() -> bool:
    return bool(settings().get("token_enc"))


def save_token(token: str) -> None:
    token = (token or "").strip()
    if len(token) < 20:
        raise UpstoxError("That doesn't look like an Upstox token — copy the whole token from the Analytics tab.")
    s = settings()
    s.update({"token_enc": crypto.encrypt_bytes(token.encode()), "saved_at": pd.Timestamp.now().isoformat()})
    store.save_json(SHARED, SETTINGS_JSON, s)


def clear_token() -> None:
    s = settings()
    for k in ("token_enc", "saved_at"):
        s.pop(k, None)
    store.save_json(SHARED, SETTINGS_JSON, s)


def _token() -> str:
    enc = settings().get("token_enc")
    if not enc:
        raise UpstoxError("No Upstox token saved yet.")
    try:
        return crypto.decrypt_bytes(enc).decode()
    except Exception as exc:  # noqa: BLE001
        raise UpstoxError("The saved Upstox token can't be read (was the server's key file replaced?). "
                          "Paste the token again.") from exc


def record_sync(summary: dict) -> None:
    s = settings()
    s["last_sync"] = {k: v for k, v in summary.items() if k in ("at", "ok", "failed", "months", "rows", "error")}
    store.save_json(SHARED, SETTINGS_JSON, s)


# ------------------------------------------------------------------- http --
def _get(http, url: str, *, params=None, headers=None, raw: bool = False):
    """GET with retries and backoff on timeouts, 429 and 5xx. 401/403 raise at once."""
    import requests

    http = http or requests
    delay = 1.0
    last = None
    for attempt in range(RETRIES):
        try:
            r = http.get(url, params=params, headers=headers, timeout=TIMEOUT)
        except Exception as exc:  # noqa: BLE001 - network error: retry
            last = exc
            time.sleep(delay)
            delay *= 2
            continue
        code = getattr(r, "status_code", 200)
        if code in (401, 403):
            raise UpstoxError("Upstox refused the token (expired or revoked?). Generate a new Analytics Token "
                              "on Upstox's Developer Apps page and paste it again.")
        if code == 429 or code >= 500:
            last = UpstoxError(f"Upstox answered {code}")
            time.sleep(delay * (2 if code == 429 else 1))
            delay *= 2
            continue
        if code >= 400:
            try:
                msg = r.json().get("errors", [{}])[0].get("message", "")
            except Exception:  # noqa: BLE001
                msg = ""
            raise UpstoxError(f"Upstox answered {code}" + (f": {msg}" if msg else ""))
        return r.content if raw else r.json()
    raise UpstoxError(f"Couldn't reach Upstox after {RETRIES} tries ({last}).")


# ------------------------------------------------------------- instruments --
def _iter_array(text: str):
    """Objects of a top-level JSON array, one at a time (the file is large; this keeps memory low)."""
    dec = json.JSONDecoder()
    i = text.find("[") + 1
    n = len(text)
    while i < n:
        while i < n and text[i] in " \r\n\t,":
            i += 1
        if i >= n or text[i] == "]":
            return
        obj, i = dec.raw_decode(text, i)
        yield obj


def parse_instruments(raw_gz: bytes) -> pd.DataFrame:
    """underlying_symbol, underlying_key, expiry (date), lot_size for every NSE F&O option."""
    try:
        text = gzip.decompress(raw_gz).decode("utf-8")
    except OSError:
        text = raw_gz.decode("utf-8")
    seen = {}
    for o in _iter_array(text):
        if o.get("segment") != "NSE_FO" or o.get("instrument_type") not in ("CE", "PE"):
            continue
        sym = str(o.get("underlying_symbol") or o.get("asset_symbol") or "").upper()
        key = o.get("underlying_key") or o.get("asset_key")
        exp = o.get("expiry")
        if not sym or not key or exp is None:
            continue
        try:
            e = pd.Timestamp(int(exp), unit="ms", tz="UTC").tz_convert("Asia/Kolkata").date()
        except (TypeError, ValueError):
            e = pd.to_datetime(exp, errors="coerce")
            e = e.date() if pd.notna(e) else None
        if e is None:
            continue
        seen[(sym, e)] = (key, o.get("lot_size"))
    rows = [{"symbol": s, "underlying_key": k, "expiry": pd.Timestamp(e), "lot_size": lot}
            for (s, e), (k, lot) in seen.items()]
    return pd.DataFrame(rows, columns=["symbol", "underlying_key", "expiry", "lot_size"])


def instrument_map(http=None, force: bool = False) -> pd.DataFrame:
    """The cached underlying map, refreshed from Upstox's instruments file when older than a week."""
    cached = store.load_frame(SHARED, MAP_FRAME)
    s = settings()
    fresh = s.get("map_at") and (pd.Timestamp.now() - pd.Timestamp(s["map_at"])).days < MAP_MAX_AGE_DAYS
    if cached is not None and not cached.empty and fresh and not force:
        return cached
    raw = _get(http, INSTRUMENTS_URL, raw=True)
    m = parse_instruments(raw)
    if m.empty:
        raise UpstoxError("Upstox's instruments file had no F&O options in it.")
    store.save_frame(SHARED, MAP_FRAME, m)
    s = settings()
    s["map_at"] = pd.Timestamp.now().isoformat()
    store.save_json(SHARED, SETTINGS_JSON, s)
    return m


symbol_for = option_sync.symbol_for


def listed_expiry(m: pd.DataFrame, symbol: str, month_expiry: dt.date) -> dt.date | None:
    """The contract's real expiry in the same calendar month (the monthly one = the last that month)."""
    e = pd.to_datetime(m.loc[m["symbol"] == symbol, "expiry"], errors="coerce").dt.date
    same = sorted(x for x in e if x.year == month_expiry.year and x.month == month_expiry.month)
    return same[-1] if same else None


# ------------------------------------------------------------------ chain --
def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return float("nan")
    return f if f > 0 else float("nan")       # 0 = no trade / no quote


def parse_chain(payload: dict) -> tuple[pd.DataFrame, float]:
    """(table in CHAIN_COLUMNS, spot) from a /v2/option/chain response."""
    data = (payload or {}).get("data") or []
    rows, spot = [], float("nan")
    for d in data:
        k = _num(d.get("strike_price"))
        if k != k:
            continue
        if spot != spot:
            spot = _num(d.get("underlying_spot_price"))
        rec = {"strike": k}
        for side, pre in (("call_options", "c"), ("put_options", "p")):
            md = (d.get(side) or {}).get("market_data") or {}
            gk = (d.get(side) or {}).get("option_greeks") or {}
            rec[f"{pre}_ltp"] = _num(md.get("ltp"))
            rec[f"{pre}_bid"] = _num(md.get("bid_price"))
            rec[f"{pre}_ask"] = _num(md.get("ask_price"))
            rec[f"{pre}_iv"] = _num(gk.get("iv"))
        rows.append(rec)
    t = pd.DataFrame(rows, columns=CHAIN_COLUMNS)
    return t.sort_values("strike").drop_duplicates("strike").reset_index(drop=True), spot


def fetch_chain(underlying_key: str, expiry: dt.date, *, token: str | None = None, http=None):
    payload = _get(http, CHAIN_URL, params={"instrument_key": underlying_key, "expiry_date": expiry.isoformat()},
                   headers={"Accept": "application/json", "Authorization": f"Bearer {token or _token()}"})
    if isinstance(payload, dict) and payload.get("status") not in (None, "success"):
        raise UpstoxError(f"Upstox: {payload.get('status')}")
    return parse_chain(payload)


# ------------------------------------------------------------------- sync --
def sync(stocks: list[str], months: list[dt.date], *, stock_list: pd.DataFrame | None = None, http=None,
         pause: float = 0.35, dry_run: bool = False, today: dt.date | None = None, progress=None, record: bool = True) -> dict:
    """Fetch every stock's option chain for each month and save it (replacing earlier rows for the same
    stock and month, whatever their source). Returns {ok, failed, rows, months, at}."""
    token = _token()
    now = pd.Timestamp.now()
    today = today or now.date()
    m = instrument_map(http=http)
    syms = set(m["symbol"])
    frames, ok, failed = [], [], {}
    jobs = [(s, e) for s in stocks for e in months]
    for i, (stock, month) in enumerate(jobs):
        if progress:
            progress(i, len(jobs), stock)
        sym = symbol_for(stock, stock_list)
        if sym not in syms:
            failed[stock] = f"{sym} has no options listed on Upstox"
            continue
        le = listed_expiry(m, sym, month)
        if le is None:
            failed[f"{stock} {month:%b}"] = f"No {month:%b-%Y} contract listed"
            continue
        key = str(m.loc[m["symbol"] == sym, "underlying_key"].iloc[0])
        try:
            table, spot = fetch_chain(key, le, token=token, http=http)
        except UpstoxError as exc:
            if "refused the token" in str(exc):
                raise
            failed[f"{stock} {month:%b}"] = str(exc)
            continue
        if table.empty:
            failed[f"{stock} {month:%b}"] = "Upstox returned no strikes"
            continue
        table.insert(0, "stock", str(stock).strip().upper())
        table.insert(1, "expiry", pd.Timestamp(month))
        table["spot"] = spot
        table["as_of"] = now
        table["source"] = "Upstox"
        table["uploaded_at"] = now
        table["listed_expiry"] = pd.Timestamp(le)
        hit = m[(m["symbol"] == sym) & (pd.to_datetime(m["expiry"], errors="coerce").dt.date == le)]
        table["lot"] = pd.to_numeric(hit["lot_size"], errors="coerce").max() if not hit.empty else float("nan")
        frames.append(table)
        ok.append(f"{stock} {month:%b}")
        if pause:
            time.sleep(pause)
    rows = sum(len(f) for f in frames)
    if frames and not dry_run:
        _save(frames, today)
        from . import lots as _lots

        _lots.remember_many({f["stock"].iloc[0]: f["lot"].iloc[0] for f in frames if "lot" in f.columns}, SOURCE)
    summary = {"ok": ok, "failed": failed, "rows": rows, "months": [x.isoformat() for x in months],
               "at": now.isoformat()}
    if not dry_run and record:
        record_sync(summary)
    return summary


def _save(frames: list[pd.DataFrame], today: dt.date) -> None:
    option_sync.save_chains(frames, today)


def test_connection(http=None) -> str:
    """One real call (NIFTY, the nearest monthly expiry) to check the token. Returns a short message."""
    m = instrument_map(http=http)
    from . import expiry as _exp

    today = pd.Timestamp.now().date()
    month = _exp.upcoming_expiries(today, 1)[0]
    le = listed_expiry(m, "NIFTY", month) or listed_expiry(m, "NIFTY", _exp.next_month_expiry(today))
    if le is None:
        raise UpstoxError("NIFTY options weren't found in Upstox's instruments file.")
    key = str(m.loc[m["symbol"] == "NIFTY", "underlying_key"].iloc[0])
    table, spot = fetch_chain(key, le, http=http)
    return f"Connected — NIFTY {le:%d-%b-%Y}: {len(table)} strikes, spot {spot:,.2f}."


__all__ = ["save_token", "clear_token", "has_token", "settings", "sync", "test_connection", "parse_chain",
           "parse_instruments", "symbol_for", "listed_expiry", "UpstoxError"]
