"""Strikes and premiums for every leg of a suggested option strategy.

Used next to every strategy on the Scans page, for each expiry month shown. With NSE prices loaded for
that stock and month (option-chain screenshot or CSV), the short strike is the listed strike nearest
the price whose own premium gives at least the target chance of expiring worthless, and both legs use
real prices; otherwise strikes come from the stock's 60-day volatility (rounded to a typical NSE strike
gap) and premiums are model estimates.
"""

from __future__ import annotations

import math

import pandas as pd

from . import chain_reader as cr
from . import expiry as _exp
from .option_scan import TRADING_DAYS, bs_price, current_setup, hedge_width

KINDS = ("naked_put", "put_spread", "put_or_spread", "call_spread", "naked_call", "condor", "covered_call")


def kind_of(strategy: str) -> str:
    """Which legs a strategy has, from its wording."""
    s = str(strategy).lower()
    if "condor" in s:
        return "condor"
    if "covered call" in s:
        return "covered_call"
    if "bear call spread" in s:
        return "call_spread"
    if "naked call" in s:
        return "naked_call"
    if "or bull put spread" in s or "or spread" in s:
        return "put_or_spread"
    if "bull put spread" in s:
        return "put_spread"
    if "naked put" in s or "sell put" in s:
        return "naked_put"
    return ""


def fmt_strike(k) -> str:
    k = float(k)
    return f"{k:,.0f}" if abs(k - round(k)) < 1e-9 else f"{k:,.2f}".rstrip("0").rstrip(".")


def _leg(action: str, k, opt: str, prem) -> str:
    p = f" ₹{float(prem):,.2f}" if prem is not None and prem == prem else ""
    return f"{action} {fmt_strike(k)} {opt}{p}"


def text_for(kind: str, short_k, short_p, hedge_k=None, hedge_p=None, side: str = "put") -> str:
    """'Sell 1,130 PE ₹3.30 + Buy 1,080 PE ₹1.70' — every leg with its strike (and premium when known)."""
    if short_k is None or not (short_k == short_k):
        return ""
    opt = "PE" if side == "put" else "CE"
    sell = _leg("Sell", short_k, opt, short_p)
    has_hedge = hedge_k is not None and hedge_k == hedge_k
    if kind in ("put_spread", "call_spread") and has_hedge:
        net = (float(short_p) - float(hedge_p)) if (short_p == short_p and hedge_p is not None and hedge_p == hedge_p) else None
        return f"{sell} + {_leg('Buy', hedge_k, opt, hedge_p)}" + (f" (net ₹{net:,.2f})" if net is not None else "")
    if kind == "put_or_spread" and has_hedge:
        return f"{sell} (for the spread, also {_leg('Buy', hedge_k, opt, hedge_p)})"
    if kind == "covered_call":
        return f"{sell} against shares you hold"
    return sell


def _side(closes, side: str, *, spot, tau: float, horizon: int, prob: float, ivp: float, index: bool, chain):
    """(short strike, short premium, hedge strike, hedge premium, source) for one side."""
    setup = current_setup(closes, side, prob, horizon, index, ivp) if closes is not None else {}
    hv = (setup.get("hv") or float("nan")) / 100 if setup else float("nan")
    S = float(spot) if spot is not None and spot == spot else float(setup.get("spot", float("nan")) or float("nan"))
    if chain is not None and not chain.empty:
        pk = cr.pick_strike(chain, side, S, tau, prob)
        if pk:
            k, p = float(pk[0]), float(pk[1])
            w = hedge_width(S, index)
            k2 = cr.nearest_listed(chain, k - w if side == "put" else k + w, side, k)
            p2 = cr.premium_at(chain, k2, side)[0] if k2 == k2 else float("nan")
            if not (p2 == p2 and p2 > 0) and hv == hv and k2 == k2:
                p2 = float(bs_price(S, k2, tau, hv * (1 + ivp), side))
            return k, p, k2, p2, "NSE prices"
    if not setup:
        return float("nan"), float("nan"), float("nan"), float("nan"), ""
    k = float(setup["strike"])
    p = float(bs_price(S, k, tau, hv * (1 + ivp), side)) if hv == hv else float(setup["premium"])
    w = hedge_width(S, index)
    k2 = k - w if side == "put" else k + w
    p2 = float(bs_price(S, k2, tau, hv * (1 + ivp), side)) if hv == hv and k2 > 0 else float("nan")
    return k, round(p, 2), k2, round(p2, 2) if p2 == p2 else p2, "model"


def plan(strategy: str, *, closes, expiry, today, prob: float = 0.90, ivp: float = 0.10, index: bool = False,
         chain: pd.DataFrame | None = None, spot=None) -> dict:
    """Legs of `strategy` for one expiry: {text, kind, source, net, max_loss}. text is '' when the
    strategy has no option legs (skip / wait / not in F&O)."""
    kind = kind_of(strategy)
    out = {"text": "", "kind": kind, "source": "", "net": float("nan"), "max_loss": float("nan")}
    if not kind:
        return out
    sessions = max(1, _exp.sessions_until(today, expiry))
    tau = sessions / TRADING_DAYS
    if chain is not None and not chain.empty and spot is None:
        spot = cr.implied_spot(chain, tau)
        spot = None if spot != spot else spot
    sides = {"condor": ("put", "call"), "call_spread": ("call",), "naked_call": ("call",),
             "covered_call": ("call",)}.get(kind, ("put",))
    texts, srcs, net, loss = [], set(), 0.0, 0.0
    for sd in sides:
        k, p, k2, p2, src = _side(closes, sd, spot=spot, tau=tau, horizon=sessions, prob=prob, ivp=ivp,
                                  index=index, chain=chain)
        if not (k == k):
            return out
        srcs.add(src)
        sub = ("call_spread" if sd == "call" else "put_spread") if kind == "condor" else kind
        texts.append(text_for(sub, k, p, k2, p2, sd))
        if kind in ("put_spread", "call_spread", "condor") and p2 == p2:
            net += p - p2
            loss = max(loss, abs(k - k2))
        else:
            net += p if p == p else 0.0
    out["text"] = " · ".join(texts)
    out["source"] = " + ".join(sorted(s for s in srcs if s))
    out["net"] = round(net, 2)
    if kind in ("put_spread", "call_spread", "condor") and loss:
        out["max_loss"] = round(loss - net, 2)
    return out


__all__ = ["kind_of", "text_for", "plan", "fmt_strike", "KINDS"]
