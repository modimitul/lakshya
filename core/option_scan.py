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
Z_FOR = {0.75: 0.6745, 0.80: 0.8416, 0.85: 1.0364, 0.90: 1.2816, 0.95: 1.6449,
         1.00: 3.0902}   # "100%": no strike is truly certain — the model uses 99.9%; with NSE prices, the last strike


EDGE_STRONG = "✅ Made money in past test"
EDGE_WEAK = "🟡 Made money, but won less often than the target"
NO_EDGE = "⚠️ Lost money in past test"
TOO_FEW = "Too few past setups"
EDGE_HELP = ("Edge = this exact rule (same distance from the price, your profit target and your stop) was "
             "replayed on the stock's own last 2 years. ✅ it made money overall and won about as often as "
             "the target; 🟡 it made money but won less often than the target; ⏳ it made money, but results "
             "fall before this expiry, so wait until they are out. Stocks where it lost money are left out.")
# Strategy names follow the Strategy Guide (core/strategies.py): Naked Put Sell, Naked Call Sell, Bull Put Spread,
# Bear Call Spread, ... A qualifier, when needed, goes in brackets after the name: "(far OTM)", "(at support)".
NAKED_PUT, NAKED_CALL, BULL_PUT, BEAR_CALL = "Naked Put Sell", "Naked Call Sell", "Bull Put Spread", "Bear Call Spread"
PUT_OR_SPREAD = f"{NAKED_PUT} or {BULL_PUT}"

STRATEGY_MEANING = {
    NAKED_PUT: "Sell one put. You keep the premium if the price stays above the strike till expiry. "
               "Below it you lose (or buy the shares at the strike) — so exit on the stop.",
    BULL_PUT: "Sell this put and buy a lower put as insurance. You keep the difference if the price "
              "stays above the strike; the bought put caps how much you can lose.",
    BEAR_CALL: "Sell this call and buy a higher call as insurance. You keep the difference if the price "
               "stays below the strike; the bought call caps how much you can lose.",
    NAKED_CALL: "Sell one call. You keep the premium if the price stays below the strike till expiry. "
                "Above it losses have no cap — exit on the stop. Indices only, never single stocks.",
}


STRATEGY_SHORT = {
    NAKED_PUT: "Keep the premium if the price stays above the strike; no cap on the loss below it",
    BULL_PUT: "Sell this put + buy a lower put (insurance): profit above the strike, loss capped",
    BEAR_CALL: "Sell this call + buy a higher call (insurance): profit below the strike, loss capped",
    NAKED_CALL: "Keep the premium if the index stays below the strike; no cap on the loss above it",
    PUT_OR_SPREAD: "Naked Put Sell — or buy the insurance put shown to make it a Bull Put Spread (loss capped)",
}


def _which(strategy: str) -> str:
    s = str(strategy).lower()
    if "bear call spread" in s:
        return BEAR_CALL
    if "naked call" in s:
        return NAKED_CALL
    if "or bull put spread" in s:
        return PUT_OR_SPREAD
    if "bull put spread" in s:
        return BULL_PUT
    if "naked put" in s:
        return NAKED_PUT
    return ""


def is_far_otm(strategy: str) -> bool:
    """A strategy marked "(far OTM)" — at a lifetime high, sold at least 95% out of the money."""
    return "(far otm)" in str(strategy).lower()


def strategy_short(strategy: str) -> str:
    """One-line plain-English version for a table cell."""
    return STRATEGY_SHORT.get(_which(strategy), "")


def strategy_meaning(strategy: str) -> str:
    w = _which(strategy)
    if w == PUT_OR_SPREAD:
        return (STRATEGY_MEANING[NAKED_PUT] + " Or turn it into a Bull Put Spread by buying the insurance put shown — "
                "then the loss is capped.")
    return STRATEGY_MEANING.get(w, "")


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


MIN_KEEP = 0.25            # a spread must keep at least this share of the sold premium (fees, slippage)


def fair_reward_risk(pop_pct: float) -> float:
    """The reward : risk a fairly priced trade with this probability of profit offers at expiry:
    (1 − p) / p. A 90% trade is fairly priced at about 1 : 9 — risking ₹9 to make ₹1."""
    p = pd.to_numeric(pop_pct, errors="coerce") / 100.0
    return float((1 - p) / p) if pd.notna(p) and 0 < p < 1 else float("nan")


def best_hedge(*, spot: float, strike: float, premium: float, tau: float, kind: str, sigma: float,
               index: bool = False, chain=None, min_keep: float = MIN_KEEP):
    """The insurance strike for a spread that gives the best reward : risk at expiry.

    Candidates are the strikes beyond the sold one, out to about 5% of the price (hedge_width): listed
    strikes priced from the NSE prices when a chain is given, else strike-step multiples priced at `sigma`.
    Each keeps net = premium − insurance and risks width − net; the best ratio net / (width − net) wins,
    as long as the spread keeps at least `min_keep` of the sold premium (a hair-thin credit is eaten by
    fees). Returns (hedge strike, hedge premium, priced_from) — ("chain" or "model") — or (nan, nan, '')."""
    from . import chain_reader as cr

    S, K, P = float(spot), float(strike), float(premium)
    if not (S > 0 and K > 0 and P > 0 and tau > 0):
        return float("nan"), float("nan"), ""
    far = hedge_width(S, index)
    step = strike_step(S, index)
    cands = []                                         # (k2, price, source)
    if chain is not None and len(chain):
        ks = sorted(float(k) for k in chain["strike"].dropna().unique())
        beyond = [k for k in ks if (K < k <= K + far + 1e-9)] if kind == "call" else \
                 [k for k in ks if (K - far - 1e-9 <= k < K)]
        for k2 in beyond:
            hp = cr.premium_at(chain, k2, kind)[0]
            if hp == hp and hp > 0:
                cands.append((k2, float(hp), "chain"))
    if not cands and sigma == sigma and sigma > 0:
        n = max(1, int(round(far / step)))
        for i in range(1, n + 1):
            k2 = K + i * step if kind == "call" else K - i * step
            if k2 <= 0:
                break
            hp = float(bs_price(S, k2, tau, sigma, kind))
            if hp > 0:
                cands.append((k2, round(hp, 2), "model"))
    best, fallback = None, None
    for k2, hp, src in cands:
        net = P - hp
        width = abs(K - k2)
        if net <= 0 or width - net <= 0:
            continue
        rr = net / (width - net)
        if fallback is None or abs(width - far) < abs(abs(K - fallback[0]) - far):
            fallback = (k2, hp, src)
        if net >= min_keep * P and (best is None or rr > best[0] + 1e-12):
            best = (rr, k2, hp, src)
    if best:
        return best[1], best[2], best[3]
    if fallback:
        return fallback
    return float("nan"), float("nan"), ""


def expected_pnl(*, spot: float, strike: float, net: float, kind: str, tau: float, sigma: float,
                 width: float | None = None, r: float = RATE) -> float:
    """Expected profit per share if held to expiry, when the price moves the way `sigma` says
    (lognormal). `width` caps the loss for a spread; None = no insurance."""
    S, K = float(spot), float(strike)
    if not (S > 0 and K > 0 and tau > 0 and sigma == sigma and sigma > 0 and net == net):
        return float("nan")
    z = np.linspace(-8, 8, 4001)
    ST = S * np.exp((r - 0.5 * sigma ** 2) * tau + sigma * math.sqrt(tau) * z)
    loss = np.maximum(ST - K, 0.0) if kind == "call" else np.maximum(K - ST, 0.0)
    if width is not None and width == width:
        loss = np.minimum(loss, float(width))
    pdf = np.exp(-z ** 2 / 2) / math.sqrt(2 * math.pi)
    return float(np.trapezoid((net - loss) * pdf, z))


def risk_numbers(*, spot: float, strike: float, premium: float, kind: str, tau: float, hv: float, pop: float,
                 hedge_strike=None, hedge_premium=None, stop: float = 2.0, lot=None) -> dict:
    """What the trade can make and lose, per share and per lot (when the lot size is known).
    reward_risk = max profit / max loss at expiry (spreads; naked = no cap); fair = what a fairly priced trade
    with this probability of profit would offer; overpriced = the insurance costs clearly more than fair;
    stop_loss = the loss if bought back at the stop; ev = expected profit held to expiry with the stock's own
    volatility."""
    out = {"net": float("nan"), "max_profit": float("nan"), "max_loss": float("nan"), "reward_risk": float("nan"),
           "risk_per_rupee": float("nan"), "fair": fair_reward_risk(pop), "overpriced": False,
           "stop_loss": float("nan"), "ev": float("nan"), "lot": float("nan")}
    try:
        K, P = float(strike), float(premium)
    except (TypeError, ValueError):
        return out
    if not (K > 0 and P > 0):
        return out
    spread = hedge_strike is not None and hedge_premium is not None and pd.notna(hedge_strike) and pd.notna(hedge_premium)
    net = P - float(hedge_premium) if spread else P
    width = abs(K - float(hedge_strike)) if spread else None
    out["net"] = round(net, 2)
    out["max_profit"] = round(net, 2)
    if spread and net > 0 and width - net > 0:
        out["max_loss"] = round(width - net, 2)
        out["reward_risk"] = net / (width - net)
        out["risk_per_rupee"] = (width - net) / net
        f = out["fair"]
        out["overpriced"] = bool(f == f and out["reward_risk"] < 0.7 * f)
    out["stop_loss"] = round(max(stop - 1.0, 0.0) * net, 2) if net > 0 else float("nan")
    out["ev"] = expected_pnl(spot=spot, strike=K, net=net, kind=kind, tau=tau, sigma=hv, width=width)
    lot_v = pd.to_numeric(lot, errors="coerce")
    out["lot"] = float(lot_v) if pd.notna(lot_v) and lot_v > 0 else float("nan")
    return out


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
        else:                                                   # model: the best reward : risk strike
            k2, hp, _src = best_hedge(spot=S, strike=K, premium=P, tau=tau, kind=kind, sigma=sig, index=index)
        if k2 == k2 and k2 > 0 and hp == hp:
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
               today=None, expiry=None, sr: dict | None = None, usual: dict | None = None,
               monthly: dict | None = None) -> dict:
    """Recommendation for one F&O underlying. `row` is its market_dma row (state, 200 DMA, results).
    `expiry` (a date) is the contract month being sold; results on or before it mean "wait".
    `sr` = support_resistance(), `usual` = horizon_moves() for the sessions to expiry, `monthly` =
    monthly_moves() (core.levels). With them: puts are sold below support and calls above resistance, beyond
    the usual move by expiry; a stock with no clear trend is still traded when it sits at a support (puts) or
    a resistance (calls)."""
    import datetime as _dt

    from . import dma as _dma
    from . import levels as _lv

    today = today or _dt.date.today()
    state = str(row.get("state") or "")
    dma200 = pd.to_numeric(row.get("dma200"), errors="coerce")
    nr = pd.to_datetime(row.get("next_results"), errors="coerce")
    days_to_results = (nr.date() - today).days if pd.notna(nr) and not index else None   # indices: no results
    res = {"stock": stock, "state": state, "strategy": "Skip", "side": "", "edge": "", "why": ""}

    sr = sr or {}
    spot_now = float(pd.to_numeric(pd.Series(closes), errors="coerce").dropna().iloc[-1]) if len(closes) else float("nan")
    at, lvl = _lv.near_level(spot_now, sr) if sr and spot_now == spot_now else ("", None)
    entry = "trend"
    if state in (_dma.STATE_BEST, _dma.STATE_RECLAIM, _dma.STATE_DEEP, _dma.STATE_HIGH):
        side = "put"
    elif state == _dma.STATE_BELOW_FALLING:
        side = "call"
    elif at == "support":
        side, entry = "put", "support"
    elif at == "resistance":
        side, entry = "call", "resistance"
    else:
        res["why"] = ("No clear trend (" + (state or "no data").lower() + ") and not at a support or resistance — "
                      "no side has the odds")
        return res
    use_prob = 0.95 if state == _dma.STATE_HIGH and prob < 0.95 else prob     # at highs: far OTM only
    setup = current_setup(closes, side, use_prob, horizon, index, iv_premium)
    if not setup:
        res["why"] = "Not enough price history"
        return res
    # the strike: at least the probability strike, beyond the usual move by expiry, past a support / resistance
    usual = usual or {}
    S0, sig = setup["spot"], setup["hv"] / 100.0
    frac = usual.get("avg_fall" if side == "put" else "avg_rise", float("nan"))
    usual_px = S0 * (1 - frac) if side == "put" else S0 * (1 + frac)
    k_new, note = _lv.place_strike(setup["strike"], side, S0, sr, usual_px, step=strike_step(S0, index))
    if k_new == k_new and k_new != setup["strike"] and k_new > 0:
        tau0 = horizon / TRADING_DAYS
        setup["strike"] = k_new
        setup["premium"] = round(float(bs_price(S0, k_new, tau0, sig * (1 + iv_premium), side)), 2)
        setup["prob_otm"] = round(prob_beyond(S0, k_new, tau0, sig, side) * 100, 1)
    bt = backtest(closes, side, use_prob, horizon, decay, stop, trend_filter=(entry == "trend"),
                  iv_premium=iv_premium)
    res.update({"side": side, **setup, **{f"bt_{k}": v for k, v in bt.items()}, "prob_used": use_prob,
                "tau": horizon / TRADING_DAYS, "index": bool(index), "dma200": dma200, "entry": entry,
                "support": sr.get("support", float("nan")), "support_touches": sr.get("support_touches", 0),
                "resistance": sr.get("resistance", float("nan")),
                "resistance_touches": sr.get("resistance_touches", 0),
                "levels_below": [round(g["level"], 2) for g in (sr.get("supports") or [])][:8],
                "levels_below_n": [g["touches"] for g in (sr.get("supports") or [])][:8],
                "levels_above": [round(g["level"], 2) for g in (sr.get("resistances") or [])][:8],
                "levels_above_n": [g["touches"] for g in (sr.get("resistances") or [])][:8],
                "usual_rise": usual.get("avg_rise", float("nan")), "usual_fall": usual.get("avg_fall", float("nan")),
                "month_rise": (monthly or {}).get("avg_rise", float("nan")),
                "month_fall": (monthly or {}).get("avg_fall", float("nan")),
                "month_rises": list((monthly or {}).get("rises", [])), "month_falls": list((monthly or {}).get("falls", []))})

    if side == "put":
        strategy = NAKED_PUT if index else (PUT_OR_SPREAD if large_cap else BULL_PUT)
        if state == _dma.STATE_HIGH:
            strategy += " (far OTM)"
        if entry == "support":
            strategy = (NAKED_PUT if index else BULL_PUT) + " (at support)"
        spot_stop = max(float(dma200) if pd.notna(dma200) else 0.0, setup["strike"])
        stop_txt = f"close below ₹{spot_stop:,.0f}" + (" (200 DMA)" if pd.notna(dma200) and dma200 >= setup["strike"]
                                                       else " (your strike)")
    else:
        strategy = f"{NAKED_CALL} (far OTM, outside event weeks)" if index else BEAR_CALL
        if entry == "resistance":
            strategy = f"{NAKED_CALL} (at resistance, far OTM)" if index else f"{BEAR_CALL} (at resistance)"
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
    if entry != "trend" and lvl is not None and res["strategy"] != "Skip":
        where = "above support" if entry == "support" else "below resistance"
        res["why"] = (f"No clear trend, but the price is {abs(spot_now / lvl['level'] - 1) * 100:.1f}% {where} "
                      f"₹{lvl['level']:,.0f} (formed by {lvl['touches']} swings); " + res["why"])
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
