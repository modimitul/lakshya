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

import numpy as np
import pandas as pd

log = logging.getLogger("lakshya.dma")

WINDOW = 200
HISTORY_PERIOD = "2y"            # ~490 trading days: enough for the DMA and the day it was broken
DMA_CLASSES = ("Equity", "ETF")  # mutual funds, liquid and debt funds have NAVs, not traded prices
MARKET_COLUMNS = ["stock", "symbol", "last_close", "last_date", "dma200", "pct_vs_dma", "below",
                  "broke_on", "days_below", "dma50", "dma_slope", "dma_trend", "high_52w", "pct_below_high",
                  "days_above", "above_since", "reclaimed", "state", "next_results", "results_source",
                  "symbol_source", "status", "updated_at",
                  # daily candles (latest session) and streaks
                  "candle_date", "day_open", "day_high", "day_low", "prev_high", "prev_low",
                  "red_streak", "green_streak", "streak_change_pct", "low_break_days", "high_break_days",
                  # current market price (separate quick fetch)
                  "cmp", "cmp_time",
                  # lifetime (all-time) high: full history re-checked monthly, topped up from daily highs
                  "ath", "ath_date", "ath_source", "ath_checked", "pct_below_ath"]
ATH_RECHECK_DAYS = 30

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


NOT_FNO = "Not in F&O"


def put_ready(row, today: dt.date | None = None, fno: set | None = None) -> str:
    """Scan verdict from the automatable checklist points: trend + location (the state) and the
    calendar (no results inside a monthly expiry). Only F&O stocks can have a put sold on them, so
    when `fno` is given, stocks outside it are "Not in F&O". Strike, option prices, business and size
    are still yours to check."""
    if fno is not None and str(row.get("stock") or "").strip().upper() not in fno:
        return NOT_FNO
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
def _closes(data) -> pd.Series:
    """Close prices from a fetcher result (a Close series, or an OHLC frame)."""
    if data is None:
        return pd.Series(dtype=float)
    if isinstance(data, pd.DataFrame):
        return data["Close"] if "Close" in data.columns else pd.Series(dtype=float)
    return data


def yf_fetcher(symbol: str, period: str = HISTORY_PERIOD) -> pd.DataFrame:
    """Daily candles (Open/High/Low/Close) for one ticker from Yahoo Finance (raises on network or
    rate-limit errors)."""
    import yfinance as yf

    hist = yf.Ticker(symbol).history(period=period, interval="1d", auto_adjust=False)
    if hist is None or hist.empty or "Close" not in hist.columns:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close"])
    return hist[[c for c in ("Open", "High", "Low", "Close") if c in hist.columns]]


def yf_ath_fetcher(symbol: str) -> tuple[float, pd.Timestamp]:
    """Lifetime high from Yahoo's full monthly history (split-adjusted). (nan, NaT) when unavailable."""
    import yfinance as yf

    hist = yf.Ticker(symbol).history(period="max", interval="1mo", auto_adjust=False)
    if hist is None or hist.empty or "High" not in hist.columns:
        return float("nan"), pd.NaT
    hi = pd.to_numeric(hist["High"], errors="coerce").dropna()
    hi = hi[hi > 0]
    if hi.empty:
        return float("nan"), pd.NaT
    when = pd.Timestamp(hi.idxmax())
    if when.tzinfo is not None:
        when = when.tz_localize(None)
    return float(hi.max()), when.normalize()


def _highs(data) -> pd.Series:
    """Daily highs from an OHLC frame (closes when there is no High column)."""
    if isinstance(data, pd.DataFrame):
        col = "High" if "High" in data.columns else ("Close" if "Close" in data.columns else None)
        if col is None:
            return pd.Series(dtype=float)
        return pd.to_numeric(data[col], errors="coerce").dropna()
    return pd.to_numeric(pd.Series(data), errors="coerce").dropna()


def update_ath(mk: pd.DataFrame, stock: str, data, used: str, now, ath_fetcher=None) -> None:
    """Keep the lifetime high current: the larger of the stored high, the latest daily highs and (at most
    once every ATH_RECHECK_DAYS) Yahoo's full history. Never raises."""
    prev = pd.to_numeric(mk.at[stock, "ath"], errors="coerce")
    prev_date = pd.to_datetime(mk.at[stock, "ath_date"], errors="coerce")
    src = str(mk.at[stock, "ath_source"]) if pd.notna(mk.at[stock, "ath_source"]) else ""
    checked = pd.to_datetime(mk.at[stock, "ath_checked"], errors="coerce")
    best, best_date = (float(prev), prev_date) if pd.notna(prev) else (float("nan"), pd.NaT)
    highs = _highs(data)
    if not highs.empty:
        h, d = float(highs.max()), pd.Timestamp(highs.idxmax())
        if d.tzinfo is not None:
            d = d.tz_localize(None)
        if not (best >= h):
            best, best_date = h, d.normalize()
            if not src:
                src = "2-year high"
    due = pd.isna(checked) or (pd.Timestamp(now) - checked).days >= ATH_RECHECK_DAYS
    if ath_fetcher is not None and due:
        try:
            h, d = ath_fetcher(used)
            mk.at[stock, "ath_checked"] = pd.Timestamp(now).normalize()
            if pd.notna(h):
                src = "Lifetime"
                if not (best >= float(h)):
                    best, best_date = float(h), pd.Timestamp(d) if pd.notna(d) else pd.NaT
        except Exception:  # noqa: BLE001 - optional extra, never fails the refresh
            pass
    if pd.isna(best):
        return
    mk.at[stock, "ath"] = round(best, 2)
    mk.at[stock, "ath_date"] = best_date
    mk.at[stock, "ath_source"] = src or "2-year high"
    last = pd.to_numeric(mk.at[stock, "last_close"], errors="coerce")
    if pd.notna(last) and best > 0:
        mk.at[stock, "pct_below_ath"] = round((best - float(last)) / best * 100, 2)


def yf_quote_fetcher(symbol: str) -> pd.DataFrame:
    """The last few daily candles; during market hours the latest one is today's, so its close is the
    current price (Yahoo's NSE quotes can be delayed by about 15 minutes)."""
    return yf_fetcher(symbol, period="5d")


def compute_candles(ohlc) -> dict:
    """Streaks from daily candles, counted back from the latest session:
    red/green = consecutive candles closing below/above their open; low/high breaks = consecutive
    sessions whose low/high went under/over the previous session's low/high."""
    out = {c: float("nan") for c in ("day_open", "day_high", "day_low", "prev_high", "prev_low",
                                     "streak_change_pct")}
    out.update({"candle_date": pd.NaT, "red_streak": float("nan"), "green_streak": float("nan"),
                "low_break_days": float("nan"), "high_break_days": float("nan")})
    if not isinstance(ohlc, pd.DataFrame) or not {"Open", "High", "Low", "Close"} <= set(ohlc.columns):
        return out
    d = ohlc[["Open", "High", "Low", "Close"]].apply(pd.to_numeric, errors="coerce").dropna()
    if d.empty:
        return out
    d = d.sort_index()

    def run(flags: list[bool]) -> int:
        n = 0
        for f in reversed(flags):
            if not f:
                break
            n += 1
        return n

    red = run((d["Close"] < d["Open"]).tolist())
    green = run((d["Close"] > d["Open"]).tolist())
    lows = run((d["Low"] < d["Low"].shift(1)).iloc[1:].tolist()) if len(d) > 1 else 0
    highs = run((d["High"] > d["High"].shift(1)).iloc[1:].tolist()) if len(d) > 1 else 0
    streak = red or green
    if streak and len(d) > streak:
        before = float(d["Close"].iloc[-1 - streak])
        out["streak_change_pct"] = round((float(d["Close"].iloc[-1]) / before - 1) * 100, 2) if before else float("nan")
    last = d.iloc[-1]
    out.update({
        "candle_date": pd.Timestamp(d.index[-1]).tz_localize(None).normalize()
        if getattr(d.index[-1], "tzinfo", None) else pd.Timestamp(d.index[-1]).normalize(),
        "day_open": round(float(last["Open"]), 2), "day_high": round(float(last["High"]), 2),
        "day_low": round(float(last["Low"]), 2),
        "prev_high": round(float(d["High"].iloc[-2]), 2) if len(d) > 1 else float("nan"),
        "prev_low": round(float(d["Low"].iloc[-2]), 2) if len(d) > 1 else float("nan"),
        "red_streak": int(red), "green_streak": int(green),
        "low_break_days": int(lows), "high_break_days": int(highs),
    })
    return out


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
    """Prices for `symbol` (a Close series or an OHLC frame, as the fetcher returns them), retrying
    transient errors with exponential backoff. An empty result for an `.NS` symbol is retried once as
    `.BO`. Returns (prices, symbol actually used)."""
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
        if closes is not None and len(_closes(closes).dropna()) > 0:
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
        if len(_closes(closes).dropna()) > 0:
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
        if len(_closes(closes).dropna()) > 0:
            return closes, used, "search"
    return pd.Series(dtype=float), default, ""


def refresh(stocks: list[str], market: pd.DataFrame | None, fetcher: Fetcher | None = None,
            pause: float = 0.6, now: dt.datetime | None = None,
            results_fetcher: Callable[[str], pd.Timestamp] | None = None,
            tickers: dict | None = None, searcher=None, ath_fetcher=None) -> tuple[pd.DataFrame, dict]:
    """Fetch and compute the 200 DMA for `stocks`. Returns the updated market frame and a summary
    {ok: [...], failed: {stock: reason}, skipped: [...]}. Rows for stocks not in `stocks` are kept.
    The lifetime high uses Yahoo's full history only on the live data path (or a given ath_fetcher)."""
    mk = normalise_market(market).set_index("stock")
    if ath_fetcher is None and fetcher in (None, yf_fetcher):
        ath_fetcher = yf_ath_fetcher
    now = now or dt.datetime.now()
    summary: dict = {"ok": [], "failed": {}, "skipped": [], "histories": {}}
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
            data, used, src = resolve_closes(stock, typed, by_user, remembered, fetcher, searcher)
        except Exception as exc:  # noqa: BLE001
            mk.at[stock, "status"] = f"Fetch failed: {str(exc)[:80]}"
            summary["failed"][stock] = str(exc)[:120]
            continue
        closes = _closes(data)
        mk.at[stock, "symbol"] = used
        if len(closes.dropna()) > 0:
            # prices found: the ticker is right even if the history is too short for a 200 DMA
            summary["histories"][stock] = data
            mk.at[stock, "symbol_source"] = "you" if by_user else src
            for k, v in compute_candles(data).items():
                mk.at[stock, k] = v
            mk.at[stock, "updated_at"] = pd.Timestamp(now)
        res = compute_dma(closes)
        if res is None:
            if len(closes.dropna()) == 0:
                reason = ("No prices for your ticker — check it" if by_user else
                          "Not found on NSE/BSE — type its ticker in Stocks Management")
                summary["failed"][stock] = reason
            else:
                reason = (f"Listed recently: {len(closes.dropna())} days of prices, a 200 DMA needs {WINDOW}")
                mk.at[stock, "last_close"] = round(float(closes.dropna().iloc[-1]), 2)
                summary.setdefault("short", []).append(stock)
            mk.at[stock, "status"] = reason
            continue
        for k, v in res.items():
            mk.at[stock, k] = v
        mk.at[stock, "symbol"] = used
        mk.at[stock, "symbol_source"] = "you" if by_user else src
        mk.at[stock, "status"] = "OK"
        update_ath(mk, stock, data, used, now, ath_fetcher)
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


HISTORY_COLUMNS = ["stock", "date", "open", "high", "low", "close"]


def streaks_from_history(history: pd.DataFrame) -> pd.DataFrame:
    """Per stock, counted back from its latest session:
    red / green   = candles in a row closing below / above their own open (the candle's colour);
    down / up     = sessions in a row closing below / above the previous close (a "red day" in most apps);
    low / high breaks = sessions in a row whose low / high went under / over the previous session's.
    Also the move over the longer red or green run, the last close and the latest candle's levels."""
    cols = ["stock", "red", "green", "down", "up", "red_move", "green_move", "low_breaks", "high_breaks",
            "last_date", "last_close", "day_high", "day_low", "prev_high", "prev_low"]
    if history is None or history.empty:
        return pd.DataFrame(columns=cols)

    def run(flags) -> int:
        n = 0
        for f in reversed(list(flags)):
            if not f:
                break
            n += 1
        return n

    out = []
    h = history.copy()
    h["date"] = pd.to_datetime(h["date"], errors="coerce")
    for c in ("open", "high", "low", "close"):
        h[c] = pd.to_numeric(h[c], errors="coerce")
    for stock, g in h.dropna(subset=["date", "close"]).sort_values("date").groupby("stock"):
        g = g.drop_duplicates("date", keep="last")
        c = g["close"].to_numpy()
        o = g["open"].to_numpy()
        has_open = g["open"].notna().all()
        red = run(c < o) if has_open else 0
        green = run(c > o) if has_open else 0
        prev = g["close"].shift(1).to_numpy()
        down = run((c < prev)[1:]) if len(c) > 1 else 0
        up = run((c > prev)[1:]) if len(c) > 1 else 0
        lows = g["low"].to_numpy()
        highs = g["high"].to_numpy()
        lb = run((lows[1:] < lows[:-1])) if len(c) > 1 and g["low"].notna().all() else 0
        hb = run((highs[1:] > highs[:-1])) if len(c) > 1 and g["high"].notna().all() else 0

        def move(n_red_open, n_close):
            n = max(n_red_open, n_close)
            if n and len(c) > n and c[-1 - n]:
                return round((c[-1] / c[-1 - n] - 1) * 100, 2)
            return float("nan")

        out.append({"stock": stock, "red": int(red), "green": int(green), "down": int(down), "up": int(up),
                    "red_move": move(red, down), "green_move": move(green, up),
                    "low_breaks": int(lb), "high_breaks": int(hb), "last_date": g["date"].iloc[-1],
                    "last_close": float(c[-1]), "day_high": float(highs[-1]) if len(highs) else float("nan"),
                    "day_low": float(lows[-1]) if len(lows) else float("nan"),
                    "prev_high": float(highs[-2]) if len(highs) > 1 else float("nan"),
                    "prev_low": float(lows[-2]) if len(lows) > 1 else float("nan")})
    return pd.DataFrame(out, columns=cols)


def histories_to_frame(histories: dict, previous: pd.DataFrame | None = None) -> pd.DataFrame:
    """{stock: OHLC frame or Close series} -> one long table; stocks not refreshed keep their rows."""
    parts = []
    for stock, data in histories.items():
        if isinstance(data, pd.DataFrame) and "Close" in data.columns:
            d = data
        else:
            d = pd.DataFrame({"Close": _closes(data)})
        idx = pd.to_datetime(d.index)
        idx = idx.tz_localize(None) if getattr(idx, "tz", None) is not None else idx
        parts.append(pd.DataFrame({
            "stock": stock, "date": idx.normalize(),
            "open": pd.to_numeric(d.get("Open"), errors="coerce") if "Open" in d else np.nan,
            "high": pd.to_numeric(d.get("High"), errors="coerce") if "High" in d else np.nan,
            "low": pd.to_numeric(d.get("Low"), errors="coerce") if "Low" in d else np.nan,
            "close": pd.to_numeric(d["Close"], errors="coerce"),
        }).reset_index(drop=True))
    fresh = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=HISTORY_COLUMNS)
    if previous is not None and not previous.empty:
        keep = previous[~previous["stock"].isin(list(histories))]
        fresh = pd.concat([keep, fresh], ignore_index=True)
    return fresh[HISTORY_COLUMNS]


def closes_for(history: pd.DataFrame | None, stock: str) -> pd.Series:
    if history is None or history.empty:
        return pd.Series(dtype=float)
    h = history[history["stock"] == stock].sort_values("date")
    return pd.Series(h["close"].to_numpy(dtype=float), index=pd.to_datetime(h["date"]))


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
    """Every Stocks Management row gets a ticker check (equities, ETFs, indices, funds)."""
    if stocks_list is None or stocks_list.empty or "stock" not in stocks_list.columns:
        return []
    return sorted({str(n).strip().upper() for n in stocks_list["stock"] if str(n).strip()})


def watch_universe(stocks_list: pd.DataFrame | None) -> list[str]:
    """Stocks Management entries with a market cap (large/mid/small cap equities) — put candidates
    you may not hold yet. Indices, ETFs and funds have no market cap and are left out."""
    if stocks_list is None or stocks_list.empty or "stock" not in stocks_list.columns:
        return []
    cap = stocks_list.get("marketcap", pd.Series("", index=stocks_list.index)).astype(str).str.lower()
    keep = cap.str.contains("cap", na=False)
    return sorted({str(x).strip().upper() for x in stocks_list.loc[keep, "stock"] if str(x).strip()})


def fno_stocks(stocks_list: pd.DataFrame | None, trades_frames: list | None = None) -> set[str]:
    """Stocks with futures & options: ticked F&O in Stocks Management, plus every underlying that
    appears in a futures or options trade in any Trading Book — unless F&O was unticked by hand
    (fno_manual) in Stocks Management."""
    out: set[str] = set()
    manual_off: set[str] = set()                 # unticked by hand in Stocks Management: stays off
    truthy = (lambda v: str(v).strip().lower() in ("true", "yes", "y", "1", "✓"))
    if stocks_list is not None and not stocks_list.empty and "fno" in stocks_list.columns:
        flag = stocks_list["fno"].map(truthy)
        out |= {str(x).strip().upper() for x in stocks_list.loc[flag, "stock"]}
        if "fno_manual" in stocks_list.columns:
            man = stocks_list["fno_manual"].map(truthy)
            manual_off = {str(x).strip().upper() for x in stocks_list.loc[man & ~flag, "stock"]}
    from .categories import trade_category
    for tr in trades_frames or []:
        if tr is None or tr.empty or "stock" not in tr.columns or "type" not in tr.columns:
            continue
        cat = tr.apply(trade_category, axis=1)
        out |= {str(x).strip().upper() for x in tr.loc[cat == "Futures & Options", "stock"] if str(x).strip()}
    return out - manual_off


def large_caps(stocks_list: pd.DataFrame | None) -> set[str]:
    """Stocks marked Large cap in Stocks Management."""
    if stocks_list is None or stocks_list.empty or "marketcap" not in stocks_list.columns:
        return set()
    cap = stocks_list["marketcap"].astype(str).str.lower()
    return {str(x).strip().upper() for x in stocks_list.loc[cap.str.contains("large", na=False), "stock"]}


def fetch_cmp(stocks: list[str], market: pd.DataFrame | None, tickers: dict | None = None,
              fetcher: Fetcher | None = None, searcher=None, pause: float = 0.3,
              now: dt.datetime | None = None) -> tuple[pd.DataFrame, dict]:
    """Current market price for `stocks` (latest daily candle's close). Uses the ticker already
    found for each stock, otherwise resolves it like the daily job."""
    mk = normalise_market(market).set_index("stock")
    now = now or dt.datetime.now()
    summary: dict = {"ok": [], "failed": {}}
    for i, stock in enumerate(sorted({str(x).strip().upper() for x in stocks if str(x).strip()})):
        if stock not in mk.index:
            mk.loc[stock] = pd.Series({c: pd.NA for c in MARKET_COLUMNS if c != "stock"})
        row_sym = mk.at[stock, "symbol"] if isinstance(mk.at[stock, "symbol"], str) else ""
        known = bool(row_sym) and pd.notna(mk.at[stock, "symbol_source"]) and str(mk.at[stock, "symbol_source"]) != ""
        by_user = str(mk.at[stock, "symbol_source"]) == "you"
        typed = row_sym if by_user else (str((tickers or {}).get(stock) or "") or None)
        if i and pause > 0:
            time.sleep(pause)
        try:
            data, used, _src = resolve_closes(stock, typed, by_user, row_sym if known else None,
                                              fetcher or yf_quote_fetcher, searcher)
        except Exception as exc:  # noqa: BLE001
            summary["failed"][stock] = str(exc)[:120]
            continue
        c = _closes(data).dropna()
        if c.empty:
            summary["failed"][stock] = "no price"
            continue
        mk.at[stock, "cmp"] = round(float(c.iloc[-1]), 2)
        mk.at[stock, "cmp_time"] = pd.Timestamp(now)
        if not known:
            mk.at[stock, "symbol"] = used
        summary["ok"].append(stock)
    return mk.reset_index()[MARKET_COLUMNS], summary


EXIT_DRAWDOWN_PCT = 25.0     # PDF: down 25–30% from cost -> re-read the thesis
RESULTS_WAIT_DAYS = 14


def suggestion(row, avg_cost: float, price: float, today: dt.date | None = None) -> tuple[str, str]:
    """Mechanical Hold / Exit / Buy signal from the price trend and the results calendar.
    `row` is the stock's market row (state, trend, next results). Not advice: business and thesis
    checks (exit signals, fall type) are the owner's."""
    today = today or dt.date.today()
    state = str(row.get("state") or "") if row is not None else ""
    if not state:
        return "Hold", "No 200 DMA data yet — fetch prices"
    dd = (1 - price / avg_cost) * 100 if avg_cost and price and pd.notna(price) else 0.0
    nr = pd.to_datetime(row.get("next_results"), errors="coerce")
    days_to_results = (nr.date() - today).days if pd.notna(nr) else None
    if state == STATE_BELOW_FALLING and dd >= EXIT_DRAWDOWN_PCT:
        return "Exit", (f"Below a falling 200 DMA and {dd:.0f}% under cost — re-read the thesis; trim a third "
                        "to a half if any exit signal fired")
    if state in (STATE_BELOW_FALLING, STATE_BELOW):
        return "Hold", ("Below a falling 200 DMA — no adds; re-read the thesis" if state == STATE_BELOW_FALLING
                        else "Below the 200 DMA — add only after two closes back above")
    if state in (STATE_BEST, STATE_RECLAIM):
        if days_to_results is not None and 0 <= days_to_results <= RESULTS_WAIT_DAYS:
            return "Hold", f"Trend is fine but results in {days_to_results} day(s) — decide after the numbers"
        return "Buy", ("Pullback in an uptrend (5–12% off the high, above a rising 200 DMA)" if state == STATE_BEST
                       else "Just back above the 200 DMA after a base")
    if state == STATE_HIGH:
        return "Hold", "At or near the 52-week high — don't chase"
    if state == STATE_FIRST_CLOSE:
        return "Hold", "One close back above the 200 DMA — wait for a second"
    if state == STATE_ABOVE_FALLING:
        return "Hold", "Above a still-falling 200 DMA — wait for it to flatten"
    return "Hold", "Above the 200 DMA but well off the high — check support before adding"


def scan_table(stocks: list[str], market: pd.DataFrame, held: pd.DataFrame | None = None,
               today: dt.date | None = None, fno: set | None = None) -> pd.DataFrame:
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
    mk["put_ready"] = [put_ready(r, today, fno) for r in mk.to_dict("records")]
    return mk.reset_index(drop=True)


__all__ = ["histories_to_frame", "closes_for", "HISTORY_COLUMNS", "NOT_FNO", "fno_stocks", "large_caps", "fetch_cmp", "suggestion", "compute_candles",
           "yf_quote_fetcher", "WINDOW", "MARKET_COLUMNS", "STATE_BEST", "STATE_RECLAIM", "STATE_ADVICE", "stock_state", "put_ready",
           "watch_universe", "scan_table", "yf_results_date", "resolve_closes", "listed_tickers", "default_symbol", "compute_dma", "fetch_closes", "yf_fetcher",
           "held_stocks", "normalise_market", "refresh", "apply_to_entries", "broken_table"]
