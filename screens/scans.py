"""Scans: the 200 DMA tracker, candle streaks and daily high/low breaks.

Market data comes from the shared ``market_dma`` frame, refreshed every weekday evening by the
``lakshya-dma`` timer (or the Fetch now button): daily candles, the 200 DMA, states, results dates
and tickers. Candle and high/low scans cover the Large caps (per Stocks Management) in the current
owner's portfolio; the put-selling scan covers F&O stocks.
"""

import pandas as pd
import streamlit as st

from core import state, store
from core.filters import plain_table
from core.formatting import inr

owner = state.user_name()
st.title("Scans")
st.caption(f"Owner: **{owner}**. Evening scans of your holdings and put candidates, from daily prices fetched "
           "automatically every weekday after market close.")
for _msg in st.session_state.pop("investbook_flash", []):
    st.success(_msg)


INDEX_NAMES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "NIFTY50", "NIFTYBANK"}


@st.cache_data(show_spinner=False, max_entries=8)
def _run_option_scan(stamp: str, history: pd.DataFrame, market: pd.DataFrame, names: tuple, large: tuple,
                     indices: tuple, prob: float, horizon: int, decay: float, stop: float, ivp: float) -> pd.DataFrame:
    from core import dma as _dma
    from core.option_scan import scan_stock

    mk = market.set_index("stock")
    rows = []
    for stk in names:
        closes = _dma.closes_for(history, stk)
        if closes.empty or stk not in mk.index:
            continue
        rows.append(scan_stock(stk, closes, mk.loc[stk].to_dict(), large_cap=stk in large, index=stk in indices,
                               prob=prob, horizon=horizon, decay=decay, stop=stop, iv_premium=ivp))
    return pd.DataFrame(rows)


def _option_scan_section(market: pd.DataFrame, stock_list, fno: set) -> None:
    """Probability-based option-selling scan, backtested on each F&O stock's own history."""
    from core import dma as _dma

    st.markdown("#### Option-selling scan — probability strikes, backtested on each stock")
    st.caption("For each F&O stock: the side comes from the trend (puts above a non-falling 200 DMA, calls below a "
               "falling one), the strike from a target probability of expiring worthless using the stock's 60-day "
               "volatility, and the rule is replayed on the stock's own 2-year history with your profit target and "
               "stop. **No rule wins 90–95% reliably once a stop is used** — the stop is hit on ordinary moves — so "
               "both win rates are shown and **Edge** needs positive expectancy, not just a high win rate. Premiums "
               "are model estimates (no NSE option prices on Yahoo); confirm the real premium and strike in your "
               "broker before trading. Not advice.")
    history = store.load_frame("_shared", "price_history")
    if history is None or history.empty:
        st.info("No price history yet — press **Fetch now** once (it is then kept up to date every evening).")
        return
    meta = state.get_meta()
    c1, c2, c3, c4, c5 = st.columns(5)
    prob = c1.selectbox("Chance of expiring worthless", [0.85, 0.90, 0.95], index=1, key="os_prob",
                        format_func=lambda v: f"{int(v * 100)}%")
    horizon = c2.number_input("Sessions to expiry", 10, 30, 20, 1, key="os_horizon",
                              help="About 20 sessions = selling at the start of a monthly series.")
    decay = c3.number_input("Book profit at (% decay)", 30, 90, int(meta.get("tb_target_decay", 50)), 5,
                            key="os_decay") / 100.0
    stop = c4.number_input("Stop at (× premium)", 1.5, 4.0, float(meta.get("tb_stop_multiple", 2.0)), 0.5,
                           key="os_stop", format="%.1f")
    ivp = c5.number_input("Implied vol above historical (%)", 0, 40, 10, 5, key="os_ivp",
                          help="Option sellers are paid because implied volatility usually sits above realised "
                               "volatility. 0% prices options at historical volatility (no edge by construction); "
                               "check your broker's IV vs this stock's historical volatility to set it.") / 100.0
    names = sorted(x for x in fno if x in set(history["stock"]))
    if not names:
        st.info("No F&O stock has price history yet. Tick **F&O** in Stocks Management (or trade it in the Trading "
                "Book) and press **Fetch now**.")
        return
    big = _dma.large_caps(stock_list)
    sl_idx = set()
    if stock_list is not None and not stock_list.empty and "sector" in stock_list.columns:
        sl_idx = {str(x).strip().upper() for x in stock_list.loc[
            stock_list["sector"].astype(str).str.upper().str.contains("INDEX"), "stock"]}
    indices = {n for n in names if n in INDEX_NAMES or n in sl_idx}
    stamp = str(pd.to_datetime(market["updated_at"], errors="coerce").max())
    with st.spinner("Backtesting the rule on each F&O stock…"):
        res = _run_option_scan(stamp, history, market, tuple(names), tuple(sorted(big)), tuple(sorted(indices)),
                               float(prob), int(horizon), float(decay), float(stop), float(ivp))
    if res.empty:
        st.info("Nothing to scan yet.")
        return

    def _m(v, d=2):
        v = pd.to_numeric(v, errors="coerce")
        return inr(v, d) if pd.notna(v) else ""

    def _p(v, d=0):
        v = pd.to_numeric(v, errors="coerce")
        return f"{v:.{d}f}%" if pd.notna(v) else ""

    trade = res[~res["strategy"].isin(["Skip"])].copy()
    if not trade.empty:
        trade["_wait"] = trade.get("wait", False)
        trade["_wait"] = trade["_wait"].fillna(False).astype(bool)
        trade = trade.sort_values(["_wait", "bt_expectancy_pct_prem"], ascending=[True, False])
        view = pd.DataFrame({
            "Stock": trade["stock"], "Strategy": trade["strategy"], "Edge": trade["edge"],
            "Sell": trade["side"].map({"put": "Put", "call": "Call"}),
            "Strike ≈": trade["strike"].map(lambda v: _m(v, 1)), "Spot": trade["spot"].map(_m),
            "Model premium": trade["premium"].map(_m), "Chance OTM": trade["prob_otm"].map(lambda v: _p(v, 1)),
            "Past trades": trade["bt_trades"].map(lambda v: f"{int(v)}"),
            "Win % (stop)": trade["bt_win_rate"].map(_p), "Win % (to expiry)": trade["bt_expiry_win_rate"].map(_p),
            "Avg win": trade["bt_avg_win"].map(_m), "Avg loss": trade["bt_avg_loss"].map(_m),
            "Win/loss": trade["bt_win_loss"].map(lambda v: f"{v:.2f}" if pd.notna(v) and v != float("inf") else "—"),
            "Expectancy": trade["bt_expectancy"].map(_m),
            "Exp. % of premium": trade["bt_expectancy_pct_prem"].map(lambda v: _p(v, 0)),
            "Spot stop": trade["spot_stop"].map(lambda v: _m(v, 0)), "Premium stop": trade["premium_stop"].map(_m),
            "Book profit at": trade["target"].map(_m), "Trend": trade["state"],
        })
        plain_table(view, key="tbl_option_scan", full_height=len(view) <= 25)
        st.caption("Per share. **Strike ≈** is rounded to a typical NSE strike interval — use the nearest listed "
                   "strike at or beyond it. **Spot stop**: exit on a close beyond it (the 200 DMA or your strike, "
                   "whichever comes first); **Premium stop**: buy back if the option reaches it; also close or roll "
                   "if a new strike is listed beyond yours. **Book profit at**: buy back when the premium falls to "
                   "this. **⏳ Wait** rows have results inside the expiry — trade them after results. Stocks at their 52-week high use a 95% strike. Spreads cap the tail; naked puts only on "
                   "large caps at buy-list prices (your rules).")
        for _, r in trade.iterrows():
            st.caption(f"**{r['stock']}** — {r['why']}. {r.get('stop_text', '')}.")
    else:
        st.info("No F&O stock passes right now — every candidate either lacks a clear trend or lost money on its "
                "own history with these settings. That is the scan doing its job.")
    skipped = res[res["strategy"] == "Skip"]
    if not skipped.empty:
        with st.expander(f"Skipped F&O stocks ({len(skipped)}) and why"):
            sv = pd.DataFrame({"Stock": skipped["stock"], "Trend": skipped["state"],
                               "Why": skipped["why"], "Edge": skipped["edge"].fillna("")})
            plain_table(sv, key="tbl_option_scan_skipped", full_height=len(sv) <= 25)


def _candle_sections(held: pd.DataFrame, market: pd.DataFrame, stock_list) -> None:
    """Candle streaks and previous-day high/low breaks for Large caps in this portfolio."""
    from core import dma as _dma

    big = _dma.large_caps(stock_list)
    mine = held[held["stock"].isin(big)] if not held.empty else held
    st.markdown("#### Candle streaks — Large caps in your portfolio")
    if held.empty:
        st.caption("No Equity or ETF holdings.")
        return
    if mine.empty:
        st.caption("None of your holdings is marked **Large cap** in Stocks Management, so there is nothing to scan. "
                   "Set the Marketcap column there.")
        return
    mk = market.set_index("stock")
    rows = []
    for _, h in mine.iterrows():
        if h["stock"] not in mk.index:
            continue
        r = mk.loc[h["stock"]]
        rows.append({"stock": h["stock"], "qty": h["qty"], "avg": h["avg"], **{k: r.get(k) for k in (
            "last_close", "day_open", "day_high", "day_low", "prev_high", "prev_low", "red_streak", "green_streak",
            "streak_change_pct", "low_break_days", "high_break_days", "dma200", "candle_date")}})
    data = pd.DataFrame(rows)
    if data.empty or data["red_streak"].isna().all():
        st.caption("No candle data yet for your Large caps — press **Fetch now**.")
        return
    for c in ("red_streak", "green_streak", "low_break_days", "high_break_days"):
        data[c] = pd.to_numeric(data[c], errors="coerce")
    asof = pd.to_datetime(data["candle_date"], errors="coerce").max()

    def _money(v):
        v = pd.to_numeric(v, errors="coerce")
        return inr(v, 2) if pd.notna(v) else ""

    def _streak_view(f: pd.DataFrame, col: str) -> pd.DataFrame:
        return pd.DataFrame({
            "Stock": f["stock"], "Held": f["qty"].map(lambda v: f"{v:,.0f}"),
            "Candles in a row": f[col].map(lambda v: f"{int(v)}"),
            "Move over the streak": f["streak_change_pct"].map(
                lambda v: f"{v:+.2f}%" if pd.notna(pd.to_numeric(v, errors="coerce")) else ""),
            "Last close": f["last_close"].map(_money), "Avg cost": f["avg"].map(_money),
            "200 DMA": f["dma200"].map(_money),
        })

    st.caption("Consecutive daily candles closing below their open (red) or above it (green), counted back from the "
               "latest session" + (f" ({asof:%d-%b-%y})" if pd.notna(asof) else "") + ". 7 or more in a row is rare "
               "and often stretched — a red run into support can set up a pullback entry; a green run is no place to "
               "chase.")
    c1, c2 = st.columns(2)
    red = data[data["red_streak"].between(7, 9)].sort_values("red_streak", ascending=False)
    green = data[data["green_streak"].between(7, 9)].sort_values("green_streak", ascending=False)
    red_long = data[data["red_streak"] >= 10].sort_values("red_streak", ascending=False)
    green_long = data[data["green_streak"] >= 10].sort_values("green_streak", ascending=False)

    def _long_note(f: pd.DataFrame, col: str) -> None:
        if not f.empty:
            st.caption("Also running 10+ days: " + ", ".join(f"{r['stock']} ({int(r[col])})" for _, r in f.iterrows()))

    with c1:
        st.markdown("🔴 **7–9 red candles in a row**")
        if red.empty:
            st.caption("None right now.")
        else:
            plain_table(_streak_view(red, "red_streak"), key="tbl_red_streak", full_height=True)
        _long_note(red_long, "red_streak")
    with c2:
        st.markdown("🟢 **7–9 green candles in a row**")
        if green.empty:
            st.caption("None right now.")
        else:
            plain_table(_streak_view(green, "green_streak"), key="tbl_green_streak", full_height=True)
        _long_note(green_long, "green_streak")

    st.markdown("#### Breaking the previous day's low or high — Large caps in your portfolio")
    min_days = st.number_input("Show stocks breaking for at least (days in a row)", min_value=1, max_value=20,
                               value=2, step=1, key="scan_break_min")
    brk = []
    for _, r in data.iterrows():
        lo, hi = r["low_break_days"], r["high_break_days"]
        if pd.notna(lo) and lo >= min_days:
            brk.append({"Stock": r["stock"], "Breaking": "🔻 Daily low (lower lows)", "Days in a row": int(lo),
                        "Today": _money(r["day_low"]), "Previous day": _money(r["prev_low"]),
                        "Last close": _money(r["last_close"]), "Held": f"{r['qty']:,.0f}"})
        if pd.notna(hi) and hi >= min_days:
            brk.append({"Stock": r["stock"], "Breaking": "🔺 Daily high (higher highs)", "Days in a row": int(hi),
                        "Today": _money(r["day_high"]), "Previous day": _money(r["prev_high"]),
                        "Last close": _money(r["last_close"]), "Held": f"{r['qty']:,.0f}"})
    if not brk:
        st.caption(f"No Large cap holding has broken its previous day's low or high {min_days}+ days in a row.")
    else:
        bt = pd.DataFrame(brk).sort_values(["Days in a row", "Stock"], ascending=[False, True])
        bt["Days in a row"] = bt["Days in a row"].map(str)
        plain_table(bt, key="tbl_day_breaks", full_height=len(bt) <= 25)
        st.caption("Lower lows: each session's low went under the session before. Higher highs: each session's high "
                   "went over the one before. 'Today' and 'Previous day' are the latest session's low/high and the one "
                   "before it.")


def _dma_section() -> None:
    from core import dma as _dma
    from core import dma_job as _job

    market = _job.market_frame()
    # If the daily job wrote newer prices than this session has seen, reload the portfolio so the
    # 200 DMA column is current and a later save does not write old values back.
    _stamp = str(pd.to_datetime(market["updated_at"], errors="coerce").max()) if not market.empty else ""
    if st.session_state.get("dma_seen") != _stamp:
        if st.session_state.get("dma_seen") is not None:
            st.session_state.get("data", {}).get(state.current_user(), {}).pop("portfolio", None)
            state.bump("portfolio_version")
        st.session_state["dma_seen"] = _stamp

    held = _dma.held_stocks(state.get_frame("portfolio"))
    stock_list = store.load_frame("_shared", "stocks")
    watch = _dma.watch_universe(stock_list)
    fno = _dma.fno_stocks(stock_list, [state.get_frame("trades", slug=u["slug"]) for u in state.users()])
    st.subheader("200 DMA tracker")
    last = pd.to_datetime(market["updated_at"], errors="coerce").max() if not market.empty else pd.NaT
    c1, c2 = st.columns([3, 1])
    c1.caption("The 200 DMA is the average of the last 200 daily closes, fetched automatically every weekday "
               "after market close for your holdings and the Stocks Management list"
               + (f" — last updated **{last:%d-%b-%Y %H:%M}**." if pd.notna(last) else " — not fetched yet."))
    if c2.button("Fetch now", key="dma_fetch_now", width="stretch",
                 help="Fetch the latest closes, 200 DMA and results dates now (about a minute for ~50 stocks)."):
        with st.spinner("Fetching daily closes and computing the 200 DMA…"):
            summary = _job.run(pause=0.3)
        st.session_state.get("data", {}).get(state.current_user(), {}).pop("portfolio", None)
        state.bump("portfolio_version")
        msg = f"Fetched {len(summary['ok'])} of {len(summary['stocks'])} stock(s)."
        if summary["failed"]:
            msg += " Not found: " + ", ".join(summary["failed"]) + " — fix their symbols in the status list."
        st.session_state["investbook_flash"] = [msg]
        st.rerun()

    has_data = not market.empty and (market["status"].astype(str) == "OK").any()
    if not has_data:
        st.info("No 200 DMA data yet — press **Fetch now** (the server also fetches it every weekday evening).")
        return
    _option_scan_section(market, stock_list, fno)
    _candle_sections(held, market, stock_list)

    def _num(v, d=2):
        return inr(v, d) if pd.notna(pd.to_numeric(v, errors="coerce")) else ""

    def _pct(v):
        v = pd.to_numeric(v, errors="coerce")
        return f"{v:.2f}%" if pd.notna(v) else ""

    def _date(v):
        d = pd.to_datetime(v, errors="coerce")
        return d.strftime("%d-%b-%y") if pd.notna(d) else ""

    def _scan_view(f: pd.DataFrame) -> pd.DataFrame:
        return pd.DataFrame({
            "Stock": f["stock"],
            "Held": f["qty"].map(lambda v: f"{v:,.0f}" if pd.notna(v) else "—"),
            "Last close": f["last_close"].map(_num), "200 DMA": f["dma200"].map(_num),
            "200 DMA trend": f["dma_trend"].fillna(""), "% above DMA": f["pct_vs_dma"].map(_pct),
            "52-wk high": f["high_52w"].map(_num), "% below high": f["pct_below_high"].map(_pct),
            "50 DMA": f["dma50"].map(_num),
            "Days above": f["days_above"].map(lambda v: f"{int(v)}" if pd.notna(v) else ""),
            "Next results": f["next_results"].map(_date), "Put-ready": f["put_ready"],
        })

    # ---------------- stocks above their 200 DMA: the put-selling scan
    st.markdown("#### Stocks above their 200 DMA — put-selling scan")
    st.caption("The sweet spot is a pullback inside an uptrend: not at the highs (thin premium), not below a "
               "falling 200 DMA (trend against you). **Put-ready** is given only to F&O stocks and checks the trend, "
               "the location and the calendar (no results within 30 days); strike, option prices, business and size "
               "are still yours to check — see Learnings → Options checklist → Before any stock put.")
    t1, t2 = st.columns(2)
    incl = t1.toggle("Include Stocks Management stocks I don't hold (put candidates)", value=True, key="dma_scan_watch")
    only_fno = t2.toggle("Only F&O stocks (a put can only be sold on these)", value=True, key="dma_scan_fno",
                         help=f"{len(fno)} stock(s) count as F&O: ticked in Stocks Management, or traded as futures "
                              "or options in a Trading Book.")
    universe = sorted(set(held["stock"]) | (set(watch) if incl else set()))
    if only_fno:
        universe = [x for x in universe if x in fno]
    scan = _dma.scan_table(universe, market, held, fno=fno)
    if only_fno and not fno:
        st.warning("No stock is marked F&O yet. Tick the **F&O** column in Stocks Management (stocks you trade "
                   "futures or options on are ticked automatically), or switch off *Only F&O stocks*.")
    above = scan[~scan["below"].astype(bool)] if not scan.empty else scan
    best = above[above["state"] == _dma.STATE_BEST].sort_values("pct_below_high", ascending=False)
    good = above[above["state"] == _dma.STATE_RECLAIM].sort_values("days_above")
    rest = above[~above["state"].isin([_dma.STATE_BEST, _dma.STATE_RECLAIM])]

    st.markdown("🟢 **Best — above a rising 200 DMA, pulled back 5–12% to support** · "
                "dip to the 50 DMA or a prior breakout level; trend still with you, richer premium, strike below a "
                "real floor")
    if best.empty:
        st.caption("No stock is in this state right now.")
    else:
        plain_table(_scan_view(best), key="tbl_dma_best", full_height=len(best) <= 25)
    st.markdown("🔵 **Good — just back above the 200 DMA after building a base** · two closes back above it, "
                "floor already tested; an early, confirmed trend")
    if good.empty:
        st.caption("No stock is in this state right now.")
    else:
        plain_table(_scan_view(good), key="tbl_dma_reclaim", full_height=len(good) <= 25)
    if not rest.empty:
        with st.expander(f"Other stocks above their 200 DMA ({len(rest)}) — at highs, deep pullbacks, falling DMA"):
            rv = _scan_view(rest)
            rv.insert(1, "State", rest["state"].values)
            rv.insert(2, "Sell OTM puts?", rest["state"].map(lambda x: _dma.STATE_ADVICE.get(x, "")).values)
            plain_table(rv, key="tbl_dma_other_above", full_height=len(rv) <= 25)
    n_below = int(scan["below"].astype(bool).sum()) if not scan.empty else 0
    if not scan.empty and n_below / len(scan) >= 0.6:
        st.info(f"{n_below} of {len(scan)} scanned stocks are below their 200 DMA. When most of the market looks "
                "like this, few stocks pass the trend check — the index put is the better tool (diversified, no "
                "single-stock gap risk). Stock puts come back as names reclaim their 200 DMA, often just after "
                "results.")

    # ---------------- held stocks below their 200 DMA
    st.markdown("#### Stocks below their 200 DMA")
    st.caption("Your holdings only. A close below the 200-day moving average is the stop-loss for any trade; for a "
               "long-term holding it is the prompt to re-read the thesis.")
    mine = market[market["stock"].isin(held["stock"])]
    broken = _dma.broken_table(held, market)
    if held.empty:
        st.caption("No Equity or ETF holdings to watch.")
    elif broken.empty:
        st.success(f"None of your {int((mine['status'] == 'OK').sum())} tracked holdings is below its 200 DMA.")
    else:
        trend_map = market.set_index("stock")["dma_trend"]
        view = pd.DataFrame({
            "Stock": broken["stock"], "Sector": broken["sector"],
            "Qty held": broken["qty"].map(lambda v: f"{v:,.0f}"),
            "Avg cost": broken["avg"].map(lambda v: inr(v, 2)),
            "Last close": broken["last_close"].map(lambda v: inr(v, 2)),
            "200 DMA": pd.to_numeric(broken["dma200"], errors="coerce").map(lambda v: inr(v, 2)),
            "200 DMA trend": broken["stock"].map(trend_map).fillna(""),
            "% below DMA": broken["pct_vs_dma"].map(lambda v: f"{v:.2f}%"),
            # below for the whole measurable window: the break is older than the price history shows
            "Broke below on": [d.strftime("%d-%b-%y") if pd.notna(d) else f"more than {int(n or 0):,} sessions ago"
                               for d, n in zip(pd.to_datetime(broken["broke_on"], errors="coerce"),
                                               broken["days_below"])],
            "Days below": [f"{int(n):,}" if pd.notna(d) else f"{int(n or 0):,}+"
                           for d, n in zip(pd.to_datetime(broken["broke_on"], errors="coerce"), broken["days_below"])],
            "Cost held": broken["cost"].map(inr), "Value at close": broken["value"].map(inr),
            "Unrealised P/L": broken["pl"].map(inr),
        })
        tot = {k: "" for k in view.columns}
        tot.update({"Stock": "Grand Total", "Cost held": inr(broken["cost"].sum()),
                    "Value at close": inr(broken["value"].sum()), "Unrealised P/L": inr(broken["pl"].sum())})
        plain_table(pd.concat([view, pd.DataFrame([tot])], ignore_index=True), key="tbl_dma_broken",
                    full_height=len(view) <= 25)
        st.caption(f"{len(broken)} holding(s) closed below the 200 DMA, deepest break first. Days below counts "
                   "trading days since the close first went under the average.")

    # ---------------- status of everything tracked: symbols and results dates
    tracked = sorted(set(held["stock"]) | set(watch))
    with st.expander(f"200 DMA status — all {len(tracked)} tracked stock(s), ticker symbols and results dates"):
        st.caption("Tickers are found automatically: the Stocks Management Ticker column first, then common names "
                   "(BAJAJ FINANCE → BAJFINANCE), then the name itself, then a Yahoo search — and the one that works is "
                   "saved to Stocks Management for every user. If a stock still shows **Not found**, type its NSE "
                   "ticker (e.g. ASIANPAINT, M&M) or BSE code (500325.BO); **-** stops fetching it. **Next results** "
                   "comes from Yahoo where published (often an estimate) — type the confirmed date to keep yours.")
        sym = market.set_index("stock")
        status = pd.DataFrame({"stock": tracked})
        status["held"] = status["stock"].map(held.set_index("stock")["qty"] if not held.empty else {})
        status["symbol"] = status["stock"].map(lambda x: sym["symbol"].get(x) if x in sym.index and
                                               isinstance(sym["symbol"].get(x), str) else _dma.default_symbol(x))
        for c in ("symbol_source", "last_close", "dma200", "pct_vs_dma", "dma_trend", "pct_below_high", "state",
                  "status"):
            status[c] = status["stock"].map(lambda x, c=c: sym[c].get(x) if x in sym.index else None)
        status["next_results"] = pd.to_datetime(status["stock"].map(
            lambda x: sym["next_results"].get(x) if x in sym.index else None), errors="coerce")
        status["results_source"] = status["stock"].map(
            lambda x: sym["results_source"].get(x) if x in sym.index else None).fillna("")
        status["put_ready"] = [_dma.put_ready(r, fno=fno) for r in status.to_dict("records")]
        status["status"] = status["status"].fillna("Not fetched yet")
        ro = [c for c in status.columns if c not in ("symbol", "next_results")]
        s_edit = st.data_editor(
            status, hide_index=True, width="stretch", disabled=ro,
            key=f"dma_symbols_{abs(hash(tuple(status['symbol'].astype(str)) + tuple(status['next_results'].astype(str)))) % 100000}",
            column_config={
                "stock": st.column_config.TextColumn("Stock"),
                "held": st.column_config.NumberColumn("Held", format="%.0f"),
                "symbol": st.column_config.TextColumn("Ticker symbol", help="NSE ticker (RELIANCE or RELIANCE.NS), "
                                                                            "BSE as 500325.BO, or - to skip."),
                "symbol_source": st.column_config.TextColumn(
                    "Ticker from", help="you · Stocks Management · alias (common name) · name · search (Yahoo) · "
                                        "remembered (found on an earlier day)"),
                "last_close": st.column_config.NumberColumn("Last close", format="%.2f"),
                "dma200": st.column_config.NumberColumn("200 DMA", format="%.2f"),
                "pct_vs_dma": st.column_config.NumberColumn("% vs DMA", format="%.2f"),
                "dma_trend": st.column_config.TextColumn("200 DMA trend"),
                "pct_below_high": st.column_config.NumberColumn("% below 52-wk high", format="%.2f"),
                "state": st.column_config.TextColumn("State"),
                "next_results": st.column_config.DateColumn("Next results", format="DD-MMM-YY"),
                "results_source": st.column_config.TextColumn("Results from"),
                "put_ready": st.column_config.TextColumn("Put-ready"),
                "status": st.column_config.TextColumn("Status"),
            },
        )
        if st.button("Save symbols and results dates", key="dma_symbols_save"):
            mk = market.set_index("stock")
            stock_list = store.load_frame("_shared", "stocks")
            listed = set(stock_list["stock"].astype(str).str.strip().str.upper()) \
                if stock_list is not None and not stock_list.empty else set()
            if stock_list is not None and "ticker" not in stock_list.columns:
                stock_list = stock_list.assign(ticker="")
            list_changed = False
            changed = 0
            for _, r in s_edit.iterrows():
                stk = r["stock"]
                if stk not in mk.index:
                    mk.loc[stk] = pd.Series(dtype="object")
                new_sym = str(r["symbol"] or "").strip().upper()
                new_sym = new_sym if (new_sym == "-" or "." in new_sym or not new_sym) else f"{new_sym}.NS"
                old_sym = str(mk.at[stk, "symbol"] or "") if pd.notna(mk.at[stk, "symbol"]) else ""
                if new_sym and new_sym != old_sym:
                    mk.at[stk, "symbol"] = new_sym
                    mk.at[stk, "status"] = "Ticker changed — fetch to update"
                    if stk in listed:
                        # one master copy for everyone: the Stocks Management Ticker column
                        rows = stock_list["stock"].astype(str).str.strip().str.upper() == stk
                        stock_list.loc[rows, "ticker"] = new_sym[:-3] if new_sym.endswith(".NS") else new_sym
                        mk.at[stk, "symbol_source"] = ""
                        list_changed = True
                    else:
                        mk.at[stk, "symbol_source"] = "you"
                    changed += 1
                new_nr = pd.to_datetime(r["next_results"], errors="coerce")
                old_nr = pd.to_datetime(mk.at[stk, "next_results"], errors="coerce")
                if (pd.isna(new_nr) != pd.isna(old_nr)) or (pd.notna(new_nr) and new_nr != old_nr):
                    mk.at[stk, "next_results"] = new_nr
                    mk.at[stk, "results_source"] = "you" if pd.notna(new_nr) else ""
                    changed += 1
            if changed:
                store.save_frame("_shared", "market_dma", _dma.normalise_market(mk.reset_index()))
                if list_changed:
                    store.save_frame("_shared", "stocks", stock_list)
                    state.bump("stocks_version")
                st.session_state["investbook_flash"] = [f"Saved {changed} change(s). Press Fetch now to refresh "
                                                        "any changed symbols."]
                st.rerun()
            else:
                st.info("Nothing was changed.")


entries = state.get_frame("portfolio")
_dma_section()
st.page_link("screens/portfolio_input.py", label="Go to Investment Book", icon="🏦")
