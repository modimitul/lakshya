"""Find the exchange ticker for a stock name.

Holdings and the Stocks Management list use whatever name was typed ("BAJAJ FINANCE",
"ASIANPAINTS"), while prices are looked up by NSE ticker (BAJFINANCE.NS, ASIANPAINT.NS).
Resolution order, first match with price history wins:

1. a ticker the user typed (Stocks Management "Ticker" column or the 200 DMA status list);
2. a ticker found automatically on an earlier run;
3. the built-in alias list below (common names and typos of well-known NSE stocks);
4. the name itself with spaces removed;
5. Yahoo Finance search by name (NSE result preferred, BSE next).
"""

from __future__ import annotations

import re
from typing import Callable

Searcher = Callable[[str], list[str]]

# key: name upper-cased with everything except letters/digits removed (and LTD/LIMITED dropped)
_ALIASES = {
    "ASIANPAINTS": "ASIANPAINT", "ASIANPAINT": "ASIANPAINT",
    "BAJAJFINANCE": "BAJFINANCE", "BAJFINANCE": "BAJFINANCE",
    "BAJAJFINSERV": "BAJAJFINSV", "BAJAJFINSV": "BAJAJFINSV",
    "BAJAJHOLDINGS": "BAJAJHLDNG", "BAJAJHOLDINGSINVESTMENT": "BAJAJHLDNG", "BAJAJHLDNG": "BAJAJHLDNG",
    "BAJAJAUTO": "BAJAJ-AUTO", "BAJAJHOUSINGFINANCE": "BAJAJHFL",
    "BERGERPAINT": "BERGEPAINT", "BERGERPAINTS": "BERGEPAINT", "BERGEPAINT": "BERGEPAINT",
    "HDFCBANK": "HDFCBANK", "ICICIBANK": "ICICIBANK", "AXISBANK": "AXISBANK",
    "KOTAKBANK": "KOTAKBANK", "KOTAKMAHINDRABANK": "KOTAKBANK",
    "SBI": "SBIN", "STATEBANKOFINDIA": "SBIN", "STATEBANK": "SBIN",
    "INDUSINDBANK": "INDUSINDBK", "BANKOFBARODA": "BANKBARODA", "CANARABANK": "CANBK",
    "PUNJABNATIONALBANK": "PNB",
    "LT": "LT", "LANDT": "LT", "LARSEN": "LT", "LARSENTOUBRO": "LT", "LARSENANDTOUBRO": "LT",
    "LTIMINDTREE": "LTIM", "LTTECHNOLOGYSERVICES": "LTTS", "LTTS": "LTTS",
    "MM": "M&M", "MANDM": "M&M", "MAHINDRAMAHINDRA": "M&M", "MAHINDRAANDMAHINDRA": "M&M",
    "MARUTISUZUKI": "MARUTI", "MARUTISUZUKIINDIA": "MARUTI",
    "HINDUSTANUNILEVER": "HINDUNILVR", "HUL": "HINDUNILVR",
    "BHARTIAIRTEL": "BHARTIARTL", "AIRTEL": "BHARTIARTL",
    "SUNPHARMA": "SUNPHARMA", "SUNPHARMACEUTICAL": "SUNPHARMA", "SUNPHARMACEUTICALINDUSTRIES": "SUNPHARMA",
    "DRREDDY": "DRREDDY", "DRREDDYS": "DRREDDY", "DRREDDYSLABORATORIES": "DRREDDY",
    "DIVISLAB": "DIVISLAB", "DIVIS": "DIVISLAB", "DIVISLABORATORIES": "DIVISLAB",
    "TECHMAHINDRA": "TECHM", "HCLTECH": "HCLTECH", "HCLTECHNOLOGIES": "HCLTECH",
    "INFOSYS": "INFY", "RELIANCEINDUSTRIES": "RELIANCE",
    "NESTLE": "NESTLEIND", "NESTLEINDIA": "NESTLEIND",
    "ULTRATECH": "ULTRACEMCO", "ULTRATECHCEMENT": "ULTRACEMCO",
    "ADANIENTERPRISES": "ADANIENT", "ADANIPORTS": "ADANIPORTS", "ADANIPORTSSEZ": "ADANIPORTS",
    "POWERGRID": "POWERGRID", "POWERGRIDCORPORATION": "POWERGRID", "COALINDIA": "COALINDIA",
    "HEROMOTOCORP": "HEROMOTOCO", "EICHERMOTORS": "EICHERMOT",
    "APOLLOHOSPITALS": "APOLLOHOSP", "PIDILITE": "PIDILITIND", "PIDILITEINDUSTRIES": "PIDILITIND",
    "AVENUESUPERMARTS": "DMART", "PIINDUSTRIES": "PIIND",
    "DRLALPATHLABS": "LALPATHLAB", "LALPATHLABS": "LALPATHLAB",
    "GODREJCONSUMER": "GODREJCP", "GODREJCONSUMERPRODUCTS": "GODREJCP",
    "COLGATE": "COLPAL", "COLGATEPALMOLIVE": "COLPAL",
    "HDFCLIFE": "HDFCLIFE", "SBILIFE": "SBILIFE", "ICICIPRU": "ICICIPRULI", "ICICIPRUDENTIAL": "ICICIPRULI",
    "JSWSTEEL": "JSWSTEEL", "TATASTEEL": "TATASTEEL", "TATAPOWER": "TATAPOWER",
    "TATACONSUMER": "TATACONSUM", "TATACONSUMERPRODUCTS": "TATACONSUM", "TATAELXSI": "TATAELXSI",
    "KPIT": "KPITTECH", "KPITTECHNOLOGIES": "KPITTECH",
    "JUBILANTFOODWORKS": "JUBLFOOD", "JUBILANTFOOD": "JUBLFOOD",
    "VINATIORGANICS": "VINATIORG", "ALKYLAMINES": "ALKYLAMINE",
    "SHREECEMENT": "SHREECEM", "AMBUJACEMENT": "AMBUJACEM", "AMBUJACEMENTS": "AMBUJACEM",
    "BHARATELECTRONICS": "BEL", "HINDUSTANAERONAUTICS": "HAL", "INDIANOIL": "IOC",
    "VEDANTA": "VEDL", "HINDALCOINDUSTRIES": "HINDALCO",
    "GOLDBEES": "GOLDBEES", "SILVERBEES": "SILVERBEES", "NIFTYBEES": "NIFTYBEES", "ITBEES": "ITBEES",
    "LIQUIDBEES": "LIQUIDBEES", "BANKBEES": "BANKBEES", "JUNIORBEES": "JUNIORBEES",
    # newer listings
    "JIOFINANCE": "JIOFIN", "JIOFINANCIAL": "JIOFIN", "JIOFINANCIALSERVICES": "JIOFIN", "JIOFIN": "JIOFIN",
    "JIOPLATFORM": "JPL", "JIOPLATFORMS": "JPL",
    "HDBFINANCE": "HDBFS", "HDBFINANCIAL": "HDBFS", "HDBFINANCIALSERVICES": "HDBFS", "HDBFS": "HDBFS",
    # indices (Yahoo index tickers keep their own form)
    "NIFTY": "^NSEI", "NIFTY50": "^NSEI", "BANKNIFTY": "^NSEBANK", "NIFTYBANK": "^NSEBANK",
    "SENSEX": "^BSESN", "FINNIFTY": "NIFTY_FIN_SERVICE.NS", "NIFTYFINSERVICE": "NIFTY_FIN_SERVICE.NS",
    "MIDCPNIFTY": "NIFTY_MID_SELECT.NS", "NIFTYMIDSELECT": "NIFTY_MID_SELECT.NS",
}

_DROP_WORDS = re.compile(r"\b(LTD|LIMITED|THE)\b")


def name_key(name: str) -> str:
    s = _DROP_WORDS.sub(" ", str(name or "").upper())
    return re.sub(r"[^A-Z0-9]", "", s)


def with_suffix(symbol: str) -> str:
    s = str(symbol or "").strip().upper()
    if not s or s in {"-", "SKIP", "NONE"}:
        return s
    return s if ("." in s or s.startswith("^")) else f"{s}.NS"


def default_symbol(name: str) -> str:
    """The name itself: 'GOLD BEES' -> 'GOLDBEES.NS' (keeps '&' and '-' as in M&M, BAJAJ-AUTO)."""
    s = re.sub(r"\s+", "", str(name or "").upper())
    return with_suffix(s) if s else ""


def alias_symbol(name: str) -> str | None:
    hit = _ALIASES.get(name_key(name))
    return with_suffix(hit) if hit else None


def yf_search(query: str) -> list[str]:
    """Ticker candidates from Yahoo Finance search, NSE first, then BSE. Tries the name as typed,
    then with "Ltd" and "India" added, so short names like "HDB FINANCE" still match."""
    import yfinance as yf

    syms: list[str] = []
    for q in (query, f"{query} Ltd", f"{query} India"):
        try:
            res = yf.Search(q, max_results=8, news_count=0, lists_count=0, include_cb=False,
                            enable_fuzzy_query=True, recommended=0, raise_errors=False)
        except Exception:  # noqa: BLE001
            continue
        for item in (res.quotes or []):
            sym = str(item.get("symbol") or "")
            if str(item.get("quoteType") or "EQUITY").upper() in ("EQUITY", "ETF", "MUTUALFUND", "INDEX", "") \
                    and sym and sym not in syms:
                syms.append(sym)
        if any(x.upper().endswith((".NS", ".BO")) for x in syms):
            break
    nse = [s for s in syms if s.upper().endswith(".NS")]
    bse = [s for s in syms if s.upper().endswith(".BO")]
    return nse + bse


def candidates(name: str, typed: str | None = None, remembered: str | None = None) -> list[str]:
    """Ordered, de-duplicated tickers to try before falling back to a search."""
    out: list[str] = []
    for s in (with_suffix(typed) if typed else None, with_suffix(remembered) if remembered else None,
              alias_symbol(name), default_symbol(name)):
        if s and s not in out:
            out.append(s)
    return out


__all__ = ["name_key", "with_suffix", "default_symbol", "alias_symbol", "yf_search", "candidates"]
