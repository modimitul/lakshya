"""Stocks Management: the shared instrument list behind the Trading Book's Stock dropdown.

Upload a file (Sector, Stock Name, Marketcap[, Ticker]) or maintain the list by hand:
add rows, edit any cell, tick 🗑 to delete — then Save list. The Ticker column is the exchange
symbol used for prices (200 DMA tracker); it is filled automatically and can be corrected here,
once, for every user.
"""

import io

import pandas as pd
import streamlit as st

from core import lots as _lots
from core import state, store
from core.columns import data_editor as col_editor
from core.parse import MARKETCAP_OPTIONS, Workbook, clean_stock_list, stocklist_template_bytes

SHARED = "_shared"

st.title("Stocks Management")
st.caption("One list for all owners. These names appear as the **Stock dropdown** when adding a trade "
           "manually in the Trading Book; a new name typed there is added here automatically.")

for _flash in st.session_state.pop("stocks_flash", []):
    st.success(_flash)

saved = store.load_frame(SHARED, "stocks")
if saved is None or saved.empty or "stock" not in saved.columns:
    saved = pd.DataFrame(columns=["stock", "sector", "marketcap", "note", "ticker", "fno"])
for col in ("sector", "marketcap", "note", "ticker"):
    if col not in saved.columns:
        saved[col] = ""
if "fno" not in saved.columns:
    saved["fno"] = False
if "fno_manual" not in saved.columns:
    saved["fno_manual"] = False


def _truthy(v) -> bool:
    return str(v).strip().lower() in ("true", "yes", "y", "1", "✓")

# ------------------------------------------------------------------ upload ----
with st.expander(f"Upload a stock list ({len(saved):,} saved)", expanded=saved.empty):
    st.caption("Excel or CSV with the columns **Sector**, **Stock Name**, **Marketcap** "
               "(Large cap / Mid cap / Small cap) and optionally **Ticker** (NSE symbol, e.g. BAJFINANCE) and "
               "**F&O** (Yes/No). Extra columns are ignored.")
    st.download_button("Download the template (.xlsx)", stocklist_template_bytes(),
                       file_name="stock-list-template.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    upload_mode = st.radio("How to apply the file", ["Merge with the current list", "Replace the whole list"],
                           horizontal=True,
                           help="Merge: new names are added and existing names get the file's sector/marketcap. "
                                "Replace: the saved list becomes exactly the file.")
    uploaded = st.file_uploader("Stock list file", type=["xlsx", "xls", "csv"], key="stocks_upload")
    if uploaded is not None and st.button("Import stock list", type="primary"):
        try:
            if uploaded.name.lower().endswith(".csv"):
                raw = pd.read_csv(io.BytesIO(uploaded.getvalue()), dtype=str)
            else:
                wb = Workbook(uploaded.getvalue(), uploaded.name)
                raw = wb.frame(wb.sheet_names[0])
        except Exception as exc:  # noqa: BLE001 - show the reason, keep the app up
            st.error(f"Could not read the file: {exc}")
            raw = None
        if raw is not None:
            cleaned, errors, warns = clean_stock_list(raw)
            for e in errors:
                st.error(e)
            for w in warns:
                st.warning(w)
            if not errors and cleaned is not None:
                if upload_mode.startswith("Merge") and not saved.empty:
                    merged = saved.set_index("stock")
                    incoming = cleaned.set_index("stock")
                    for col in ("sector", "marketcap", "note", "ticker", "fno"):
                        if col not in incoming.columns:
                            continue
                        fresh = incoming[col].replace("", pd.NA).dropna()
                        merged.loc[merged.index.intersection(fresh.index), col] = fresh
                    new_rows = incoming[~incoming.index.isin(merged.index)]
                    combined = pd.concat([merged, new_rows]).reset_index()
                else:
                    combined = cleaned
                store.save_frame(SHARED, "stocks", combined)
                state.bump("stocks_version")
                st.session_state["stocks_flash"] = [
                    f"Imported {len(cleaned):,} stock(s) from {uploaded.name} — the list now has {len(combined):,}."]
                st.rerun()

# ---------------------------------------------------------------- edit grid ----
from core import dma as _dma  # noqa: E402
from core import dma_job as _job  # noqa: E402

market = _job.market_frame().set_index("stock")


def _price_check(name: str) -> str:
    name = str(name or "").strip().upper()
    if name not in market.index:
        return ""
    status = str(market.at[name, "status"] or "")
    if status == "OK":
        src = str(market.at[name, "symbol_source"] or "") if pd.notna(market.at[name, "symbol_source"]) else ""
        return f"✓ {market.at[name, 'symbol']}" + (f" ({src})" if src and src != "Stocks Management" else "")
    return status


_traded_fno = _dma.fno_stocks(None, [state.get_frame("trades", slug=u["slug"]) for u in state.users()])


def _effective_fno(name, fno, manual) -> bool:
    """What the F&O tick shows: your own tick if you changed it by hand, else ticked or traded as F&O."""
    if _truthy(manual):
        return _truthy(fno)
    return _truthy(fno) or str(name).strip().upper() in _traded_fno


def _fetch_new(names: list[str]) -> str:
    """Prices for stocks just added, so Scans see them now (up to 10; the rest come with the evening run)."""
    names = [n for n in names if n and (n not in market.index or str(market.at[n, "status"] or "") != "OK")]
    if not names:
        return ""
    todo = names[:10]
    with st.spinner(f"Fetching prices for {', '.join(todo)}…"):
        summary = _job.fetch_some(todo)
    ok, bad = summary.get("ok", []), summary.get("failed", {})
    msg = (f"Prices found for {', '.join(ok)}." if ok else "") + (
        f" Not found for {', '.join(bad)} — type the NSE ticker." if bad else "")
    if len(names) > 10:
        msg += f" {len(names) - 10} more get their prices in the evening run (or press Fetch now in Scans)."
    return msg.strip()


tab_all, tab_fno = st.tabs(["All stocks", "F&O stocks & lot sizes"])

with tab_all:
    with st.expander("➕ Add a stock (or change one)", expanded=False):
        with st.form("stocks_add_form", clear_on_submit=True, border=False):
            a1, a2, a3 = st.columns([2, 1, 1])
            new_name = a1.text_input("Stock name", placeholder="e.g. TATA MOTORS")
            new_ticker = a2.text_input("NSE ticker (optional)", placeholder="e.g. TATAMOTORS",
                                       help="Blank = found automatically.")
            new_sector = a3.text_input("Sector (optional)", placeholder="e.g. AUTO")
            b1, b2, b3, b4 = st.columns([1, 1, 1, 2])
            new_cap = b1.selectbox("Marketcap", [""] + list(MARKETCAP_OPTIONS), format_func=lambda v: v or "—")
            new_fno = b2.checkbox("F&O", value=True, help="Has futures & options (goes into the option scans).")
            new_lot = b3.number_input("Lot size (optional)", min_value=1, value=None, step=1,
                                      help="Shares per F&O lot. Blank = from Kotak Neo when connected.")
            new_note = b4.text_input("Note (optional)")
            if st.form_submit_button("Add stock", type="primary"):
                name = str(new_name or "").strip().upper()
                if not name:
                    st.error("Type the stock name.")
                else:
                    cur = saved.copy()
                    names_now = cur["stock"].astype(str).str.strip().str.upper()
                    tk = str(new_ticker or "").strip().upper()
                    if (names_now == name).any():
                        i = names_now[names_now == name].index[0]
                        for col, val in (("ticker", tk), ("sector", str(new_sector or "").strip().upper()),
                                         ("marketcap", new_cap), ("note", str(new_note or "").strip())):
                            if val:
                                cur.at[i, col] = val
                        cur.at[i, "fno"], cur.at[i, "fno_manual"] = bool(new_fno), True
                        verb = "Updated"
                    else:
                        cur = pd.concat([cur, pd.DataFrame([{
                            "stock": name, "sector": str(new_sector or "").strip().upper(), "marketcap": new_cap,
                            "note": str(new_note or "").strip(), "ticker": tk, "fno": bool(new_fno),
                            "fno_manual": True}])], ignore_index=True)
                        verb = "Added"
                    store.save_frame(SHARED, "stocks", cur.reset_index(drop=True))
                    extra = []
                    if new_lot:
                        _lots.set_lot(name, new_lot, _lots.YOU)
                    elif new_fno:
                        lot_k = _lots.from_kotak(name, cur)
                        if lot_k == lot_k:
                            extra.append(f"Lot {lot_k:,.0f} from Kotak Neo.")
                    fetched = _fetch_new([name])
                    state.bump("stocks_version")
                    st.session_state["stocks_flash"] = [" ".join(
                        [f"{verb} {name}" + (" (F&O)" if new_fno else "") + "."] + extra + ([fetched] if fetched else []))]
                    st.rerun()

with tab_all:
    st.subheader("Saved list")
    st.caption("Add rows with the ➕ at the bottom, edit any cell (modify), tick 🗑 to delete a row — "
               "then press **Save list**. **Ticker** is the NSE symbol used for prices (e.g. BAJAJ FINANCE → "
               "BAJFINANCE, ASIAN PAINTS → ASIANPAINT; BSE codes as 500325.BO). Leave it blank and the app finds it; "
               "a wrong one is fixed here once for every user.")
    c_find, c_note = st.columns([1, 3])
    if c_find.button("Find & check tickers", key="stocks_find_tickers",
                     help="Look up prices for every equity and ETF in the list, fill blank tickers with the symbol "
                          "that works and show any that could not be found (about a minute for ~50 stocks)."):
        with st.spinner("Checking tickers and prices…"):
            summary = _job.run(pause=0.3, extra=_dma.verify_universe(saved))
        msg = [f"Checked {len(summary['stocks'])} stock(s): {len(summary['ok'])} found."]
        if summary.get("tickers_filled"):
            msg.append(f"Filled the ticker for {len(summary['tickers_filled'])}: {', '.join(summary['tickers_filled'][:12])}"
                       + ("…" if len(summary["tickers_filled"]) > 12 else "") + ".")
        if summary["failed"]:
            msg.append("Not found — type their ticker: " + ", ".join(summary["failed"]) + ".")
        state.bump("stocks_version")
        st.session_state["stocks_flash"] = [" ".join(msg)]
        st.rerun()
    c_note.caption("Runs automatically every weekday evening too, for holdings and the large/mid/small caps here.")

    _fno_flag = [_effective_fno(n, f, m) for n, f, m in zip(saved["stock"], saved["fno"], saved["fno_manual"])]
    grid = pd.DataFrame({
        "Delete": pd.Series([False] * len(saved), dtype=bool),
        "Stock": pd.Series(saved["stock"].astype(str).str.strip().str.upper().tolist(), dtype="string"),
        "Ticker": pd.Series(saved["ticker"].fillna("").astype(str).str.strip().str.upper()
                            .replace({"NAN": "", "NONE": "", "<NA>": ""}).tolist(), dtype="string"),
        "Sector": pd.Series(saved["sector"].fillna("").astype(str).replace({"nan": "", "NAN": ""}).tolist(),
                            dtype="string"),
        "Marketcap": pd.Series(saved["marketcap"].fillna("").astype(str).replace({"nan": ""}).tolist(), dtype="string"),
        "F&O": pd.Series(_fno_flag, dtype=bool),
        "Note": pd.Series(saved["note"].fillna("").astype(str).replace({"nan": "", "None": "", "<NA>": ""}).tolist(),
                          dtype="string"),
        "Price check": pd.Series([_price_check(n) for n in saved["stock"]], dtype="string"),
    })
    edited = col_editor("stocks_management", 
        grid, hide_index=True, width="stretch", num_rows="dynamic",
        height=min(len(grid) + 2, 18) * 35 + 3,
        key=f"stocks_editor_{state.version('stocks_version')}",
        disabled=["Price check"],
        column_config={
            "Delete": st.column_config.CheckboxColumn("🗑", help="Tick rows to delete, then press Save list"),
            "Stock": st.column_config.TextColumn("Stock Name", help="e.g. NIFTY, BANKNIFTY, TCS"),
            "Ticker": st.column_config.TextColumn(
                "Ticker", help="NSE symbol used for prices, e.g. BAJFINANCE, ASIANPAINT, M&M; BSE code as 500325.BO; "
                               "- to never fetch. Blank = found automatically."),
            "Price check": st.column_config.TextColumn(
                "Price check", help="Result of the last price lookup: ✓ ticker used (and where it came from), or why it "
                                    "failed. Press Find & check tickers to refresh."),
            "Sector": st.column_config.TextColumn("Sector", help="e.g. IT, BANK, CHEMICALS"),
            "Marketcap": st.column_config.SelectboxColumn("Marketcap", options=MARKETCAP_OPTIONS,
                                                          help="Large cap / Mid cap / Small cap"),
            "F&O": st.column_config.CheckboxColumn(
                "F&O", help="Has futures & options. Only F&O stocks get a Put-ready verdict in Scans. Stocks you have "
                            "traded futures or options on are ticked automatically."),
            "Note": st.column_config.TextColumn("Note (optional)"),
        },
    )

    _shown = dict(zip(grid["Stock"].astype(str), grid["F&O"].astype(bool)))
    _was_manual = dict(zip(saved["stock"].astype(str).str.strip().str.upper(), saved["fno_manual"].map(_truthy)))


    def _fno_fields(name: str, ticked) -> dict:
        """F&O as saved: a tick you changed by hand sticks (fno_manual) — even for a stock traded as F&O."""
        new = bool(ticked) if pd.notna(ticked) else False
        if name not in _shown:                              # a new row
            return {"fno": new, "fno_manual": False}
        if new != _shown[name]:
            return {"fno": new, "fno_manual": True}
        return {"fno": new, "fno_manual": bool(_was_manual.get(name, False))}


    if st.button("Save list", type="primary"):
        keep = edited[~edited["Delete"].fillna(False).astype(bool)]
        rows, seen = [], set()
        for _, r in keep.iterrows():
            name = str(r.get("Stock") or "").strip().upper()
            if name and name not in seen:
                seen.add(name)
                tk = str(r.get("Ticker") or "").strip().upper()
                rows.append({"stock": name,
                             "sector": str(r.get("Sector") or "").strip().upper(),
                             "marketcap": str(r.get("Marketcap") or "").strip(),
                             "note": str(r.get("Note") or "").strip(),
                             "ticker": "" if tk in ("<NA>", "NAN", "NONE") else tk,
                             **_fno_fields(name, r.get("F&O"))})
        frame = pd.DataFrame(rows) if rows else None
        store.save_frame(SHARED, "stocks", frame)
        # a changed ticker takes effect on the next fetch for everyone (drops an older per-stock override)
        old_tk = dict(zip(saved["stock"].astype(str).str.strip().str.upper(),
                          saved["ticker"].fillna("").astype(str).str.strip().str.upper()))
        if rows and not market.empty:
            mk = market.copy()
            touched = 0
            for row in rows:
                if row["ticker"] != old_tk.get(row["stock"], "") and row["stock"] in mk.index:
                    mk.at[row["stock"], "symbol_source"] = ""
                    mk.at[row["stock"], "status"] = "Ticker changed — fetch to update"
                    touched += 1
            if touched:
                store.save_frame(SHARED, "market_dma", _dma.normalise_market(mk.reset_index()))
        new_fno = [row["stock"] for row in rows if row["stock"] not in _shown and row["fno"]]
        fetched = _fetch_new(new_fno) if new_fno else ""
        state.bump("stocks_version")
        removed = len(edited) - len(rows)
        st.session_state["stocks_flash"] = [f"Saved {len(rows):,} stock(s)"
                                            + (f" ({removed} removed or merged)" if removed > 0 else "") + "."
                                            + (f" {fetched}" if fetched else "")]
        st.rerun()

with tab_fno:
    from core import kotak as _kotak

    st.caption("The stocks the option scans work on, with their **lot size** (shares per F&O lot). Untick **F&O** "
               "to take a stock out (it stays out even if you traded its options), add a row with ➕ for a new F&O "
               "stock, and type a lot size to set it by hand — then press **Save F&O list**. Lot sizes come from "
               "Kotak Neo (evening sync or the button below) unless you typed one.")
    known = _lots.all_lots()
    names_list = saved["stock"].astype(str).str.strip().str.upper().tolist()
    eff = {n: _effective_fno(n, f, m) for n, f, m in zip(names_list, saved["fno"], saved["fno_manual"])}
    manual_off = {n for n, f, m in zip(names_list, saved["fno"], saved["fno_manual"]) if _truthy(m) and not _truthy(f)}
    fno_names = sorted({n for n, v in eff.items() if v} | (_traded_fno - set(names_list) - manual_off))

    def _lot_of(n):
        e = known.get(n) or {}
        v = pd.to_numeric(e.get("lot"), errors="coerce")
        return (float(v) if pd.notna(v) else None), {"you": "typed by you"}.get(e.get("src"), e.get("src") or "—")

    def _why(n):
        if n in names_list and _truthy(saved.loc[saved["stock"].astype(str).str.strip().str.upper() == n, "fno"].iloc[0]):
            return "ticked"
        return "you traded its F&O"

    fgrid = pd.DataFrame({
        "F&O": pd.Series([True] * len(fno_names), dtype=bool),
        "Stock": pd.Series(fno_names, dtype="string"),
        "Lot size": pd.Series([_lot_of(n)[0] for n in fno_names], dtype="float"),
        "Lot from": pd.Series([_lot_of(n)[1] for n in fno_names], dtype="string"),
        "Why F&O": pd.Series([_why(n) for n in fno_names], dtype="string"),
        "Price check": pd.Series([_price_check(n) for n in fno_names], dtype="string"),
    })
    fedited = col_editor(
        "stocks_fno", fgrid, hide_index=True, width="stretch", num_rows="dynamic",
        height=min(len(fgrid) + 2, 18) * 35 + 3, key=f"stocks_fno_editor_{state.version('stocks_version')}",
        disabled=["Lot from", "Why F&O", "Price check"],
        column_config={
            "F&O": st.column_config.CheckboxColumn("F&O", help="Untick to take the stock out of the option scans."),
            "Stock": st.column_config.TextColumn("Stock Name", help="A new name is added to the list as F&O."),
            "Lot size": st.column_config.NumberColumn("Lot size ✏️", min_value=1, step=1, format="%d",
                                                      help="Shares per lot. Type to set it by hand; clear it to go "
                                                           "back to Kotak Neo's."),
            "Lot from": st.column_config.TextColumn(help="typed by you / Kotak Neo / synced NSE prices / Upstox"),
            "Why F&O": st.column_config.TextColumn(help="Ticked here, or counted because you traded its futures or "
                                                        "options."),
            "Price check": st.column_config.TextColumn(help="Last price lookup (see All stocks)."),
        },
    )
    f1, f2, f3 = st.columns([1, 1.4, 2.6])
    if f1.button("Save F&O list", type="primary", key="stocks_fno_save"):
        cur = saved.copy()
        cur["stock"] = cur["stock"].astype(str).str.strip().str.upper()
        added, offs, lot_changes = [], 0, 0
        shown_lots = {n: _lot_of(n)[0] for n in fno_names}
        kept = set()
        for _, r in fedited.iterrows():
            name = str(r.get("Stock") or "").strip().upper()
            if not name or name in ("<NA>", "NAN") or name in kept:
                continue
            kept.add(name)
            on = bool(r.get("F&O")) if pd.notna(r.get("F&O")) else True
            if name not in set(cur["stock"]):
                cur = pd.concat([cur, pd.DataFrame([{"stock": name, "sector": "", "marketcap": "", "note": "",
                                                     "ticker": "", "fno": on, "fno_manual": True}])],
                                ignore_index=True)
                if on:
                    added.append(name)
            else:
                i = cur.index[cur["stock"] == name][0]
                if not on:
                    cur.at[i, "fno"], cur.at[i, "fno_manual"] = False, True
                    offs += 1
                elif not _truthy(cur.at[i, "fno"]):
                    cur.at[i, "fno"] = True
            lot_new = pd.to_numeric(r.get("Lot size"), errors="coerce")
            lot_old = shown_lots.get(name)
            if pd.notna(lot_new) and lot_new > 0 and (lot_old is None or float(lot_new) != float(lot_old)):
                _lots.set_lot(name, lot_new, _lots.YOU)
                lot_changes += 1
            elif pd.isna(lot_new) and lot_old is not None and (known.get(name) or {}).get("src") == _lots.YOU:
                _lots.clear(name)                       # cleared: back to Kotak Neo's
                lot_changes += 1
        for name in set(fno_names) - kept:              # rows deleted in the grid: out of F&O
            if name in set(cur["stock"]):
                i = cur.index[cur["stock"] == name][0]
                cur.at[i, "fno"], cur.at[i, "fno_manual"] = False, True
            else:
                cur = pd.concat([cur, pd.DataFrame([{"stock": name, "sector": "", "marketcap": "", "note": "",
                                                     "ticker": "", "fno": False, "fno_manual": True}])],
                                ignore_index=True)
            offs += 1
        store.save_frame(SHARED, "stocks", cur.reset_index(drop=True))
        for name in added:
            if _lots.get(name)[0] != _lots.get(name)[0]:
                _lots.from_kotak(name, cur)
        fetched = _fetch_new(added) if added else ""
        state.bump("stocks_version")
        st.session_state["stocks_flash"] = [
            "Saved the F&O list"
            + (f": added {', '.join(added)}" if added else "")
            + (f"; {offs} taken out" if offs else "")
            + (f"; {lot_changes} lot size(s) changed" if lot_changes else "") + "."
            + (f" {fetched}" if fetched else "")]
        st.rerun()
    if _kotak.has_token():
        if f2.button("Fetch lot sizes from Kotak Neo", key="stocks_fetch_lots",
                     help="Ask Kotak Neo for the lot size of every F&O stock here (lot sizes you typed are kept)."):
            bar = st.progress(0.0, text="Asking Kotak Neo for lot sizes…")
            got = 0
            todo = [n for n in fno_names if (known.get(n) or {}).get("src") != _lots.YOU]
            for i, n in enumerate(todo):
                bar.progress((i + 1) / max(len(todo), 1), text=f"{n} ({i + 1}/{len(todo)})")
                v = _lots.from_kotak(n, saved, quick=False)
                got += 1 if v == v else 0
            state.bump("stocks_version")
            st.session_state["stocks_flash"] = [f"Lot sizes from Kotak Neo: {got} of {len(todo)} found."]
            st.rerun()
    else:
        f2.caption("Connect Kotak Neo (Scans → Daily sync) to fill lot sizes automatically.")
    f3.caption(f"{len(fno_names)} F&O stock(s) · {sum(1 for n in fno_names if _lot_of(n)[0])} with a lot size.")

if saved.empty:
    st.info("The list is empty. Upload a file above or add rows by hand and press **Save list** — "
            "the Trading Book's manual entry then offers these names as a dropdown.")

st.page_link("screens/trading_input.py", label="Go to Trading Book", icon="📒")
