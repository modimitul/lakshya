"""Investment Book: equity holdings by month and sector (upload or form)."""

import datetime as dt

import pandas as pd
import streamlit as st

from core import state, store
from core.filters import plain_table, stock_month_filter
from core.formatting import inr
from core.parse import apply_grid_edits, cell_changed
from core.sips import SIP_SOURCE, empty_sips, next_due, normalise_sips, run_autopost
from core.portfolio import (
    COMMON_SECTORS,
    PortfolioResult,
    dedupe_entries,
    entry_from_form,
    load_portfolio_workbook,
    sector_lookup_from_stocks,
    looks_like_portfolio_header,
    match_sales,
    portfolio_template_bytes,
    sale_from_form,
)

MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

owner = state.user_name()
st.title("Investment Book")
st.caption(f"Portfolio owner: **{owner}**. One row per purchase: month, sector, stock, quantity, buy price. "
           "Cost and % Investment are calculated.")


def show_messages(result: PortfolioResult) -> None:
    for msg in result.errors:
        st.error(msg)
    for msg in result.warnings:
        st.warning(msg)
    for msg in result.notes:
        st.caption(msg)


def import_quality_warning(frame: pd.DataFrame) -> None:
    """Warn right after an import when purchase rows arrived without usable Qty or Cost."""
    buys = frame[frame["side"] != "sell"] if "side" in frame else frame
    if buys.empty:
        return
    qty_ok = (pd.to_numeric(buys["qty"], errors="coerce") > 0) if "qty" in buys.columns else pd.Series(False, index=buys.index)
    cost_ok = (pd.to_numeric(buys["cost"], errors="coerce") > 0) if "cost" in buys.columns else pd.Series(False, index=buys.index)
    no_qty, no_cost = int((~qty_ok).sum()), int((~cost_ok).sum())
    if no_qty or no_cost:
        st.warning(f"Heads up: {no_qty:,} imported purchase rows have no usable Qty and {no_cost:,} no usable Cost. "
                   "Check the column mapping below and the sheet's Qty / Buy / Cost values, then re-import.")


def save_portfolio(entries: pd.DataFrame | None, source: str) -> None:
    state.put_frame("portfolio", entries)
    state.put_meta({"portfolio_source": source})
    state.bump("portfolio_version")


posted = run_autopost()
if posted:
    st.success(f"SIP auto-post: added {posted} instalment(s) that fell due. See SIP plans below.")
for _flash in st.session_state.pop("investbook_flash", []):
    st.success(_flash)
entries = state.get_frame("portfolio")

# No FIFO/LIFO choice: a sale booked on a lot in All entries is costed against that exact
# lot (per the trade taken); sales without a specific lot use the earliest lots bought
# before the sale month.
sale_method = "fifo"

mode = st.radio("How do you want to provide holdings?", ["Upload a file", "Add entries manually", "Record a sale"],
                horizontal=True, label_visibility="collapsed")

if mode == "Upload a file":
    c1, c2 = st.columns([3, 1])
    with c2:
        st.download_button("Download blank template (.xlsx)", portfolio_template_bytes(), "portfolio_template.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch")
    with c1:
        upload = st.file_uploader(
            "Portfolio file (.xlsx, .xlsm, .xls, .csv). Several tabs are fine: pick them below.",
            type=["xlsx", "xlsm", "xls", "csv"], key="portfolio_upload",
            help="Columns: MONTH, SECTORS, STOCK, QTY, BUY, COST, GIFT AMOUNT — or a simple lot list with just Buy Date, STOCK, QTY, Buy, Cost. Months may be dates or text like Jul-23; missing sectors are filled from Stocks Management.",
        )
    wb = state.cached_workbook(upload, "portfolio_wb") if upload is not None else None
    if wb:
        sheets = wb.sheet_names
        chosen = sheets
        if len(sheets) > 1:
            detected = [sh for sh in sheets if looks_like_portfolio_header(wb.headers(sh))]
            chosen = st.multiselect("Tabs to import", sheets, default=detected or sheets, key="portfolio_tabs")
        how = st.radio("How to import",
                       ["Replace only the months covered by the file", "Add to existing holdings (duplicates skipped)", "Replace ALL of this owner's holdings"],
                       index=0 if entries is not None and not entries.empty else 2, key="portfolio_how",
                       help="Replace only the months covered: existing rows for the months present in the file are removed, the file's rows added, "
                            "other months untouched. Add: keeps everything, skips exact duplicates. Replace ALL: deletes every holding first.")
        if st.button("Import", type="primary", disabled=not chosen, key="portfolio_import"):
            with st.spinner("Importing …"):
                result = load_portfolio_workbook(wb, chosen, sector_lookup=sector_lookup_from_stocks(store.load_frame("_shared", "stocks")))
            show_messages(result)
            if result.ok:
                incoming = result.entries
                if how.startswith("Replace only") and entries is not None and not entries.empty:
                    from core.parse import replace_covered_months
                    incoming, dropped = dedupe_entries(incoming)
                    merged, removed, months_replaced = replace_covered_months(entries, incoming)
                    save_portfolio(merged, f"{state.get_meta().get('portfolio_source', '')} + {upload.name}".strip(" +"))
                    entries = merged
                    st.success(f"Replaced {removed:,} existing rows for {len(months_replaced)} month(s) with {len(incoming):,} rows from {upload.name}; "
                               f"{len(entries):,} rows in total, other months untouched.")
                elif how.startswith("Add") and entries is not None and not entries.empty:
                    merged, dropped = dedupe_entries(pd.concat([entries, incoming], ignore_index=True))
                    added = len(merged) - len(entries)
                    save_portfolio(merged, f"{state.get_meta().get('portfolio_source', '')} + {upload.name}".strip(" +"))
                    entries = merged
                    st.success(f"Added {added:,} holdings from {upload.name} ({dropped:,} duplicates skipped); "
                               f"{len(entries):,} in total worth {inr(entries['cost'].sum(), prefix='₹')}.")
                else:
                    incoming, dropped = dedupe_entries(incoming)
                    save_portfolio(incoming, upload.name)
                    entries = incoming
                    st.success(f"Imported {len(entries):,} holdings worth {inr(entries['cost'].sum(), prefix='₹')} from {upload.name}.")
                import_quality_warning(incoming)
                with st.expander("Per-tab summary and column mapping"):
                    for note in result.notes:
                        st.write(note)
                    st.dataframe(pd.DataFrame({"Your header": list(result.mapping), "Used as": list(result.mapping.values())}),
                                 width="stretch", hide_index=True)
elif mode == "Record a sale":
    if entries is None or entries.empty:
        st.info("Add purchases first; then you can record a sale against them.")
    else:
        remaining, _ = match_sales(entries, method=sale_method)
        held = remaining.groupby("stock").agg(qty=("qty", "sum"), cost=("cost", "sum"), sector=("sector", "first")) if not remaining.empty else pd.DataFrame()
        held = held[held["qty"] > 0] if not held.empty else held
        if held.empty:
            st.info("Nothing is currently held (everything has been sold).")
        else:
            st.caption("A sale recorded here is matched to the earliest lots bought before the sale month. "
                       "To book a sale against one exact lot (per the trade you took), fill its Sale date and "
                       "Sale price in Entries saved → All entries instead. Profit booked lands under "
                       "Yearly Trading Performance → Profit booked by stock → Delivery.")
            with st.form("record_sale", clear_on_submit=True, border=True):
                a, b, c = st.columns(3)
                today = dt.date.today()
                m1, m2 = a.columns([3, 2])
                month_name = m1.selectbox("Sale month", MONTH_NAMES, index=today.month - 1)
                year = m2.selectbox("Year", list(range(today.year, 1999, -1)), index=0, key="sale_year")
                sale_month = dt.date(year, MONTH_NAMES.index(month_name) + 1, 1)
                stock = b.selectbox("Stock", list(held.index), format_func=lambda s_: f"{s_}  (held {held.loc[s_, 'qty']:g})")
                qty = c.number_input("Qty to sell", min_value=0.0, step=1.0, value=0.0)
                a, b, c = st.columns(3)
                price = a.number_input("Sell price", min_value=0.0, step=0.05, value=0.0, format="%.2f")
                charges = b.number_input("Charges (₹, optional)", min_value=0.0, step=1.0, value=0.0, format="%.2f")
                if qty and price:
                    c.caption(f"Sale value: {inr(qty * price - charges, prefix='₹')}")
                submitted = st.form_submit_button("Record sale", type="primary")
            if submitted:
                problems = []
                if qty <= 0 or price <= 0:
                    problems.append("Qty and sell price must be greater than 0.")
                elif qty > float(held.loc[stock, "qty"]) + 1e-9:
                    problems.append(f"You hold {held.loc[stock, 'qty']:g} {stock}; cannot sell {qty:g}.")
                if problems:
                    for p_ in problems:
                        st.error(p_)
                else:
                    result = sale_from_form(sale_month, str(held.loc[stock, "sector"]), stock, qty, price, charges)
                    show_messages(result)
                    if result.ok:
                        combined = pd.concat([entries, result.entries], ignore_index=True)
                        save_portfolio(combined, state.get_meta().get("portfolio_source", "manual entry"))
                        entries = combined
                        _, sales = match_sales(combined, method=sale_method)
                        last = sales.iloc[-1]
                        st.success(f"Recorded sale of {qty:g} {stock}: profit booked {inr(last['profit'], prefix='₹')}"
                                   + (f", ROI {last['roi']:.1f}%, CAGR {last['cagr']:.1f}% over {last['years']:.1f} years" if pd.notna(last["cagr"]) else ""))

        # ------------------------------------------------ sales recorded ----
        sells = entries[entries["side"] == "sell"] if "side" in entries.columns else entries.iloc[0:0]
        if not sells.empty:
            st.divider()
            st.markdown(f"**Sales recorded ({len(sells):,})**")
            st.caption("Tick **Remove** on a wrongly recorded sale and press **Remove selected sales** to undo it — "
                       "the sold quantity goes back into holdings (purchases re-match automatically) and the "
                       "Dashboard's profit booked updates.")
            s_order = sells.sort_values(["stock", "month"], ascending=[True, False]).index
            sgrid = pd.DataFrame({
                "Remove": False,
                "Sold in": pd.to_datetime(entries.loc[s_order, "month"]),
                "Stock": entries.loc[s_order, "stock"].astype(str),
                "Sector": entries.loc[s_order, "sector"].astype(str),
                "Qty": pd.to_numeric(entries.loc[s_order, "qty"], errors="coerce"),
                "Sell price": pd.to_numeric(entries.loc[s_order, "buy"], errors="coerce"),
                "Sale value": pd.to_numeric(entries.loc[s_order, "cost"], errors="coerce"),
            })
            sedited = st.data_editor(
                sgrid, hide_index=True, width="stretch", height=min(len(sgrid) + 1, 10) * 35 + 3,
                disabled=["Sold in", "Stock", "Sector", "Qty", "Sell price", "Sale value"],
                key=f"sales_list_{state.version('portfolio_version')}",
                column_config={
                    "Remove": st.column_config.CheckboxColumn(help="Tick sales to remove"),
                    "Sold in": st.column_config.DateColumn("Sold in", format="MMM YY"),
                    "Qty": st.column_config.NumberColumn(format="%.0f"),
                    "Sell price": st.column_config.NumberColumn(format="%.2f"),
                    "Sale value": st.column_config.NumberColumn("Sale value (₹)", format="%.0f"),
                },
            )
            st.markdown(f"**Grand Total** — {len(sgrid):,} sale(s) · Sale value "
                        f"{inr(pd.to_numeric(sgrid['Sale value'], errors='coerce').fillna(0).sum(), prefix='₹')}")
            if st.button("Remove selected sales", key="sales_remove"):
                rm = sedited["Remove"].fillna(False).astype(bool).to_numpy()
                if not rm.any():
                    st.info("Tick at least one sale first.")
                else:
                    removed_stocks = sorted(set(entries.loc[s_order[rm], "stock"].astype(str)))
                    remaining_entries = entries.drop(index=s_order[rm]).reset_index(drop=True)
                    save_portfolio(remaining_entries if not remaining_entries.empty else None,
                                   state.get_meta().get("portfolio_source", ""))
                    st.session_state["investbook_flash"] = [
                        f"Removed {int(rm.sum())} sale(s): {', '.join(removed_stocks)}. "
                        "The sold quantity is back in holdings and the Dashboard has updated."]
                    st.rerun()
else:
    known_sectors = sorted(set(COMMON_SECTORS) | (set(entries["sector"].dropna()) if entries is not None else set()))
    _stock_frame = store.load_frame("_shared", "stocks")
    _stock_names, _stock_sectors = [], {}
    if _stock_frame is not None and "stock" in _stock_frame.columns:
        for _, _sr in _stock_frame.iterrows():
            _nm = str(_sr.get("stock") or "").strip().upper()
            if _nm and _nm not in _stock_sectors:
                _stock_names.append(_nm)
                _stock_sectors[_nm] = str(_sr.get("sector") or "").strip().upper()
    AUTO_SECTOR = "Auto (from Stocks Management)"
    NEW_STOCK = "➕ New stock…"
    with st.form("add_entry", clear_on_submit=True, border=True):
        a, b, c = st.columns(3)
        today = dt.date.today()
        m1, m2 = a.columns([3, 2])
        month_name = m1.selectbox("Purchase month", MONTH_NAMES, index=today.month - 1)
        year = m2.selectbox("Year", list(range(today.year, 1999, -1)), index=0)
        month = dt.date(year, MONTH_NAMES.index(month_name) + 1, 1)
        sector_options = ([AUTO_SECTOR] if _stock_names else []) + known_sectors + ["Other"]
        sector = b.selectbox("Sector", sector_options,
                             index=0 if _stock_names else (known_sectors.index("OTHER") if "OTHER" in known_sectors else 0),
                             help="Auto takes the sector saved for the picked stock in Stocks Management.")
        other_sector = b.text_input("If Other, type the sector", placeholder="e.g. DEFENCE")
        if _stock_names:
            stock_pick = c.selectbox("Stock", sorted(_stock_names) + [NEW_STOCK],
                                     help="From Stocks Management; pick ➕ to type a new one.")
            stock_typed = c.text_input("If ➕ New stock…, type it", placeholder="e.g. DMART").strip().upper()
            stock = stock_typed if (stock_pick == NEW_STOCK or stock_typed) else stock_pick
        else:
            stock = c.text_input("Stock", placeholder="e.g. DMART",
                                 help="Tip: fill Stocks Management (menu) to get a dropdown here.").strip().upper()
        a, b, c = st.columns(3)
        qty = a.number_input("Qty", min_value=0, step=1, value=0)
        buy = b.number_input("Buy price", min_value=0.0, step=0.05, value=0.0, format="%.2f")
        gift = c.number_input("Gift amount (₹, optional)", min_value=0.0, step=1000.0, value=0.0,
                              help="Fill if these shares were gifted; usually the cost value.")
        if qty and buy:
            st.caption(f"Cost: {inr(qty * buy, prefix='₹')}")
        submitted = st.form_submit_button("Add entry", type="primary")

    if submitted:
        problems = []
        if not stock:
            problems.append("Stock is required.")
        if qty <= 0 or buy <= 0:
            problems.append("Qty and buy price must be greater than 0.")
        chosen_sector = other_sector.strip().upper() if sector == "Other" and other_sector.strip() else sector
        if chosen_sector == "Other":
            problems.append("Type the sector name next to 'Other'.")
        if chosen_sector == AUTO_SECTOR:
            chosen_sector = _stock_sectors.get(stock, "")
            if not chosen_sector:
                problems.append(f"Stocks Management has no sector for {stock or 'this stock'} — "
                                "pick a sector in the form (or fill it in Stocks Management first).")
        if problems:
            for p in problems:
                st.error(p)
        else:
            result = entry_from_form(month, chosen_sector, stock, qty, buy, gift)
            show_messages(result)
            if result.ok:
                combined = pd.concat([entries, result.entries], ignore_index=True) if entries is not None else result.entries
                save_portfolio(combined, "manual entry")
                entries = combined
                st.success(f"Added {stock}: {qty} × {buy:,.2f} = {inr(qty * buy, prefix='₹')}")
                if stock and stock not in _stock_sectors:
                    addition = pd.DataFrame([{"stock": stock, "sector": chosen_sector, "marketcap": "", "note": ""}])
                    full = pd.concat([_stock_frame, addition], ignore_index=True) if _stock_frame is not None else addition
                    store.save_frame("_shared", "stocks", full)
                    state.bump("stocks_version")
                    st.caption(f"“{stock}” was added to the stock list (menu → Stocks Management).")

if entries is not None and not entries.empty:
    n_sells = int((entries["side"] == "sell").sum()) if "side" in entries else 0
    n_buys = len(entries) - n_sells
    total = float(entries.loc[entries["side"] != "sell", "cost"].sum()) if "side" in entries else float(entries["cost"].sum())
    with st.expander(f"Entries saved for {owner} ({n_buys:,} buys"
                     + (f", {n_sells:,} sells" if n_sells else "") + f", {inr(total, prefix='₹')} purchased)",
                     expanded=True):
        # (7) Export everything saved for this owner to one Excel workbook
        _ex_rem, _ex_sales = match_sales(entries, with_lineage=True, method=sale_method)

        def _entries_export_bytes() -> bytes:
            from core.metrics import to_excel_bytes
            nice = {"month": "Bought / Month", "sector": "Sector", "stock": "Stock", "qty": "Qty",
                    "buy": "Buy price", "cost": "Cost", "charges": "Charges", "gift": "Gift",
                    "side": "Side", "sale_date": "Sale date", "price": "Sale price", "sale_value": "Sale value",
                    "profit": "Profit", "roi": "ROI %", "sold_qty": "Sold qty", "sold_cost": "Sold cost",
                    "lot_ref": "Lot", "first_buy": "First bought", "dma200": "200 DMA"}

            def tidy(df: pd.DataFrame) -> pd.DataFrame:
                out = df.drop(columns=[c for c in ("src_index", "_store_idx") if c in df.columns]).copy()
                for c in out.columns:
                    if pd.api.types.is_datetime64_any_dtype(out[c]):
                        out[c] = out[c].dt.date
                return out.rename(columns={c: nice.get(c, c) for c in out.columns})

            buys = entries[entries["side"] != "sell"] if "side" in entries.columns else entries
            sells = entries[entries["side"] == "sell"] if "side" in entries.columns else entries.iloc[0:0]
            sheets = {"All entries": tidy(buys.sort_values(["stock", "month"], na_position="last"))}
            if not sells.empty:
                sheets["Sale entries"] = tidy(sells.sort_values(["stock", "month"], na_position="last"))
            if _ex_sales is not None and not _ex_sales.empty:
                sheets["Sales booked"] = tidy(_ex_sales)
            if _ex_rem is not None and not _ex_rem.empty:
                sheets["Remaining holdings"] = tidy(_ex_rem.sort_values(["stock", "month"], na_position="last"))
            gifts = state.get_meta().get("gifts_out", [])
            if gifts:
                sheets["Gifts given"] = pd.DataFrame(gifts)
            return to_excel_bytes(sheets)

        st.download_button("Download entries (Excel)", data=_entries_export_bytes(),
                           file_name=f"investment_entries_{state.current_user()}_{dt.date.today():%Y-%m-%d}.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           key="pf_entries_export",
                           help="All purchases, sale entries, sales booked (with profit), remaining holdings "
                                "and gifts given — one sheet each.")
        view_mode = st.radio("View", ["All entries (editable)", "Remaining holdings (after sales)"],
                             horizontal=True, key="pf_entries_view", label_visibility="collapsed")
        if view_mode.startswith("Remaining"):
            remaining, _ = match_sales(entries, with_lineage=True, method=sale_method)
            if remaining.empty:
                st.info("Nothing is currently held: every purchase has been sold.")
            else:
                st.caption("Sorted by stock. **Sector, Qty held** and **Cost held** are editable: corrections are "
                           "written back to the original purchase lot, leaving the sold portion (and past profit "
                           "booked) untouched. Set Qty held to 0 to drop a wrongly-held lot. Buy price is Cost ÷ Qty (read-only).")
                rem_all = remaining.sort_values(["stock", "month"], ascending=[True, False], na_position="last")
                _rq = pd.to_numeric(rem_all["qty"], errors="coerce")
                rem_all = rem_all.assign(buy_price=pd.to_numeric(rem_all["cost"], errors="coerce") / _rq.where(_rq > 0))
                rem_f = rem_all
                rem = rem_f.reset_index(drop=True)
                rgrid = pd.DataFrame({
                    "month": rem["month"], "sector": rem["sector"], "stock": rem["stock"],
                    "qty": pd.to_numeric(rem["qty"], errors="coerce"),
                    "buy_price": pd.to_numeric(rem["buy_price"], errors="coerce"),
                    "cost": pd.to_numeric(rem["cost"], errors="coerce"),
                })
                redited = st.data_editor(
                    rgrid, hide_index=True, width="stretch", height=min(len(rgrid) + 1, 14) * 35 + 3,
                    disabled=["month", "stock", "buy_price"],
                    key=f"remaining_grid_{state.version('portfolio_version')}_{abs(hash(tuple(rem_f.index))) % 100000}",
                    column_config={
                        "month": st.column_config.DateColumn("Bought", format="MMM YY"),
                        "sector": st.column_config.TextColumn("Sector", help="Editable — written back to this purchase lot."),
                        "stock": st.column_config.TextColumn("Stock"),
                        "qty": st.column_config.NumberColumn("Qty held", min_value=0, format="%.0f"),
                        "buy_price": st.column_config.NumberColumn("Buy price", format="%.2f",
                                                                   help="Cost held ÷ Qty held of this lot (read-only)."),
                        "cost": st.column_config.NumberColumn("Cost held (₹)", min_value=0, format="%.0f"),
                    },
                )
                st.markdown(f"**Grand Total** — {len(rgrid):,} lot(s) · Qty "
                            f"{pd.to_numeric(rgrid['qty'], errors='coerce').fillna(0).sum():,.0f} · Cost held "
                            f"{inr(pd.to_numeric(rgrid['cost'], errors='coerce').fillna(0).sum(), prefix='₹')}")
                if st.button("Save corrections", type="primary", key="remaining_save"):
                    updated = entries.copy()
                    fixed = 0
                    for pos in range(len(rem)):
                        src = rem.iloc[pos]["src_index"]
                        sold_q = float(rem.iloc[pos]["sold_qty"]) if pd.notna(rem.iloc[pos]["sold_qty"]) else 0.0
                        sold_c = float(rem.iloc[pos]["sold_cost"]) if pd.notna(rem.iloc[pos]["sold_cost"]) else 0.0
                        row_changed = False
                        if cell_changed(rgrid.iloc[pos]["sector"], redited.iloc[pos]["sector"]):
                            new_sec = str(redited.iloc[pos]["sector"] or "").strip().upper()
                            if new_sec:
                                updated.at[src, "sector"] = new_sec
                                row_changed = True
                        for col in ("qty", "cost"):
                            if cell_changed(rgrid.iloc[pos][col], redited.iloc[pos][col]):
                                new_rem = redited.iloc[pos][col]
                                total = (sold_q if col == "qty" else sold_c) + (0.0 if pd.isna(new_rem) else float(new_rem))
                                updated.at[src, col] = total
                                row_changed = True
                        if row_changed:
                            q = pd.to_numeric(pd.Series([updated.at[src, "qty"]]), errors="coerce").iloc[0]
                            c = pd.to_numeric(pd.Series([updated.at[src, "cost"]]), errors="coerce").iloc[0]
                            if pd.notna(q) and q > 0 and pd.notna(c) and "buy" in updated.columns:
                                updated.at[src, "buy"] = float(c) / float(q)
                            fixed += 1
                    if not fixed:
                        st.info("No cells were changed.")
                    else:
                        save_portfolio(updated, state.get_meta().get("portfolio_source", "manual entry"))
                        st.success(f"Corrected {fixed} lot(s).")
                        st.rerun()
        else:
            if n_sells:
                st.caption("Each row is one **purchase lot**; its sale shows on the same row under Sale date / "
                           "Sale price (no separate SELL rows here). Remove or bulk-correct the underlying sale "
                           "rows in **Record a sale → Sales recorded**.")
            st.caption("Sorted by stock (use the filter to see one stock). Cells are editable — including **Sector** — "
                       "press **Save changes** when done. Value is recalculated as Qty × Price "
                       "and months snap to their first day. **Sale date / Sale price**: fill both on an unsold lot "
                       "to book a sale of the whole lot — the lot then moves out of this list into Profit booked "
                       "on the Dashboard. **Sold qty is editable too**: set it with Sale date/price to book a "
                       "partial sale, change it on a sold lot to correct the sale's quantity, or set it to 0 "
                       "to un-book the sale. A partly-sold lot stays here. **Gift to**: pick another user (and a Gift qty, "
                       "or leave it blank for the whole unsold lot) and press **Gift shares** to move those shares "
                       "into their Investment Book at the same buy month and price.")

            buys_mask_all = (entries["side"].astype(str).str.lower() != "sell"
                             if "side" in entries.columns else pd.Series(True, index=entries.index))
            _, lineage_sales = match_sales(entries, with_lineage=True, method=sale_method)
            lot_sales: dict = {}
            sale_lot_count: dict = {}
            if not lineage_sales.empty and "lots" in lineage_sales.columns:
                for _, sr in lineage_sales.iterrows():
                    sale_lot_count[sr["sell_index"]] = len(sr["lots"])
                    for lot_idx, take in sr["lots"]:
                        lot_sales.setdefault(lot_idx, []).append(
                            {"sell_index": sr["sell_index"], "qty": float(take),
                             "month": sr["month"], "price": float(sr["price"])})
                zero_lot_sales = int((lineage_sales["lots"].map(len) == 0).sum())
                unmatched = int((pd.to_numeric(lineage_sales["unmatched_qty"], errors="coerce") > 0).sum())
                if zero_lot_sales or unmatched:
                    st.warning(f"{zero_lot_sales + unmatched} sale(s) could not be fully matched to purchase lots "
                               "(sold more than was held by the sale month?). Check Record a sale → Sales recorded.")

            _buy_rows = entries[buys_mask_all]
            # Fully-sold lots (buy + matched sale for the whole quantity) leave this grid:
            # their profit sits in Dashboard Reports → Investments → Profit booked, and their
            # sale rows stay editable under Record a sale → Sales recorded.
            _sold_map = {lot: sum(h["qty"] for h in hits) for lot, hits in lot_sales.items()}
            _lot_qty = pd.to_numeric(_buy_rows["qty"], errors="coerce").fillna(0)
            _sold_ser = pd.Series([_sold_map.get(i, 0.0) for i in _buy_rows.index], index=_buy_rows.index)
            _fully_sold = (_lot_qty > 0) & (_sold_ser >= _lot_qty - 1e-6)
            n_fully_sold = int(_fully_sold.sum())
            _buy_rows = _buy_rows[~_fully_sold]
            if n_fully_sold:
                st.caption(f"{n_fully_sold} fully-sold lot(s) are not listed here — their profit booked is in "
                           "**Dashboard Reports → Investments → Profit booked**, and their sales can be corrected "
                           "or removed under **Record a sale → Sales recorded**.")
            _stock_choices = sorted(_buy_rows["stock"].dropna().astype(str).str.strip().str.upper().unique()) if "stock" in _buy_rows else []
            _f1, _f2, _ = st.columns([1.4, 1.1, 1.5])
            stock_filter = _f1.selectbox("Filter by stock", ["All stocks"] + _stock_choices, key="pf_entries_stock_filter")
            if stock_filter != "All stocks":
                _buy_rows = _buy_rows[_buy_rows["stock"].astype(str).str.strip().str.upper() == stock_filter]
            _periods = pd.to_datetime(_buy_rows["month"], errors="coerce").dropna().dt.to_period("M").unique() if "month" in _buy_rows else []
            _month_labels = [per.strftime("%b-%y") for per in sorted(_periods, reverse=True)]
            month_filter = _f2.selectbox("Filter by month", ["All months"] + _month_labels, key="pf_entries_month_filter")
            if month_filter != "All months":
                _buy_rows = _buy_rows[pd.to_datetime(_buy_rows["month"], errors="coerce").dt.strftime("%b-%y") == month_filter]
            order_all = _buy_rows.sort_values(["stock", "month"], ascending=[True, False], na_position="last").index
            if "dma200" not in entries.columns:
                entries = entries.copy()
                entries["dma200"] = float("nan")   # 200-day moving average, one value per stock (user-entered)
            editable_cols = [c for c in ("month", "sector", "stock", "qty", "buy", "charges", "gift", "dma200")
                             if c in entries.columns]
            base = entries.loc[order_all, editable_cols].copy()

            def _lot_sale_info(lot_idx):
                hits = lot_sales.get(lot_idx, [])
                if not hits:
                    return pd.NaT, float("nan"), 0.0
                sold = sum(h["qty"] for h in hits)
                months = [h["month"] for h in hits if pd.notna(h["month"])]
                month = max(months) if months else pd.NaT
                price = (hits[0]["price"] if len(hits) == 1
                         else sum(h["qty"] * h["price"] for h in hits) / sold if sold else float("nan"))
                return month, price, sold

            info = [_lot_sale_info(i) for i in order_all]
            base["sale_date"] = pd.to_datetime([x[0] for x in info], errors="coerce")
            base["sale_price"] = [x[1] for x in info]
            base["sold"] = [x[2] for x in info]

            order = base.index
            # Column order: lot details, then the sale (date, price), 200 DMA, sold qty, charges/gift,
            # gifting, and Remove last.
            _first = [c for c in ("month", "sector", "stock", "qty", "buy") if c in base.columns]
            _after = [c for c in ("charges", "gift") if c in base.columns]
            grid = base[_first + ["sale_date", "sale_price", "dma200", "sold"] + _after].copy()
            # Gift shares to another user: pick the recipient (and optionally a quantity) on the row.
            _gift_users = {u["name"]: u["slug"] for u in state.users() if u["slug"] != state.current_user()}
            grid["gift_to"] = pd.Series([None] * len(grid), index=grid.index, dtype="object")
            grid["gift_qty"] = pd.Series([float("nan")] * len(grid), index=grid.index, dtype="float64")
            grid["Remove"] = False
            sector_options = sorted(set(COMMON_SECTORS) | set(entries["sector"].dropna().astype(str))) if "sector" in entries.columns else COMMON_SECTORS
            edited = st.data_editor(
                grid, hide_index=True, width="stretch", height=min(len(grid) + 1, 14) * 35 + 3,
                key=f"portfolio_list_{state.version('portfolio_version')}_{abs(hash(tuple(order))) % 100000}",
                column_config={
                    "Remove": st.column_config.CheckboxColumn(help="Tick rows to remove (removes the purchase lot)"),
                    "month": st.column_config.DateColumn("Bought", format="MMM YY"),
                    "sector": st.column_config.SelectboxColumn("Sector", options=sector_options),
                    "stock": st.column_config.TextColumn("Stock"),
                    "qty": st.column_config.NumberColumn("Qty", format="%.0f"),
                    "buy": st.column_config.NumberColumn("Buy price", format="%.2f"),
                    "sale_date": st.column_config.DateColumn("Sale date", format="MMM YY",
                                                             help="Unsold lot: fill with Sale price to book a sale of the "
                                                                  "whole lot. Sold lot: the matched sale's month — edit to correct it."),
                    "sale_price": st.column_config.NumberColumn("Sale price", min_value=0.0, format="%.2f",
                                                                help="Unsold lot: fill with Sale date to book the sale. "
                                                                     "Sold lot: the matched sale's price — edit to correct it."),
                    "sold": st.column_config.NumberColumn("Sold qty", min_value=0.0, format="%.0f",
                                                          help="Editable. Sold lot: change it to correct the sale's quantity, "
                                                               "or set 0 to un-book the sale. Unsold lot: fill it with Sale "
                                                               "date/price to book a partial sale (leave it to sell the whole lot)."),
                    "dma200": st.column_config.NumberColumn(
                        "200 DMA", min_value=0.0, format="%.2f",
                        help="200-day moving average price of the stock — type it in (from your broker/charts). "
                             "One value per stock: editing it on one lot updates every lot of that stock. "
                             "Rule: a close below the 200 DMA is the stop-loss for any trade; for a long-term "
                             "holding it is the prompt to re-read the thesis."),
                    "charges": st.column_config.NumberColumn("Charges", format="%.2f"),
                    "gift": st.column_config.NumberColumn("Gift", format="%.0f"),
                    "gift_to": st.column_config.SelectboxColumn(
                        "Gift to", options=sorted(_gift_users), required=False,
                        help="Pick the family member to gift this lot's shares to, then press Gift shares."),
                    "gift_qty": st.column_config.NumberColumn(
                        "Gift qty", min_value=0.0, format="%.0f",
                        help="Shares to gift from this lot. Leave blank to gift everything still held in the lot."),
                },
            )
            _gt_qty = pd.to_numeric(grid.get("qty"), errors="coerce").fillna(0).sum()
            _gt_cost = (pd.to_numeric(grid.get("qty"), errors="coerce").fillna(0)
                        * pd.to_numeric(grid.get("buy"), errors="coerce").fillna(0)).sum()
            _gt_gift = pd.to_numeric(grid.get("gift"), errors="coerce").fillna(0).sum() if "gift" in grid else 0.0
            _gt_avg_txt = ""
            if stock_filter != "All stocks" and _gt_qty:
                _gt_avg_txt = f" · Avg buy rate {inr(_gt_cost / _gt_qty, 2, prefix='₹')}"
            st.markdown(f"**Grand Total**{'' if stock_filter == 'All stocks' else f' ({stock_filter})'} — "
                        f"{len(grid):,} lot(s) · Qty {_gt_qty:,.0f} · Cost {inr(_gt_cost, prefix='₹')}"
                        + _gt_avg_txt
                        + (f" · Gift {inr(_gt_gift, prefix='₹')}" if _gt_gift else ""))
            r0, r1, r2 = st.columns([1, 1, 2])
            if r0.button("Save changes", type="primary", key="portfolio_save_edits"):
                updated, changed = apply_grid_edits(entries, order, edited, editable_cols)
                changed = list(changed)
                # 200 DMA is one value per stock: copy an edited value to every lot of that stock
                if "dma200" in updated.columns:
                    for pos, idx in enumerate(order):
                        if not cell_changed(grid.iloc[pos]["dma200"], edited.iloc[pos]["dma200"]):
                            continue
                        _stk = str(updated.at[idx, "stock"] or "").strip().upper()
                        _same = updated["stock"].astype(str).str.strip().str.upper() == _stk
                        updated.loc[_same, "dma200"] = pd.to_numeric(
                            pd.Series([edited.iloc[pos]["dma200"]]), errors="coerce").iloc[0]
                        for _i in updated.index[_same]:
                            if _i not in changed:
                                changed.append(_i)
                sale_requests, sale_errors, unbooked_idx = [], [], []
                for pos, idx in enumerate(order):
                    e_sd = edited.iloc[pos]["sale_date"]
                    e_sp = pd.to_numeric(pd.Series([edited.iloc[pos]["sale_price"]]), errors="coerce").iloc[0]
                    e_sold = pd.to_numeric(pd.Series([edited.iloc[pos]["sold"]]), errors="coerce").iloc[0]
                    sd_changed = cell_changed(grid.iloc[pos]["sale_date"], edited.iloc[pos]["sale_date"])
                    sp_changed = cell_changed(grid.iloc[pos]["sale_price"], edited.iloc[pos]["sale_price"])
                    sold_changed = cell_changed(grid.iloc[pos]["sold"], edited.iloc[pos]["sold"])
                    if not (sd_changed or sp_changed or sold_changed):
                        continue
                    stock_name = str(entries.at[idx, "stock"]) if "stock" in entries.columns else "?"
                    lot_qty = pd.to_numeric(pd.Series([entries.at[idx, "qty"]]), errors="coerce").iloc[0]
                    if sold_changed and pd.notna(e_sold) and pd.notna(lot_qty) and float(e_sold) > float(lot_qty) + 1e-9:
                        sale_errors.append(f"{stock_name}: Sold qty ({float(e_sold):g}) cannot exceed the lot's "
                                           f"Qty ({float(lot_qty):g}).")
                        continue
                    hits = lot_sales.get(idx, [])
                    if not hits:
                        if pd.notna(e_sd) and pd.notna(e_sp) and float(e_sp) > 0:
                            # whole lot unless an edited Sold qty asks for a partial sale
                            _book_qty = (float(e_sold) if sold_changed and pd.notna(e_sold) and float(e_sold) > 0
                                         else None)
                            sale_requests.append((idx, pd.Timestamp(e_sd), float(e_sp), _book_qty))
                        elif sold_changed and pd.notna(e_sold) and float(e_sold) > 0:
                            sale_errors.append(f"{stock_name}: also fill **Sale date** and **Sale price** to book "
                                               f"the sale of {float(e_sold):g}.")
                        else:
                            sale_errors.append(f"{stock_name}: fill **both** Sale date and Sale price to book the sale.")
                    elif len(hits) == 1 and sale_lot_count.get(hits[0]["sell_index"], 0) == 1:
                        sell_idx = hits[0]["sell_index"]
                        if sold_changed and pd.notna(e_sold) and float(e_sold) <= 0:
                            unbooked_idx.append(sell_idx)      # Sold qty 0: un-book the sale entirely
                        else:
                            if sold_changed and pd.notna(e_sold) and float(e_sold) > 0:
                                updated.at[sell_idx, "qty"] = float(e_sold)
                                if sell_idx not in changed:
                                    changed.append(sell_idx)
                            if sd_changed and pd.notna(e_sd):
                                updated.at[sell_idx, "month"] = pd.Timestamp(e_sd)
                                if sell_idx not in changed:
                                    changed.append(sell_idx)
                            if sp_changed and pd.notna(e_sp):
                                updated.at[sell_idx, "buy"] = float(e_sp)
                                if sell_idx not in changed:
                                    changed.append(sell_idx)
                    else:
                        sale_errors.append(f"{stock_name}: this lot's sale spans several rows or lots, so it cannot be "
                                           "edited here — correct it in Record a sale → Sales recorded.")
                if sale_errors:
                    for e_ in sale_errors:
                        st.error(e_)
                    st.warning("Nothing was saved — fix (or clear) the sale cells above and press Save changes again.")
                elif not changed and not sale_requests and not unbooked_idx:
                    st.info("No cells were changed.")
                else:
                    for idx in changed:
                        if idx in unbooked_idx:
                            continue
                        if pd.notna(updated.at[idx, "month"]):
                            updated.at[idx, "month"] = pd.Timestamp(updated.at[idx, "month"]).to_period("M").to_timestamp()
                        qty_v = pd.to_numeric(pd.Series([updated.at[idx, "qty"]]), errors="coerce").iloc[0] if "qty" in updated.columns else None
                        price_v = pd.to_numeric(pd.Series([updated.at[idx, "buy"]]), errors="coerce").iloc[0] if "buy" in updated.columns else None
                        if pd.notna(qty_v) and pd.notna(price_v) and "cost" in updated.columns:
                            updated.at[idx, "cost"] = float(qty_v) * float(price_v)
                        if "sector" in updated.columns and pd.notna(updated.at[idx, "sector"]):
                            updated.at[idx, "sector"] = str(updated.at[idx, "sector"]).upper()
                        if "stock" in updated.columns and pd.notna(updated.at[idx, "stock"]):
                            updated.at[idx, "stock"] = str(updated.at[idx, "stock"]).strip().upper()
                    booked, problems = [], []
                    if unbooked_idx:
                        # drop the un-booked sell rows BEFORE any concat renumbers the frame
                        updated = updated.drop(index=[i for i in unbooked_idx if i in updated.index])
                    if sale_requests:
                        held_now, _ = match_sales(updated, method=sale_method)
                        held_by_stock = (held_now.groupby("stock")["qty"].sum().to_dict()
                                         if not held_now.empty else {})
                        pieces = []
                        for idx, sd, sp, book_qty in sale_requests:
                            row = updated.loc[idx]
                            s_stock = str(row.get("stock") or "").strip().upper()
                            s_qty = pd.to_numeric(pd.Series([row.get("qty")]), errors="coerce").iloc[0]
                            if pd.isna(s_qty) or s_qty <= 0:
                                problems.append(f"{s_stock}: the lot has no Qty, so its sale cannot be booked.")
                                continue
                            if book_qty is not None:
                                s_qty = min(float(book_qty), float(s_qty))   # partial sale of this lot
                            avail = float(held_by_stock.get(s_stock, 0.0))
                            if float(s_qty) > avail + 1e-9:
                                problems.append(f"{s_stock}: only {avail:g} held across all lots; this lot's {float(s_qty):g} "
                                                "is already (partly) sold. Use Record a sale for a partial quantity.")
                                continue
                            held_by_stock[s_stock] = avail - float(s_qty)
                            s_month = dt.date(sd.year, sd.month, 1)
                            _lot_buy = pd.to_numeric(pd.Series([row.get("buy")]), errors="coerce").iloc[0]
                            _lot_month = row.get("month")
                            _lot_ref = (f"{pd.Timestamp(_lot_month):%Y-%m}|{float(_lot_buy):.4f}"
                                        if pd.notna(_lot_month) and pd.notna(_lot_buy) else None)
                            res = sale_from_form(s_month, str(row.get("sector") or ""), s_stock, float(s_qty), sp, 0.0,
                                                 lot_ref=_lot_ref)
                            show_messages(res)
                            if res.ok:
                                pieces.append(res.entries)
                                booked.append(s_stock)
                        if problems:
                            for p_ in problems:
                                st.error(p_)
                            st.warning("Nothing was saved — fix the rows above and press Save changes again.")
                            st.stop()
                        if pieces:
                            updated = pd.concat([updated] + pieces, ignore_index=True)
                    updated = updated.reset_index(drop=True)
                    save_portfolio(updated, state.get_meta().get("portfolio_source", "manual entry"))
                    st.session_state["investbook_flash"] = (
                        ([f"Saved edits to {len(changed)} row(s)."] if changed else [])
                        + ([f"Booked {len(booked)} sale(s): {', '.join(booked)} — the sale shows on its lot's row and "
                            "profit booked is on the Dashboard."] if booked else [])
                        + ([f"Un-booked {len(unbooked_idx)} sale(s) (Sold qty set to 0) — the lot is fully held "
                            "again and the profit is off the Dashboard."] if unbooked_idx else []))
                    st.rerun()
            if r1.button("Remove selected", key="portfolio_remove"):
                remove_mask = edited["Remove"].fillna(False).astype(bool).to_numpy()
                if not remove_mask.any():
                    st.info("Tick at least one row first.")
                else:
                    remaining = entries.drop(index=order[remove_mask]).reset_index(drop=True)
                    save_portfolio(remaining if not remaining.empty else None, state.get_meta().get("portfolio_source", ""))
                    st.rerun()
            if not _gift_users:
                st.caption("Gifting needs another user — add one under User management.")
            elif st.button("Gift shares", key="portfolio_gift",
                           help="Moves the shares on rows with a Gift to user into that user's Investment Book."):
                gift_rows = [(pos, idx) for pos, idx in enumerate(order)
                             if str(edited.iloc[pos]["gift_to"] or "").strip() in _gift_users]
                if not gift_rows:
                    st.info("Pick a user in **Gift to** on at least one row first.")
                else:
                    updated = entries.copy()
                    recips: dict = {}
                    gift_errors, gift_log, drop_idx = [], [], []
                    for pos, idx in gift_rows:
                        to_name = str(edited.iloc[pos]["gift_to"]).strip()
                        row = entries.loc[idx]
                        g_stock = str(row.get("stock") or "").strip().upper()
                        lot_qty = float(pd.to_numeric(pd.Series([row.get("qty")]), errors="coerce").fillna(0).iloc[0])
                        sold_q = float(_sold_map.get(idx, 0.0))
                        avail = lot_qty - sold_q
                        g_qty = pd.to_numeric(pd.Series([edited.iloc[pos]["gift_qty"]]), errors="coerce").iloc[0]
                        g_qty = avail if pd.isna(g_qty) or float(g_qty) == 0 else float(g_qty)
                        if avail <= 1e-9:
                            gift_errors.append(f"{g_stock}: nothing left to gift in this lot.")
                            continue
                        if g_qty > avail + 1e-9:
                            gift_errors.append(f"{g_stock}: Gift qty ({g_qty:g}) is more than the {avail:g} still "
                                               "held in this lot.")
                            continue
                        buy_p = float(pd.to_numeric(pd.Series([row.get("buy")]), errors="coerce").fillna(0).iloc[0])
                        res = entry_from_form(row.get("month"), str(row.get("sector") or ""), g_stock,
                                              g_qty, buy_p, round(g_qty * buy_p, 2))
                        if not res.ok:
                            show_messages(res)
                            gift_errors.append(f"{g_stock}: could not create the gifted lot.")
                            continue
                        recips.setdefault(_gift_users[to_name], []).append(res.entries)
                        new_qty = lot_qty - g_qty
                        if new_qty <= 1e-9:
                            drop_idx.append(idx)
                        else:
                            updated.at[idx, "qty"] = new_qty
                            if "cost" in updated.columns:
                                updated.at[idx, "cost"] = new_qty * buy_p
                        gift_log.append({"date": dt.date.today().isoformat(), "stock": g_stock, "qty": g_qty,
                                         "buy": buy_p, "to": to_name,
                                         "bought": f"{pd.Timestamp(row.get('month')):%b-%y}"
                                                   if pd.notna(row.get("month")) else ""})
                    if gift_errors:
                        for e_ in gift_errors:
                            st.error(e_)
                        st.warning("Nothing was gifted — fix the rows above and press Gift shares again.")
                    else:
                        for slug, pieces in recips.items():
                            theirs = state.get_frame("portfolio", slug=slug)
                            combined = pd.concat(([theirs] if theirs is not None and not theirs.empty else [])
                                                 + pieces, ignore_index=True)
                            state.put_frame("portfolio", combined, slug=slug)
                        updated = updated.drop(index=drop_idx).reset_index(drop=True)
                        save_portfolio(updated if not updated.empty else None,
                                       state.get_meta().get("portfolio_source", "manual entry"))
                        state.put_meta({"gifts_out": list(state.get_meta().get("gifts_out", [])) + gift_log})
                        st.session_state["investbook_flash"] = [
                            "Gifted " + "; ".join(f"{g['qty']:g} {g['stock']} to {g['to']}" for g in gift_log)
                            + " — the shares left this book and were added to the recipient's Investment Book "
                              "at the same buy month and price (no profit booked)."]
                        st.rerun()
            _gifts_out = state.get_meta().get("gifts_out", [])
            if _gifts_out:
                with st.popover(f"Gifts given ({len(_gifts_out)})"):
                    st.dataframe(pd.DataFrame(_gifts_out).rename(columns={
                        "date": "Gifted on", "stock": "Stock", "qty": "Qty", "buy": "Buy price",
                        "bought": "Bought", "to": "Gifted to"}), hide_index=True)
            confirm = r2.checkbox("I want to delete every holding for this owner", key="portfolio_confirm")
            if confirm and r2.button("Delete all holdings", key="portfolio_delete_all"):
                save_portfolio(None, "")
                st.rerun()
    # ------------------------------------------------------ open positions ----
    open_remaining, _ = match_sales(entries, method=sale_method)
    open_held = (open_remaining.groupby("stock")
                 .agg(sector=("sector", "first"), qty=("qty", "sum"), cost=("cost", "sum"))
                 .reset_index()) if not open_remaining.empty else pd.DataFrame()
    if not open_held.empty:
        open_held = open_held[pd.to_numeric(open_held["qty"], errors="coerce").fillna(0) > 0]
    if not open_held.empty:
        with st.expander(f"Open positions for {owner} ({len(open_held):,} holdings)", expanded=False):
            st.caption("Everything still held (purchases minus recorded sales), one row per stock, "
                       "sorted by stock; filter by stock or buy month below (the month view shows just that "
                       "month's lots). **Sector is editable** — a change applies to every entry of that stock. "
                       "To close or trim a position, fill **Sell qty** and **Sell price** (and charges if any) on its row and press "
                       "**Record sales / save changes** — a SELL row is added to Entries saved above and the profit booked flows into "
                       "Dashboard Reports → Investments. Tick **Remove** and press **Remove selected** to drop a "
                       "wrongly-held position (its unsold quantity is deleted; sold portions stay).")
            today = dt.date.today()
            _pool = stock_month_filter(open_remaining, key="ib_open_filter")
            open_held = (_pool.groupby("stock")
                         .agg(sector=("sector", "first"), qty=("qty", "sum"), cost=("cost", "sum"))
                         .reset_index()) if not _pool.empty else pd.DataFrame(columns=["stock", "sector", "qty", "cost"])
            open_held = open_held[pd.to_numeric(open_held["qty"], errors="coerce").fillna(0) > 0]
            ogrid = pd.DataFrame({
                "stock": open_held["stock"].astype(str),
                "sector": open_held["sector"].astype(str),
                "qty": pd.to_numeric(open_held["qty"], errors="coerce"),
                "cost": pd.to_numeric(open_held["cost"], errors="coerce"),
                "sell_qty": pd.Series([float("nan")] * len(open_held)),
                "sell_price": pd.Series([float("nan")] * len(open_held)),
                "sell_charges": pd.Series([float("nan")] * len(open_held)),
                "sale_month": pd.Series([pd.Timestamp(today.year, today.month, 1)] * len(open_held)),
            })
            ogrid["avg"] = ogrid["cost"] / ogrid["qty"].where(ogrid["qty"] > 0)
            ogrid = ogrid[["stock", "sector", "qty", "cost", "avg", "sell_qty", "sell_price", "sell_charges", "sale_month"]]
            ogrid["Remove"] = False
            oedited = st.data_editor(
                ogrid, hide_index=True, width="stretch", height=min(len(ogrid) + 1, 14) * 35 + 3,
                disabled=["stock", "qty", "cost", "avg"],
                key=f"open_holdings_{state.version('portfolio_version')}_{len(ogrid)}_{hash(tuple(ogrid['stock'])) & 0xffff}",
                column_config={
                    "Remove": st.column_config.CheckboxColumn(
                        "Remove", help="Tick a wrongly-held position and press 'Remove selected' — the unsold "
                                       "quantity is dropped (sold portions and their booked profit stay)."),
                    "stock": st.column_config.TextColumn("Stock"),
                    "sector": st.column_config.TextColumn("Sector", help="Editable — saved to every entry of this stock."),
                    "qty": st.column_config.NumberColumn("Qty held", format="%.0f"),
                    "cost": st.column_config.NumberColumn("Cost held (₹)", format="%.0f"),
                    "avg": st.column_config.NumberColumn("Avg cost", format="%.2f"),
                    "sell_qty": st.column_config.NumberColumn("Sell qty", min_value=0, format="%.0f"),
                    "sell_price": st.column_config.NumberColumn("Sell price", min_value=0.0, format="%.2f"),
                    "sell_charges": st.column_config.NumberColumn("Charges (₹)", min_value=0.0, format="%.2f"),
                    "sale_month": st.column_config.DateColumn("Sale month", format="MMM YY"),
                },
            )
            _gt_qty = float(pd.to_numeric(ogrid["qty"], errors="coerce").fillna(0).sum())
            _gt_cost = float(pd.to_numeric(ogrid["cost"], errors="coerce").fillna(0).sum())
            _gt_avg = (_gt_cost / _gt_qty) if _gt_qty else 0.0
            st.markdown(f"**Grand Total** — {len(ogrid):,} holding(s) · Qty {_gt_qty:,.0f} · Cost held "
                        f"{inr(_gt_cost, prefix='₹')} · Avg cost {inr(_gt_avg, 2, prefix='₹')}")
            ob0, ob1, _ = st.columns([1.6, 1.2, 1.2])
            if ob1.button("Remove selected", key="open_holdings_remove"):
                rm_rows = oedited[oedited["Remove"].fillna(False).astype(bool)]
                if rm_rows.empty:
                    st.info("Tick **Remove** on at least one row first.")
                else:
                    rm_stocks = {str(x).strip().upper() for x in rm_rows["stock"]}
                    lineage_rem, _ = match_sales(entries, with_lineage=True, method=sale_method)
                    updated = entries.copy()
                    drop_idx, trimmed = [], []
                    for _, lot in lineage_rem.iterrows():
                        if str(lot["stock"]).strip().upper() not in rm_stocks:
                            continue
                        src = lot["src_index"]
                        sold_q = float(lot["sold_qty"]) if pd.notna(lot["sold_qty"]) else 0.0
                        sold_c = float(lot["sold_cost"]) if pd.notna(lot["sold_cost"]) else 0.0
                        if sold_q > 0:
                            updated.at[src, "qty"] = sold_q      # keep only the sold portion
                            updated.at[src, "cost"] = sold_c
                            if "buy" in updated.columns and sold_q > 0:
                                updated.at[src, "buy"] = sold_c / sold_q
                            trimmed.append(str(lot["stock"]))
                        else:
                            drop_idx.append(src)                 # fully unsold lot: delete it
                    if drop_idx:
                        updated = updated.drop(index=drop_idx)
                    updated = updated.reset_index(drop=True)
                    save_portfolio(updated if not updated.empty else None,
                                   state.get_meta().get("portfolio_source", "manual entry"))
                    msg = [f"Removed the open position(s) of: {', '.join(sorted(rm_stocks))}."]
                    if trimmed:
                        msg.append("Partially-sold lots kept their sold portion, so profit already booked is untouched.")
                    st.session_state["investbook_flash"] = msg
                    st.rerun()
            if ob0.button("Record sales / save changes", type="primary", key="open_holdings_sell"):
                # sector edits first: apply to every entry of that stock
                sector_fixed = []
                for pos in range(len(ogrid)):
                    if cell_changed(ogrid.iloc[pos]["sector"], oedited.iloc[pos]["sector"]):
                        s_stock = str(ogrid.iloc[pos]["stock"]).strip().upper()
                        new_sec = str(oedited.iloc[pos]["sector"] or "").strip().upper()
                        if new_sec:
                            entries.loc[entries["stock"].astype(str).str.strip().str.upper() == s_stock, "sector"] = new_sec
                            sector_fixed.append(s_stock)
                if sector_fixed:
                    save_portfolio(entries, state.get_meta().get("portfolio_source", "manual entry"))
                picked = oedited[(pd.to_numeric(oedited["sell_qty"], errors="coerce").fillna(0) > 0)
                                 | (pd.to_numeric(oedited["sell_price"], errors="coerce").fillna(0) > 0)]
                if picked.empty:
                    if sector_fixed:
                        st.session_state["investbook_flash"] = [
                            f"Updated the sector on every entry of: {', '.join(sector_fixed)}."]
                        st.rerun()
                    st.info("Fill Sell qty and Sell price on at least one row first (or change a Sector to save it).")
                else:
                    problems, pending = [], []
                    for _, prow in picked.iterrows():
                        s_qty = pd.to_numeric(pd.Series([prow["sell_qty"]]), errors="coerce").iloc[0]
                        s_price = pd.to_numeric(pd.Series([prow["sell_price"]]), errors="coerce").iloc[0]
                        s_charges = pd.to_numeric(pd.Series([prow["sell_charges"]]), errors="coerce").iloc[0]
                        s_charges = 0.0 if pd.isna(s_charges) else float(s_charges)
                        held_q = float(prow["qty"])
                        if pd.isna(s_qty) or s_qty <= 0 or pd.isna(s_price) or s_price <= 0:
                            problems.append(f"{prow['stock']}: both Sell qty and Sell price must be greater than 0.")
                        elif float(s_qty) > held_q + 1e-9:
                            problems.append(f"{prow['stock']}: you hold {held_q:g}; cannot sell {float(s_qty):g}.")
                        else:
                            s_month = pd.Timestamp(prow["sale_month"]).date() if pd.notna(prow["sale_month"]) else today
                            s_month = dt.date(s_month.year, s_month.month, 1)
                            pending.append((s_month, str(prow["sector"]), str(prow["stock"]), float(s_qty), float(s_price), s_charges))
                    if problems:
                        for p_ in problems:
                            st.error(p_)
                    else:
                        combined, booked = entries, []
                        for s_month, s_sector, s_stock, s_qty, s_price, s_charges in pending:
                            result = sale_from_form(s_month, s_sector, s_stock, s_qty, s_price, s_charges)
                            show_messages(result)
                            if result.ok:
                                combined = pd.concat([combined, result.entries], ignore_index=True)
                                booked.append(s_stock)
                        if booked:
                            save_portfolio(combined, state.get_meta().get("portfolio_source", "manual entry"))
                            st.success(f"Recorded {len(booked)} sale(s): {', '.join(booked)}. "
                                       "The SELL rows are in Entries saved and profit booked is on the Dashboard.")
                            st.rerun()

else:
    st.info("No holdings yet for this owner. Upload a file or add entries with the form.")

# ------------------------------------------------------------ 200 DMA watch ----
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
    watch = _dma.watch_universe(store.load_frame("_shared", "stocks"))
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
               "falling 200 DMA (trend against you). **Put-ready** checks the trend, the location and the calendar "
               "(no results within 30 days); strike, option prices, business and size are still yours to check — "
               "see Learnings → Options checklist → Before any stock put.")
    incl = st.toggle("Include Stocks Management stocks I don't hold (put candidates)", value=True, key="dma_scan_watch")
    universe = sorted(set(held["stock"]) | (set(watch) if incl else set()))
    scan = _dma.scan_table(universe, market, held)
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
        status["put_ready"] = [_dma.put_ready(r) for r in status.to_dict("records")]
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


if entries is not None and not entries.empty:
    _dma_section()

st.page_link("screens/reports.py", label="Go to Dashboard Reports", icon="📊")


# ------------------------------------------------------------- SIP plans ----
sips = normalise_sips(state.get_frame("sips"))
n_active = int((sips["active"] > 0).sum()) if not sips.empty else 0
with st.expander(f"SIP plans — auto-post monthly instalments ({n_active} active)", expanded=False):
    st.caption("Each **active** plan posts one BUY row per month (Cost = amount, sector as set, Qty left blank since the "
               "NAV isn't known here) on its instalment day; months missed while the app was closed are posted on the next "
               "visit. Posted rows carry the marker `SIP` and can be edited like any entry. Add rows with the + below.")
    sip_grid = sips.copy()
    sip_grid["active"] = sip_grid["active"] > 0
    sip_grid["next_due"] = [str(next_due(r) or "—") for _, r in normalise_sips(sips).iterrows()] if not sips.empty else []
    sip_sector_options = sorted(set(COMMON_SECTORS) | set(sips["sector"].dropna().astype(str)))
    edited_sips = st.data_editor(
        sip_grid, hide_index=True, width="stretch", num_rows="dynamic",
        key=f"sip_grid_{state.version('sips_version')}",
        column_config={
            "fund": st.column_config.TextColumn("Fund", required=True, help="e.g. PARAG PARIKH FLEXI CAP FUND"),
            "sector": st.column_config.SelectboxColumn("Sector", options=sip_sector_options, default="MUTUAL FUND"),
            "amount": st.column_config.NumberColumn("Amount (₹/instalment)", min_value=0, step=500, format="%.0f"),
            "day": st.column_config.NumberColumn("Day of month", min_value=1, max_value=31, step=1, format="%.0f"),
            "start_month": st.column_config.DateColumn("Start month", format="MMM YY"),
            "active": st.column_config.CheckboxColumn("Active"),
            "last_applied": st.column_config.DateColumn("Last posted", format="MMM YY", disabled=True),
            "next_due": st.column_config.TextColumn("Next instalment", disabled=True),
        },
    )
    if st.button("Save SIP plans", type="primary", key="sips_save"):
        cleaned = normalise_sips(edited_sips.drop(columns=["next_due"], errors="ignore"))
        bad = cleaned[(cleaned["amount"].isna()) | (cleaned["amount"] <= 0)]
        if not bad.empty:
            st.error("Every plan needs an amount greater than 0.")
        else:
            state.put_frame("sips", cleaned if not cleaned.empty else None)
            state.bump("sips_version")
            st.success(f"Saved {len(cleaned)} SIP plan(s). Due instalments post automatically on the next page load.")
            st.rerun()
