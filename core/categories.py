"""Trade categories shared by Dashboard Reports and Cash Management."""

from __future__ import annotations

from .strategies import CHARGE_TYPE, OTHER_TYPE, canonical

EQUITY_TRADE_TYPES = {"Equity", "Equity Intraday", "Equity Delivery"}
CATEGORY_ORDER = ["Equity", "Futures & Options", "ETF", "Debt", "Liquid Fund", "Mutual Fund"]


def trade_category(row) -> str:
    """Equity / ETF / MF / Debt / Futures & Options / Charges, from the trade's type and
    (for cash trades) the stock's sector out of Stocks Management."""
    t = canonical(row.get("type"))
    if t == CHARGE_TYPE:
        return "Charges"
    if t == "Debt":
        return "Debt"
    if t in EQUITY_TRADE_TYPES or t == OTHER_TYPE or not t:
        blob = f"{row.get('sector', '')} {row.get('stock', '')}".upper()
        if "LIQUID" in blob:
            return "Liquid Fund"
        if "ETF" in blob or "BEES" in blob:
            return "ETF"
        if "MUTUAL" in blob or " MF" in f" {blob}":
            return "Mutual Fund"
        return "Equity"
    return "Futures & Options"


__all__ = ["EQUITY_TRADE_TYPES", "CATEGORY_ORDER", "trade_category"]
