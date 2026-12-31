"""Helpers shared by the broker option-price syncs (Kotak Neo, Upstox).

- ``symbol_for`` turns an app stock name into the NSE F&O symbol brokers use (RELIANCE, NIFTY, ...).
- ``save_chains`` writes freshly synced chains into the shared ``option_chain`` table — the same table
  that uploaded NSE screenshots/CSVs use — replacing earlier rows for the same stock and month and
  dropping expired months.
- ``month_contract`` picks the monthly contract (the last expiry in a calendar month) from a broker's
  list of expiry dates.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

from . import store

SHARED = "_shared"

# App names of indices -> the symbol NSE (and the brokers) use for their options
INDEX_SYMBOLS = {"NIFTY": "NIFTY", "NIFTY 50": "NIFTY", "NIFTY50": "NIFTY", "BANKNIFTY": "BANKNIFTY",
                 "BANK NIFTY": "BANKNIFTY", "NIFTY BANK": "BANKNIFTY", "FINNIFTY": "FINNIFTY",
                 "NIFTY FIN SERVICE": "FINNIFTY", "MIDCPNIFTY": "MIDCPNIFTY", "NIFTY MID SELECT": "MIDCPNIFTY",
                 "SENSEX": "SENSEX"}


def symbol_for(stock: str, stock_list: pd.DataFrame | None = None) -> str:
    """NSE F&O symbol for an app stock name (Stocks Management ticker, verified market symbol, known
    aliases, indices)."""
    from . import symbols

    name = str(stock).strip().upper()
    if name in INDEX_SYMBOLS:
        return INDEX_SYMBOLS[name]
    if stock_list is not None and not stock_list.empty and "ticker" in stock_list.columns:
        hit = stock_list[stock_list["stock"].astype(str).str.strip().str.upper() == name]
        if not hit.empty:
            t = str(hit.iloc[0].get("ticker") or "").strip().upper()
            if t and t != "NAN" and not t.startswith("^"):
                return t.replace(".NS", "").replace(".BO", "")
    try:
        mk = store.load_frame(SHARED, "market_dma")
    except Exception:  # noqa: BLE001
        mk = None
    if mk is not None and not mk.empty and "symbol" in mk.columns:
        hit = mk[mk["stock"].astype(str).str.strip().str.upper() == name]
        if not hit.empty:
            v = str(hit.iloc[0]["symbol"] or "").upper()
            if v.endswith(".NS"):
                return v[:-3]
    sym = symbols.alias_symbol(name) or symbols.default_symbol(name) or name
    return str(sym).upper().replace(".NS", "").replace(".BO", "").lstrip("^")


def month_contract(expiries, month: dt.date) -> dt.date | None:
    """The monthly contract for `month`: the last listed expiry in that calendar month (indices also
    have weekly ones earlier in the month)."""
    same = sorted(e for e in expiries if e.year == month.year and e.month == month.month)
    return same[-1] if same else None


def save_chains(frames: list[pd.DataFrame], today: dt.date) -> None:
    """Add synced chains to the shared option_chain table, replacing rows for the same stock and month
    (whatever their source) and dropping months that have expired."""
    new = pd.concat(frames, ignore_index=True)
    old = store.load_frame(SHARED, "option_chain")
    if old is not None and not old.empty:
        old = old.copy()
        old["stock"] = old["stock"].astype(str).str.strip().str.upper()
        oe = pd.to_datetime(old["expiry"], errors="coerce")
        done = set(zip(new["stock"], pd.to_datetime(new["expiry"])))
        not_replaced = np.array([(s_, e_) not in done for s_, e_ in zip(old["stock"], oe)], dtype=bool)
        live = np.array([pd.notna(e_) and e_.date() >= today for e_ in oe], dtype=bool)
        keep = old[not_replaced & live]
        new = pd.concat([keep, new], ignore_index=True)
    store.save_frame(SHARED, "option_chain", new.reset_index(drop=True))


__all__ = ["symbol_for", "month_contract", "save_chains", "INDEX_SYMBOLS"]
