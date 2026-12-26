"""Stocks Management: the shared instrument list behind the Trading Book's Stock dropdown.

Upload a file (Sector, Stock Name, Marketcap[, Ticker]) or maintain the list by hand:
add rows, edit any cell, tick 🗑 to delete — then Save list. The Ticker column is the exchange
symbol used for prices (200 DMA tracker); it is filled automatically and can be corrected here,
once, for every user.
"""

import io

import pandas as pd
import streamlit as st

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

_traded_fno = _dma.fno_stocks(None, [state.get_frame("trades", slug=u["slug"]) for u in state.users()])
_fno_flag = [(str(f).strip().lower() in ("true", "yes", "y", "1", "✓")) or (str(n).strip().upper() in _traded_fno)
             for n, f in zip(saved["stock"], saved["fno"])]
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
                         "fno": bool(r.get("F&O")) if pd.notna(r.get("F&O")) else False})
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
    state.bump("stocks_version")
    removed = len(edited) - len(rows)
    st.session_state["stocks_flash"] = [f"Saved {len(rows):,} stock(s)"
                                        + (f" ({removed} removed or merged)" if removed > 0 else "") + "."]
    st.rerun()

if saved.empty:
    st.info("The list is empty. Upload a file above or add rows by hand and press **Save list** — "
            "the Trading Book's manual entry then offers these names as a dropdown.")

st.page_link("screens/trading_input.py", label="Go to Trading Book", icon="📒")
