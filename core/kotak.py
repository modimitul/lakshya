"""Daily sync of real NSE option prices from Kotak Neo (Trade API, market-data calls only).

How it works
- In the Kotak Neo app: More → Trade API → Generate application → copy the token (Kotak calls it the
  consumer key). It is pasted into Lakshya once and stored **encrypted** on the server (core/crypto);
  it is never shown again.
- Kotak's market-data calls (expiries, option chain, quotes) authenticate with that token alone, sent in
  the ``Authorization`` header — no daily TOTP/MPIN login. Orders need a TOTP + MPIN session, which
  Lakshya never asks for, so this module cannot trade.
- For each F&O stock: ``GET market-data/1.0/watchlist/expiries`` lists its expiry dates; the monthly
  contract is the last one in each month shown. ``GET market-data/1.0/watchlist/option-chain`` then
  returns calls and puts per strike with last traded price, volume and open interest (no bid/ask).
- A strike with **no trade today** (volume 0) is left blank unless Kotak has published its settlement
  close, so a days-old last price never passes for today's premium.
- The chain carries no underlying price, so the spot saved with it is the one implied by its own call and
  put prices near the money (put-call parity) — strikes, premiums and spot then always agree.

Endpoints, parameters and response fields follow Kotak's official Python SDK (kotakneoapi 3.0.13:
services/expiries.py, services/option_chain.py, settings.py) and its docs (market_data/expiries.md,
option_chain.md). This module could not be run against Kotak from the build machine (no network
access there); the tests use fake responses in the documented shape, and the Scans page has a **Test**
button that checks one real call.
"""

from __future__ import annotations

import datetime as dt
import logging
import time

import pandas as pd

from . import crypto, option_sync, store
from .chain_reader import CHAIN_COLUMNS, implied_spot

log = logging.getLogger(__name__)

BASE_URL = "https://mis.kotaksecurities.com"
EXPIRIES_URL = BASE_URL + "/market-data/1.0/watchlist/expiries"
CHAIN_URL = BASE_URL + "/market-data/1.0/watchlist/option-chain"
EXCHANGE = "nse_fo"
SHARED = option_sync.SHARED
SETTINGS_JSON = "kotak_settings"
SOURCE = "Kotak Neo"
TIMEOUT = 20
QUICK_TIMEOUT = 6
RETRIES = 3
DEFAULT_COUNT = 60          # strikes each side of the money asked for; Kotak wants a multiple of 10
FALLBACK_COUNT = 40         # Kotak's own default, used if a wider chain is refused
MAX_UNREACHABLE = 3         # stop a run early when the server cannot reach Kotak at all

symbol_for = option_sync.symbol_for


class KotakError(RuntimeError):
    """Shown to the person (never contains the token)."""


class KotakBadRequest(KotakError):
    """Kotak answered 400 (a parameter it didn't accept)."""


# ------------------------------------------------------------------ token --
def settings() -> dict:
    return store.load_json(SHARED, SETTINGS_JSON, {}) or {}


def has_token() -> bool:
    return bool(settings().get("token_enc"))


def save_token(token: str) -> None:
    token = (token or "").strip()
    if len(token) < 16 or " " in token:
        raise KotakError("That doesn't look like a Kotak Neo API token — copy the whole token from the Trade API "
                         "card in the Neo app.")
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
        raise KotakError("No Kotak Neo API token saved yet.")
    try:
        return crypto.decrypt_bytes(enc).decode()
    except Exception as exc:  # noqa: BLE001
        raise KotakError("The saved Kotak Neo token can't be read (was the server's key file replaced?). "
                         "Paste the token again.") from exc


def record_sync(summary: dict) -> None:
    s = settings()
    s["last_sync"] = {k: v for k, v in summary.items() if k in ("at", "ok", "failed", "months", "rows", "error")}
    store.save_json(SHARED, SETTINGS_JSON, s)


def _count() -> int:
    try:
        return int(settings().get("count") or DEFAULT_COUNT)
    except (TypeError, ValueError):
        return DEFAULT_COUNT


def _remember_count(n: int) -> None:
    s = settings()
    s["count"] = int(n)
    store.save_json(SHARED, SETTINGS_JSON, s)


# ------------------------------------------------------------------- http --
REFUSED = ("Kotak Neo refused the API token (expired, regenerated, or this server's IP isn't allowed). Generate "
           "a new token in the Neo app (More → Trade API), check the whitelisted IPs there, and save it again.")


def _message(payload) -> str:
    if isinstance(payload, dict):
        for k in ("emsg", "errMsg", "message", "Message", "error", "Error", "stat"):
            v = payload.get(k)
            if isinstance(v, list) and v:
                v = v[0].get("message", v[0]) if isinstance(v[0], dict) else v[0]
            if v:
                return str(v)[:200]
    return ""


def _get(http, url: str, params: dict, token: str, quick: bool = False):
    """GET with retries and backoff on network errors, 429 and 5xx. 401/403 raise at once.
    quick = one try with a short timeout (a call made while someone waits on the page)."""
    import requests

    http = http or requests
    headers = {"Authorization": token, "Content-Type": "application/x-www-form-urlencoded"}
    delay = 1.0
    last = None
    tries = 1 if quick else RETRIES
    for _attempt in range(tries):
        try:
            r = http.get(url, params=params, headers=headers, timeout=QUICK_TIMEOUT if quick else TIMEOUT)
        except Exception as exc:  # noqa: BLE001 - network error: retry
            last = exc
            time.sleep(delay)
            delay *= 2
            continue
        code = getattr(r, "status_code", 200)
        if code in (401, 403):
            raise KotakError(REFUSED)
        if code == 429 or code >= 500:
            last = KotakError(f"Kotak Neo answered {code}")
            wait = delay * (2 if code == 429 else 1)
            try:
                wait = max(wait, min(float((getattr(r, "headers", {}) or {}).get("Retry-After", 0)), 60.0))
            except (TypeError, ValueError):
                pass
            time.sleep(wait)
            delay *= 2
            continue
        try:
            body = r.json()
        except Exception:  # noqa: BLE001
            body = None
        if code >= 400:
            msg = _message(body)
            cls = KotakBadRequest if code == 400 else KotakError
            raise cls(f"Kotak Neo answered {code}" + (f": {msg}" if msg else ""))
        if not isinstance(body, dict):
            raise KotakError("Kotak Neo sent something that isn't the expected data.")
        return body
    raise KotakError(f"Couldn't reach Kotak Neo after {tries} tr{'y' if tries == 1 else 'ies'} ({last}).")


# --------------------------------------------------------------- expiries --
def parse_expiries(payload: dict) -> list[dt.date]:
    """Sorted expiry dates from an expiries response ({"expiries": ["YYYY-MM-DD", ...]})."""
    raw = payload.get("expiries")
    if raw is None and isinstance(payload.get("data"), dict):
        raw = payload["data"].get("expiries")
    if raw is None and isinstance(payload.get("data"), list):
        raw = payload["data"]
    if raw is None:
        msg = _message(payload)
        raise KotakError("Kotak Neo sent no expiry list" + (f": {msg}" if msg else "."))
    out = set()
    for v in raw or []:
        d = pd.to_datetime(v, errors="coerce", dayfirst=not str(v)[:4].isdigit())
        if pd.notna(d):
            out.add(d.date())
    return sorted(out)


def fetch_expiries(symbol: str, *, token: str | None = None, http=None, quick: bool = False) -> list[dt.date]:
    payload = _get(http, EXPIRIES_URL, {"exchange": EXCHANGE, "underlying": symbol, "instrument_type": "option"},
                   token or _token(), quick=quick)
    return parse_expiries(payload)


# ------------------------------------------------------------------ chain --
def _num(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return float("nan")
    return f if f > 0 else float("nan")


def _price(quote: dict) -> float:
    """Today's premium: the last traded price if it traded today, else the settlement close if Kotak has
    published it, else blank (an old last price is not today's market)."""
    ltp = _num(quote.get("ltp"))
    close = _num(quote.get("close"))
    try:
        vol = float(quote.get("volume"))
    except (TypeError, ValueError):
        vol = float("nan")
    if vol != vol:              # no volume reported: trust the last price
        return ltp if ltp == ltp else close
    if vol > 0:
        return ltp
    return close


def parse_chain(payload: dict) -> tuple[pd.DataFrame, dict]:
    """(table in CHAIN_COLUMNS, info) from an option-chain response. info: lot, expiry, traded (strikes
    with a price today), strikes."""
    data = payload.get("data")
    if not isinstance(data, dict):
        msg = _message(payload)
        raise KotakError("Kotak Neo sent no option chain" + (f": {msg}" if msg else "."))
    common = data.get("common_data") or {}
    rows: dict[float, dict] = {}
    for side_key, pre, opt in (("call", "c", "CE"), ("put", "p", "PE")):
        for item in data.get(side_key) or []:
            inst = item.get("instrument") or {}
            if inst.get("optionType") and str(inst["optionType"]).upper() != opt:
                continue
            k = _num(inst.get("strikePrice"))
            if k != k:
                continue
            rec = rows.setdefault(k, {"strike": k})
            rec[f"{pre}_ltp"] = _price(item.get("quote") or {})
    t = pd.DataFrame(list(rows.values()), columns=CHAIN_COLUMNS)
    for c in CHAIN_COLUMNS:
        t[c] = pd.to_numeric(t[c], errors="coerce")
    t = t.sort_values("strike").reset_index(drop=True)
    exp = pd.to_datetime(common.get("expiryDt"), errors="coerce")
    info = {"lot": _num(common.get("mktLot")), "expiry": exp.date() if pd.notna(exp) else None,
            "strikes": len(t), "traded": int(t[["c_ltp", "p_ltp"]].notna().any(axis=1).sum()) if len(t) else 0}
    return t, info


def fetch_chain(symbol: str, expiry: dt.date, *, token: str | None = None, http=None, count: int | None = None,
                quick: bool = False):
    """(table, info) for one underlying and expiry. Asks for a wide chain (far out-of-the-money strikes
    matter for selling) and falls back to Kotak's default width if the wider one is refused."""
    token = token or _token()
    n = count or _count()
    params = {"exchange": EXCHANGE, "underlying": symbol, "expiry": expiry.isoformat(), "instrument_type": "option",
              "count": n}
    try:
        return parse_chain(_get(http, CHAIN_URL, params, token, quick=quick))
    except KotakBadRequest:
        if n <= FALLBACK_COUNT:
            raise
        params["count"] = FALLBACK_COUNT
        out = parse_chain(_get(http, CHAIN_URL, params, token, quick=quick))
        _remember_count(FALLBACK_COUNT)
        return out


# ------------------------------------------------------------------- sync --
def sync(stocks: list[str], months: list[dt.date], *, stock_list: pd.DataFrame | None = None, http=None,
         pause: float = 0.15, dry_run: bool = False, today: dt.date | None = None, progress=None,
         quick: bool = False, record: bool = True) -> dict:
    """Fetch every stock's option chain for each month and save it (replacing earlier rows for the same
    stock and month, whatever their source). Returns {ok, failed, rows, months, at}.
    quick = one try per call with a short timeout (someone waiting on the page); record = keep this run as
    the "last sync" shown on the Scans page (off for a single stock fetched on demand)."""
    token = _token()
    now = pd.Timestamp.now()
    today = today or now.date()
    frames, ok, failed = [], [], {}
    n_jobs = max(len(stocks) * len(months), 1)
    step = 0
    unreachable = 0                     # stocks in a row that couldn't connect at all
    for stock in stocks:
        sym = symbol_for(stock, stock_list)
        if progress:
            progress(step, n_jobs, stock)
        try:
            exps = fetch_expiries(sym, token=token, http=http, quick=quick)
        except KotakError as exc:
            if str(exc) == REFUSED:
                raise
            if str(exc).startswith("Couldn't reach"):
                unreachable += 1
                if unreachable >= MAX_UNREACHABLE and not ok:
                    raise KotakError(f"Couldn't reach Kotak Neo — stopped after {unreachable} stocks in a row "
                                     "failed to connect. Check the server's internet connection and try again.")
            failed[str(stock)] = str(exc)
            step += len(months)
            continue
        unreachable = 0
        if pause:
            time.sleep(pause)
        if not exps:
            failed[str(stock)] = f"{sym} has no options listed on Kotak Neo"
            step += len(months)
            continue
        for month in months:
            step += 1
            label = f"{stock} {month:%b}"
            le = option_sync.month_contract(exps, month)
            if le is None:
                failed[label] = f"No {month:%b-%Y} contract listed"
                continue
            try:
                table, info = fetch_chain(sym, le, token=token, http=http, quick=quick)
            except KotakError as exc:
                if str(exc) == REFUSED:
                    raise
                failed[label] = str(exc)
                continue
            finally:
                if pause:
                    time.sleep(pause)
            if table.empty or info["traded"] == 0:
                failed[label] = "Kotak Neo returned no strikes" if table.empty else "No strike traded today"
                continue
            table.insert(0, "stock", str(stock).strip().upper())
            table.insert(1, "expiry", pd.Timestamp(month))
            # Kotak's chain has no underlying price: take the one its own call and put prices imply (put-call
            # parity near the money), so strikes and premiums always match the price they were traded at
            table["spot"] = implied_spot(table, max((le - today).days, 1) / 365.0)
            table["as_of"] = now
            table["source"] = SOURCE
            table["uploaded_at"] = now
            table["listed_expiry"] = pd.Timestamp(le)
            table["lot"] = info["lot"]
            frames.append(table)
            ok.append(label)
    rows = sum(len(f) for f in frames)
    if frames and not dry_run:
        option_sync.save_chains(frames, today)
        from . import lots as _lots

        _lots.remember_many({f["stock"].iloc[0]: f["lot"].iloc[0] for f in frames if "lot" in f.columns}, SOURCE)
    summary = {"ok": ok, "failed": failed, "rows": rows, "months": [x.isoformat() for x in months],
               "at": now.isoformat()}
    if not dry_run and record:
        record_sync(summary)
    return summary


def test_connection(http=None) -> str:
    """One real pair of calls (NIFTY: expiries, then next month's chain). Returns a short message."""
    from . import expiry as _exp

    token = _token()
    exps = fetch_expiries("NIFTY", token=token, http=http)
    if not exps:
        raise KotakError("Kotak Neo listed no NIFTY expiries.")
    today = pd.Timestamp.now().date()
    le = None
    for m in _exp.default_months(today) + [_exp.upcoming_expiries(today, 1)[0]]:
        le = option_sync.month_contract(exps, m)
        if le:
            break
    le = le or exps[0]
    table, info = fetch_chain("NIFTY", le, token=token, http=http)
    return (f"Connected — NIFTY {le:%d-%b-%Y}: {info['strikes']} strikes, {info['traded']} with a price today"
            + (f", lot {info['lot']:,.0f}" if info["lot"] == info["lot"] else "") + ".")


__all__ = ["save_token", "clear_token", "has_token", "settings", "sync", "test_connection", "parse_chain",
           "parse_expiries", "fetch_chain", "fetch_expiries", "KotakError", "SOURCE"]
