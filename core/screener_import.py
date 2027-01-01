"""Read a Screener.in screen export (the screen's "Export" CSV, or the same table saved as Excel).

Screener.in has no API; its help pages point to Export for getting screen results into other tools,
and its terms are personal, non-commercial use — so the app never fetches from screener.in: the person
exports their own screen and uploads it here, where it is kept on their own server.

Columns are matched by name, loosely (Screener's export headers and the on-screen short names both
work): Name, NSE Code, Industry, Current Price / CMP, Price to Earning / P/E, Industry PE / Ind PE,
and any of Historical PE 3Years / 5Years / 7Years / 10Years (shown on screen as 3Yrs PE, 5Yrs PE, …) or a
Median PE column. Screener describes its historical P/E as the average across all trading days of the
period (its changelog calls it the median P/E algorithm).
"""

from __future__ import annotations

import io
import re

import pandas as pd

VAL_COLUMNS = ["stock", "name", "nse_code", "industry", "cmp", "pe", "ind_pe", "hist_pe_3", "hist_pe_5",
               "hist_pe_7", "hist_pe_10", "median_pe"]
HIST_LABELS = {"hist_pe_3": "3-year", "hist_pe_5": "5-year", "hist_pe_7": "7-year", "hist_pe_10": "10-year",
               "median_pe": "Median"}


class ScreenerImportError(ValueError):
    """Shown to the person."""


def _key(h: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(h).lower())


def _target(h: str) -> str | None:
    k = _key(h)
    if k in ("name", "companyname", "company"):
        return "name"
    if k in ("nsecode", "nse", "nsesymbol", "symbol", "nsesym"):
        return "nse_code"
    if k in ("industry", "industrygroup", "sector"):
        return "industry"
    if k in ("currentprice", "cmp", "cmprs", "price", "ltp"):
        return "cmp"
    if k in ("pricetoearning", "pe", "stockpe", "peratio", "ttmpe"):
        return "pe"
    if k in ("industrype", "indpe", "industrype1", "sectorpe"):
        return "ind_pe"
    if k in ("medianpe", "historicalmedianpe", "pemedian"):
        return "median_pe"
    m = re.search(r"(10|3|5|7)", k)
    has_pe = re.search(r"(?<![a-z])(p/?e)(?![a-z])", str(h).lower()) is not None
    if m and has_pe and any(w in k for w in ("hist", "yrs", "years", "year", "yr", "median", "avg")):
        return f"hist_pe_{m.group(1)}"
    return None


def read(data: bytes, filename: str = "") -> tuple[pd.DataFrame, list[str]]:
    """(table with VAL_COLUMNS minus 'stock', notes about what was found)."""
    name = (filename or "").lower()
    try:
        if name.endswith((".xlsx", ".xls")):
            raw = pd.read_excel(io.BytesIO(data))
        else:
            text = data.decode("utf-8-sig", errors="replace")
            raw = pd.read_csv(io.StringIO(text))
    except Exception as exc:  # noqa: BLE001
        raise ScreenerImportError(f"Couldn't open this file as a table ({exc.__class__.__name__}).") from exc
    if raw.empty:
        raise ScreenerImportError("The file has no rows.")
    mapping = {}
    for col in raw.columns:
        t = _target(col)
        if t and t not in mapping.values():
            mapping[col] = t
    got = set(mapping.values())
    if "pe" not in got or not ({"name", "nse_code"} & got):
        raise ScreenerImportError(
            "Need at least a Name (or NSE Code) column and a P/E (Price to Earning) column. Columns found: "
            + ", ".join(map(str, raw.columns)))
    out = raw[list(mapping)].rename(columns=mapping)
    for c in VAL_COLUMNS[1:]:
        if c not in out.columns:
            out[c] = pd.NA
    for c in ("cmp", "pe", "ind_pe", "hist_pe_3", "hist_pe_5", "hist_pe_7", "hist_pe_10", "median_pe"):
        out[c] = pd.to_numeric(out[c].astype(str).str.replace(",", "").str.strip(), errors="coerce")
    for c in ("name", "nse_code", "industry"):
        out[c] = out[c].astype("string").str.strip()
    out = out[out["name"].notna() | out["nse_code"].notna()].reset_index(drop=True)
    notes = []
    if "ind_pe" not in got:
        notes.append("No Industry PE column — add **Industry PE** in Screener's *Edit columns* to compare with "
                     "the industry.")
    if not got & set(HIST_LABELS):
        notes.append("No historical P/E column — add **Historical PE 5Years** (or 3/7/10 years, or Median PE) in "
                     "*Edit columns* to compare with the stock's own history.")
    if "nse_code" not in got:
        notes.append("No NSE Code column — stocks are matched by name, which can miss some.")
    return out[VAL_COLUMNS[1:]], notes


def _norm(s: str) -> str:
    s = re.sub(r"\b(ltd|limited|the|india|co|corp|corporation)\b", " ", str(s).lower())
    return re.sub(r"[^a-z0-9]", "", s)


def _s(v) -> str:
    """Text of a cell, '' when it is empty (NaN / NA / None)."""
    try:
        if v is None or pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    return str(v).strip()


def match_stocks(table: pd.DataFrame, stock_list: pd.DataFrame | None, names: set[str]) -> pd.Series:
    """The app's stock name for each row: by NSE code (Stocks Management ticker or the stock name itself),
    then by company name; the NSE code (or name) when nothing matches."""
    by_ticker: dict[str, str] = {}
    by_name: dict[str, str] = {}
    if stock_list is not None and not stock_list.empty:
        for _, r in stock_list.iterrows():
            stock = _s(r.get("stock")).upper()
            t = _s(r.get("ticker")).upper().replace(".NS", "").replace(".BO", "")
            if t and t != "NAN":
                by_ticker[t] = stock
            by_name[_norm(stock)] = stock
    for n in names:
        by_ticker.setdefault(str(n).upper(), str(n).upper())
        by_name.setdefault(_norm(n), str(n).upper())
    out = []
    for _, r in table.iterrows():
        code = _s(r.get("nse_code")).upper()
        nm = _s(r.get("name"))
        hit = by_ticker.get(code) if code else None
        hit = hit or (by_name.get(_norm(nm)) if nm else None) or (by_name.get(_norm(code)) if code else None)
        out.append(hit or (code if code else nm.upper()))
    return pd.Series(out, index=table.index)


def view_of(pe, hist, ind) -> str:
    """Cheap / expensive against its own history and its industry."""
    def cmp(a, b):
        if not (pd.notna(a) and pd.notna(b) and b > 0):
            return None
        return a < b
    h, i = cmp(pe, hist), cmp(pe, ind)
    if h is None and i is None:
        return "Not enough data"
    if h is not False and i is not False:
        return "Cheap vs history and industry" if (h and i) else ("Cheap vs history" if h else "Cheap vs industry")
    if h is not True and i is not True:
        return "Expensive vs history and industry" if (h is False and i is False) else (
            "Expensive vs history" if h is False else "Expensive vs industry")
    return "Cheap vs history, expensive vs industry" if h else "Expensive vs history, cheap vs industry"


def strategy_for(view: str, *, fno: bool, state: str, below: bool, falling: bool, held: bool,
                 large_cap: bool, index: bool) -> tuple[str, str]:
    """(strategy, why) from valuation and trend. Puts only where the stock is cheap and the trend is not
    against you; calls only where it is expensive and the trend has turned; otherwise a far range trade or
    nothing. Not advice."""
    cheap = view.startswith("Cheap vs history and") or view in ("Cheap vs history", "Cheap vs industry")
    dear = view.startswith("Expensive vs history and") or view in ("Expensive vs history", "Expensive vs industry")
    if not fno:
        if cheap:
            return "No options (not in F&O)", "Cheap — accumulate in the cash market on dips, if the business is sound"
        if dear:
            return "No options (not in F&O)", "Expensive — hold what you have; no fresh buying"
        return "No options (not in F&O)", "Mixed valuation"
    from .option_scan import BULL_PUT, NAKED_PUT, PUT_OR_SPREAD

    put = NAKED_PUT if index else (PUT_OR_SPREAD if large_cap else BULL_PUT)
    if cheap:
        if below and falling:
            return "Wait", "Cheap, but below a falling 200 DMA — sell puts after it reclaims the 200 DMA (your rule)"
        return put, "Cheap and the trend is not against you — get paid to wait for a lower entry"
    if dear:
        if below or falling:
            return "Bear Call Spread", "Expensive and the trend has turned down — sell a call spread above the price"
        if held:
            return "Covered Call", "Expensive but still rising — sell a far call against shares you hold"
        return "Skip", "Expensive but still rising — no naked or spread calls against an uptrend"
    if below and falling:
        return "Bear Call Spread", "Mixed valuation and a falling 200 DMA — follow the trend with a call spread above"
    if not below and not falling:
        return "Bull Put Spread", "Mixed valuation but the trend is up — a put spread below, loss capped"
    return "Iron Condor (far OTM)", "Mixed valuation and no clear trend — a far range trade on both sides, or skip"


__all__ = ["read", "match_stocks", "view_of", "strategy_for", "ScreenerImportError", "VAL_COLUMNS", "HIST_LABELS"]
