"""Cash Management data: deposits/withdrawals and the monthly capital ledger.

Two per-owner frames, stored like every other frame (encrypted at rest):

* ``cash_flows``    — Cash deposits & withdrawals. Two parallel lists in one
  table: ``deposit_label | deposit_amount | withdraw_label | withdraw_amount``.
  Labels are kept exactly as typed ("01-Apr", "AUG_2023", "01-Dec-18", …).
* ``cash_monthly``  — Monthly capital deployed, net profit booked and
  withdrawn: ``month_label | capital | net_profit | withdraw_label |
  withdrawals``.

Rows keep the order they were entered in; totals are computed on the amounts.
Uploaded workbooks may carry Indian-formatted amounts ("6,40,000", "₹1,65,000",
"(6,500)") — ``parse_amount`` normalises them.
"""

from __future__ import annotations

import io
import re

import pandas as pd

FLOWS_COLUMNS = ["deposit_label", "deposit_amount", "withdraw_label", "withdraw_amount"]
MONTHLY_COLUMNS = ["month_label", "capital", "net_profit", "withdraw_label", "withdrawals"]

FLOWS_HEADERS = {  # storage column -> header shown in the template / editor
    "deposit_label": "Date",
    "deposit_amount": "Amount",
    "withdraw_label": "Withdraw Month",
    "withdraw_amount": "Withdraw Amt",
}
MONTHLY_HEADERS = {
    "month_label": "Month",
    "capital": "Capital Deployed",
    "net_profit": "Net Profit",
    "withdraw_label": "Withdrawal Month",
    "withdrawals": "Cash Withdrawals",
}

# Upload headers are matched loosely (lower-cased, punctuation collapsed).
_FLOWS_ALIASES = {
    "deposit_label": ["date", "deposit date", "deposit month"],
    "deposit_amount": ["amount", "deposit", "deposit amount", "deposit amt"],
    "withdraw_label": ["withdraw month", "withdrawal month", "withdraw date", "withdrawal date"],
    "withdraw_amount": ["withdraw amt", "withdraw amount", "withdrawal amount", "withdrawal amt",
                        "withdrawal", "withdrawals"],
}
_MONTHLY_ALIASES = {
    "month_label": ["month"],
    "capital": ["capital deployed", "capital", "monthly capital deployed", "capital deployed (rs)"],
    "net_profit": ["net profit", "net profit booked", "profit booked", "net profit (rs)"],
    "withdraw_label": ["month 1", "month.1", "withdrawal month", "withdraw month", "withdrawn month"],
    "withdrawals": ["cash withdrawals", "cash withdrawal", "withdrawals", "withdrawn",
                    "net profit withdrawn", "cash withdrawals (rs)"],
}


# ------------------------------------------------------------------ parsing --
def parse_amount(value) -> float:
    """'6,40,000' / '₹1,65,000' / '(6,500)' / 6500.0 -> float (nan when blank)."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return float("nan")
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if not s or s in {"-", "—", "nan", "NaN", "None"}:
        return float("nan")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()").replace("₹", "").replace("Rs.", "").replace("Rs", "")
    s = s.replace(",", "").replace(" ", "")
    if s.endswith("-"):           # trailing minus, as some exports write it
        neg, s = True, s[:-1]
    if s.startswith("-"):
        neg, s = True, s[1:]
    try:
        out = float(s)
    except ValueError:
        return float("nan")
    return -out if neg else out


def label_text(value) -> str:
    """Keep a date/month label exactly as the user wrote it; real datetimes
    (as Excel often stores them) become dd-Mmm-yy."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    if isinstance(value, pd.Timestamp):
        return "" if pd.isna(value) else value.strftime("%d-%b-%y")
    if hasattr(value, "strftime"):
        return value.strftime("%d-%b-%y")
    s = str(value).strip()
    return "" if s.lower() in {"nan", "nat", "none"} else s


def _norm_header(name) -> str:
    return re.sub(r"[\s_\-./]+", " ", str(name).strip().lower()).strip()


def _map_columns(raw: pd.DataFrame, aliases: dict[str, list[str]]) -> dict[str, str]:
    """Return {storage column -> raw column} honouring duplicate headers
    (pandas renames the second 'Month' to 'Month.1')."""
    taken: set = set()
    out: dict[str, str] = {}
    normed = {col: _norm_header(col) for col in raw.columns}
    for target, names in aliases.items():
        for col, norm in normed.items():
            if col in taken:
                continue
            if norm in names or norm.rstrip("1").strip() in names:
                out[target] = col
                taken.add(col)
                break
    return out


def _clean(raw: pd.DataFrame, columns: list[str], aliases: dict[str, list[str]],
           label_cols: tuple[str, ...], amount_cols: tuple[str, ...]) -> pd.DataFrame:
    mapping = _map_columns(raw, aliases)
    out = pd.DataFrame(index=raw.index)
    for col in columns:
        src = mapping.get(col)
        series = raw[src] if src is not None else pd.Series([None] * len(raw), index=raw.index)
        if col in label_cols:
            out[col] = series.map(label_text)
        else:
            out[col] = series.map(parse_amount)
    # drop rows that carry nothing at all
    has_label = out[list(label_cols)].apply(lambda s: s.astype(str).str.strip().ne("")).any(axis=1)
    has_amount = out[list(amount_cols)].notna().any(axis=1)
    out = out[has_label | has_amount].reset_index(drop=True)
    return out


def clean_cash_flows(raw: pd.DataFrame) -> pd.DataFrame:
    return _clean(raw, FLOWS_COLUMNS, _FLOWS_ALIASES,
                  ("deposit_label", "withdraw_label"), ("deposit_amount", "withdraw_amount"))


def clean_cash_monthly(raw: pd.DataFrame) -> pd.DataFrame:
    return _clean(raw, MONTHLY_COLUMNS, _MONTHLY_ALIASES,
                  ("month_label", "withdraw_label"), ("capital", "net_profit", "withdrawals"))


def load_cash_workbook(file, kind: str) -> pd.DataFrame:
    """Read an uploaded template (xlsx/csv) into the storage shape.
    kind: 'flows' or 'monthly'."""
    name = getattr(file, "name", "") or ""
    if name.lower().endswith(".csv"):
        raw = pd.read_csv(file, dtype=object)
    else:
        raw = pd.read_excel(file, dtype=object)
    return clean_cash_flows(raw) if kind == "flows" else clean_cash_monthly(raw)


# ---------------------------------------------------------------- templates --
def _template_bytes(df: pd.DataFrame, sheet: str) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet)
    return buf.getvalue()


def flows_template() -> bytes:
    sample = pd.DataFrame({
        "Date": ["01-Apr", "15-Jun", "AUG_2023", "DEC_2023"],
        "Amount": ["6,40,000", "1,00,000", "2,50,000", "1,20,000"],
        "Withdraw Month": ["MAY_2023", "SEP_2023", "", ""],
        "Withdraw Amt": ["50,000", "25,000", "", ""],
    })
    return _template_bytes(sample, "Cash Deposit Withdrawal")


def monthly_template() -> bytes:
    sample = pd.DataFrame({
        "Month": ["01-Dec-18", "01-Jan-19", "01-Feb-19"],
        "Capital Deployed": ["1,65,000", "1,65,000", "2,00,000"],
        "Net Profit": ["6,550", "-2,340", "9,100"],
        "Withdrawal Month": ["31-Dec-18", "31-Jan-19", ""],
        "Cash Withdrawals": ["6,500", "", ""],
    })
    return _template_bytes(sample, "Monthly Capital")


# ------------------------------------------------------------------- totals --
def _total(df: pd.DataFrame, col: str) -> float:
    if df is None or df.empty or col not in df:
        return 0.0
    return float(pd.to_numeric(df[col], errors="coerce").fillna(0).sum())


def flows_totals(df: pd.DataFrame) -> dict:
    deposits = _total(df, "deposit_amount")
    withdrawals = _total(df, "withdraw_amount")
    return {"deposits": deposits, "withdrawals": withdrawals, "net": deposits - withdrawals}


def monthly_totals(df: pd.DataFrame) -> dict:
    return {
        "capital": _total(df, "capital"),
        "net_profit": _total(df, "net_profit"),
        "withdrawals": _total(df, "withdrawals"),
    }


__all__ = [
    "FLOWS_COLUMNS", "MONTHLY_COLUMNS", "FLOWS_HEADERS", "MONTHLY_HEADERS",
    "parse_amount", "label_text", "clean_cash_flows", "clean_cash_monthly",
    "load_cash_workbook", "flows_template", "monthly_template",
    "flows_totals", "monthly_totals",
]
