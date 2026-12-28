"""Option-selling scan: probability-based strikes, backtested on each stock's own history.

For every F&O stock the scan
1. decides the side from the trend (puts above a non-falling 200 DMA, calls below a falling one);
2. picks a strike with a target probability of expiring out of the money (default 90%), from the
   stock's 60-day historical volatility over the holding period (default 20 sessions ≈ one monthly
   series): put strike = S·exp(−z·σ·√T), call strike = S·exp(+z·σ·√T);
3. backtests that exact rule on the stock's own daily closes: a trade is opened only on days the
   trend filter agrees, the option is priced with Black-Scholes on that day's volatility, profit is
   booked at the decay target (default 50%), the stop is hit when the option is worth `stop` × the
   premium (default 2×), otherwise it is settled at expiry. Win rate, average win/loss, win/loss ratio
   and expectancy come from those simulated trades;
4. recommends a strategy that follows the owner's rules (no naked stock calls, naked puts only on
   large caps or an index, spreads otherwise, skip when results fall before expiry) with a spot stop
   and a premium stop.

Premiums are model estimates: Yahoo Finance carries no NSE option prices. Real implied volatility is
usually above historical volatility, so real premiums tend to be higher; costs are not included.
A high win rate alone is not an edge — the "Edge" flag needs positive expectancy too.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

TRADING_DAYS = 252
RATE = 0.065                 # risk-free rate for the model (about the Indian T-bill yield)
HV_WINDOW = 60
Z_FOR = {0.85: 1.0364, 0.90: 1.2816, 0.95: 1.6449}


EDGE_STRONG = "✅ Made money in past test"
EDGE_WEAK = "🟡 Made money, but won less often than the target"
NO_EDGE = "⚠️ Lost money in past test"
TOO_FEW = "Too few past setups"
EDGE_HELP = ("Edge = this exact rule (same distance from the price, your profit target and your stop) was "
             "replayed on the stock's own last 2 years. ✅ it made money overall and won about as often as "
             "the target; 🟡 it made money but won less often than the target; ⏳ it made money, but results "
             "fall before this expiry, so wait until they are out. Stocks where it lost money are left out.")
STRATEGY_MEANING = {
    "Naked put": "Sell one put. You keep the premium if the price stays above the strike till expiry. "
                 "Below it you lose (or buy the shares at the strike) — so exit on the stop.",
    "Bull put spread": "Sell this put and buy a lower put as insurance. You keep the difference if the price "
                       "stays above the strike; the bought put caps how much you can lose.",
    "Bear call spread": "Sell this call and buy a higher call as insurance. You keep the difference if the price "
                        "stays below the strike; the bought call caps how much you can lose.",
    "Naked call": "Sell one call. You keep the premium if the price stays below the strike till expiry. "
                  "Above it losses have no cap — exit on the stop. Indices only, never single stocks.",
}


STRATEGY_SHORT = {
    "Naked put": "Keep the premium if the price stays above the strike; no cap on the loss below it",
    "Bull put spread": "Sell this put + buy a lower put (insurance): profit above the strike, loss capped",
    "Bear call spread": "Sell this call + buy a higher call (insurance): profit below the strike, loss capped",
    "Naked call": "Keep the premium if the index stays below the strike; no cap on the loss above it",
    "Naked put or spread": "Naked put — or buy the insurance put shown to make it a bull put spread (loss capped)",
}


def strategy_short(strategy: str) -> str:
    """One-line plain-English version for a table cell."""
    s = str(strategy)
    if "Bear call spread" in s:
        return STRATEGY_SHORT["Bear call spread"]
    if "Naked call" in s:
        return STRATEGY_SHORT["Naked call"]
    if "or bull put spread" in s:
        return STRATEGY_SHORT["Naked put or spread"]
    if "Bull put spread" in s:
        return STRATEGY_SHORT["Bull put spread"]
    if "aked put" in s:
        return STRATEGY_SHORT["Naked put"]
    return ""


def strategy_meaning(strategy: str) -> str:
    s = str(strategy)
    if "Bear call spread" in s:
        return STRATEGY_MEANING["Bear call spread"]
    if "Naked call" in s:
        return STRATEGY_MEANING["Naked call"]
    if "or bull put spread" in s:
        return (STRATEGY_MEANING["Naked put"] + " Or turn it into a bull put spread by buying the "
                "insurance put shown, which caps the loss.")
    if "Bull put spread" in s:
        return STRATEGY_MEANING["Bull put spread"]
    if "Naked put" in s or "naked put" in s:
        return STRATEGY_MEANING["Naked put"]
    return ""


# ------------------------------------------------------------- Black-Scholes --
def _ncdf(x):
    """Standard normal CDF (Abramowitz–Stegun 7.1.26, |error| < 1.5e-7), vectorised."""
    x = np.asarray(x, dtype=float)
    t = 1.0 / (1.0 + 0.3275911 * np.abs(x) / math.sqrt(2.0))
    poly = t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429))))
    erf = 1.0 - poly * np.exp(-(x * x) / 2.0)
    return 0.5 * (1.0 + np.sign(x) * erf)


def bs_price(S, K, tau, sigma, kind: str, r: float = RATE):
    """European option value (vectorised). At tau <= 0 the intrinsic value."""
    S, K, tau, sigma = (np.asarray(a, dtype=float) for a in (S, K, tau, sigma))
    intrinsic = np.maximum(K - S, 0.0) if kind == "put" else np.maximum(S - K, 0.0)
    live = (tau > 0) & (sigma > 0)
    tau_ = np.where(live, tau, 1.0)
    sig_ = np.where(live, sigma, 1.0)
    d1 = (np.log(S / K) + (r + 0.5 * sig_ ** 2) * tau_) / (sig_ * np.sqrt(tau_))
    d2 = d1 - sig_ * np.sqrt(tau_)
    if kind == "put":
        val = K * np.exp(-r * tau_) * _ncdf(-d2) - S * _ncdf(-d1)
    else:
        val = S * _ncdf(d1) - K * np.exp(-r * tau_) * _ncdf(d2)
    return np.where(live, np.maximum(val, 0.0), intrinsic)


def implied_vol(S: float, K: float, tau: float, price: float, kind: str, r: float = RATE) -> float:
    """Volatility at which the model price equals `price` (bisection). NaN when the price is at or below
    the option's intrinsic value or not positive."""
    try:
        S, K, tau, price = float(S), float(K), float(tau), float(price)
    except (TypeError, ValueError):
        return float("nan")
    if not (S > 0 and K > 0 and tau > 0 and price > 0):
        return float("nan")
    intrinsic = max(K * math.exp(-r * tau) - S, 0.0) if kind == "put" else max(S - K * math.exp(-r * tau), 0.0)
    if price <= intrinsic + 1e-9:
        return float("nan")
    lo, hi = 1e-4, 5.0
    if float(bs_price(S, K, tau, hi, kind, r)) < price:
        return float("nan")
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if float(bs_price(S, K, tau, mid, kind, r)) < price:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def prob_beyond(S: float, level: float, tau: float, sigma: float, kind: str, r: float = RATE) -> float:
    """Chance the price ends above `level` at expiry (put side) or below it (call side)."""
    if not (S > 0 and level > 0 and tau > 0 and sigma > 0):
        return float("nan")
    d2 = (math.log(S / level) + (r - 0.5 * sigma ** 2) * tau) / (sigma * math.sqrt(tau))
    return float(_ncdf(d2)) if kind == "put" else float(_ncdf(-d2))


def hedge_width(price: float, index: bool = False, pct: float = 0.05) -> float:
    """Gap between the sold strike and the insurance strike of a spread: about 5% of the price, in
    whole strike steps (at least one)."""
    step = strike_step(price, index)
    return max(1, int(price * pct / step + 0.5)) * step


def quote_metrics(*, spot: float, strike: float, premium: float, tau: float, hv: float, kind: str,
                  strategy: str, index: bool = False, stop: float = 2.0, decay: float = 0.5,
                  dma200=None, hedge_strike=None, hedge_premium=None) -> dict:
    """Everything that follows from one strike and premium (per share): the volatility the premium implies,
    the chance of expiring worthless, the probability of profit (beyond the breakeven), the stops, and
    for spreads the insurance leg priced at the same volatility. `hv` is the stock's historical
    volatility as a fraction."""
    out = {"iv": float("nan"), "chance_otm": float("nan"), "pop": float("nan"), "breakeven": float("nan"),
           "premium_check": "", "hedge_strike": float("nan"), "hedge_premium": float("nan"),
           "net_credit": float("nan"), "max_loss": float("nan"), "premium_stop": float("nan"),
           "target": float("nan"), "spot_stop": float("nan"), "stop_reason": ""}
    try:
        S, K, P = float(spot), float(strike), float(premium)
    except (TypeError, ValueError):
        return out
    if not (S > 0 and K > 0 and P > 0 and tau > 0):
        return out
    iv = implied_vol(S, K, tau, P, kind)
    sig = iv if pd.notna(iv) else float(hv)
    be = K - P if kind == "put" else K + P
    out.update(iv=iv, breakeven=round(be, 2), chance_otm=prob_beyond(S, K, tau, sig, kind) * 100,
               pop=prob_beyond(S, be, tau, sig, kind) * 100 if be > 0 else float("nan"),
               premium_stop=round(P * stop, 2), target=round(P * (1 - decay), 2))
    if pd.notna(iv) and hv and hv > 0:
        ratio = iv / hv
        tag = "Rich" if ratio >= 1.05 else ("Thin" if ratio < 0.95 else "Fair")
        out["premium_check"] = f"{tag} — implied {iv * 100:.0f}% vs stock's {hv * 100:.0f}%"
    d = pd.to_numeric(dma200, errors="coerce")
    if kind == "put":
        use_dma = pd.notna(d) and d >= K
        out["spot_stop"] = round(float(d) if use_dma else K, 2)
    else:
        use_dma = pd.notna(d) and d <= K
        out["spot_stop"] = round(float(d) if use_dma else K, 2)
    out["stop_reason"] = "200 DMA" if use_dma else "your strike"
    if "spread" in str(strategy).lower():
        if hedge_strike is not None and pd.notna(hedge_strike) and hedge_premium is not None and pd.notna(hedge_premium):
            k2, hp = float(hedge_strike), float(hedge_premium)      # real prices for the insurance leg
        else:
            w0 = hedge_width(S, index)
            k2 = K - w0 if kind == "put" else K + w0
            hp = float(bs_price(S, k2, tau, sig, kind)) if k2 > 0 else float("nan")
        if k2 > 0 and hp == hp:
            w = abs(K - k2)
            net = P - hp
            out.update(hedge_strike=k2, hedge_premium=round(hp, 2), net_credit=round(net, 2),
                       max_loss=round(w - net, 2))
    return out


def strike_step(price: float, index: bool = False) -> float:
    """Approximate NSE strike interval for a price (the nearest listed strike may differ)."""
    if index:
        return 100.0 if price > 30000 else 50.0
    for limit, step in ((250, 2.5), (500, 5), (1000, 10), (2500, 20), (5000, 50), (10000, 100)):
        if price < limit:
            return float(step)
    return 250.0


def round_strike(k: float, price: float, kind: str, index: bool = False) -> float:
    step = strike_step(price, index)
    return float(math.floor(k / step) * step) if kind == "put" else float(math.ceil(k / step) * step)


# ---------------------------------------------------------------- backtest ---
def backtest(closes: pd.Series, kind: str, prob: float = 0.90, horizon: int = 20, decay: float = 0.5,
             stop: float = 2.0, trend_filter: bool = True, iv_premium: float = 0.10) -> dict:
    """Simulate selling the `prob` strike every eligible day; P&L in rupees per share. Eligible days:
    put — close above a non-falling 200 DMA; call — close below a falling 200 DMA (when trend_filter).
    The strike comes from historical volatility (the real odds); the option is priced and marked at
    historical volatility × (1 + iv_premium), because implied volatility usually sits above it."""
    c = pd.to_numeric(pd.Series(closes), errors="coerce").dropna().to_numpy(dtype=float)
    out = {"trades": 0, "win_rate": float("nan"), "expiry_win_rate": float("nan"), "avg_win": float("nan"),
           "avg_loss": float("nan"), "win_loss": float("nan"), "expectancy": float("nan"),
           "expectancy_pct_prem": float("nan"), "worst": float("nan")}
    n = len(c)
    if n < 200 + horizon + 2:
        return out
    z = Z_FOR.get(round(prob, 2), 1.2816)
    logret = np.diff(np.log(c))
    hv = pd.Series(logret).rolling(HV_WINDOW).std().to_numpy() * math.sqrt(TRADING_DAYS)
    hv = np.concatenate([[np.nan], hv])                        # align: hv[t] uses returns up to t
    sma = pd.Series(c).rolling(200).mean().to_numpy()
    slope = np.full(n, np.nan)
    slope[20:] = sma[20:] / sma[:-20] - 1
    starts = np.arange(200, n - horizon)
    ok = np.isfinite(hv[starts]) & np.isfinite(sma[starts]) & (hv[starts] > 0)
    if trend_filter:
        if kind == "put":
            ok &= (c[starts] > sma[starts]) & (np.nan_to_num(slope[starts], nan=0.0) >= -0.005)
        else:
            ok &= (c[starts] < sma[starts]) & (np.nan_to_num(slope[starts], nan=0.0) < -0.005)
    starts = starts[ok]
    if len(starts) == 0:
        return out
    S0, sig = c[starts], hv[starts]
    iv = sig * (1 + iv_premium)
    tau0 = horizon / TRADING_DAYS
    K = S0 * np.exp((-z if kind == "put" else z) * sig * math.sqrt(tau0))
    prem = bs_price(S0, K, tau0, iv, kind)
    ST_all = c[starts + horizon]
    expiry_win = (ST_all > K) if kind == "put" else (ST_all < K)
    pnl = np.full(len(starts), np.nan)
    open_ = prem > 0
    for j in range(1, horizon + 1):
        if not open_.any():
            break
        Sj = c[starts + j]
        val = bs_price(Sj, K, (horizon - j) / TRADING_DAYS, iv, kind)
        hit_stop = open_ & (val >= stop * prem)
        pnl[hit_stop] = prem[hit_stop] - val[hit_stop]
        open_ &= ~hit_stop
        hit_tp = open_ & (val <= (1 - decay) * prem)
        pnl[hit_tp] = prem[hit_tp] - val[hit_tp]
        open_ &= ~hit_tp
    if open_.any():                                            # settled at expiry
        ST = c[starts + horizon]
        intrinsic = np.maximum(K - ST, 0.0) if kind == "put" else np.maximum(ST - K, 0.0)
        pnl[open_] = prem[open_] - intrinsic[open_]
    valid = np.isfinite(pnl) & (prem > 0)
    pnl, prem, expiry_win = pnl[valid], prem[valid], expiry_win[valid]
    if len(pnl) == 0:
        return out
    wins, losses = pnl[pnl > 0], pnl[pnl <= 0]
    avg_win = float(wins.mean()) if len(wins) else 0.0
    avg_loss = float(losses.mean()) if len(losses) else 0.0
    out.update({
        "trades": int(len(pnl)),
        "win_rate": float(len(wins) / len(pnl) * 100),
        "expiry_win_rate": float(expiry_win.mean() * 100),
        "avg_win": round(avg_win, 2), "avg_loss": round(avg_loss, 2),
        "win_loss": round(avg_win / abs(avg_loss), 2) if avg_loss < 0 else float("inf"),
        "expectancy": round(float(pnl.mean()), 2),
        "expectancy_pct_prem": round(float(pnl.sum() / prem.sum() * 100), 1),
        "worst": round(float(pnl.min()), 2),
    })
    return out


# ------------------------------------------------------------------- scan ----
def current_setup(closes: pd.Series, kind: str, prob: float, horizon: int, index: bool = False,
                  iv_premium: float = 0.10) -> dict:
    c = pd.to_numeric(pd.Series(closes), errors="coerce").dropna()
    if len(c) < HV_WINDOW + 2:
        return {}
    S = float(c.iloc[-1])
    sig = float(np.log(c).diff().tail(HV_WINDOW).std() * math.sqrt(TRADING_DAYS))
    tau = horizon / TRADING_DAYS
    z = Z_FOR.get(round(prob, 2), 1.2816)
    k_raw = S * math.exp((-z if kind == "put" else z) * sig * math.sqrt(tau))
    k = round_strike(k_raw, S, kind, index)
    prem = float(bs_price(S, k, tau, sig * (1 + iv_premium), kind))
    d2 = (math.log(S / k) + (RATE - 0.5 * sig ** 2) * tau) / (sig * math.sqrt(tau))
    p_otm = float(_ncdf(d2)) if kind == "put" else float(_ncdf(-d2))
    return {"spot": round(S, 2), "hv": round(sig * 100, 1), "strike": k, "premium": round(prem, 2),
            "prob_otm": round(p_otm * 100, 1), "move_1sd": round(S * sig * math.sqrt(tau), 2)}


def scan_stock(stock: str, closes: pd.Series, row: dict, *, large_cap: bool, index: bool, prob: float = 0.90,
               horizon: int = 20, decay: float = 0.5, stop: float = 2.0, iv_premium: float = 0.10,
               today=None, expiry=None) -> dict:
    """Recommendation for one F&O underlying. `row` is its market_dma row (state, 200 DMA, results).
    `expiry` (a date) is the contract month being sold; results on or before it mean "wait"."""
    import datetime as _dt

    from . import dma as _dma

    today = today or _dt.date.today()
    state = str(row.get("state") or "")
    dma200 = pd.to_numeric(row.get("dma200"), errors="coerce")
    nr = pd.to_datetime(row.get("next_results"), errors="coerce")
    days_to_results = (nr.date() - today).days if pd.notna(nr) and not index else None   # indices: no results
    res = {"stock": stock, "state": state, "strategy": "Skip", "side": "", "edge": "", "why": ""}

    if state in (_dma.STATE_BEST, _dma.STATE_RECLAIM, _dma.STATE_DEEP, _dma.STATE_HIGH):
        side = "put"
    elif state == _dma.STATE_BELOW_FALLING:
        side = "call"
    else:
        res["why"] = "No clear trend (" + (state or "no data").lower() + ") — no side has the odds"
        return res
    use_prob = 0.95 if state == _dma.STATE_HIGH and prob < 0.95 else prob     # at highs: far OTM only
    setup = current_setup(closes, side, use_prob, horizon, index, iv_premium)
    if not setup:
        res["why"] = "Not enough price history"
        return res
    bt = backtest(closes, side, use_prob, horizon, decay, stop, iv_premium=iv_premium)
    res.update({"side": side, **setup, **{f"bt_{k}": v for k, v in bt.items()}, "prob_used": use_prob,
                "tau": horizon / TRADING_DAYS, "index": bool(index), "dma200": dma200})

    if side == "put":
        strategy = ("Naked put" if index else
                    "Naked put (buy-list price) or bull put spread" if large_cap else "Bull put spread")
        if state == _dma.STATE_HIGH:
            strategy = "Far-OTM " + strategy[0].lower() + strategy[1:]
        spot_stop = max(float(dma200) if pd.notna(dma200) else 0.0, setup["strike"])
        stop_txt = f"close below ₹{spot_stop:,.0f}" + (" (200 DMA)" if pd.notna(dma200) and dma200 >= setup["strike"]
                                                       else " (your strike)")
    else:
        strategy = "Naked call (far OTM, outside event weeks)" if index else "Bear call spread"
        spot_stop = min(float(dma200) if pd.notna(dma200) else float("inf"), setup["strike"])
        stop_txt = f"close above ₹{spot_stop:,.0f}" + (" (200 DMA)" if pd.notna(dma200) and dma200 <= setup["strike"]
                                                       else " (your strike)")
    res["spot_stop"] = round(spot_stop, 2)
    res["premium_stop"] = round(setup["premium"] * stop, 2)
    res["stop_text"] = (f"Exit on a {stop_txt}, if the option reaches ₹{res['premium_stop']:,.2f} "
                        f"({stop:g}× premium), or if a new strike is listed beyond yours")
    res["target"] = round(setup["premium"] * (1 - decay), 2)

    trades, win, exp_ = bt["trades"], bt["win_rate"], bt["expectancy"]
    if expiry is not None:
        exp_days = (pd.Timestamp(expiry).date() - today).days
    else:
        exp_days = int(horizon * 1.45)
    calendar_clash = days_to_results is not None and 0 <= days_to_results <= exp_days
    if trades < 15:
        res.update(strategy="Skip", edge=TOO_FEW,
                   why=f"Only {trades} past trades matched this rule — not enough evidence")
    elif not (exp_ > 0):
        res.update(strategy="Skip", edge=NO_EDGE,
                   why=f"Won {win:.0f}% of {trades} past trades but lost money overall "
                       f"(avg win ₹{bt['avg_win']:,.2f} vs avg loss ₹{abs(bt['avg_loss']):,.2f} per share)")
    else:
        res["strategy"] = strategy
        res["edge"] = EDGE_STRONG if bt["expiry_win_rate"] >= use_prob * 100 - 5 else EDGE_WEAK
        res["why"] = (f"Won {win:.0f}% of {trades} past trades with the stop ({bt['expiry_win_rate']:.0f}% held "
                      f"to expiry); avg win ₹{bt['avg_win']:,.2f} vs avg loss "
                      f"₹{abs(bt['avg_loss']):,.2f} per share; expectancy ₹{exp_:,.2f} "
                      f"({bt['expectancy_pct_prem']:.0f}% of premium)")
    res["wait"] = False
    if calendar_clash and res["strategy"] != "Skip":
        res["wait"] = True
        res["edge"] = f"⏳ Wait — results {nr:%d-%b}"
        res["why"] = (f"Results on {nr:%d-%b} fall inside this expiry — sell after them or pick an expiry that ends "
                      f"before; " + res["why"])
    return res


__all__ = ["bs_price", "backtest", "current_setup", "scan_stock", "round_strike", "strike_step", "Z_FOR",
           "implied_vol", "prob_beyond", "quote_metrics", "hedge_width", "strategy_meaning", "strategy_short",
           "EDGE_HELP", "STRATEGY_MEANING"]
