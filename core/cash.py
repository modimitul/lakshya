"""Cash Management data: deposits/withdrawals and the monthly capital ledger.

Two per-owner frames, stored like every other frame (encrypted at rest):

* ``cash_flows``    — Cash deposits & withdrawals. Two parallel lists in one
  table: ``deposit_label | deposit_amount | withdraw_label | withdraw_amount``.
  Labels are kept exactly as typed ("01-Apr", "AUG_2023", "01-Dec-18", …).
* ``cash_monthly``  — Monthly capital deployed, net profit booked and
  withdrawn: ``month | capital | net_profit | withdraw_date | withdrawals``
  (``month`` and ``withdraw_date`` are real dates; ``month`` snaps to the 1st).
  Capital deployed and net profit are filled automatically from the Trading
  Book (monthly capital, and Futures & Options profit) for the months it covers.

Rows keep the order they were entered in; totals are computed on the amounts.
Uploaded workbooks may carry Indian-formatted amounts ("6,40,000", "₹1,65,000",
"(6,500)") — ``parse_amount`` normalises them.
"""

from __future__ import annotations

import io
import re

import pandas as pd

FLOWS_COLUMNS = ["deposit_label", "deposit_amount", "withdraw_label", "withdraw_amount"]
MONTHLY_COLUMNS = ["month", "capital", "net_profit", "withdraw_date", "withdrawals"]

FLOWS_HEADERS = {  # storage column -> header shown in the template / editor
    "deposit_label": "Date",
    "deposit_amount": "Amount",
    "withdraw_label": "Withdraw Month",
    "withdraw_amount": "Withdraw Amt",
}
MONTHLY_HEADERS = {
    "month": "Month",
    "capital": "Capital Deployed",
    "net_profit": "Net Profit",
    "withdraw_date": "Withdrawal Date",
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
    "month": ["month"],
    "capital": ["capital deployed", "capital", "monthly capital deployed", "capital deployed (rs)"],
    "net_profit": ["net profit", "net profit booked", "profit booked", "net profit (rs)"],
    "withdraw_date": ["month 1", "month.1", "withdrawal month", "withdraw month", "withdrawn month",
                      "withdrawal date", "withdraw date"],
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


def parse_label_date(value) -> pd.Timestamp:
    """'01-Dec-18' / '31-Dec-18' / 'AUG_2023' / 'Aug-23' / Excel dates -> Timestamp (NaT if unknown).
    A label without a year (like '01-Apr') cannot be placed and gives NaT."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return pd.NaT
    if isinstance(value, pd.Timestamp):
        return value
    if hasattr(value, "year") and hasattr(value, "month"):
        return pd.Timestamp(value)
    s = str(value).strip()
    if not s or s.lower() in {"nan", "nat", "none"}:
        return pd.NaT
    t = s.replace("_", " ").replace("/", "-")
    for fmt in ("%d-%b-%y", "%d-%b-%Y", "%d-%B-%y", "%d-%B-%Y", "%b %Y", "%B %Y", "%b-%y", "%b-%Y",
                "%Y-%m-%d", "%d-%m-%Y", "%d-%m-%y", "%Y-%m-%d %H:%M:%S"):
        try:
            return pd.Timestamp(pd.to_datetime(t, format=fmt))
        except (ValueError, TypeError):
            continue
    if not re.search(r"\d{2,4}\s*$", t):      # no year at the end -> can't place it
        return pd.NaT
    try:
        return pd.Timestamp(pd.to_datetime(t, dayfirst=True))
    except (ValueError, TypeError):
        return pd.NaT


def normalise_monthly(df: pd.DataFrame | None) -> pd.DataFrame:
    """Any stored/edited monthly frame -> MONTHLY_COLUMNS with real dates, month snapped to
    the 1st, newest month first. Also migrates v3.14 frames (month_label/withdraw_label)."""
    if df is None or df.empty:
        return pd.DataFrame({"month": pd.Series(dtype="datetime64[ns]"), "capital": pd.Series(dtype=float),
                             "net_profit": pd.Series(dtype=float),
                             "withdraw_date": pd.Series(dtype="datetime64[ns]"),
                             "withdrawals": pd.Series(dtype=float)})
    src = df.copy()
    if "month" not in src.columns and "month_label" in src.columns:
        src["month"] = src["month_label"]
    if "withdraw_date" not in src.columns and "withdraw_label" in src.columns:
        src["withdraw_date"] = src["withdraw_label"]
    out = pd.DataFrame(index=src.index)
    out["month"] = pd.to_datetime(src.get("month", pd.Series(index=src.index, dtype=object)).map(parse_label_date),
                                  errors="coerce").dt.to_period("M").dt.to_timestamp()
    for col in ("capital", "net_profit", "withdrawals"):
        out[col] = src[col].map(parse_amount) if col in src.columns else float("nan")
    out["withdraw_date"] = pd.to_datetime(
        src.get("withdraw_date", pd.Series(index=src.index, dtype=object)).map(parse_label_date), errors="coerce")
    keep = out["month"].notna() | out["withdraw_date"].notna() | \
        out[["capital", "net_profit", "withdrawals"]].notna().any(axis=1)
    out = out[keep]
    return out[MONTHLY_COLUMNS].sort_values("month", ascending=False, na_position="last").reset_index(drop=True)


def clean_cash_monthly(raw: pd.DataFrame) -> pd.DataFrame:
    mapping = _map_columns(raw, _MONTHLY_ALIASES)
    picked = pd.DataFrame({col: raw[mapping[col]] for col in MONTHLY_COLUMNS if col in mapping}, index=raw.index)
    return normalise_monthly(picked)


# ------------------------------------------------- auto-fill from Trading Book --
def trading_book_monthly(trades: pd.DataFrame | None, capital: pd.DataFrame | None) -> pd.DataFrame:
    """Per month: capital deployed (Trading Book → Monthly capital, as Dashboard Reports uses it)
    and net profit from Futures & Options trades (the Dashboard's Category = Futures & Options).
    Columns: month, capital, net_profit, has_fno."""
    from .categories import trade_category
    from .metrics import capital_frame, settled_only

    fno = pd.Series(dtype=float)
    tr = None
    if trades is not None and not trades.empty and "month" in trades.columns:
        tr = settled_only(trades.copy())
        if not tr.empty:
            tr["month"] = pd.to_datetime(tr["month"], errors="coerce").dt.to_period("M").dt.to_timestamp()
            cat = tr.apply(trade_category, axis=1)
            f = tr[cat == "Futures & Options"]
            if not f.empty:
                fno = pd.to_numeric(f["gross_profit"], errors="coerce").fillna(0).groupby(f["month"]).sum()
    cap_months: list = []
    if capital is not None and not capital.empty and {"month", "Capital"} <= set(capital.columns):
        c = capital.dropna(subset=["Capital"])
        cap_months = list(pd.to_datetime(c["month"], errors="coerce").dropna().dt.to_period("M").dt.to_timestamp())
    months = sorted(set(cap_months) | set(fno.index))
    if not months:
        return pd.DataFrame(columns=["month", "capital", "net_profit", "has_fno"])
    cap = capital_frame(months, capital, tr)
    out = pd.DataFrame({"month": months})
    out["capital"] = pd.to_numeric(cap["Capital"], errors="coerce").astype(float).values
    out["net_profit"] = out["month"].map(fno).astype(float)
    out["has_fno"] = out["month"].isin(fno.index)
    return out


def merged_monthly(stored: pd.DataFrame | None, auto: pd.DataFrame | None) -> pd.DataFrame:
    """Saved rows + Trading Book figures, newest month first. For a month the Trading Book
    covers, its capital (when entered) and F&O net profit replace the saved values; months
    it does not cover keep what was typed. Adds a read-only 'source' column."""
    base = normalise_monthly(stored)
    base = base.drop_duplicates(subset=["month"], keep="first") if base["month"].notna().any() else base
    base["source"] = "Manual"
    if auto is None or auto.empty:
        return base
    a = auto.set_index("month")
    known = set(base["month"].dropna())
    extra = [m for m in a.index if m not in known]
    if extra:
        base = pd.concat([base, pd.DataFrame({"month": extra, "source": "Manual"})], ignore_index=True)
    for i, m in base["month"].items():
        if pd.isna(m) or m not in a.index:
            continue
        used = False
        cap_v = a.at[m, "capital"]
        if pd.notna(cap_v):
            base.at[i, "capital"] = float(cap_v)
            used = True
        if bool(a.at[m, "has_fno"]):
            base.at[i, "net_profit"] = float(a.at[m, "net_profit"])
            used = True
        if used:
            base.at[i, "source"] = "Trading Book"
    return base.sort_values("month", ascending=False, na_position="last").reset_index(drop=True)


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
        "Month": pd.to_datetime(["2019-02-01", "2019-01-01", "2018-12-01"]),
        "Capital Deployed": [200000, 165000, 165000],
        "Net Profit": [9100, -2340, 6550],
        "Withdrawal Date": pd.to_datetime([None, "2019-01-31", "2018-12-31"]),
        "Cash Withdrawals": [None, None, 6500],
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
    "parse_label_date", "normalise_monthly", "trading_book_monthly", "merged_monthly",
    "flows_totals", "monthly_totals",
]
