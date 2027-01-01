"""Expected profit / loss, breakeven and stop-loss for open option positions.

Each open position is one row with a single strike and a single premium (whichever of
Buy / Sell is filled). The formula depends on the strategy:

Sold-premium (credit) strategies — the options-selling rules:
* Expected profit = premium × qty × target decay   (book at 50–60% decay; default 50%)
* Stop-loss price = premium × stop multiple         (buy back if the premium reaches 2×)
* Expected loss   = premium × (stop multiple − 1) × qty
* Breakeven       = strike − premium (put side), strike + premium (call side), or both

Bought-premium (debit) strategies:
* Stop-loss price = premium × 50%  (exit when half the premium is gone)
* Expected loss   = premium × 50% × qty
* Expected profit = premium × 100% × qty  (target: the premium doubles — 1:2 risk/reward)
* Breakeven       = strike + premium (call side), strike − premium (put side), or both

Multi-strike, ratio, calendar, hedge, futures and equity rows are left blank: one strike and
one net premium are not enough to price them honestly.
"""

from __future__ import annotations

import pandas as pd

from .strategies import canonical

CREDIT_PUT = {"Naked Put Sell", "Bull Put Spread"}
CREDIT_CALL = {"Naked Call Sell", "Bear Call Spread", "Covered Call"}
CREDIT_BOTH = {"Short Straddle", "Short Strangle", "Iron Condor", "Short Iron Condor", "Iron Butterfly"}
DEBIT_CALL = {"Naked Call Buy", "Bull Call Spread"}
DEBIT_PUT = {"Naked Put Buy", "Bear Put Spread"}
DEBIT_BOTH = {"Long Straddle", "Long Strangle", "Long Iron Butterfly", "Long Iron Condor"}

CREDIT = CREDIT_PUT | CREDIT_CALL | CREDIT_BOTH
DEBIT = DEBIT_CALL | DEBIT_PUT | DEBIT_BOTH

DEBIT_STOP_FRACTION = 0.5     # exit a bought option when half the premium is gone
DEBIT_TARGET_GAIN = 1.0       # target: premium doubles

RISK_COLUMNS = ["exp_profit", "exp_loss", "breakeven", "stop_loss"]


def _num(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return float("nan")
    return f


def _premium(row, credit: bool) -> float:
    sell, buy = _num(row.get("sell")), _num(row.get("buy"))
    has_sell, has_buy = pd.notna(sell) and sell > 0, pd.notna(buy) and buy > 0
    if has_sell and not has_buy:
        return sell
    if has_buy and not has_sell:
        return buy
    if has_sell and has_buy:            # both filled (shouldn't be open) — take the economic side
        return sell if credit else buy
    return float("nan")


def _fmt(v: float) -> str:
    return f"{v:,.2f}"


def position_risk(row, target_decay: float = 0.5, stop_multiple: float = 2.0) -> dict:
    """One open position -> {exp_profit, exp_loss, breakeven (text), stop_loss}."""
    blank = {"exp_profit": float("nan"), "exp_loss": float("nan"), "breakeven": "", "stop_loss": float("nan")}
    strat = canonical(row.get("type"))
    if strat not in CREDIT and strat not in DEBIT:
        return blank
    credit = strat in CREDIT
    p = _premium(row, credit)
    q = abs(_num(row.get("qty")))
    k = _num(row.get("strike"))
    if pd.isna(p) or p <= 0:
        return blank
    out = dict(blank)
    qty_ok = pd.notna(q) and q > 0
    if credit:
        out["stop_loss"] = round(p * stop_multiple, 2)
        if qty_ok:
            out["exp_profit"] = round(p * q * target_decay, 2)
            out["exp_loss"] = round(p * (stop_multiple - 1) * q, 2)
    else:
        out["stop_loss"] = round(p * DEBIT_STOP_FRACTION, 2)
        if qty_ok:
            out["exp_profit"] = round(p * q * DEBIT_TARGET_GAIN, 2)
            out["exp_loss"] = round(p * DEBIT_STOP_FRACTION * q, 2)
    if pd.notna(k) and k > 0:
        if strat in CREDIT_PUT or strat in DEBIT_PUT:
            out["breakeven"] = _fmt(k - p)
        elif strat in CREDIT_CALL or strat in DEBIT_CALL:
            out["breakeven"] = _fmt(k + p)
        else:
            out["breakeven"] = f"{_fmt(k - p)} / {_fmt(k + p)}"
    return out


def risk_frame(positions: pd.DataFrame, target_decay: float = 0.5, stop_multiple: float = 2.0) -> pd.DataFrame:
    """Risk columns for every row of `positions` (same index)."""
    if positions is None or positions.empty:
        return pd.DataFrame(columns=RISK_COLUMNS)
    rows = [position_risk(r, target_decay, stop_multiple) for _, r in positions.iterrows()]
    return pd.DataFrame(rows, index=positions.index)[RISK_COLUMNS]


__all__ = ["position_risk", "risk_frame", "RISK_COLUMNS", "CREDIT", "DEBIT"]
