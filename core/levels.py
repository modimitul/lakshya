"""Support / resistance levels and the usual monthly range of a stock, from its own daily prices.

- ``monthly_moves``: for each of the last complete calendar months, how far the price rose above and fell
  below the previous month's last close at its highest high / lowest low. The averages are the stock's
  "usual" monthly max rise and max fall.
- ``horizon_moves``: the same over windows of N sessions (the sessions left to an expiry), so a contract two
  months out is judged against a two-month range.
- ``support_resistance``: swing lows and highs of the last year (a low/high that is the extreme of the
  sessions around it), merged when within 1.5% of each other; touches = how many swings formed the level.
  Below the price = support, above = resistance (an old resistance under the price acts as support).
- ``place_strike``: where to sell — at least as far as the probability strike, beyond the usual move by
  expiry, and just past a support (puts) / resistance (calls) sitting right there.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

NEAR_LEVEL = 0.04      # price within 4% of a level = "at support / resistance"
MERGE_TOL = 0.015      # swings within 1.5% are one level
SWING_W = 5            # a swing low/high is the extreme of 5 sessions either side
NUDGE = 0.03           # move a strike past a level sitting up to 3% beyond it


def ohlc_for(history: pd.DataFrame, stock: str) -> pd.DataFrame:
    """Daily open/high/low/close for one stock, oldest first (high/low fall back to the close)."""
    if history is None or history.empty:
        return pd.DataFrame(columns=["date", "open", "high", "low", "close"])
    d = history[history["stock"].astype(str).str.strip().str.upper() == str(stock).strip().upper()].copy()
    d["date"] = pd.to_datetime(d["date"], errors="coerce")
    for c in ("open", "high", "low", "close"):
        d[c] = pd.to_numeric(d[c], errors="coerce") if c in d.columns else np.nan
    d["close"] = d["close"]
    d["high"] = d["high"].fillna(d["close"])
    d["low"] = d["low"].fillna(d["close"])
    d = d.dropna(subset=["date", "close"]).sort_values("date").drop_duplicates("date", keep="last")
    return d[["date", "open", "high", "low", "close"]].reset_index(drop=True)


# ------------------------------------------------------------- monthly range --
def monthly_moves(ohlc: pd.DataFrame, months: int = 24) -> dict:
    """Average monthly max rise and max fall (fractions) over the last `months` complete months.
    rise = month's highest high ÷ previous month's last close − 1; fall = 1 − lowest low ÷ that close.
    The month in progress is left out unless the data reach its last business day."""
    out = {"avg_rise": float("nan"), "avg_fall": float("nan"), "n": 0, "rises": np.array([]), "falls": np.array([])}
    if ohlc is None or len(ohlc) < 40:
        return out
    d = ohlc.set_index("date")
    per = d.index.to_period("M")
    m = d.groupby(per).agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
    last_day = d.index.max()
    if last_day < (last_day + pd.offsets.BMonthEnd(0)).normalize():
        m = m.iloc[:-1]                                     # the current month is not finished
    base = m["close"].shift(1)
    rise = (m["high"] / base - 1).iloc[1:]
    fall = (1 - m["low"] / base).iloc[1:]
    rise, fall = rise.tail(months).dropna(), fall.tail(months).dropna()
    if len(rise) < 6:
        return out
    out.update(avg_rise=float(rise.clip(lower=0).mean()), avg_fall=float(fall.clip(lower=0).mean()), n=int(len(rise)),
               rises=rise.clip(lower=0).to_numpy(), falls=fall.clip(lower=0).to_numpy())
    return out


def horizon_moves(ohlc: pd.DataFrame, sessions: int, lookback: int = 500) -> dict:
    """Average max rise / max fall (fractions) within the next `sessions` sessions, from every start day of the
    last `lookback` sessions: highest high ÷ start close − 1 and 1 − lowest low ÷ start close."""
    out = {"avg_rise": float("nan"), "avg_fall": float("nan"), "n": 0}
    h = int(max(1, sessions))
    if ohlc is None or len(ohlc) < h + 30:
        return out
    x = ohlc.tail(lookback + h)
    c, hi, lo = (x[k].to_numpy(dtype=float) for k in ("close", "high", "low"))
    n = len(c) - h
    if n < 20:
        return out
    from numpy.lib.stride_tricks import sliding_window_view as win

    max_hi = win(hi[1:], h).max(axis=1)[:n]
    min_lo = win(lo[1:], h).min(axis=1)[:n]
    base = c[:n]
    out.update(avg_rise=float(np.clip(max_hi / base - 1, 0, None).mean()),
               avg_fall=float(np.clip(1 - min_lo / base, 0, None).mean()), n=int(n))
    return out


def months_beyond(moves: dict, spot: float, strike: float, side: str) -> tuple[int, int]:
    """(months that moved at least as far as the strike, months counted) — puts: falls, calls: rises."""
    arr = moves.get("falls" if side == "put" else "rises")
    if arr is None or not len(arr) or not (spot > 0 and strike > 0):
        return 0, 0
    need = (1 - strike / spot) if side == "put" else (strike / spot - 1)
    return int((np.asarray(arr) >= need).sum()), int(len(arr))


# ------------------------------------------------------ support / resistance --
def _cluster(levels: list[tuple[float, int]]) -> list[dict]:
    """Merge swing prices within MERGE_TOL. Each item: (price, position). Returns
    [{level, touches, last}] sorted by level."""
    out: list[dict] = []
    for p, pos in sorted(levels):
        if out and p <= out[-1]["_top"] * (1 + MERGE_TOL):
            g = out[-1]
            g["_sum"] += p
            g["touches"] += 1
            g["_top"] = p
            g["last"] = max(g["last"], pos)
            g["level"] = g["_sum"] / g["touches"]
        else:
            out.append({"level": p, "touches": 1, "last": pos, "_sum": p, "_top": p})
    for g in out:
        g.pop("_sum")
        g.pop("_top")
    return out


def support_resistance(ohlc: pd.DataFrame, spot: float | None = None, lookback: int = 250) -> dict:
    """Nearest support below and resistance above the price, with how many swings formed each.
    Falls back to the 1-year low / high when no swing level is on that side."""
    out = {"support": float("nan"), "support_touches": 0, "resistance": float("nan"), "resistance_touches": 0,
           "supports": [], "resistances": [], "support_kind": "", "resistance_kind": ""}
    if ohlc is None or len(ohlc) < 2 * SWING_W + 5:
        return out
    x = ohlc.tail(lookback).reset_index(drop=True)
    lo, hi = x["low"].to_numpy(dtype=float), x["high"].to_numpy(dtype=float)
    S = float(spot) if spot and spot == spot else float(x["close"].iloc[-1])
    w = SWING_W
    pivots: list[tuple[float, int]] = []
    for i in range(w, len(x) - w):
        if lo[i] == lo[i - w:i + w + 1].min():
            pivots.append((float(lo[i]), i))
        if hi[i] == hi[i - w:i + w + 1].max():
            pivots.append((float(hi[i]), i))
    groups = _cluster(pivots)
    below = [g for g in groups if g["level"] < S * (1 - 0.005)]
    above = [g for g in groups if g["level"] > S * (1 + 0.005)]
    out["supports"] = sorted(below, key=lambda g: -g["level"])
    out["resistances"] = sorted(above, key=lambda g: g["level"])
    if below:
        g = out["supports"][0]
        out.update(support=round(g["level"], 2), support_touches=g["touches"], support_kind="swing")
    elif lo.min() < S:
        out.update(support=round(float(lo.min()), 2), support_touches=1, support_kind="1-year low")
    if above:
        g = out["resistances"][0]
        out.update(resistance=round(g["level"], 2), resistance_touches=g["touches"], resistance_kind="swing")
    elif hi.max() > S:
        out.update(resistance=round(float(hi.max()), 2), resistance_touches=1, resistance_kind="1-year high")
    return out


def near_level(spot: float, sr: dict, min_touches: int = 2):
    """('support', level) when the price sits within NEAR_LEVEL above a support formed by at least
    `min_touches` swings, ('resistance', level) when within NEAR_LEVEL below such a resistance, ('', None)
    otherwise. The closer one wins when both."""
    best = ("", None, float("inf"))
    for g in sr.get("supports") or []:
        d = spot / g["level"] - 1
        if g["touches"] >= min_touches and 0 <= d <= NEAR_LEVEL and d < best[2]:
            best = ("support", g, d)
    for g in sr.get("resistances") or []:
        d = g["level"] / spot - 1
        if g["touches"] >= min_touches and 0 <= d <= NEAR_LEVEL and d < best[2]:
            best = ("resistance", g, d)
    return best[0], best[1]


# ---------------------------------------------------------------- the strike --
def place_strike(k0: float, side: str, spot: float, sr: dict, usual: float, strikes=None, step: float | None = None):
    """Where to sell, given k0 — the nearest strike that meets the chance-of-expiring-worthless target.

    1. Go at least as far as the usual move by expiry: puts at or below spot × (1 − usual fall), calls at or
       above spot × (1 + usual rise) (`usual` is that price).
    2. If a support (puts) / resistance (calls) sits just beyond that strike (within 3%), go past it, so the level
       stands between the price and the strike.
    `strikes` = the listed strikes to choose from (with prices); else whole multiples of `step`.
    Returns (strike, note) — note names the level guarding the strike, if any."""
    if not (k0 == k0 and k0 > 0):
        return k0, {}
    put = side == "put"
    bound = min(k0, usual) if (put and usual == usual) else (max(k0, usual) if usual == usual else k0)

    def snap(level, strict=False):
        if strikes is not None and len(strikes):
            ks = sorted(float(k) for k in strikes)
            if put:
                c = [k for k in ks if (k < level if strict else k <= level + 1e-9)]
                return c[-1] if c else float("nan")
            c = [k for k in ks if (k > level if strict else k >= level - 1e-9)]
            return c[0] if c else float("nan")
        st_ = float(step or 1.0)
        if put:
            k = np.floor(level / st_) * st_
            return float(k - st_ if strict and k >= level - 1e-9 else k)
        k = np.ceil(level / st_) * st_
        return float(k + st_ if strict and k <= level + 1e-9 else k)

    k = snap(bound)
    if not (k == k):
        k = k0
    levels = sr.get("supports" if put else "resistances") or []
    for g in levels:                                         # nearest first
        lv = g["level"]
        if put and k * (1 - NUDGE) <= lv <= k:
            k2 = snap(lv, strict=True)
            if k2 == k2:
                k = k2
            break
        if not put and k <= lv <= k * (1 + NUDGE):
            k2 = snap(lv, strict=True)
            if k2 == k2:
                k = k2
            break
    guard = None                                            # the nearest level between the price and the strike
    for g in levels:
        if (put and k < g["level"] < spot) or (not put and spot < g["level"] < k):
            guard = g
            break
    note = {"guard": round(guard["level"], 2) if guard else float("nan"),
            "guard_touches": guard["touches"] if guard else 0,
            "beyond_usual": bool(usual == usual and ((k <= usual + 1e-9) if put else (k >= usual - 1e-9)))}
    return float(k), note


__all__ = ["ohlc_for", "monthly_moves", "horizon_moves", "months_beyond", "support_resistance", "near_level",
           "place_strike", "NEAR_LEVEL"]
