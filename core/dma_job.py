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
from .dma import apply_to_entries, held_stocks, normalise_market, refresh, watch_universe

log = logging.getLogger("lakshya.dma")
SHARED = "_shared"


def run(dry_run: bool = False, fetcher=None, pause: float = 0.6, results_fetcher=None,
        include_watchlist: bool = True) -> dict:
    """Refresh the 200 DMA for all owners' held Equity/ETF stocks plus the Stocks Management
    equities (put candidates not held yet)."""
    slugs = [u["slug"] for u in store.load_users()]
    portfolios = {s: store.load_frame(s, "portfolio") for s in slugs}
    held = {s: held_stocks(p) for s, p in portfolios.items()}
    held_set = {stk for h in held.values() for stk in h["stock"]}
    watch = set(watch_universe(store.load_frame(SHARED, "stocks"))) if include_watchlist else set()
    stocks = sorted(held_set | watch)
    log.info("200 DMA refresh: %d owner(s), %d held + %d watch-list stock(s) = %d%s", len(slugs), len(held_set),
             len(watch - held_set), len(stocks), " [dry run]" if dry_run else "")
    market, summary = refresh(stocks, store.load_frame(SHARED, "market_dma"), fetcher=fetcher, pause=pause,
                              results_fetcher=results_fetcher)
    summary["updated_lots"] = {}
    if not dry_run:
        store.save_frame(SHARED, "market_dma", market)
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
    return summary


def market_frame() -> pd.DataFrame:
    return normalise_market(store.load_frame(SHARED, "market_dma"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Refresh the 200-day moving average of held stocks.")
    ap.add_argument("--dry-run", action="store_true", help="fetch and report, save nothing")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    summary = run(dry_run=args.dry_run)
    if summary["stocks"] and not summary["ok"]:
        return 2   # nothing could be fetched: surface it in `systemctl status lakshya-dma`
    return 0


if __name__ == "__main__":
    sys.exit(main())
