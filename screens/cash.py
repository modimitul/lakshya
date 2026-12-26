"""Cash Management: deposits/withdrawals and the monthly capital ledger.

Two datasets, each with a loadable template, an editable grid (add, modify or
delete whole rows) and totals at the bottom. Labels ("01-Apr", "AUG_2023",
"01-Dec-18") are kept exactly as entered; rows stay in the order entered.
"""

import pandas as pd
import streamlit as st

from core import state
from core.columns import data_editor as col_editor
from core.cash import (
    FLOWS_COLUMNS,
    FLOWS_HEADERS,
    MONTHLY_COLUMNS,
    MONTHLY_HEADERS,
    flows_template,
    flows_totals,
    load_cash_workbook,
    merged_monthly,
    monthly_template,
    monthly_totals,
    normalise_monthly,
    parse_amount,
    trading_book_monthly,
)
from core.formatting import inr

owner = state.user_name()
st.title("Cash Management")
st.caption(f"Portfolio owner: **{owner}**. Track the cash you move in and out of the broker account, "
           "and the month-by-month capital deployed, net profit booked and cash withdrawn. "
           "Add, change or delete whole rows in the grids, then press Save.")

for _msg in st.session_state.pop("cash_flash", []):
    st.success(_msg)


def _empty(columns: list[str]) -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype="object" if c.endswith("label") else "float64")
                         for c in columns})


def _normalise(edited: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Editor frame -> storage shape: amounts to float, labels to stripped text,
    all-empty rows dropped."""
    out = pd.DataFrame(index=edited.index)
    for col in columns:
        series = edited[col] if col in edited.columns else pd.Series([None] * len(edited), index=edited.index)
        if col.endswith("label"):
            out[col] = series.map(lambda v: "" if v is None or (isinstance(v, float) and pd.isna(v))
                                  else str(v).strip())
        else:
            out[col] = series.map(parse_amount)
    label_cols = [c for c in columns if c.endswith("label")]
    amount_cols = [c for c in columns if not c.endswith("label")]
    keep = (out[label_cols].apply(lambda s: s.astype(str).str.strip().ne(""), axis=0).any(axis=1)
            | out[amount_cols].notna().any(axis=1))
    return out[keep].reset_index(drop=True)


def _dataset(title: str, caption: str, frame_key: str, columns: list[str], headers: dict,
             template_bytes: bytes, template_name: str, kind: str, totals_line) -> None:
    st.subheader(title)
    st.caption(caption)
    with st.expander("Load from a template (download it, fill it in Excel, upload it back)"):
        c1, c2 = st.columns([1, 2])
        c1.download_button("Download template", data=template_bytes, file_name=template_name,
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           key=f"{frame_key}_template")
        up = c2.file_uploader("Upload the filled template (.xlsx or .csv)",
                              type=["xlsx", "xls", "csv"], key=f"{frame_key}_upload")
        replace = c2.checkbox("Replace what is saved (otherwise rows are appended)",
                              value=True, key=f"{frame_key}_replace")
        if up is not None and c2.button("Import", type="primary", key=f"{frame_key}_import"):
            try:
                parsed = load_cash_workbook(up, kind)
            except Exception as exc:  # noqa: BLE001 - show the reason, keep the app up
                st.error(f"Could not read that file: {exc}")
            else:
                if parsed.empty:
                    st.warning("No rows found — check the column headings against the template.")
                else:
                    current = state.get_frame(frame_key)
                    if not replace and current is not None and not current.empty:
                        parsed = pd.concat([current[columns], parsed], ignore_index=True)
                    state.put_frame(frame_key, parsed)
                    st.session_state.setdefault("cash_flash", []).append(
                        f"Imported {len(parsed):,} row(s) into “{title}”.")
                    st.rerun()

    stored = state.get_frame(frame_key)
    grid = stored[columns].copy() if stored is not None and not stored.empty else _empty(columns)
    column_config = {}
    for col in columns:
        if col.endswith("label"):
            column_config[col] = st.column_config.TextColumn(
                headers[col], help="Any date or month label — kept exactly as you type it "
                                   "(01-Apr, AUG_2023, 01-Dec-18 …).")
        else:
            column_config[col] = st.column_config.NumberColumn(headers[col], format="%.2f")
    edited = col_editor(f"cash_{frame_key}", 
        grid,
        key=f"{frame_key}_editor_{len(grid)}",
        num_rows="dynamic",
        hide_index=True,
        width="stretch",
        column_config=column_config,
    )
    cleaned = _normalise(edited, columns)
    totals_line(cleaned)
    if st.button("Save changes", type="primary", key=f"{frame_key}_save"):
        state.put_frame(frame_key, cleaned if not cleaned.empty else None)
        st.session_state.setdefault("cash_flash", []).append(
            f"Saved {len(cleaned):,} row(s) in “{title}”.")
        st.rerun()


def _flows_totals_line(df: pd.DataFrame) -> None:
    t = flows_totals(df)
    st.markdown(f"**Total** — Deposits {inr(t['deposits'], prefix='₹')} · "
                f"Withdrawals {inr(t['withdrawals'], prefix='₹')} · "
                f"Net cash in {inr(t['net'], prefix='₹')}")


def _monthly_totals_line(df: pd.DataFrame) -> None:
    t = monthly_totals(df)
    st.markdown(f"**Total** — Capital deployed {inr(t['capital'], prefix='₹')} · "
                f"Net profit booked {inr(t['net_profit'], prefix='₹')} · "
                f"Cash withdrawals {inr(t['withdrawals'], prefix='₹')}")


_dataset(
    "Cash deposits & withdrawals",
    "Two parallel lists in one table: money put in (Date, Amount) and money taken out "
    "(Withdraw Month, Withdraw Amt). A row may fill either side or both.",
    "cash_flows", FLOWS_COLUMNS, FLOWS_HEADERS,
    flows_template(), "cash-deposit-withdrawal-template.xlsx", "flows", _flows_totals_line,
)

st.divider()

# ------------------------------------------------- monthly capital ledger ----
def _monthly_dataset() -> None:
    title = "Monthly capital deployed, net profit booked and withdrawn"
    st.subheader(title)
    st.caption("Newest month on top. **Capital Deployed** comes from Trading Book → Monthly capital and "
               "**Net Profit** from your Futures & Options trades (the same figure as Dashboard Reports with "
               "Category = Futures & Options) for every month the Trading Book covers — those rows are marked "
               "*Trading Book* and update by themselves; change the figures in the Trading Book. Older months "
               "keep what you type. Pick **Month** and **Withdrawal Date** from the calendar and enter cash "
               "withdrawn; add, change or delete rows, then press Save. This table also feeds the "
               "Cash withdrawals tab on Dashboard Reports.")
    frame_key = "cash_monthly"
    with st.expander("Load from a template (download it, fill it in Excel, upload it back)"):
        c1, c2 = st.columns([1, 2])
        c1.download_button("Download template", data=monthly_template(), file_name="monthly-capital-template.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           key=f"{frame_key}_template")
        up = c2.file_uploader("Upload the filled template (.xlsx or .csv)",
                              type=["xlsx", "xls", "csv"], key=f"{frame_key}_upload")
        replace = c2.checkbox("Replace what is saved (otherwise rows are appended)",
                              value=True, key=f"{frame_key}_replace")
        if up is not None and c2.button("Import", type="primary", key=f"{frame_key}_import"):
            try:
                parsed = load_cash_workbook(up, "monthly")
            except Exception as exc:  # noqa: BLE001 - show the reason, keep the app up
                st.error(f"Could not read that file: {exc}")
            else:
                if parsed.empty:
                    st.warning("No rows found — check the column headings against the template.")
                else:
                    current = state.get_frame(frame_key)
                    if not replace and current is not None and not current.empty:
                        parsed = normalise_monthly(pd.concat([normalise_monthly(current), parsed],
                                                             ignore_index=True))
                    state.put_frame(frame_key, parsed)
                    st.session_state.setdefault("cash_flash", []).append(
                        f"Imported {len(parsed):,} row(s) into “{title}”.")
                    st.rerun()

    auto = trading_book_monthly(state.get_frame("trades"), state.get_frame("capital"))
    grid = merged_monthly(state.get_frame(frame_key), auto)
    _sig = abs(hash(tuple(grid["month"].astype(str)) + tuple(grid["source"]))) % 100000
    edited = col_editor("cash_monthly_ledger", 
        grid,
        key=f"{frame_key}_editor_{len(grid)}_{_sig}",
        num_rows="dynamic",
        hide_index=True,
        width="stretch",
        disabled=["source"],
        column_config={
            "month": st.column_config.DateColumn("Month", format="DD-MMM-YY",
                                                 help="Any day of the month — it is stored as the 1st."),
            "capital": st.column_config.NumberColumn(
                "Capital Deployed", format="%.2f",
                help="Filled from Trading Book → Monthly capital where entered there."),
            "net_profit": st.column_config.NumberColumn(
                "Net Profit", format="%.2f",
                help="Filled from your Futures & Options trades for months the Trading Book covers."),
            "withdraw_date": st.column_config.DateColumn("Withdrawal Date", format="DD-MMM-YY"),
            "withdrawals": st.column_config.NumberColumn("Cash Withdrawals", format="%.2f"),
            "source": st.column_config.TextColumn("Filled from", help="Trading Book = capital/net profit "
                                                                      "come from the Trading Book automatically."),
        },
    )
    cleaned = normalise_monthly(edited.drop(columns=["source"], errors="ignore"))
    shown = merged_monthly(cleaned, auto)   # what the table and totals really hold after auto-fill
    _monthly_totals_line(shown)
    if st.button("Save changes", type="primary", key=f"{frame_key}_save"):
        state.put_frame(frame_key, cleaned if not cleaned.empty else None)
        st.session_state.setdefault("cash_flash", []).append(f"Saved {len(cleaned):,} row(s) in “{title}”.")
        st.rerun()


_monthly_dataset()
