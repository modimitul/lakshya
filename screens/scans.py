"""Scans: the 200 DMA tracker, candle streaks and daily high/low breaks.

Market data comes from the shared ``market_dma`` frame, refreshed every weekday evening by the
``lakshya-dma`` timer (or the Fetch now button): daily candles, the 200 DMA, states, results dates
and tickers. Candle and high/low scans cover the Large caps (per Stocks Management) in the current
owner's portfolio; the put-selling scan covers F&O stocks.
"""

import numpy as np
import pandas as pd
import streamlit as st

from core import state, store
from core.columns import data_editor as col_editor
from core.filters import plain_table
from core.formatting import inr
from core.option_scan import BULL_PUT, NAKED_PUT, PUT_OR_SPREAD, is_far_otm

owner = state.user_name()
st.title("Scans")
st.caption(f"Owner: **{owner}**. Evening scans of your holdings and put candidates, from daily prices fetched "
           "automatically every weekday after market close.")
for _msg in st.session_state.pop("investbook_flash", []):
    st.success(_msg)


INDEX_NAMES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "NIFTY50", "NIFTYBANK"}


QUOTES_FRAME = "option_quotes"
QUOTE_COLS = ["stock", "side", "expiry", "strike", "premium", "updated_at"]


def _today_ist():
    import datetime as _dt
    from zoneinfo import ZoneInfo
    return _dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()


@st.cache_data(show_spinner=False, max_entries=8)
def _run_option_scan(stamp: str, history: pd.DataFrame, market: pd.DataFrame, names: tuple, large: tuple,
                     indices: tuple, prob: float, horizon: int, decay: float, stop: float, ivp: float,
                     expiry_iso: str, today_iso: str) -> pd.DataFrame:
    import datetime as _dt

    from core import dma as _dma
    from core import levels as _lv
    from core.option_scan import scan_stock

    mk = market.set_index("stock")
    rows = []
    for stk in names:
        closes = _dma.closes_for(history, stk)
        if closes.empty or stk not in mk.index:
            continue
        ohlc = _lv.ohlc_for(history, stk)
        spot = float(closes.iloc[-1])
        rows.append(scan_stock(stk, closes, mk.loc[stk].to_dict(), large_cap=stk in large, index=stk in indices,
                               prob=prob, horizon=horizon, decay=decay, stop=stop, iv_premium=ivp,
                               today=_dt.date.fromisoformat(today_iso), expiry=_dt.date.fromisoformat(expiry_iso),
                               sr=_lv.support_resistance(ohlc, spot), usual=_lv.horizon_moves(ohlc, horizon),
                               monthly=_lv.monthly_moves(ohlc)))
    return pd.DataFrame(rows)


def _sr_of(r) -> dict:
    """Support / resistance levels carried on a scan row, in the shape core.levels uses."""
    def lst(k):
        v = r.get(k)
        return list(v) if isinstance(v, (list, tuple, np.ndarray)) else []

    sup = [{"level": float(a), "touches": int(b)} for a, b in zip(lst("levels_below"), lst("levels_below_n"))]
    res = [{"level": float(a), "touches": int(b)} for a, b in zip(lst("levels_above"), lst("levels_above_n"))]
    return {"supports": sup, "resistances": res}


def _load_quotes() -> pd.DataFrame:
    q = state.get_frame(QUOTES_FRAME)
    if q is None or q.empty:
        return pd.DataFrame({c: pd.Series(dtype="object") for c in QUOTE_COLS})
    q = q.copy()
    for c in QUOTE_COLS:
        if c not in q.columns:
            q[c] = pd.NA
    q["stock"] = q["stock"].astype(str).str.strip().str.upper()
    q["expiry"] = pd.to_datetime(q["expiry"], errors="coerce").dt.date
    q["strike"] = pd.to_numeric(q["strike"], errors="coerce")
    q["premium"] = pd.to_numeric(q["premium"], errors="coerce")
    return q[QUOTE_COLS]


def _save_quotes(q: pd.DataFrame, today) -> None:
    q = q[pd.to_datetime(q["expiry"], errors="coerce").dt.date >= today] if not q.empty else q
    if q.empty:
        state.put_frame(QUOTES_FRAME, None)
        return
    out = q.copy()
    out["expiry"] = pd.to_datetime(out["expiry"])
    state.put_frame(QUOTES_FRAME, out.reset_index(drop=True))


def _apply_quote_edits(today) -> None:
    """Save strike/premium edits from the last run's table (keyed by stock, side and expiry month), then
    give the table a fresh key so every derived column is recomputed from the saved numbers."""
    key = f"os_quotes_{state.version('os_quotes_ver')}"
    ed = st.session_state.get(key)
    rows = st.session_state.get("os_quote_rows") or []
    if not isinstance(ed, dict) or not ed.get("edited_rows") or not rows:
        return
    import datetime as _dt

    q = _load_quotes()
    for pos, change in ed["edited_rows"].items():
        pos = int(pos)
        if pos >= len(rows) or not isinstance(change, dict):
            continue
        r = rows[pos]
        exp = _dt.date.fromisoformat(r["expiry"])
        strike = pd.to_numeric(change.get("Strike", r["strike"]), errors="coerce")
        if "Premium" in change:
            prem = pd.to_numeric(change["Premium"], errors="coerce")
        elif "Strike" in change and (pd.isna(strike) or abs(float(strike) - float(r["strike"])) > 1e-9):
            prem = float("nan")                       # new strike: back to the model premium for it
        else:
            prem = r["premium"] if r["src"] == "you" else float("nan")
        same = (q["stock"] == r["stock"]) & (q["side"] == r["side"]) & (q["expiry"] == exp)
        q = q[~same]
        if pd.isna(strike) and pd.isna(prem):
            continue                                  # both cleared: back to the model
        if pd.isna(strike) or float(strike) <= 0:
            strike = r["model_strike"]
        q = pd.concat([q, pd.DataFrame([{
            "stock": r["stock"], "side": r["side"], "expiry": exp, "strike": float(strike),
            "premium": float(prem) if pd.notna(prem) and float(prem) > 0 else float("nan"),
            "updated_at": pd.Timestamp.now()}])], ignore_index=True)
    _save_quotes(q, today)
    st.session_state.pop(key, None)
    state.bump("os_quotes_ver")


def _ath_info(names, market: pd.DataFrame, history: pd.DataFrame) -> dict:
    """{stock: (lifetime high, date, % below it, source)} — falls back to the 2-year high in the price
    history until the evening fetch has stored the lifetime high."""
    mk = market.set_index("stock")
    out = {}
    for n in names:
        ath = pd.to_numeric(mk.at[n, "ath"], errors="coerce") if n in mk.index and "ath" in mk.columns else float("nan")
        when = pd.to_datetime(mk.at[n, "ath_date"], errors="coerce") if pd.notna(ath) else pd.NaT
        src = str(mk.at[n, "ath_source"]) if pd.notna(ath) and pd.notna(mk.at[n, "ath_source"]) else ""
        last = pd.to_numeric(mk.at[n, "last_close"], errors="coerce") if n in mk.index else float("nan")
        h = history[history["stock"] == n]
        if not h.empty:
            col = "high" if "high" in h.columns and h["high"].notna().any() else "close"
            hi = pd.to_numeric(h[col], errors="coerce")
            if hi.notna().any():
                h_max = float(hi.max())
                if pd.isna(ath) or h_max > ath:
                    ath = h_max
                    when = pd.to_datetime(h.loc[hi.idxmax(), "date"], errors="coerce")
                    src = src or "2-year high"
                if pd.isna(last):
                    last = float(pd.to_numeric(h["close"], errors="coerce").dropna().iloc[-1])
        pct = (ath - last) / ath * 100 if pd.notna(ath) and ath > 0 and pd.notna(last) else float("nan")
        out[n] = (ath, when, pct, src)
    return out


def _default_months(today) -> list:
    """The current-month contract and the next one (after this month's expiry day: next month and the
    month after)."""
    from core import expiry as _exp

    return _exp.upcoming_expiries(today, 2)


def _sync_months(today) -> list:
    """The three monthly contracts NSE lists (current, next, far) — what Sync now fetches."""
    from core import expiry as _exp

    return _exp.sync_months(today)


def _month_choices(today) -> list:
    from core import expiry as _exp

    return sorted(set(_exp.upcoming_expiries(today, 4)) | set(_default_months(today)))


def _scan_months(today) -> list:
    """The expiry month picked in the option-selling scan (default: the current-month contract)."""
    import datetime as _dt

    got = st.session_state.get("scan_months")
    if got:
        return [_dt.date.fromisoformat(x) for x in got]
    return _default_months(today)[:1]


CHAIN_FRAME = "option_chain"
CHAIN_META = ["stock", "expiry", "spot", "as_of", "source", "uploaded_at"]
MIN_POP = 75.0      # never suggest a trade whose probability of profit is lower (per the person's rule)
MIN_PREMIUM = 0.05  # below one NSE tick there is nothing to sell


def _load_chains() -> pd.DataFrame:
    from core.chain_reader import CHAIN_COLUMNS

    c = store.load_frame("_shared", CHAIN_FRAME)
    cols = CHAIN_META + CHAIN_COLUMNS
    if c is None or c.empty:
        return pd.DataFrame({k: pd.Series(dtype="object") for k in cols + ["lot"]})
    c = c.copy()
    for k in cols:
        if k not in c.columns:
            c[k] = pd.NA
    c["stock"] = c["stock"].astype(str).str.strip().str.upper()
    c["expiry"] = pd.to_datetime(c["expiry"], errors="coerce").dt.date
    for k in CHAIN_COLUMNS + ["spot"]:
        c[k] = pd.to_numeric(c[k], errors="coerce")
    # lot size: saved by the broker syncs (v3.31); blank for screenshots / CSVs
    c["lot"] = pd.to_numeric(c["lot"], errors="coerce") if "lot" in c.columns else float("nan")
    return c[cols + ["lot"]]


def save_chain(table: pd.DataFrame, stock: str, expiry, spot, as_of, source: str, today) -> int:
    """Replace the saved NSE prices for one stock and expiry (expired months are dropped). Returns the
    number of strikes saved."""
    from core.chain_reader import CHAIN_COLUMNS

    tbl = table[CHAIN_COLUMNS].copy()
    for k in CHAIN_COLUMNS:
        tbl[k] = pd.to_numeric(tbl[k], errors="coerce")
    tbl = tbl[tbl["strike"] > 0].sort_values("strike").drop_duplicates("strike")
    tbl.insert(0, "stock", str(stock).strip().upper())
    tbl.insert(1, "expiry", pd.Timestamp(expiry))
    tbl["spot"] = float(spot) if spot else float("nan")
    tbl["as_of"] = as_of if pd.notna(as_of) else pd.Timestamp.now()
    tbl["source"] = source
    tbl["uploaded_at"] = pd.Timestamp.now()
    chains = _load_chains()
    keep = chains[~((chains["stock"] == tbl["stock"].iloc[0]) & (chains["expiry"] == expiry))
                  & (pd.to_datetime(chains["expiry"], errors="coerce").dt.date >= today)].copy()
    keep["expiry"] = pd.to_datetime(keep["expiry"])
    out = pd.concat([keep, tbl], ignore_index=True) if not keep.empty else tbl
    store.save_frame("_shared", CHAIN_FRAME, out.reset_index(drop=True))
    return len(tbl)


@st.cache_data(show_spinner=False, max_entries=64)
def _read_chain_file(data: bytes, name: str) -> dict:
    from core import chain_reader as cr

    return cr.read_file(data, name)


_KOTAK_ABOUT = (
    "Every weekday evening (after the 200 DMA fetch) the server reads each F&O stock's option chain from Kotak Neo "
    "for the three listed expiry months (this month, next, and the one after), so strikes and premiums in every "
    "scan are the market's. It uses only your "
    "Kotak Neo **Trade API token**: Kotak's market-data calls need no daily authenticator code or MPIN, and "
    "Lakshya never asks for them — so it cannot place orders. Kotak gives the last traded price of each strike "
    "(no bid/ask); a strike that hasn't traded today is left blank so an old price is never used. Press "
    "**Sync now** during market hours for live prices.")
_KOTAK_SETUP = (
    "In the Kotak Neo app or website: **More** → **Trade API** → **Generate application** → copy the token and "
    "paste it below. It is stored encrypted on this server and never shown again. Don't share it with anyone. "
    "If **Test** says the token was refused, add this server's IP address to the whitelisted IPs on the same "
    "Trade API page and try again.")
_UPSTOX_ABOUT = (
    "Every weekday evening (after the 200 DMA fetch) the server reads each F&O stock's option chain from Upstox "
    "for the three listed expiry months. It uses Upstox's free **Analytics Token**: read-only (it cannot place "
    "orders), valid for one year, no daily login. Gives last traded price, bid, ask and IV. Used only when no "
    "Kotak Neo token is saved.")
_UPSTOX_SETUP = (
    "On upstox.com sign in → **Developer Apps** (create an app if you have none) → **Analytics** tab → "
    "**Generate Token** → copy it and paste it below. It is stored encrypted on this server and is never shown "
    "again. Don't share it with anyone.")


def _provider_panel(mod, key: str, name: str, err, about: str, setup: str, label: str, placeholder: str,
                    names: list, months: list, stock_list, renew_years: int | None = None) -> None:
    """One broker's part of the option-price sync box: status, last result, Sync now / Test, token form."""
    cfg = mod.settings()
    last = cfg.get("last_sync") or {}
    has = mod.has_token()
    st.caption(about)
    if has:
        saved = pd.to_datetime(cfg.get("saved_at"), errors="coerce")
        txt = "Token saved" + (f" on **{saved:%d-%b-%Y}**" if pd.notna(saved) else "")
        if renew_years and pd.notna(saved):
            txt += f" — renew before **{saved + pd.DateOffset(years=renew_years):%d-%b-%Y}**"
        st.markdown(txt + ".")
        if last:
            ok, failed = last.get("ok") or [], last.get("failed") or {}
            if last.get("error"):
                st.error(last["error"])
            else:
                st.caption(f"Last sync: **{len(ok)}** chain(s), {last.get('rows', 0):,} strike rows"
                           + (f" · {len(failed)} not found" if failed else "") + ".")
                if last.get("stopped"):
                    st.warning(last["stopped"])
            if failed:
                plain_table(pd.DataFrame({"Stock · month": list(failed), "Why": list(failed.values())}),
                            key=f"tbl_{key}_failed")
        b1, b2, _b3 = st.columns([1, 1, 3])
        if b1.button("Sync now", key=f"{key}_sync_now", type="primary",
                     help=f"Fetch the option chains of {len(names)} F&O stock(s) for "
                          + ", ".join(f"{m:%b-%y}" for m in months) + f" from {name} now."):
            bar = st.progress(0.0, text=f"Syncing option prices from {name}…")

            def _tick(i, n, stock):
                bar.progress(min(i / max(n, 1), 1.0), text=f"Syncing {stock}… ({min(i + 1, n)}/{n})")

            try:
                res = mod.sync(names, months, stock_list=stock_list, today=_today_ist(), progress=_tick)
                st.session_state["investbook_flash"] = (
                    f"Synced real option prices from {name}: {len(res['ok'])} chain(s)"
                    + (f", {len(res['failed'])} not found" if res["failed"] else "") + ".")
            except err as exc:
                mod.record_sync({"at": pd.Timestamp.now().isoformat(), "error": str(exc), "ok": [], "failed": {},
                                 "rows": 0})
                st.session_state["investbook_flash"] = f"⚠️ {name} sync failed: {exc}"
            st.rerun()
        if b2.button("Test", key=f"{key}_test", help=f"One call to {name} (NIFTY) to check the token."):
            try:
                st.success(mod.test_connection())
            except err as exc:
                st.error(str(exc))
        if hasattr(mod, "diagnose"):
            _diagnose_panel(mod, key, name, err, names, months, stock_list)
    if not state.is_admin():
        if not has:
            st.info(f"Ask the administrator to set up the {name} token.")
        return
    st.markdown("**" + ("Replace the token" if has else "Set up") + "** (administrator)")
    st.caption(setup)
    with st.form(f"{key}_token_form", clear_on_submit=True, border=False):
        tok = st.text_input(label, type="password", placeholder=placeholder)
        if st.form_submit_button(f"Save {name} token", type="primary"):
            try:
                mod.save_token(tok)
                st.session_state["investbook_flash"] = f"{name} token saved (encrypted). Press Test, then Sync now."
                st.rerun()
            except err as exc:
                st.error(str(exc))
    if has and st.button("Remove token", key=f"{key}_remove"):
        mod.clear_token()
        st.session_state["investbook_flash"] = f"{name} token removed."
        st.rerun()


def _diagnose_panel(mod, key: str, name: str, err, names: list, months: list, stock_list) -> None:
    """🔍 Check one stock: the broker's real replies for one stock and month, shown as they came (key names,
    sizes and a short excerpt; never the token). Nothing is saved."""
    import json as _json

    with st.expander("🔍 Check one stock — see exactly what Kotak Neo sends back", expanded=False):
        st.caption("For when the sync says a chain wasn't found. Asks Kotak Neo for one stock's expiry list and "
                   "option chain (the same calls the sync makes, plus the fallbacks) and shows each reply. "
                   "Nothing is saved, and the token is never shown. A screenshot of this is enough to pin down "
                   "what's wrong.")
        if not names:
            st.info("No F&O stocks to check.")
            return
        pick = st.session_state.get("scan_stock")
        if pick in names and pick != st.session_state.get(f"{key}_diag_follow"):
            st.session_state[f"{key}_diag_stock"] = pick       # follow the stock picked below, until changed here
            st.session_state[f"{key}_diag_follow"] = pick
        c1, c2, c3 = st.columns([2, 2, 1])
        stock = c1.selectbox("Stock", names, key=f"{key}_diag_stock")
        ms = sorted(months)
        month = c2.selectbox("Month", ms, index=0, key=f"{key}_diag_month", format_func=lambda m: f"{m:%b-%Y}")
        c3.markdown("<div style='height:1.75rem'></div>", unsafe_allow_html=True)
        if c3.button("Check", key=f"{key}_diag_go", type="primary", width="stretch"):
            try:
                with st.spinner(f"Asking {name} about {stock} {month:%b-%Y}…"):
                    st.session_state[f"{key}_diag"] = {"stock": stock, "month": month.isoformat(),
                                                       "steps": mod.diagnose(stock, month, stock_list=stock_list)}
            except err as exc:
                st.session_state[f"{key}_diag"] = {"stock": stock, "month": month.isoformat(), "error": str(exc)}
        got = st.session_state.get(f"{key}_diag")
        if not got:
            return
        st.markdown(f"**{got['stock']} · {pd.Timestamp(got['month']):%b-%Y}** — checked just now")
        if got.get("error"):
            st.error(got["error"])
            return
        for i, stp in enumerate(got["steps"], 1):
            status = stp.get("status")
            ok = str(stp.get("result", "")).startswith("✅") or (i == 1 and status == 200 and "listed:" in
                                                                  str(stp.get("result", "")))
            icon = "✅" if ok else ("⚠️" if status == 200 else "❌")
            st.markdown(f"{icon} **{i}. {stp['call']}** — HTTP {status if status is not None else '—'}")
            st.caption(f"Sent: `{_json.dumps(stp.get('sent') or {}, ensure_ascii=False)}`  \n"
                       f"Reply held: `{stp.get('reply') or '—'}`  \nResult: {str(stp.get('result', '')).lstrip('✅ ')}")
            if stp.get("excerpt"):
                st.code(stp["excerpt"], language="json", wrap_lines=True)


def _price_sync_section(names: list, months: list, stock_list) -> None:
    """Daily sync of real option prices from a broker (Kotak Neo, or Upstox) — one box, a tab per broker."""
    from core import dma_job, kotak, upstox

    active = dma_job.option_provider()
    if active is None:
        head = "🔄 Daily sync of real option prices (Kotak Neo or Upstox) — not set up"
    else:
        name = getattr(active, "SOURCE", "Upstox")
        last = active.settings().get("last_sync") or {}
        when = pd.to_datetime(last.get("at"), errors="coerce")
        if last.get("error"):
            head = f"🔄 Daily {name} sync — ⚠️ last attempt failed" + (f" ({when:%d-%b %H:%M})" if pd.notna(when) else "")
        elif pd.notna(when):
            head = f"🔄 Daily {name} sync — on · last synced {when:%d-%b %H:%M}"
        else:
            head = f"🔄 Daily {name} sync — on · not synced yet"
    with st.expander(head, expanded=active is None):
        if kotak.has_token() and upstox.has_token():
            st.caption("Both tokens are saved: the daily sync uses **Kotak Neo**; Upstox stays as a standby.")
        t_kotak, t_upstox = st.tabs(["Kotak Neo", "Upstox"])
        with t_kotak:
            _provider_panel(kotak, "kotak", "Kotak Neo", kotak.KotakError, _KOTAK_ABOUT, _KOTAK_SETUP,
                            "Kotak Neo API token", "<CONSUMER_KEY>", names, months, stock_list)
        with t_upstox:
            _provider_panel(upstox, "upstox", "Upstox", upstox.UpstoxError, _UPSTOX_ABOUT, _UPSTOX_SETUP,
                            "Upstox Analytics Token", "<ANALYTICS_TOKEN>", names, months, stock_list, renew_years=1)


def _chain_section(names: list, exps: list, expiry, today, stock_list, market: pd.DataFrame) -> None:
    """Upload NSE option-chain screenshots or the page's CSV, check the numbers read, save them for the
    scan to use (shared by everyone on this server)."""
    import datetime as _dt

    from core import chain_reader as cr
    from core import expiry as _exp

    chains = _load_chains()
    with st.expander("📷 Or upload NSE option-chain screenshots / CSV (for stocks the sync misses)"):
        st.caption(
            "On nseindia.com open **Option Chain**, pick the stock and the **same expiry as the scan**, then either "
            "click **Download (.csv)** and upload that file (exact), or take screenshots and upload them (read "
            "automatically — check the numbers before saving). In every screenshot keep the purple column-name row "
            "(OI · … · STRIKE · …) and the whole width of the table; include the line \"Underlying Symbol : … As on "
            "…\" in at least one so the stock, price and time are picked up. Several screenshots of one stock (to "
            "cover more strikes) can be uploaded together. Nothing is fetched from NSE by the app.")
        ver = state.version("chain_upload_ver")
        files = st.file_uploader("Screenshots (PNG/JPG) or Download (.csv) — one stock at a time",
                                 type=["png", "jpg", "jpeg", "csv"], accept_multiple_files=True,
                                 key=f"chain_files_{ver}")
        if files:
            results, errors = [], []
            with st.spinner("Reading the option chain… (about 7 seconds per screenshot)"):
                for f in files:
                    try:
                        results.append(_read_chain_file(f.getvalue(), f.name))
                    except cr.ChainReadError as exc:
                        errors.append(f"**{f.name}** — {exc}")
            for e in errors:
                st.warning(e)
            if results:
                tick = {}
                if stock_list is not None and not stock_list.empty and "ticker" in stock_list.columns:
                    for _, srow in stock_list.iterrows():
                        t = str(srow.get("ticker") or "").strip().upper().replace(".NS", "").lstrip("^")
                        if t and t != "NAN":
                            tick[t] = str(srow["stock"]).strip().upper()
                sym = next((r_["symbol"] for r_ in results if r_.get("symbol")), "")
                guess = sym if sym in names else tick.get(sym, "")
                options = sorted(set(names) | ({guess} if guess else set()))
                c1, c2, c3 = st.columns([1, 2, 1])
                stock = c1.selectbox("Stock", options, index=options.index(guess) if guess in options else None,
                                     key=f"chain_stock_{ver}", placeholder="Pick the stock",
                                     help=f"Read from the screenshot: {sym}" if sym else "Not in the screenshot — pick it.")
                det_exp = next((r_["expiry"] for r_ in results if r_.get("expiry")), None)
                exp_opts = sorted(set(exps) | ({det_exp} if det_exp and det_exp >= today else set()))
                exp_iso = c2.selectbox("Expiry", [e.isoformat() for e in exp_opts],
                                       index=exp_opts.index(det_exp if det_exp in exp_opts else expiry),
                                       format_func=lambda v: _exp.label(_dt.date.fromisoformat(v), today),
                                       key=f"chain_exp_{ver}")
                det_spot = next((r_["spot"] for r_ in results if pd.notna(r_.get("spot"))), float("nan"))
                as_of = next((r_["as_of"] for r_ in results if pd.notna(r_.get("as_of"))), pd.NaT)
                merged = cr.merge([r_["table"] for r_ in results])
                how = "read from the screenshot's header"
                if pd.isna(det_spot):
                    sess = _exp.sessions_until(today, _dt.date.fromisoformat(exp_iso))
                    det_spot = cr.implied_spot(merged, max(sess, 1) / 252)
                    how = "worked out from the call and put prices near the money (put-call parity)"
                if pd.isna(det_spot) and stock and stock in set(market["stock"]):
                    det_spot = pd.to_numeric(market.set_index("stock").at[stock, "last_close"], errors="coerce")
                    how = "the last close"
                spot = c3.number_input("Spot (underlying price)", min_value=0.0, format="%.2f",
                                       value=float(det_spot) if pd.notna(det_spot) else 0.0,
                                       key=f"chain_spot_{ver}_{stock}", help=f"Starts as {how}. Correct it if needed.")
                merged["Check"] = cr.checks(merged)
                n_bad = int((merged["Check"] != "").sum())
                st.caption(f"Read **{len(merged)} strikes** from {len(results)} file(s)"
                           + (f" · prices as on **{as_of:%d-%b-%Y %H:%M}**" if pd.notna(as_of) else "")
                           + (f" · **{n_bad} row(s) flagged** in **Check** — compare those with the screenshot "
                              "(\"read as … or …\" means the reading was unsure; the other notes are usually just "
                              "thin trading far from the price)" if n_bad else " · every number read consistently")
                           + ". Fix any wrong number in the table before saving.")
                view = merged.drop(columns="doubt").rename(columns=cr.LABELS)
                edited = st.data_editor(view, key=f"chain_grid_{ver}", hide_index=True, width="stretch",
                                        height=(min(len(view), 15) + 1) * 35 + 3, disabled=["Check"],
                                        column_config={
                                            "Check": st.column_config.TextColumn("Check", width="large"),
                                            **{lab: st.column_config.NumberColumn(lab, format="%.2f", min_value=0.0)
                                               for k, lab in cr.LABELS.items()}})
                if st.toggle("Show my screenshots to compare", key=f"chain_show_{ver}"):
                    for f in files:
                        if not f.name.lower().endswith(".csv"):
                            st.image(f.getvalue(), caption=f.name)
                if st.button("Save these prices", type="primary", key=f"chain_save_{ver}", disabled=not stock):
                    back = {v: k for k, v in cr.LABELS.items()}
                    exp_d = _dt.date.fromisoformat(exp_iso)
                    n = save_chain(edited.rename(columns=back), stock, exp_d, spot, as_of,
                                   " + ".join(dict.fromkeys(r_["source"] for r_ in results)), today)
                    st.session_state["investbook_flash"] = (f"Saved real prices for **{stock}** "
                                                            f"{exp_d:%d-%b-%Y}: {n} strikes.")
                    state.bump("chain_upload_ver")
                    st.rerun()
        if not chains.empty:
            summ = (chains.groupby(["stock", "expiry"], as_index=False)
                    .agg(strikes=("strike", "count"), spot=("spot", "first"), as_of=("as_of", "max"),
                         source=("source", "first")))
            summ = summ.sort_values(["expiry", "stock"])
            st.markdown("**Real prices loaded**")
            plain_table(pd.DataFrame({
                "Stock": summ["stock"], "Expiry": summ["expiry"].map(lambda d: f"{d:%d-%b-%Y}"),
                "Strikes": summ["strikes"], "Spot": summ["spot"].map(lambda v: inr(v, 2) if pd.notna(v) else ""),
                "Prices as on": pd.to_datetime(summ["as_of"], errors="coerce").map(
                    lambda t: f"{t:%d-%b %H:%M}" if pd.notna(t) else ""),
                "From": summ["source"]}), key="tbl_option_chains")
            labels = [f"{a} · {b:%d-%b-%Y}" for a, b in zip(summ["stock"], summ["expiry"])]
            drop = st.multiselect("Remove", labels, key="chain_remove_pick", placeholder="Pick loaded prices to remove")
            if drop and st.button("Remove selected", key="chain_remove"):
                gone = {tuple(x.split(" · ")) for x in drop}
                mask = chains.apply(lambda rr: (rr["stock"], f"{rr['expiry']:%d-%b-%Y}") in gone, axis=1)
                rest = chains[~mask].copy()
                rest["expiry"] = pd.to_datetime(rest["expiry"])
                store.save_frame("_shared", CHAIN_FRAME, rest.reset_index(drop=True) if not rest.empty else None)
                st.session_state.pop("chain_remove_pick", None)
                st.rerun()


SB_COLUMNS = ["Stock", "Spot", "200 DMA Price", "Leg", "Strike", "Premium", "Profit", "Stop Loss", "Breakeven",
              "Max Profit", "Max Loss", "Probability of Profit", "Price from"]


def _apply_builder_edits() -> None:
    """Keep the strikes / premiums typed in the builder's last table (per stock, month and strategy), then give
    the table a fresh key so every number is worked out again from them."""
    key = f"sb_legs_{state.version('sb_ver')}"
    ed = st.session_state.get(key)
    meta = st.session_state.get("sb_meta") or {}
    if not isinstance(ed, dict) or not ed.get("edited_rows") or not meta:
        return
    edits = st.session_state.setdefault("sb_edits", {})
    ctx = meta["ctx"]
    mine = dict(edits.get(ctx, {}))
    for pos, change in ed["edited_rows"].items():
        pos = int(pos)
        if pos >= len(meta["rows"]) or not isinstance(change, dict):
            continue
        leg = meta["rows"][pos]
        if leg is None:                                 # the Net row / your shares: nothing to type there
            continue
        cur = dict(mine.get(leg, {}))
        if "Strike" in change:
            k = pd.to_numeric(change["Strike"], errors="coerce")
            if pd.isna(k) or k <= 0:
                cur.pop("strike", None)
            else:
                cur["strike"] = float(k)
            if "Premium" not in change:
                cur.pop("premium", None)                # new strike: its own price again
        if "Premium" in change:
            p_ = pd.to_numeric(change["Premium"], errors="coerce")
            if pd.isna(p_) or p_ <= 0:
                cur.pop("premium", None)
            else:
                cur["premium"] = float(p_)
        if cur:
            mine[leg] = cur
        else:
            mine.pop(leg, None)
    edits[ctx] = mine
    st.session_state.pop(key, None)
    state.bump("sb_ver")


def _fetch_chain_now(prov, stock: str, expiry, today) -> str:
    """Ask the connected broker for one stock's option chain for one month now (the evening sync had none).
    Saves it like the sync does. Returns '' when prices came back, else why not."""
    name = getattr(prov, "SOURCE", "Upstox")
    err = getattr(prov, "KotakError", None) or getattr(prov, "UpstoxError", Exception)
    kw = {"quick": True} if name == "Kotak Neo" else {}
    try:
        with st.spinner(f"Asking {name} for {stock}'s {expiry:%b-%Y} option chain…"):
            res = prov.sync([stock], [expiry], stock_list=store.load_frame("_shared", "stocks"), pause=0, record=False,
                            today=today, **kw)
    except err as exc:
        return _plain(str(exc), name)
    if res.get("ok"):
        return ""
    why = list(dict.fromkeys(_plain(str(v), name) for v in (res.get("failed") or {}).values()))
    return "; ".join(why)[:260] or "no strikes came back"


def _plain(msg: str, name: str) -> str:
    """A broker error in plain words (network details left out)."""
    if msg.startswith("Couldn't reach"):
        return f"couldn't reach {name} (network, or {name} not answering)"
    return msg[:220]


def _lot_typed(stock: str, key: str) -> None:
    """The lot quantity was changed in the builder: keep it (for every owner) until reset."""
    from core import lots as _lots

    v = pd.to_numeric(st.session_state.get(key), errors="coerce")
    if pd.notna(v) and v > 0:
        _lots.set_lot(stock, v, _lots.YOU)
    else:
        if _lots.get(stock)[1] == _lots.YOU:
            _lots.clear(stock)
        back, _src = _lots.best(stock, live=False)
        st.session_state[key] = int(back) if back == back else None


def _lot_reset(stock: str, key: str) -> None:
    """Forget a typed lot quantity and ask Kotak Neo again."""
    from core import lots as _lots

    _lots.clear(stock)
    back, _src = _lots.best(stock, live=True)
    st.session_state[key] = int(back) if back == back else None


def _strategy_builder(stock: str, expiry, *, history: pd.DataFrame, market: pd.DataFrame, chains: pd.DataFrame,
                      res: pd.DataFrame, prob: float, ivp: float, decay: float, stop: float, index: bool, today) -> None:
    """One stock: its support / resistance and usual monthly range, a strategy to pick, and a row per leg with
    editable strike and premium — what the strategy can make and lose at expiry."""
    from core import builder as _b
    from core import dma as _dma
    from core import expiry as _exp
    from core import levels as _lv
    from core import chain_reader as cr
    from core import dma_job as _job
    from core import last_strikes as _last
    from core import lots as _lots
    from core.chain_reader import CHAIN_COLUMNS

    st.markdown(f"##### 🧮 {stock} — support, resistance and a strategy for {expiry:%b-%Y} (expires {expiry:%d-%b})")
    closes = _dma.closes_for(history, stock)
    ohlc = _lv.ohlc_for(history, stock)
    if closes.empty or len(closes) < 70:
        st.info("Not enough price history for this stock yet — press **Fetch now**.")
        return
    ch = chains[(chains["stock"] == stock) & (chains["expiry"] == expiry)] if chains is not None else pd.DataFrame()
    prov = _job.option_provider()
    ckey = f"{stock}|{expiry.isoformat()}"
    chain_tried = st.session_state.setdefault("chain_tried", {})
    if ch.empty and prov is not None and ckey not in chain_tried:
        chain_tried[ckey] = _fetch_chain_now(prov, stock, expiry, today)  # once per stock and month
        fresh = _load_chains()
        ch = fresh[(fresh["stock"] == stock) & (fresh["expiry"] == expiry)]
    ctab = ch[CHAIN_COLUMNS] if not ch.empty else None
    spot = float(closes.iloc[-1])
    if ctab is not None and ch["spot"].notna().any():
        spot = float(ch["spot"].dropna().iloc[0])
    mrow = market.set_index("stock").loc[stock] if stock in set(market["stock"]) else None
    dma200 = pd.to_numeric(mrow["dma200"], errors="coerce") if mrow is not None else float("nan")
    sessions = max(3, _exp.sessions_until(today, expiry))
    tau = sessions / 252.0
    sr = _lv.support_resistance(ohlc, spot)
    mon = _lv.monthly_moves(ohlc)
    usual = _lv.horizon_moves(ohlc, sessions)
    chain_lot = float("nan")
    if ctab is not None and "lot" in ch.columns and pd.to_numeric(ch["lot"], errors="coerce").notna().any():
        chain_lot = float(pd.to_numeric(ch["lot"], errors="coerce").dropna().iloc[0])
    tried = st.session_state.setdefault("lot_tried", set())
    lot0, lot_src = _lots.best(stock, chain_lot=chain_lot, live=stock not in tried)
    tried.add(stock)

    # levels
    c = st.columns(6)
    sup, res_ = sr.get("support", float("nan")), sr.get("resistance", float("nan"))
    mr, mf = mon.get("avg_rise", float("nan")), mon.get("avg_fall", float("nan"))

    def card(col, label, value, note, help_=None):
        col.metric(label, value, note, delta_color="off", delta_arrow="off", help=help_)

    card(c[0], "Spot", f"₹{spot:,.2f}", None)
    card(c[1], "200 DMA", f"₹{dma200:,.2f}" if pd.notna(dma200) else "—",
         (f"price {(spot / dma200 - 1) * 100:+.1f}% vs it" if pd.notna(dma200) and dma200 else None))
    card(c[2], "Support", f"₹{sup:,.0f}" if sup == sup else "—",
         f"{sr.get('support_touches', 0)} swing(s) · {(sup / spot - 1) * 100:+.1f}%" if sup == sup else None,
         "Nearest level below the price where it turned up before (swing lows/highs of the last year within 1.5% "
         "of each other). More swings = stronger.")
    card(c[3], "Resistance", f"₹{res_:,.0f}" if res_ == res_ else "—",
         f"{sr.get('resistance_touches', 0)} swing(s) · {(res_ / spot - 1) * 100:+.1f}%" if res_ == res_ else None,
         "Nearest level above the price where it turned down before.")
    card(c[4], "Usual monthly high", f"₹{spot * (1 + mr):,.0f}" if mr == mr else "—",
         f"+{mr * 100:.1f}% monthly max rise" if mr == mr else None,
         f"On average over {mon.get('n', 0)} complete months, the highest the stock went above the previous "
         "month's close — from today's price.")
    card(c[5], "Usual monthly low", f"₹{spot * (1 - mf):,.0f}" if mf == mf else "—",
         f"−{mf * 100:.1f}% monthly max fall" if mf == mf else None,
         f"On average over {mon.get('n', 0)} complete months, the lowest the stock went below the previous "
         "month's close — from today's price.")
    lp = cr.last_strike(ctab, "put", spot) if ctab is not None else None
    lc = cr.last_strike(ctab, "call", spot) if ctab is not None else None
    man = _last.get(stock, expiry)
    d = st.columns(6)

    def last_card(col, label, got, typed, opt, help_):
        if got:
            card(col, label, f"₹{got[0]:,.0f}", f"{opt} ₹{got[1]:,.2f} · {(got[0] / spot - 1) * 100:+.1f}%", help_)
        elif typed:
            card(col, label, f"₹{typed[0]:,.0f}", f"{opt}" + (f" ₹{typed[1]:,.2f}" if typed[1] == typed[1] else "")
                 + f" · {(typed[0] / spot - 1) * 100:+.1f}% · typed", help_)
        else:
            card(col, label, "—", "not found — type it below", help_)

    last_card(d[0], "Last put strike", lp, man.get("put"), "PE",
              "The lowest put strike that traded today for this month (the furthest out) — what 100% sells. From "
              "Kotak Neo's option chain; typed by you when Kotak has none.")
    last_card(d[1], "Last call strike", lc, man.get("call"), "CE",
              "The highest call strike that traded today for this month.")
    why = chain_tried.get(ckey)
    if ctab is None:
        m1, m2 = st.columns([4, 1.3])
        if prov is None:
            m1.caption("Kotak Neo is not connected (🔄 Daily sync box above) — so the last strikes can't be fetched. "
                       "Type them below from your broker.")
        else:
            pname = getattr(prov, "SOURCE", "Upstox")
            m1.caption(f"{pname} had no prices for {stock} {expiry:%b-%Y}" + (f" — {why.rstrip('. ')}" if why else "")
                       + ". Type the last strikes below, or try again"
                       + (" (🔄 Daily sync box above → **Check one stock** shows Kotak's full reply)."
                          if pname == "Kotak Neo" else "."))
            if m2.button(f"🔄 Fetch from {pname} again", key=f"chain_retry_{ckey}", width="stretch"):
                chain_tried.pop(ckey, None)
                st.rerun()
    if not (lp and lc):
        with st.expander("✏️ Type the last strikes from your broker" + (" (saved)" if man.get("put") or man.get("call")
                                                                          else ""),
                         expanded=not (man.get("put") or man.get("call"))):
            st.caption("For when Kotak Neo has no prices for this stock and month: the furthest put and call strikes "
                       "that traded, as your broker's option chain shows them. Used for the cards, the Last strike "
                       "columns and the 100% choice. Premiums are optional (blank = model estimate).")
            with st.form(f"last_form_{ckey}", border=False):
                f1, f2, f3, f4 = st.columns(4)
                mp, mc = man.get("put") or (None, None), man.get("call") or (None, None)
                k_put = f1.number_input("Last put strike", min_value=0.0, step=1.0, format="%.2f",
                                        value=mp[0], placeholder="e.g. 9,000")
                p_put = f2.number_input("Its premium (PE)", min_value=0.0, step=0.05, format="%.2f",
                                        value=mp[1] if mp[1] == mp[1] else None, placeholder="optional")
                k_call = f3.number_input("Last call strike", min_value=0.0, step=1.0, format="%.2f",
                                         value=mc[0], placeholder="e.g. 12,500")
                p_call = f4.number_input("Its premium (CE)", min_value=0.0, step=0.05, format="%.2f",
                                         value=mc[1] if mc[1] == mc[1] else None, placeholder="optional")
                s1, s2, _s3 = st.columns([1, 1, 4])
                if s1.form_submit_button("Save last strikes", type="primary"):
                    bad = [n for n, k_ in (("put", k_put), ("call", k_call)) if k_ and
                           ((n == "put" and k_ >= spot) or (n == "call" and k_ <= spot))]
                    if bad:
                        st.error("The last put must be below the price and the last call above it.")
                    else:
                        _last.save(stock, expiry, put=k_put, put_premium=p_put, call=k_call, call_premium=p_call)
                        st.session_state["investbook_flash"] = f"Last strikes saved for {stock} {expiry:%b-%Y}."
                        st.rerun()
                if (man.get("put") or man.get("call")) and s2.form_submit_button("Clear"):
                    _last.clear(stock, expiry)
                    st.rerun()
    more = []
    if sr.get("supports"):
        more.append("supports " + ", ".join(f"₹{g['level']:,.0f} ({g['touches']}×)" for g in sr["supports"][:4]))
    if sr.get("resistances"):
        more.append("resistances " + ", ".join(f"₹{g['level']:,.0f} ({g['touches']}×)" for g in sr["resistances"][:4]))
    ur, uf = usual.get("avg_rise", float("nan")), usual.get("avg_fall", float("nan"))
    st.caption((f"Usual range by {expiry:%d-%b} ({sessions} sessions): ₹{spot * (1 - uf):,.0f} – ₹{spot * (1 + ur):,.0f}"
                if ur == ur and uf == uf else "") + (" · Levels: " + "; ".join(more) if more else ""))

    # strategy
    scan_row = res[(res["stock"] == stock) & (res["strategy"] != "Skip")] if "strategy" in res.columns else pd.DataFrame()
    sugg = _b.suggested(scan_row.iloc[0]["strategy"] if not scan_row.empty else None, spot, dma200)
    skey = f"sb_strategy_{stock}"
    if st.session_state.get(skey) not in _b.STRATEGIES:
        st.session_state[skey] = sugg
    g1, g2 = st.columns([3, 1])
    strat = g1.selectbox("Strategy", _b.STRATEGIES, key=skey,
                         format_func=lambda x: x + ("  ·  suggested by the scan" if x == sugg and not scan_row.empty
                                                    else "  ·  suits the trend" if x == sugg else ""))
    lkey = f"sb_lot_{stock}"
    if st.session_state.get(lkey) is None:               # empty so far: fill it as soon as a lot size is known
        st.session_state[lkey] = int(lot0) if lot0 == lot0 else None
    g2.number_input("Lot quantity", min_value=1, step=1, key=lkey, on_change=_lot_typed, args=(stock, lkey),
                    placeholder="shares per lot",
                    help="Shares in one F&O lot — filled from Kotak Neo (or the synced NSE prices) and editable. "
                         "Profit, Stop Loss, Max Profit and Max Loss are worked out for this quantity.")
    lot_v = pd.to_numeric(st.session_state.get(lkey), errors="coerce")
    lot = float(lot_v) if pd.notna(lot_v) and lot_v > 0 else float("nan")
    src_now = _lots.get(stock)[1]
    st.caption(_b.MEANING[strat] + "  \n" + (
        f"Lot quantity {lot:,.0f} — " + ("typed by you" if src_now == _lots.YOU else lot_src or "saved") + "."
        if lot == lot else "Type the lot quantity (shares per lot) to see rupee amounts — Kotak Neo fills it when "
                           "connected."))
    if src_now == _lots.YOU:
        g2.button("↺ Use Kotak Neo's lot", key=f"sb_lot_reset_{stock}", on_click=_lot_reset, args=(stock, lkey))

    _apply_builder_edits()
    legs = _b.default_legs(strat, closes=closes, spot=spot, tau=tau, prob=prob, ivp=ivp, index=index, sr=sr,
                           usual=usual, chain=ctab, manual_last=man)
    hv = next((lg for lg in legs if lg["src"] == "model"), None)
    sig_model = None
    if hv is not None:
        from core.option_scan import implied_vol as _iv
        sig_model = _iv(spot, hv["strike"], tau, hv["premium"], hv["kind"])
    ctx = f"{stock}|{expiry.isoformat()}|{strat}"
    typed = st.session_state.get("sb_edits", {}).get(ctx, {})
    for i, lg in enumerate(legs):
        e = typed.get(i) or typed.get(str(i))
        if not e or lg["kind"] == "stock":
            continue
        if "strike" in e:
            lg["strike"] = float(e["strike"])
            p_, src = _b.leg_premium(lg["kind"], lg["strike"], chain=ctab, spot=spot, tau=tau,
                                     sigma=sig_model if sig_model and sig_model == sig_model else float("nan"))
            if p_ != p_:
                from core.option_scan import current_setup as _cs
                s_ = _cs(closes, lg["kind"], prob, sessions, index, ivp)
                sg = s_["hv"] / 100.0 * (1 + ivp) if s_ else float("nan")
                p_, src = _b.leg_premium(lg["kind"], lg["strike"], chain=None, spot=spot, tau=tau, sigma=sg)
            lg["premium"], lg["src"] = p_, src
            lg["src"] = ("your strike · " + src) if src else "your strike"
        if "premium" in e:
            lg["premium"], lg["src"] = float(e["premium"]), "you"
    ev = _b.evaluate(legs, spot=spot, tau=tau, decay=decay, stop=stop)

    def money(v):
        if v == float("inf"):
            return "No cap"
        if not (v == v):
            return ""
        return f"₹{v * lot:,.0f} / lot" if lot == lot else f"₹{v:,.2f} / share"

    credit = ev["credit"]
    covered = strat == "Covered Call"
    what = "the call" if covered else "the position"
    metrics = {
        "Profit": (f"{money(ev['profit_target'])} — " + (f"buy back {what} at ₹{ev['exit_profit_at']:,.2f}" if credit
                                                          else f"sell at ₹{ev['exit_profit_at']:,.2f}"))
        if ev["profit_target"] == ev["profit_target"] else "",
        "Stop Loss": (f"{money(ev['stop_loss'])} — " + (f"buy back {what} at ₹{ev['exit_stop_at']:,.2f} ({stop:g}× premium)"
                                                        if credit else f"sell if it falls to ₹{ev['exit_stop_at']:,.2f}"))
        if ev["stop_loss"] == ev["stop_loss"] else "",
        "Breakeven": " / ".join(f"₹{b_:,.2f}" for b_ in ev["breakevens"]),
        "Max Profit": money(ev["max_profit"]),
        "Max Loss": money(ev["max_loss"]),
        "Probability of Profit": (f"{ev['pop']:.1f}%" + (f" ⚠️ below your {MIN_POP:.0f}% rule" if ev["pop"] < MIN_POP else ""))
        if ev["pop"] == ev["pop"] else "",
    }
    rows, meta_rows = [], []
    for i, lg in enumerate(legs):
        base = {"Stock": stock, "Spot": round(spot, 2), "200 DMA Price": round(float(dma200), 2) if pd.notna(dma200) else None}
        if lg["kind"] == "stock":
            rows.append({**base, "Leg": "Own shares", "Strike": float("nan"), "Premium": float("nan"),
                         **{k: "" for k in metrics}, "Price from": f"bought at ₹{lg['entry']:,.2f} (today's price)"})
            meta_rows.append(None)
            continue
        rows.append({**base, "Leg": f"{lg['action']} {'PE' if lg['kind'] == 'put' else 'CE'}",
                     "Strike": lg["strike"], "Premium": lg["premium"],
                     **{k: "" for k in metrics}, "Price from": lg["src"] or "—"})
        meta_rows.append(i)
    if len(rows) == 1:
        rows[0].update(metrics)
    else:
        net = ev["net"]
        rows.append({"Stock": stock, "Spot": round(spot, 2),
                     "200 DMA Price": round(float(dma200), 2) if pd.notna(dma200) else None,
                     "Leg": "Net (strategy)" + (" — credit" if credit else " — debit"), "Strike": float("nan"),
                     "Premium": abs(net) if net == net else float("nan"), **metrics,
                     "Price from": ("you receive" if credit else "you pay") + " the net premium"})
        meta_rows.append(None)
    view = pd.DataFrame(rows, columns=SB_COLUMNS)
    for c_ in ("Spot", "200 DMA Price", "Strike", "Premium"):
        view[c_] = pd.to_numeric(view[c_], errors="coerce").astype(float)
    st.session_state["sb_meta"] = {"ctx": ctx, "rows": meta_rows}
    cfg = {
        "Spot": st.column_config.NumberColumn(format="localized"),
        "200 DMA Price": st.column_config.NumberColumn(format="localized"),
        "Leg": st.column_config.TextColumn(help="Sell / Buy, CE = call, PE = put. The Net row is the whole strategy."),
        "Strike": st.column_config.NumberColumn("Strike ✏️", format="localized", min_value=0.0,
                                                help="Type a strike to try another one; its premium follows (NSE "
                                                     "price when loaded, else the model). Clear it to go back."),
        "Premium": st.column_config.NumberColumn("Premium ✏️", format="localized", min_value=0.0,
                                                 help="Per share. Type the price your broker shows. On the Net row: "
                                                      "the net premium received (credit) or paid (debit)."),
        "Profit": st.column_config.TextColumn(
            width=300, help=f"Profit target: close at {int(decay * 100)}% of the premium kept (credit trades) or of the "
                            "max profit (debit trades) — the Book profit setting above."),
        "Stop Loss": st.column_config.TextColumn(
            width=340, help="Credit trades: buy back when the position costs Stop × the net premium. Debit trades: "
                            "sell after losing half of what you paid. A gap can cost more."),
        "Breakeven": st.column_config.TextColumn(help="Price(s) at expiry where the trade neither makes nor loses."),
        "Max Profit": st.column_config.TextColumn(help="Most it can make at expiry (per lot when the lot size is "
                                                       "known from the sync, else per share)."),
        "Max Loss": st.column_config.TextColumn(help="Most it can lose at expiry. No cap = naked option."),
        "Probability of Profit": st.column_config.TextColumn(
            help="Chance the trade is in profit at expiry, from the volatility its own premiums imply."),
        "Price from": st.column_config.TextColumn(help="NSE prices (synced or uploaded), model estimate, or what you "
                                                       "typed."),
    }
    col_editor("strategy_builder", view, hide_index=True, width="stretch", key=f"sb_legs_{state.version('sb_ver')}",
               column_config=cfg, disabled=[c_ for c_ in view.columns if c_ not in ("Strike", "Premium")])
    b1, b2 = st.columns([1, 3])
    if typed and b1.button("Reset strikes", key="sb_reset", help="Forget the strikes and premiums typed here."):
        st.session_state.get("sb_edits", {}).pop(ctx, None)
        state.bump("sb_ver")
        st.rerun()
    rr = (f" · Reward : risk 1 : {ev['max_loss'] / ev['max_profit']:,.1f}"
          if ev["max_profit"] == ev["max_profit"] and ev["max_loss"] == ev["max_loss"] and 0 < ev["max_profit"] < float("inf")
          and ev["max_loss"] < float("inf") else "")
    b2.caption((f"Amounts for one lot of {lot:,.0f} shares (premiums are per share)." if lot == lot else
                "Per share — type the lot quantity above for rupee amounts.")
               + rr + " Strikes follow the scan's rules: sold puts below support, sold calls above resistance, beyond "
               "the usual move by expiry. Not advice.")


def _option_scan_section(market: pd.DataFrame, stock_list, fno: set) -> None:
    """Probability-based option-selling scan, backtested on each F&O stock's own history. Strike and
    premium are editable; chance OTM, probability of profit and the stops follow the numbers typed."""
    import datetime as _dt

    from core import dma as _dma
    from core import expiry as _exp
    from core import chain_reader as cr
    from core import legs as _legs
    from core import levels as _lv
    from core.option_scan import (EDGE_HELP, STRATEGY_MEANING, best_hedge, bs_price, implied_vol, quote_metrics,
                                  risk_numbers, strategy_short)

    st.markdown("#### Option-selling scan — probability strikes, backtested on each stock")
    st.caption("For each F&O stock: the side comes from the trend (puts above a non-falling 200 DMA, calls below a "
               "falling one), the strike from a target chance of expiring worthless using the stock's 60-day "
               "volatility, and the rule is replayed on the stock's own 2-year history with your profit target and "
               "stop. **No rule wins 90–95% reliably once a stop is used** — the stop is hit on ordinary moves — so "
               "a trade is shown only when the rule made money on that stock, not just won often. **Load real NSE "
               "prices** (option-chain screenshots or CSV, below) and the strike, premium and everything after them "
               "come from the market; without them they are model estimates that will not match the market. You can "
               "also type a strike or premium. Not advice.")
    history = store.load_frame("_shared", "price_history")
    if history is None or history.empty:
        st.info("No price history yet — press **Fetch now** once (it is then kept up to date every evening).")
        return
    meta = state.get_meta()
    today = _today_ist()
    exps = _month_choices(today)
    c2, c1, c3, c4, c5 = st.columns([2, 1, 1, 1, 1])
    prob = c1.selectbox("Chance of expiring worthless", [0.75, 0.80, 0.85, 0.90, 0.95, 1.00], index=3, key="os_prob",
                        format_func=lambda v: f"{int(round(v * 100))}%",
                        help="Higher = further from the price and wins more often, but each win is small next to "
                             "the loss when it fails. A fairly priced 90% trade risks about ₹9 to make ₹1; 80% about "
                             "₹4; 75% about ₹3. **100%** sells the last strike that has a price today (the furthest "
                             "out; the model uses 99.9% without NSE prices) — no strike is truly certain and the "
                             "premium there is tiny. Trades with a probability of profit below "
                             f"{MIN_POP:.0f}% are never suggested.")
    opts_m = [e.isoformat() for e in exps]
    dflt = _default_months(today)[0].isoformat()
    if st.session_state.get("scan_month") not in opts_m:
        st.session_state["scan_month"] = dflt if dflt in opts_m else opts_m[0]
    picked = c2.selectbox("Month to deploy", opts_m, key="scan_month",
                          format_func=lambda v: _exp.label(_dt.date.fromisoformat(v), today),
                          help="The expiry month to sell in — every scan and strike on this page follows it. NSE "
                               "monthly options expire on the last Tuesday (the trading day before, if that is a "
                               "holiday). The current month is the default (after its expiry day, next month); a "
                               "later month pays more premium for the same distance.")
    expiry = _dt.date.fromisoformat(picked)
    months = [expiry]
    st.session_state["scan_months"] = [expiry.isoformat()]
    decay = c3.number_input("Book profit at (% decay)", 30, 90, int(meta.get("tb_target_decay", 50)), 5,
                            key="os_decay") / 100.0
    stop = c4.number_input("Stop at (× premium)", 1.5, 4.0, float(meta.get("tb_stop_multiple", 2.0)), 0.5,
                           key="os_stop", format="%.1f")
    ivp = c5.number_input("Implied vol above historical (%)", 0, 40, 10, 5, key="os_ivp",
                          help="Used for the model premiums and the past test. Option sellers are paid because "
                               "implied volatility usually sits above realised volatility; 0% prices options at "
                               "historical volatility (no edge by construction).") / 100.0
    f1, f2, f3 = st.columns([2, 1, 2])
    ath_drop = f1.number_input("Only stocks at least this far below their lifetime high (%)", 0, 80, 20, 5,
                               key="os_ath_drop", help="0 turns the filter off. Stocks near their lifetime high "
                                                       "are left out (shown under Skipped).")
    ath_idx = f2.checkbox("Apply to indices too", value=False, key="os_ath_idx",
                          help="Indices usually trade near their highs, so by default they are not filtered.")
    max_risk = f3.selectbox("Hide spreads that risk more than", [0, 10, 15, 20, 30], index=0, key="os_max_risk",
                            format_func=lambda v: "Show all" if not v else f"₹{v} to make ₹1",
                            help="Reward : risk at expiry (max profit ÷ max loss) for spreads. High-probability "
                                 "trades always risk a lot per ₹1 — fairly priced, a 90% trade risks about ₹9. "
                                 "Naked trades have no cap and are not affected (their stop limits the loss).")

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

    # lifetime-high filter
    athi = _ath_info(names, _dma.normalise_market(market), history)
    near_high = []
    if ath_drop > 0:
        for n in names:
            if n in indices and not ath_idx:
                continue
            ath, when, pct, src = athi[n]
            if pd.notna(pct) and pct < ath_drop:
                near_high.append({
                    "stock": n, "state": "", "edge": "Near lifetime high", "strategy": "Skip",
                    "why": (f"Only {max(pct, 0):.0f}% below its {'lifetime' if src == 'Lifetime' else src or 'lifetime'} "
                            f"high of ₹{ath:,.0f}" + (f" ({when:%b-%Y})" if pd.notna(when) else "")
                            + f" — the scan needs {ath_drop}% or more")})
    skip_names = {r["stock"] for r in near_high}
    scan_names = [n for n in names if n not in skip_names]

    stamp = str(pd.to_datetime(market["updated_at"], errors="coerce").max())
    parts = []
    with st.spinner("Backtesting the rule on each F&O stock…"):
        for e in months:
            if not scan_names:
                break
            part = _run_option_scan(stamp, history, market, tuple(scan_names), tuple(sorted(big)),
                                    tuple(sorted(indices)), float(prob), int(max(3, _exp.sessions_until(today, e))),
                                    float(decay), float(stop), float(ivp), e.isoformat(), today.isoformat())
            if not part.empty:
                parts.append(part.assign(expiry=e))
    res = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    if near_high:
        mk_state = _dma.normalise_market(market).set_index("stock")["state"]
        for r in near_high:
            r["state"] = mk_state.get(r["stock"], "")
        res = pd.concat([res, pd.DataFrame(near_high)], ignore_index=True)
    if res.empty:
        st.info("Nothing to scan yet.")
        return

    def _m(v, d=2):
        v = pd.to_numeric(v, errors="coerce")
        return inr(v, d) if pd.notna(v) else ""

    def _p(v, d=1):
        v = pd.to_numeric(v, errors="coerce")
        return f"{v:.{d}f}%" if pd.notna(v) else ""

    _price_sync_section(sorted(set(names)), sorted(set(_sync_months(today)) | {expiry}), stock_list)
    _chain_section(sorted(set(names)), sorted(set(exps) | set(months)), expiry, today, stock_list,
                   _dma.normalise_market(market))
    chains_all = _load_chains()
    chains_all = chains_all[chains_all["expiry"].isin(months)]
    _apply_quote_edits(today)
    quotes = _load_quotes()

    # pick a stock: type part of its name (optional) and / or choose it from the list
    s1, s2 = st.columns([1, 2])
    qn = s1.text_input("Search stock (optional)", key="scan_search", placeholder="e.g. REL",
                       help="Type part of a name to narrow the list and the table.").strip().upper()
    matches = [n for n in names if qn in n] if qn else list(names)
    stock_opts = ["All stocks"] + matches
    if qn and len(matches) == 1:
        st.session_state["scan_stock"] = matches[0]
    elif st.session_state.get("scan_stock") not in stock_opts:
        st.session_state["scan_stock"] = "All stocks"
    pick = s2.selectbox("Stock", stock_opts, key="scan_stock",
                        help="Choose a stock to see its support and resistance, its usual monthly range and a "
                             "strategy builder. All stocks = the scan table for every F&O stock.")
    if qn and not matches:
        st.warning(f"No F&O stock matches “{qn}”.")
    if pick != "All stocks":
        _strategy_builder(pick, expiry, history=history, market=_dma.normalise_market(market), chains=chains_all,
                          res=res, prob=float(prob), ivp=float(ivp), decay=float(decay), stop=float(stop),
                          index=pick in indices, today=today)
        chains_all = _load_chains()                      # the builder may have just fetched this stock's chain
        chains_all = chains_all[chains_all["expiry"].isin(months)]

    def _only(f: pd.DataFrame) -> pd.DataFrame:
        if f is None or f.empty or "stock" not in f.columns:
            return f
        if pick != "All stocks":
            return f[f["stock"] == pick]
        if qn:
            return f[f["stock"].astype(str).str.contains(qn, regex=False)]
        return f

    res = _only(res)
    if pick != "All stocks":
        st.markdown(f"##### Scan result for {pick}")
    trade = res[~res["strategy"].isin(["Skip"])].copy() if "strategy" in res.columns else pd.DataFrame()
    if not trade.empty:
        trade["_wait"] = trade["wait"].fillna(False).astype(bool) if "wait" in trade.columns else False
        # one block per stock (best past result first, stocks to wait for last), months in order inside it
        rank = (trade.assign(_k=trade["bt_expectancy_pct_prem"].where(~trade["_wait"], -1e9))
                .groupby("stock")["_k"].max().sort_values(ascending=False))
        trade["_rank"] = trade["stock"].map({k: i for i, k in enumerate(rank.index)})
        trade = trade.sort_values(["_rank", "expiry"]).reset_index(drop=True)
        rows, meta_rows, kept, hidden, below_floor, too_small = [], [], [], 0, 0, 0
        from core import last_strikes as _last
        from core import lots as _lots_mod

        saved_lots = _lots_mod.all_lots()

        def _money(v_share, lot_v, signed=False):
            if not (v_share == v_share):
                return ""
            sign = ("+" if v_share >= 0 else "−") if signed else ""
            if lot_v == lot_v:
                return f"{sign}₹{abs(v_share) * lot_v:,.0f} / lot"
            return f"{sign}₹{abs(v_share):,.2f} / share"

        for _i, r in trade.iterrows():
            side = r["side"]
            expiry = r["expiry"]
            chains = chains_all[chains_all["expiry"] == expiry]
            hit = quotes[(quotes["stock"] == r["stock"]) & (quotes["side"] == side) & (quotes["expiry"] == expiry)]
            q = hit.iloc[-1] if not hit.empty else None
            hv = float(r["hv"]) / 100.0
            tau = float(r["tau"])
            ch = chains[chains["stock"] == r["stock"]]
            ctab = ch[cr.CHAIN_COLUMNS] if not ch.empty else None
            spot = float(r["spot"])
            if ctab is not None and ch["spot"].notna().any():
                spot = float(ch["spot"].dropna().iloc[0])
            as_of = pd.to_datetime(ch["as_of"], errors="coerce").max() if ctab is not None else pd.NaT
            # strike: yours > the listed strike that meets the target on real prices > the model's
            auto_strike, strike_src = float(r["strike"]), "model"
            sr_r = _sr_of(r)
            u_frac = pd.to_numeric(r.get("usual_fall" if side == "put" else "usual_rise"), errors="coerce")
            if ctab is not None:
                pk = cr.pick_strike(ctab, side, spot, tau, float(r.get("prob_used", prob)))
                if pk:
                    # beyond the usual move by expiry and past a support / resistance, on listed strikes with prices
                    priced = [k for k in ctab["strike"] if cr.premium_at(ctab, k, side)[0] > 0]
                    u_px = spot * (1 - u_frac) if side == "put" else spot * (1 + u_frac)
                    k_pl, _note = _lv.place_strike(float(pk[0]), side, spot, sr_r,
                                                   float(u_px) if pd.notna(u_px) else float("nan"), strikes=priced)
                    auto_strike, strike_src = (float(k_pl) if k_pl == k_pl else float(pk[0])), "chain"
            man_last = _last.get(r["stock"], expiry)
            if strike_src == "model" and float(r.get("prob_used", prob)) >= 0.99995 and man_last.get(side):
                auto_strike, strike_src = man_last[side][0], "typed last"      # 100%: the last strike you typed
            if q is not None and pd.notna(q["strike"]):
                strike, strike_src = float(q["strike"]), "you"
            else:
                strike = auto_strike
            # premium: yours > NSE chain at that strike > model
            bid = ask = float("nan")
            if ctab is not None:
                cp, bid, ask = cr.premium_at(ctab, strike, side)
            else:
                cp = float("nan")
            if q is not None and pd.notna(q["premium"]):
                prem, prem_src = float(q["premium"]), "you"
            elif cp == cp and cp > 0:
                prem, prem_src = float(cp), "chain"
            elif strike_src == "typed last" and man_last[side][1] == man_last[side][1]:
                prem, prem_src = float(man_last[side][1]), "typed last"
            else:
                prem, prem_src = round(float(bs_price(spot, strike, tau, hv * (1 + ivp), side)), 2), "model"
            h_k = h_p = None
            if "spread" in str(r["strategy"]).lower():
                # insurance: the strike (real price when loaded) giving the best reward : risk
                sig0 = implied_vol(spot, strike, tau, prem, side)
                sig0 = sig0 if sig0 == sig0 else hv * (1 + ivp)
                h_k, h_p, _hs = best_hedge(spot=spot, strike=strike, premium=prem, tau=tau, kind=side, sigma=sig0,
                                           index=bool(r.get("index", False)), chain=ctab)
                if not (h_k == h_k and h_p == h_p):
                    h_k = h_p = None
            mx = quote_metrics(spot=spot, strike=strike, premium=prem, tau=tau, hv=hv, kind=side,
                               strategy=r["strategy"], index=bool(r.get("index", False)), stop=stop, decay=decay,
                               dma200=r.get("dma200"), hedge_strike=h_k, hedge_premium=h_p)
            when = pd.to_datetime(q["updated_at"], errors="coerce") if q is not None else pd.NaT
            if prem_src == "you":
                src_txt = "You" + (f" · {when:%d-%b}" if pd.notna(when) else "")
            elif prem_src == "chain":
                srcs = set(ch["source"].astype(str))
                via = next((f" via {b_}" for b_ in ("Kotak Neo", "Upstox") if b_ in srcs), "")
                src_txt = (f"NSE prices{via}" + (f" · {as_of:%d-%b %H:%M}" if pd.notna(as_of) else "")
                           + (" · your strike" if strike_src == "you" else ""))
            elif prem_src == "typed last":
                src_txt = "Last strike and premium you typed"
            elif strike_src == "typed last":
                src_txt = "Last strike you typed, model premium"
            elif strike_src == "you":
                src_txt = "Your strike, model premium" + (f" · {when:%d-%b}" if pd.notna(when) else "")
            elif ctab is not None:
                src_txt = "Model — strike not in the NSE prices loaded"
            else:
                src_txt = "Model estimate"
            ba_txt = (f"{bid:,.2f} / {ask:,.2f}" if bid == bid and ask == ask else "—")
            opt = "PE" if side == "put" else "CE"
            if pd.notna(mx["hedge_strike"]):
                hedge = f"{mx['hedge_strike']:,.0f} {opt} ≈ ₹{mx['hedge_premium']:,.2f}"
                maxloss = f"₹{mx['max_loss']:,.2f}"
            else:
                hedge = "—"
                maxloss = "No cap — use the stop"
            edge = r["edge"]
            if bool(r.get("wait", False)):
                edge = edge.replace("⏳ Wait", "⏳ Made money in past test, but wait")
            exit_txt = ((("below" if side == "put" else "above") + f" ₹{mx['spot_stop']:,.0f} "
                         f"({mx['stop_reason']})") if pd.notna(mx["spot_stop"]) else "")
            strikes_txt = _legs.text_for(_legs.kind_of(r["strategy"]), strike, prem, mx["hedge_strike"],
                                         mx["hedge_premium"], side)

            def last_txt(kind, _ct=ctab, _sp=spot, _man=man_last):
                ls = cr.last_strike(_ct, kind, _sp) if _ct is not None else None
                opt_ = "PE" if kind == "put" else "CE"
                if ls:
                    return f"{ls[0]:,.0f} {opt_} ₹{ls[1]:,.2f}"
                m_ = _man.get(kind)
                if m_:
                    return f"{m_[0]:,.0f} {opt_}" + (f" ₹{m_[1]:,.2f}" if m_[1] == m_[1] else "") + " (typed)"
                return "—"
            m_rise = pd.to_numeric(r.get("month_rise"), errors="coerce")
            m_fall = pd.to_numeric(r.get("month_fall"), errors="coerce")
            u_px = spot * (1 - u_frac) if side == "put" else spot * (1 + u_frac)
            _k, note = _lv.place_strike(strike, side, spot, sr_r, float("nan"), strikes=[strike])
            beyond_usual = pd.notna(u_px) and (strike <= u_px if side == "put" else strike >= u_px)
            mb, mn = _lv.months_beyond({"rises": r.get("month_rises") or [], "falls": r.get("month_falls") or []},
                                       spot, strike, side)
            lvl_word = "support" if side == "put" else "resistance"
            parts = []
            if note.get("guard") == note.get("guard"):
                parts.append(f"{'below' if side == 'put' else 'above'} {lvl_word} ₹{note['guard']:,.0f} "
                             f"({note['guard_touches']}×)")
            else:
                parts.append(f"no {lvl_word} between the price and the strike")
            if pd.notna(u_px):
                parts.append(("beyond" if beyond_usual else "inside")
                             + f" the usual {'fall' if side == 'put' else 'rise'} by {expiry:%d-%b} (₹{u_px:,.0f})")
            if mn:
                parts.append(f"{mb} of {mn} months {'fell' if side == 'put' else 'rose'} this far")
            good = note.get("guard") == note.get("guard") and beyond_usual
            strike_check = ("✅ " if good else "⚠️ ") + " · ".join(parts)
            sup, res_ = pd.to_numeric(r.get("support"), errors="coerce"), pd.to_numeric(r.get("resistance"), errors="coerce")
            sr_txt = " · ".join(x for x in (
                f"Support ₹{sup:,.0f} ({int(r.get('support_touches') or 0)}×)" if pd.notna(sup) else "",
                f"Resistance ₹{res_:,.0f} ({int(r.get('resistance_touches') or 0)}×)" if pd.notna(res_) else "") if x) or "—"
            lot = (pd.to_numeric(ch["lot"], errors="coerce").dropna().iloc[0]
                   if ctab is not None and "lot" in ch.columns and pd.to_numeric(ch["lot"], errors="coerce").notna().any()
                   else None)
            if lot is None:                                   # lot size saved from Kotak Neo or typed by you
                lot_saved = saved_lots.get(str(r["stock"]).upper(), {}).get("lot")
                lot = float(lot_saved) if lot_saved else None
            rk = risk_numbers(spot=spot, strike=strike, premium=prem, kind=side, tau=tau, hv=hv, pop=mx["pop"],
                              hedge_strike=mx["hedge_strike"] if pd.notna(mx["hedge_strike"]) else None,
                              hedge_premium=mx["hedge_premium"] if pd.notna(mx["hedge_premium"]) else None,
                              stop=stop, lot=lot)
            low_pop = pd.notna(mx["pop"]) and mx["pop"] < MIN_POP
            if low_pop and strike_src != "you":
                below_floor += 1
                continue
            if not (prem >= MIN_PREMIUM) and prem_src != "you" and strike_src != "you":
                too_small += 1                               # pushed so far out that nothing is left to sell
                continue
            if max_risk and rk["risk_per_rupee"] == rk["risk_per_rupee"] and rk["risk_per_rupee"] > max_risk:
                hidden += 1
                continue
            kept.append(_i)
            if low_pop:
                risk_txt = f"⚠️ Probability of profit below {MIN_POP:.0f}% — your strike is too close"
            elif rk["risk_per_rupee"] == rk["risk_per_rupee"] and rk["fair"] == rk["fair"]:
                risk_txt = (("⚠️ Insurance costs too much — " if rk["overpriced"] else "✅ About fair — ")
                            + f"fair for a {_p(mx['pop'], 0)} chance is 1 : {1 / rk['fair']:,.1f}")
            else:
                risk_txt = "Naked — one bad move can cost many wins; keep to the stop"
            rows.append({          # default order (the ⚙ Columns button can change it per login)
                "Stock": r["stock"], "Spot": _m(spot), "Strategy": r["strategy"],
                "Strikes": strikes_txt, "Strike": strike, "Premium": prem, "Bid / Ask": ba_txt,
                "Last put strike": last_txt("put"), "Last call strike": last_txt("call"),
                "Probability of profit": _p(mx["pop"]), "Chance OTM": _p(mx["chance_otm"]),
                "Max loss / share": maxloss,
                "Insurance (buy)": hedge, "Breakeven": _m(mx["breakeven"]),
                "Monthly max % rise": (f"+{m_rise * 100:.1f}% → ₹{spot * (1 + m_rise):,.0f}" if pd.notna(m_rise) else "—"),
                "Monthly max % fall": (f"−{m_fall * 100:.1f}% → ₹{spot * (1 - m_fall):,.0f}" if pd.notna(m_fall) else "—"),
                "Support / Resistance": sr_txt, "Strike check": strike_check,
                "Reward : Risk": (f"1 : {rk['risk_per_rupee']:,.1f}" if rk["risk_per_rupee"] == rk["risk_per_rupee"]
                                  else "No cap — the stop limits the loss"),
                "Risk check": risk_txt,
                "Max profit": _money(rk["max_profit"], rk["lot"]),
                "Max loss": _money(rk["max_loss"], rk["lot"]) if rk["max_loss"] == rk["max_loss"] else "No cap",
                "Loss if stopped": _money(rk["stop_loss"], rk["lot"]),
                "Expected P&L": _money(rk["ev"], rk["lot"], signed=True),
                "Lot": f"{rk['lot']:,.0f}" if rk["lot"] == rk["lot"] else "—",
                "Exit on a close": exit_txt,
                "Buy back at": f"₹{mx['premium_stop']:,.2f} ({stop:g}× premium)" if pd.notna(mx["premium_stop"]) else "",
                "Book profit at": _m(mx["target"]), "Trend": r["state"],
                "Premium vs stock's moves": mx["premium_check"] or "—",
                "What it means": strategy_short(r["strategy"]), "Edge": edge,
                "Sell": "Put" if side == "put" else "Call", "Numbers from": src_txt,
            })
            meta_rows.append({"stock": r["stock"], "side": side, "expiry": expiry.isoformat(), "strike": strike,
                              "premium": prem, "src": "you" if prem_src == "you" else "model",
                              "model_strike": auto_strike})
        trade = trade.loc[kept].reset_index(drop=True)
        if below_floor:
            st.caption(f"{below_floor} trade(s) left out: probability of profit below {MIN_POP:.0f}% at the real "
                       "prices.")
        if too_small:
            st.caption(f"{too_small} trade(s) left out: beyond the support / resistance and the usual monthly move "
                       f"the premium is under ₹{MIN_PREMIUM:.2f} — nothing worth selling.")
        if hidden:
            st.caption(f"{hidden} spread(s) hidden: they risk more than ₹{max_risk} to make ₹1 (change **Hide "
                       "spreads that risk more than** to see them, or pick a lower chance of expiring worthless).")
        if not rows:
            st.info("Every trade is hidden by the risk filter.")
            return
        view = pd.DataFrame(rows)
        st.session_state["os_quote_rows"] = meta_rows
        cfg = {
            "Strike": st.column_config.NumberColumn(
                "Strike ✏️", format="localized", min_value=0.0,
                help="With NSE prices loaded: the listed strike nearest the price whose own premium gives at least "
                     "the chosen chance of expiring worthless. Without: the model's strike, rounded to a typical NSE "
                     "strike gap. Type a strike to override."),
            "Strikes": st.column_config.TextColumn(
                "Strikes", width=420,
                help="Every leg of the strategy with its strike and premium: what to sell and, for a spread, what to "
                     "buy as insurance (net = premium kept per share)."),
            "Premium": st.column_config.NumberColumn(
                "Premium ✏️", format="localized", min_value=0.0,
                help="Per share. From the NSE prices you loaded (last traded price, or the middle of bid and ask when "
                     "it has not traded); a model estimate when none are loaded. Type a number to override. Clear "
                     "both Strike and Premium to go back to the automatic numbers."),
            "Last put strike": st.column_config.TextColumn(
                help="The lowest put strike with a price today in the loaded NSE prices (the furthest out), with its "
                     "premium. — = no NSE prices loaded for this stock and month."),
            "Last call strike": st.column_config.TextColumn(
                help="The highest call strike with a price today in the loaded NSE prices, with its premium."),
            "Bid / Ask": st.column_config.TextColumn(
                help="Best buy and sell quotes for this strike in the NSE prices you loaded. A seller usually gets "
                     "close to the bid."),
            "Numbers from": st.column_config.TextColumn(help="Model estimate, or the numbers you typed (and when)."),
            "Edge": st.column_config.TextColumn(help=EDGE_HELP),
            "Probability of profit": st.column_config.TextColumn(
                help="Chance the trade is in profit at expiry: the price must stay above the breakeven "
                     "(strike − premium) for a put, below it (strike + premium) for a call. Worked out from the "
                     "volatility your premium implies. For the sold option alone; with insurance it is a little "
                     "lower. Exiting early on the stop turns some of these into small losses."),
            "Chance OTM": st.column_config.TextColumn(
                help="Chance the option expires worthless (price stays beyond the strike), worked out from the "
                     "strike and premium."),
            "Premium vs stock's moves": st.column_config.TextColumn(
                help="Volatility your premium implies vs how much the stock has actually moved (60 days). Rich = "
                     "you are paid more than the stock's usual moves justify (good for sellers); Thin = less."),
            "What it means": st.column_config.TextColumn(width=640),
            "Insurance (buy)": st.column_config.TextColumn(
                help="For spreads: the option to buy so the loss is capped — the strike (out to about 5% away) that "
                     "gives the best reward : risk while keeping at least a quarter of the premium. Real price "
                     "when NSE prices are loaded, else priced at the sold option's volatility."),
            "Monthly max % rise": st.column_config.TextColumn(
                help="On average, how far the stock rose above the previous month's close at its highest point in a "
                     "month (last 2 years of complete months), and the price that would be from today's."),
            "Monthly max % fall": st.column_config.TextColumn(
                help="On average, how far the stock fell below the previous month's close at its lowest point in a "
                     "month, and the price that would be from today's."),
            "Support / Resistance": st.column_config.TextColumn(
                help="Nearest support below and resistance above the price: swing lows/highs of the last year merged "
                     "when within 1.5%; (3×) = formed by 3 swings — more is stronger. Puts are sold below support, "
                     "calls above resistance."),
            "Strike check": st.column_config.TextColumn(
                width=460,
                help="✅ when a support (puts) / resistance (calls) stands between the price and the strike AND the "
                     "strike is beyond the stock's usual move by expiry; also how many past months moved that far "
                     "(intraday)."),
            "Reward : Risk": st.column_config.TextColumn(
                help="Max profit : max loss if held to expiry. 1 : 11 = you risk ₹11 to make ₹1, so one full loss "
                     "wipes out about 11 wins. High-probability trades always look like this — the question is "
                     "whether it is fair (see Risk check)."),
            "Risk check": st.column_config.TextColumn(
                help="Compares the reward : risk with what a fairly priced trade with the same probability of profit "
                     "offers ((1 − p) ÷ p). ⚠️ means the insurance leg is expensive for what it protects — try "
                     "another insurance strike or skip."),
            "Max profit": st.column_config.TextColumn(help="Net premium kept, per lot when the lot size is known "
                                                           "(from the Kotak Neo / Upstox sync), else per share."),
            "Max loss": st.column_config.TextColumn(help="Spreads: (gap between the strikes − net premium), per lot "
                                                         "or per share. Naked: no cap."),
            "Loss if stopped": st.column_config.TextColumn(
                help="Roughly what you lose if you buy back at the stop (Stop × premium): (stop − 1) × premium. "
                     "A gap past the stop can cost more."),
            "Expected P&L": st.column_config.TextColumn(
                help="Average result if held to expiry, using the stock's own 60-day volatility for the odds (not "
                     "the market's). Positive when the premium is rich for how the stock really moves. A model "
                     "estimate, not a promise."),
            "Lot": st.column_config.TextColumn(help="Lot size from the synced NSE prices (— when not known)."),
            "Max loss / share": st.column_config.TextColumn(
                help="Spreads: gap between the two strikes minus the net premium kept. Naked options have no cap."),
        }
        col_editor("option_scan_v2", view, legacy_id="option_scan", hide_index=True, width="stretch", key=f"os_quotes_{state.version('os_quotes_ver')}",
                       height=(min(len(view), 20) + 1) * 35 + 3, column_config=cfg,
                       disabled=[c for c in view.columns if c not in ("Strike", "Premium")])
        b1, b2 = st.columns([1, 3])
        if b1.button("Reset to model numbers", key="os_quotes_reset",
                     help="Forget the strikes and premiums typed for the months shown."):
            q = _load_quotes()
            _save_quotes(q[~q["expiry"].isin(months)], today)
            state.bump("os_quotes_ver")
            st.rerun()
        b2.caption("Per share. Edit **Strike ✏️** and **Premium ✏️** with the real numbers from your broker — they "
                   "are saved for this month. **Edge**: ✅ made money in the 2-year test of this rule on this stock; "
                   "🟡 made money but won less often than the target; ⏳ wait — results fall before expiry. "
                   "**Exit on a close**: the 200 DMA or your strike, whichever comes first; also close or roll if a "
                   "new strike is listed beyond yours. Naked puts only on large caps at prices you would happily "
                   "buy at (your rules).")
        with st.expander("What the strategies and columns mean"):
            st.markdown(
                "\n".join(f"- **{k}** — {v}" for k, v in STRATEGY_MEANING.items())
                + "\n- **Edge** — " + EDGE_HELP
                + "\n- **Probability of profit** — the chance the trade is in profit at expiry: the price has to "
                  "stay above the breakeven (strike − premium) for a put, or below it (strike + premium) for a "
                  "call. **Chance OTM** is the chance it expires worthless (price beyond the strike). Both come "
                  "from the volatility your premium implies, so type the real premium for real numbers."
                + "\n- **Premium vs stock's moves** — *Rich*: the premium pays for bigger moves than the stock "
                  "usually makes (good for a seller); *Thin*: it pays for less."
                + "\n- **Insurance (buy)** and **Max loss / share** — for spreads: the option to buy so the loss is "
                  "capped, and the most you can lose per share (gap between the strikes − net premium kept)."
                + "\n- **Reward : Risk** — max profit : max loss at expiry. A high probability of profit always "
                  "comes with a poor ratio: fairly priced, a 90% trade risks about ₹9 to make ₹1, an 80% trade "
                  "about ₹4, a 75% trade about ₹3 (nothing below 75% is suggested). **Risk check** flags trades worse than fair (usually an "
                  "expensive insurance leg). **Loss if stopped** is what the stop is meant to hold you to; "
                  "**Expected P&L** is the average result held to expiry with the stock's own volatility.")
        with st.expander(f"Past results and exit rules for each trade ({len(view)})"):
            det = pd.DataFrame({
                "Stock": trade["stock"].values, "Sell": view["Sell"].values,
                "Past trades": trade["bt_trades"].map(lambda v: f"{int(v)}").values,
                "Won with the stop": trade["bt_win_rate"].map(lambda v: _p(v, 0)).values,
                "Won if held to expiry": trade["bt_expiry_win_rate"].map(lambda v: _p(v, 0)).values,
                "Avg win / share": trade["bt_avg_win"].map(_m).values,
                "Avg loss / share": trade["bt_avg_loss"].abs().map(_m).values,
                "Avg result / trade": trade["bt_expectancy"].map(_m).values,
                "% of premium kept": trade["bt_expectancy_pct_prem"].map(lambda v: _p(v, 0)).values,
                "Exit on a close": view["Exit on a close"].values,
                "Exit if option reaches": view["Buy back at"].values,
                "Results": [(f"{pd.Timestamp(x):%d-%b} — inside this expiry, sell after them"
                             if w else (f"{pd.Timestamp(x):%d-%b}" if pd.notna(pd.to_datetime(x, errors='coerce'))
                                        else ""))
                            for x, w in zip(_dma.normalise_market(market).set_index("stock")
                                            .reindex(trade["stock"])["next_results"].values,
                                            trade["_wait"].values)],
            })
            plain_table(det, key="tbl_option_scan_details", full_height=len(det) <= 25)
            st.caption("From replaying the rule on the stock's last 2 years with model premiums (per share). "
                       "**Avg result / trade** = what the rule made on average per trade after losses — the number "
                       "that has to be positive. **% of premium kept** = that average as a share of the premium. "
                       "Also exit if a new strike is listed beyond yours.")
    elif pick != "All stocks" or qn:
        st.info("The scan suggests no trade here for this month (see *Skipped* below) — you can still build one above."
                if pick != "All stocks" else f"No scan result matches “{qn}”.")
    else:
        st.info("No F&O stock passes right now — every candidate either lacks a clear trend, sits near its lifetime "
                "high or lost money on its own history with these settings. That is the scan doing its job.")
    skipped = res[res["strategy"] == "Skip"] if "strategy" in res.columns else res
    if not skipped.empty:
        with st.expander(f"Skipped F&O stocks ({skipped['stock'].nunique()}) and why", expanded=pick != "All stocks"):
            sv = pd.DataFrame({"Stock": skipped["stock"].values, "Trend": skipped["state"].fillna("").values,
                               "Why": skipped["why"].values, "Edge": skipped["edge"].fillna("").values})
            plain_table(sv, key="tbl_option_scan_skipped", full_height=len(sv) <= 25)


def _index_names(names, stock_list) -> set:
    sl_idx = set()
    if stock_list is not None and not stock_list.empty and "sector" in stock_list.columns:
        sl_idx = {str(x).strip().upper() for x in stock_list.loc[
            stock_list["sector"].astype(str).str.upper().str.contains("INDEX"), "stock"]}
    return {n for n in names if n in INDEX_NAMES or n in sl_idx}


def _strike_columns(rows: list[tuple[str, str]], months: list, today, history: pd.DataFrame, indices: set) -> dict:
    """{(stock, month): 'Sell … + Buy …'} for each (stock, strategy), with NSE prices where loaded."""
    from core import dma as _dma
    from core import legs as _legs
    from core.chain_reader import CHAIN_COLUMNS

    prob = float(st.session_state.get("os_prob", 0.90))
    ivp = float(st.session_state.get("os_ivp", 10)) / 100.0
    chains = _load_chains()
    out = {}
    for stock, strategy in rows:
        if not _legs.kind_of(strategy):
            continue
        closes = _dma.closes_for(history, stock) if history is not None and not history.empty else None
        for m in months:
            ch = chains[(chains["stock"] == stock) & (chains["expiry"] == m)]
            spot = float(ch["spot"].dropna().iloc[0]) if not ch.empty and ch["spot"].notna().any() else None
            p = prob if not is_far_otm(strategy) else max(prob, 0.95)
            res = _legs.plan(strategy, closes=closes, expiry=m, today=today, prob=p, ivp=ivp, index=stock in indices,
                             chain=ch[CHAIN_COLUMNS] if not ch.empty else None, spot=spot)
            if res["text"]:
                out[(stock, m)] = res["text"] + ("" if res["source"] == "NSE prices" else " · model")
    return out


VAL_FRAME = "valuations"


def _valuation_section(market: pd.DataFrame, stock_list, held: pd.DataFrame, fno: set) -> None:
    """Stocks below / above their historical P/E, with industry P/E, from the person's Screener.in export."""

    from core import dma as _dma
    from core import screener_import as si

    st.markdown("#### Valuation — P/E against the stock's own history and its industry (Screener.in)")
    today = _today_ist()
    vals = store.load_frame("_shared", VAL_FRAME)
    with st.expander("📄 Upload a Screener.in screen export (CSV)", expanded=vals is None or vals.empty):
        st.caption(
            "On screener.in, run a screen that includes your stocks (for example *Market Capitalization > 1000*), "
            "click **Edit columns** and add **Industry PE** and **Historical PE 5Years** (or 3 / 7 / 10 years), "
            "then **Export** and upload the CSV here. Screener.in has no API and its terms are for personal use, so "
            "the app never fetches from it — this file stays on your server. Uploading replaces the previous file.")
        ver = state.version("val_upload_ver")
        up = st.file_uploader("Screener.in export (CSV or Excel)", type=["csv", "xlsx"], key=f"val_file_{ver}")
        if up is not None:
            try:
                tbl, notes = si.read(up.getvalue(), up.name)
            except si.ScreenerImportError as exc:
                st.error(str(exc))
            else:
                names = set(_dma.normalise_market(market)["stock"]) | (set(held["stock"]) if not held.empty else set())
                tbl.insert(0, "stock", si.match_stocks(tbl, stock_list, names).values)
                hit = int(tbl["stock"].isin(names).sum())
                st.caption(f"Read **{len(tbl)} companies**; {hit} match stocks you track." + (" " + " ".join(notes)
                                                                                          if notes else ""))
                if st.button("Save this valuation data", type="primary", key=f"val_save_{ver}"):
                    tbl["uploaded_at"] = pd.Timestamp.now()
                    store.save_frame("_shared", VAL_FRAME, tbl.reset_index(drop=True))
                    st.session_state["investbook_flash"] = f"Saved Screener.in valuations for {len(tbl)} companies."
                    state.bump("val_upload_ver")
                    st.rerun()
    if vals is None or vals.empty:
        st.caption("No valuation data yet.")
        return
    vals = vals.copy()
    for c in si.VAL_COLUMNS:
        if c not in vals.columns:
            vals[c] = pd.NA
    for c in ("pe", "ind_pe", "hist_pe_3", "hist_pe_5", "hist_pe_7", "hist_pe_10", "median_pe", "cmp"):
        vals[c] = pd.to_numeric(vals[c], errors="coerce")
    have = [c for c in ("hist_pe_5", "hist_pe_3", "hist_pe_10", "hist_pe_7", "median_pe") if vals[c].notna().any()]
    up_at = pd.to_datetime(vals["uploaded_at"], errors="coerce").max() if "uploaded_at" in vals.columns else pd.NaT
    c1, c2 = st.columns([1, 2])
    if not have:
        st.warning("The saved export has no historical P/E column — add **Historical PE 5Years** in Screener's Edit "
                   "columns and upload again.")
        return
    basis = c1.selectbox("Compare P/E with", have, key="val_basis",
                         format_func=lambda c: f"{si.HIST_LABELS[c]} historical P/E")
    mk = _dma.normalise_market(market)
    tracked = set(mk["stock"]) | (set(held["stock"]) if not held.empty else set())
    only = c2.toggle("Only stocks I track", value=True, key="val_only_tracked",
                     help="Holdings, the Stocks Management list and F&O stocks.")
    if only:
        vals = vals[vals["stock"].isin(tracked)]
    vals = vals[vals["pe"].notna() & (vals["pe"] > 0) & vals[basis].notna() & (vals[basis] > 0)]
    if vals.empty:
        st.caption("No tracked stock in the export has a positive P/E and a historical P/E.")
        return
    mki = mk.set_index("stock")
    big = _dma.large_caps(stock_list)
    held_names = set(held["stock"]) if not held.empty else set()
    indices = _index_names(set(vals["stock"]), stock_list)
    months = _scan_months(today)
    rows = []
    for _, r in vals.iterrows():
        stock = r["stock"]
        m = mki.loc[stock] if stock in mki.index else None
        state_txt = str(m["state"]) if m is not None and pd.notna(m["state"]) else ""
        below = bool(m["below"]) if m is not None and pd.notna(m["below"]) else False
        falling = str(m["dma_trend"] if m is not None else "").lower().startswith("fall")
        view = si.view_of(r["pe"], r[basis], r["ind_pe"])
        strat, why = si.strategy_for(view, fno=stock in fno, state=state_txt, below=below, falling=falling,
                                     held=stock in held_names, large_cap=stock in big, index=stock in indices)
        rows.append({"stock": stock, "industry": r["industry"], "pe": r["pe"], "hist": r[basis], "ind": r["ind_pe"],
                     "view": view, "trend": state_txt, "strategy": strat, "why": why,
                     "held": stock in held_names})
    data = pd.DataFrame(rows)
    history = store.load_frame("_shared", "price_history")
    strikes = _strike_columns(list(zip(data["stock"], data["strategy"])), months, today, history, indices)

    def _view(f: pd.DataFrame) -> pd.DataFrame:
        out = pd.DataFrame({
            "Stock": f["stock"].values, "Industry": f["industry"].fillna("").values,
            "P/E": f["pe"].map(lambda v: f"{v:,.1f}").values,
            f"{si.HIST_LABELS[basis]} P/E": f["hist"].map(lambda v: f"{v:,.1f}").values,
            "vs history": ((f["pe"] / f["hist"] - 1) * 100).map(lambda v: f"{v:+.0f}%").values,
            "Industry P/E": f["ind"].map(lambda v: f"{v:,.1f}" if pd.notna(v) else "—").values,
            "vs industry": [f"{(a / b - 1) * 100:+.0f}%" if pd.notna(b) and b > 0 else "—"
                            for a, b in zip(f["pe"], f["ind"])],
            "Valuation": f["view"].values, "200 DMA trend": f["trend"].values,
            "Strategy": f["strategy"].values,
        })
        for mth in months:
            out["Strikes"] = [strikes.get((x, mth), "") for x in f["stock"]]
        out["Why"] = f["why"].values
        out["Held"] = f["held"].map(lambda v: "Yes" if v else "").values
        return out

    lo = data[data["pe"] < data["hist"]].assign(_g=lambda f: f["pe"] / f["hist"]).sort_values("_g")
    hi = data[data["pe"] >= data["hist"]].assign(_g=lambda f: f["pe"] / f["hist"]).sort_values("_g", ascending=False)
    st.caption("P/E from your Screener.in export" + (f" (uploaded {up_at:%d-%b-%Y})" if pd.notna(up_at) else "")
               + f", compared with its {si.HIST_LABELS[basis].lower()} historical P/E (Screener's average P/E over "
               "that period) and the industry P/E. The strategy combines valuation with the 200 DMA trend: puts only "
               "where the stock is cheap and the trend is not against you, call spreads only where it is expensive "
               "and the trend has turned. Strikes for each expiry month use NSE prices where loaded, else model "
               "estimates. A low P/E can also mean falling earnings — check the business. Not advice.")
    st.markdown(f"🟢 **Below their {si.HIST_LABELS[basis].lower()} historical P/E** · {len(lo)} stock(s)")
    if lo.empty:
        st.caption("None.")
    else:
        plain_table(_view(lo), key="tbl_val_below", full_height=len(lo) <= 25)
    st.markdown(f"🔴 **At or above their {si.HIST_LABELS[basis].lower()} historical P/E** · {len(hi)} stock(s)")
    if hi.empty:
        st.caption("None.")
    else:
        plain_table(_view(hi), key="tbl_val_above", full_height=len(hi) <= 25)


def _candle_sections(held: pd.DataFrame, market: pd.DataFrame, stock_list) -> None:
    """Candle streaks and previous-day high/low breaks, counted from the stored daily prices."""
    from core import dma as _dma

    history = store.load_frame("_shared", "price_history")
    st.markdown("#### Candle streaks — 7 or more in a row")
    if history is None or history.empty:
        st.caption("No daily prices yet — press **Fetch now**.")
        return
    big = _dma.large_caps(stock_list)
    held_names = set(held["stock"]) if not held.empty else set()
    c1, c2 = st.columns([2, 1])
    scope = c1.radio("Stocks to scan", ["All stocks tracked", "All your holdings", "Large caps in your portfolio"],
                     horizontal=True, key="candle_scope",
                     help="Tracked = your holdings, the Stocks Management list and F&O stocks — everything the "
                          "evening fetch covers.")
    min_run = c2.number_input("At least (in a row)", min_value=3, max_value=30, value=7, step=1, key="candle_min")
    data = _dma.streaks_from_history(history)
    if scope == "All your holdings":
        data = data[data["stock"].isin(held_names)]
    elif scope == "Large caps in your portfolio":
        data = data[data["stock"].isin(held_names & set(big))]
    if data.empty:
        st.caption("No stocks in this group have daily prices yet." if scope == "All stocks tracked" else
                   ("No holdings with daily prices." if scope == "All your holdings" else
                    "None of your holdings is marked **Large cap** in Stocks Management (Marketcap column)."))
        return
    qty = held.set_index("stock")["qty"] if not held.empty else pd.Series(dtype=float)
    dma = _dma.normalise_market(market).set_index("stock")["dma200"]
    asof = pd.to_datetime(data["last_date"], errors="coerce").max()

    def _money(v):
        v = pd.to_numeric(v, errors="coerce")
        return inr(v, 2) if pd.notna(v) else ""

    def _streak_view(f: pd.DataFrame, a: str, b: str, mv: str) -> pd.DataFrame:
        return pd.DataFrame({
            "Stock": f["stock"].values,
            "Candle colour in a row": f[a].map(lambda v: f"{int(v)}").values,
            "Closes vs previous in a row": f[b].map(lambda v: f"{int(v)}").values,
            "Move over the run": f[mv].map(lambda v: f"{v:+.2f}%" if pd.notna(v) else "").values,
            "Last close": f["last_close"].map(_money).values,
            "200 DMA": f["stock"].map(lambda x: _money(dma.get(x))).values,
            "Held": f["stock"].map(lambda x: f"{qty[x]:,.0f}" if x in qty.index else "—").values,
        })

    st.caption("Two ways of counting, both from the latest session" + (f" ({asof:%d-%b-%y})" if pd.notna(asof) else "")
               + ": **Candle colour** — each candle closed below its own open (red) or above it (green); **Closes vs "
               "previous** — each close was below (red) or above (green) the day before, as most apps colour a day. "
               "A gap-down day that closes above its open is green by colour but red by close, so the two can differ; "
               f"a stock is listed when either count reaches {min_run}. Long runs are rare and often stretched — a red "
               "run into support can set up a pullback entry; a green run is no place to chase.")
    red = data[data[["red", "down"]].max(axis=1) >= min_run].assign(_n=lambda f: f[["red", "down"]].max(axis=1))
    green = data[data[["green", "up"]].max(axis=1) >= min_run].assign(_n=lambda f: f[["green", "up"]].max(axis=1))
    k1, k2 = st.columns(2)
    with k1:
        st.markdown(f"🔴 **{min_run}+ red in a row** · {len(red)} stock(s)")
        if red.empty:
            st.caption("None right now.")
        else:
            plain_table(_streak_view(red.sort_values("_n", ascending=False), "red", "down", "red_move"),
                        key="tbl_red_streak", full_height=len(red) <= 25)
    with k2:
        st.markdown(f"🟢 **{min_run}+ green in a row** · {len(green)} stock(s)")
        if green.empty:
            st.caption("None right now.")
        else:
            plain_table(_streak_view(green.sort_values("_n", ascending=False), "green", "up", "green_move"),
                        key="tbl_green_streak", full_height=len(green) <= 25)

    st.markdown("#### Breaking the previous day's low or high")
    min_days = st.number_input("Show stocks breaking for at least (days in a row)", min_value=1, max_value=20,
                               value=2, step=1, key="scan_break_min")
    brk = []
    for _, r in data.iterrows():
        held_txt = f"{qty[r['stock']]:,.0f}" if r["stock"] in qty.index else "—"
        if r["low_breaks"] >= min_days:
            brk.append({"Stock": r["stock"], "Breaking": "🔻 Daily low (lower lows)", "Days in a row": int(r["low_breaks"]),
                        "Today": _money(r["day_low"]), "Previous day": _money(r["prev_low"]),
                        "Last close": _money(r["last_close"]), "Held": held_txt})
        if r["high_breaks"] >= min_days:
            brk.append({"Stock": r["stock"], "Breaking": "🔺 Daily high (higher highs)",
                        "Days in a row": int(r["high_breaks"]), "Today": _money(r["day_high"]),
                        "Previous day": _money(r["prev_high"]), "Last close": _money(r["last_close"]),
                        "Held": held_txt})
    if not brk:
        st.caption(f"No stock in this group has broken its previous day's low or high {min_days}+ days in a row.")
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
    _valuation_section(market, stock_list, held, fno)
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
    # strategy and strikes for each F&O stock above its 200 DMA, for every expiry month shown
    today = _today_ist()
    months = _scan_months(today)
    big = _dma.large_caps(stock_list)
    indices = _index_names(set(above["stock"]) if not above.empty else set(), stock_list)

    def _put_strategy(stock, state_):
        if stock not in fno:
            return "Not in F&O — no options"
        if state_ in (_dma.STATE_BELOW, _dma.STATE_BELOW_FALLING, _dma.STATE_FIRST_CLOSE):
            return "Wait"
        if stock in indices:
            base = NAKED_PUT
        elif stock in big:
            base = PUT_OR_SPREAD
        else:
            base = BULL_PUT
        return (base + " (far OTM)") if state_ == _dma.STATE_HIGH else base

    strat_map = {r["stock"]: _put_strategy(r["stock"], r["state"]) for _, r in above.iterrows()} if not above.empty else {}
    put_strikes = _strike_columns(list(strat_map.items()), months, today, store.load_frame("_shared", "price_history"),
                                  indices)

    def _with_strikes(view: pd.DataFrame, f: pd.DataFrame) -> pd.DataFrame:
        view = view.copy()
        pos = list(view.columns).index("Put-ready") + 1
        view.insert(pos, "Strategy", [strat_map.get(x, "") for x in f["stock"]])
        for i, mth in enumerate(months):
            view.insert(pos + 1 + i, "Strikes", [put_strikes.get((x, mth), "") for x in f["stock"]])
        return view

    best = above[above["state"] == _dma.STATE_BEST].sort_values("pct_below_high", ascending=False)
    good = above[above["state"] == _dma.STATE_RECLAIM].sort_values("days_above")
    rest = above[~above["state"].isin([_dma.STATE_BEST, _dma.STATE_RECLAIM])]

    st.markdown("🟢 **Best — above a rising 200 DMA, pulled back 5–12% to support** · "
                "dip to the 50 DMA or a prior breakout level; trend still with you, richer premium, strike below a "
                "real floor")
    if best.empty:
        st.caption("No stock is in this state right now.")
    else:
        plain_table(_with_strikes(_scan_view(best), best), key="tbl_dma_best", full_height=len(best) <= 25)
    st.markdown("🔵 **Good — just back above the 200 DMA after building a base** · two closes back above it, "
                "floor already tested; an early, confirmed trend")
    if good.empty:
        st.caption("No stock is in this state right now.")
    else:
        plain_table(_with_strikes(_scan_view(good), good), key="tbl_dma_reclaim", full_height=len(good) <= 25)
    if not rest.empty:
        with st.expander(f"Other stocks above their 200 DMA ({len(rest)}) — at highs, deep pullbacks, falling DMA"):
            rv = _with_strikes(_scan_view(rest), rest)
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
        s_edit = col_editor("dma_symbols", 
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
