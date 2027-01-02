"""Run with:  pytest -q"""

import pandas as pd
import pytest

from core.formatting import inr, pct
from core.metrics import capital_frame, monthly_summary, months_in
from core.parse import clean, empty_manual_frame, from_manual


def test_inr_indian_grouping():
    assert inr(3700000) == "37,00,000"
    assert inr(83353) == "83,353"
    assert inr(-48512) == "-48,512"
    assert inr(100) == "100"
    assert inr(2.25, 2) == "2.25"
    assert inr(None) == "—"
    assert inr(float("nan")) == "—"
    assert inr(1500000, prefix="₹") == "₹15,00,000"


def test_pct():
    assert pct(2.2533) == "2.25"
    assert pct(None) == "—"


def test_clean_derives_sheet_formulas():
    raw = pd.DataFrame({
        "Buy Date": ["2026-04-06"],
        "STOCK": ["TCS"],
        "QTY": [350],
        "Buy": [52.13],
        "Sell": [58.88],
        "Brokerage & Other Charges": [None],
        "Margin": [48000],
        "Lot": [2],
    })
    result = clean(raw)
    assert result.ok
    row = result.trades.iloc[0]
    assert row["cost_value"] == pytest.approx(18245.5)
    assert row["sale_value"] == pytest.approx(20608)
    assert row["pl"] == pytest.approx(2362.5)
    assert row["gross_profit"] == pytest.approx(2362.5)
    assert row["inv_amount"] == 96000
    assert row["roi"] == pytest.approx(2.4609375)
    assert row["month"] == pd.Timestamp("2026-04-01")


def test_clean_handles_excel_errors_and_blank_rows():
    raw = pd.DataFrame({
        "Month": ["2026-04-01", "2026-04-01", None, None],
        "STOCK": ["TCS", "INFY", None, None],
        "Gross Profit": [100, "#NUM!", 0, 0],   # formula rows evaluate to 0 on blanks
        "ROI": ["#DIV/0!", 5, 0, 0],
    })
    result = clean(raw)
    assert result.ok
    assert len(result.trades) == 2
    assert result.trades["gross_profit"].tolist() == [100, 0]
    assert any("blank rows" in n for n in result.notes)


def test_non_month_periods_are_excluded_not_misfiled():
    raw = pd.DataFrame({
        "Buy Date": ["2026-04-06", "2025-07-01"],
        "Month": ["2026-04-01", "YEAR 2026"],
        "STOCK": ["TCS", "SOME FUND"],
        "Gross Profit": [500, 900],
    })
    result = clean(raw)
    assert len(result.trades) == 1
    assert len(result.excluded) == 1
    assert result.excluded.iloc[0]["period_label"] == "YEAR 2026"


def test_blank_month_falls_back_to_buy_date():
    raw = pd.DataFrame({
        "Buy Date": ["2026-11-03"],
        "Month": [None],
        "STOCK": ["EQUITY SIP"],
        "Gross Profit": [-156.94],
    })
    result = clean(raw)
    assert result.trades.iloc[0]["month"] == pd.Timestamp("2026-11-01")


def test_monthly_summary_matches_pivot():
    trades = pd.DataFrame({
        "month": pd.to_datetime(["2026-04-01", "2026-04-01", "2026-05-01"]),
        "gross_profit": [50000.0, 33353.0, 46846.0],
    })
    cap = capital_frame(months_in(trades))
    cap["Capital"] = pd.Series([3700000, 2800000], dtype="Float64")
    summary = monthly_summary(trades, cap)
    assert summary["Month"].tolist() == ["Apr-26", "May-26"]
    assert summary["Net Profit"].tolist() == [83353.0, 46846.0]
    assert summary["Monthly ROI"].round(2).tolist() == [2.25, 1.67]
    assert summary["Win rate"].tolist() == [100.0, 100.0]


def test_missing_capital_gives_blank_roi():
    trades = pd.DataFrame({"month": pd.to_datetime(["2026-06-01"]), "gross_profit": [10.0]})
    summary = monthly_summary(trades, None)
    assert pd.isna(summary["Monthly ROI"].iloc[0])


def test_manual_grid_roundtrip():
    grid = empty_manual_frame(rows=1)
    grid.loc[0, "Buy Date"] = pd.Timestamp("2026-05-04")
    grid.loc[0, "Stock"] = "INFY"
    grid.loc[0, "Qty"] = 400
    grid.loc[0, "Buy"] = 4.2
    grid.loc[0, "Sell"] = 16
    grid.loc[0, "Margin"] = 50000
    grid.loc[0, "Lot"] = 1
    result = from_manual(grid)
    assert result.ok
    assert result.trades.iloc[0]["gross_profit"] == pytest.approx(4720)
    assert result.trades.iloc[0]["month"] == pd.Timestamp("2026-05-01")


def test_empty_manual_grid_errors():
    result = from_manual(empty_manual_frame(rows=3))
    assert not result.ok and result.errors


# ------------------------------------------------------------- portfolio ----
def test_portfolio_sample_rows_with_text_months_and_indian_commas():
    from core.portfolio import clean_portfolio, holdings, sector_allocation, filter_entries
    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Jul-23", "Jan-22", "Sep-23"],
        "SECTORS": ["CHEMICALS", "CHEMICALS", "RETAIL", "BANKS"],
        "STOCK": ["SRF", "CLEAN", "DMART", "KOTAKBANK"],
        "QTY": [50, 230, 100, 400], "BUY": [2179.17, 990.5, 3660.44, 337.89],
        "COST": ["1,08,959", "2,27,815", "3,66,044", "1,35,156"],
        "% Investment": [1, 3, 5, 2], "GIFT AMOUNT": [None, None, "3,66,044", None],
    })
    result = clean_portfolio(raw)
    assert result.ok and not result.errors
    assert result.entries["month"].dt.strftime("%b-%y").tolist() == ["Jul-23", "Jul-23", "Jan-22", "Sep-23"]
    assert result.entries["cost"].tolist() == [108959, 227815, 366044, 135156]
    assert result.entries["gift"].tolist() == [0, 0, 366044, 0]
    h = holdings(result.entries)
    assert h.iloc[0]["Stock"] == "DMART" and h["% Investment"].sum() == pytest.approx(100)
    assert sector_allocation(result.entries).iloc[0]["Sector"] == "RETAIL"
    assert filter_entries(result.entries, years=[2023])["stock"].tolist() == ["SRF", "CLEAN", "KOTAKBANK"]


def test_portfolio_cost_derived_when_missing():
    from core.portfolio import clean_portfolio
    raw = pd.DataFrame({"MONTH": ["2024-01-01"], "SECTORS": ["IT"], "STOCK": ["INFY"], "QTY": [10], "BUY": [1500]})
    result = clean_portfolio(raw)
    assert result.entries.iloc[0]["cost"] == 15000


# ------------------------------------------------------------ benchmarks ----
def test_seed_reproduces_the_annual_sheet():
    from core.benchmarks import seed_frame, comparison_table, period_label
    b = seed_frame()
    assert len(b) == 55 and b["month"].min() == pd.Timestamp("2022-04-01")
    yearly = b.assign(y=b["month"].dt.year).groupby("y")["Nifty ROI"].sum().round(2)
    assert yearly.loc[2023] == 19.06 and yearly.loc[2024] == 8.99 and yearly.loc[2026] == -11.25
    gold = b.assign(y=b["month"].dt.year).groupby("y")["GOLD BEES"].sum().round(2)
    assert gold.loc[2025] == 55.90
    assert period_label(pd.Series(pd.to_datetime(["2023-03-01", "2023-04-01"])), "financial").tolist() == ["FY 2022-23", "FY 2023-24"]


def test_comparison_table_sums_per_period_and_totals():
    from core.benchmarks import seed_frame, comparison_table
    summary = pd.DataFrame({"month": pd.to_datetime(["2026-03-01", "2026-04-01", "2026-05-01"]), "Monthly ROI": [1.0, 2.25, 1.67]})
    cal = comparison_table(summary, seed_frame(), "calendar", ["Nifty ROI"]).set_index("Period")
    assert cal.loc["2026", "Z ROI%"] == pytest.approx(4.92)
    assert cal.loc["2026", "Nifty ROI"] == pytest.approx(-11.31 + 7.46 - 1.87)   # Mar+Apr+May 2026 only, like for like
    assert list(cal.index) == ["2026", "Grand Total"]
    fin = comparison_table(summary, seed_frame(), "financial", ["Nifty ROI"]).set_index("Period")
    assert fin.loc["FY 2025-26", "Z ROI%"] == pytest.approx(1.0)
    assert fin.loc["FY 2026-27", "Z ROI%"] == pytest.approx(3.92)
    assert fin.loc["Grand Total", "Z ROI%"] == pytest.approx(4.92)


def test_monthly_benchmark_upload_accepts_old_headers_and_merges():
    import io
    from core.benchmarks import load_monthly_file, merge_monthly, seed_frame
    raw = pd.DataFrame({"Row Labels": ["Jan-22", "Apr-22", "Grand Total"], "Nifty ROI%": [-0.08, -9.99, 0], "Gold": [1.1, 2.2, 0]})
    buf = io.BytesIO(); raw.to_csv(buf, index=False); buf.seek(0)
    incoming, errors = load_monthly_file(buf, "b.csv")
    assert not errors and list(incoming.columns) == ["month", "Nifty ROI", "GOLD BEES"]
    merged = merge_monthly(seed_frame(), incoming).set_index("month")
    assert float(merged.loc["2022-01-01", "Nifty ROI"]) == -0.08          # new month added
    assert float(merged.loc["2022-04-01", "Nifty ROI"]) == -9.99          # incoming overwrites
    assert float(merged.loc["2022-04-01", "Nifty BEES ROI"]) == -1.82     # untouched column kept


def test_yearly_summary_financial_year_basis():
    from core.metrics import yearly_summary
    summary = pd.DataFrame({
        "month": pd.to_datetime(["2026-03-01", "2026-04-01"]),
        "Average of Capital": pd.array([1000000, 2000000], dtype="Float64"),
        "Net Profit": [100000.0, 50000.0], "Brokerage": [0.0, 0.0], "Trades": [1, 1],
    })
    fin = yearly_summary(summary, "financial")
    assert fin["Year"].tolist() == ["FY 2025-26", "FY 2026-27"]
    assert fin["Yearly ROI"].round(1).tolist() == [10.0, 2.5]
    assert yearly_summary(summary, "calendar")["Year"].tolist() == [2026]


# ----------------------------------------------------------------- store ----
def test_store_roundtrip(tmp_path, monkeypatch):
    from core import store
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    frame = pd.DataFrame({"month": pd.to_datetime(["2026-04-01"]), "stock": ["TCS"], "gross_profit": [100.5]})
    store.save_frame("user1", "trades", frame)
    back = store.load_frame("user1", "trades")
    assert back["month"].iloc[0] == pd.Timestamp("2026-04-01") and back["gross_profit"].iloc[0] == 100.5
    store.save_frame("user1", "trades", None)
    assert store.load_frame("user1", "trades") is None
    users = store.add_user(store.load_users(), "Priya")
    assert users[-1]["slug"] == "priya" and len(users) == 1
    store.save_users(users)
    assert store.load_users()[-1]["name"] == "Priya"


def test_trade_from_form_matches_sheet_formulas():
    import datetime as dt
    from core.parse import trade_from_form
    r = trade_from_form(buy_date=dt.date(2026, 4, 6), stock="TCS", type="Naked Put Sell", qty=175, buy=52.13,
                        sell=58.88, brokerage=48.5, margin=48000, lot=1)
    row = r.trades.iloc[0]
    assert row["pl"] == pytest.approx(175 * (58.88 - 52.13))
    assert row["gross_profit"] == pytest.approx(row["pl"] - 48.5)
    assert row["roi"] == pytest.approx(row["pl"] / 48000 * 100)


# ---------------------------------------------------- multi-sheet import ----
def _workbook(tmp_path):
    import pandas as pd
    path = tmp_path / "years.xlsx"
    y1 = pd.DataFrame({"Buy Date": ["2025-03-03"], "Month": ["2025-03-01"], "STOCK": ["TCS"], "Gross Profit": [100]})
    y2 = pd.DataFrame({"Buy Date": ["2026-04-06"], "Month": ["2026-04-01"], "STOCK": ["INFY"], "Gross Profit": [200]})
    cap = pd.DataFrame({"Row Labels": ["Mar-25", "Apr-26", "Grand Total"], "Average of Capital": ["10,00,000", "20,00,000", "15,00,000"]})
    with pd.ExcelWriter(path) as w:
        y1.to_excel(w, sheet_name="2025", index=False)
        y2.to_excel(w, sheet_name="2026", index=False)
        cap.to_excel(w, sheet_name="Capital", index=False)
    return path


def test_multi_sheet_import_detects_tabs_and_combines(tmp_path):
    from core.parse import list_sheets, looks_like_trade_sheet, load_trades_multi, dedupe_trades
    path = _workbook(tmp_path)
    with open(path, "rb") as f:
        sheets = list_sheets(f)
        assert [s for s in sheets if looks_like_trade_sheet(f, "years.xlsx", s)] == ["2025", "2026"]
        result = load_trades_multi(f, "years.xlsx", ["2025", "2026"])
    assert result.ok and len(result.trades) == 2
    assert sorted(result.trades["source_sheet"]) == ["2025", "2026"]
    merged, dropped = dedupe_trades(pd.concat([result.trades, result.trades]))
    assert len(merged) == 2 and dropped == 2


def test_capital_sheet_from_pivot(tmp_path):
    from core.parse import load_capital_sheet
    path = _workbook(tmp_path)
    with open(path, "rb") as f:
        cap, errors = load_capital_sheet(f, "years.xlsx", "Capital")
    assert not errors
    assert cap["month"].dt.strftime("%b-%y").tolist() == ["Mar-25", "Apr-26"]
    assert cap["Capital"].tolist() == [1000000, 2000000]


# -------------------------------------------------------------- sql store ----
def test_legacy_csv_is_imported_once(tmp_path, monkeypatch):
    import json
    from core import store
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    store._engines.clear()
    # files exactly as the previous (CSV) version wrote them
    (tmp_path / "jyoti").mkdir()
    pd.DataFrame({"month": ["2026-04-01"], "stock": ["TCS"], "gross_profit": [83353.0]}).to_csv(tmp_path / "jyoti" / "trades.csv", index=False)
    pd.DataFrame({"month": ["2026-04-01"], "Month": ["Apr-26"], "Capital": [3700000]}).to_csv(tmp_path / "jyoti" / "capital.csv", index=False)
    (tmp_path / "jyoti" / "meta.json").write_text(json.dumps({"trades_source": "Book1.xlsx"}))
    (tmp_path / "users.json").write_text(json.dumps([{"slug": "jyoti", "name": "Jyoti"}]))

    assert [{"slug": u["slug"], "name": u["name"]} for u in store.load_users()] == [{"slug": "jyoti", "name": "Jyoti"}]
    trades = store.load_frame("jyoti", "trades")
    assert trades["month"].iloc[0] == pd.Timestamp("2026-04-01") and trades["gross_profit"].iloc[0] == 83353.0
    assert float(store.load_frame("jyoti", "capital")["Capital"].iloc[0]) == 3700000
    assert store.load_json("jyoti", "meta")["trades_source"] == "Book1.xlsx"
    assert (tmp_path / "jyoti.imported").exists() and not (tmp_path / "jyoti").exists()
    assert (tmp_path / "lakshya.db").exists()
    # a second engine start must not re-import or duplicate
    store._engines.clear()
    assert len(store.load_users()) == 1 and len(store.load_frame("jyoti", "trades")) == 1


def test_concurrent_saves_by_two_owners_do_not_clash(tmp_path, monkeypatch):
    import threading
    from core import store
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    store._engines.clear()
    store.save_users([{"slug": "a", "name": "A"}, {"slug": "b", "name": "B"}])
    errors = []

    def writer(slug, value):
        try:
            for i in range(20):
                store.save_frame(slug, "trades", pd.DataFrame({"month": pd.to_datetime(["2026-04-01"]), "stock": [slug], "gross_profit": [value + i]}))
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=("a", 1000)), threading.Thread(target=writer, args=("b", 2000))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert store.load_frame("a", "trades")["gross_profit"].iloc[0] == 1019
    assert store.load_frame("b", "trades")["gross_profit"].iloc[0] == 2019


def test_schema_grows_when_a_frame_adds_a_column(tmp_path, monkeypatch):
    from core import store
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    store._engines.clear()
    store.save_frame("x", "portfolio", pd.DataFrame({"month": pd.to_datetime(["2023-07-01"]), "stock": ["SRF"], "cost": [108959.0]}))
    store.save_frame("y", "portfolio", pd.DataFrame({"month": pd.to_datetime(["2022-01-01"]), "stock": ["DMART"], "cost": [366044.0], "gift": [366044.0]}))
    assert store.load_frame("y", "portfolio")["gift"].iloc[0] == 366044.0
    assert store.load_frame("x", "portfolio")["cost"].iloc[0] == 108959.0  # x is untouched by y's new column


# ----------------------------------------------------------- asset classes ----
def test_asset_class_rules_and_overrides():
    from core.portfolio import clean_portfolio, with_asset_class, asset_class_summary, sector_class_map
    raw = pd.DataFrame({
        "MONTH": ["Jul-23"] * 6,
        "SECTORS": ["CHEMICALS", "ETF", "MF", "DEBT", "GOLD", "FMCG"],
        "STOCK": ["SRF", "NIFTYBEES", "HDFC INNOVATION FUND - DIRECT PLAN", "SGB 2032", "GOLDBEES", "HINDUNILVR"],
        "QTY": [1] * 6, "BUY": [100, 200, 300, 400, 500, 600],
    })
    entries = clean_portfolio(raw).entries
    classified = with_asset_class(entries)
    assert classified.set_index("stock")["asset_class"].to_dict() == {
        "SRF": "Equity", "NIFTYBEES": "ETF", "HDFC INNOVATION FUND - DIRECT PLAN": "Equity MF",
        "SGB 2032": "Debt", "GOLDBEES": "ETF", "HINDUNILVR": "Equity",
    }
    summary = asset_class_summary(classified)
    assert summary["Asset class"].tolist() == ["Equity", "ETF", "Equity MF", "Debt"]
    assert summary["Cost"].tolist() == [700, 700, 300, 400]
    assert sector_class_map(entries, {"GOLD": "Debt"})["GOLD"] == "Debt"
    assert with_asset_class(entries, {"GOLD": "Debt"}).query("stock == 'GOLDBEES'")["asset_class"].iat[0] == "Debt"


# ------------------------------------------------------------------ yearly ----
def test_yearly_summary_matches_the_year_labels_pivot():
    from core.metrics import yearly_summary, yearly_with_total
    # two years; 2026 has one month without capital, which must still count toward profit
    summary = pd.DataFrame({
        "month": pd.to_datetime(["2025-11-01", "2025-12-01", "2026-01-01", "2026-02-01", "2026-03-01"]),
        "Average of Capital": pd.array([2500000, 3050000, 1500000, 2175000, None], dtype="Float64"),
        "Net Profit": [200000.0, 229984.0, 100000.0, 200000.0, 108224.0],
        "Brokerage": [1000.0, 1000.0, 500.0, 500.0, 500.0],
        "Trades": [10, 12, 8, 9, 7],
    })
    y = yearly_summary(summary)
    assert y["Year"].tolist() == [2025, 2026]
    assert y["Investments"].tolist() == [2775000.0, 1837500.0]
    assert y["Net Profit"].tolist() == [429984.0, 408224.0]
    assert [round(v) for v in y["Yearly ROI"]] == [15, 22]          # 429984/2775000, 408224/1837500
    t = yearly_with_total(y)
    assert t.iloc[-1]["Year"] == "Grand Total"
    assert t.iloc[-1]["Investments"] == pytest.approx((2775000 + 1837500) / 2)
    assert t.iloc[-1]["Net Profit"] == pytest.approx(838208.0)
    assert t.iloc[-1]["Yearly ROI"] == pytest.approx((y["Yearly ROI"].iloc[0] + y["Yearly ROI"].iloc[1]) / 2)


# ----------------------------------------------------------- charge entries ----
def test_charge_entries_are_not_trades_but_still_cost_money():
    from core.metrics import monthly_summary, kpis, breakdown, charge_mask
    raw = pd.DataFrame({
        "Buy Date": ["2026-04-01", "2026-04-02", "2026-04-03", "2026-04-04", "2026-04-05"],
        "Month": ["2026-04-01"] * 5,
        "STOCK": ["TCS", "EQUITY SIP", "EQUITY SIP", "TCS", "INFY"],
        "Strike Price": [3400, "BROKERAGE", "DP Charges", "FUTURE", 1500],
        "TYPE": ["Naked Put Sell", "Equity", "Equity", "FUTURE Long", "Naked Put Sell"],
        "QTY": [175, 1, 1, 175, 400], "Buy": [52.13, 0, 0, 2325, 20], "Sell": [58.88, 0, 0, 2335, 15],
        "Brokerage & Other Charges": [48.5, 240.82, 15.34, 60, 40],
    })
    result = clean(raw)
    t = result.trades
    assert t["entry_kind"].tolist() == ["trade", "charge", "charge", "trade", "trade"]
    assert t["strike_label"].tolist()[1:4] == ["BROKERAGE", "DP CHARGES", "FUTURE"]
    assert any("charge entries" in n for n in result.notes)
    summary = monthly_summary(t)
    assert summary["Trades"].iat[0] == 3 and summary["Charges"].iat[0] == 2
    assert summary["Net Profit"].iat[0] == pytest.approx(t["gross_profit"].sum())      # charges still cost money
    k = kpis(summary, t)
    assert k["win_rate"] == pytest.approx(2 / 3 * 100) and k["trades"] == 3 and k["charges"] == 2
    assert t["type"].tolist() == ["Naked Put Sell", "Brokerages", "Brokerages", "FUTURE Long", "Naked Put Sell"]
    assert pd.isna(t["strike"].iloc[1]) and pd.isna(t["strike"].iloc[2])      # strike cleared on charge rows
    by_type = breakdown(t, "type").set_index("Type")
    assert by_type.loc["Brokerages", "Trades"] == 0 and by_type.loc["Brokerages", "Net Profit"] < 0
    assert by_type.loc["Naked Put Sell", "Bias"] == "🐂 Bull"
    # data saved before entry_kind existed is classified structurally
    legacy = t.drop(columns=["entry_kind", "strike_label"])
    assert charge_mask(legacy).tolist() == [False, True, True, False, False]


# ------------------------------------------------------------ sales / CAGR ----
def test_fifo_sale_matching_profit_roi_cagr():
    from core.portfolio import clean_portfolio, match_sales, sales_summary, holdings
    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Jan-24", "Mar-26", "Jan-22"], "SECTORS": ["CHEMICALS", "CHEMICALS", "CHEMICALS", "RETAIL"],
        "STOCK": ["SRF", "SRF", "SRF", "DMART"], "QTY": [50, 30, 60, 100], "BUY": [2000, 2500, 3000, 3660.44],
        "SIDE": ["BUY", "BUY", "SELL", "BUY"], "CHARGES": [None, None, 100, None],
    })
    entries = clean_portfolio(raw).entries
    assert entries["side"].tolist() == ["buy", "buy", "sell", "buy"]
    remaining, sales = match_sales(entries)
    sale = sales.iloc[0]
    assert sale["cost"] == pytest.approx(50 * 2000 + 10 * 2500)          # oldest lots first
    assert sale["sale_value"] == pytest.approx(60 * 3000 - 100)
    assert sale["profit"] == pytest.approx(54900) and sale["roi"] == pytest.approx(43.92)
    assert sale["years"] == pytest.approx((100000 * 32 / 12 + 25000 * 26 / 12) / 125000)
    assert sale["cagr"] == pytest.approx(((179900 / 125000) ** (1 / sale["years"]) - 1) * 100)
    held = holdings(remaining).set_index("Stock")
    assert held.loc["SRF", "Qty"] == 20 and held.loc["SRF", "Cost"] == 50000
    assert held.loc["DMART", "Qty"] == 100
    assert sales_summary(sales)["profit"] == pytest.approx(54900)


def test_trading_cagr_kpi_and_benchmark_cagr_table():
    from core.metrics import cagr_from_monthly, monthly_summary, kpis
    from core.benchmarks import seed_frame, cagr_table
    assert cagr_from_monthly(pd.Series([1.0] * 12)) == pytest.approx((1.01 ** 12 - 1) * 100)
    assert cagr_from_monthly(pd.Series([2.0] * 6)) == pytest.approx((1.02 ** 12 - 1) * 100)   # annualised
    assert cagr_from_monthly(pd.Series([], dtype=float)) is None
    summary = pd.DataFrame({"month": pd.to_datetime(["2026-04-01", "2026-05-01"]), "Monthly ROI": [2.0, 2.0]})
    cg = cagr_table(summary, seed_frame(), "calendar", ["Nifty ROI"]).set_index("Period")
    assert cg.loc["Overall", "Months"] == 2
    assert cg.loc["Overall", "Z ROI%"] == pytest.approx((1.02 ** 12 - 1) * 100)
    assert cg.loc["Overall", "Nifty ROI"] == pytest.approx(((1.0746 * (1 - 0.0187)) ** 6 - 1) * 100, rel=1e-3)


def test_replace_only_covered_months():
    from core.parse import replace_covered_months
    existing = pd.DataFrame({"month": pd.to_datetime(["2024-04-01", "2024-05-01", "2025-04-01"]), "stock": ["A", "B", "C"], "gross_profit": [1.0, 2.0, 3.0]})
    incoming = pd.DataFrame({"month": pd.to_datetime(["2024-04-01", "2024-04-01"]), "stock": ["A2", "A3"], "gross_profit": [10.0, 11.0]})
    merged, removed, months = replace_covered_months(existing, incoming)
    assert removed == 1 and months == [pd.Timestamp("2024-04-01")]
    assert sorted(merged["stock"]) == ["A2", "A3", "B", "C"]          # Apr-24 replaced; May-24 and Apr-25 kept
    merged2, removed2, _ = replace_covered_months(None, incoming)
    assert removed2 == 0 and len(merged2) == 2


def test_liquid_fund_asset_class_and_fund_sectors():
    from core.portfolio import clean_portfolio, with_asset_class, asset_class_summary, COMMON_SECTORS
    raw = pd.DataFrame({
        "MONTH": ["Jul-23"] * 4,
        "SECTORS": ["LIQUID FUND", "DEBT FUND", "MUTUAL FUND", "ETF"],
        "STOCK": ["PARAG PARIKH LIQUID", "HDFC CORPORATE BOND FUND", "PARAG PARIKH FLEXI CAP", "NIFTYBEES"],
        "QTY": [1] * 4, "BUY": [100, 200, 300, 400],
    })
    classified = with_asset_class(clean_portfolio(raw).entries)
    assert classified.set_index("sector")["asset_class"].to_dict() == {
        "LIQUID FUND": "Liquid Fund", "DEBT FUND": "Debt", "MUTUAL FUND": "Equity MF", "ETF": "ETF",
    }
    assert asset_class_summary(classified)["Asset class"].tolist() == ["ETF", "Equity MF", "Debt", "Liquid Fund"]
    for sector in ("MUTUAL FUND", "DEBT FUND", "LIQUID FUND", "ETF"):
        assert sector in COMMON_SECTORS


def test_yearly_sales_summary_groups_by_sale_year():
    from core.portfolio import clean_portfolio, match_sales, yearly_sales_summary
    raw = pd.DataFrame({
        "MONTH": ["Jan-22", "Jan-23", "Mar-25", "Jun-25", "Feb-26"],
        "SECTORS": ["RETAIL", "RETAIL", "RETAIL", "RETAIL", "RETAIL"],
        "STOCK": ["DMART", "DMART", "DMART", "DMART", "DMART"],
        "QTY": [100, 50, 40, 30, 20], "BUY": [3000, 3500, 4000, 4200, 4500],
        "SIDE": ["BUY", "BUY", "SELL", "SELL", "SELL"], "CHARGES": [None, None, 0, 0, 0],
    })
    _, sales = match_sales(clean_portfolio(raw).entries)
    ysum = yearly_sales_summary(sales).set_index("Year")
    assert list(ysum.index) == [2025, 2026]
    assert ysum.loc[2025, "Sales"] == 2
    # 2025: 70 shares sold FIFO from the 100 @3000 lot
    assert ysum.loc[2025, "Cost"] == pytest.approx(70 * 3000)
    assert ysum.loc[2025, "Profit"] == pytest.approx(40 * 4000 + 30 * 4200 - 70 * 3000)
    assert ysum.loc[2025, "ROI %"] == pytest.approx(ysum.loc[2025, "Profit"] / ysum.loc[2025, "Cost"] * 100)
    # 2026: 20 shares from the remaining 30 @3000
    assert ysum.loc[2026, "Cost"] == pytest.approx(20 * 3000)
    assert ysum.loc[2026, "CAGR %"] is not None


def test_buys_without_quantity_are_never_treated_as_sold():
    from core.portfolio import clean_portfolio, match_sales
    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Jan-22", "Sep-23", "Feb-26"],
        "SECTORS": ["MUTUAL FUND", "RETAIL", "CHEMICALS", "CHEMICALS"],
        "STOCK": ["PP FLEXI CAP SIP", "DMART", "SRF", "SRF"],
        "QTY": [None, 100, 50, 20], "BUY": [None, 3660.44, 2179.17, 2900],
        "COST": [250000, 366044, 108958.5, None],
        "SIDE": ["BUY", "BUY", "BUY", "SELL"], "CHARGES": [None, None, None, 45],
    })
    remaining, sales = match_sales(clean_portfolio(raw).entries)
    held = remaining.set_index("stock")["cost"]
    assert held["PP FLEXI CAP SIP"] == 250000            # qty-less buy survives at full cost
    assert held["DMART"] == 366044                       # untouched lot keeps its exact cost
    assert held["SRF"] == pytest.approx(108958.5 * 30 / 50)
    assert len(remaining) == 3 and len(sales) == 1
    assert sales.iloc[0]["cost"] == pytest.approx(108958.5 * 20 / 50)


# -------------------------------------------------------------- grid edits ----
def test_recompute_trades_after_square_off_edit():
    from core.parse import apply_grid_edits, recompute_trades
    trades = clean(pd.DataFrame({
        "Buy Date": ["2026-04-06", "2026-04-07"], "Month": ["2026-04-01", "2026-04-01"],
        "STOCK": ["TCS", "INFY"], "Strike Price": [3400, 1500], "TYPE": ["Naked Put Sell", "Naked Put Sell"],
        "QTY": [175, 400], "Buy": [52.13, 20.0], "Sell": [0.0, 15.0],
        "Brokerage & Other Charges": [0, 40], "Margin": [48000, 50000], "Lot": [1, 1],
    })).trades
    order = trades.index
    edited = trades.copy()
    edited["sell"] = edited["sell"].astype("float64")
    edited["brokerage"] = edited["brokerage"].astype("float64")   # data_editor returns float columns
    edited.insert(0, "Remove", False)
    edited.at[order[0], "sell"] = 58.88          # square off the open TCS position
    edited.at[order[0], "brokerage"] = 48.5
    updated, changed = apply_grid_edits(trades, order, edited, ["sell", "brokerage", "stock", "qty", "buy"])
    assert changed == [order[0]]
    updated = recompute_trades(updated, changed)
    row = updated.loc[order[0]]
    assert row["pl"] == pytest.approx(175 * (58.88 - 52.13))
    assert row["gross_profit"] == pytest.approx(row["pl"] - 48.5)
    assert row["roi"] == pytest.approx(row["pl"] / 48000 * 100)
    assert row["entry_kind"] == "trade"
    # untouched row keeps its original figures exactly
    assert updated.loc[order[1], "gross_profit"] == trades.loc[order[1], "gross_profit"]


def test_cell_changed_handles_na_dates_and_floats():
    import datetime as dt
    from core.parse import cell_changed
    assert not cell_changed(float("nan"), None)
    assert not cell_changed(pd.NaT, None)
    assert cell_changed(None, 5)
    assert not cell_changed(52.130000001, 52.13)
    assert cell_changed(pd.Timestamp("2026-04-06"), dt.date(2026, 4, 7))
    assert not cell_changed(pd.Timestamp("2026-04-06"), dt.date(2026, 4, 6))
    assert cell_changed("buy", "sell") and not cell_changed("buy", "buy")


def test_match_sales_keeps_buys_without_quantity():
    from core.portfolio import clean_portfolio, match_sales
    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Jan-24", "Mar-26"], "SECTORS": ["RETAIL", "IT", "RETAIL"],
        "STOCK": ["DMART", "TCS", "DMART"], "QTY": [100, None, 100], "BUY": [3000, None, 4000],
        "COST": [300000, 500000, None], "SIDE": ["BUY", "BUY", "SELL"], "CHARGES": [None, None, 0],
    })
    remaining, sales = match_sales(clean_portfolio(raw).entries)
    held = remaining.set_index("stock")
    assert "TCS" in held.index and held.loc["TCS", "cost"] == 500000     # no qty → still a holding
    assert "DMART" not in held.index                                     # fully sold
    assert sales.iloc[0]["cost"] == pytest.approx(300000)


# --------------------------------------------------------------------- SIPs ----
def test_sip_autopost_due_months_and_idempotency():
    import datetime as dt
    from core.sips import empty_sips, apply_due, next_due, normalise_sips
    sips = empty_sips()
    sips.loc[0] = ["Parag Parikh Flexi Cap Fund", None, 10000, 23, pd.Timestamp("2026-09-01"), 1, pd.NaT]
    sips.loc[1] = ["Paused Fund", None, 5000, 1, pd.Timestamp("2026-01-01"), 0, pd.NaT]
    today = dt.date(2026, 11, 10)
    rows, updated, n = apply_due(sips, today)
    assert n == 2                                                   # Sep + Oct; Nov waits for the 23rd
    assert rows["month"].tolist() == [pd.Timestamp("2026-09-01"), pd.Timestamp("2026-10-01")]
    assert rows.iloc[0]["stock"] == "PARAG PARIKH FLEXI CAP FUND"
    assert rows.iloc[0]["sector"] == "MUTUAL FUND" and rows.iloc[0]["cost"] == 10000
    assert rows.iloc[0]["side"] == "buy" and rows.iloc[0]["source_sheet"] == "SIP"
    assert pd.isna(rows.iloc[0]["qty"])                             # NAV unknown
    _, _, n2 = apply_due(updated, today)
    assert n2 == 0                                                  # idempotent
    rows3, _, n3 = apply_due(updated, dt.date(2026, 11, 24))
    assert n3 == 1 and rows3.iloc[0]["month"] == pd.Timestamp("2026-11-01")
    plan = normalise_sips(updated).iloc[0]
    assert next_due(plan, today) == dt.date(2026, 11, 23)


def test_sip_entries_flow_into_portfolio_and_classify_as_equity_mf():
    import datetime as dt
    from core.sips import empty_sips, apply_due
    from core.portfolio import with_asset_class
    sips = empty_sips()
    sips.loc[0] = ["HDFC Innovation Fund", None, 5000, 23, pd.Timestamp("2026-10-01"), 1, pd.NaT]
    rows, _, n = apply_due(sips, dt.date(2026, 11, 10))
    assert n == 1
    classified = with_asset_class(rows)
    assert classified.iloc[0]["asset_class"] == "Equity MF"


def test_remaining_correction_write_back_preserves_sold_portion():
    from core.portfolio import clean_portfolio, match_sales
    raw = pd.DataFrame({"MONTH": ["Jan-22", "Mar-26"], "SECTORS": ["RETAIL", "RETAIL"], "STOCK": ["DMART", "DMART"],
                        "QTY": [100, 20], "BUY": [3000, 4000], "SIDE": ["BUY", "SELL"], "CHARGES": [None, 0]})
    entries = clean_portfolio(raw).entries
    rem, _ = match_sales(entries, with_lineage=True)
    lot = rem.iloc[0]
    assert lot["qty"] == 80 and lot["sold_qty"] == 20 and lot["sold_cost"] == 60000
    # correct the holding down to 50 (e.g. 30 were wrongly on file)
    src = lot["src_index"]
    entries.at[src, "qty"] = lot["sold_qty"] + 50
    entries.at[src, "cost"] = lot["sold_cost"] + 50 * 3000
    rem2, sales2 = match_sales(entries, with_lineage=True)
    assert rem2.iloc[0]["qty"] == 50 and rem2.iloc[0]["cost"] == 150000
    assert sales2.iloc[0]["profit"] == pytest.approx(20 * (4000 - 3000))   # past sale unchanged


def test_open_positions_mask_and_settled_only():
    import pandas as pd
    from core.parse import clean, open_positions_mask
    from core.metrics import monthly_summary, kpis, settled_only

    raw = pd.DataFrame({
        "Month": ["Oct-25", "Oct-25", "Oct-25", "Oct-25"],
        "Buy Date": [pd.Timestamp("2025-10-07"), pd.NaT, pd.Timestamp("2025-10-01"), pd.NaT],
        "Stock": ["TCS", "NIFTY", "INFY", "CHARGES"],
        "Type": ["Naked Call Sell", "Naked Put Sell", "Naked Call Buy", "Brokerages"],
        "Strike Price": [3400, 25000, 1500, None],
        "QTY": [175, 75, 100, None],
        "Buy": [52.13, None, 10.0, None],
        "Sale Date": [pd.Timestamp("2025-10-16"), pd.Timestamp("2025-10-10"), pd.Timestamp("2025-10-28"), pd.NaT],
        "Sell": [58.88, 120.0, 0.0, None],          # INFY expired worthless at 0 WITH a date -> closed
        "Brokerage": [48.5, 0.0, 5.0, 240.0],
    })
    trades = clean(raw).trades
    mask = open_positions_mask(trades)
    by_stock = dict(zip(trades["stock"], mask))
    assert by_stock["NIFTY"] is True or bool(by_stock["NIFTY"])      # buy leg missing -> open
    assert not by_stock["TCS"]                                        # both legs -> settled
    assert not by_stock["INFY"]                                       # zero-price close with date -> settled
    assert not by_stock["CHARGES"]                                    # charges never open

    settled = settled_only(trades)
    assert set(settled["stock"]) == {"TCS", "INFY", "CHARGES"}
    summary = monthly_summary(trades, None)
    k = kpis(summary, trades)
    assert k["trades"] == 2 and k["charges"] == 1                     # NIFTY not counted anywhere
    expected = round(175 * (58.88 - 52.13) - 48.5 + (100 * (0 - 10.0) - 5.0), 2)
    assert round(float(summary["Net Profit"].sum()), 2) == expected    # open NIFTY leg contributes nothing
    assert round(float(pd.to_numeric(summary["Brokerage"], errors="coerce").sum()), 2) == round(48.5 + 5.0 + 240.0, 2)


def test_opening_side_catalogue():
    from core.strategies import opening_side
    assert opening_side("Naked Put Sell") == "sell"
    assert opening_side("Short Strangle") == "sell"
    assert opening_side("FUTURE Short") == "sell"
    assert opening_side("Long Unwinding") == "sell"
    assert opening_side("Naked Call Buy") == "buy"
    assert opening_side("Equity") == "buy"
    assert opening_side("Covered Call") == "buy"
    assert opening_side("Short Covering") == "buy"
    assert opening_side("some unknown thing") == "buy"


def test_sell_first_entry_without_buy_date_groups_by_sale_month():
    import pandas as pd
    from core.parse import trade_from_form, open_positions_mask
    r = trade_from_form(buy_date=None, stock="NIFTY", type="Naked Put Sell", strike=25000,
                        qty=75, buy=0.0, sale_date=pd.Timestamp("2025-11-05").date(), sell=142.0,
                        brokerage=0.0, margin=None, lot=None)
    assert not r.errors, r.errors
    t = r.trades
    assert str(t["month"].iloc[0])[:7] == "2025-11"      # grouped by the sale month
    assert bool(open_positions_mask(t).iloc[0])          # and it is an open position


def test_sharekhan_intraday_template():
    """The second template: no Type / Sale Date / Strike, numeric month, running Gross Profit."""
    import pandas as pd
    from core.parse import clean
    from core.metrics import monthly_summary

    raw = pd.DataFrame({
        "Buy Date": [pd.Timestamp("2026-04-01"), pd.Timestamp("2026-04-01"), pd.Timestamp("2026-04-01"),
                     pd.Timestamp("2026-05-04")],
        "Stock": ["PIDILITIND", "INFY", "EQUITY", "TCS"],
        "Qty": [10, 10, 1, 5],
        "Buy": [1301.43, 1280.33, 0.0, 3300.0],
        "Cost": [13014.30, 12803.30, 0.0, 16500.0],
        "Sell": [1305.87, 1277.87, 0.0, 3349.0],
        "Sale": [13058.70, 12778.70, 0.0, 16745.0],
        "Profit /Loss": [44.40, -24.60, 0.0, 245.0],
        "Brokerage and Other Charges": [None, None, 268.70, None],
        "Gross Profit": [44.40, 19.80, -248.90, -3.90],      # RUNNING total, not per-row
        "NetProfit": [44.40, 19.80, -248.90, -3.90],
        "%ROI": [0.34, -0.19, 0.0, 1.48],
        "month": [4.0, 4.0, 4.0, 5.0],
    })
    res = clean(raw)
    assert not res.errors and len(res.excluded) == 0
    t = res.trades
    # per-row gross profit recomputed from Profit/Loss, not the running column
    by_stock = dict(zip(t["stock"], t["gross_profit"]))
    assert abs(by_stock["INFY"] - (-24.60)) < 0.01
    assert abs(by_stock["EQUITY"] - (-268.70)) < 0.01          # charge row counts against profit
    # numeric month + buy-date year combine; charge row included in its month
    assert t["month"].dt.strftime("%b-%y").tolist() == ["Apr-26", "Apr-26", "Apr-26", "May-26"]
    assert (t["entry_kind"] == "charge").sum() == 1
    assert set(t.loc[t["entry_kind"] == "trade", "type"]) == {"Equity"}
    # intraday: sold rows exit the same day, so nothing is an open position
    from core.parse import open_positions_mask
    assert not open_positions_mask(t).any()
    s = monthly_summary(t, None)
    assert abs(float(s["Net Profit"].sum()) - (44.40 - 24.60 - 268.70 + 245.0)) < 0.01


def test_clean_stock_list():
    import pandas as pd
    from core.parse import clean_stock_list

    raw = pd.DataFrame({
        "Sector": ["it", "Bank", "Chemicals", "", "IT"],
        "Stock Name": ["tcs", "HDFC Bank", "SRF", "  ", "TCS"],
        "Marketcap": ["LARGECAP", "Large cap", "midcap", "Small", "mega"],
    })
    df, errors, warns = clean_stock_list(raw)
    assert not errors
    assert df["stock"].tolist() == ["TCS", "HDFC BANK", "SRF"]          # blank dropped, dup merged
    assert df["sector"].tolist() == ["IT", "BANK", "CHEMICALS"]
    assert df["marketcap"].tolist() == ["Large cap", "Large cap", "Mid cap"]
    assert any("duplicate" in w for w in warns)
    assert any("Marketcap" in w for w in warns)                          # 'mega' not mappable

    bad, errors, _ = clean_stock_list(pd.DataFrame({"Foo": [1]}))
    assert bad is None and errors


def test_lifo_sale_matching():
    import datetime as dt
    import pandas as pd
    from core.portfolio import clean_portfolio, match_sales, sale_from_form

    raw = pd.DataFrame({
        "Month": ["Jan-23", "Jan-25"], "Sector": ["IT", "IT"], "Stock": ["TCS", "TCS"],
        "QTY": [10, 10], "Buy": [3000.0, 4000.0],
    })
    raw["Cost"] = raw["QTY"] * raw["Buy"]
    entries = pd.concat([clean_portfolio(raw).entries,
                         sale_from_form(dt.date(2025, 6, 1), "IT", "TCS", 10, 4500.0, 0.0).entries],
                        ignore_index=True)
    rem_f, sales_f = match_sales(entries, method="fifo")
    assert float(sales_f["cost"].iloc[0]) == 30000.0 and float(sales_f["profit"].iloc[0]) == 15000.0
    rem_l, sales_l = match_sales(entries, method="lifo")
    assert float(sales_l["cost"].iloc[0]) == 40000.0 and float(sales_l["profit"].iloc[0]) == 5000.0
    # LIFO leaves the OLD lot; FIFO leaves the NEW lot
    assert pd.Timestamp(rem_l[pd.to_numeric(rem_l["qty"], errors="coerce") > 0]["month"].iloc[0]).year == 2023
    assert pd.Timestamp(rem_f[pd.to_numeric(rem_f["qty"], errors="coerce") > 0]["month"].iloc[0]).year == 2025
    # LIFO never consumes a lot bought AFTER the sale month
    entries2 = pd.concat([clean_portfolio(raw).entries,
                          sale_from_form(dt.date(2024, 6, 1), "IT", "TCS", 10, 4500.0, 0.0).entries],
                         ignore_index=True)
    _, sales2 = match_sales(entries2, method="lifo")
    assert float(sales2["cost"].iloc[0]) == 30000.0      # only the Jan-23 lot existed by Jun-24


def test_intraday_and_delivery_tabs():
    import pandas as pd
    from core.parse import clean, open_positions_mask

    # Delivery tab: buy years differ from the sale year; numeric Month = SALE month
    delivery = pd.DataFrame({
        "Buy Date": [pd.Timestamp("2021-09-17"), pd.Timestamp("2022-10-03"), pd.Timestamp("2024-05-02")],
        "STOCK": ["LALPATHLAB", "SBICARDS", "TITAN"],
        "QTY": [7, 10, 5],
        "Buy": [4013.4, 891.68, 3400.0],
        "Cost": [28093.8, 8916.8, 17000.0],
        "Sale Date": [pd.Timestamp("2025-08-13"), pd.Timestamp("2025-06-06"), pd.NaT],
        "Sell": [3292.2, 992.01, None],                      # TITAN still held -> open position
        "Sale": [23045.4, 9920.1, None],
        "Profit /Loss": [-5048.4, 1003.3, None],
        "NetProfit": [-5048.4, 1003.3, None],
        "Month": [8.0, 6.0, None],
        "Buy Month": [9.0, 10.0, 5.0],
    })
    res = clean(delivery, sheet_name="Sharekhan 2025 - Delivery")
    assert not res.errors
    t = res.trades
    assert set(t["type"]) == {"Equity Delivery"}
    months = dict(zip(t["stock"], t["month"].dt.strftime("%b-%y")))
    assert months["LALPATHLAB"] == "Aug-25"                  # sale year + numeric month, not the buy year
    assert months["SBICARDS"] == "Jun-25"
    assert months["TITAN"] == "May-24"                       # open row falls back to its buy month
    mask = open_positions_mask(t)
    assert dict(zip(t["stock"], mask))["TITAN"] and int(mask.sum()) == 1
    lal = t[t["stock"] == "LALPATHLAB"].iloc[0]
    assert abs(float(lal["gross_profit"]) - (-5048.4)) < 0.01

    # Intraday tab name drives the Equity Intraday type
    intraday = pd.DataFrame({
        "Buy Date": [pd.Timestamp("2025-04-01")], "Stock": ["LTIM"], "Qty": [5],
        "Buy": [4425.74], "Cost": [22128.7], "Sell": [4434.35], "Sale": [22171.75],
        "Profit /Loss": [43.05], "Gross Profit": [43.05], "NetProfit": [43.05], "month": [4.0],
    })
    res2 = clean(intraday, sheet_name="Sharekhan 2025- Intraday")
    assert set(res2.trades["type"]) == {"Equity Intraday"}
    assert res2.trades["month"].dt.strftime("%b-%y").iloc[0] == "Apr-25"


def test_lot_list_template_with_sector_lookup():
    """A simple per-lot sheet (Buy Date | STOCK | QTY | Buy | Cost) imports, with
    sectors filled from the Stocks Management list and the rest warned into OTHER."""
    import pandas as pd
    from core.portfolio import clean_portfolio, sector_lookup_from_stocks

    raw = pd.DataFrame({
        "Buy Date": ["2021-08-09", "2021-08-12", "2024-01-05"],
        "STOCK": ["BERGEPAINT", "RELAXO", "MYSTERYCO"],
        "QTY": [10, 5, 2],
        "Buy": [812.78, 1000.0, 50.0],
        "Cost": [8127.8, 5000.0, 100.0],
    })
    stocks = pd.DataFrame({"stock": ["BERGEPAINT", "RELAXO"],
                           "sector": ["Paints", "Footwear"],
                           "marketcap": ["Large cap", "Mid cap"], "note": ["", ""]})
    lookup = sector_lookup_from_stocks(stocks)
    assert lookup == {"BERGEPAINT": "PAINTS", "RELAXO": "FOOTWEAR"}

    res = clean_portfolio(raw, sector_lookup=lookup)
    assert not res.errors
    e = res.entries
    assert len(e) == 3
    assert e.loc[e["stock"] == "BERGEPAINT", "sector"].iloc[0] == "PAINTS"
    assert e.loc[e["stock"] == "RELAXO", "sector"].iloc[0] == "FOOTWEAR"
    assert e.loc[e["stock"] == "MYSTERYCO", "sector"].iloc[0] == "OTHER"
    # Buy dates snap to month start
    assert str(e.loc[e["stock"] == "BERGEPAINT", "month"].iloc[0].date()) == "2021-08-01"
    assert abs(e["cost"].sum() - 13227.8) < 0.01
    # the unmapped stock is called out
    assert any("MYSTERYCO" in w for w in res.warnings)
    # note mentions the fill
    assert any("Stocks Management" in n for n in res.notes)


def test_lot_list_template_without_lookup_goes_to_other():
    import pandas as pd
    from core.portfolio import clean_portfolio

    raw = pd.DataFrame({"Buy Date": ["2023-05-02"], "STOCK": ["ABC"], "QTY": [1],
                        "Buy": [10.0], "Cost": [10.0]})
    res = clean_portfolio(raw)
    assert not res.errors
    assert res.entries["sector"].iloc[0] == "OTHER"
    assert any("OTHER" in w for w in res.warnings)


# ------------------------------------------------------------------ v3.14 ----
def test_v314_cash_parse_amount():
    from core.cash import parse_amount
    assert parse_amount("6,40,000") == 640000.0
    assert parse_amount("₹1,65,000") == 165000.0
    assert parse_amount("(6,500)") == -6500.0
    assert parse_amount("-2,340") == -2340.0
    assert parse_amount(6550) == 6550.0
    assert parse_amount("") != parse_amount("")  # nan
    assert parse_amount(None) != parse_amount(None)  # nan


def test_v314_cash_clean_and_totals():
    from core.cash import clean_cash_flows, clean_cash_monthly, flows_totals, monthly_totals
    raw_flows = pd.DataFrame({
        "Date": ["01-Apr", "AUG_2023", None],
        "Amount": ["6,40,000", "2,50,000", None],
        "Withdraw Month": ["MAY_2023", None, None],
        "Withdraw Amt": ["50,000", None, None],
    })
    flows = clean_cash_flows(raw_flows)
    assert len(flows) == 2                              # the all-empty row is dropped
    assert list(flows["deposit_label"]) == ["01-Apr", "AUG_2023"]   # labels kept verbatim
    t = flows_totals(flows)
    assert t["deposits"] == 890000.0 and t["withdrawals"] == 50000.0 and t["net"] == 840000.0

    # duplicate "Month" headers, as the user's template has them (pandas -> Month, Month.1)
    raw_monthly = pd.DataFrame({
        "Month": ["01-Dec-18", "01-Jan-19"],
        "Capital Deployed": ["1,65,000", "1,65,000"],
        "Net Profit": ["6,550", "-2,340"],
        "Month.1": ["31-Dec-18", ""],
        "Cash Withdrawals": ["6,500", None],
    })
    monthly = clean_cash_monthly(raw_monthly)
    # real dates now, newest month first
    assert list(monthly["month"]) == [pd.Timestamp("2019-01-01"), pd.Timestamp("2018-12-01")]
    assert monthly["withdraw_date"].iloc[1] == pd.Timestamp("2018-12-31")
    assert pd.isna(monthly["withdraw_date"].iloc[0])
    mt = monthly_totals(monthly)
    assert mt["capital"] == 330000.0 and mt["net_profit"] == 4210.0 and mt["withdrawals"] == 6500.0


def test_v314_cash_templates_roundtrip(tmp_path, monkeypatch):
    import io
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core.cash import flows_template, load_cash_workbook, monthly_template
    f = io.BytesIO(flows_template()); f.name = "flows.xlsx"
    flows = load_cash_workbook(f, "flows")
    assert not flows.empty and flows["deposit_amount"].iloc[0] == 640000.0
    m = io.BytesIO(monthly_template()); m.name = "monthly.xlsx"
    monthly = load_cash_workbook(m, "monthly")
    assert not monthly.empty and monthly["net_profit"].iloc[1] == -2340.0
    assert monthly["month"].iloc[0] == pd.Timestamp("2019-02-01")          # newest first
    assert monthly["withdrawals"].iloc[2] == 6500.0


def test_v314_session_token(tmp_path, monkeypatch):
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LAKSHYA_SECRET_KEY", "test-secret")
    from core.crypto import make_session_token, verify_session_token
    token = make_session_token("modimitul")
    assert verify_session_token(token) == "modimitul"          # valid for 10 hours
    assert verify_session_token(token[:-2] + "ab") is None     # tampered signature
    assert verify_session_token("garbage") is None
    assert verify_session_token(None) is None
    expired = make_session_token("modimitul", hours=-1)
    assert verify_session_token(expired) is None               # past its 10 hours
    monkeypatch.setenv("LAKSHYA_SECRET_KEY", "other-secret")   # different server key
    assert verify_session_token(token) is None



# ------------------------------------------------------------------ v3.16 ----
def test_v316_parse_label_date_and_migration():
    from core.cash import normalise_monthly, parse_label_date
    assert parse_label_date("01-Dec-18") == pd.Timestamp("2018-12-01")
    assert parse_label_date("31-Dec-18") == pd.Timestamp("2018-12-31")
    assert parse_label_date("AUG_2023") == pd.Timestamp("2023-08-01")
    assert pd.isna(parse_label_date("01-Apr"))              # no year -> can't be placed
    # a v3.14 frame (text labels) migrates to real dates, newest month first
    old = pd.DataFrame({"month_label": ["01-Dec-18", "15-Jan-19"], "capital": [165000.0, 170000.0],
                        "net_profit": [6550.0, -2340.0], "withdraw_label": ["31-Dec-18", ""],
                        "withdrawals": [6500.0, None]})
    new = normalise_monthly(old)
    assert list(new["month"]) == [pd.Timestamp("2019-01-01"), pd.Timestamp("2018-12-01")]   # snapped to the 1st
    assert new["withdraw_date"].iloc[1] == pd.Timestamp("2018-12-31")


def test_v316_auto_fill_from_trading_book():
    from core.cash import merged_monthly, trading_book_monthly
    trades = pd.DataFrame({
        "month": pd.to_datetime(["2025-01-01", "2025-01-01", "2025-02-01", "2025-02-01"]),
        "stock": ["NIFTY", "INFY", "BANKNIFTY", "EQUITY"],
        "type": ["Naked Call Sell", "Equity Intraday", "Iron Condor", "Brokerages"],
        "qty": [50, 10, 15, 1], "buy": [100.0, 1500.0, 200.0, 0.0], "sell": [140.0, 1510.0, 180.0, 0.0],
        "buy_date": pd.to_datetime(["2025-01-02", "2025-01-03", "2025-02-02", "2025-02-28"]),
        "sale_date": pd.to_datetime(["2025-01-09", "2025-01-03", "2025-02-09", "2025-02-28"]),
        "gross_profit": [2000.0, 100.0, -300.0, -50.0],
    })
    capital = pd.DataFrame({"month": pd.to_datetime(["2025-01-01", "2025-03-01"]), "Capital": [500000.0, 600000.0]})
    auto = trading_book_monthly(trades, capital)
    a = auto.set_index("month")
    assert a.at[pd.Timestamp("2025-01-01"), "net_profit"] == 2000.0     # F&O only: equity + charges excluded
    assert a.at[pd.Timestamp("2025-02-01"), "net_profit"] == -300.0
    assert a.at[pd.Timestamp("2025-01-01"), "capital"] == 500000.0
    assert a.at[pd.Timestamp("2025-03-01"), "capital"] == 600000.0      # capital-only month still listed

    stored = pd.DataFrame({"month": pd.to_datetime(["2025-01-01", "2018-12-01"]),
                           "capital": [1.0, 165000.0], "net_profit": [1.0, 6550.0],
                           "withdraw_date": pd.to_datetime(["2025-01-31", "2018-12-31"]),
                           "withdrawals": [1500.0, 6500.0]})
    m = merged_monthly(stored, auto)
    assert list(m["month"]) == sorted(m["month"], reverse=True)          # newest on top
    jan = m[m["month"] == pd.Timestamp("2025-01-01")].iloc[0]
    assert jan["capital"] == 500000.0 and jan["net_profit"] == 2000.0    # Trading Book overrides typed values
    assert jan["withdrawals"] == 1500.0 and jan["source"] == "Trading Book"   # withdrawal kept
    dec = m[m["month"] == pd.Timestamp("2018-12-01")].iloc[0]
    assert dec["capital"] == 165000.0 and dec["source"] == "Manual"      # history untouched
    feb = m[m["month"] == pd.Timestamp("2025-02-01")].iloc[0]
    assert feb["net_profit"] == -300.0 and pd.isna(feb["withdrawals"])


# ------------------------------------------------------------------ v3.19 ----
def test_v319_option_risk_formulas():
    from core.option_risk import position_risk
    # Naked put sold at ₹30 on strike 2200, 225 qty (premium in Sell, Buy still open)
    r = position_risk({"type": "Naked Put Sell", "strike": 2200, "sell": 30.0, "buy": None, "qty": 225})
    assert r["exp_profit"] == 3375.0          # 30 × 225 × 50%
    assert r["stop_loss"] == 60.0             # buy back at 2× premium
    assert r["exp_loss"] == 6750.0            # (60 − 30) × 225
    assert r["breakeven"] == "2,170.00"       # strike − premium
    # settings change the numbers: book at 60%, stop at 3×
    r = position_risk({"type": "Naked Put Sell", "strike": 2200, "sell": 30.0, "qty": 225}, 0.6, 3.0)
    assert r["exp_profit"] == 4050.0 and r["stop_loss"] == 90.0 and r["exp_loss"] == 13500.0
    # Bull put spread recorded on the Buy side (as the app opens it) still uses the filled premium
    r = position_risk({"type": "Bull Put Spread", "strike": 24000, "buy": 40.0, "sell": None, "qty": 75})
    assert r["breakeven"] == "23,960.00" and r["exp_profit"] == 1500.0
    # covered call: strike + premium
    assert position_risk({"type": "Covered Call", "strike": 2300, "sell": 25.0, "qty": 225})["breakeven"] == "2,325.00"
    # short strangle: two breakevens
    assert position_risk({"type": "Short Strangle", "strike": 24000, "sell": 100.0, "qty": 75})["breakeven"] \
        == "23,900.00 / 24,100.00"
    # bought call: stop at half the premium, target premium doubles
    r = position_risk({"type": "Naked Call Buy", "strike": 1500, "buy": 20.0, "qty": 100})
    assert r["stop_loss"] == 10.0 and r["exp_loss"] == 1000.0 and r["exp_profit"] == 2000.0
    assert r["breakeven"] == "1,520.00"
    # futures / ratios / missing premium -> blank
    for row in ({"type": "FUTURE Long", "buy": 22000.0, "qty": 75},
                {"type": "Ratio Spreads", "strike": 100, "sell": 5.0, "qty": 10},
                {"type": "Naked Put Sell", "strike": 100, "qty": 10}):
        b = position_risk(row)
        assert b["breakeven"] == "" and pd.isna(b["exp_profit"]) and pd.isna(b["stop_loss"])


def test_v319_learnings_upgrade_keeps_owner_rows():
    from core.learnings import SEED_VERSION, clean_notes, default_notes, upgrade_learnings
    mine = pd.concat([default_notes(), pd.DataFrame([{
        "date": pd.Timestamp("2026-12-22"), "topic": "My own", "lesson": "Typed by me"}])], ignore_index=True)
    mine = mine.drop(columns=["section"])                     # a v3.18 frame has no section column
    custom_rules = pd.DataFrame([{"category": "Mine", "rule": "Keep", "detail": ""}])
    out, seed = upgrade_learnings({"learnings": pd.DataFrame({"tier": ["x"]}), "learning_notes": mine,
                                   "learning_rules": custom_rules}, 1)
    assert seed == SEED_VERSION
    assert "learnings" not in out and "learning_rules" not in out          # owner's own tables untouched
    assert {"learning_examples", "learning_checklist", "learning_notes", "learning_states"} <= set(out)
    notes = clean_notes(out["learning_notes"])
    assert "Typed by me" in set(notes["lesson"])                            # kept
    assert (notes.loc[notes["topic"] == "Core", "section"] == "Strategy upgrade path").all()   # v1 rows labelled
    assert len(notes) == 7 + 43 + 5                                         # + stock put timing notes
    # running it again adds nothing
    again, _ = upgrade_learnings({"learning_notes": out["learning_notes"], "learning_rules": custom_rules,
                                  "learning_examples": out["learning_examples"],
                                  "learning_checklist": out["learning_checklist"], "learnings": None}, 1)
    assert len(clean_notes(again["learning_notes"])) == 55


# ------------------------------------------------------------------ v3.20 ----
def _closes(values, end="2026-12-24"):
    idx = pd.bdate_range(end=end, periods=len(values))
    return pd.Series(values, index=idx, dtype=float)


def test_v320_compute_dma_below_and_broke_on():
    from core.dma import compute_dma
    # 250 days at 100, then 10 days at 90 -> DMA ~ 99.5, close 90 below it since day 251
    vals = [100.0] * 250 + [90.0] * 10
    r = compute_dma(_closes(vals))
    assert r["dma200"] == round((190 * 100 + 10 * 90) / 200, 2) and r["last_close"] == 90.0
    assert r["below"] is True and r["days_below"] == 10
    assert r["broke_on"] == _closes(vals).index[250]
    assert r["pct_vs_dma"] == round((90 / r["dma200"] - 1) * 100, 2)
    up = compute_dma(_closes([100.0] * 250 + [110.0] * 5))
    assert up["below"] is False and up["days_below"] == 0 and pd.isna(up["broke_on"])
    assert compute_dma(_closes([100.0] * 150)) is None          # fewer than 200 closes


def test_v320_fetch_retries_and_bse_fallback():
    from core.dma import fetch_closes
    calls = []

    def flaky(sym):
        calls.append(sym)
        if len(calls) < 3:
            raise RuntimeError("429 Too Many Requests")
        return _closes([1.0] * 210)

    s, used = fetch_closes("TCS.NS", flaky, backoff=0)
    assert used == "TCS.NS" and len(s) == 210 and calls == ["TCS.NS"] * 3

    def nse_empty(sym):
        return pd.Series(dtype=float) if sym.endswith(".NS") else _closes([5.0] * 210)

    s, used = fetch_closes("ABC.NS", nse_empty, backoff=0)
    assert used == "ABC.BO"


def test_v320_refresh_apply_and_broken_table():
    from core.dma import apply_to_entries, broken_table, default_symbol, refresh
    assert default_symbol("gold bees") == "GOLDBEES.NS"
    prices = {"RELIANCE.NS": [1400.0] * 250 + [1200.0] * 5, "TCS.NS": [2000.0] * 250 + [2600.0] * 5}

    def fake(sym):
        if sym in prices:
            return _closes(prices[sym])
        return pd.Series(dtype=float)

    market = pd.DataFrame({"stock": ["SKIPME"], "symbol": ["-"]})
    mk, summ = refresh(["RELIANCE", "TCS", "NOPE", "SKIPME"], market, fetcher=fake, pause=0,
                       results_fetcher=lambda s: pd.NaT, searcher=lambda q: [])
    assert set(summ["ok"]) == {"RELIANCE", "TCS"} and "NOPE" in summ["failed"] and summ["skipped"] == ["SKIPME"]
    m = mk.set_index("stock")
    assert bool(m.at["RELIANCE", "below"]) and not bool(m.at["TCS", "below"])
    assert "Not found on NSE/BSE" in m.at["NOPE", "status"]

    entries = pd.DataFrame({"stock": ["RELIANCE", "RELIANCE", "TCS", "NOPE"], "qty": [10, 5, 3, 1],
                            "buy": [1300.0, 1350.0, 2100.0, 10.0], "dma200": [None, None, None, 9.5]})
    out, n = apply_to_entries(entries, mk)
    assert n == 3
    assert (out.loc[out["stock"] == "RELIANCE", "dma200"] == m.at["RELIANCE", "dma200"]).all()
    assert out.loc[out["stock"] == "NOPE", "dma200"].iloc[0] == 9.5      # not fetched -> typed value kept
    held = pd.DataFrame({"stock": ["RELIANCE", "TCS"], "sector": ["Energy", "IT"], "qty": [15.0, 3.0],
                         "cost": [19750.0, 6300.0], "avg": [19750 / 15, 2100.0]})
    br = broken_table(held, mk)
    assert list(br["stock"]) == ["RELIANCE"]
    assert br["value"].iloc[0] == 15 * 1200.0 and br["pl"].iloc[0] == 18000.0 - 19750.0
    assert int(br["days_below"].iloc[0]) == 5


def test_v320_daily_job_updates_every_owner(tmp_path, monkeypatch):
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import dma_job, store
    from core.portfolio import clean_portfolio
    users = store.add_user(store.load_users(), "Mitul")
    users = store.add_user(users, "Priya")
    store.save_users(users)
    store.save_frame("mitul", "portfolio", clean_portfolio(pd.DataFrame({
        "Month": ["2025-01-01"], "Sector": ["Energy"], "Stock": ["RELIANCE"], "QTY": [10], "Buy Price": [1300.0]})).entries)
    store.save_frame("priya", "portfolio", clean_portfolio(pd.DataFrame({
        "Month": ["2025-01-01", "2025-02-01"], "Sector": ["Energy", "IT"], "Stock": ["RELIANCE", "TCS"],
        "QTY": [5, 2], "Buy Price": [1250.0, 3000.0]})).entries)

    def fake(sym):
        return _closes([1400.0] * 250 + [1200.0] * 3) if sym.startswith("RELIANCE") else _closes([3500.0] * 260)

    nr = lambda s: pd.NaT  # noqa: E731
    dry = dma_job.run(dry_run=True, fetcher=fake, pause=0, results_fetcher=nr, searcher=lambda q: [])
    assert dry["stocks"] == ["RELIANCE", "TCS"] and store.load_frame("_shared", "market_dma") is None
    assert "dma200" not in store.load_frame("mitul", "portfolio").columns          # dry run saved nothing
    summ = dma_job.run(fetcher=fake, pause=0, results_fetcher=nr, searcher=lambda q: [])
    assert set(summ["ok"]) == {"RELIANCE", "TCS"} and summ["updated_lots"] == {"mitul": 1, "priya": 2}
    assert store.load_frame("priya", "portfolio").set_index("stock").at["TCS", "dma200"] == 3500.0
    again = dma_job.run(fetcher=fake, pause=0, results_fetcher=nr, searcher=lambda q: [])
    assert again["updated_lots"] == {}                                             # idempotent


# ------------------------------------------------------------------ v3.21 ----
def _series_best():          # steady uptrend 100 -> 150, then a 7% pullback, still far above a rising 200 DMA
    import numpy as np
    return list(np.linspace(100, 150, 250)) + [145.0, 142.0, 140.0, 139.5]


def _series_high():
    import numpy as np
    return list(np.linspace(100, 150, 254))


def _series_reclaim(days_above=5):   # flat, a 40-session base below the DMA, then back above
    return [100.0] * 200 + [90.0] * 40 + [105.0] * days_above


def _series_below_falling():
    import numpy as np
    return list(np.linspace(150, 100, 260))


def test_v321_stock_states():
    from core import dma
    st_best = dma.compute_dma(_closes(_series_best()))
    assert st_best["state"] == dma.STATE_BEST and st_best["dma_trend"] == "Rising"
    assert 5 <= st_best["pct_below_high"] <= 12 and st_best["high_52w"] == 150.0
    assert dma.compute_dma(_closes(_series_high()))["state"] == dma.STATE_HIGH
    rec = dma.compute_dma(_closes(_series_reclaim(5)))
    assert rec["state"] == dma.STATE_RECLAIM and rec["days_above"] == 5 and rec["reclaimed"]
    assert rec["above_since"] == _closes(_series_reclaim(5)).index[-5]
    assert dma.compute_dma(_closes(_series_reclaim(1)))["state"] == dma.STATE_FIRST_CLOSE
    bf = dma.compute_dma(_closes(_series_below_falling()))
    assert bf["state"] == dma.STATE_BELOW_FALLING and bf["dma_trend"] == "Falling"
    assert "Skip" in dma.STATE_ADVICE[bf["state"]]


def test_v321_put_ready_and_watch_universe():
    import datetime as dt

    from core import dma
    today = dt.date(2026, 12, 25)
    assert dma.put_ready({"state": dma.STATE_BEST}, today) == "✅ Put-ready"
    assert dma.put_ready({"state": dma.STATE_RECLAIM, "next_results": pd.Timestamp("2027-01-04")}, today) \
        == "Results in 10 day(s) — half size or wait"
    assert dma.put_ready({"state": dma.STATE_BEST, "next_results": pd.Timestamp("2027-02-15")}, today) == "✅ Put-ready"
    assert dma.put_ready({"state": dma.STATE_HIGH}, today) == "—"
    assert dma.put_ready({"state": dma.STATE_BELOW_FALLING}, today) == "—"
    stocks = pd.DataFrame({"stock": ["NIFTY", "GOLDBEES", "RELIANCE", "PIIND", "TINY"],
                           "sector": ["INDEX", "ETF", "ENERGY", "CHEM", "X"],
                           "marketcap": [None, "", "Large cap", "Mid cap", "Small cap"]})
    assert dma.watch_universe(stocks) == ["PIIND", "RELIANCE", "TINY"]


def test_v321_results_date_kept_when_typed_and_job_scans_watchlist(tmp_path, monkeypatch):
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import dma, dma_job, store
    series = {"AAA.NS": _series_best(), "BBB.NS": _series_best()}
    fake = lambda s: _closes(series[s]) if s in series else pd.Series(dtype=float)  # noqa: E731
    yahoo = lambda s: pd.Timestamp("2099-01-20")  # noqa: E731
    market = pd.DataFrame({"stock": ["AAA"], "next_results": [pd.Timestamp("2099-02-02")], "results_source": ["you"]})
    mk, _ = dma.refresh(["AAA", "BBB"], market, fetcher=fake, pause=0, results_fetcher=yahoo,
                        searcher=lambda q: [])
    m = mk.set_index("stock")
    assert m.at["AAA", "next_results"] == pd.Timestamp("2099-02-02") and m.at["AAA", "results_source"] == "you"
    assert m.at["BBB", "next_results"] == pd.Timestamp("2099-01-20") and m.at["BBB", "results_source"] == "Yahoo"
    # the daily job also scans Stocks Management equities nobody holds
    store.save_users(store.add_user(store.load_users(), "Mitul"))
    store.save_frame("_shared", "stocks", pd.DataFrame({"stock": ["AAA", "NIFTY"], "sector": ["X", "INDEX"],
                                                        "marketcap": ["Large cap", None]}))
    summ = dma_job.run(fetcher=fake, pause=0, results_fetcher=lambda s: pd.NaT, searcher=lambda q: [])
    assert summ["stocks"] == ["AAA"] and summ["ok"] == ["AAA"]
    scan = dma.scan_table(["AAA"], store.load_frame("_shared", "market_dma"))
    assert scan["state"].iloc[0] == dma.STATE_BEST and scan["put_ready"].iloc[0] == "✅ Put-ready"
    assert pd.isna(scan["qty"].iloc[0])                                        # not held


# ------------------------------------------------------------------ v3.22 ----
def test_v322_symbol_aliases_and_defaults():
    from core import symbols as sy
    assert sy.alias_symbol("BAJAJ FINANCE") == "BAJFINANCE.NS"
    assert sy.alias_symbol("ASIANPAINTS") == "ASIANPAINT.NS"
    assert sy.alias_symbol("BAJAJ FINSERV") == "BAJAJFINSV.NS"
    assert sy.alias_symbol("Bajaj Holdings & Investment Ltd") == "BAJAJHLDNG.NS"
    assert sy.alias_symbol("BERGERPAINT") == "BERGEPAINT.NS"
    assert sy.alias_symbol("M&M") == "M&M.NS" and sy.alias_symbol("L&T") == "LT.NS"
    assert sy.alias_symbol("SOME UNKNOWN CO") is None
    assert sy.default_symbol("BAJAJ-AUTO") == "BAJAJ-AUTO.NS" and sy.default_symbol("gold bees") == "GOLDBEES.NS"
    assert sy.with_suffix("500325.BO") == "500325.BO" and sy.with_suffix("tcs") == "TCS.NS"
    assert sy.candidates("BAJAJ FINANCE", typed="BAJFINANCE") == ["BAJFINANCE.NS", "BAJAJFINANCE.NS"]


def test_v322_resolve_order_alias_search_listed_and_user():
    from core.dma import resolve_closes
    good = _closes([10.0] * 210)
    calls = []

    def fetch(sym):
        calls.append(sym)
        return good if sym in ok else pd.Series(dtype=float)

    ok = {"BAJFINANCE.NS"}
    c, used, src = resolve_closes("BAJAJ FINANCE", None, False, None, fetch, searcher=lambda q: [])
    assert used == "BAJFINANCE.NS" and src == "alias" and len(c) == 210
    ok = {"XYZCORP.NS"}
    c, used, src = resolve_closes("XYZ CORPORATION", None, False, None, fetch,
                                  searcher=lambda q: ["XYZCORP.NS", "XYZCORP.BO"])
    assert used == "XYZCORP.NS" and src == "search"
    ok = {"MYTICK.NS", "BAJFINANCE.NS"}
    c, used, src = resolve_closes("BAJAJ FINANCE", "MYTICK", False, None, fetch, searcher=lambda q: [])
    assert used == "MYTICK.NS" and src == "Stocks Management"        # the list's ticker wins over the alias
    calls.clear()
    c, used, src = resolve_closes("BAJAJ FINANCE", "WRONG", True, None, fetch, searcher=lambda q: ["BAJFINANCE.NS"])
    assert len(c) == 0 and src == "you" and not any("BAJFINANCE" in x for x in calls)   # user's choice respected


def test_v322_job_fills_stock_list_tickers(tmp_path, monkeypatch):
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import dma_job, store
    store.save_users(store.add_user(store.load_users(), "Mitul"))
    store.save_frame("_shared", "stocks", pd.DataFrame({
        "stock": ["BAJAJ FINANCE", "ASIANPAINTS", "TCS", "NOWHERE LTD"], "sector": ["NBFC", "PAINT", "IT", "X"],
        "marketcap": ["Large cap", "Large cap", "Large cap", "Small cap"], "ticker": ["", "", "", ""]}))
    have = {"BAJFINANCE.NS", "ASIANPAINT.NS", "TCS.NS"}
    fake = lambda s: _closes([100.0] * 220) if s in have else pd.Series(dtype=float)  # noqa: E731
    summ = dma_job.run(fetcher=fake, pause=0, results_fetcher=lambda s: pd.NaT, searcher=lambda q: [])
    assert sorted(summ["ok"]) == ["ASIANPAINTS", "BAJAJ FINANCE", "TCS"]
    assert "NOWHERE LTD" in summ["failed"]
    sl = store.load_frame("_shared", "stocks").set_index("stock")
    assert sl.at["BAJAJ FINANCE", "ticker"] == "BAJFINANCE" and sl.at["ASIANPAINTS", "ticker"] == "ASIANPAINT"
    assert sl.at["TCS", "ticker"] == "TCS" and sl.at["NOWHERE LTD", "ticker"] == ""
    mk = store.load_frame("_shared", "market_dma").set_index("stock")
    assert "Not found on NSE/BSE" in mk.at["NOWHERE LTD", "status"]
    assert mk.at["BAJAJ FINANCE", "symbol_source"] == "alias"
    # next run starts from the list's ticker (one request, no alias guessing)
    calls = []
    def counting(s):
        calls.append(s)
        return fake(s)
    dma_job.run(fetcher=counting, pause=0, results_fetcher=lambda s: pd.NaT, searcher=lambda q: [])
    assert calls.count("BAJFINANCE.NS") == 1 and "BAJAJFINANCE.NS" not in calls


def test_v322_stock_list_upload_ticker_columns():
    from core.parse import clean_stock_list
    df, errs, _ = clean_stock_list(pd.DataFrame({"Sector": ["NBFC"], "Stock Name": ["Bajaj Finance"],
                                                 "Marketcap": ["Large"], "Ticker": ["bajfinance"]}))
    assert not errs and df["ticker"].iloc[0] == "BAJFINANCE" and df["stock"].iloc[0] == "BAJAJ FINANCE"
    df, errs, _ = clean_stock_list(pd.DataFrame({"Stock Name": ["Asian Paints"], "Symbol": ["ASIANPAINT"]}))
    assert not errs and df["stock"].iloc[0] == "ASIAN PAINTS" and df["ticker"].iloc[0] == "ASIANPAINT"
    df, errs, _ = clean_stock_list(pd.DataFrame({"Symbol": ["TCS"]}))          # Symbol alone is still the name
    assert not errs and df["stock"].iloc[0] == "TCS" and df["ticker"].iloc[0] == ""


def test_v322_blank_note_not_nan():
    from core.parse import clean_stock_list
    df, _, _ = clean_stock_list(pd.DataFrame({"Stock Name": ["TCS", "INFY"], "Note": [float("nan"), "core"]}))
    assert list(df["note"]) == ["", "core"]


# ------------------------------------------------------------------ v3.23 ----
def _ohlc(closes, opens=None, highs=None, lows=None, end="2026-12-24"):
    idx = pd.bdate_range(end=end, periods=len(closes))
    c = pd.Series(closes, index=idx, dtype=float)
    o = pd.Series(opens if opens is not None else closes, index=idx, dtype=float)
    h = pd.Series(highs if highs is not None else [max(a, b) + 1 for a, b in zip(o, c)], index=idx, dtype=float)
    lo = pd.Series(lows if lows is not None else [min(a, b) - 1 for a, b in zip(o, c)], index=idx, dtype=float)
    return pd.DataFrame({"Open": o, "High": h, "Low": lo, "Close": c})


def test_v323_candle_streaks_and_breaks():
    from core.dma import compute_candles
    # 12 flat days, then 8 red candles each opening above where it closes and making lower lows
    base_c = [100.0] * 12
    reds_c = [99.0 - i for i in range(8)]
    closes = base_c + reds_c
    opens = base_c + [c + 0.5 for c in reds_c]
    lows = [99.0] * 12 + [c - 0.3 for c in reds_c]
    highs = [101.0] * 12 + [o + 0.2 for o in opens[12:]]
    r = compute_candles(_ohlc(closes, opens, highs, lows))
    assert r["red_streak"] == 8 and r["green_streak"] == 0
    assert r["low_break_days"] == 8 and r["high_break_days"] == 0
    assert r["streak_change_pct"] == round((92.0 / 100.0 - 1) * 100, 2)
    assert r["day_low"] == round(92.0 - 0.3, 2) and r["prev_low"] == round(93.0 - 0.3, 2)
    g = compute_candles(_ohlc([100.0] * 5 + [101.0 + i for i in range(7)], [100.0] * 5 + [100.5 + i for i in range(7)]))
    assert g["green_streak"] == 7 and g["high_break_days"] == 7
    assert pd.isna(compute_candles(pd.Series([1.0, 2.0]))["red_streak"])          # closes only: no candles


def test_v323_fno_largecaps_and_suggestion():
    import datetime as dt

    from core import dma
    sl = pd.DataFrame({"stock": ["TCS", "INFY", "SRF"], "marketcap": ["Large cap", "Large cap", "Mid cap"],
                       "fno": [True, "No", False]})
    trades = pd.DataFrame({"stock": ["INFY", "SRF", "NIFTY"], "type": ["Naked Put Sell", "Equity Intraday", "Iron Condor"]})
    assert dma.fno_stocks(sl, [trades]) == {"TCS", "INFY", "NIFTY"}
    assert dma.large_caps(sl) == {"TCS", "INFY"}
    assert dma.put_ready({"stock": "SRF", "state": dma.STATE_BEST}, fno={"TCS"}) == dma.NOT_FNO
    assert dma.put_ready({"stock": "TCS", "state": dma.STATE_BEST}, fno={"TCS"}) == "✅ Put-ready"
    today = dt.date(2026, 12, 25)
    assert dma.suggestion(None, 100, 90, today)[0] == "Hold"
    assert dma.suggestion({"state": dma.STATE_BELOW_FALLING}, 100, 70, today)[0] == "Exit"
    assert dma.suggestion({"state": dma.STATE_BELOW_FALLING}, 100, 90, today)[0] == "Hold"
    assert dma.suggestion({"state": dma.STATE_BEST}, 100, 120, today)[0] == "Buy"
    assert dma.suggestion({"state": dma.STATE_RECLAIM, "next_results": pd.Timestamp("2027-01-02")}, 100, 120,
                          today)[0] == "Hold"
    assert dma.suggestion({"state": dma.STATE_HIGH}, 100, 150, today) == ("Hold", "At or near the 52-week high — don't chase")


def test_v323_short_history_keeps_ticker_and_cmp_fetch(tmp_path, monkeypatch):
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import dma, dma_job, store
    from core import symbols as sy
    assert sy.alias_symbol("JIO PLATFORM") == "JPL.NS" and sy.alias_symbol("JIO FINANCE") == "JIOFIN.NS"
    assert sy.alias_symbol("HDB FINANCE") == "HDBFS.NS" and sy.alias_symbol("NIFTY") == "^NSEI"
    store.save_users(store.add_user(store.load_users(), "Mitul"))
    store.save_frame("_shared", "stocks", pd.DataFrame({"stock": ["JIO PLATFORM", "TCS"], "marketcap": ["Large cap"] * 2,
                                                        "ticker": ["", ""]}))
    data = {"JPL.NS": _ohlc([1400.0 + i for i in range(40)]), "TCS.NS": _ohlc([3000.0] * 230)}
    fake = lambda s: data.get(s, pd.DataFrame(columns=["Open", "High", "Low", "Close"]))  # noqa: E731
    summ = dma_job.run(fetcher=fake, pause=0, results_fetcher=lambda s: pd.NaT, searcher=lambda q: [])
    assert summ["ok"] == ["TCS"] and summ.get("short") == ["JIO PLATFORM"] and not summ["failed"]
    sl = store.load_frame("_shared", "stocks").set_index("stock")
    assert sl.at["JIO PLATFORM", "ticker"] == "JPL"                    # filled although too new for a 200 DMA
    mk = store.load_frame("_shared", "market_dma").set_index("stock")
    assert "Listed recently: 40 days" in mk.at["JIO PLATFORM", "status"]
    assert mk.at["JIO PLATFORM", "green_streak"] == 0 and mk.at["JIO PLATFORM", "last_close"] == 1439.0
    # current market price uses the ticker already found
    calls = []
    quote = lambda s: (calls.append(s), _ohlc([1450.0, 1461.5]))[1]  # noqa: E731
    new_mk, cs = dma.fetch_cmp(["JIO PLATFORM"], store.load_frame("_shared", "market_dma"), fetcher=quote,
                               searcher=lambda q: [], pause=0)
    assert cs["ok"] == ["JIO PLATFORM"] and calls == ["JPL.NS"]
    assert new_mk.set_index("stock").at["JIO PLATFORM", "cmp"] == 1461.5


def test_v323_stock_list_fno_column():
    from core.parse import clean_stock_list
    df, errs, _ = clean_stock_list(pd.DataFrame({"Stock Name": ["TCS", "NEOGEN"], "F&O": ["Yes", "No"]}))
    assert not errs and list(df["fno"]) == [True, False]


# ------------------------------------------------------------------ v3.24 ----
def test_v324_black_scholes_and_strikes():
    import numpy as np

    from core.option_scan import bs_price, round_strike, strike_step
    S, K, t, s = 100.0, 95.0, 20 / 252, 0.25
    c, p = float(bs_price(S, K, t, s, "call")), float(bs_price(S, K, t, s, "put"))
    assert abs(c - p - (S - K * np.exp(-0.065 * t))) < 1e-9                   # put-call parity
    assert float(bs_price(100, 95, 0, 0.25, "put")) == 0.0 and float(bs_price(90, 95, 0, 0.25, "put")) == 5.0
    assert strike_step(1350) == 20 and strike_step(24000, index=True) == 50
    assert round_strike(1287, 1350, "put") == 1280 and round_strike(1413, 1350, "call") == 1420


def _gbm(mu, sig, n=500, seed=1):
    import numpy as np
    rng = np.random.default_rng(seed)
    r = rng.normal(mu / 252 - 0.5 * sig ** 2 / 252, sig / np.sqrt(252), n)
    return pd.Series(100 * np.exp(np.cumsum(r)), index=pd.bdate_range(end="2026-12-24", periods=n))


def test_v324_backtest_win_rates_and_vol_premium():
    import numpy as np

    from core.option_scan import backtest
    runs = [backtest(_gbm(0.10, 0.28, seed=k), "put", 0.90, 20, 0.5, 2.0, trend_filter=False, iv_premium=0.10)
            for k in range(12)]
    expiry = np.mean([r["expiry_win_rate"] for r in runs])
    with_stop = np.mean([r["win_rate"] for r in runs])
    assert 85 <= expiry <= 95                     # the 90% strike expires worthless about 90% of the time
    assert with_stop < expiry                     # the 2x stop is hit on ordinary moves
    fair = np.mean([backtest(_gbm(0.10, 0.28, seed=k), "put", 0.90, 20, 0.5, 2.0, trend_filter=False,
                             iv_premium=0.0)["expectancy_pct_prem"] for k in range(12)])
    rich = np.mean([r["expectancy_pct_prem"] for r in runs])
    assert rich > fair                            # sellers are paid by the volatility premium
    assert backtest(_gbm(0.1, 0.2, n=150), "put")["trades"] == 0               # too little history


def test_v324_scan_stock_rules():
    import datetime as dt

    from core import dma
    from core.option_scan import scan_stock
    up = _gbm(0.35, 0.22, seed=3)
    row = {"state": dma.STATE_BEST, "dma200": float(up.rolling(200).mean().iloc[-1]), "next_results": pd.NaT}
    r = scan_stock("TCS", up, row, large_cap=True, index=False, iv_premium=0.15, today=dt.date(2026, 12, 25))
    assert r["side"] == "put" and r["strike"] < r["spot"] and r["premium_stop"] == round(r["premium"] * 2, 2)
    assert r["spot_stop"] >= r["strike"]                                      # 200 DMA or strike, whichever first
    if r["strategy"] != "Skip":
        assert r["strategy"].startswith("Naked Put Sell") and r["edge"].startswith(("✅", "🟡"))
    mid = scan_stock("SRF", up, row, large_cap=False, index=False, iv_premium=0.15, today=dt.date(2026, 12, 25))
    assert mid["strategy"] in ("Bull Put Spread", "Skip")
    down = _gbm(-0.35, 0.25, seed=4)
    rowd = {"state": dma.STATE_BELOW_FALLING, "dma200": float(down.rolling(200).mean().iloc[-1])}
    d = scan_stock("PIIND", down, rowd, large_cap=True, index=False, iv_premium=0.15, today=dt.date(2026, 12, 25))
    assert d["side"] == "call" and d["strategy"] in ("Bear Call Spread", "Skip")   # never a naked stock call
    idx = scan_stock("NIFTY", down, rowd, large_cap=False, index=True, iv_premium=0.15, today=dt.date(2026, 12, 25))
    assert idx["strategy"] in ("Naked Call Sell (far OTM, outside event weeks)", "Skip")
    flat = scan_stock("X", up, {"state": dma.STATE_BELOW}, large_cap=True, index=False)
    assert flat["strategy"] == "Skip" and "No clear trend" in flat["why"]
    soon = dict(row, next_results=pd.Timestamp("2027-01-05"))
    w = scan_stock("TCS", up, soon, large_cap=True, index=False, iv_premium=0.15, today=dt.date(2026, 12, 25))
    assert w["strategy"] == "Skip" or (w["wait"] and w["edge"].startswith("⏳ Wait — results")
                                       and w["strategy"].startswith("Naked Put Sell"))        # strategy still shown
    ix = scan_stock("NIFTY", up, soon, large_cap=False, index=True, iv_premium=0.15, today=dt.date(2026, 12, 25))
    assert not ix.get("wait") and "⏳" not in str(ix["edge"])                          # indices have no results


# ---------------------------------------------------------------- v3.25 --
def test_v325_nse_expiry_calendar():
    import datetime as dt

    from core import expiry as ex

    assert ex.monthly_expiry(2026, 12) == dt.date(2026, 12, 29)            # last Tuesday
    assert ex.monthly_expiry(2027, 1) == dt.date(2027, 1, 25)              # 26-Jan (Tuesday) is Republic Day
    assert ex.monthly_expiry(2027, 3) == dt.date(2027, 3, 30)
    today = dt.date(2026, 12, 26)
    assert ex.next_month_expiry(today) == dt.date(2027, 1, 25)             # in December: the January contract
    assert ex.upcoming_expiries(today, 3) == [dt.date(2026, 12, 29), dt.date(2027, 1, 25), dt.date(2027, 2, 23)]
    assert ex.upcoming_expiries(dt.date(2026, 12, 30), 1) == [dt.date(2027, 1, 25)]
    assert ex.next_month_expiry(dt.date(2026, 12, 30)) == dt.date(2027, 1, 25)
    assert ex.sessions_until(today, dt.date(2027, 1, 25)) == 21           # 4 in Dec + 17 in Jan
    assert ex.sessions_until(dt.date(2027, 3, 9), dt.date(2027, 3, 12)) == 2   # 10-Mar holiday skipped
    assert "Jan-2027" in ex.label(dt.date(2027, 1, 25), today) and "21 sessions" in ex.label(dt.date(2027, 1, 25), today)


def test_v325_implied_vol_probabilities_and_spreads():
    from core.option_scan import bs_price, hedge_width, implied_vol, prob_beyond, quote_metrics, strategy_meaning

    S, K, tau = 1000.0, 920.0, 21 / 252
    p = float(bs_price(S, K, tau, 0.30, "put"))
    assert abs(implied_vol(S, K, tau, p, "put") - 0.30) < 1e-4
    c = float(bs_price(S, 1080.0, tau, 0.22, "call"))
    assert abs(implied_vol(S, 1080.0, tau, c, "call") - 0.22) < 1e-4
    assert implied_vol(S, 1100.0, tau, 50.0, "put") != implied_vol(S, 1100.0, tau, 50.0, "put")   # below intrinsic: NaN
    assert prob_beyond(S, 900, tau, 0.25, "put") > prob_beyond(S, 950, tau, 0.25, "put")
    lo = quote_metrics(spot=S, strike=K, premium=3.0, tau=tau, hv=0.25, kind="put", strategy="Naked Put Sell", dma200=950)
    hi = quote_metrics(spot=S, strike=K, premium=9.0, tau=tau, hv=0.25, kind="put", strategy="Naked Put Sell", dma200=950)
    assert hi["iv"] > lo["iv"] and hi["chance_otm"] < lo["chance_otm"]     # a richer premium means a riskier strike
    for m in (lo, hi):
        assert m["pop"] > m["chance_otm"]                                  # breakeven sits beyond the strike
        assert m["spot_stop"] == 950 and m["stop_reason"] == "200 DMA"     # 200 DMA above the strike comes first
    assert lo["breakeven"] == 917.0 and lo["premium_stop"] == 6.0 and lo["target"] == 1.5
    assert hi["premium_check"].startswith("Rich") and lo["premium_check"].startswith("Thin")
    sp = quote_metrics(spot=S, strike=1080.0, premium=6.0, tau=tau, hv=0.22, kind="call",
                       strategy="Bear Call Spread", dma200=1050)
    w = hedge_width(S)
    assert w == 60.0                                                     # candidates go out to 5% of 1,000
    # v3.31: the insurance is the candidate (1100 / 1120 / 1140) with the best reward : risk that keeps at
    # least a quarter of the premium — no longer always the farthest one
    assert sp["hedge_strike"] == 1100.0
    gap = sp["hedge_strike"] - 1080.0
    assert 6.0 * 0.25 <= sp["net_credit"] < 6.0 and abs(sp["max_loss"] - (gap - sp["net_credit"])) < 0.02
    assert sp["spot_stop"] == 1050 and sp["breakeven"] == 1086.0
    naked = quote_metrics(spot=S, strike=K, premium=3.0, tau=tau, hv=0.25, kind="put", strategy="Naked Put Sell")
    assert naked["hedge_strike"] != naked["hedge_strike"]                  # no insurance leg for naked
    assert "insurance" in strategy_meaning("Bull Put Spread") and "caps" in strategy_meaning("Bear Call Spread")
    assert strategy_meaning("Naked Put Sell or Bull Put Spread").startswith("Sell one put")


def test_v325_lifetime_high_tracking():
    import datetime as dt

    import numpy as np

    from core import dma

    idx = pd.bdate_range(end="2026-12-24", periods=260)
    c = pd.Series(np.linspace(100, 160, 260), index=idx)
    ohlc = pd.DataFrame({"Open": c, "High": c + 2, "Low": c - 2, "Close": c})
    calls = []

    def ath(sym):
        calls.append(sym)
        return 400.0, pd.Timestamp("2021-10-01")

    fetch = lambda s, period="2y": ohlc if s == "ABC.NS" else pd.DataFrame()   # noqa: E731
    now = dt.datetime(2026, 12, 24, 17, 0)
    mk, summ = dma.refresh(["ABC"], None, fetcher=fetch, pause=0, now=now, results_fetcher=lambda s: pd.NaT,
                           searcher=lambda q: [], ath_fetcher=ath)
    r = mk.set_index("stock").loc["ABC"]
    assert r["ath"] == 400.0 and r["ath_source"] == "Lifetime" and pd.Timestamp(r["ath_date"]).year == 2021
    assert abs(r["pct_below_ath"] - 60.0) < 0.01                           # 160 is 60% below 400
    mk2, _ = dma.refresh(["ABC"], mk, fetcher=fetch, pause=0, now=now + dt.timedelta(days=3),
                         results_fetcher=lambda s: pd.NaT, searcher=lambda q: [], ath_fetcher=ath)
    assert len(calls) == 1                                                 # full history re-checked monthly only
    # a new high in the daily data lifts the stored lifetime high without a full re-check
    c2 = pd.Series(np.linspace(100, 450, 260), index=idx)
    ohlc2 = pd.DataFrame({"Open": c2, "High": c2 + 2, "Low": c2 - 2, "Close": c2})
    mk3, _ = dma.refresh(["ABC"], mk2, fetcher=lambda s, period="2y": ohlc2 if s == "ABC.NS" else pd.DataFrame(),
                         pause=0, now=now + dt.timedelta(days=5), results_fetcher=lambda s: pd.NaT,
                         searcher=lambda q: [], ath_fetcher=ath)
    r3 = mk3.set_index("stock").loc["ABC"]
    assert r3["ath"] == 452.0 and len(calls) == 1 and r3["pct_below_ath"] < 1
    # no lifetime source at all: the 2-year high stands in
    mk4, _ = dma.refresh(["ABC"], None, fetcher=fetch, pause=0, now=now, results_fetcher=lambda s: pd.NaT,
                         searcher=lambda q: [], ath_fetcher=lambda s: (float("nan"), pd.NaT))
    r4 = mk4.set_index("stock").loc["ABC"]
    assert r4["ath"] == 162.0 and r4["ath_source"] == "2-year high"


def test_v325_results_against_chosen_expiry():
    import datetime as dt

    from core import dma
    from core.option_scan import scan_stock

    up = _gbm(0.30, 0.20, seed=11)
    row = {"state": dma.STATE_BEST, "dma200": float(up.rolling(200).mean().iloc[-1]),
           "next_results": pd.Timestamp("2027-01-20")}
    today = dt.date(2026, 12, 26)
    dec = scan_stock("TCS", up, row, large_cap=True, index=False, iv_premium=0.15, today=today,
                     horizon=2, expiry=dt.date(2026, 12, 29))
    jan = scan_stock("TCS", up, row, large_cap=True, index=False, iv_premium=0.15, today=today,
                     horizon=21, expiry=dt.date(2027, 1, 25))
    if dec["strategy"] != "Skip":
        assert not dec["wait"]                                             # results after the December expiry
    if jan["strategy"] != "Skip":
        assert jan["wait"] and "20-Jan" in jan["edge"]                     # results before the January expiry
    assert {"tau", "index", "dma200"} <= set(jan)


def test_v325_column_layout_order():
    from core.columns import order

    cols = ["Stock", "Qty", "Avg", "CMP", "Days held"]
    assert order(cols, ["CMP", "Stock"], []) == ["CMP", "Stock", "Qty", "Avg", "Days held"]
    assert order(cols, ["CMP"], ["Qty", "Avg"]) == ["CMP", "Stock", "Days held"]
    assert order(cols, ["Gone", "Avg"], ["Missing"]) == ["Avg", "Stock", "Qty", "CMP", "Days held"]   # stale names skipped
    assert order(cols, [], []) == cols
    from core.columns import apply_moves, full_order

    assert full_order(cols, ["CMP", "Old"]) == ["CMP", "Stock", "Qty", "Avg", "Days held"]
    assert apply_moves(cols, {"Days held": 2}) == ["Stock", "Days held", "Qty", "Avg", "CMP"]
    assert apply_moves(cols, {"Qty": 4}) == ["Stock", "Avg", "CMP", "Qty", "Days held"]
    assert apply_moves(cols, {"CMP": 1, "Days held": 2}) == ["CMP", "Days held", "Stock", "Qty", "Avg"]
    assert apply_moves(cols, {"Stock": 99}) == ["Qty", "Avg", "CMP", "Days held", "Stock"]      # clamped to the end
    # "put Insurance (buy) before Breakeven": type Breakeven's position for Insurance
    scan = ["Month", "Stock", "Max loss / share", "Breakeven", "Exit on a close", "Insurance (buy)"]
    assert apply_moves(scan, {"Insurance (buy)": 4}) == ["Month", "Stock", "Max loss / share", "Insurance (buy)",
                                                         "Breakeven", "Exit on a close"]


# ---------------------------------------------------------------- v3.28 --
def test_v328_reads_nse_option_chain_screenshots():
    import datetime as dt
    from pathlib import Path

    import pytest

    from core import chain_reader as cr
    from core import expiry as ex

    if not cr.tesseract_available():
        pytest.skip("Tesseract not installed")
    fx = Path(__file__).parent / "fixtures"
    top = cr.read_file((fx / "nse_chain_reliance_top.png").read_bytes(), "top.png")
    assert top["symbol"] == "RELIANCE" and top["spot"] == 1232.70
    assert top["expiry"] == dt.date(2027, 1, 25) and top["as_of"] == pd.Timestamp("2026-12-28 10:15:21")
    low = cr.read_file((fx / "nse_chain_reliance_scrolled.png").read_bytes(), "low.png")
    assert low["symbol"] == "" and low["expiry"] is None            # header scrolled out of this one
    m = cr.merge([top["table"], low["table"]])
    assert list(m["strike"]) == [960, 1000, 1040, 1060, 1080, 1100, 1110, 1120, 1130, 1140, 1150, 1160, 1190] + \
        list(range(1220, 1470, 10))                                  # the half-cut 1,170 row is dropped
    assert (m["doubt"] == "").all()
    t = m.set_index("strike")
    nan = float("nan")
    expect = {   # strike: call IV, LTP, bid, ask | put bid, ask, LTP, IV — as on the screenshots
        1000: (53.11, nan, 229.85, 245.10, 0.65, 0.75, 0.75, 36.97),
        1040: (nan, nan, 176.35, 213.85, 0.05, 1.25, nan, 30.24),
        1100: (nan, 139.00, 136.90, 140.00, 2.00, 2.05, 2.05, 27.08),
        1150: (14.92, 91.75, 90.30, 94.00, 4.95, 5.05, 5.00, 24.12),
        1190: (23.57, nan, 58.65, 60.05, 11.55, 11.70, 11.65, 23.38),
        1270: (20.62, 16.30, 16.25, 16.40, 47.75, 48.20, 48.10, 23.31),
        1290: (21.08, 11.20, 11.10, 11.20, 62.25, 62.85, 65.95, 24.98),
        1340: (23.03, 4.50, 4.45, 4.55, 104.35, 107.15, 105.85, 29.45),
        1390: (25.91, 2.25, 2.20, 2.30, 148.90, 158.55, nan, nan),
        1440: (28.96, 1.30, 1.25, 1.35, 199.50, 202.95, 201.80, 39.98),
        1460: (30.23, 1.05, 1.05, 1.10, 208.35, 244.80, nan, nan),
    }
    cols = ["c_iv", "c_ltp", "c_bid", "c_ask", "p_bid", "p_ask", "p_ltp", "p_iv"]
    for k, vals in expect.items():
        for c, v in zip(cols, vals):
            got = t.at[k, c]
            assert (v != v and got != got) or abs(got - v) < 1e-9, (k, c, got, v)
    assert cr.checks(m)[m.index[m["strike"] == 1270][0]] == ""
    # strikes the scan picks from these real prices (20 sessions to the 25-Jan expiry)
    tau = ex.sessions_until(dt.date(2026, 12, 28), dt.date(2027, 1, 25)) / 252
    assert cr.pick_strike(m, "call", 1232.70, tau, 0.90)[:2] == (1350.0, 3.85)
    assert cr.pick_strike(m, "put", 1232.70, tau, 0.90)[:2] == (1130.0, 3.30)
    assert cr.pick_strike(m, "call", 1232.70, tau, 0.95)[:2] == (1400.0, 2.05)
    assert cr.premium_at(m, 1340, "call") == (4.50, 4.45, 4.55)
    assert cr.nearest_listed(m, 1400, "call", 1350) == 1400.0
    low_only = cr.merge([low["table"]])                                  # no header: spot from put-call parity
    assert abs(cr.implied_spot(low_only, tau) - 1232.70) < 5


def test_v328_reads_nse_option_chain_csv_and_checks():
    import datetime as dt

    import pytest

    from core import chain_reader as cr

    csv_text = (
        "CALLS,,,,,,,,,,,,PUTS\n"
        ",OI,CHNG IN OI,VOLUME,IV,LTP,CHNG,BID QTY,BID,ASK,ASK QTY,STRIKE,BID QTY,BID,ASK,ASK QTY,CHNG,LTP,IV,"
        "VOLUME,CHNG IN OI,OI,\n"
        ',-,-,-,-,-,-,-,-,-,-,960.00,-,-,-,-,-,-,-,-,-,-,\n'
        ',"4,712",98,444,23.51,3.85,-0.35,"13,500",3.80,3.90,"7,500","1,350.00",500,113.30,116.75,"1,000",'
        '2.10,119.00,30.08,29,21,518,\n'
        ',"15,720",306,793,26.76,2.05,-0.25,"9,000",2.00,2.05,"14,500","1,400.00",500,161.15,163.65,500,'
        '1.45,166.00,34.08,58,55,"2,331",\n')
    r = cr.read_file(csv_text.encode(), "option-chain-ED-RELIANCE-25-Jan-2027.csv")
    assert r["symbol"] == "RELIANCE" and r["expiry"] == dt.date(2027, 1, 25) and r["source"] == "CSV"
    t = r["table"].set_index("strike")
    assert list(t.index) == [960.0, 1350.0, 1400.0]
    assert t.at[1350.0, "c_ltp"] == 3.85 and t.at[1350.0, "p_bid"] == 113.30 and t.at[1400.0, "p_iv"] == 34.08
    assert t.loc[960.0].drop("strike", errors="ignore").isna().all()
    with pytest.raises(cr.ChainReadError):
        cr.read_file(b"a,b\n1,2\n", "x.csv")
    with pytest.raises(cr.ChainReadError):
        cr.read_file(b"not an image", "x.png") if cr.tesseract_available() else cr._gray(b"not an image")
    bad = pd.DataFrame({"strike": [100.0, 110.0], "c_ltp": [5.0, 6.0], "c_iv": [20.0, 300.0], "c_bid": [4.9, 6.1],
                        "c_ask": [5.1, 6.0], "p_ltp": [1.0, 2.0], "p_iv": [22.0, 23.0], "p_bid": [0.9, 1.9],
                        "p_ask": [1.1, 2.1], "doubt": ["", "Put LTP read as 2 or 3"]})
    notes = cr.checks(bad)
    assert notes[0] == "" and "read as" in notes[1] and "bid above ask" in notes[1] and "IV 300" in notes[1]
    assert "higher than at a lower strike" in notes[1]
    merged = cr.merge([bad.iloc[[0]], bad.iloc[[1]].assign(c_ltp=float("nan")), bad.iloc[[1]]])
    assert len(merged) == 2 and merged.set_index("strike").at[110.0, "c_ltp"] == 6.0   # blank filled from the other


def test_v328_real_prices_drive_strike_premium_and_insurance():
    import numpy as np

    from core import chain_reader as cr
    from core.option_scan import quote_metrics

    strikes = np.arange(900, 1101, 20, dtype=float)
    chain = pd.DataFrame({"strike": strikes})
    for c in cr.CHAIN_COLUMNS[1:]:
        chain[c] = np.nan
    chain["p_ltp"] = [0.5, 0.8, 1.2, 1.9, 3.0, 4.6, 7.0, 10.5, 15.5, 22.0, 30.0]      # 900 … 1100
    chain.loc[chain["strike"] == 960, "p_ltp"] = np.nan                                # not traded: mid used
    chain.loc[chain["strike"] == 960, ["p_bid", "p_ask"]] = [1.7, 2.1]
    assert cr.premium_at(chain, 960, "put") == (1.9, 1.7, 2.1)
    pk = cr.pick_strike(chain, "put", 1050.0, 20 / 252, 0.90)
    assert pk is not None and pk[0] < 1050 and pk[2] >= 0.90
    nearer = cr.pick_strike(chain, "put", 1050.0, 20 / 252, 0.80)
    assert nearer[0] >= pk[0]                                          # a lower target allows a nearer strike
    assert cr.pick_strike(chain, "put", 1050.0, 20 / 252, 0.999) is None
    m = quote_metrics(spot=1050.0, strike=980.0, premium=3.0, tau=20 / 252, hv=0.22, kind="put",
                      strategy="Bull Put Spread", hedge_strike=920.0, hedge_premium=0.8)
    assert m["hedge_strike"] == 920.0 and m["net_credit"] == 2.2 and m["max_loss"] == 57.8   # 60 gap − 2.20


# ---------------------------------------------------------------- v3.29 --
def test_v329_streaks_count_candle_colour_and_closes():
    from core import dma

    d = pd.bdate_range(end="2026-12-29", periods=30)
    close = [100.0] * 18 + [99, 98, 97, 96, 95, 94, 93, 92, 91, 90, 89, 88]      # 12 lower closes in a row
    opn = [100.0] * 18 + [c - 0.5 if i % 4 == 0 else c + 0.5 for i, c in enumerate(close[18:])]   # some gap-downs
    rows = [{"stock": "GAPCO", "date": x, "open": o, "high": max(o, c) + 0.2, "low": min(o, c) - 0.2, "close": c}
            for x, o, c in zip(d, opn, close)]
    up = [{"stock": "UPCO", "date": x, "open": 100 + i, "high": 101.5 + i, "low": 99.5 + i, "close": 101 + i}
          for i, x in enumerate(d)]
    s = dma.streaks_from_history(pd.DataFrame(rows + up)).set_index("stock")
    assert s.at["GAPCO", "down"] == 12                       # closes below the day before: 12 in a row
    assert s.at["GAPCO", "red"] < 12                         # by candle colour the gap-down days break the run
    assert s.at["GAPCO", "red_move"] == -12.0                # over the longer of the two runs
    assert s.at["UPCO", "green"] == 30 and s.at["UPCO", "up"] == 29 and s.at["UPCO", "high_breaks"] == 29
    assert s.at["UPCO", "red"] == 0 and s.at["UPCO", "down"] == 0
    assert dma.streaks_from_history(pd.DataFrame()).empty


def test_v329_screener_export_and_valuation_strategy():
    import pytest

    from core import screener_import as si

    csv_text = ("S.No.,Name,NSE Code,Industry,Current Price,Price to Earning,Industry PE,Historical PE 5Years,"
                "Historical PE 3Years,Operating profit 5Years\n"
                '1,Reliance Industries,RELIANCE,Refineries,"1,232.70",24.1,18.5,26.3,25.0,12\n'
                "2,Tata Consultancy,TCS,IT - Software,3100,22.0,27.5,29.0,28.1,10\n"
                "3,Some Co Ltd,,Misc,100,-5,20,15,14,1\n")
    t, notes = si.read(csv_text.encode(), "export.csv")
    assert list(t.columns) == si.VAL_COLUMNS[1:]
    assert t.at[0, "pe"] == 24.1 and t.at[0, "ind_pe"] == 18.5 and t.at[0, "hist_pe_5"] == 26.3
    assert t.at[0, "cmp"] == 1232.70 and t.at[1, "hist_pe_3"] == 28.1 and t["hist_pe_10"].isna().all()
    assert notes == []                                                        # everything needed is there
    sl = pd.DataFrame({"stock": ["RELIANCE", "TCS", "SOME CO"], "ticker": ["RELIANCE", "", ""]})
    m = si.match_stocks(t, sl, {"RELIANCE", "TCS"})
    assert list(m) == ["RELIANCE", "TCS", "SOME CO"]                          # by code, by code, by name
    t2, notes2 = si.read(b"Name,P/E\nX,10\n", "x.csv")
    assert any("Industry PE" in n for n in notes2) and any("historical" in n for n in notes2)
    with pytest.raises(si.ScreenerImportError):
        si.read(b"Name,Price\nX,10\n", "x.csv")
    # cheap / expensive against history and industry
    assert si.view_of(20, 30, 25) == "Cheap vs history and industry"
    assert si.view_of(40, 30, 35) == "Expensive vs history and industry"
    assert si.view_of(24.1, 26.3, 18.5) == "Cheap vs history, expensive vs industry"
    assert si.view_of(20, 30, None) == "Cheap vs history"
    kw = dict(state="", held=False, large_cap=True, index=False)
    assert si.strategy_for("Cheap vs history and industry", fno=True, below=False, falling=False, **kw)[0] \
        == "Naked Put Sell or Bull Put Spread"
    assert si.strategy_for("Cheap vs history and industry", fno=True, below=True, falling=True, **kw)[0] == "Wait"
    assert si.strategy_for("Expensive vs history and industry", fno=True, below=True, falling=False, **kw)[0] \
        == "Bear Call Spread"
    assert si.strategy_for("Expensive vs history and industry", fno=True, below=False, falling=False,
                           state="", held=True, large_cap=True, index=False)[0] == "Covered Call"
    assert si.strategy_for("Expensive vs history and industry", fno=True, below=False, falling=False, **kw)[0] == "Skip"
    mixed = "Cheap vs history, expensive vs industry"
    assert si.strategy_for(mixed, fno=True, below=True, falling=True, **kw)[0] == "Bear Call Spread"
    assert si.strategy_for(mixed, fno=True, below=False, falling=False, **kw)[0] == "Bull Put Spread"
    assert si.strategy_for(mixed, fno=True, below=True, falling=False, **kw)[0] == "Iron Condor (far OTM)"
    assert si.strategy_for("Cheap vs history and industry", fno=False, below=False, falling=False, **kw)[0] \
        == "No options (not in F&O)"


def test_v329_legs_for_every_strategy():
    import datetime as dt

    import numpy as np

    from core import legs

    rng = np.random.default_rng(3)
    c = pd.Series(1000 * np.exp(np.cumsum(rng.normal(0, 0.015, 300))))
    jan, feb = dt.date(2027, 1, 25), dt.date(2027, 2, 23)
    today = dt.date(2026, 12, 30)
    p = legs.plan("Bull Put Spread", closes=c, expiry=jan, today=today)
    assert p["kind"] == "put_spread" and p["text"].startswith("Sell ") and " PE ₹" in p["text"] and "+ Buy " in p["text"]
    assert p["source"] == "model" and p["max_loss"] > 0 and p["net"] > 0
    k_sell = float(p["text"].split()[1].replace(",", ""))
    k_buy = float(p["text"].split("+ Buy ")[1].split()[0].replace(",", ""))
    assert k_buy < k_sell                                                       # insurance below the sold put
    bc = legs.plan("Bear Call Spread", closes=c, expiry=jan, today=today)
    assert " CE ₹" in bc["text"] and float(bc["text"].split("+ Buy ")[1].split()[0].replace(",", "")) > \
        float(bc["text"].split()[1].replace(",", ""))
    later = legs.plan("Bull Put Spread", closes=c, expiry=feb, today=today)
    assert later["net"] > p["net"]                                              # the later month pays more
    ic = legs.plan("Iron Condor (far OTM)", closes=c, expiry=jan, today=today)
    assert ic["text"].count("Sell ") == 2 and ic["text"].count("Buy ") == 2
    assert legs.plan("Naked Put Sell or Bull Put Spread", closes=c, expiry=jan,
                     today=today)["text"].count("Buy ") == 1
    assert legs.plan("Covered Call", closes=c, expiry=jan, today=today)["text"].endswith("against shares you hold")
    for no in ("Skip", "Wait", "No options (not in F&O)", "Not in F&O — no options"):
        assert legs.plan(no, closes=c, expiry=jan, today=today)["text"] == ""
    assert legs.text_for("put_spread", 1130, 3.3, 1080, 1.7, "put") == "Sell 1,130 PE ₹3.30 + Buy 1,080 PE ₹1.70 (net ₹1.60)"
    assert legs.text_for("call_spread", 247.5, 2.0, 260, 0.5, "call").startswith("Sell 247.5 CE ₹2.00 + Buy 260 CE")


def test_v329_new_columns_keep_their_place_in_saved_layouts():
    from core.columns import order

    cols = ["Month", "Stock", "Spot", "Strategy", "Strikes", "Strike", "Premium", "Bid / Ask", "Edge", "Sell"]
    saved = ["Month", "Stock", "Spot", "Strategy", "Strike", "Premium", "Edge"]          # saved before the new columns
    assert order(cols, saved, ["Sell"]) == ["Month", "Stock", "Spot", "Strategy", "Strikes", "Strike", "Premium",
                                            "Bid / Ask", "Edge"]
    assert order(["Stock", "Qty", "Avg", "CMP", "Days held"], ["CMP"], []) == ["CMP", "Stock", "Qty", "Avg", "Days held"]


# ---------------------------------------------------------------- v3.30 --
def _upstox_fakes():
    """Fake Upstox HTTP: the instruments file and option chains shaped as in Upstox's documentation."""
    import gzip
    import json

    def ms(y, m, d):                                   # Upstox gives expiry as epoch ms (end of day IST)
        return int(pd.Timestamp(f"{y}-{m:02d}-{d:02d} 23:59:59", tz="Asia/Kolkata").timestamp() * 1000)

    inst = [
        {"segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": "RELIANCE",
         "instrument_key": "NSE_EQ|INE002A01018"},
        *[{"segment": "NSE_FO", "instrument_type": t, "underlying_symbol": "RELIANCE", "asset_symbol": "RELIANCE",
           "underlying_key": "NSE_EQ|INE002A01018", "expiry": e, "lot_size": 500, "strike_price": 1300.0,
           "instrument_key": f"NSE_FO|{i}"}
          for i, (t, e) in enumerate([("CE", ms(2027, 1, 25)), ("PE", ms(2027, 1, 25)), ("CE", ms(2027, 2, 23))])],
        {"segment": "NSE_FO", "instrument_type": "CE", "underlying_symbol": "NIFTY", "underlying_key":
         "NSE_INDEX|Nifty 50", "expiry": ms(2027, 1, 20), "lot_size": 75, "instrument_key": "NSE_FO|9"},   # weekly
        {"segment": "NSE_FO", "instrument_type": "PE", "underlying_symbol": "NIFTY", "underlying_key":
         "NSE_INDEX|Nifty 50", "expiry": ms(2027, 1, 25), "lot_size": 75, "instrument_key": "NSE_FO|10"},
        {"segment": "NSE_FO", "instrument_type": "FUT", "underlying_symbol": "TCS", "underlying_key": "NSE_EQ|X",
         "expiry": ms(2027, 1, 25), "instrument_key": "NSE_FO|11"},                                        # futures only
    ]
    gz = gzip.compress(json.dumps(inst).encode())

    def chain(spot, strikes, call, put):
        return {"status": "success", "data": [
            {"expiry": "2027-01-25", "pcr": 1.1, "strike_price": k, "underlying_key": "NSE_EQ|INE002A01018",
             "underlying_spot_price": spot,
             "call_options": {"instrument_key": "NSE_FO|1", "market_data": {"ltp": c[0], "close_price": c[0],
                              "bid_price": c[1], "bid_qty": 500, "ask_price": c[2], "ask_qty": 500, "volume": 10,
                              "oi": 100, "prev_oi": 90},
                              "option_greeks": {"vega": 1, "theta": -1, "gamma": 0, "delta": 0.2, "iv": c[3], "pop": 80}},
             "put_options": {"instrument_key": "NSE_FO|2", "market_data": {"ltp": p[0], "close_price": p[0],
                             "bid_price": p[1], "bid_qty": 500, "ask_price": p[2], "ask_qty": 500, "volume": 10,
                             "oi": 100, "prev_oi": 90},
                             "option_greeks": {"vega": 1, "theta": -1, "gamma": 0, "delta": -0.2, "iv": p[3], "pop": 80}}}
            for k, c, p in zip(strikes, call, put)]}

    calls = []

    class R:
        def __init__(self, code=200, body=None, content=b""):
            self.status_code, self._b, self.content = code, body, content

        def json(self):
            return self._b

    class Http:
        def __init__(self, refuse=False):
            self.refuse = refuse

        def get(self, url, params=None, headers=None, timeout=None):
            calls.append((url, dict(params or {}), dict(headers or {})))
            if url.endswith("NSE.json.gz"):
                return R(content=gz)
            if self.refuse:
                return R(401, {"status": "error"})
            assert headers["Authorization"].startswith("Bearer ")
            if params["instrument_key"] == "NSE_EQ|INE002A01018" and params["expiry_date"] == "2027-01-25":
                return R(body=chain(1232.70, [1300.0, 1350.0, 1400.0],
                                    [(9.20, 9.15, 9.25, 21.43), (3.85, 3.80, 3.90, 23.51), (2.05, 2.00, 2.05, 26.76)],
                                    [(71.0, 70.25, 70.95, 24.42), (119.0, 113.3, 116.75, 30.08), (0, 0, 0, 0)]))
            if params["instrument_key"] == "NSE_EQ|INE002A01018":
                return R(body=chain(1232.70, [1400.0], [(9.9, 9.8, 10.0, 24.0)], [(170, 169, 171, 30.0)]))
            return R(body={"status": "success", "data": []})

    return Http, calls


def test_v330_upstox_instruments_and_chain_parsing():
    import datetime as dt
    import gzip
    import json

    from core import upstox

    Http, calls = _upstox_fakes()
    gz = Http().get(upstox.INSTRUMENTS_URL).content
    m = upstox.parse_instruments(gz)
    rel = m[m["symbol"] == "RELIANCE"]
    assert set(rel["underlying_key"]) == {"NSE_EQ|INE002A01018"}
    assert sorted(pd.to_datetime(rel["expiry"]).dt.date) == [dt.date(2027, 1, 25), dt.date(2027, 2, 23)]
    assert "TCS" not in set(m["symbol"])                                     # futures-only: no options
    # the monthly contract is the last expiry of that month (NIFTY also has a weekly one)
    assert upstox.listed_expiry(m, "NIFTY", dt.date(2027, 1, 25)) == dt.date(2027, 1, 25)
    assert upstox.listed_expiry(m, "RELIANCE", dt.date(2027, 3, 30)) is None
    payload = Http().get(upstox.CHAIN_URL, params={"instrument_key": "NSE_EQ|INE002A01018",
                                                   "expiry_date": "2027-01-25"},
                         headers={"Authorization": "Bearer x"}).json()
    t, spot = upstox.parse_chain(payload)
    assert spot == 1232.70 and list(t["strike"]) == [1300.0, 1350.0, 1400.0]
    r = t.set_index("strike")
    assert r.at[1350.0, "c_ltp"] == 3.85 and r.at[1350.0, "c_bid"] == 3.80 and r.at[1350.0, "c_ask"] == 3.90
    assert r.at[1300.0, "p_iv"] == 24.42 and r.at[1400.0, "c_iv"] == 26.76
    assert r.loc[1400.0, ["p_ltp", "p_bid", "p_ask", "p_iv"]].isna().all()      # 0 = no trade / no quote
    assert upstox.parse_chain({"status": "success", "data": []})[0].empty
    assert upstox.parse_instruments(json.dumps([]).encode()).empty                  # plain JSON also accepted
    assert gzip.decompress(gz)                                                      # sanity


def test_v330_upstox_sync_saves_prices_and_token_is_encrypted(tmp_path, monkeypatch):
    import datetime as dt
    import sqlite3

    import pytest

    from core import chain_reader as cr
    from core import store, upstox

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(upstox.time, "sleep", lambda s: None)
    Http, calls = _upstox_fakes()
    with pytest.raises(upstox.UpstoxError):
        upstox.sync(["RELIANCE"], [dt.date(2027, 1, 25)], http=Http())              # no token yet
    with pytest.raises(upstox.UpstoxError):
        upstox.save_token("short")
    secret = "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.TEST-ANALYTICS-TOKEN-NOT-REAL"
    upstox.save_token(secret)
    assert upstox.has_token()
    db = tmp_path / "lakshya.db"
    blob = b"".join(bytes(str(r), "utf-8") for r in sqlite3.connect(db).execute("select * from meta").fetchall())
    assert b"upstox_settings" in blob and b"token_enc" in blob                    # the settings row is there
    assert secret.encode() not in blob                                              # stored encrypted only
    # an earlier screenshot for the same stock/month is replaced; other stocks are kept
    store.save_frame("_shared", "option_chain", pd.DataFrame({
        "stock": ["RELIANCE", "TCS"], "expiry": [pd.Timestamp("2027-01-25")] * 2, "strike": [1000.0, 3000.0],
        "c_ltp": [1.0, 2.0], "spot": [1100.0, 3100.0], "as_of": [pd.Timestamp("2026-12-28")] * 2,
        "source": ["Screenshot", "Screenshot"], "uploaded_at": [pd.Timestamp("2026-12-28")] * 2}))
    res = upstox.sync(["RELIANCE", "TCS", "NOSUCH"], [dt.date(2027, 1, 25), dt.date(2027, 2, 23)],
                      http=Http(), today=dt.date(2026, 12, 31))
    assert res["ok"] == ["RELIANCE Jan", "RELIANCE Feb"] and res["rows"] == 4
    assert "TCS" in res["failed"] and "NOSUCH" in res["failed"]
    auth = [h["Authorization"] for u, p, h in calls if u == upstox.CHAIN_URL]
    assert auth and all(a == f"Bearer {secret}" for a in auth)                      # token only in the header
    saved = store.load_frame("_shared", "option_chain")
    rel_jan = saved[(saved["stock"] == "RELIANCE") & (pd.to_datetime(saved["expiry"]) == "2027-01-25")]
    assert sorted(rel_jan["strike"]) == [1300.0, 1350.0, 1400.0] and set(rel_jan["source"]) == {"Upstox"}
    assert (saved["stock"] == "TCS").sum() == 1                                     # untouched
    tbl = rel_jan[cr.CHAIN_COLUMNS]
    tau = 17 / 252
    assert cr.pick_strike(tbl, "call", 1232.70, tau, 0.85)[0] in (1350.0, 1400.0)
    assert upstox.settings()["last_sync"]["rows"] == 4
    # a refused token stops the sync with a clear message
    with pytest.raises(upstox.UpstoxError, match="refused the token"):
        upstox.sync(["RELIANCE"], [dt.date(2027, 1, 25)], http=Http(refuse=True))
    upstox.clear_token()
    assert not upstox.has_token()


def test_v330_daily_job_syncs_option_prices_only_with_a_token(tmp_path, monkeypatch):
    from core import dma_job, upstox

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    assert dma_job.sync_option_prices(["RELIANCE"], None) is None                   # no token: nothing happens
    upstox.save_token("x" * 40)
    seen = {}

    def fake_sync(names, months, **kw):
        seen.update(names=names, months=months)
        return {"ok": ["RELIANCE Jan"], "failed": {}, "rows": 3, "months": [], "at": ""}

    monkeypatch.setattr(upstox, "sync", fake_sync)
    res = dma_job.sync_option_prices(["RELIANCE"], None)
    assert res["rows"] == 3 and seen["names"] == ["RELIANCE"] and len(seen["months"]) == 3   # current, next, far

    def broken(*a, **k):
        raise upstox.UpstoxError("Upstox refused the token (expired or revoked?).")

    monkeypatch.setattr(upstox, "sync", broken)
    res = dma_job.sync_option_prices(["RELIANCE"], None)
    assert "refused" in res["error"] and "refused" in upstox.settings()["last_sync"]["error"]


# ----------------------------------------------------------------- v3.30 Kotak Neo --
def _kotak_fakes():
    """Fake Kotak Neo market-data HTTP, shaped as in Kotak's SDK docs (expiries.md, option_chain.md)."""

    def leg(sym, k, opt, ltp, vol, close=None):
        return {"instrument": {"neoSymbol": f"nse_fo|{k}{opt}", "symbol": f"{sym}27JAN{k}{opt}", "optionType": opt,
                               "strikePrice": str(k), "moneyness": "OTM"},
                "quote": {"ltp": f"{ltp:.4f}", "open": "1.0000", "high": "2.0000", "low": "0.5000",
                          "prevClose": "1.1000", "close": close, "volume": vol},
                "openInterest": {"current": 1000, "previous": 900, "change": 100, "changePct": 11.1}}

    def chain(sym, expiry, calls, puts, lot="500"):
        return {"data": {"common_data": {"mktLot": lot, "multiplier": "1", "unlSymbol": sym, "exSeg": "nse_fo",
                                         "expiryDt": expiry},
                         "call": [leg(sym, k, "CE", *v) for k, v in calls],
                         "put": [leg(sym, k, "PE", *v) for k, v in puts]}}

    expiries = {"RELIANCE": ["2027-01-25", "2027-02-23", "2027-03-30"],
                "INFY": ["2027-01-25", "2027-02-23"],
                "NIFTY": ["2027-01-13", "2027-01-20", "2027-01-25", "2027-02-23"],
                "TCS": []}
    calls = []

    class R:
        def __init__(self, code=200, body=None, headers=None):
            self.status_code, self._b, self.headers = code, body, headers or {}

        def json(self):
            return self._b

    class Http:
        def __init__(self, refuse=False):
            self.refuse = refuse

        def get(self, url, params=None, headers=None, timeout=None):
            calls.append((url, dict(params or {}), dict(headers or {})))
            if self.refuse:
                return R(403, {"emsg": "Invalid session, please re-login"})
            assert not headers["Authorization"].startswith("Bearer")          # plain token, as the SDK sends
            sym = params["underlying"]
            if url.endswith("/expiries"):
                return R(body={"exchange": "nse_fo", "underlying": sym, "expiries": expiries.get(sym, [])})
            assert url.endswith("/option-chain") and params["instrument_type"] == "option"
            if sym == "INFY" and int(params.get("count", 40)) > 40:
                return R(400, {"emsg": "count not supported"})
            if sym == "RELIANCE" and params["expiry"] == "2027-01-25":
                return R(body=chain("RELIANCE", "2027-01-25",
                                    [(1300, (9.20, 15000)), (1350, (3.85, 8000)), (1400, (2.05, 0))],   # 1400 CE: no trade
                                    [(1150, (4.10, 9000)), (1350, (120.0, 0, "119.5000"))]))           # settled close
            if sym in ("RELIANCE", "INFY", "NIFTY"):
                return R(body=chain(sym, params["expiry"], [(1500, (6.5, 100))], [(1100, (7.5, 100))]))
            return R(body={"data": {"common_data": {}, "call": [], "put": []}})

    return Http, calls


def test_v330_kotak_parsing_follows_the_documented_shapes():
    import datetime as dt

    from core import kotak

    Http, calls = _kotak_fakes()
    exps = kotak.fetch_expiries("NIFTY", token="k" * 36, http=Http())
    assert exps[0] == dt.date(2027, 1, 13) and len(exps) == 4
    from core import option_sync
    assert option_sync.month_contract(exps, dt.date(2027, 1, 26)) == dt.date(2027, 1, 25)    # monthly, not weekly
    assert option_sync.month_contract(exps, dt.date(2027, 3, 30)) is None
    t, info = kotak.fetch_chain("RELIANCE", dt.date(2027, 1, 25), token="k" * 36, http=Http(), count=60)
    url, params, headers = calls[-1]
    assert params == {"exchange": "nse_fo", "underlying": "RELIANCE", "expiry": "2027-01-25",
                      "instrument_type": "option", "count": 60}
    assert headers["Authorization"] == "k" * 36 and "form-urlencoded" in headers["Content-Type"]
    assert list(t["strike"]) == [1150.0, 1300.0, 1350.0, 1400.0]
    row = t.set_index("strike")
    assert row.at[1300.0, "c_ltp"] == 9.20 and row.at[1150.0, "p_ltp"] == 4.10
    assert pd.isna(row.at[1400.0, "c_ltp"])                     # no trade today: the old 2.05 is not used
    assert row.at[1350.0, "p_ltp"] == 119.5                      # untraded but settled: the close is used
    assert info["lot"] == 500 and info["expiry"] == dt.date(2027, 1, 25) and info["traded"] == 3   # 1400 has no price today
    with pytest.raises(kotak.KotakError, match="no option chain"):
        kotak.parse_chain({"stat": "Not_Ok", "emsg": "Something went wrong"})
    with pytest.raises(kotak.KotakError, match="no expiry list"):
        kotak.parse_expiries({"emsg": "bad underlying"})


def test_v330_kotak_sync_saves_prices_token_encrypted_and_never_in_logs(tmp_path, monkeypatch):
    import datetime as dt
    import sqlite3

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import kotak, store

    monkeypatch.setattr(kotak.time, "sleep", lambda s: None)
    Http, calls = _kotak_fakes()
    with pytest.raises(kotak.KotakError, match="No Kotak Neo API token"):
        kotak.sync(["RELIANCE"], [dt.date(2027, 1, 25)], http=Http())
    with pytest.raises(kotak.KotakError):
        kotak.save_token("short")
    secret = "ec6a746c-e44b-455e-abf2-c13352b2fc45"            # the documented format, not a real token
    kotak.save_token(secret)
    assert kotak.has_token()
    db = next(tmp_path.glob("*.db"))
    blob = b"".join(str(r).encode() for r in sqlite3.connect(db).execute("select * from meta"))
    assert b"kotak_settings" in blob and secret.encode() not in blob               # stored encrypted only
    months = [dt.date(2027, 1, 25), dt.date(2027, 2, 23)]
    res = kotak.sync(["RELIANCE", "TCS", "INFY"], months, http=Http(), today=dt.date(2026, 12, 31))
    assert res["ok"] == ["RELIANCE Jan", "RELIANCE Feb", "INFY Jan", "INFY Feb"]
    assert res["failed"] == {"TCS": "TCS has no options listed on Kotak Neo"}
    assert kotak.settings()["count"] == 0                       # the wider chain was refused: Kotak's default from now on
    assert "count" not in calls[-1][1]
    assert all(h["Authorization"] == secret for _u, _p, h in calls if h)
    chains = store.load_frame("_shared", "option_chain")
    rel = chains[(chains["stock"] == "RELIANCE") & (pd.to_datetime(chains["expiry"]) == pd.Timestamp(months[0]))]
    assert set(rel["source"]) == {"Kotak Neo"} and len(rel) == 4
    # spot from put-call parity at 1350 (the only strike with both prices): 3.85 − 119.5 + 1350·e^(−r·τ)
    tau = (dt.date(2027, 1, 25) - dt.date(2026, 12, 31)).days / 365.0
    assert rel["spot"].iloc[0] == pytest.approx(3.85 - 119.5 + 1350 * __import__("math").exp(-0.065 * tau))
    assert pd.Timestamp(rel["listed_expiry"].iloc[0]).date() == dt.date(2027, 1, 25)
    assert kotak.settings()["last_sync"]["rows"] == len(chains)
    # a refused token stops the whole run with a clear message (and no token in it)
    with pytest.raises(kotak.KotakError, match="refused the API token") as e:
        kotak.sync(["RELIANCE"], months, http=Http(refuse=True))
    assert secret not in str(e.value)
    assert kotak.test_connection(http=Http()).startswith("Connected — NIFTY ")
    kotak.clear_token()
    assert not kotak.has_token()


def test_v330_daily_job_prefers_kotak_then_upstox(tmp_path, monkeypatch):
    from core import dma_job, kotak, upstox

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    assert dma_job.option_provider() is None
    upstox.save_token("u" * 40)
    assert dma_job.option_provider() is upstox
    kotak.save_token("k" * 36)
    assert dma_job.option_provider() is kotak
    seen = {}

    def fake_sync(names, months, **kw):
        seen.update(names=names, months=months)
        return {"ok": ["RELIANCE Jan"], "failed": {}, "rows": 5, "months": [], "at": ""}

    monkeypatch.setattr(kotak, "sync", fake_sync)
    res = dma_job.sync_option_prices(["RELIANCE"], None)
    assert res["provider"] == "Kotak Neo" and res["rows"] == 5 and len(seen["months"]) == 3

    def broken(*a, **k):
        raise kotak.KotakError(kotak.REFUSED)

    monkeypatch.setattr(kotak, "sync", broken)
    res = dma_job.sync_option_prices(["RELIANCE"], None)
    assert "refused" in res["error"] and "refused" in kotak.settings()["last_sync"]["error"]


def test_v330_kotak_sync_stops_early_when_kotak_is_unreachable(tmp_path, monkeypatch):
    import datetime as dt

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import kotak

    monkeypatch.setattr(kotak.time, "sleep", lambda s: None)
    kotak.save_token("k" * 36)
    tries = []

    class Down:
        def get(self, url, **kw):
            tries.append(url)
            raise ConnectionError("network unreachable")

    with pytest.raises(kotak.KotakError, match="stopped after 3 stocks"):
        kotak.sync([f"S{i}" for i in range(50)], [dt.date(2027, 1, 25)], http=Down())
    assert len(tries) == 3 * kotak.RETRIES                       # 3 stocks x retries, not 50 stocks


# ------------------------------------------------------------- v3.31 reward : risk --
def test_v331_reward_risk_of_the_astral_bear_call_spread_and_a_better_insurance_strike():
    from core.option_scan import best_hedge, expected_pnl, fair_reward_risk, quote_metrics, risk_numbers

    assert abs(fair_reward_risk(90) - 1 / 9) < 1e-9 and fair_reward_risk(None) != fair_reward_risk(None)
    S, tau = 1105.0, 17 / 252
    # the trade from Sensibull: sell 1240 CE ₹4.10, buy 1300 CE ₹2.05, lot 425
    mx = quote_metrics(spot=S, strike=1240, premium=4.10, tau=tau, hv=0.28, kind="call", strategy="Bear Call Spread",
                       hedge_strike=1300, hedge_premium=2.05)
    assert 90 < mx["pop"] < 93                                                  # Sensibull: 91%
    rk = risk_numbers(spot=S, strike=1240, premium=4.10, kind="call", tau=tau, hv=0.28, pop=mx["pop"],
                      hedge_strike=1300, hedge_premium=2.05, stop=2.0, lot=425)
    assert round(rk["max_profit"] * rk["lot"]) == 871 and round(rk["max_loss"] * rk["lot"]) == 24629   # as Sensibull
    assert abs(rk["reward_risk"] - 0.0354) < 0.001 and abs(rk["risk_per_rupee"] - 28.3) < 0.1
    assert rk["overpriced"]                                  # fair for ~91% is about 1 : 10, this is 1 : 28
    assert rk["stop_loss"] == 2.05                           # bought back at 2× the net premium
    # a chain where nearer insurance is offered: the best reward : risk that keeps >= 25% of the premium wins
    chain = pd.DataFrame({"strike": [1240.0, 1250, 1260, 1270, 1280, 1290, 1300, 1320],
                          "c_ltp": [4.10, 3.60, 3.05, 2.70, 2.45, 2.25, 2.05, 1.60]})
    for c in ("c_iv", "c_bid", "c_ask", "p_ltp", "p_iv", "p_bid", "p_ask"):
        chain[c] = float("nan")
    k2, p2, src = best_hedge(spot=S, strike=1240, premium=4.10, tau=tau, kind="call", sigma=0.32, chain=chain)
    assert (k2, p2, src) == (1260.0, 3.05, "chain")   # 1250 keeps only 12%; 1320 is beyond the 5% limit
    better = risk_numbers(spot=S, strike=1240, premium=4.10, kind="call", tau=tau, hv=0.28, pop=mx["pop"],
                          hedge_strike=k2, hedge_premium=p2, lot=425)
    assert better["risk_per_rupee"] < 19 and round(better["max_loss"] * 425) == 8054
    # without a chain the model is used, at the sold option's volatility
    k3, p3, src3 = best_hedge(spot=S, strike=1240, premium=4.10, tau=tau, kind="call", sigma=0.32)
    assert src3 == "model" and 1240 < k3 <= 1300
    # expected result held to expiry: about nil at the market's own volatility, positive when the stock moves less
    iv = 0.32
    fair_ev = expected_pnl(spot=S, strike=1240, net=4.10, kind="call", tau=tau, sigma=iv)
    calm_ev = expected_pnl(spot=S, strike=1240, net=4.10, kind="call", tau=tau, sigma=0.22)
    assert abs(fair_ev) < 0.5 and calm_ev > 1.0
    naked = risk_numbers(spot=S, strike=1240, premium=4.10, kind="call", tau=tau, hv=0.28, pop=91)
    assert naked["max_loss"] != naked["max_loss"] and not naked["overpriced"]           # no cap: no ratio


# ------------------------------------------------- v3.31 support / resistance and monthly range --
def _range_ohlc(days=500, lo=100.0, hi=120.0, period=40):
    """A stock swinging between ~lo and ~hi every `period` sessions (clear support and resistance)."""
    import numpy as np

    dates = pd.bdate_range("2025-01-01", periods=days)
    mid, amp = (lo + hi) / 2, (hi - lo) / 2
    close = mid + amp * np.sin(np.arange(days) * 2 * np.pi / period)
    return pd.DataFrame({"date": dates, "open": close, "high": close * 1.005, "low": close * 0.995, "close": close})


def test_v331_monthly_moves_and_range_by_expiry():
    import numpy as np

    from core import levels as lv

    # every month: previous close 100, high 108, low 95 -> rise 8%, fall 5%
    rows = []
    for m in pd.period_range("2024-01", "2025-12", freq="M"):
        days = pd.bdate_range(m.start_time, m.end_time)
        for i, d in enumerate(days):
            hi = 108.0 if i == 5 else 101.0
            lo = 95.0 if i == 10 else 99.0
            rows.append({"date": d, "open": 100.0, "high": hi, "low": lo, "close": 100.0})
    o = pd.DataFrame(rows)
    m = lv.monthly_moves(o)
    assert m["n"] == 23 and abs(m["avg_rise"] - 0.08) < 1e-9 and abs(m["avg_fall"] - 0.05) < 1e-9
    assert lv.months_beyond(m, 100.0, 93.0, "put") == (0, 23)          # no month fell 7%
    assert lv.months_beyond(m, 100.0, 106.0, "call") == (23, 23)       # every month rose 6%
    h = lv.horizon_moves(o, 21)
    assert 0.07 < h["avg_rise"] <= 0.08 and 0.04 < h["avg_fall"] <= 0.05
    assert lv.horizon_moves(o, 60)["avg_rise"] >= h["avg_rise"]       # longer window, at least as far
    assert np.isnan(lv.monthly_moves(o.head(20))["avg_rise"])


def test_v331_support_resistance_and_strike_placement():
    from core import levels as lv

    o = _range_ohlc()
    o = o.iloc[:-30]                                   # end near the bottom of the range
    spot = float(o["close"].iloc[-1])
    sr = lv.support_resistance(o, spot)
    assert abs(sr["resistance"] - 120.6) < 1.0 and sr["resistance_touches"] >= 5
    assert sr["support"] < spot and abs(sr["support"] - 99.5) < 1.5 and sr["support_touches"] >= 5
    at, g = lv.near_level(spot, sr)
    assert at == "support" and abs(g["level"] - sr["support"]) < 0.01
    # a put strike just above support is pushed below it; one already below stays
    k, note = lv.place_strike(101.0, "put", spot, sr, float("nan"), step=1.0)
    assert k < sr["support"] and note["guard"] == sr["support"] and note["guard_touches"] >= 5
    k2, _ = lv.place_strike(95.0, "put", spot, sr, float("nan"), step=1.0)
    assert k2 == 95.0
    # the usual fall by expiry pushes the strike out too
    k3, note3 = lv.place_strike(103.0, "put", 104.0, {"supports": [], "resistances": []}, 97.4, step=1.0)
    assert k3 == 97.0 and note3["beyond_usual"]
    # calls: above resistance, on listed strikes only
    kc, notec = lv.place_strike(118.0, "call", spot, sr, 117.0, strikes=[115.0, 117.5, 120.0, 122.5, 125.0])
    assert kc == 122.5 and notec["guard"] == sr["resistance"]


def test_v331_no_trend_stock_at_support_gets_a_put_spread_below_it():
    from core import dma as _dma
    from core import levels as lv
    from core.option_scan import scan_stock

    o = _range_ohlc().iloc[:-30]                       # near the bottom of the range
    closes = o.set_index("date")["close"]
    spot = float(closes.iloc[-1])
    sr = lv.support_resistance(o, spot)
    row = {"state": "Below a rising 200 DMA", "dma200": spot * 1.02, "next_results": None}
    assert row["state"] not in (_dma.STATE_BEST, _dma.STATE_RECLAIM, _dma.STATE_DEEP, _dma.STATE_HIGH,
                                _dma.STATE_BELOW_FALLING)
    plain = scan_stock("RANGE", closes, row, large_cap=False, index=False, horizon=20)
    assert plain["strategy"] == "Skip" and "not at a support or resistance" in plain["why"]
    res = scan_stock("RANGE", closes, row, large_cap=False, index=False, horizon=20, sr=sr,
                     usual=lv.horizon_moves(o, 20), monthly=lv.monthly_moves(o))
    assert res["side"] == "put" and res["entry"] == "support"
    assert res["strike"] < sr["support"]                                  # sold below the support
    if res["strategy"] != "Skip":
        assert res["strategy"] == "Bull Put Spread (at support)" and "above support" in res["why"]
    assert res["month_rise"] > 0 and res["month_fall"] > 0 and len(res["month_falls"]) >= 6


# ---------------------------------------------------------------- v3.32 strategy builder --
def test_v332_builder_payoffs_with_known_answers():
    from core import builder as b

    def leg(action, kind, k, p):
        return {"action": action, "kind": kind, "role": "", "strike": float(k), "premium": float(p), "src": "x"}

    S, tau = 1000.0, 20 / 252
    # bear put spread: buy 1000 PE ₹30, sell 950 PE ₹12 -> debit 18, max profit 32, max loss 18, breakeven 982
    ev = b.evaluate([leg("Buy", "put", 1000, 30), leg("Sell", "put", 950, 12)], spot=S, tau=tau, decay=0.5)
    assert ev["net"] == -18 and not ev["credit"]
    assert ev["max_profit"] == 32 and ev["max_loss"] == 18 and ev["breakevens"] == [982.0]
    assert ev["profit_target"] == 16 and ev["exit_profit_at"] == 34 and ev["stop_loss"] == 9
    assert 0 < ev["pop"] < 60
    # iron condor: 900/880 puts and 1100/1120 calls -> credit 6, max loss 14, two breakevens
    ic = [leg("Sell", "put", 900, 5), leg("Buy", "put", 880, 2), leg("Sell", "call", 1100, 4), leg("Buy", "call", 1120, 1)]
    ev = b.evaluate(ic, spot=S, tau=tau, stop=2.0)
    assert ev["net"] == 6 and ev["credit"] and ev["max_profit"] == 6 and ev["max_loss"] == 14
    assert ev["breakevens"] == [894.0, 1106.0] and ev["stop_loss"] == 6 and ev["exit_stop_at"] == 12
    assert ev["pop"] > 50
    # naked call: no cap on the loss; short strangle too
    assert b.evaluate([leg("Sell", "call", 1100, 4)], spot=S, tau=tau)["max_loss"] == float("inf")
    assert b.evaluate([leg("Sell", "put", 900, 5), leg("Sell", "call", 1100, 4)], spot=S, tau=tau)["max_loss"] == float("inf")
    # covered call: shares at 1000 + sell 1100 CE ₹4 -> max profit 104, max loss 996, breakeven 996
    cc = [{"action": "Own", "kind": "stock", "role": "shares", "strike": float("nan"), "premium": float("nan"),
           "entry": 1000.0, "src": ""}, leg("Sell", "call", 1100, 4)]
    ev = b.evaluate(cc, spot=S, tau=tau)
    assert ev["max_profit"] == 104 and ev["max_loss"] == 996 and ev["breakevens"] == [996.0]
    # missing premium: nothing is worked out
    assert b.evaluate([leg("Sell", "put", 900, float("nan"))], spot=S, tau=tau)["net"] != 0


def test_v332_builder_places_legs_at_support_resistance_and_uses_nse_prices():
    import sys

    from core import builder as b
    from core import levels as lv

    sys.path.insert(0, "tests")
    from test_core import _range_ohlc

    o = _range_ohlc().iloc[:-30]                          # near the bottom of a 100–120 range
    closes = o.set_index("date")["close"]
    spot = float(closes.iloc[-1])
    sr = lv.support_resistance(o, spot)
    us = lv.horizon_moves(o, 20)
    tau = 20 / 252
    bps = b.default_legs("Bull Put Spread", closes=closes, spot=spot, tau=tau, prob=0.9, ivp=0.1, index=False, sr=sr,
                         usual=us)
    assert [(x["action"], x["kind"]) for x in bps] == [("Sell", "put"), ("Buy", "put")]
    assert bps[0]["strike"] < sr["support"] and bps[1]["strike"] < bps[0]["strike"] and bps[0]["src"] == "model"
    bcs = b.default_legs("Bear Call Spread", closes=closes, spot=spot, tau=tau, prob=0.9, ivp=0.1, index=False, sr=sr,
                         usual=us)
    # a resistance far above (here ~19%) is not chased; one sitting just past the strike (<= 3%) would be
    assert bcs[0]["strike"] > spot and bcs[1]["strike"] > bcs[0]["strike"]
    assert bcs[0]["strike"] >= sr["resistance"] or sr["resistance"] > bcs[0]["strike"] * 1.03
    bear = b.default_legs("Bear Put Spread", closes=closes, spot=spot, tau=tau, prob=0.9, ivp=0.1, index=False, sr=sr,
                          usual=us)
    assert bear[0]["action"] == "Buy" and abs(bear[0]["strike"] - spot) <= 1.0       # at the money
    assert bear[1]["strike"] < bear[0]["strike"]                                    # sold toward the support
    assert len(b.default_legs("Iron Condor", closes=closes, spot=spot, tau=tau, prob=0.9, ivp=0.1, index=False,
                              sr=sr, usual=us)) == 4
    # with an NSE chain, listed strikes and their prices are used
    import numpy as np

    ks = np.arange(80.0, 131.0, 2.5)
    chain = pd.DataFrame({"strike": ks, "c_ltp": np.maximum(0.05, (spot - ks) * 0 + np.exp(-(ks - spot) / 6)),
                          "p_ltp": np.maximum(0.05, np.exp(-(spot - ks) / 6))})
    for c in ("c_iv", "c_bid", "c_ask", "p_iv", "p_bid", "p_ask"):
        chain[c] = float("nan")
    np_ = b.default_legs("Naked Put Sell", closes=closes, spot=spot, tau=tau, prob=0.9, ivp=0.1, index=False, sr=sr,
                         usual=us, chain=chain)
    assert np_[0]["src"] == "NSE prices" and np_[0]["strike"] in set(ks)
    assert b.suggested("Bear Call Spread", 100, 110) == "Bear Call Spread"
    assert b.suggested(None, 100, 90) == "Bull Put Spread" and b.suggested(None, 100, 110) == "Bear Call Spread"


# ---------------------------------------------------------------- v3.33 lot sizes & F&O list --
def test_v333_lot_sizes_priority_and_kotak(tmp_path, monkeypatch):
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import kotak, lots

    v0, src0 = lots.best("RELIANCE", live=False)
    assert v0 != v0 and src0 == ""                                               # nothing known yet
    assert lots.best("RELIANCE", chain_lot=500, live=False) == (500.0, "synced NSE prices")
    assert lots.get("RELIANCE")[0] == 500.0                                       # remembered
    lots.set_lot("RELIANCE", 250)
    assert lots.best("RELIANCE", chain_lot=500, live=False) == (250.0, "typed by you")   # yours wins
    assert lots.remember_many({"RELIANCE": 505, "TCS": 175}, "Kotak Neo") == 1          # yours not overwritten
    assert lots.get("RELIANCE") == (250.0, "you") and lots.get("TCS") == (175.0, "Kotak Neo")
    lots.clear("RELIANCE")                                                       # back to the broker's
    assert lots.get("RELIANCE") == (505.0, "Kotak Neo")
    lots.clear("RELIANCE")
    assert lots.get("RELIANCE")[1] == ""
    # ask Kotak Neo (fake responses in the documented shape): lot 500 from the nearest chain
    Http, calls = _kotak_fakes()
    v1 = lots.from_kotak("RELIANCE", http=Http())
    assert v1 != v1 and not calls                                                # no token: not even asked
    kotak.save_token("k" * 36)
    assert lots.from_kotak("RELIANCE", http=Http()) == 500.0 and lots.get("RELIANCE") == (500.0, "Kotak Neo")
    assert calls[-1][1]["count"] == 10                                           # a narrow chain is enough
    assert lots.best("INFY", live=True, http=Http()) == (500.0, "Kotak Neo (just now)")
    # quick calls (someone waiting on the page): one try, short timeout
    seen = []

    class Slow:
        def get(self, url, params=None, headers=None, timeout=None):
            seen.append(timeout)
            raise ConnectionError("down")

    v2 = lots.from_kotak("WIPRO", http=Slow())
    assert v2 != v2 and seen == [kotak.QUICK_TIMEOUT]                            # one try, short timeout


def test_v333_kotak_sync_saves_lot_sizes(tmp_path, monkeypatch):
    import datetime as dt

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import kotak, lots

    monkeypatch.setattr(kotak.time, "sleep", lambda s: None)
    kotak.save_token("k" * 36)
    Http, _calls = _kotak_fakes()
    lots.set_lot("INFY", 400)
    kotak.sync(["RELIANCE", "INFY"], [dt.date(2027, 1, 25)], http=Http(), today=dt.date(2026, 12, 31))
    assert lots.get("RELIANCE") == (500.0, "Kotak Neo") and lots.get("INFY") == (400.0, "you")


def test_v333_fno_untick_by_hand_sticks_even_for_traded_stocks():
    from core import dma

    sl = pd.DataFrame({"stock": ["SRF", "TCS", "INFY"], "fno": [False, True, False],
                       "fno_manual": [True, False, False]})
    trades = pd.DataFrame({"stock": ["SRF", "INFY"], "type": ["Naked Put Sell", "Naked Put Sell"]})
    assert dma.fno_stocks(sl, [trades]) == {"TCS", "INFY"}        # SRF unticked by hand stays out
    assert dma.fno_stocks(sl.drop(columns="fno_manual"), [trades]) == {"TCS", "INFY", "SRF"}


def test_v333_fetch_some_adds_one_stock_and_keeps_the_rest(tmp_path, monkeypatch):
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import dma_job, store

    prices = {"OLDCO.NS": [100.0] * 260, "NEWCO.NS": [50.0] * 250 + [55.0] * 10}

    def fake(sym):
        return _closes(prices[sym]) if sym in prices else pd.Series(dtype=float)

    store.save_frame("_shared", "stocks", pd.DataFrame({"stock": ["OLDCO", "NEWCO"], "ticker": ["", ""],
                                                        "fno": [True, True]}))
    dma_job.fetch_some(["OLDCO"], fetcher=fake, pause=0, results_fetcher=lambda s: pd.NaT, searcher=lambda q: [])
    s = dma_job.fetch_some(["NEWCO"], fetcher=fake, pause=0, results_fetcher=lambda s: pd.NaT, searcher=lambda q: [])
    assert s["ok"] == ["NEWCO"]
    mk = store.load_frame("_shared", "market_dma").set_index("stock")
    assert {"OLDCO", "NEWCO"} <= set(mk.index) and mk.at["OLDCO", "status"] == "OK"
    hist = store.load_frame("_shared", "price_history")
    assert {"OLDCO", "NEWCO"} <= set(hist["stock"])


# --------------------------------------------- v3.34 last strikes, 100%, Strategy Guide names --
def test_v334_last_strike_and_100pct_picks_it():
    from core import chain_reader as cr
    from core.option_scan import Z_FOR

    ks = [900.0, 950.0, 1000.0, 1050.0, 1100.0, 1150.0, 1200.0]
    chain = pd.DataFrame({"strike": ks,
                          "p_ltp": [float("nan"), 0.40, 2.0, 9.0, float("nan"), float("nan"), float("nan")],
                          "c_ltp": [float("nan"), float("nan"), float("nan"), 30.0, 8.0, 1.5, float("nan")]})
    for c in ("c_iv", "c_bid", "c_ask", "p_iv", "p_bid", "p_ask"):
        chain[c] = float("nan")
    assert cr.last_strike(chain, "put", 1060.0) == (950.0, 0.40)       # 900 has no price today
    assert cr.last_strike(chain, "call", 1060.0) == (1150.0, 1.5)      # 1200 has no price today
    assert cr.last_strike(None, "put", 1060.0) is None
    k, p, chance = cr.pick_strike(chain, "put", 1060.0, 20 / 252, 1.00)
    assert (k, p) == (950.0, 0.40) and 0.9 < chance < 1.0              # 100% = the last strike with a price
    assert Z_FOR[1.00] > Z_FOR[0.95]                                   # without prices: 99.9% in the model


def test_v334_strategy_names_follow_the_strategy_guide():
    from core import builder, option_scan
    from core import screener_import as si
    from core.strategies import STRATEGIES as GUIDE

    guide = {g[0] if isinstance(g, (tuple, list)) else g for g in GUIDE}
    for name in builder.STRATEGIES:
        assert name in guide, name
    for name in (option_scan.NAKED_PUT, option_scan.NAKED_CALL, option_scan.BULL_PUT, option_scan.BEAR_CALL):
        assert name in guide, name

    def base(s):                       # "Bull Put Spread (at support)" / "Naked Put Sell or Bull Put Spread"
        return [x.split(" (")[0].strip() for x in s.split(" or ")]

    o = __import__("tests.test_core", fromlist=["_range_ohlc"])._range_ohlc().iloc[:-30]
    from core import levels as lv

    closes = o.set_index("date")["close"]
    sr = lv.support_resistance(o, float(closes.iloc[-1]))
    res = option_scan.scan_stock("RANGE", closes, {"state": "Below a rising 200 DMA", "dma200": 110.0,
                                                   "next_results": None}, large_cap=False, index=False, sr=sr,
                                 usual=lv.horizon_moves(o, 20), monthly=lv.monthly_moves(o))
    if res["strategy"] not in ("Skip", "Wait"):
        assert all(b in guide for b in base(res["strategy"])), res["strategy"]
    for view in ("cheap", "expensive", "mixed"):
        for below in (True, False):
            for falling in (True, False):
                s_, _why = si.strategy_for(view, fno=True, state="", below=below, falling=falling, held=True,
                                           large_cap=True, index=False)
                if s_ not in ("Skip", "Wait", "No options (not in F&O)"):
                    assert all(b in guide for b in base(s_)), s_
    assert option_scan.strategy_short("Bull Put Spread (at support)").startswith("Sell this put")
    assert option_scan.strategy_meaning("Naked Put Sell or Bull Put Spread").startswith("Sell one put")
    assert option_scan.is_far_otm("Bull Put Spread (far OTM)") and not option_scan.is_far_otm(
        "Naked Call Sell (far OTM, outside event weeks)")


def test_v334_builder_short_straddle_and_iron_butterfly():
    from core import builder as b
    from core import levels as lv

    o = __import__("tests.test_core", fromlist=["_range_ohlc"])._range_ohlc().iloc[:-30]
    closes = o.set_index("date")["close"]
    spot = float(closes.iloc[-1])
    sr, us, tau = lv.support_resistance(o, spot), lv.horizon_moves(o, 20), 20 / 252
    st_ = b.default_legs("Short Straddle", closes=closes, spot=spot, tau=tau, prob=0.9, ivp=0.1, index=False, sr=sr,
                         usual=us)
    assert [(x["action"], x["kind"]) for x in st_] == [("Sell", "put"), ("Sell", "call")]
    assert st_[0]["strike"] == st_[1]["strike"] and abs(st_[0]["strike"] - spot) <= 1.0     # same ATM strike
    ev = b.evaluate(st_, spot=spot, tau=tau)
    assert ev["max_loss"] == float("inf") and len(ev["breakevens"]) == 2
    fly = b.default_legs("Iron Butterfly", closes=closes, spot=spot, tau=tau, prob=0.9, ivp=0.1, index=False, sr=sr,
                         usual=us)
    assert [x["action"] for x in fly] == ["Sell", "Buy", "Sell", "Buy"]
    assert fly[0]["strike"] == fly[2]["strike"] and fly[1]["strike"] < fly[0]["strike"] < fly[3]["strike"]
    ev = b.evaluate(fly, spot=spot, tau=tau)
    assert 0 < ev["max_loss"] < float("inf") and ev["net"] > 0


# ------------------------------------------------- v3.35 last strikes: fetch on demand / typed --
def test_v335_typed_last_strikes_and_on_demand_sync(tmp_path, monkeypatch):
    import datetime as dt

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import builder as b
    from core import kotak
    from core import last_strikes as ls

    jan = dt.date(2099, 1, 27)
    assert ls.get("BAJAJ-AUTO", jan) == {"at": None, "put": None, "call": None}
    ls.save("bajaj-auto", jan, put=9000, put_premium=0.35, call=12500)
    got = ls.get("BAJAJ-AUTO", jan)
    assert got["put"] == (9000.0, 0.35) and got["call"][0] == 12500.0 and got["call"][1] != got["call"][1]
    ls.save("OLDCO", dt.date(2020, 1, 30), put=10)                      # an expired month is dropped
    assert ls.get("OLDCO", dt.date(2020, 1, 30))["put"] is None and ls.get("BAJAJ-AUTO", jan)["put"]
    ls.clear("BAJAJ-AUTO", jan)
    assert ls.get("BAJAJ-AUTO", jan)["put"] is None
    # a single stock fetched on demand: saved, but the evening sync's summary is left alone
    monkeypatch.setattr(kotak.time, "sleep", lambda s: None)
    kotak.save_token("k" * 36)
    Http, calls = _kotak_fakes()
    kotak.record_sync({"at": "2026-12-31T16:45:00", "ok": ["X Jan"], "failed": {}, "rows": 9})
    res = kotak.sync(["RELIANCE"], [dt.date(2027, 1, 25)], http=Http(), today=dt.date(2026, 12, 31), pause=0,
                     quick=True, record=False)
    assert res["ok"] == ["RELIANCE Jan"] and kotak.settings()["last_sync"]["ok"] == ["X Jan"]
    # 100% with no NSE prices: the builder sells the last strike you typed, at your premium
    o = __import__("tests.test_core", fromlist=["_range_ohlc"])._range_ohlc().iloc[:-30]
    from core import levels as lv

    closes = o.set_index("date")["close"]
    spot = float(closes.iloc[-1])
    legs = b.default_legs("Bull Put Spread", closes=closes, spot=spot, tau=20 / 252, prob=1.0, ivp=0.1, index=False,
                          sr=lv.support_resistance(o, spot), usual=lv.horizon_moves(o, 20),
                          manual_last={"put": (80.0, 0.15), "call": None})
    assert legs[0]["strike"] == 80.0 and legs[0]["premium"] == 0.15 and legs[0]["src"] == "typed by you"
    assert legs[1]["strike"] < 80.0
    at90 = b.default_legs("Bull Put Spread", closes=closes, spot=spot, tau=20 / 252, prob=0.9, ivp=0.1, index=False,
                          sr=lv.support_resistance(o, spot), usual=lv.horizon_moves(o, 20),
                          manual_last={"put": (80.0, 0.15), "call": None})
    assert at90[0]["strike"] != 80.0                                   # only 100% uses the typed last strike


# ------------------------------------------------------------------ v3.36 --
def test_v336_current_month_is_the_default_and_sync_takes_three_months():
    import datetime as dt

    from core import expiry as ex

    assert ex.current_month_expiry(dt.date(2027, 1, 1)) == dt.date(2027, 1, 25)      # 26-Jan is Republic Day
    assert ex.current_month_expiry(dt.date(2027, 1, 25)) == dt.date(2027, 1, 25)     # expiry day still counts
    assert ex.current_month_expiry(dt.date(2027, 1, 26)) == dt.date(2027, 2, 23)     # after it: next month
    assert ex.sync_months(dt.date(2027, 1, 1)) == [dt.date(2027, 1, 25), dt.date(2027, 2, 23), dt.date(2027, 3, 30)]


def _v336_chain(sym="BRITANNIA", expiry="2027-01-25"):
    legs = []
    for k, c, p in ((4500, "179.55", "54.00"), (4600, "113.60", "93.95"), (4700, "69.40", "146.55")):
        for opt, px in (("CE", c), ("PE", p)):
            legs.append({"instrument": {"optionType": opt, "strikePrice": str(k)},
                         "quote": {"ltp": px, "close": None, "volume": 100}})
    return {"common_data": {"mktLot": "125", "expiryDt": expiry},
            "call": [x for x in legs if x["instrument"]["optionType"] == "CE"],
            "put": [x for x in legs if x["instrument"]["optionType"] == "PE"]}


def test_v336_kotak_chain_is_found_wherever_the_reply_puts_it():
    from core import kotak

    body = _v336_chain()
    for payload in ({"data": body}, body, {"data": [body]}, {"data": {"data": body}},
                    {"exchange": "nse_fo", "underlying": "BRITANNIA", **body}):
        t, info = kotak.parse_chain(payload)
        assert list(t["strike"]) == [4500.0, 4600.0, 4700.0] and info["lot"] == 125 and info["traded"] == 3
    # no chain: the error says what the reply held (names and sizes only), with no double full stop
    for payload, held in (({"data": []}, "{data: list[0]}"), ({"data": None}, "{data: null}"),
                          ({"exchange": "nse_fo", "underlying": "X", "expiry": "2027-01-25"},
                           "{exchange: text, underlying: text, expiry: text}")):
        with pytest.raises(kotak.KotakNoChain) as e:
            kotak.parse_chain(payload)
        assert held in str(e.value) and "answered but sent no option chain" in str(e.value)
        assert ".." not in str(e.value)
    with pytest.raises(kotak.KotakNoChain, match="No Data"):
        kotak.parse_chain({"stCode": 5203, "errMsg": "No Data", "desc": "data not found", "stat": "Not_Ok"})
    assert kotak.shape({"data": {"call": [{"a": 1}] * 80, "n": 1.5, "s": ""}}) == \
        "{data: {call: list[80] of {a: number}, n: number, s: empty text}}"
    assert kotak.shape({"data": {"call": [{"a": {"b": 1}}]}}, depth=2) == "{data: {call: list[1]}}"


def test_v336_kotak_sends_the_expiry_as_listed_and_falls_back_to_default_width_then_nearest(tmp_path, monkeypatch):
    import datetime as dt

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import kotak, store

    monkeypatch.setattr(kotak.time, "sleep", lambda s: None)
    kotak.save_token("k" * 36)
    calls = []

    class R:
        def __init__(self, body, code=200):
            self.status_code, self._b, self.headers = code, body, {}

        def json(self):
            return self._b

    class Http:                          # expiries come back as "25-Jan-2027"; a chain only without count
        def get(self, url, params=None, headers=None, timeout=None):
            calls.append((url.rsplit("/", 1)[-1], dict(params)))
            if url.endswith("/expiries"):
                return R({"expiries": ["25-Jan-2027", "23-Feb-2027"]})
            if "count" in params:
                return R({"data": []})
            if params.get("expiry") == "25-Jan-2027":
                return R({"data": _v336_chain(expiry="2027-01-25")})
            return R({"data": []})

    res = kotak.sync(["BRITANNIA"], [dt.date(2027, 1, 25), dt.date(2027, 2, 23)], http=Http(),
                     today=dt.date(2027, 1, 1))
    assert res["ok"] == ["BRITANNIA Jan"] and "answered but sent no option chain" in res["failed"]["BRITANNIA Feb"]
    chain_calls = [p for u, p in calls if u == "option-chain"]
    assert chain_calls[0] == {"exchange": "nse_fo", "expiry": "25-Jan-2027", "instrument_type": "option",
                              "count": 60, "underlying": "BRITANNIA"}                 # the listed value, untouched
    assert "count" not in chain_calls[1] and chain_calls[1]["expiry"] == "25-Jan-2027"
    assert kotak.settings()["count"] == 0                      # default width worked: used from now on
    assert all("count" not in p for p in chain_calls[2:])
    # Feb isn't the nearest expiry, so no "no-date" attempt was made for it
    assert all("expiry" in p for p in chain_calls)
    chains = store.load_frame("_shared", "option_chain")
    assert set(chains["stock"]) == {"BRITANNIA"} and len(chains) == 3

    class Nearest(Http):                 # only a call without a date returns the chain
        def get(self, url, params=None, headers=None, timeout=None):
            if url.endswith("/option-chain") and "expiry" not in params:
                calls.append(("option-chain", dict(params)))
                return R({"data": _v336_chain(expiry="2027-01-25")})
            if url.endswith("/option-chain"):
                calls.append(("option-chain", dict(params)))
                return R({"data": []})
            return super().get(url, params, headers, timeout)

    calls.clear()
    t, info = kotak.fetch_chain("BRITANNIA", dt.date(2027, 1, 25), http=Nearest(), raw_expiry="25-Jan-2027",
                                nearest=True)
    assert len(t) == 3 and [("expiry" in p) for _u, p in calls] == [True, False]
    # ...but a nearest chain for another date is not taken for this month
    with pytest.raises(kotak.KotakNoChain, match="nearest chain is 25-Jan-2027"):
        kotak.fetch_chain("BRITANNIA", dt.date(2027, 2, 23), http=Nearest(), raw_expiry="23-Feb-2027", nearest=True)


def test_v336_kotak_sync_stops_early_when_no_chain_ever_comes_back(tmp_path, monkeypatch):
    import datetime as dt

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import kotak

    monkeypatch.setattr(kotak.time, "sleep", lambda s: None)
    kotak.save_token("k" * 36)
    n = {"chain": 0}

    class R:
        status_code, headers = 200, {}

        def __init__(self, body):
            self._b = body

        def json(self):
            return self._b

    class Http:
        def get(self, url, params=None, headers=None, timeout=None):
            if url.endswith("/expiries"):
                return R({"expiries": ["2027-01-25", "2027-02-23"]})
            n["chain"] += 1
            return R({"data": []})

    stocks = [f"S{i}" for i in range(20)]
    res = kotak.sync(stocks, [dt.date(2027, 1, 25), dt.date(2027, 2, 23)], http=Http(), today=dt.date(2027, 1, 1))
    assert res["ok"] == [] and "Stopped after 5 stocks" in res["stopped"]
    assert {k.split()[0] for k in res["failed"]} == {f"S{i}" for i in range(5)}      # the other 15 not asked
    assert kotak.settings()["last_sync"]["stopped"] == res["stopped"]
    assert n["chain"] <= 5 * (3 + 2)              # per stock: Jan 3 tries (wide, default, no date), Feb 2


def test_v336_kotak_chain_with_strikes_far_from_the_share_price_is_not_saved(tmp_path, monkeypatch):
    import datetime as dt

    import pandas as pd

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import kotak, store

    monkeypatch.setattr(kotak.time, "sleep", lambda s: None)
    kotak.save_token("k" * 36)
    store.save_frame("_shared", "price_history", pd.DataFrame(
        {"stock": ["BRITANNIA", "BRITANNIA"], "date": pd.to_datetime(["2026-12-30", "2026-12-31"]),
         "open": 0.0, "high": 0.0, "low": 0.0, "close": [4590.0, 4598.1]}))
    paise = _v336_chain()
    for side in ("call", "put"):
        for leg in paise[side]:
            leg["instrument"]["strikePrice"] = str(float(leg["instrument"]["strikePrice"]) * 100)

    class R:
        status_code, headers = 200, {}

        def __init__(self, body):
            self._b = body

        def json(self):
            return self._b

    class Http:
        def __init__(self, body):
            self.body = body

        def get(self, url, params=None, headers=None, timeout=None):
            if url.endswith("/expiries"):
                return R({"expiries": ["2027-01-25"]})
            return R({"data": self.body})

    res = kotak.sync(["BRITANNIA"], [dt.date(2027, 1, 25)], http=Http(paise), today=dt.date(2027, 1, 1))
    assert res["ok"] == [] and "don't match the share price ₹4,598 — not saved" in res["failed"]["BRITANNIA Jan"]
    assert store.load_frame("_shared", "option_chain") is None
    res = kotak.sync(["BRITANNIA"], [dt.date(2027, 1, 25)], http=Http(_v336_chain()), today=dt.date(2027, 1, 1))
    assert res["ok"] == ["BRITANNIA Jan"]


def test_v336_kotak_diagnose_shows_each_reply_and_never_the_token(tmp_path, monkeypatch):
    import datetime as dt

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import kotak

    secret = "ec6a746c-e44b-455e-abf2-c13352b2fc45"
    kotak.save_token(secret)

    class R:
        def __init__(self, body, code=200, text=""):
            self.status_code, self._b, self.headers, self.text = code, body, {}, text

        def json(self):
            if self._b is None:
                raise ValueError("not json")
            return self._b

    class Http:
        def get(self, url, params=None, headers=None, timeout=None):
            assert headers["Authorization"] == secret
            if url.endswith("/expiries"):
                return R({"exchange": "nse_fo", "underlying": "BRITANNIA", "expiries": ["2027-01-25", "2027-02-23"]})
            if "count" in params:
                return R({"data": [], "echo": secret})             # even an echoed token is blanked out
            if "expiry" in params:
                return R(None, 502, "<html>Bad gateway</html>")
            return R({"data": _v336_chain()})

    steps = kotak.diagnose("BRITANNIA", dt.date(2027, 1, 25), http=Http())
    assert [s["call"] for s in steps] == ["Expiry list", "Option chain · 60 strikes each side",
                                          "Option chain · Kotak's default width",
                                          "Option chain · nearest expiry, no date sent"]
    assert steps[0]["status"] == 200 and "2 expiries listed: 2027-01-25, 2027-02-23" in steps[0]["result"]
    assert steps[1]["reply"] == "{data: list[0], echo: text}" and "answered but sent no option chain" in steps[1]["result"]
    assert steps[2]["status"] == 502 and steps[2]["reply"] == "not JSON" and "Bad gateway" in steps[2]["excerpt"]
    assert steps[3]["result"].startswith("✅ 3 strikes (4,500–4,700), 3 with a price today, lot 125")
    assert steps[3]["excerpt"].startswith("first strike as sent: {")
    everything = repr(steps)
    assert secret not in everything and "<TOKEN>" in steps[1]["excerpt"]
    assert all("Authorization" not in repr(s["sent"]) for s in steps)


def _v336_data(tmp, monkeypatch, name):
    """Point the app at a fresh data dir (its own key) and forget cached key/engine."""
    from core import backup

    d = tmp / name
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(d))
    backup.reset_caches()
    return d


def test_v336_backup_round_trip_wrong_passphrase_tampering_and_undo(tmp_path, monkeypatch):
    import pandas as pd

    from core import backup, store

    _v336_data(tmp_path, monkeypatch, "srv")
    monkeypatch.delenv("LAKSHYA_SECRET_KEY", raising=False)
    store.save_users([{"slug": "mitul", "name": "Mitul"}, {"slug": "dad", "name": "Dad"}])
    store.save_frame("mitul", "trades", pd.DataFrame({"stock": ["RELIANCE"], "qty": [10]}))
    store.save_json("_shared", "kotak_settings", {"token_enc": "x", "count": 0})
    with pytest.raises(backup.BackupError, match="at least 8"):
        backup.make_backup("short", "short")
    with pytest.raises(backup.BackupError, match="don't match"):
        backup.make_backup("long enough 1", "long enough 2")
    blob, man = backup.make_backup("a long passphrase", "a long passphrase")
    assert blob.startswith(backup.MAGIC) and man["logins"] == 2 and man["key"] == "file"
    key = (tmp_path / "srv" / ".secret.key").read_bytes().strip()
    assert key not in blob and b"RELIANCE" not in blob and b"Mitul" not in blob    # nothing readable inside
    assert "key" in man and key.decode() not in repr(man)                          # the manifest holds no secret
    with pytest.raises(backup.BackupError, match="Wrong passphrase"):
        backup.open_backup(blob, "not the passphrase")
    bad = bytearray(blob)
    bad[len(bad) // 2] ^= 1
    with pytest.raises(backup.BackupError, match="Wrong passphrase — or the file is damaged"):
        backup.open_backup(bytes(bad), "a long passphrase")
    with pytest.raises(backup.BackupError, match="isn't a Lakshya backup"):
        backup.open_backup(b"PK\x03\x04 a zip", "a long passphrase")
    with pytest.raises(backup.BackupError, match="cut short"):
        backup.open_backup(blob[:30], "a long passphrase")
    c = backup.open_backup(blob, "a long passphrase")
    assert c.summary["logins"] == ["Dad", "Mitul"] and c.summary["key_included"] and c.summary["saved_tables"] == 1
    # the data changes after the backup, then the backup is restored while the engine is open
    store.save_frame("mitul", "trades", pd.DataFrame({"stock": ["TCS"], "qty": [1]}))
    store.save_users([{"slug": "mitul", "name": "Mitul"}])
    res = backup.restore(c)
    assert not res["key_changed"] and "before-restore-" in res["copy"]
    assert store.load_frame("mitul", "trades")["stock"].tolist() == ["RELIANCE"]
    assert [u["name"] for u in store.load_users()] == ["Mitul", "Dad"]
    assert [p.name.split("-2")[0] for p in backup.copies()] == ["before-restore"]
    backup.undo_last()                                        # back to TCS
    assert store.load_frame("mitul", "trades")["stock"].tolist() == ["TCS"]
    assert [p.name.split("-2")[0] for p in backup.copies()] == ["before-undo", "before-restore"]
    for _ in range(6):
        backup.safety_copy("x")
    assert len(backup.copies()) == backup.KEEP_COPIES          # only the newest are kept


def test_v336_backup_moves_to_a_new_server_with_a_different_key(tmp_path, monkeypatch):
    import pandas as pd

    from core import backup, kotak, store

    monkeypatch.delenv("LAKSHYA_SECRET_KEY", raising=False)
    _v336_data(tmp_path, monkeypatch, "old")
    store.save_users([{"slug": "mitul", "name": "Mitul"}])
    store.save_frame("mitul", "portfolio", pd.DataFrame({"stock": ["INFY"], "qty": [5]}))
    kotak.save_token("k" * 36)
    blob, _ = backup.make_backup("moving day 2027", "moving day 2027")
    old_key = (tmp_path / "old" / ".secret.key").read_bytes()

    new = _v336_data(tmp_path, monkeypatch, "new")             # a fresh server: its own key, one other login
    store.save_users([{"slug": "admin", "name": "Admin"}])
    store.save_frame("admin", "trades", pd.DataFrame({"stock": ["X"]}))
    assert (new / ".secret.key").read_bytes() != old_key
    res = backup.restore(backup.open_backup(blob, "moving day 2027"))
    assert res["key_changed"] and (new / ".secret.key").read_bytes().strip() == old_key.strip()
    assert oct((new / ".secret.key").stat().st_mode & 0o777) == "0o600"
    assert store.load_frame("mitul", "portfolio")["stock"].tolist() == ["INFY"]     # readable with the restored key
    assert kotak._token() == "k" * 36                           # the saved broker token came along, still encrypted
    assert [u["name"] for u in store.load_users()] == ["Mitul"]
    backup.undo_last()                                          # and back to the new server's own data and key
    assert store.load_frame("admin", "trades")["stock"].tolist() == ["X"]


def test_v336_backup_key_setting_mismatch_is_refused_before_anything_changes(tmp_path, monkeypatch):
    import pandas as pd

    from core import backup, store

    monkeypatch.delenv("LAKSHYA_SECRET_KEY", raising=False)
    _v336_data(tmp_path, monkeypatch, "file")
    store.save_frame("mitul", "trades", pd.DataFrame({"stock": ["RELIANCE"]}))
    blob, _ = backup.make_backup("a long passphrase", "a long passphrase")
    _v336_data(tmp_path, monkeypatch, "env")
    monkeypatch.setenv("LAKSHYA_SECRET_KEY", "some other server passphrase")
    backup.reset_caches()
    store.save_frame("other", "trades", pd.DataFrame({"stock": ["KEEP"]}))
    with pytest.raises(backup.BackupError, match="LAKSHYA_SECRET_KEY setting — remove that setting"):
        backup.open_backup(blob, "a long passphrase")
    assert store.load_frame("other", "trades")["stock"].tolist() == ["KEEP"]
    # a backup made where the key is the setting carries no key file, and restores where the setting matches
    blob2, man2 = backup.make_backup("a long passphrase", "a long passphrase")
    assert man2["key"].startswith("LAKSHYA_SECRET_KEY") and ".secret.key" not in man2["files"]
    assert backup.open_backup(blob2, "a long passphrase").key is None


def test_v336_backup_command_line_check_is_a_dry_run(tmp_path, monkeypatch, capsys):
    import getpass

    import pandas as pd

    from core import backup, store

    monkeypatch.delenv("LAKSHYA_SECRET_KEY", raising=False)
    _v336_data(tmp_path, monkeypatch, "cli")
    store.save_users([{"slug": "mitul", "name": "Mitul"}])
    store.save_frame("mitul", "trades", pd.DataFrame({"stock": ["RELIANCE"]}))
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "cli passphrase 1")
    out = tmp_path / "b.lakshya-backup"
    assert backup.main(["make", str(out)]) == 0
    assert oct(out.stat().st_mode & 0o777) == "0o600"
    store.save_frame("mitul", "trades", pd.DataFrame({"stock": ["CHANGED"]}))
    assert backup.main(["check", str(out)]) == 0
    text = capsys.readouterr().out
    assert "everything in it is intact" in text and "Logins (1): Mitul" in text and "Dry run" in text
    assert store.load_frame("mitul", "trades")["stock"].tolist() == ["CHANGED"]      # untouched
    monkeypatch.setattr("builtins.input", lambda prompt="": "no")
    assert backup.main(["restore", str(out)]) == 1
    assert backup.main(["restore", str(out), "--yes"]) == 0
    assert store.load_frame("mitul", "trades")["stock"].tolist() == ["RELIANCE"]
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "wrong passphrase")
    assert backup.main(["check", str(out)]) == 2 and "Wrong passphrase" in capsys.readouterr().err


def _v336_live_reply(spot="4599.00"):
    """Kotak Neo's real option-chain reply shape, as shown by Check one stock on 01-Jan-2027 (BRITANNIA
    25-Jan-2027): chain at the top level, short field names, all values as text, a spot block. Prices near the
    money are from the person's Kotak Neo screen; far strikes untraded (all "0"), like the real first strike."""
    seen = {4250: ("0", "12.95", "0", "150"), 4300: ("0", "17.50", "0", "300"), 4500: ("179.55", "54.00", "50", "1500"),
            4550: ("143.25", "71.00", "60", "700"), 4600: ("113.60", "93.95", "900", "900"),
            4650: ("88.00", "118.05", "300", "100"), 4700: ("69.40", "146.55", "1200", "300"),
            4800: ("40.20", "227.45", "800", "0"), 4900: ("24.00", "296.85", "500", "0")}

    def leg(k, opt):
        c, p, cv, pv = seen.get(k, ("0", "0", "0", "0"))
        ltp, vol = (c, cv) if opt == "CE" else (p, pv)
        return {"inst": {"neoSymbol": "nse_fo|35740", "symbol": f"BRITANNIA27JAN{k}{opt}", "optType": opt,
                         "strkPrc": str(k), "exp": "2027-01-25", "moneyness": "itm"},
                "quote": {"ltp": ltp, "o": "0", "h": "0", "l": "0", "c": "0", "pc": "0", "vol": vol},
                "oi": {"cur": "0", "prev": "0", "chg": "0", "chgPct": "0"}}

    strikes = [2400 + 50 * i for i in range(75)]
    return {"common_data": {"mktLot": "125", "multiplier": "1", "expiryDt": "2027-01-25", "unlSymbol": "BRITANNIA",
                            "exSeg": "nse_fo"},
            "call": [leg(k, "CE") for k in strikes], "put": [leg(k, "PE") for k in strikes],
            "future_contracts": [],
            "spot": {"exchId": "547", "exSeg": "nse_cm", "symbol": "BRITANNIA", "ltp": spot, "prevClose": "4594.40"},
            "future": {"exchId": "1", "symbol": "BRITANNIA27JANFUT", "ltp": "4621.00", "prevClose": "4615.00",
                       "expiry": "2027-01-25"}}


def test_v336_kotak_reads_the_live_reply_with_short_field_names():
    import math

    from core import kotak

    t, info = kotak.parse_chain(_v336_live_reply())
    assert len(t) == 75 and t["strike"].min() == 2400 and t["strike"].max() == 6100
    row = t.set_index("strike")
    assert row.at[4600.0, "c_ltp"] == 113.60 and row.at[4600.0, "p_ltp"] == 93.95
    assert math.isnan(row.at[4250.0, "c_ltp"]) and row.at[4250.0, "p_ltp"] == 12.95   # untraded side stays blank
    assert math.isnan(row.at[4800.0, "p_ltp"])                  # "227.45" but volume 0: not today's price
    assert math.isnan(row.at[2400.0, "c_ltp"]) and math.isnan(row.at[2400.0, "p_ltp"])  # all "0"
    assert info["traded"] == 9 and info["lot"] == 125 and info["spot"] == 4599.0 and info["spot_prev"] == 4594.4
    assert str(info["expiry"]) == "2027-01-25"
    # a strike of another expiry mixed in is ignored
    other = _v336_live_reply()
    other["call"][0]["inst"]["exp"] = "2027-02-23"
    other["call"][0]["quote"].update(ltp="9999", vol="5")
    t2, _ = kotak.parse_chain(other)
    assert t2.set_index("strike")["c_ltp"].max() < 9999
    # the share price: Kotak's spot when believable, else its previous close, else put-call parity
    assert kotak.chain_spot(t, info, 0.07, ref=4598.1) == 4599.0
    assert kotak.chain_spot(t, {**info, "spot": float("nan")}, 0.07, ref=4598.1) == 4594.4
    bad = {**info, "spot": 459900.0, "spot_prev": float("nan")}                           # paise: not believed
    assert 4500 < kotak.chain_spot(t, bad, 0.07, ref=4598.1) < 4700


def test_v336_kotak_sync_saves_the_live_reply_with_kotaks_spot(tmp_path, monkeypatch):
    import datetime as dt

    import pandas as pd

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import kotak, lots, store

    monkeypatch.setattr(kotak.time, "sleep", lambda s: None)
    kotak.save_token("k" * 36)

    class R:
        status_code, headers = 200, {}

        def __init__(self, body):
            self._b = body

        def json(self):
            return self._b

    class Http:
        def get(self, url, params=None, headers=None, timeout=None):
            if url.endswith("/expiries"):
                return R({"exchange": "nse_fo", "underlying": "BRITANNIA", "instrumentType": "option",
                          "expiries": ["2027-01-25", "2027-02-23", "2027-03-30"]})
            return R(_v336_live_reply())

    res = kotak.sync(["BRITANNIA"], [dt.date(2027, 1, 25)], http=Http(), today=dt.date(2027, 1, 1))
    assert res["ok"] == ["BRITANNIA Jan"] and res["rows"] == 75 and not res["failed"]
    ch = store.load_frame("_shared", "option_chain")
    assert set(ch["spot"]) == {4599.0} and set(ch["source"]) == {"Kotak Neo"} and set(ch["lot"]) == {125.0}
    assert pd.Timestamp(ch["listed_expiry"].iloc[0]).date() == dt.date(2027, 1, 25)
    assert kotak.settings().get("count", 60) == 60              # the wide chain worked first time: kept
    assert lots.get("BRITANNIA") == (125.0, "Kotak Neo")                 # lot size remembered from the chain


def test_v336_check_one_stock_only_ticks_a_chain_it_could_read(tmp_path, monkeypatch):
    import datetime as dt

    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    from core import kotak

    kotak.save_token("k" * 36)

    class R:
        status_code, headers, text = 200, {}, ""

        def __init__(self, body):
            self._b = body

        def json(self):
            return self._b

    def http_for(reply):
        class Http:
            def get(self, url, params=None, headers=None, timeout=None):
                if url.endswith("/expiries"):
                    return R({"expiries": ["2027-01-25"]})
                return R(reply)
        return Http()

    steps = kotak.diagnose("BRITANNIA", dt.date(2027, 1, 25), http=http_for(_v336_live_reply()))
    assert len(steps) == 2                                      # the first chain call worked: no fallbacks tried
    r = steps[1]["result"]
    assert r.startswith("✅ 75 strikes (2,400–6,100), 9 with a price today, lot 125, share price ₹4,599.00")
    assert "near the money: " in steps[1]["excerpt"] and "BRITANNIA27JAN4600" in steps[1]["excerpt"]
    unreadable = _v336_live_reply()
    for side in ("call", "put"):
        for leg in unreadable[side]:
            leg["instrument2"] = leg.pop("inst")                # fields Lakshya doesn't know
    steps = kotak.diagnose("BRITANNIA", dt.date(2027, 1, 25), http=http_for(unreadable))
    assert steps[1]["result"].startswith("⚠️ a chain came back (150 strikes) but none could be read — the first "
                                         "strike's fields are: quote, oi, instrument2")
    dead = _v336_live_reply()
    for side in ("call", "put"):
        for leg in dead[side]:
            leg["quote"]["vol"] = "0"
    steps = kotak.diagnose("BRITANNIA", dt.date(2027, 1, 25), http=http_for(dead))
    assert steps[1]["result"].startswith("⚠️ 75 strikes (2,400–6,100), but none traded today")
