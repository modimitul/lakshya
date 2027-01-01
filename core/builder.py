"""Strategy builder: the legs of a chosen option strategy for one stock and expiry, with what it can make
and lose at expiry.

- ``default_legs`` places each leg the way the scan does: sold puts below support and sold calls above
  resistance, at least as far as the chance-of-expiring-worthless target and beyond the usual move by expiry;
  insurance legs at the best reward : risk strike; bought legs of debit spreads at the money, with the sold leg
  at the support (bear put spread) or resistance (bull call spread) the price is expected to reach.
- ``leg_premium`` takes the NSE price for a strike when a synced / uploaded chain is there, else a model price.
- ``evaluate`` works out the payoff at expiry of any set of legs: net premium, max profit, max loss (or no
  cap), breakevens, probability of profit (lognormal at the legs' own implied volatility), and the profit
  target and stop loss in the app's usual terms.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import chain_reader as cr
from . import levels as lv
from .option_scan import RATE, TRADING_DAYS, best_hedge, bs_price, current_setup, implied_vol, strike_step

# names as in the Strategy Guide (core/strategies.py)
STRATEGIES = ["Naked Put Sell", "Naked Call Sell", "Bull Put Spread", "Bear Call Spread", "Bear Put Spread",
              "Bull Call Spread", "Iron Condor", "Iron Butterfly", "Short Strangle", "Short Straddle", "Covered Call"]

MEANING = {
    "Naked Put Sell": "Sell a put below support. Keep the premium if the price stays above the strike. No cap on the "
                      "loss below it — only on stocks you would happily own at the strike.",
    "Naked Call Sell": "Sell a call above resistance. Keep the premium if the price stays below the strike. No cap on "
                       "the loss above it.",
    "Bull Put Spread": "Sell a put below support and buy a lower put as insurance. Keep the net premium if the price "
                       "stays above the sold strike; the loss is capped at the gap minus the net premium.",
    "Bear Call Spread": "Sell a call above resistance and buy a higher call as insurance. Keep the net premium if the "
                        "price stays below the sold strike; the loss is capped.",
    "Bear Put Spread": "Buy a put near the price and sell a lower put at support. Pays when the price falls toward "
                       "the support; costs a net premium (the most you can lose).",
    "Bull Call Spread": "Buy a call near the price and sell a higher call at resistance. Pays when the price rises "
                        "toward the resistance; costs a net premium (the most you can lose).",
    "Iron Condor": "A Bull Put Spread below support plus a Bear Call Spread above resistance. Keeps both premiums "
                   "if the price stays between the sold strikes; the loss is capped on each side.",
    "Iron Butterfly": "Sell a put and a call at the money and buy a put and a call further out as insurance. Big "
                      "premium, but only a narrow range pays in full; the loss is capped.",
    "Short Strangle": "Sell a put below support and a call above resistance. Keeps both premiums if the price stays "
                      "between them; no cap on the loss on either side.",
    "Short Straddle": "Sell a put and a call at the money. The biggest premium, but any move eats into it; no cap on "
                      "the loss on either side.",
    "Covered Call": "Own the shares and sell a call above resistance. Extra income; the shares are called away above "
                    "the strike.",
}

# legs of each strategy: (action, kind, role). action: Sell / Buy / Own. role: short, wing, atm, target
LEGS = {
    "Naked Put Sell": [("Sell", "put", "short")],
    "Naked Call Sell": [("Sell", "call", "short")],
    "Bull Put Spread": [("Sell", "put", "short"), ("Buy", "put", "wing")],
    "Bear Call Spread": [("Sell", "call", "short"), ("Buy", "call", "wing")],
    "Bear Put Spread": [("Buy", "put", "atm"), ("Sell", "put", "target")],
    "Bull Call Spread": [("Buy", "call", "atm"), ("Sell", "call", "target")],
    "Iron Condor": [("Sell", "put", "short"), ("Buy", "put", "wing"), ("Sell", "call", "short"), ("Buy", "call", "wing")],
    "Iron Butterfly": [("Sell", "put", "atm"), ("Buy", "put", "wing"), ("Sell", "call", "atm"), ("Buy", "call", "wing")],
    "Short Strangle": [("Sell", "put", "short"), ("Sell", "call", "short")],
    "Short Straddle": [("Sell", "put", "atm"), ("Sell", "call", "atm")],
    "Covered Call": [("Own", "stock", "shares"), ("Sell", "call", "short")],
}


def suggested(scan_strategy: str | None, spot: float, dma200: float) -> str:
    """The builder strategy matching the scan's suggestion; with none, the trend's side."""
    from . import legs as _legs

    kind = _legs.kind_of(scan_strategy or "")
    return {"naked_put": "Naked Put Sell", "put_spread": "Bull Put Spread", "put_or_spread": "Bull Put Spread",
            "call_spread": "Bear Call Spread", "naked_call": "Naked Call Sell", "condor": "Iron Condor",
            "covered_call": "Covered Call"}.get(kind) or (
        "Bull Put Spread" if (dma200 == dma200 and spot >= dma200) or dma200 != dma200 else "Bear Call Spread")


# ------------------------------------------------------------------ prices --
def priced_strikes(chain, kind: str) -> list[float]:
    if chain is None or not len(chain):
        return []
    return sorted(float(k) for k in chain["strike"].dropna().unique() if cr.premium_at(chain, k, kind)[0] > 0)


def leg_premium(kind: str, strike: float, *, chain, spot: float, tau: float, sigma: float) -> tuple[float, str]:
    """(premium per share, 'NSE prices' or 'model')."""
    if kind == "stock" or not (strike == strike and strike > 0):
        return float("nan"), ""
    if chain is not None and len(chain):
        p = cr.premium_at(chain, strike, kind)[0]
        if p == p and p > 0:
            return float(p), "NSE prices"
    if sigma == sigma and sigma > 0 and tau > 0:
        return round(float(bs_price(spot, strike, tau, sigma, kind)), 2), "model"
    return float("nan"), ""


def _nearest(strikes: list[float], level: float, below: bool | None = None) -> float:
    if not strikes:
        return float("nan")
    c = [k for k in strikes if (below is None or (k <= level + 1e-9 if below else k >= level - 1e-9))]
    c = c or strikes
    return min(c, key=lambda k: abs(k - level))


# -------------------------------------------------------------------- legs --
def default_legs(strategy: str, *, closes: pd.Series, spot: float, tau: float, prob: float, ivp: float,
                 index: bool, sr: dict, usual: dict, chain=None, manual_last: dict | None = None) -> list[dict]:
    """Legs for `strategy`: [{action, kind, role, strike, premium, src}] placed by the scan's rules.
    manual_last = last strikes typed by hand ({'put': (strike, premium|nan), 'call': ...}): used at 100% when
    no NSE prices are loaded."""
    horizon = max(3, int(round(tau * TRADING_DAYS)))
    legs_def = LEGS[strategy]
    out: list[dict] = []
    hv = float("nan")
    for kind in ("put", "call"):
        s_ = current_setup(closes, kind, prob, horizon, index, ivp)
        if s_:
            hv = s_["hv"] / 100.0
            break
    sig_model = hv * (1 + ivp) if hv == hv else float("nan")
    step = strike_step(spot, index)
    short: dict[str, tuple[float, float]] = {}

    typed_last = {}

    def short_strike(kind: str) -> float:
        if prob >= 0.99995 and not priced_strikes(chain, kind) and (manual_last or {}).get(kind):
            typed_last[kind] = manual_last[kind]
            return float(manual_last[kind][0])          # 100% with no NSE prices: the last strike you typed
        s_ = current_setup(closes, kind, prob, horizon, index, ivp) or {}
        k0 = float(s_.get("strike", float("nan")))
        ks = priced_strikes(chain, kind)
        if ks:
            pk = cr.pick_strike(chain, kind, spot, tau, prob)
            if pk:
                k0 = float(pk[0])
        frac = (usual or {}).get("avg_fall" if kind == "put" else "avg_rise", float("nan"))
        u_px = spot * (1 - frac) if kind == "put" else spot * (1 + frac)
        k, _note = lv.place_strike(k0, kind, spot, sr or {}, u_px if frac == frac else float("nan"),
                                   strikes=ks or None, step=None if ks else step)
        return k if k == k else k0

    for action, kind, role in legs_def:
        if kind == "stock":
            out.append({"action": action, "kind": kind, "role": role, "strike": float("nan"), "premium": float("nan"),
                        "entry": float(spot), "src": "your shares"})
            continue
        ks = priced_strikes(chain, kind)
        if role == "short":
            k = short_strike(kind)
        elif role == "wing":
            k_s, p_s = short.get(kind, (float("nan"), float("nan")))
            sig = implied_vol(spot, k_s, tau, p_s, kind) if p_s == p_s else float("nan")
            sig = sig if sig == sig else sig_model
            k, _p, _src = best_hedge(spot=spot, strike=k_s, premium=p_s, tau=tau, kind=kind, sigma=sig, index=index,
                                     chain=chain)
        elif role == "atm":                            # the strike nearest the price (same for put and call)
            k = _nearest(ks, spot) if ks else round(spot / step) * step
        else:                                          # target: the level the price is expected to reach
            if kind == "put":
                lvl = (sr or {}).get("support", float("nan"))
                if not (lvl == lvl and lvl < spot):
                    frac = (usual or {}).get("avg_fall", float("nan"))
                    lvl = spot * (1 - frac) if frac == frac else spot - 2 * step
            else:
                lvl = (sr or {}).get("resistance", float("nan"))
                if not (lvl == lvl and lvl > spot):
                    frac = (usual or {}).get("avg_rise", float("nan"))
                    lvl = spot * (1 + frac) if frac == frac else spot + 2 * step
            k = _nearest(ks, lvl) if ks else round(lvl / step) * step
            atm = next((x["strike"] for x in out if x["role"] == "atm" and x["kind"] == kind), float("nan"))
            if atm == atm and ((kind == "put" and k >= atm) or (kind == "call" and k <= atm)):
                k = atm - step if kind == "put" else atm + step
        p, src = leg_premium(kind, k, chain=chain, spot=spot, tau=tau, sigma=sig_model)
        if role == "short" and kind in typed_last:
            tp = typed_last[kind][1]
            p, src = (float(tp), "typed by you") if tp == tp else (p, "your last strike · model")
        if action == "Sell":
            short[kind] = (k, p)                       # the sold leg an insurance leg is bought against
        out.append({"action": action, "kind": kind, "role": role, "strike": float(k), "premium": p, "src": src})
    return out


# ---------------------------------------------------------------- evaluate --
def _payoff(legs: list[dict], S: np.ndarray) -> np.ndarray:
    """Profit per share at expiry for prices S."""
    total = np.zeros_like(S, dtype=float)
    for lg in legs:
        if lg["kind"] == "stock":
            total += S - float(lg.get("entry", 0.0))
            continue
        k, p = float(lg["strike"]), float(lg["premium"])
        intrinsic = np.maximum(S - k, 0.0) if lg["kind"] == "call" else np.maximum(k - S, 0.0)
        total += (intrinsic - p) if lg["action"] == "Buy" else (p - intrinsic)
    return total


def evaluate(legs: list[dict], *, spot: float, tau: float, decay: float = 0.5, stop: float = 2.0,
             sigma: float | None = None) -> dict:
    """Payoff at expiry of the legs (per share). Returns net (credit > 0, debit < 0), max_profit / max_loss
    (inf = no cap), breakevens, pop (%), sigma used, profit_target / stop_loss (amounts per share) with the
    position value at which to close (exit_profit_at / exit_stop_at), and credit (bool)."""
    opts = [lg for lg in legs if lg["kind"] != "stock"]
    out = {"net": float("nan"), "max_profit": float("nan"), "max_loss": float("nan"), "breakevens": [],
           "pop": float("nan"), "sigma": float("nan"), "profit_target": float("nan"), "stop_loss": float("nan"),
           "exit_profit_at": float("nan"), "exit_stop_at": float("nan"), "credit": True}
    if not opts or any(not (lg["strike"] == lg["strike"] and lg["premium"] == lg["premium"]) for lg in opts):
        return out
    net = sum(lg["premium"] if lg["action"] == "Sell" else -lg["premium"] for lg in opts)
    out["net"] = round(net, 2)
    credit = net > 0
    out["credit"] = credit
    top = max([float(lg["strike"]) for lg in opts] + [spot]) * 3
    S = np.unique(np.concatenate([np.linspace(0.0, top, 30001), [float(lg["strike"]) for lg in opts]]))
    pay = _payoff(legs, S)
    # slope beyond the highest strike: calls and shares decide whether profit / loss is capped on the way up
    slope_up = sum((1 if lg["action"] == "Buy" else -1) for lg in opts if lg["kind"] == "call") + \
        sum(1 for lg in legs if lg["kind"] == "stock")
    out["max_profit"] = float("inf") if slope_up > 0 else round(float(pay.max()), 2)
    out["max_loss"] = float("inf") if slope_up < 0 else round(float(max(-pay.min(), 0.0)), 2)
    be = []
    sgn = np.sign(pay)
    for i in np.nonzero(np.diff(sgn) != 0)[0]:
        if sgn[i] == 0:
            continue
        x0, x1, y0, y1 = S[i], S[i + 1], pay[i], pay[i + 1]
        be.append(round(float(x0 - y0 * (x1 - x0) / (y1 - y0)), 2))
    out["breakevens"] = sorted(set(be))
    # volatility for the odds: the sold legs' own implied volatility (else all legs'), as the market prices them
    ivs = [implied_vol(spot, lg["strike"], tau, lg["premium"], lg["kind"]) for lg in opts if lg["action"] == "Sell"]
    ivs = [v for v in ivs if v == v and v > 0] or \
        [v for v in (implied_vol(spot, lg["strike"], tau, lg["premium"], lg["kind"]) for lg in opts) if v == v and v > 0]
    sig = float(sigma) if sigma and sigma == sigma else (float(np.mean(ivs)) if ivs else float("nan"))
    out["sigma"] = sig
    if sig == sig and sig > 0 and tau > 0:
        z = np.linspace(-8, 8, 8001)
        ST = spot * np.exp((RATE - 0.5 * sig ** 2) * tau + sig * math.sqrt(tau) * z)
        pdf = np.exp(-z ** 2 / 2) / math.sqrt(2 * math.pi)
        win = (_payoff(legs, ST) > 0).astype(float)
        out["pop"] = round(float(np.trapezoid(win * pdf, z)) * 100, 1)
    if credit:
        # close when the position costs (1 − decay) × net to buy back; stop when it costs stop × net
        out["profit_target"] = round(decay * net, 2)
        out["exit_profit_at"] = round(net * (1 - decay), 2)
        out["stop_loss"] = round((stop - 1) * net, 2)
        out["exit_stop_at"] = round(stop * net, 2)
    else:
        debit = -net
        mp = out["max_profit"]
        tgt = decay * mp if mp == mp and mp != float("inf") else decay * debit
        out["profit_target"] = round(tgt, 2)
        out["exit_profit_at"] = round(debit + tgt, 2)
        out["stop_loss"] = round(0.5 * debit, 2)                  # debit trades: exit after losing half the cost
        out["exit_stop_at"] = round(0.5 * debit, 2)
    return out


__all__ = ["STRATEGIES", "MEANING", "LEGS", "suggested", "default_legs", "leg_premium", "evaluate", "priced_strikes"]
