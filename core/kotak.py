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
- The spot saved with a chain is Kotak's own ``spot.ltp``; when a reply has none, the one implied by the
  chain's call and put prices near the money (put-call parity).

Kotak's live reply (seen 01-Jan-2027 with Check one stock) differs from its docs: the chain sits at the top
level (no ``data``), each strike uses short names — ``inst`` {optType, strkPrc, exp}, ``quote`` {ltp, o, h, l,
c, pc, vol}, ``oi`` — and a ``spot`` block gives the share price (``spot.ltp``), used as the chain's spot.
Both the live and the documented names are read.

Live replies can differ from the documented shape (v3.36: servers answered without a chain in ``data``), so
the chain is looked for under ``data``, inside a one-item ``data`` list, or at the top level; the expiry is sent
back exactly as Kotak listed it; a reply with no chain is retried at Kotak's default width and, for the
nearest expiry, with no expiry (Kotak then picks the nearest). When nothing works the error says what the
reply contained (key names and sizes only), and the Scans page can show one stock's replies in full.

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
MAX_NO_CHAIN = 5            # ...or when Kotak answers but sends no chain for this many stocks in a row
STRIKE_RANGE = 4.0          # a chain whose middle strike is over 4x off the share price is not saved

symbol_for = option_sync.symbol_for


class KotakError(RuntimeError):
    """Shown to the person (never contains the token)."""


class KotakBadRequest(KotakError):
    """Kotak answered 400 (a parameter it didn't accept)."""


class KotakNoChain(KotakError):
    """Kotak answered (200) but the reply held no option chain."""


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
    s["last_sync"] = {k: v for k, v in summary.items()
                      if k in ("at", "ok", "failed", "months", "rows", "error", "stopped")}
    store.save_json(SHARED, SETTINGS_JSON, s)


def _count() -> int:
    """Strikes each side to ask for; 0 = leave it to Kotak (saved after a wide chain didn't work)."""
    v = settings().get("count")
    if v is None or v == "":
        return DEFAULT_COUNT
    try:
        return max(int(v), 0)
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
        for k in ("emsg", "errMsg", "message", "Message", "msg", "desc", "description", "error", "Error",
                  "fault", "stat"):
            v = payload.get(k)
            if isinstance(v, list) and v:
                v = v[0].get("message", v[0]) if isinstance(v[0], dict) else v[0]
            if v:
                return str(v)[:200]
    return ""


def shape(obj, depth: int = 3) -> str:
    """What a reply holds, as key names, types and sizes only (no values) — safe to show and to log.
    e.g. {data: list[0], stat: str} or {data: {call: list[80], put: list[80], common_data: {…5}}}."""
    if isinstance(obj, dict):
        if depth <= 0:
            return f"{{…{len(obj)}}}"
        items = list(obj.items())
        parts = [f"{k}: {shape(v, depth - 1)}" for k, v in items[:8]]
        if len(items) > 8:
            parts.append(f"+{len(items) - 8} more")
        return "{" + ", ".join(parts) + "}"
    if isinstance(obj, list):
        if obj and depth > 0 and isinstance(obj[0], (dict, list)):
            return f"list[{len(obj)}] of {shape(obj[0], depth)}"          # a list doesn't use up a level
        return f"list[{len(obj)}]"
    if obj is None:
        return "null"
    if isinstance(obj, bool):
        return "bool"
    if isinstance(obj, (int, float)):
        return "number"
    return "empty text" if obj == "" else "text"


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
    return sorted(expiry_map(payload))


def expiry_map(payload: dict) -> dict[dt.date, str]:
    """{expiry date: the value exactly as Kotak listed it} — the chain call is sent that same value back."""
    raw = payload.get("expiries")
    if raw is None and isinstance(payload.get("data"), dict):
        raw = payload["data"].get("expiries")
    if raw is None and isinstance(payload.get("data"), list):
        raw = payload["data"]
    if raw is None:
        msg = _message(payload)
        raise KotakError("Kotak Neo sent no expiry list" + (f": {msg}" if msg else "."))
    out: dict[dt.date, str] = {}
    for v in raw or []:
        if isinstance(v, dict):                       # tolerate [{"expiry": "..."}]
            v = v.get("expiry") or v.get("expiryDt") or v.get("date")
        if v is None:
            continue
        d = pd.to_datetime(str(v), errors="coerce", dayfirst=not str(v)[:4].isdigit())
        if pd.notna(d):
            out.setdefault(d.date(), str(v))
    return dict(sorted(out.items()))


def fetch_expiry_map(symbol: str, *, token: str | None = None, http=None, quick: bool = False) -> dict[dt.date, str]:
    payload = _get(http, EXPIRIES_URL, {"exchange": EXCHANGE, "underlying": symbol, "instrument_type": "option"},
                   token or _token(), quick=quick)
    return expiry_map(payload)


def fetch_expiries(symbol: str, *, token: str | None = None, http=None, quick: bool = False) -> list[dt.date]:
    return sorted(fetch_expiry_map(symbol, token=token, http=http, quick=quick))


# ------------------------------------------------------------------ chain --
def _num(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return float("nan")
    return f if f > 0 else float("nan")


def _pick(d, *keys):
    """The first of keys present (not None) in d — Kotak's live replies use short names (inst, optType,
    strkPrc, vol, c, oi) where its docs use long ones (instrument, optionType, strikePrice, volume, close,
    openInterest); both are read."""
    if not isinstance(d, dict):
        return None
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    return None


def _price(quote: dict) -> float:
    """Today's premium: the last traded price if it traded today, else the settlement close if Kotak has
    published it, else blank (an old last price is not today's market)."""
    ltp = _num(_pick(quote, "ltp"))
    close = _num(_pick(quote, "close", "c"))
    try:
        vol = float(_pick(quote, "volume", "vol"))
    except (TypeError, ValueError):
        vol = float("nan")
    if vol != vol:              # no volume reported: trust the last price
        return ltp if ltp == ltp else close
    if vol > 0:
        return ltp
    return close


def _is_chain(d) -> bool:
    return isinstance(d, dict) and any(k in d for k in ("call", "put", "common_data"))


def _chain_part(payload):
    """The dict holding call / put / common_data: under "data" (documented), inside a one-item "data" list,
    one level deeper ("data": {"data": …}), or at the top level."""
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    for cand in (data, data[0] if isinstance(data, list) and data else None,
                 data.get("data") if isinstance(data, dict) else None, payload):
        if _is_chain(cand):
            return cand
    return None


def no_chain_reason(payload) -> str:
    msg = _message(payload) if isinstance(payload, dict) else ""
    held = shape(payload)
    held = held if len(held) <= 240 else held[:237] + "…"
    return ("Kotak Neo answered but sent no option chain"
            + (f" — it said “{msg}”" if msg else "") + f" (reply: {held})")


def parse_chain(payload: dict) -> tuple[pd.DataFrame, dict]:
    """(table in CHAIN_COLUMNS, info) from an option-chain response. info: lot, expiry, traded (strikes
    with a price today), strikes."""
    data = _chain_part(payload)
    if data is None:
        raise KotakNoChain(no_chain_reason(payload))
    common = data.get("common_data") or {}
    exp = pd.to_datetime(_pick(common, "expiryDt", "expiry", "exp"), errors="coerce")
    rows: dict[float, dict] = {}
    for side_key, pre, opt in (("call", "c", "CE"), ("put", "p", "PE")):
        for item in data.get(side_key) or []:
            if not isinstance(item, dict):
                continue
            inst = _pick(item, "instrument", "inst") or {}
            otype = _pick(inst, "optionType", "optType")
            if otype and str(otype).upper() != opt:
                continue
            leg_exp = pd.to_datetime(_pick(inst, "exp", "expiryDt"), errors="coerce")
            if pd.notna(exp) and pd.notna(leg_exp) and leg_exp.date() != exp.date():
                continue                                  # another expiry's strike: not this chain
            k = _num(_pick(inst, "strikePrice", "strkPrc"))
            if k != k:
                continue
            rec = rows.setdefault(k, {"strike": k})
            rec[f"{pre}_ltp"] = _price(_pick(item, "quote") or {})
    t = pd.DataFrame(list(rows.values()), columns=CHAIN_COLUMNS)
    for c in CHAIN_COLUMNS:
        t[c] = pd.to_numeric(t[c], errors="coerce")
    t = t.sort_values("strike").reset_index(drop=True)
    under = data.get("spot") if isinstance(data.get("spot"), dict) else {}
    info = {"lot": _num(_pick(common, "mktLot", "lotSize")), "expiry": exp.date() if pd.notna(exp) else None,
            "strikes": len(t), "traded": int(t[["c_ltp", "p_ltp"]].notna().any(axis=1).sum()) if len(t) else 0,
            # the live reply carries the share price itself (spot.ltp; docs say it has none)
            "spot": _num(_pick(under, "ltp")), "spot_prev": _num(_pick(under, "prevClose", "pc"))}
    return t, info


def chain_spot(table: pd.DataFrame, info: dict, tau: float, ref: float | None = None) -> float:
    """The share price to save with a chain: Kotak's own spot.ltp (else its previous close) when it is
    there and believable, else the price the chain's call and put prices imply (put-call parity)."""
    for v in (info.get("spot"), info.get("spot_prev")):
        if v == v and v and v > 0 and (not ref or ref / 1.5 <= v <= ref * 1.5):
            return float(v)
    return implied_spot(table, tau)


def chain_attempts(expiry: dt.date, raw_expiry: str | None = None, nearest: bool = False,
                   count: int | None = None) -> list[tuple[str, dict]]:
    """The requests tried in turn for one chain: [(label, params)]. First the wide chain (far strikes matter
    for selling; count 0 saved = omit it), then Kotak's default width, then — only for the nearest expiry —
    no expiry at all (Kotak then picks the nearest)."""
    base = {"exchange": EXCHANGE, "expiry": raw_expiry or expiry.isoformat(), "instrument_type": "option"}
    n = _count() if count is None else count
    out = []
    if n:
        out.append((f"{n} strikes each side", {**base, "count": n}))
    out.append(("Kotak's default width", dict(base)))
    if nearest:
        out.append(("nearest expiry, no date sent", {k: v for k, v in base.items() if k != "expiry"}))
    return out


def fetch_chain(symbol: str, expiry: dt.date, *, token: str | None = None, http=None, count: int | None = None,
                quick: bool = False, raw_expiry: str | None = None, nearest: bool = False):
    """(table, info) for one underlying and expiry, trying chain_attempts() in turn when Kotak refuses a
    parameter (400) or answers without a chain. A width that had to be dropped is remembered."""
    token = token or _token()
    attempts = chain_attempts(expiry, raw_expiry, nearest, count)
    last: KotakError | None = None
    for i, (label, params) in enumerate(attempts):
        try:
            table, info = parse_chain(_get(http, CHAIN_URL, {**params, "underlying": symbol}, token, quick=quick))
        except (KotakBadRequest, KotakNoChain) as exc:
            last = exc
            continue
        if "expiry" not in params and info.get("expiry") and info["expiry"] != expiry:
            last = KotakNoChain(f"Kotak Neo's nearest chain is {info['expiry']:%d-%b-%Y}, not {expiry:%d-%b-%Y}")
            continue
        if i > 0 and "count" in attempts[0][1] and "count" not in params and count is None:
            _remember_count(0)          # the wide chain never worked: stop asking for it
        return table, info
    raise last or KotakNoChain("Kotak Neo sent no option chain")


# ------------------------------------------------------------------- sync --
def _last_closes(stocks: list[str]) -> dict[str, float]:
    """Latest close per stock from the saved price history (for the strike sanity check)."""
    try:
        h = store.load_frame(SHARED, "price_history")
    except Exception:  # noqa: BLE001
        return {}
    if h is None or h.empty or not {"stock", "close"} <= set(h.columns):
        return {}
    want = {str(x).strip().upper() for x in stocks}
    h = h[h["stock"].astype(str).str.upper().isin(want)]
    if "date" in h.columns:
        h = h.sort_values("date")
    last = pd.to_numeric(h.groupby(h["stock"].astype(str).str.upper())["close"].last(), errors="coerce")
    return {k: float(v) for k, v in last.items() if v == v and v > 0}


def strikes_off(table: pd.DataFrame, ref: float | None) -> str:
    """'' when the chain's strikes sit around the share price; else why not (e.g. strikes in paise)."""
    if not ref or table.empty:
        return ""
    mid = float(table["strike"].median())
    if ref / STRIKE_RANGE <= mid <= ref * STRIKE_RANGE:
        return ""
    return (f"strikes {table['strike'].min():,.0f}–{table['strike'].max():,.0f} don't match the share price "
            f"₹{ref:,.0f} — not saved")


def sync(stocks: list[str], months: list[dt.date], *, stock_list: pd.DataFrame | None = None, http=None,
         pause: float = 0.15, dry_run: bool = False, today: dt.date | None = None, progress=None,
         quick: bool = False, record: bool = True) -> dict:
    """Fetch every stock's option chain for each month and save it (replacing earlier rows for the same
    stock and month, whatever their source). Returns {ok, failed, rows, months, at[, stopped]}.
    quick = one try per call with a short timeout (someone waiting on the page); record = keep this run as
    the "last sync" shown on the Scans page (off for a single stock fetched on demand).
    Stops early (reason in "stopped") when Kotak answers without a chain for MAX_NO_CHAIN stocks in a row
    before any chain worked — the rest would fail the same way."""
    token = _token()
    now = pd.Timestamp.now()
    today = today or now.date()
    frames, ok, failed = [], [], {}
    stopped = ""
    refs = _last_closes(stocks)
    n_jobs = max(len(stocks) * len(months), 1)
    step = 0
    unreachable = 0                     # stocks in a row that couldn't connect at all
    no_chain = 0                        # stocks in a row where Kotak answered without a chain
    for stock in stocks:
        sym = symbol_for(stock, stock_list)
        if progress:
            progress(step, n_jobs, stock)
        try:
            emap = fetch_expiry_map(sym, token=token, http=http, quick=quick)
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
        exps = sorted(emap)
        if not exps:
            failed[str(stock)] = f"{sym} has no options listed on Kotak Neo"
            step += len(months)
            continue
        stock_no_chain = False
        for month in months:
            step += 1
            label = f"{stock} {month:%b}"
            le = option_sync.month_contract(exps, month)
            if le is None:
                failed[label] = f"No {month:%b-%Y} contract listed"
                continue
            try:
                table, info = fetch_chain(sym, le, token=token, http=http, quick=quick, raw_expiry=emap.get(le),
                                          nearest=le == exps[0])
            except KotakError as exc:
                if str(exc) == REFUSED:
                    raise
                failed[label] = str(exc)
                stock_no_chain = stock_no_chain or isinstance(exc, KotakNoChain)
                continue
            finally:
                if pause:
                    time.sleep(pause)
            if table.empty or info["traded"] == 0:
                failed[label] = "Kotak Neo returned no strikes" if table.empty else "No strike traded today"
                continue
            off = strikes_off(table, refs.get(str(stock).strip().upper()))
            if off:
                failed[label] = off
                continue
            table.insert(0, "stock", str(stock).strip().upper())
            table.insert(1, "expiry", pd.Timestamp(month))
            # Kotak's live chain carries the share price (spot.ltp); without it, take the one the chain's own
            # call and put prices imply (put-call parity near the money)
            table["spot"] = chain_spot(table, info, max((le - today).days, 1) / 365.0,
                                       refs.get(str(stock).strip().upper()))
            table["as_of"] = now
            table["source"] = SOURCE
            table["uploaded_at"] = now
            table["listed_expiry"] = pd.Timestamp(le)
            table["lot"] = info["lot"]
            frames.append(table)
            ok.append(label)
        no_chain = no_chain + 1 if stock_no_chain and not ok else 0
        if no_chain >= MAX_NO_CHAIN and not ok and len(stocks) > no_chain:
            stopped = (f"Stopped after {no_chain} stocks in a row: Kotak Neo answered but sent no option chain. "
                       "The rest would fail the same way — use **Check one stock** below to see Kotak's reply.")
            break
    rows = sum(len(f) for f in frames)
    if frames and not dry_run:
        option_sync.save_chains(frames, today)
        from . import lots as _lots

        _lots.remember_many({f["stock"].iloc[0]: f["lot"].iloc[0] for f in frames if "lot" in f.columns}, SOURCE)
    summary = {"ok": ok, "failed": failed, "rows": rows, "months": [x.isoformat() for x in months],
               "at": now.isoformat()}
    if stopped:
        summary["stopped"] = stopped
    if not dry_run and record:
        record_sync(summary)
    return summary


def test_connection(http=None) -> str:
    """One real pair of calls (NIFTY: expiries, then the current month's chain). Returns a short message."""
    from . import expiry as _exp

    token = _token()
    emap = fetch_expiry_map("NIFTY", token=token, http=http)
    exps = sorted(emap)
    if not exps:
        raise KotakError("Kotak Neo listed no NIFTY expiries.")
    today = pd.Timestamp.now().date()
    le = None
    for m in _exp.sync_months(today):
        le = option_sync.month_contract(exps, m)
        if le:
            break
    le = le or exps[0]
    table, info = fetch_chain("NIFTY", le, token=token, http=http, raw_expiry=emap.get(le), nearest=le == exps[0])
    return (f"Connected — NIFTY {le:%d-%b-%Y}: {info['strikes']} strikes, {info['traded']} with a price today"
            + (f", lot {info['lot']:,.0f}" if info["lot"] == info["lot"] else "") + ".")


# -------------------------------------------------------------- diagnosis --
EXCERPT = 2500


def _redact(text: str, token: str) -> str:
    return text.replace(token, "<TOKEN>") if token else text


def _raw(http, url: str, params: dict, token: str) -> tuple:
    """One GET, no retries, nothing raised: (status or None, JSON body or None, text excerpt)."""
    import json

    import requests

    http = http or requests
    headers = {"Authorization": token, "Content-Type": "application/x-www-form-urlencoded"}
    try:
        r = http.get(url, params=params, headers=headers, timeout=TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        return None, None, f"couldn't connect ({type(exc).__name__})"
    code = getattr(r, "status_code", None)
    try:
        body = r.json()
    except Exception:  # noqa: BLE001
        body = None
    if body is None:
        text = str(getattr(r, "text", "") or "")
    else:
        text = json.dumps(body, default=str, ensure_ascii=False)
    return code, body, _redact(text, token)[:EXCERPT]


def diagnose(stock: str, month: dt.date, *, stock_list: pd.DataFrame | None = None, http=None) -> list[dict]:
    """Kotak's real replies for one stock and month, step by step, for the person to read (or screenshot):
    each step = {call, sent (parameters, never the token), status, reply (shape), result, excerpt}.
    Nothing is saved."""
    import json

    token = _token()
    sym = symbol_for(stock, stock_list)
    steps: list[dict] = []
    p = {"exchange": EXCHANGE, "underlying": sym, "instrument_type": "option"}
    code, body, text = _raw(http, EXPIRIES_URL, p, token)
    emap: dict = {}
    if isinstance(body, dict):
        try:
            emap = expiry_map(body)
            result = (f"{len(emap)} expiries listed: " + ", ".join(list(emap.values())[:8])
                      + (" …" if len(emap) > 8 else "")) if emap else "no expiries listed"
        except KotakError as exc:
            result = str(exc)
    else:
        result = text[:160] or "no reply"
    steps.append({"call": "Expiry list", "sent": p, "status": code,
                  "reply": shape(body) if body is not None else "not JSON", "result": result, "excerpt": text})
    exps = sorted(emap)
    if not exps:
        return steps
    le = option_sync.month_contract(exps, month)
    if le is None:
        steps.append({"call": "Option chain", "sent": {}, "status": None, "reply": "",
                      "result": f"No {month:%b-%Y} contract in Kotak's list — nothing to ask for.", "excerpt": ""})
        return steps
    ref = _last_closes([stock]).get(str(stock).strip().upper())
    for label, params in chain_attempts(le, emap.get(le), nearest=le == exps[0], count=DEFAULT_COUNT):
        sent = {**params, "underlying": sym}
        code, body, text = _raw(http, CHAIN_URL, sent, token)
        step = {"call": f"Option chain · {label}", "sent": sent, "status": code,
                "reply": shape(body) if body is not None else "not JSON", "result": "", "excerpt": text}
        steps.append(step)
        if code != 200 or not isinstance(body, dict):
            msg = _message(body) if isinstance(body, dict) else ""
            step["result"] = f"HTTP {code}" + (f": {msg}" if msg else "") if code else text
            continue
        try:
            table, info = parse_chain(body)
        except KotakError as exc:
            step["result"] = str(exc)
            continue
        part = _chain_part(body) or {}
        legs = [x for x in (part.get("call") or []) + (part.get("put") or []) if isinstance(x, dict)]
        spot = info.get("spot") if info.get("spot") == info.get("spot") else None
        near = []
        if legs and (spot or len(table)):
            mid = spot or float(table["strike"].median())
            def _k(x):
                v = _num(_pick(_pick(x, "instrument", "inst") or {}, "strikePrice", "strkPrc"))
                return abs(v - mid) if v == v else float("inf")
            near = sorted(legs, key=_k)[:2]                 # the call and put nearest the money
        lines = []
        if legs:
            lines.append("first strike as sent: " + json.dumps(legs[0], default=str, ensure_ascii=False))
        lines += ["near the money: " + json.dumps(x, default=str, ensure_ascii=False) for x in near]
        if lines:
            step["excerpt"] = _redact("\n".join(lines), token)[:EXCERPT]
        rng = f" ({table['strike'].min():,.0f}–{table['strike'].max():,.0f})" if len(table) else ""
        tail = ((f", lot {info['lot']:,.0f}" if info["lot"] == info["lot"] else "")
                + (f", share price ₹{spot:,.2f}" if spot else "")
                + (f", expiry {info['expiry']:%d-%b-%Y}" if info.get("expiry") else ""))
        off = strikes_off(table, ref)
        if not len(table):
            keys = ", ".join(list(legs[0])[:6]) if legs else "none"
            step["result"] = (f"⚠️ a chain came back ({len(legs)} strikes) but none could be read — the first strike's "
                              f"fields are: {keys}{tail}")
        elif not info["traded"]:
            step["result"] = f"⚠️ {info['strikes']} strikes{rng}, but none traded today{tail}"
        else:
            step["result"] = f"✅ {info['strikes']} strikes{rng}, {info['traded']} with a price today{tail}"
        if off:
            step["result"] = "⚠️" + step["result"].lstrip("✅⚠️") + f" — but {off}"
        if len(table) and info["traded"] and not off:
            break
    return steps


__all__ = ["save_token", "clear_token", "has_token", "settings", "sync", "test_connection", "parse_chain",
           "parse_expiries", "expiry_map", "fetch_chain", "fetch_expiries", "fetch_expiry_map", "diagnose", "shape",
           "KotakError", "KotakNoChain", "SOURCE"]
