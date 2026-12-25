"""200-day moving average (200 DMA) for held stocks.

The 200 DMA is the simple average of the last 200 daily closing prices. It is computed here from
daily closes fetched with `yfinance` (Yahoo Finance's NSE prices; `<SYMBOL>.NS`, falling back to the
BSE listing `<SYMBOL>.BO`). Prices are not dividend-adjusted, so the value lines up with chart
platforms; small differences from another site's figure are normal (different data vendor and
rounding).

Market data is shared by the family and stored once in the ``_shared`` owner's ``market_dma``
frame: one row per stock with its ticker symbol (editable, ``-`` to skip), last close, 200 DMA,
whether the close is below it, the day it broke below, and the fetch status. A refresh also writes
the fetched 200 DMA into every owner's Investment Book lots of that stock (column ``dma200``).

Run daily by the ``lakshya-dma.timer`` systemd timer (see deploy/setup-lightsail.sh) through
``python -m core.dma_job``; the Investment Book also has a "Fetch now" button.
"""

from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Callable

import pandas as pd

log = logging.getLogger("lakshya.dma")

WINDOW = 200
HISTORY_PERIOD = "2y"            # ~490 trading days: enough for the DMA and the day it was broken
DMA_CLASSES = ("Equity", "ETF")  # mutual funds, liquid and debt funds have NAVs, not traded prices
MARKET_COLUMNS = ["stock", "symbol", "last_close", "last_date", "dma200", "pct_vs_dma", "below",
                  "broke_on", "days_below", "dma50", "dma_slope", "dma_trend", "high_52w", "pct_below_high",
                  "days_above", "above_since", "reclaimed", "state", "next_results", "results_source",
                  "symbol_source", "status", "updated_at"]

# Trend of the 200 DMA: its change over the last SLOPE_SESSIONS sessions
SLOPE_SESSIONS = 20
SLOPE_FLAT_PCT = 0.5          # within ±0.5% over 20 sessions = flat
PULLBACK_MIN, PULLBACK_MAX = 5.0, 12.0   # "pulled back 5–12% to support"
RECLAIM_MIN, RECLAIM_MAX = 2, 15         # two closes back above, still early
BASE_MIN_BELOW = 10                      # had spent at least this many sessions below (the base)
RESULTS_WINDOW_DAYS = 30                 # a monthly put sold ~4 weeks out

STATE_HIGH = "At or near the 52-week high"
STATE_BEST = "Pullback in an uptrend"
STATE_RECLAIM = "Just back above the 200 DMA"
STATE_FIRST_CLOSE = "One close back above the 200 DMA"
STATE_DEEP = "Above the 200 DMA, more than 12% off the high"
STATE_ABOVE_FALLING = "Above a falling 200 DMA"
STATE_BELOW_FALLING = "Below a falling 200 DMA"
STATE_BELOW = "Below the 200 DMA"
SKIP_SYMBOLS = {"-", "SKIP", "NONE"}

Fetcher = Callable[[str], pd.Series]


# ------------------------------------------------------------------ symbols --
def default_symbol(stock: str) -> str:
    """'RELIANCE' -> 'RELIANCE.NS'; 'GOLD BEES' -> 'GOLDBEES.NS'."""
    from .symbols import default_symbol as _d
    return _d(stock)


def _norm_symbol(sym) -> str:
    s = str(sym or "").strip().upper()
    if not s or s in SKIP_SYMBOLS:
        return s
    return s if "." in s else f"{s}.NS"


# ------------------------------------------------------------------- maths ---
def compute_dma(closes: pd.Series, window: int = WINDOW) -> dict | None:
    """Daily closes (date index) -> last close, 200 DMA, % vs DMA, below?, broke_on, days_below.
    None when there are fewer than `window` closes."""
    c = pd.to_numeric(pd.Series(closes), errors="coerce").dropna()
    if c.empty or len(c) < window:
        return None
    c.index = pd.to_datetime(c.index).tz_localize(None) if getattr(c.index, "tz", None) is not None \
        else pd.to_datetime(c.index)
    c = c.sort_index()
    sma = c.rolling(window).mean()
    last_close, dma = float(c.iloc[-1]), float(sma.iloc[-1])
    below = last_close < dma
    broke_on, days_below = pd.NaT, 0
    if below:
        valid = sma.notna()
        under = (c < sma) & valid
        # walk back from today to the first day of the current run below the DMA
        run = 0
        for flag in reversed(under[valid].tolist()):
            if not flag:
                break
            run += 1
        days_below = run
        idx = under[valid].index
        if run < len(idx):
            broke_on = idx[len(idx) - run]
        # else: below for the whole measurable window -> broke_on unknown (NaT)
    # 50 DMA, slope of the 200 DMA, 52-week high (of closes)
    dma50 = float(c.rolling(50).mean().iloc[-1]) if len(c) >= 50 else float("nan")
    sma_valid = sma.dropna()
    if len(sma_valid) > SLOPE_SESSIONS:
        slope = (float(sma_valid.iloc[-1]) / float(sma_valid.iloc[-1 - SLOPE_SESSIONS]) - 1) * 100
    else:
        slope = float("nan")
    trend = ("Rising" if slope > SLOPE_FLAT_PCT else "Falling" if slope < -SLOPE_FLAT_PCT else "Flat") \
        if pd.notna(slope) else ""
    year = c[c.index > c.index[-1] - pd.Timedelta(days=365)]
    high_52w = float(year.max())
    pct_below_high = (1 - last_close / high_52w) * 100 if high_52w else float("nan")
    # current run of closes above the DMA, and the run below it just before (the base)
    flags = ((c > sma) & sma.notna())[sma.notna()].tolist()
    days_above = 0
    for f in reversed(flags):
        if not f:
            break
        days_above += 1
    below_before = 0
    for f in reversed(flags[: len(flags) - days_above]):
        if f:
            break
        below_before += 1
    above_since = sma.dropna().index[len(flags) - days_above] if 0 < days_above < len(flags) else pd.NaT
    reclaimed = RECLAIM_MIN <= days_above <= RECLAIM_MAX and below_before >= BASE_MIN_BELOW
    out = {
        "last_close": round(last_close, 2),
        "last_date": pd.Timestamp(c.index[-1]).normalize(),
        "dma200": round(dma, 2),
        "pct_vs_dma": round((last_close / dma - 1) * 100, 2) if dma else float("nan"),
        "below": bool(below),
        "broke_on": broke_on,
        "days_below": int(days_below),
        "dma50": round(dma50, 2) if pd.notna(dma50) else float("nan"),
        "dma_slope": round(slope, 2) if pd.notna(slope) else float("nan"),
        "dma_trend": trend,
        "high_52w": round(high_52w, 2),
        "pct_below_high": round(pct_below_high, 2),
        "days_above": int(days_above),
        "above_since": above_since,
        "reclaimed": bool(reclaimed),
    }
    out["state"] = stock_state(out)
    return out


def stock_state(r: dict) -> str:
    """Which of the put-selling states a stock is in (from compute_dma's numbers)."""
    trend = r.get("dma_trend") or ""
    if r.get("below"):
        return STATE_BELOW_FALLING if trend == "Falling" else STATE_BELOW
    if r.get("reclaimed"):
        return STATE_RECLAIM
    if int(r.get("days_above") or 0) == 1:      # the previous close was below: it has just crossed
        return STATE_FIRST_CLOSE
    if trend == "Falling":
        return STATE_ABOVE_FALLING
    pb = r.get("pct_below_high")
    if pb is None or pd.isna(pb):
        return ""
    if pb < PULLBACK_MIN:
        return STATE_HIGH
    if pb <= PULLBACK_MAX:
        return STATE_BEST
    return STATE_DEEP


STATE_ADVICE = {
    STATE_HIGH: "Skip, or only very far out of the money",
    STATE_BEST: "Best — trend still with you, richer premium",
    STATE_RECLAIM: "Good — early, confirmed trend",
    STATE_FIRST_CLOSE: "Wait for a second close above",
    STATE_DEEP: "Check the support level first",
    STATE_ABOVE_FALLING: "Caution — the 200 DMA is still falling",
    STATE_BELOW_FALLING: "Skip (exception: price-fear fall, floor tested — half size or a spread)",
    STATE_BELOW: "Skip until two closes back above",
}


def put_ready(row, today: dt.date | None = None) -> str:
    """Scan verdict from the automatable checklist points: trend + location (the state) and the
    calendar (no results inside a monthly expiry). Strike, option prices, business and size are
    still yours to check."""
    state = str(row.get("state") or "")
    if state not in (STATE_BEST, STATE_RECLAIM):
        return "—"
    today = today or dt.date.today()
    nr = pd.to_datetime(row.get("next_results"), errors="coerce")
    if pd.notna(nr):
        days = (nr.date() - today).days
        if 0 <= days <= RESULTS_WINDOW_DAYS:
            return f"Results in {days} day(s) — half size or wait"
    return "✅ Put-ready"


# ----------------------------------------------------------------- fetching --
def yf_fetcher(symbol: str) -> pd.Series:
    """Daily closes for one ticker from Yahoo Finance (raises on network/rate-limit errors)."""
    import yfinance as yf

    hist = yf.Ticker(symbol).history(period=HISTORY_PERIOD, interval="1d", auto_adjust=False)
    if hist is None or hist.empty or "Close" not in hist.columns:
        return pd.Series(dtype=float)
    return hist["Close"]


def yf_results_date(symbol: str) -> pd.Timestamp:
    """Next results (earnings) date from Yahoo Finance's calendar, NaT when not published.
    Yahoo's dates for Indian stocks can be estimates or missing — the user can always overwrite."""
    import yfinance as yf

    cal = yf.Ticker(symbol).calendar or {}
    dates = cal.get("Earnings Date") or []
    if not isinstance(dates, (list, tuple)):
        dates = [dates]
    today = pd.Timestamp(dt.date.today())
    future = sorted(pd.Timestamp(d) for d in dates if pd.notna(pd.to_datetime(d, errors="coerce"))
                    and pd.Timestamp(d) >= today)
    return future[0] if future else pd.NaT


def fetch_closes(symbol: str, fetcher: Fetcher | None = None, retries: int = 3,
                 backoff: float = 2.0) -> tuple[pd.Series, str]:
    """Closes for `symbol`, retrying transient errors with exponential backoff. An empty result for
    an `.NS` symbol is retried once as `.BO`. Returns (closes, symbol actually used)."""
    fetcher = fetcher or yf_fetcher
    candidates = [symbol]
    if symbol.endswith(".NS"):
        candidates.append(symbol[:-3] + ".BO")
    last_err: Exception | None = None
    for sym in candidates:
        for attempt in range(retries):
            try:
                closes = fetcher(sym)
                break
            except Exception as exc:  # noqa: BLE001 - network, rate limit, vendor changes
                last_err = exc
                wait = backoff * (2 ** attempt)
                log.warning("fetch %s failed (%s), retry in %.0fs", sym, exc, wait)
                if attempt < retries - 1 and backoff > 0:
                    time.sleep(wait)
        else:
            continue  # all attempts raised: try the next candidate
        if closes is not None and len(closes.dropna()) > 0:
            return closes, sym
    if last_err is not None:
        raise last_err
    return pd.Series(dtype=float), symbol


# ------------------------------------------------------------- held stocks ---
def held_stocks(entries: pd.DataFrame | None) -> pd.DataFrame:
    """Currently held Equity/ETF stocks: stock, sector, qty, cost, avg (after sales)."""
    cols = ["stock", "sector", "qty", "cost", "avg"]
    if entries is None or entries.empty:
        return pd.DataFrame(columns=cols)
    from .portfolio import match_sales, with_asset_class

    remaining, _ = match_sales(entries)
    if remaining is None or remaining.empty:
        return pd.DataFrame(columns=cols)
    rem = with_asset_class(remaining)
    if "asset_class" in rem.columns:
        rem = rem[rem["asset_class"].isin(DMA_CLASSES)]
    if rem.empty:
        return pd.DataFrame(columns=cols)
    rem = rem.assign(stock=rem["stock"].astype(str).str.strip().str.upper(),
                     sector=rem.get("sector", pd.Series("", index=rem.index)).astype(str),
                     qty=pd.to_numeric(rem["qty"], errors="coerce").fillna(0),
                     cost=pd.to_numeric(rem["cost"], errors="coerce").fillna(0))
    g = rem.groupby("stock").agg(sector=("sector", "first"), qty=("qty", "sum"), cost=("cost", "sum"))
    g = g[g["qty"] > 0]
    g["avg"] = g["cost"] / g["qty"]
    return g.reset_index()[cols]


# ------------------------------------------------------------- market frame ---
def normalise_market(df: pd.DataFrame | None) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame({c: pd.Series(dtype="object") for c in MARKET_COLUMNS})
    out = df.copy()
    for c in MARKET_COLUMNS:
        if c not in out.columns:
            out[c] = pd.NA
    out["stock"] = out["stock"].astype(str).str.strip().str.upper()
    return out[MARKET_COLUMNS].drop_duplicates(subset=["stock"], keep="last").reset_index(drop=True)


def resolve_closes(stock: str, typed: str | None, typed_by_user: bool, remembered: str | None,
                   fetcher: Fetcher | None = None, searcher=None) -> tuple[pd.Series, str, str]:
    """Find a ticker with price history for `stock`. Returns (closes, symbol, source) where source is
    'you' / 'Stocks Management' / 'remembered' / 'alias' / 'name' / 'search'. Empty closes when nothing
    matched. Network errors propagate (so a rate limit is not mistaken for a wrong name)."""
    from . import symbols as sy

    if typed_by_user and typed:
        closes, used = fetch_closes(sy.with_suffix(typed), fetcher)
        return closes, used, "you"
    alias = sy.alias_symbol(stock)
    default = sy.default_symbol(stock)
    tried: set[str] = set()
    for sym in sy.candidates(stock, typed, remembered):
        tried.add(sym)
        closes, used = fetch_closes(sym, fetcher)
        if len(closes.dropna()) > 0:
            src = ("Stocks Management" if typed and sym == sy.with_suffix(typed) else
                   "remembered" if remembered and sym == sy.with_suffix(remembered) else
                   "alias" if sym == alias else "name" if sym == default else "search")
            return closes, used, src
    try:
        found = (searcher or sy.yf_search)(stock)
    except Exception as exc:  # noqa: BLE001 - search is a best-effort fallback
        log.warning("search %s failed: %s", stock, exc)
        found = []
    for sym in [f for f in found if f.upper() not in tried][:3]:
        closes, used = fetch_closes(sym.upper(), fetcher)
        if len(closes.dropna()) > 0:
            return closes, used, "search"
    return pd.Series(dtype=float), default, ""


def refresh(stocks: list[str], market: pd.DataFrame | None, fetcher: Fetcher | None = None,
            pause: float = 0.6, now: dt.datetime | None = None,
            results_fetcher: Callable[[str], pd.Timestamp] | None = None,
            tickers: dict | None = None, searcher=None) -> tuple[pd.DataFrame, dict]:
    """Fetch and compute the 200 DMA for `stocks`. Returns the updated market frame and a summary
    {ok: [...], failed: {stock: reason}, skipped: [...]}. Rows for stocks not in `stocks` are kept."""
    mk = normalise_market(market).set_index("stock")
    now = now or dt.datetime.now()
    summary: dict = {"ok": [], "failed": {}, "skipped": []}
    for i, stock in enumerate(sorted({str(s).strip().upper() for s in stocks if str(s).strip()})):
        if stock not in mk.index:
            mk.loc[stock] = pd.Series({c: pd.NA for c in MARKET_COLUMNS if c != "stock"})
        row_sym = mk.at[stock, "symbol"]
        row_sym = _norm_symbol(row_sym) if isinstance(row_sym, str) and row_sym.strip() else ""
        row_src = str(mk.at[stock, "symbol_source"]) if pd.notna(mk.at[stock, "symbol_source"]) else ""
        if row_sym in SKIP_SYMBOLS and row_sym:
            mk.at[stock, "status"] = "Skipped (no symbol)"
            summary["skipped"].append(stock)
            continue
        by_user = row_src == "you" and bool(row_sym)
        listed = str((tickers or {}).get(stock) or "").strip().upper()
        if listed in SKIP_SYMBOLS and listed:
            mk.at[stock, "status"] = "Skipped (no symbol)"
            summary["skipped"].append(stock)
            continue
        typed = row_sym if by_user else (listed or None)
        remembered = row_sym if (row_sym and not by_user and str(mk.at[stock, "status"]) == "OK") else None
        if i and pause > 0:
            time.sleep(pause)   # be gentle with the data source
        try:
            closes, used, src = resolve_closes(stock, typed, by_user, remembered, fetcher, searcher)
        except Exception as exc:  # noqa: BLE001
            mk.at[stock, "status"] = f"Fetch failed: {str(exc)[:80]}"
            summary["failed"][stock] = str(exc)[:120]
            continue
        mk.at[stock, "symbol"] = used
        res = compute_dma(closes)
        if res is None:
            if closes is None or len(closes.dropna()) == 0:
                reason = ("No prices for your ticker — check it" if by_user else
                          "Not found on NSE/BSE — type its ticker in Stocks Management")
            else:
                reason = f"Only {len(closes.dropna())} days of prices (need {WINDOW}) — newly listed?"
            mk.at[stock, "status"] = reason
            summary["failed"][stock] = reason
            continue
        for k, v in res.items():
            mk.at[stock, k] = v
        mk.at[stock, "symbol"] = used
        mk.at[stock, "symbol_source"] = "you" if by_user else src
        mk.at[stock, "status"] = "OK"
        # next results date: keep a date the user typed; otherwise try Yahoo's calendar
        if str(mk.at[stock, "results_source"]) != "you":
            try:
                nr = (results_fetcher or yf_results_date)(used)
            except Exception:  # noqa: BLE001 - optional extra, never fails the refresh
                nr = pd.NaT
            old_nr = pd.to_datetime(mk.at[stock, "next_results"], errors="coerce")
            if pd.notna(nr):
                mk.at[stock, "next_results"] = pd.Timestamp(nr).normalize()
                mk.at[stock, "results_source"] = "Yahoo"
            elif pd.notna(old_nr) and old_nr.date() < (now.date() if hasattr(now, "date") else dt.date.today()):
                mk.at[stock, "next_results"] = pd.NaT      # a past estimate is no longer useful
        mk.at[stock, "updated_at"] = pd.Timestamp(now)
        summary["ok"].append(stock)
    return mk.reset_index()[MARKET_COLUMNS], summary


def apply_to_entries(entries: pd.DataFrame | None, market: pd.DataFrame) -> tuple[pd.DataFrame | None, int]:
    """Write the fetched 200 DMA into every lot of each stock (status OK only). Returns the
    entries and how many lot values changed. Stocks without a fresh value keep what was typed."""
    if entries is None or entries.empty:
        return entries, 0
    mk = normalise_market(market)
    ok = mk[mk["status"].astype(str) == "OK"].set_index("stock")["dma200"]
    if ok.empty:
        return entries, 0
    out = entries.copy()
    if "dma200" not in out.columns:
        out["dma200"] = float("nan")
    keys = out["stock"].astype(str).str.strip().str.upper()
    new = keys.map(ok)
    hit = new.notna()
    old = pd.to_numeric(out["dma200"], errors="coerce")
    changed = int((hit & ((old - pd.to_numeric(new, errors="coerce")).abs().fillna(1) > 1e-9)).sum())
    out.loc[hit, "dma200"] = pd.to_numeric(new[hit], errors="coerce").astype(float)
    return out, changed


def broken_table(held: pd.DataFrame, market: pd.DataFrame) -> pd.DataFrame:
    """Held stocks whose last close is below their 200 DMA, deepest break first."""
    cols = ["stock", "sector", "qty", "avg", "last_close", "dma200", "pct_vs_dma", "broke_on", "days_below",
            "cost", "value", "pl", "last_date"]
    if held is None or held.empty:
        return pd.DataFrame(columns=cols)
    mk = normalise_market(market)
    mk = mk[(mk["status"].astype(str) == "OK")]
    m = held.merge(mk, on="stock", how="inner")
    if m.empty:
        return pd.DataFrame(columns=cols)
    m = m[m["below"].astype(bool)]
    if m.empty:
        return pd.DataFrame(columns=cols)
    m["last_close"] = pd.to_numeric(m["last_close"], errors="coerce")
    m["value"] = m["qty"] * m["last_close"]
    m["pl"] = m["value"] - m["cost"]
    m["pct_vs_dma"] = pd.to_numeric(m["pct_vs_dma"], errors="coerce")
    return m.sort_values("pct_vs_dma")[cols].reset_index(drop=True)


def listed_tickers(stocks_list: pd.DataFrame | None) -> dict[str, str]:
    """{STOCK NAME: ticker} from the Stocks Management "ticker" column (blank tickers left out)."""
    if stocks_list is None or stocks_list.empty or "ticker" not in stocks_list.columns:
        return {}
    out = {}
    for name, tk in zip(stocks_list["stock"], stocks_list["ticker"]):
        tk = str(tk or "").strip().upper()
        if tk and tk not in {"NAN", "NONE", "<NA>"}:
            out[str(name).strip().upper()] = tk
    return out


def verify_universe(stocks_list: pd.DataFrame | None) -> list[str]:
    """Stocks Management rows worth a price check: equities (with a market cap) and ETFs."""
    if stocks_list is None or stocks_list.empty or "stock" not in stocks_list.columns:
        return []
    cap = stocks_list.get("marketcap", pd.Series("", index=stocks_list.index)).astype(str).str.lower()
    sector = stocks_list.get("sector", pd.Series("", index=stocks_list.index)).astype(str).str.upper()
    name = stocks_list["stock"].astype(str).str.upper()
    keep = cap.str.contains("cap", na=False) | sector.str.contains("ETF") | name.str.contains("BEES|ETF")
    return sorted({n.strip() for n in name[keep] if n.strip()})


def watch_universe(stocks_list: pd.DataFrame | None) -> list[str]:
    """Stocks Management entries with a market cap (large/mid/small cap equities) — put candidates
    you may not hold yet. Indices, ETFs and funds have no market cap and are left out."""
    if stocks_list is None or stocks_list.empty or "stock" not in stocks_list.columns:
        return []
    cap = stocks_list.get("marketcap", pd.Series("", index=stocks_list.index)).astype(str).str.lower()
    keep = cap.str.contains("cap", na=False)
    return sorted({str(x).strip().upper() for x in stocks_list.loc[keep, "stock"] if str(x).strip()})


def scan_table(stocks: list[str], market: pd.DataFrame, held: pd.DataFrame | None = None,
               today: dt.date | None = None) -> pd.DataFrame:
    """Every fetched stock in `stocks` with its state, put-ready verdict and held quantity."""
    mk = normalise_market(market)
    mk = mk[(mk["status"].astype(str) == "OK") & mk["stock"].isin([str(x).upper() for x in stocks])].copy()
    if mk.empty:
        return mk.assign(qty=pd.Series(dtype=float), put_ready=pd.Series(dtype=str))
    qty = held.set_index("stock")["qty"] if held is not None and not held.empty else pd.Series(dtype=float)
    mk["qty"] = mk["stock"].map(qty)
    # states saved by an older version are recomputed from the stored numbers
    missing = mk["state"].isna() | (mk["state"].astype(str).isin(["", "<NA>", "nan"]))
    if missing.any():
        mk.loc[missing, "state"] = [stock_state(r) for r in mk.loc[missing].to_dict("records")]
    mk["put_ready"] = [put_ready(r, today) for r in mk.to_dict("records")]
    return mk.reset_index(drop=True)


__all__ = ["WINDOW", "MARKET_COLUMNS", "STATE_BEST", "STATE_RECLAIM", "STATE_ADVICE", "stock_state", "put_ready",
           "watch_universe", "scan_table", "yf_results_date", "resolve_closes", "listed_tickers", "default_symbol", "compute_dma", "fetch_closes", "yf_fetcher",
           "held_stocks", "normalise_market", "refresh", "apply_to_entries", "broken_table"]
