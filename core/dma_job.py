"""Daily 200 DMA refresh for every owner's held stocks.

    python -m core.dma_job             # fetch, save market data, update every Investment Book
    python -m core.dma_job --dry-run   # fetch and report only; nothing is saved

Run by the ``lakshya-dma.timer`` systemd timer after market close (Mon–Fri), and by the
Investment Book's "Fetch now" button. Safe to re-run: the same prices give the same values.
"""

from __future__ import annotations

import argparse
import logging
import sys

import pandas as pd

from . import store
from .dma import (apply_to_entries, fno_stocks, held_stocks, histories_to_frame, listed_tickers, normalise_market,
                  refresh, watch_universe)

log = logging.getLogger("lakshya.dma")
SHARED = "_shared"


def run(dry_run: bool = False, fetcher=None, pause: float = 0.6, results_fetcher=None,
        include_watchlist: bool = True, extra: list[str] | None = None, searcher=None,
        ath_fetcher=None, sync_options: bool = True) -> dict:
    """Refresh the 200 DMA for all owners' held Equity/ETF stocks plus the Stocks Management
    equities (put candidates not held yet)."""
    slugs = [u["slug"] for u in store.load_users()]
    portfolios = {s: store.load_frame(s, "portfolio") for s in slugs}
    held = {s: held_stocks(p) for s, p in portfolios.items()}
    held_set = {stk for h in held.values() for stk in h["stock"]}
    stock_list = store.load_frame(SHARED, "stocks")
    watch = set(watch_universe(stock_list)) if include_watchlist else set()
    # F&O underlyings (ticked in Stocks Management or traded as F&O) feed the option-selling scan
    listed = set(stock_list["stock"].astype(str).str.strip().str.upper()) if stock_list is not None and \
        not stock_list.empty and "stock" in stock_list.columns else set()
    fno = fno_stocks(stock_list, [store.load_frame(s, "trades") for s in slugs]) & listed if include_watchlist else set()
    stocks = sorted(held_set | watch | fno | {str(x).strip().upper() for x in (extra or [])})
    log.info("200 DMA refresh: %d owner(s), %d held + %d watch-list stock(s) = %d%s", len(slugs), len(held_set),
             len(watch - held_set), len(stocks), " [dry run]" if dry_run else "")
    market, summary = refresh(stocks, store.load_frame(SHARED, "market_dma"), fetcher=fetcher, pause=pause,
                              results_fetcher=results_fetcher, tickers=listed_tickers(stock_list),
                              searcher=searcher, ath_fetcher=ath_fetcher)
    summary["updated_lots"] = {}
    summary["tickers_filled"] = []
    histories = summary.pop("histories", {})
    if not dry_run:
        store.save_frame(SHARED, "market_dma", market)
        if histories:
            store.save_frame(SHARED, "price_history",
                             histories_to_frame(histories, store.load_frame(SHARED, "price_history")))
        summary["tickers_filled"] = fill_listed_tickers(stock_list, market)
    for slug, entries in portfolios.items():
        new_entries, n = apply_to_entries(entries, market)
        if n:
            summary["updated_lots"][slug] = n
            if not dry_run:
                store.save_frame(slug, "portfolio", new_entries)
    log.info("OK %d · failed %d · skipped %d · lots updated %s", len(summary["ok"]), len(summary["failed"]),
             len(summary["skipped"]), summary["updated_lots"] or "none")
    for stock, why in summary["failed"].items():
        log.warning("  %s: %s", stock, why)
    summary["stocks"] = stocks
    summary["options"] = sync_option_prices(sorted(fno), stock_list) if sync_options and not dry_run else None
    return summary


def fetch_some(names: list[str], *, fetcher=None, pause: float = 0.3, searcher=None, ath_fetcher=None,
               results_fetcher=None) -> dict:
    """Fetch prices and the 200 DMA for just these stocks now (e.g. ones just added in Stocks Management) so
    they show up in Scans without waiting for the evening run. Other stocks keep their rows."""
    stock_list = store.load_frame(SHARED, "stocks")
    market, summary = refresh(names, store.load_frame(SHARED, "market_dma"), fetcher=fetcher, pause=pause,
                              results_fetcher=results_fetcher, tickers=listed_tickers(stock_list), searcher=searcher,
                              ath_fetcher=ath_fetcher)
    histories = summary.pop("histories", {})
    store.save_frame(SHARED, "market_dma", market)
    if histories:
        store.save_frame(SHARED, "price_history", histories_to_frame(histories, store.load_frame(SHARED, "price_history")))
    summary["tickers_filled"] = fill_listed_tickers(stock_list, market)
    return summary


def option_provider():
    """The broker module used for the daily option-price sync: Kotak Neo when its token is saved, else
    Upstox when its token is saved, else None."""
    from . import kotak, upstox

    if kotak.has_token():
        return kotak
    if upstox.has_token():
        return upstox
    return None


def sync_option_prices(names: list[str], stock_list, months=None) -> dict | None:
    """Real option prices for the F&O stocks from Kotak Neo or Upstox (whichever has a token saved), for
    the three listed monthly contracts (current, next, far). Never raises: a failure is logged and shown on the Scans page."""
    from zoneinfo import ZoneInfo

    from . import expiry as _exp

    provider = option_provider()
    if not names or provider is None:
        return None
    name = getattr(provider, "SOURCE", "Upstox")
    err_cls = getattr(provider, "KotakError", None) or getattr(provider, "UpstoxError")
    today = pd.Timestamp.now(tz=ZoneInfo("Asia/Kolkata")).date()
    months = months or _exp.sync_months(today)
    try:
        res = provider.sync(names, months, stock_list=stock_list, today=today)
        log.info("%s option prices: %d chain(s) saved (%d rows); %d failed", name, len(res["ok"]), res["rows"],
                 len(res["failed"]))
        for k, why in res["failed"].items():
            log.warning("  %s: %s", k, why)
        res["provider"] = name
        return res
    except err_cls as exc:
        log.warning("%s option prices not synced: %s", name, exc)
        provider.record_sync({"at": pd.Timestamp.now().isoformat(), "error": str(exc), "ok": [], "failed": {},
                              "rows": 0, "months": [m.isoformat() for m in months]})
        return {"error": str(exc), "ok": [], "failed": {}, "rows": 0, "provider": name}


def fill_listed_tickers(stock_list: pd.DataFrame | None, market: pd.DataFrame) -> list[str]:
    """Write verified tickers into blank Ticker cells of the Stocks Management list, so every user
    (and the next run) starts from the right symbol. Returns the names filled."""
    if stock_list is None or stock_list.empty or "stock" not in stock_list.columns:
        return []
    mk = normalise_market(market)
    # any stock whose ticker returned prices (also newly listed ones too short for a 200 DMA)
    found = mk["symbol_source"].fillna("").astype(str).ne("") & mk["symbol"].fillna("").astype(str).ne("")
    ok = mk[found].set_index("stock")["symbol"]
    sl = stock_list.copy()
    if "ticker" not in sl.columns:
        sl["ticker"] = ""
    filled = []
    for i, name in sl["stock"].astype(str).str.strip().str.upper().items():
        cur = str(sl.at[i, "ticker"] or "").strip()
        if cur and cur.upper() not in {"NAN", "NONE", "<NA>"}:
            continue
        sym = ok.get(name)
        if isinstance(sym, str) and sym:
            sl.at[i, "ticker"] = sym[:-3] if sym.upper().endswith(".NS") else sym
            filled.append(name)
    if filled:
        store.save_frame(SHARED, "stocks", sl)
    return filled


def market_frame() -> pd.DataFrame:
    return normalise_market(store.load_frame(SHARED, "market_dma"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Refresh the 200-day moving average of held stocks.")
    ap.add_argument("--dry-run", action="store_true", help="fetch and report, save nothing")
    ap.add_argument("--no-options", action="store_true", help="skip the option-price sync (Kotak Neo / Upstox)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    summary = run(dry_run=args.dry_run, sync_options=not args.no_options)
    if summary["stocks"] and not summary["ok"]:
        return 2   # nothing could be fetched: surface it in `systemctl status lakshya-dma`
    return 0


if __name__ == "__main__":
    sys.exit(main())
