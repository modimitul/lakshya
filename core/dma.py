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
                  "broke_on", "days_below", "status", "updated_at"]
SKIP_SYMBOLS = {"-", "SKIP", "NONE"}

Fetcher = Callable[[str], pd.Series]


# ------------------------------------------------------------------ symbols --
def default_symbol(stock: str) -> str:
    """'RELIANCE' -> 'RELIANCE.NS'; 'GOLD BEES' -> 'GOLDBEES.NS'."""
    s = "".join(str(stock or "").upper().split())
    return f"{s}.NS" if s else ""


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
    return {
        "last_close": round(last_close, 2),
        "last_date": pd.Timestamp(c.index[-1]).normalize(),
        "dma200": round(dma, 2),
        "pct_vs_dma": round((last_close / dma - 1) * 100, 2) if dma else float("nan"),
        "below": bool(below),
        "broke_on": broke_on,
        "days_below": int(days_below),
    }


# ----------------------------------------------------------------- fetching --
def yf_fetcher(symbol: str) -> pd.Series:
    """Daily closes for one ticker from Yahoo Finance (raises on network/rate-limit errors)."""
    import yfinance as yf

    hist = yf.Ticker(symbol).history(period=HISTORY_PERIOD, interval="1d", auto_adjust=False)
    if hist is None or hist.empty or "Close" not in hist.columns:
        return pd.Series(dtype=float)
    return hist["Close"]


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


def refresh(stocks: list[str], market: pd.DataFrame | None, fetcher: Fetcher | None = None,
            pause: float = 0.6, now: dt.datetime | None = None) -> tuple[pd.DataFrame, dict]:
    """Fetch and compute the 200 DMA for `stocks`. Returns the updated market frame and a summary
    {ok: [...], failed: {stock: reason}, skipped: [...]}. Rows for stocks not in `stocks` are kept."""
    mk = normalise_market(market).set_index("stock")
    now = now or dt.datetime.now()
    summary: dict = {"ok": [], "failed": {}, "skipped": []}
    for i, stock in enumerate(sorted({str(s).strip().upper() for s in stocks if str(s).strip()})):
        if stock not in mk.index:
            mk.loc[stock] = pd.Series({c: pd.NA for c in MARKET_COLUMNS if c != "stock"})
        sym = mk.at[stock, "symbol"]
        sym = _norm_symbol(sym) if isinstance(sym, str) and sym.strip() else default_symbol(stock)
        mk.at[stock, "symbol"] = sym
        if sym in SKIP_SYMBOLS or not sym:
            mk.at[stock, "status"] = "Skipped (no symbol)"
            summary["skipped"].append(stock)
            continue
        if i and pause > 0:
            time.sleep(pause)   # be gentle with the data source
        try:
            closes, used = fetch_closes(sym, fetcher)
        except Exception as exc:  # noqa: BLE001
            mk.at[stock, "status"] = f"Fetch failed: {str(exc)[:80]}"
            summary["failed"][stock] = str(exc)[:120]
            continue
        res = compute_dma(closes)
        if res is None:
            reason = "No price history" if closes is None or len(closes) == 0 else \
                f"Only {len(closes.dropna())} days of prices (need {WINDOW})"
            mk.at[stock, "status"] = f"{reason} — check the symbol"
            summary["failed"][stock] = reason
            continue
        for k, v in res.items():
            mk.at[stock, k] = v
        mk.at[stock, "symbol"] = used
        mk.at[stock, "status"] = "OK"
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


__all__ = ["WINDOW", "MARKET_COLUMNS", "default_symbol", "compute_dma", "fetch_closes", "yf_fetcher",
           "held_stocks", "normalise_market", "refresh", "apply_to_entries", "broken_table"]
