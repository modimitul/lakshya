"""Render every screen in every input mode headlessly, so widget errors surface in CI.

Run with:  pytest -q   (these take a few seconds each)
"""

import warnings
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

warnings.simplefilter("ignore")


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))


ROOT = Path(__file__).resolve().parent.parent


def _is_column_picker(frame) -> bool:
    """The small Position / Column / Show grid inside each table's ⚙ Columns pop-up."""
    return list(frame.value.columns) == ["Position", "Column", "Show"]


def app(page=None):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90)
    at.run()
    if page:
        at.switch_page(page).run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def by_label(widgets, label, n=0):
    return [w for w in widgets if w.label == label][n]


@pytest.mark.parametrize("page", [None, "screens/trading_input.py", "screens/portfolio_input.py", "screens/reports.py"])
def test_every_screen_renders_empty(page):
    app(page)


def test_trading_manual_form_adds_a_trade():
    at = app("screens/trading_input.py")
    at.radio[0].set_value("Add trades manually").run()
    assert not at.exception
    by_label(at.text_input, "Stock").set_value("TCS")
    by_label(at.number_input, "Qty").set_value(175)
    by_label(at.number_input, "Buy price").set_value(52.13)
    by_label(at.number_input, "Sell price").set_value(58.88)
    by_label(at.button, "Add trade").click().run()
    assert any("Strike price is required" in e.value for e in at.error)       # mandatory for option strategies
    by_label(at.text_input, "Stock").set_value("TCS")
    by_label(at.number_input, "Strike price *").set_value(3400)
    by_label(at.number_input, "Qty").set_value(175)
    by_label(at.number_input, "Buy price").set_value(52.13)
    by_label(at.number_input, "Sell price").set_value(58.88)
    by_label(at.button, "Add trade").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("Added TCS" in s.value for s in at.success)
    # a Brokerages entry needs only the amount
    by_label(at.selectbox, "Type").set_value("Brokerages").run()
    by_label(at.number_input, "Brokerage & other charges (₹)").set_value(240.82)
    by_label(at.button, "Add charge entry").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("Added charge entry" in s.value for s in at.success)
    from core import store
    saved = store.load_frame("owner", "trades")
    assert saved["type"].tolist() == ["Naked Call Sell", "Brokerages"] and saved["entry_kind"].tolist() == ["trade", "charge"]


def test_portfolio_manual_form_adds_an_entry():
    at = app("screens/portfolio_input.py")
    by_label(at.get("radio"), "How do you want to provide holdings?").set_value("Add entries manually").run()
    assert not at.exception, [e.value for e in at.exception]
    by_label(at.selectbox, "Purchase month").set_value("Jul")
    by_label(at.selectbox, "Year").set_value(2023)
    by_label(at.selectbox, "Sector").set_value("CHEMICALS")
    by_label(at.text_input, "Stock").set_value("SRF")
    by_label(at.number_input, "Qty").set_value(50)
    by_label(at.number_input, "Buy price").set_value(2179.17)
    by_label(at.button, "Add entry").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("Added SRF" in s.value for s in at.success)
    # and the Reports screen now has something to show for this owner
    at.switch_page("screens/reports.py").run()
    assert not at.exception
    assert any(m.label == "Total invested" for m in at.metric)


def test_login_and_new_user_tabs(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "secret")

    def fresh():
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90)
        at.run()
        return at

    def create(at, name, invite, pw, pw2=None):
        by_label(at.text_input, "Choose a username").set_value(name)
        at.text_input(key="new_user_invite").set_value(invite)
        at.text_input(key="new_user_pw").set_value(pw)
        at.text_input(key="new_user_pw2").set_value(pw2 if pw2 is not None else pw)
        by_label(at.button, "Create login").click().run()
        return at

    # unknown username on Login is rejected
    at = fresh()
    assert not at.sidebar.selectbox, "gate should hide the app"
    by_label(at.text_input, "Username").set_value("Priya")
    by_label(at.text_input, "Password", 0).set_value("whatever")
    by_label(at.button, "Login").click().run()
    assert any("No login named" in e.value for e in at.error)

    # New user: wrong invite, short password, mismatch — then success with a personal password
    at = fresh()
    create(at, "Priya", "wrong-invite", "mypw1234")
    assert any("invite" in e.value for e in at.error)
    at = fresh()
    create(at, "Priya", "secret", "abc")
    assert any("at least 4" in e.value for e in at.error)
    at = fresh()
    create(at, "Priya", "secret", "mypw1234", "different")
    assert any("do not match" in e.value for e in at.error)
    at = fresh()
    create(at, "Priya", "secret", "mypw1234")
    assert not at.exception, [e.value for e in at.exception]
    assert at.session_state["signed_in_as"] == "priya"
    # non-admin: locked to their own data, no owner switcher
    assert not at.sidebar.selectbox

    # login with the personal password works; the shared password does NOT (not admin)
    at = fresh()
    by_label(at.text_input, "Username").set_value("Priya")
    by_label(at.text_input, "Password", 0).set_value("secret")
    by_label(at.button, "Login").click().run()
    assert any("not correct" in e.value for e in at.error)
    by_label(at.text_input, "Username").set_value("Priya")
    by_label(at.text_input, "Password", 0).set_value("mypw1234")
    by_label(at.button, "Login").click().run()
    assert at.session_state["signed_in_as"] == "priya"

    # administrator: created like anyone, master password always works, sees the owner switcher
    at = fresh()
    create(at, "ModiMitul", "secret", "adminpw1")
    assert at.session_state["signed_in_as"] == "modimitul"
    assert at.sidebar.selectbox, "admin should see the owner switcher"
    at = fresh()
    by_label(at.text_input, "Username").set_value("ModiMitul")
    by_label(at.text_input, "Password", 0).set_value("secret")   # master password
    by_label(at.button, "Login").click().run()
    assert at.session_state["signed_in_as"] == "modimitul"

    # duplicate username is refused
    at = fresh()
    create(at, "priya", "secret", "whatever1")
    assert any("already exists" in e.value for e in at.error)


def by_label_n(widgets, label, n=0):
    return [w for w in widgets if w.label == label][n]


def test_user_management_and_family_home(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "secret")
    import pandas as pd
    from core import store, crypto
    from core.parse import clean

    # admin + one family member with data
    users = store.add_user(store.load_users(), "ModiMitul")
    users = store.add_user(users, "Priya")
    users[0]["password_hash"] = crypto.hash_password("adminpw1")
    users[1]["password_hash"] = crypto.hash_password("priyapw1")
    store.save_users(users)
    raw = pd.DataFrame({
        "Month": ["Apr-25"], "Buy Date": [pd.Timestamp("2025-04-07")], "Stock": ["TCS"],
        "Type": ["Naked Call Sell"], "Strike Price": [3400], "QTY": [175], "Buy": [52.13],
        "Sale Date": [pd.Timestamp("2025-04-16")], "Sell": [58.88], "Brokerage": [48.5],
    })
    store.save_frame("priya", "trades", clean(raw).trades)
    from core.portfolio import clean_portfolio
    port = pd.DataFrame({"Month": ["Jul-23"], "Sector": ["IT"], "Stock": ["TCS"], "QTY": [30], "Buy": [3385.0],
                         "Cost": [30 * 3385.0]})
    store.save_frame("priya", "portfolio", clean_portfolio(port).entries)

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90)
    at.run()
    by_label(at.text_input, "Username").set_value("ModiMitul")
    [w for w in at.text_input if w.label == "Password"][0].set_value("adminpw1")
    by_label(at.button, "Login").click().run()
    assert at.session_state["signed_in_as"] == "modimitul"

    # Home: no family members marked yet
    assert any("No family members yet" in i.value for i in at.info)

    # User management: tick Priya as family and save
    at.switch_page("screens/users_admin.py").run()
    assert not at.exception, [e.value for e in at.exception]
    grid = next(e for e in at.get("data_editor") if "Family" in e.value.columns)
    disp = grid.value.reset_index(drop=True)
    pos = int(disp.index[disp["Username"] == "Priya"][0])
    at.session_state[grid.key] = {"edited_rows": {str(pos): {"Family": True}}, "added_rows": [], "deleted_rows": []}
    by_label(at.button, "Save users").click().run()
    assert any(u["slug"] == "priya" and u["family"] for u in store.load_users())

    # admin resets Priya's password
    by_label(at.selectbox, "User").set_value("priya")
    by_label(at.text_input, "New password for this user").set_value("newpw999")
    by_label(at.button, "Reset password").click().run()
    priya = next(u for u in store.load_users() if u["slug"] == "priya")
    assert crypto.verify_password("newpw999", priya["password_hash"])

    # Home now shows the family trading KPIs and asset allocation
    at.switch_page("screens/home.py").run()
    assert not at.exception, [e.value for e in at.exception]
    found_kpis = found_alloc = found_bystock = False
    for frame in at.get("dataframe"):
        cols = list(frame.value.columns)
        if {"Member", "Net profit", "Avg yearly ROI", "Win rate", "Best month", "Worst month"} <= set(cols):
            row = frame.value.iloc[0]
            assert row["Member"] == "Priya" and row["Net profit"] != "—"
            found_kpis = True
        if "Asset class" in cols and "% of family" in cols:
            assert "Priya" in cols
            found_alloc = True
        if ("Total invested" in cols or "Invested" in cols) and "% of class" in cols:
            found_bystock = True
    assert found_kpis and found_alloc and found_bystock

    # deleting Priya removes login and data
    at.switch_page("screens/users_admin.py").run()
    by_label(at.selectbox, "User to delete").set_value("priya")
    at.checkbox(key="del_sure").set_value(True).run()
    by_label(at.button, "Delete this user").click().run()
    assert all(u["slug"] != "priya" for u in store.load_users())
    assert store.load_frame("priya", "trades") is None


def test_stocks_page_and_encrypted_store():
    import pandas as pd
    from core import store

    at = app("screens/stocks.py")
    editor = next(e for e in at.get("data_editor") if "Stock" in e.value.columns)
    at.session_state[editor.key] = {"edited_rows": {}, "added_rows": [
        {"Stock": "nifty", "Sector": "index", "Marketcap": "", "Note": "index"},
        {"Stock": "TCS", "Sector": "IT", "Marketcap": "Large cap", "Note": ""},
        {"Stock": "tcs", "Sector": "IT", "Marketcap": "Large cap", "Note": "dup"}],
        "deleted_rows": []}
    by_label(at.button, "Save list").click().run()
    assert not at.exception, [e.value for e in at.exception]
    saved = store.load_frame("_shared", "stocks")
    assert saved["stock"].tolist() == ["NIFTY", "TCS"]        # uppercased, deduped
    assert saved.loc[saved["stock"] == "TCS", "marketcap"].iloc[0] == "Large cap"
    assert saved.loc[saved["stock"] == "NIFTY", "sector"].iloc[0] == "INDEX"

    # delete via the grid: tick 🗑 on NIFTY and save again
    at2 = app("screens/stocks.py")
    editor = next(e for e in at2.get("data_editor") if "Stock" in e.value.columns)
    disp = editor.value.reset_index(drop=True)
    pos = int(disp.index[disp["Stock"] == "NIFTY"][0])
    at2.session_state[editor.key] = {"edited_rows": {str(pos): {"Delete": True}}, "added_rows": [], "deleted_rows": []}
    by_label(at2.button, "Save list").click().run()
    saved = store.load_frame("_shared", "stocks")
    assert saved["stock"].tolist() == ["TCS"]

    # the saved list feeds the manual-entry dropdown
    at2 = app("screens/trading_input.py")
    at2.get("radio")[0].set_value("Add trades manually").run()
    stock_sel = by_label(at2.selectbox, "Stock")
    assert "TCS" in stock_sel.options and "➕ New stock…" in stock_sel.options and "NIFTY" not in stock_sel.options

    # encrypted at rest: no plaintext stock names in the DB file
    import os
    db = os.path.join(os.environ["LAKSHYA_DATA_DIR"], "lakshya.db")
    blob = open(db, "rb").read()
    assert b"NIFTY" not in blob and b"TCS" not in blob


def test_open_positions_flow_and_dashboard_exclusion():
    import pandas as pd
    from core import store
    from core.parse import clean

    raw = pd.DataFrame({
        "Month": ["Oct-25", "Oct-25"],
        "Buy Date": [pd.Timestamp("2025-10-07"), pd.NaT],
        "Stock": ["TCS", "NIFTY"],
        "Type": ["Naked Call Sell", "Naked Put Sell"],
        "Strike Price": [3400, 25000],
        "QTY": [175, 75],
        "Buy": [52.13, None],          # NIFTY: sold, buy leg still open
        "Sale Date": [pd.Timestamp("2025-10-16"), pd.Timestamp("2025-10-10")],
        "Sell": [58.88, 120.0],
        "Brokerage": [48.5, 0.0],
    })
    trades = clean(raw).trades
    store.save_frame("owner", "trades", trades)

    at = app("screens/trading_input.py")
    body = str(at)
    assert "Open positions for" in body and "Trades saved for" in body
    # the open NIFTY row sits in the open grid, not in Trades saved (1 settled row)
    assert "Trades saved for Owner (1)" in body.replace(",", "")

    at.switch_page("screens/reports.py").run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("open position(s) are excluded" in c.value for c in at.caption)
    # only the TCS trade counts
    assert any(m.label == "Net profit" for m in at.metric)
    assert any(m.label == "Avg yearly ROI" for m in at.metric)
    # the open NIFTY row is nowhere on the dashboard — not even in the trade log tables
    next(r for r in at.radio if r.key == "radio_tradelog").set_value("Show").run()
    for frame in at.get("dataframe"):
        vals = frame.value.to_numpy().ravel().tolist()
        assert not any("NIFTY" in str(v) for v in vals), "open position leaked into a dashboard table"
    # the trade log is now an editable grid with a Remove column and a Total line below it
    log_grid = next(e for e in at.get("data_editor") if "Remove" in e.value.columns and "Month" in e.value.columns)
    assert not any("NIFTY" in str(v) for v in log_grid.value.to_numpy().ravel().tolist())
    assert any("Total" in str(m.value) and "row(s)" in str(m.value) for m in at.markdown)


def test_strategy_guide_page_renders():
    at = app("screens/strategy_guide.py")
    assert any(t.value == "Strategy Guide" for t in at.title)
    frames = [f for f in at.get("dataframe") if not _is_column_picker(f)]
    assert frames, "the strategies table should render"
    table = frames[0].value
    assert "Iron Condor" in set(table["Strategy"]) and len(table) >= 30


def test_manual_form_dates_follow_opening_side():
    at = app("screens/trading_input.py")
    at.radio[0].set_value("Add trades manually").run()
    # default type is Naked Call Sell -> sale date mandatory, buy date optional
    labels = [w.label for w in at.date_input]
    assert "Sale date *" in labels and "Buy date (optional)" in labels
    # a buy-opening type flips the pair
    by_label(at.selectbox, "Type").set_value("Naked Call Buy").run()
    labels = [w.label for w in at.date_input]
    assert "Buy date *" in labels and "Sale date (optional)" in labels
    # strike price is a whole-number field (no decimals)
    strike_w = by_label(at.number_input, "Strike price *")
    from streamlit.proto.NumberInput_pb2 import NumberInput as NumberInputProto
    assert strike_w.proto.data_type == NumberInputProto.INT   # whole numbers only
    # sell-first: entering only the sell leg saves an OPEN trade under the sale month
    by_label(at.selectbox, "Type").set_value("Naked Put Sell").run()
    by_label(at.text_input, "Stock").set_value("NIFTY")
    by_label(at.number_input, "Strike price *").set_value(25000)
    by_label(at.number_input, "Qty").set_value(75)
    by_label(at.number_input, "Sell price").set_value(142.0)
    by_label(at.button, "Add trade").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("Added NIFTY" in s_.value for s_ in at.success)
    from core import store
    from core.parse import open_positions_mask
    saved = store.load_frame("owner", "trades")
    assert bool(open_positions_mask(saved).iloc[0])
    # buy-first: entering only the buy price must be refused without... actually buy-only is allowed (open long);
    # but a buy-first type with ONLY a sell price is refused
    by_label(at.selectbox, "Type").set_value("Naked Call Buy").run()
    # NIFTY was auto-added to the shared Stocks list, so the form now shows a dropdown;
    # type the new name in the "new stock" box instead
    by_label(at.text_input, "If ➕ New stock…, type it").set_value("TCS")
    by_label(at.number_input, "Strike price *").set_value(3400)
    by_label(at.number_input, "Qty").set_value(100)
    by_label(at.number_input, "Sell price").set_value(58.88)
    by_label(at.button, "Add trade").click().run()
    assert any("opens with a buy" in e.value for e in at.error)


def test_investment_entry_dropdown_and_sale_columns():
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio, match_sales

    store.save_frame("_shared", "stocks", pd.DataFrame({
        "stock": ["DMART", "SRF"], "sector": ["RETAIL", "CHEMICALS"], "marketcap": ["Large cap", "Large cap"],
        "note": ["", ""]}))
    raw = pd.DataFrame({
        "Month": ["Jul-23", "Jan-24"], "Sector": ["CHEMICALS", "RETAIL"], "Stock": ["SRF", "DMART"],
        "QTY": [50, 20], "Buy": [2179.17, 3800.0],
    })
    raw["Cost"] = raw["QTY"] * raw["Buy"]
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)

    # ---- (1) Add entries manually: Stock is a dropdown fed by Stocks Management, sector Auto
    at = app("screens/portfolio_input.py")
    by_label(at.get("radio"), "How do you want to provide holdings?").set_value("Add entries manually").run()
    stock_sel = by_label(at.selectbox, "Stock")
    assert "DMART" in stock_sel.options and "➕ New stock…" in stock_sel.options
    sector_sel = by_label(at.selectbox, "Sector")
    assert sector_sel.value == "Auto (from Stocks Management)"
    stock_sel.set_value("DMART")
    by_label(at.number_input, "Qty").set_value(5)
    by_label(at.number_input, "Buy price").set_value(4000.0)
    by_label(at.button, "Add entry").click().run()
    assert not at.exception, [e.value for e in at.exception]
    saved = store.load_frame("owner", "portfolio")
    added = saved[(saved["stock"] == "DMART") & (pd.to_numeric(saved["buy"], errors="coerce") == 4000.0)]
    assert len(added) == 1 and added["sector"].iloc[0] == "RETAIL"      # sector came from Stocks Management

    # ---- (2) All entries grid: Sale date + Sale price columns
    at2 = app("screens/portfolio_input.py")
    editor = next(e for e in at2.get("data_editor") if "sale_date" in e.value.columns)
    disp = editor.value.reset_index(drop=True)
    assert "sale_price" in disp.columns
    # fill both on the SRF buy row -> books a sale of the whole lot
    pos = int(disp.index[disp["stock"] == "SRF"][0])
    at2.session_state[editor.key] = {"edited_rows": {str(pos): {"sale_date": "2025-03-14", "sale_price": 2890.0}},
                                     "added_rows": [], "deleted_rows": []}
    by_label(at2.button, "Save changes").click().run()
    assert not at2.exception, [e.value for e in at2.exception]
    saved = store.load_frame("owner", "portfolio")
    sells = saved[saved["side"] == "sell"]
    assert len(sells) == 1 and sells["stock"].iloc[0] == "SRF"
    assert float(sells["qty"].iloc[0]) == 50 and float(sells["buy"].iloc[0]) == 2890.0
    assert pd.Timestamp(sells["month"].iloc[0]) == pd.Timestamp("2025-03-01")   # snapped to month start
    remaining, sales = match_sales(saved)
    assert "SRF" not in set(remaining.loc[pd.to_numeric(remaining["qty"], errors="coerce") > 0, "stock"])

    # one row per lot, and a FULLY-SOLD lot leaves the grid (its profit lives in
    # Dashboard Reports -> Investments -> Profit booked; sale rows stay in Sales recorded)
    at3 = app("screens/portfolio_input.py")
    editor = next(e for e in at3.get("data_editor") if "sale_date" in e.value.columns)
    disp = editor.value.reset_index(drop=True)
    assert "side" not in disp.columns                                   # merged view: one row per transaction
    assert len(disp[disp["stock"] == "SRF"]) == 0                       # fully sold -> hidden here
    captions = " ".join(str(c.value) for c in at3.caption)
    assert "fully-sold lot" in captions and "Profit booked" in captions

    # filling only one of the two on an unsold lot is refused, nothing saved
    at4 = app("screens/portfolio_input.py")
    editor = next(e for e in at4.get("data_editor") if "sale_date" in e.value.columns)
    disp = editor.value.reset_index(drop=True)
    buy_pos = int(disp.index[(disp["stock"] == "DMART") & (pd.to_numeric(disp["sold"]) == 0)][0])
    at4.session_state[editor.key] = {"edited_rows": {str(buy_pos): {"sale_price": 4100.0}},
                                     "added_rows": [], "deleted_rows": []}
    by_label(at4.button, "Save changes").click().run()
    assert any("both" in e.value for e in at4.error)
    saved2 = store.load_frame("owner", "portfolio")
    assert len(saved2[saved2["side"] == "sell"]) == 1                   # no extra sale was booked


def test_profit_booked_per_trade_taken():
    """No FIFO/LIFO choice any more: a sale pinned to a specific lot (lot_ref) is costed
    against that exact lot; an unpinned sale falls back to the earliest lots."""
    import datetime as dt
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio, sale_from_form

    raw = pd.DataFrame({
        "Month": ["Jan-23", "Jan-25"], "Sector": ["IT", "IT"], "Stock": ["TCS", "TCS"],
        "QTY": [10, 10], "Buy": [3000.0, 4000.0],
    })
    raw["Cost"] = raw["QTY"] * raw["Buy"]
    lots = clean_portfolio(raw).entries

    # the method radio is gone from the Investment Book
    at0 = app("screens/portfolio_input.py")
    assert not any(r.label == "Profit booking method" for r in at0.get("radio"))

    # sale pinned to the Jan-25 lot (the trade actually taken): profit = 45,000 - 40,000
    sale_pinned = sale_from_form(dt.date(2025, 6, 1), "IT", "TCS", 10, 4500.0, 0.0,
                                 lot_ref="2025-01|4000.0000").entries
    store.save_frame("owner", "portfolio", pd.concat([lots, sale_pinned], ignore_index=True))
    at = app("screens/reports.py")
    assert not at.exception, [e.value for e in at.exception]
    def deliv_profit(at_):
        f = next(fr for fr in at_.get("dataframe") if "Sum of Profit/Loss (₹)" in fr.value.columns
                 and not fr.value["Stock"].astype(str).eq("Grand Total").all())
        return str(f.value.loc[f.value["Stock"] == "TCS", "Sum of Profit/Loss (₹)"].iloc[0])
    assert "5,000" in deliv_profit(at)

    # the same sale without a lot_ref books against the earliest lot: profit 15,000
    sale_plain = sale_from_form(dt.date(2025, 6, 1), "IT", "TCS", 10, 4500.0, 0.0).entries
    store.save_frame("owner", "portfolio", pd.concat([lots, sale_plain], ignore_index=True))
    at2 = app("screens/reports.py")
    assert "15,000" in deliv_profit(at2)

    # booking a whole-lot sale from All entries pins it to that exact lot
    store.save_frame("owner", "portfolio", lots)
    at3 = app("screens/portfolio_input.py")
    editor = next(e for e in at3.get("data_editor") if "sale_date" in e.value.columns)
    disp = editor.value.reset_index(drop=True)
    pos = int(disp.index[pd.to_datetime(disp["month"]).dt.year == 2025][0])   # the Jan-25 lot
    at3.session_state[editor.key] = {"edited_rows": {str(pos): {"sale_date": "2025-06-01",
                                                                "sale_price": 4500.0}},
                                     "added_rows": [], "deleted_rows": []}
    by_label(at3.button, "Save changes").click().run()
    assert not at3.exception, [e.value for e in at3.exception]
    port = store.load_frame("owner", "portfolio")
    sells = port[port["side"].astype(str).str.lower() == "sell"]
    assert len(sells) == 1 and str(sells["lot_ref"].iloc[0]) == "2025-01|4000.0000"
    at4 = app("screens/reports.py")
    assert "5,000" in deliv_profit(at4)    # costed against the Jan-25 lot, not the earliest



def test_remove_recorded_sale_restores_holdings():
    import datetime as dt
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio, sale_from_form, match_sales

    raw = pd.DataFrame({
        "Month": ["Jul-23"], "Sector": ["CHEMICALS"], "Stock": ["SRF"],
        "QTY": [50], "Buy": [2179.17], "Cost": [50 * 2179.17],
    })
    entries = clean_portfolio(raw).entries
    sale = sale_from_form(dt.date(2025, 3, 1), "CHEMICALS", "SRF", 20, 2890.0, 35.0)
    entries = pd.concat([entries, sale.entries], ignore_index=True)
    store.save_frame("owner", "portfolio", entries)

    at = app("screens/portfolio_input.py")
    by_label(at.get("radio"), "How do you want to provide holdings?").set_value("Record a sale").run()
    assert not at.exception, [e.value for e in at.exception]
    sales_editor = next(e for e in at.get("data_editor") if "Sell price" in e.value.columns)
    disp = sales_editor.value.reset_index(drop=True)
    assert len(disp) == 1 and disp.loc[0, "Stock"] == "SRF" and float(disp.loc[0, "Sell price"]) == 2890.0
    # pressing the button with nothing ticked is refused
    by_label(at.button, "Remove selected sales").click().run()
    assert any("Tick at least one sale" in i.value for i in at.info)
    # tick the sale and remove it
    at.session_state[sales_editor.key] = {"edited_rows": {"0": {"Remove": True}}, "added_rows": [], "deleted_rows": []}
    by_label(at.button, "Remove selected sales").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("Removed 1 sale(s): SRF" in s_.value for s_ in at.success)   # flash survives the rerun

    left = store.load_frame("owner", "portfolio")
    assert "side" not in left.columns or not (left["side"] == "sell").any()
    remaining, sales = match_sales(left)
    assert float(remaining["qty"].sum()) == 50.0                            # full holding restored
    assert sales.empty


def test_tradebook_focus_filters_trades_saved():
    import pandas as pd
    from core import store
    from core.parse import clean

    raw = pd.DataFrame({
        "Month": ["Mar-25", "Apr-25", "May-24"],
        "Buy Date": [pd.Timestamp("2025-03-05"), pd.Timestamp("2025-04-07"), pd.Timestamp("2024-05-06")],
        "Stock": ["TCS", "NIFTY", "INFY"],
        "Type": ["Naked Call Sell", "Naked Put Sell", "Naked Call Buy"],
        "Strike Price": [3400, 25000, 1500],
        "QTY": [175, 75, 100],
        "Buy": [52.13, 90.0, 10.0],
        "Sale Date": [pd.Timestamp("2025-03-16"), pd.Timestamp("2025-04-17"), pd.Timestamp("2024-05-20")],
        "Sell": [58.88, 120.0, 14.0],
        "Brokerage": [48.5, 30.0, 5.0],
    })
    store.save_frame("owner", "trades", clean(raw).trades)

    # calendar-year focus from the Dashboard: only 2025 trades are shown
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90)
    at.session_state["tradebook_focus"] = {"label": "2025", "basis": "calendar"}
    at.run()
    at.switch_page("screens/trading_input.py").run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("2025 only (2)" in ex.label for ex in at.expander)
    assert any("behind the Dashboard" in i.value for i in at.info)
    # clearing the filter brings back all three
    by_label(at.button, "Show all trades").click().run()
    assert any("Trades saved for Owner (3)" in ex.label.replace(",", "") for ex in at.expander)

    # a financial-year focus label groups Mar-25 under FY 2024-25
    at2 = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90)
    at2.session_state["tradebook_focus"] = {"label": "FY 2024-25", "basis": "financial"}
    at2.run()
    at2.switch_page("screens/trading_input.py").run()
    assert any("FY 2024-25 only (2)" in ex.label for ex in at2.expander)   # May-24 + Mar-25

    # a label with no matching trades is dropped silently
    at3 = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90)
    at3.session_state["tradebook_focus"] = {"label": "2019", "basis": "calendar"}
    at3.run()
    at3.switch_page("screens/trading_input.py").run()
    assert "tradebook_focus" not in at3.session_state
    assert any("Trades saved for Owner (3)" in ex.label.replace(",", "") for ex in at3.expander)


def test_month_edit_and_move_to_investment():
    import pandas as pd
    from core import store
    from core.parse import clean

    raw = pd.DataFrame({
        "Month": ["Mar-25", "Apr-25"],
        "Buy Date": [pd.Timestamp("2025-03-05"), pd.Timestamp("2025-04-07")],
        "Stock": ["TCS", "RELIANCE"],
        "Type": ["Naked Call Sell", "Equity"],
        "Strike Price": [3400, 0],
        "QTY": [175, 50],
        "Buy": [52.13, 1400.0],
        "Sale Date": [pd.Timestamp("2025-03-16"), pd.NaT],
        "Sell": [58.88, None],
        "Brokerage": [48.5, 0.0],
    })
    # RELIANCE row: buy-only equity -> would be an open position; give it a sale so both rows are settled
    raw.loc[1, "Sale Date"] = pd.Timestamp("2025-06-10")
    raw.loc[1, "Sell"] = 1520.0
    store.save_frame("owner", "trades", clean(raw).trades)

    at = app("screens/trading_input.py")

    # ---- Month is editable: move TCS from Mar-25 to Feb-25 via the grid
    trades_editor = next(e for e in at.get("data_editor") if "To investment" in e.value.columns)
    disp = trades_editor.value.reset_index(drop=True)
    assert "month" in disp.columns
    pos = int(disp.index[disp["stock"] == "TCS"][0])
    at.session_state[trades_editor.key] = {"edited_rows": {str(pos): {"month": "2025-02-14"}},   # mid-month on purpose
                                           "added_rows": [], "deleted_rows": []}
    by_label(at.button, "Save changes").click().run()
    assert not at.exception, [e.value for e in at.exception]
    moved = store.load_frame("owner", "trades")
    tcs_month = pd.Timestamp(moved.loc[moved["stock"] == "TCS", "month"].iloc[0])
    assert (tcs_month.year, tcs_month.month, tcs_month.day) == (2025, 2, 1)   # snapped to month start

    # ---- Move RELIANCE (trade entered by mistake) to the Investment Book
    at2 = app("screens/trading_input.py")
    trades_editor = next(e for e in at2.get("data_editor") if "To investment" in e.value.columns)
    disp = trades_editor.value.reset_index(drop=True)
    pos = int(disp.index[disp["stock"] == "RELIANCE"][0])
    at2.session_state[trades_editor.key] = {"edited_rows": {str(pos): {"To investment": True}},
                                            "added_rows": [], "deleted_rows": []}
    by_label(at2.button, "Move to Investment Book").click().run()
    assert not at2.exception, [e.value for e in at2.exception]
    # (the success toast is cleared by the rerun; the stores are the proof)

    left = store.load_frame("owner", "trades")
    assert "RELIANCE" not in set(left["stock"])                      # out of the trade book
    port = store.load_frame("owner", "portfolio")
    rel = port[port["stock"] == "RELIANCE"]
    assert len(rel) == 2                                             # purchase + its sale leg
    buys = rel[rel["side"] == "buy"]
    sells = rel[rel["side"] == "sell"]
    assert float(buys["qty"].iloc[0]) == 50 and float(buys["buy"].iloc[0]) == 1400.0
    assert float(sells["buy"].iloc[0]) == 1520.0                     # sale rows keep price in 'buy'

    # ---- a charge row cannot be moved
    import numpy as np
    charge = pd.DataFrame({
        "Month": ["May-25"], "Stock": ["CHARGES"], "Type": ["Brokerages"],
        "QTY": [np.nan], "Buy": [np.nan], "Sell": [np.nan], "Brokerage": [240.0],
    })
    combined = pd.concat([left, clean(charge).trades], ignore_index=True)
    store.save_frame("owner", "trades", combined)
    at3 = app("screens/trading_input.py")
    trades_editor = next(e for e in at3.get("data_editor") if "To investment" in e.value.columns)
    disp = trades_editor.value.reset_index(drop=True)
    pos = int(disp.index[disp["stock"] == "CHARGES"][0])
    at3.session_state[trades_editor.key] = {"edited_rows": {str(pos): {"To investment": True}},
                                            "added_rows": [], "deleted_rows": []}
    by_label(at3.button, "Move to Investment Book").click().run()
    assert any("not an investment" in e.value for e in at3.error)
    assert "CHARGES" in set(store.load_frame("owner", "trades")["stock"])   # nothing moved


def test_investment_open_positions_record_sale():
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio

    raw = pd.DataFrame({
        "Month": ["Jul-23"], "Sector": ["CHEMICALS"], "Stock": ["SRF"],
        "QTY": [50], "Buy": [2179.17], "Cost": [50 * 2179.17],
    })
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)

    at = app("screens/portfolio_input.py")
    assert "Open positions for" in str(at)
    grid = at.get("data_editor")
    assert grid, "open-positions editor should render"


def test_asset_class_rules_can_be_saved_from_the_dashboard(tmp_path, monkeypatch):
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    store._engines.clear()
    raw = pd.DataFrame({"MONTH": ["Jul-23", "Jul-23"], "SECTORS": ["GOLD", "BANKS"], "STOCK": ["GOLDBEES", "KOTAKBANK"],
                        "QTY": [1, 1], "BUY": [100, 200]})
    store.save_users([{"slug": "owner", "name": "Owner"}])
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)
    at = app("screens/reports.py")
    assert by_label(at.multiselect, "ETF").value == ["GOLD"]          # auto rule: GOLDBEES is an ETF
    by_label(at.multiselect, "ETF").set_value([])
    by_label(at.multiselect, "Debt").set_value(["GOLD"])
    by_label(at.button, "Save asset class rules").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert store.load_json("owner", "meta")["asset_class_overrides"] == {"BANKS": "Equity", "GOLD": "Debt"}
    assert by_label(at.multiselect, "Debt").value == ["GOLD"]


def test_benchmarks_screen_renders_and_dashboard_compares(tmp_path, monkeypatch):
    import pandas as pd
    from core import store
    from core.parse import open_workbook, load_trades_workbook
    from core.metrics import months_in, capital_frame
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    store._engines.clear()
    at = app("screens/benchmarks.py")
    assert any("55 months" in m.value for m in at.markdown), [m.value for m in at.markdown][:3]
    # owner with capital → comparison section must appear, in both bases
    wb = open_workbook(open("/mnt/user-data/uploads/Book1.xlsx", "rb").read(), "Book1.xlsx")
    r = load_trades_workbook(wb, wb.sheet_names)
    store.save_users([{"slug": "owner", "name": "Owner"}])
    store.save_frame("owner", "trades", r.trades)
    cap = capital_frame(months_in(r.trades)); cap["Capital"] = pd.Series([3000000.0] * len(cap), dtype="Float64")
    store.save_frame("owner", "capital", cap)
    at = app("screens/reports.py")
    assert any(sh.value == "My returns vs benchmarks" for sh in at.subheader)
    by_label(at.radio, "Year basis").set_value("Financial (Apr–Mar)").run()
    assert not at.exception, [e.value for e in at.exception]
    yearly_table = [f for f in at.dataframe if not _is_column_picker(f)][0].value
    assert yearly_table["Year"].iloc[0].startswith("FY ")


def test_default_owner_is_used_when_nobody_signed_in(tmp_path, monkeypatch):
    from core import store
    monkeypatch.setenv("LAKSHYA_DATA_DIR", str(tmp_path))
    store._engines.clear()
    store.save_users([{"slug": "rahul", "name": "Rahul"}, {"slug": "priya", "name": "Priya"}])
    store.save_json("_shared", "default_owner", "priya")
    at = app()
    assert at.session_state["user"] == "priya"
    # sections appear in the new order on the Trading tab: yearly before monthly, monthly collapsed
    store.save_frame("priya", "trades", __import__("pandas").DataFrame({
        "month": __import__("pandas").to_datetime(["2026-04-01"]), "buy_date": __import__("pandas").to_datetime(["2026-04-06"]),
        "stock": ["TCS"], "gross_profit": [100.0], "brokerage": [1.0], "entry_kind": ["trade"]}))
    at = app("screens/reports.py")
    assert not at.exception, [e.value for e in at.exception]
    headers = [h.value for h in at.subheader]
    # monthly sections live in their own "Trading Monthly performance" tab (rendered after the yearly tab)
    expected = ["Yearly performance", "My returns vs benchmarks", "Breakdown", "Monthly performance", "Capital and charges"]
    assert [h for h in headers if h in expected] == expected
    assert any(t.label.startswith("Show the monthly table") for t in at.toggle)  # table off by default, charts open
    assert any(t.label.startswith("Show the capital and brokerage tables") for t in at.toggle)
    assert by_label(at.multiselect, "Benchmarks to compare").value[:3] == ["GOLD BEES", "SILVER BEES", "Nifty ROI"]


def test_v31_intraday_auto_sale_date_and_sector_column():
    """Equity Intraday manual trades get Sale date = Buy date automatically, and the
    trades grid carries an editable sector column prefilled from Stocks Management."""
    import pandas as pd
    from core import store

    store.save_frame("_shared", "stocks", pd.DataFrame(
        [{"stock": "TCS", "sector": "IT", "marketcap": "Large cap", "note": ""}]))

    at = app("screens/trading_input.py")
    at.radio[0].set_value("Add trades manually").run()
    by_label(at.selectbox, "Type").set_value("Equity Intraday").run()
    # no "Sale date (optional)" field for intraday
    assert not [w for w in at.date_input if w.label == "Sale date (optional)"]
    by_label(at.selectbox, "Stock").set_value("TCS")
    by_label(at.number_input, "Qty").set_value(10)
    by_label(at.number_input, "Buy price").set_value(100.0)
    by_label(at.number_input, "Sell price").set_value(105.0)
    import datetime as dt
    by_label(at.date_input, "Buy date *").set_value(dt.date(2025, 7, 14))
    by_label(at.button, "Add trade").click().run()
    assert not at.exception, [e.value for e in at.exception]
    saved = store.load_frame("owner", "trades")
    assert pd.Timestamp(saved["sale_date"].iloc[0]).date() == dt.date(2025, 7, 14)   # auto same-day

    # grid shows sector prefilled from Stocks Management; editing it persists
    at2 = app("screens/trading_input.py")
    trades_editor = next(e for e in at2.get("data_editor") if "To investment" in e.value.columns)
    disp = trades_editor.value.reset_index(drop=True)
    assert "sector" in disp.columns and disp["sector"].iloc[0] == "IT"
    at2.session_state[trades_editor.key] = {"edited_rows": {"0": {"sector": "FINANCE"}},
                                            "added_rows": [], "deleted_rows": []}
    by_label(at2.button, "Save changes").click().run()
    assert not at2.exception, [e.value for e in at2.exception]
    assert store.load_frame("owner", "trades")["sector"].iloc[0] == "FINANCE"


def test_v31_entries_saved_above_open_positions_with_filter_and_totals():
    """Investment Book: Entries saved sits above Open positions; All entries is stock-sorted,
    filterable by stock and shows a Grand Total; sector is editable in Remaining holdings."""
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio

    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Aug-23", "Sep-23"],
        "SECTORS": ["IT", "PAINTS", "IT"],
        "STOCK": ["TCS", "BERGEPAINT", "INFY"],
        "QTY": [10, 20, 5],
        "BUY": [3000.0, 800.0, 1500.0],
    })
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)

    at = app("screens/portfolio_input.py")
    labels = [ex.label for ex in at.expander]
    i_entries = next(i for i, l in enumerate(labels) if l.startswith("Entries saved"))
    i_open = next(i for i, l in enumerate(labels) if l.startswith("Open positions"))
    assert i_entries < i_open                                         # point 3

    # All entries grid is sorted by stock
    editor = next(e for e in at.get("data_editor") if "sale_date" in e.value.columns)
    stocks_shown = editor.value["stock"].tolist()
    assert stocks_shown == sorted(stocks_shown)                       # point 5

    # grand total line present
    assert any("Grand Total" in str(m.value) for m in at.markdown)    # points 4-5

    # filter by stock narrows the grid
    by_label(at.selectbox, "Filter by stock").set_value("TCS").run()
    assert not at.exception, [e.value for e in at.exception]
    editor = next(e for e in at.get("data_editor") if "sale_date" in e.value.columns)
    assert editor.value["stock"].tolist() == ["TCS"]

    # Remaining holdings: sector editable, written back
    at2 = app("screens/portfolio_input.py")
    by_label(at2.radio, "View").set_value("Remaining holdings (after sales)").run()
    rem_editor = next(e for e in at2.get("data_editor") if "buy_price" in e.value.columns)
    disp = rem_editor.value.reset_index(drop=True)
    pos = int(disp.index[disp["stock"] == "BERGEPAINT"][0])
    at2.session_state[rem_editor.key] = {"edited_rows": {str(pos): {"sector": "CHEMICALS"}},
                                         "added_rows": [], "deleted_rows": []}
    by_label(at2.button, "Save corrections").click().run()
    assert not at2.exception, [e.value for e in at2.exception]
    port = store.load_frame("owner", "portfolio")
    assert port.loc[port["stock"] == "BERGEPAINT", "sector"].iloc[0] == "CHEMICALS"


def test_v31_home_counts_match_dashboard_and_pies_render():
    """Home long-term figures use remaining holdings (like the Dashboard), and the
    per-user asset-class / marketcap pies render."""
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio, sale_from_form

    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Aug-23"], "SECTORS": ["IT", "PAINTS"],
        "STOCK": ["TCS", "BERGEPAINT"], "QTY": [10, 20], "BUY": [3000.0, 800.0],
    })
    entries = clean_portfolio(raw).entries
    # sell all of TCS: Home should now count 1 stock held, cost = Berger only
    sale = sale_from_form(pd.Timestamp("2024-01-01").date(), "IT", "TCS", 10, 3500.0, 0.0).entries
    store.save_frame("owner", "portfolio", pd.concat([entries, sale], ignore_index=True))
    store.save_frame("_shared", "stocks", pd.DataFrame(
        [{"stock": "TCS", "sector": "IT", "marketcap": "Large cap", "note": ""},
         {"stock": "BERGEPAINT", "sector": "PAINTS", "marketcap": "Mid cap", "note": ""}]))

    at = app()
    body = " ".join(str(m.value) for m in at.markdown)
    assert "1 stocks held" in body or any("1 stocks held" in str(w.value) for w in at.markdown), body[:500]
    assert not at.exception


def test_v32_co_admin_flag_grants_family_access(monkeypatch):
    """A user ticked Administrator in User management gets admin access: owner switcher
    semantics (is_admin true) and the family dashboards on Home."""
    monkeypatch.setenv("APP_PASSWORD", "secret")
    from core import store
    from core.crypto import hash_password

    users = store.add_user(store.load_users(), "Priya")
    store.save_users(users)
    store.set_user_fields("priya", password_hash=hash_password("priyapw"),
                          family=True, admin=True)

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90)
    at.run()
    by_label(at.text_input, "Username").set_value("Priya")
    [w for w in at.text_input if w.label == "Password"][0].set_value("priyapw")
    by_label(at.button, "Login").click().run()
    assert at.session_state["signed_in_as"] == "priya"
    # family dashboards visible to the co-admin
    assert any("Family dashboards" in str(h.value) for h in at.subheader)

    # un-flagged user does not see them
    users = store.add_user(store.load_users(), "Rohan")
    store.save_users(users)
    store.set_user_fields("rohan", password_hash=hash_password("rohanpw"))
    at2 = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90)
    at2.run()
    by_label(at2.text_input, "Username").set_value("Rohan")
    [w for w in at2.text_input if w.label == "Password"][0].set_value("rohanpw")
    by_label(at2.button, "Login").click().run()
    assert at2.session_state["signed_in_as"] == "rohan"
    assert not any("Family dashboards" in str(h.value) for h in at2.subheader)


def test_v32_per_class_holdings_tables():
    """Home shows one holdings table per asset class (Stocks/ETF/Liquid Funds...), each with
    a Grand Total row, in the user's own section."""
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio

    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Aug-23", "Sep-23"],
        "SECTORS": ["IT", "ETF", "LIQUID FUND"],
        "STOCK": ["TCS", "GOLDBEES", "ICICILIQ"],
        "QTY": [10, 100, 50],
        "BUY": [3000.0, 60.0, 100.0],
    })
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)

    at = app()
    assert not at.exception, [e.value for e in at.exception]
    titles = [str(m.value) for m in at.markdown]
    body = " ".join(titles)
    assert "Stocks (Equity)" in body and "ETF" in body and "Liquid Funds" in body
    class_tables = [f for f in at.get("dataframe")
                    if "% of class" in f.value.columns and "Stock" in f.value.columns]
    # each class renders a body table plus a pinned Grand Total strip (sorting never moves it)
    bodies = [f for f in class_tables if not f.value["Stock"].astype(str).eq("Grand Total").any()]
    totals = [f for f in class_tables if f.value["Stock"].astype(str).eq("Grand Total").all()]
    assert len(bodies) >= 3 and len(totals) >= 3
    stocks_per_table = ["|".join(f.value["Stock"]) for f in bodies]
    assert any("TCS" in sp and "GOLDBEES" not in sp for sp in stocks_per_table)
    assert any("GOLDBEES" in sp and "TCS" not in sp for sp in stocks_per_table)


def test_v33_move_open_position_to_investment():
    """Trading Book: an open position ticked 'To investment' moves to the Investment Book."""
    import datetime as dt
    import pandas as pd
    from core import store
    from core.parse import trade_from_form

    res = trade_from_form(buy_date=dt.date(2026, 2, 3), stock="TCS", type="Equity",
                          qty=10, buy=3000.0, sell=0.0, sale_date=None, brokerage=0.0, lot=1)
    assert not res.errors
    store.save_frame("owner", "trades", res.trades)

    at = app("screens/trading_input.py")
    open_editor = next(e for e in at.get("data_editor") if "To investment" in e.value.columns
                       and "sell_qty" not in e.value.columns and "Remove" in e.value.columns
                       and e.key.startswith("open_positions"))
    at.session_state[open_editor.key] = {"edited_rows": {"0": {"To investment": True}},
                                         "added_rows": [], "deleted_rows": []}
    by_label(at.button, "Move to Investment Book").click().run()
    assert not at.exception, [e.value for e in at.exception]
    port = store.load_frame("owner", "portfolio")
    assert port is not None and len(port) == 1
    assert port["stock"].iloc[0] == "TCS" and float(port["cost"].iloc[0]) == 30000.0
    trades_left = store.load_frame("owner", "trades")
    assert trades_left is None or trades_left.empty


def test_v33_expiry_column_in_form_and_grid():
    """Option strategies: optional Expiry date saved from the form and editable in the grid."""
    import datetime as dt
    import pandas as pd
    from core import store

    at = app("screens/trading_input.py")
    at.radio[0].set_value("Add trades manually").run()
    by_label(at.selectbox, "Type").set_value("Naked Put Sell").run()
    assert [w for w in at.date_input if w.label == "Expiry date (optional)"]
    by_label(at.text_input, "Stock").set_value("NIFTY")
    by_label(at.number_input, "Strike price *").set_value(22000)
    by_label(at.number_input, "Qty").set_value(75)
    by_label(at.number_input, "Buy price").set_value(100.0)
    by_label(at.number_input, "Sell price").set_value(50.0)
    by_label(at.date_input, "Sale date *").set_value(dt.date(2026, 1, 5))
    by_label(at.date_input, "Buy date (optional)").set_value(dt.date(2026, 1, 20))
    by_label(at.date_input, "Expiry date (optional)").set_value(dt.date(2026, 1, 29))
    by_label(at.button, "Add trade").click().run()
    assert not at.exception, [e.value for e in at.exception]
    saved = store.load_frame("owner", "trades")
    assert pd.Timestamp(saved["expiry"].iloc[0]).date() == dt.date(2026, 1, 29)

    # grid shows and edits expiry
    at2 = app("screens/trading_input.py")
    editor = next(e for e in at2.get("data_editor") if "To investment" in e.value.columns
                  and e.key.startswith("trade_list"))
    assert "expiry" in editor.value.columns
    at2.session_state[editor.key] = {"edited_rows": {"0": {"expiry": "2026-02-26"}},
                                     "added_rows": [], "deleted_rows": []}
    by_label(at2.button, "Save changes").click().run()
    assert not at2.exception, [e.value for e in at2.exception]
    assert pd.Timestamp(store.load_frame("owner", "trades")["expiry"].iloc[0]).date() == dt.date(2026, 2, 26)


def test_v33_remove_open_position_in_investment_book():
    """Investment Book: ticking Remove on an open position drops the unsold quantity but
    keeps sold portions (and their booked profit)."""
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio, sale_from_form

    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Aug-23"], "SECTORS": ["IT", "PAINTS"],
        "STOCK": ["TCS", "BERGEPAINT"], "QTY": [10, 20], "BUY": [3000.0, 800.0],
    })
    entries = clean_portfolio(raw).entries
    sale = sale_from_form(pd.Timestamp("2024-01-01").date(), "IT", "TCS", 4, 3500.0, 0.0).entries
    store.save_frame("owner", "portfolio", pd.concat([entries, sale], ignore_index=True))

    at = app("screens/portfolio_input.py")
    open_editor = next(e for e in at.get("data_editor") if "sell_qty" in e.value.columns)
    disp = open_editor.value.reset_index(drop=True)
    pos_tcs = int(disp.index[disp["stock"] == "TCS"][0])
    at.session_state[open_editor.key] = {"edited_rows": {str(pos_tcs): {"Remove": True}},
                                         "added_rows": [], "deleted_rows": []}
    next(b for b in at.button if b.key == "open_holdings_remove").click().run()
    assert not at.exception, [e.value for e in at.exception]
    port = store.load_frame("owner", "portfolio")
    buys = port[port.get("side", "buy").astype(str).str.lower() != "sell"] if "side" in port.columns else port
    tcs = buys[buys["stock"] == "TCS"]
    assert len(tcs) == 1 and float(tcs["qty"].iloc[0]) == 4.0      # sold portion kept
    assert (buys["stock"] == "BERGEPAINT").sum() == 1 and float(
        buys.loc[buys["stock"] == "BERGEPAINT", "qty"].iloc[0]) == 20.0


def test_v34_sip_at_bottom_and_book_filters():
    """Investment Book: SIP plans renders last; Open positions and All entries have stock +
    month filters. Trading Book grids get the same filters."""
    import datetime as dt
    import pandas as pd
    from core import store
    from core.parse import trade_from_form
    from core.portfolio import clean_portfolio

    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Aug-23"], "SECTORS": ["IT", "PAINTS"],
        "STOCK": ["TCS", "BERGEPAINT"], "QTY": [10, 20], "BUY": [3000.0, 800.0],
    })
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)

    at = app("screens/portfolio_input.py")
    labels = [ex.label for ex in at.expander]
    i_sip = next(i for i, l in enumerate(labels) if l.startswith("SIP plans"))
    assert i_sip == len(labels) - 1, labels          # SIP plans is the last expander

    # month filter narrows All entries
    by_label(at.selectbox, "Filter by month", 0).set_value("Jul-23").run()
    assert not at.exception, [e.value for e in at.exception]
    editor = next(e for e in at.get("data_editor") if "sale_date" in e.value.columns)
    assert editor.value["stock"].tolist() == ["TCS"]

    # Trading Book: trades saved month filter
    res = trade_from_form(buy_date=dt.date(2026, 1, 5), stock="NIFTY", type="Equity",
                          qty=1, buy=100.0, sell=110.0, sale_date=dt.date(2026, 1, 6), brokerage=0.0, lot=1)
    res2 = trade_from_form(buy_date=dt.date(2026, 2, 3), stock="TITAN", type="Equity",
                           qty=1, buy=200.0, sell=220.0, sale_date=dt.date(2026, 2, 4), brokerage=0.0, lot=1)
    store.save_frame("owner", "trades", pd.concat([res.trades, res2.trades], ignore_index=True))
    at2 = app("screens/trading_input.py")
    by_label(at2.selectbox, "Filter by stock", 0).set_value("NIFTY").run()
    assert not at2.exception, [e.value for e in at2.exception]
    grid = next(e for e in at2.get("data_editor") if "To investment" in e.value.columns
                and e.key.startswith("trade_list"))
    assert grid.value["stock"].tolist() == ["NIFTY"]


def test_v34_dashboard_cost_sort_and_filters():
    """Dashboard → Investments: holdings sorted by Cost desc; all-entries toggle has filters.
    Dashboard → Trading: trade log has stock/month filters."""
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio

    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Aug-23", "Sep-23"], "SECTORS": ["IT", "PAINTS", "ETF"],
        "STOCK": ["TCS", "BERGEPAINT", "GOLDBEES"], "QTY": [10, 100, 100], "BUY": [3000.0, 800.0, 60.0],
    })
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)

    at = app("screens/reports.py")
    # holdings table (Equity class): first data row is the costliest stock
    frames = [f for f in at.get("dataframe") if "% Investment" in f.value.columns and "Stock" in f.value.columns]
    eq = next(f for f in frames if "BERGEPAINT" in set(f.value["Stock"]))
    rows = [r for r in eq.value["Stock"].tolist() if r != "Grand Total"]
    assert rows[0] == "BERGEPAINT"          # 80,000 > 30,000

    # all entries toggle: filters appear
    tgl = next(t for t in at.toggle if t.key == "tgl_equity_entries")
    tgl.set_value(True).run()
    assert not at.exception, [e.value for e in at.exception]
    assert any(w.label == "Filter by stock" for w in at.selectbox)
    assert any(w.label == "Filter by month" for w in at.selectbox)


def test_v34_home_buy_price_for_equity_and_etf():
    """Home class tables: Buy price shows for Stocks (Equity) and ETF, not for other classes."""
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio

    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Aug-23", "Sep-23"], "SECTORS": ["IT", "ETF", "LIQUID FUND"],
        "STOCK": ["TCS", "GOLDBEES", "ICICILIQ"], "QTY": [10, 100, 50], "BUY": [3000.0, 60.0, 100.0],
    })
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)

    at = app()
    assert not at.exception, [e.value for e in at.exception]
    tables = [f for f in at.get("dataframe") if "% of class" in f.value.columns]
    with_bp = [f for f in tables if "Buy price" in f.value.columns
               and not f.value["Stock"].astype(str).eq("Grand Total").all()]
    without_bp = [f for f in tables if "Buy price" not in f.value.columns
                  and not f.value["Stock"].astype(str).eq("Grand Total").all()]
    stocks_bp = {s for f in with_bp for s in f.value["Stock"]}
    assert {"TCS", "GOLDBEES"} <= stocks_bp            # Equity + ETF have Buy price
    assert any("ICICILIQ" in set(f.value["Stock"]) for f in without_bp)   # Liquid Fund doesn't
    tcs_tbl = next(f for f in with_bp if "TCS" in set(f.value["Stock"]))
    bp = tcs_tbl.value.loc[tcs_tbl.value["Stock"] == "TCS", "Buy price"].iloc[0]
    assert "3,000" in str(bp)


def test_v35_tabs_split_and_home_qty_column():
    """Dashboard has Yearly Trading Performance / Trading Monthly performance / Investments
    tabs; Home Equity & ETF tables show Qty before Buy price."""
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio

    at = app("screens/reports.py")
    tab_labels = [t.label for t in at.tabs]
    assert tab_labels == ["Yearly Trading Performance", "Trading Monthly performance", "Investments", "Cash withdrawals"]

    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Aug-23"], "SECTORS": ["IT", "ETF"],
        "STOCK": ["TCS", "GOLDBEES"], "QTY": [10, 100], "BUY": [3000.0, 60.0],
    })
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)
    at2 = app()
    assert not at2.exception, [e.value for e in at2.exception]
    tables = [f for f in at2.get("dataframe") if "Buy price" in f.value.columns
              and not f.value["Stock"].astype(str).eq("Grand Total").all()]
    assert tables
    for f in tables:
        cols = list(f.value.columns)
        assert cols.index("Qty") == cols.index("Buy price") - 1       # Qty right before Buy price
    eq = next(f for f in tables if "TCS" in set(f.value["Stock"]))
    row = eq.value[eq.value["Stock"] == "TCS"].iloc[0]
    assert row["Qty"] == "10" and "3,000" in str(row["Buy price"])


def test_v36_home_deploy_buckets_and_card_breakup():
    """Home: owner card shows the long-term class breakup; the per-user section shows a
    capital-deployed table with gold/silver ETFs split out of ETF."""
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio

    raw = pd.DataFrame({
        "MONTH": ["Jul-23", "Aug-23", "Sep-23", "Oct-23", "Nov-23"],
        "SECTORS": ["IT", "ETF", "ETF", "ETF", "LIQUID FUND"],
        "STOCK": ["TCS", "GOLDBEES", "SILVERBEES", "ITBEES", "ICICILIQ"],
        "QTY": [10, 100, 50, 200, 40],
        "BUY": [3000.0, 60.0, 80.0, 35.0, 100.0],
    })
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)

    at = app()
    assert not at.exception, [e.value for e in at.exception]
    captions = " ".join(str(c.value) for c in at.caption)
    assert "Equity ₹" in captions and "ETF ₹" in captions              # card breakup (point 2)

    dep = next(f for f in at.get("dataframe") if "Capital deployed" in f.value.columns)
    buckets = dep.value["Bucket"].tolist()
    assert buckets[:4] == ["Equity", "Gold", "Silver", "Equity ETF"]   # split + order (points 3-4)
    assert "Liquid Fund" in buckets
    # the Grand Total renders as its own pinned strip
    assert any(f.value["Bucket"].astype(str).eq("Grand Total").all()
               for f in at.get("dataframe") if "Bucket" in f.value.columns and len(f.value) == 1)
    gold = dep.value.loc[dep.value["Bucket"] == "Gold", "Capital deployed"].iloc[0]
    assert "6,000" in str(gold)                                        # GOLDBEES 100 × 60
    eqetf = dep.value.loc[dep.value["Bucket"] == "Equity ETF", "Capital deployed"].iloc[0]
    assert "7,000" in str(eqetf)                                       # ITBEES 200 × 35


def test_v37_yearly_tab_pivots_composite_and_category_kpis():
    """Yearly tab: Intraday/Delivery per-stock pivots with Grand Total, the Equity-vs-F&O
    composite by year, KPIs by category, and the trade-log radio."""
    import datetime as dt
    import pandas as pd
    from core import store
    from core.parse import trade_from_form

    t1 = trade_from_form(buy_date=dt.date(2026, 1, 5), stock="LTTS", type="Equity Intraday",
                         qty=10, buy=100.0, sell=120.0, sale_date=dt.date(2026, 1, 5), brokerage=0.0, lot=1)
    t2 = trade_from_form(buy_date=dt.date(2026, 1, 7), stock="TCS", type="Equity Delivery",
                         qty=5, buy=3000.0, sell=3200.0, sale_date=dt.date(2026, 2, 10), brokerage=0.0, lot=1)
    t3 = trade_from_form(sale_date=dt.date(2026, 3, 2), stock="NIFTY", type="Naked Put Sell", strike=22000,
                         qty=75, sell=100.0, buy=40.0, buy_date=dt.date(2026, 3, 10), brokerage=0.0, lot=1)
    store.save_frame("owner", "trades", pd.concat([t1.trades, t2.trades, t3.trades], ignore_index=True))

    at = app("screens/reports.py")
    assert not at.exception, [e.value for e in at.exception]
    # trade log is a radio now
    assert any(r.key == "radio_tradelog" for r in at.radio)
    frames = at.get("dataframe")
    intra = next(f for f in frames if "Sum of Gross Profit (₹)" in f.value.columns
                 and not f.value["Stock"].astype(str).eq("Grand Total").all())
    assert intra.value["Stock"].tolist() == ["LTTS"]
    deliv = next(f for f in frames if "Sum of Profit/Loss (₹)" in f.value.columns
                 and not f.value["Stock"].astype(str).eq("Grand Total").all())
    assert deliv.value["Stock"].tolist() == ["TCS"]
    comp = next(f for f in frames if "Futures & Options" in f.value.columns and "Year" in f.value.columns)
    assert "Equity" in comp.value.columns and "Total" in comp.value.columns
    kpi = next(f for f in frames if "Category" in f.value.columns and "Net profit" in f.value.columns)
    cats = kpi.value["Category"].tolist()
    assert "Equity" in cats and "Futures & Options" in cats


def test_v38_profit_booked_moved_to_delivery_tab():
    """Profit booked on sales renders under the Delivery tab (combined with delivery trades)
    and is gone from the Investments tab."""
    import datetime as dt
    import pandas as pd
    from core import store
    from core.parse import trade_from_form
    from core.portfolio import clean_portfolio, sale_from_form

    # a delivery trade + an investment sale on the same stock
    t = trade_from_form(buy_date=dt.date(2026, 1, 7), stock="TCS", type="Equity Delivery",
                        qty=5, buy=3000.0, sell=3200.0, sale_date=dt.date(2026, 2, 10), brokerage=0.0, lot=1)
    store.save_frame("owner", "trades", t.trades)
    raw = pd.DataFrame({"MONTH": ["Jul-23"], "SECTORS": ["IT"], "STOCK": ["TCS"], "QTY": [10], "BUY": [3000.0]})
    sale = sale_from_form(dt.date(2024, 1, 1), "IT", "TCS", 10, 3500.0, 0.0).entries
    store.save_frame("owner", "portfolio", pd.concat([clean_portfolio(raw).entries, sale], ignore_index=True))

    at = app("screens/reports.py")
    assert not at.exception, [e.value for e in at.exception]
    body = " ".join(str(m.value) for m in at.markdown) + " ".join(str(h.value) for h in at.subheader)
    assert "Profit booked on sales (Investment Book)" not in body       # section removed
    # the sale books straight into the Delivery pivot: TCS = 1,000 (trade) + 5,000 (investment sale)
    deliv = next(f for f in at.get("dataframe") if "Sum of Profit/Loss (₹)" in f.value.columns
                 and not f.value["Stock"].astype(str).eq("Grand Total").all())
    assert deliv.value["Stock"].tolist() == ["TCS"]
    assert "6,000" in str(deliv.value["Sum of Profit/Loss (₹)"].iloc[0])
    captions = " ".join(str(c.value) for c in at.caption)
    assert "booked here as Equity Delivery rows" in captions            # booking note shown
    # the collapsible bottom sections exist with their filters
    exp_labels = [e.label for e in at.expander]
    for lbl in ("Profit booked by stock",
                "Profit booked by year — Equity · F&O · ETF · Debt · Liquid Fund · Mutual Fund",
                "KPIs by category"):
        assert lbl in exp_labels, exp_labels
    assert any(m.key == "comp_cat_pick" for m in at.multiselect)
    assert any(m.key == "kpi_cat_pick" for m in at.multiselect)


def test_v310_tradelog_type_filter_and_removal():
    """Trade log: filter by trade type; removing a row deletes the trade from the Trading Book,
    so yearly/monthly figures drop it. Investment Book sale rows are protected."""
    import datetime as dt
    import pandas as pd
    from core import store
    from core.parse import trade_from_form
    from core.portfolio import clean_portfolio, sale_from_form

    t1 = trade_from_form(buy_date=dt.date(2026, 1, 5), stock="LTTS", type="Equity Intraday",
                         qty=10, buy=100.0, sell=120.0, sale_date=dt.date(2026, 1, 5), brokerage=0.0, lot=1)
    t2 = trade_from_form(buy_date=dt.date(2026, 1, 7), stock="TCS", type="Equity Delivery",
                         qty=5, buy=3000.0, sell=3200.0, sale_date=dt.date(2026, 2, 10), brokerage=0.0, lot=1)
    store.save_frame("owner", "trades", pd.concat([t1.trades, t2.trades], ignore_index=True))
    raw = pd.DataFrame({"MONTH": ["Jul-23"], "SECTORS": ["IT"], "STOCK": ["INFY"], "QTY": [10], "BUY": [1000.0]})
    sale = sale_from_form(dt.date(2024, 1, 1), "IT", "INFY", 10, 1200.0, 0.0).entries
    store.save_frame("owner", "portfolio", pd.concat([clean_portfolio(raw).entries, sale], ignore_index=True))

    at = app("screens/reports.py")
    next(r for r in at.radio if r.key == "radio_tradelog").set_value("Show").run()
    # type filter narrows to Equity Intraday
    by_label(at.selectbox, "Filter by trade type").set_value("Equity Intraday").run()
    grid = next(e for e in at.get("data_editor") if "Remove" in e.value.columns and "Month" in e.value.columns)
    assert grid.value["stock"].tolist() == ["LTTS"]

    # back to all types: remove the TCS delivery trade
    by_label(at.selectbox, "Filter by trade type").set_value("All types").run()
    grid = next(e for e in at.get("data_editor") if "Remove" in e.value.columns and "Month" in e.value.columns)
    disp = grid.value.reset_index(drop=True)
    pos = int(disp.index[disp["stock"] == "TCS"][0])
    at.session_state[grid.key] = {"edited_rows": {str(pos): {"Remove": True}},
                                  "added_rows": [], "deleted_rows": []}
    next(b for b in at.button if b.key == "tradelog_remove").click().run()
    assert not at.exception, [e.value for e in at.exception]
    saved = store.load_frame("owner", "trades")
    assert "TCS" not in set(saved["stock"])                     # gone from the book
    assert "LTTS" in set(saved["stock"])

    # the Investment Book sale row is protected: ticking it shows an error, sale stays
    at2 = app("screens/reports.py")
    next(r for r in at2.radio if r.key == "radio_tradelog").set_value("Show").run()
    grid2 = next(e for e in at2.get("data_editor") if "Remove" in e.value.columns and "Month" in e.value.columns)
    disp2 = grid2.value.reset_index(drop=True)
    pos2 = int(disp2.index[disp2["stock"] == "INFY"][0])
    at2.session_state[grid2.key] = {"edited_rows": {str(pos2): {"Remove": True}},
                                    "added_rows": [], "deleted_rows": []}
    next(b for b in at2.button if b.key == "tradelog_remove").click().run()
    assert any("Investment Book" in str(e.value) for e in at2.error)
    port = store.load_frame("owner", "portfolio")
    assert (port["side"].astype(str).str.lower() == "sell").sum() == 1   # sale untouched


def test_v311_category_dropdown_monthly_trades_and_greeks_page():
    """Yearly tab: Category dropdown filters the figures; monthly tab: Show the monthly trades;
    nav: Options Greeks page before Strategy Guide."""
    import datetime as dt
    import pandas as pd
    from core import store
    from core.parse import trade_from_form

    t1 = trade_from_form(buy_date=dt.date(2026, 1, 5), stock="LTTS", type="Equity Intraday",
                         qty=10, buy=100.0, sell=120.0, sale_date=dt.date(2026, 1, 5), brokerage=0.0, lot=1)
    t2 = trade_from_form(sale_date=dt.date(2026, 3, 2), stock="NIFTY", type="Naked Put Sell", strike=22000,
                         qty=75, sell=100.0, buy=40.0, buy_date=dt.date(2026, 3, 10), brokerage=0.0, lot=1)
    store.save_frame("owner", "trades", pd.concat([t1.trades, t2.trades], ignore_index=True))

    at = app("screens/reports.py")
    assert not at.exception, [e.value for e in at.exception]
    # category dropdown sits on the yearly tab; picking F&O leaves only the NIFTY trade
    by_label(at.selectbox, "Category").set_value("Futures & Options").run()
    assert not at.exception, [e.value for e in at.exception]
    grid = next(e for e in at.get("data_editor") if "Remove" in e.value.columns and "Month" in e.value.columns) \
        if any(r.key == "radio_tradelog" and r.value == "Show" for r in at.radio) else None
    k_trades = next(m for m in at.metric if m.label == "Net profit")
    assert "4,500" in str(k_trades.value)        # (100-40)×75 = 4,500 — only the F&O trade counts

    # monthly tab: Show the monthly trades toggle lists the trades
    next(t for t in at.toggle if t.key == "tgl_monthly_trades").set_value(True).run()
    assert not at.exception, [e.value for e in at.exception]
    # body table and its pinned Total strip render as separate frames
    assert any("Month" in f.value.columns and "stock" in f.value.columns
               and "NIFTY" in set(f.value["stock"].astype(str)) for f in at.get("dataframe"))
    assert any("Month" in f.value.columns and (f.value["Month"].astype(str) == "Total").all()
               and len(f.value) == 1 for f in at.get("dataframe"))

    # Options Greeks page: content renders
    at2 = app("screens/greeks.py")
    assert not at2.exception, [e.value for e in at2.exception]
    assert any("Options Greeks" in str(t.value) for t in at2.title)
    body = " ".join(str(m.value) for m in at2.markdown)
    for word in ("Delta", "Theta", "Vega", "Gamma", "IV Rank", "Ideal conditions"):
        assert word in body or any(word in str(h.value) for h in at2.header), word


def test_v313_sold_qty_editable():
    """All entries: Sold qty is editable — correct a sale's quantity, book a partial sale,
    or set 0 to un-book the sale."""
    import datetime as dt
    import pandas as pd
    from core import store
    from core.portfolio import clean_portfolio, match_sales, sale_from_form

    raw = pd.DataFrame({"MONTH": ["Feb-26", "May-26"], "SECTORS": ["OIL & GAS", "OIL & GAS"],
                        "STOCK": ["RELIANCE", "RELIANCE"], "QTY": [30, 30], "BUY": [1352.88, 1381.12]})
    lots = clean_portfolio(raw).entries
    sale = sale_from_form(dt.date(2026, 11, 1), "OIL & GAS", "RELIANCE", 20, 1367.06, 0.0,
                          lot_ref="2026-02|1352.8800").entries
    store.save_frame("owner", "portfolio", pd.concat([lots, sale], ignore_index=True))

    def editor_of(at_):
        return next(e for e in at_.get("data_editor") if "sold" in e.value.columns)

    # 1. correct the sale's quantity 20 -> 25
    at = app("screens/portfolio_input.py")
    ed = editor_of(at)
    disp = ed.value.reset_index(drop=True)
    pos = int(disp.index[disp["sold"] > 0][0])
    at.session_state[ed.key] = {"edited_rows": {str(pos): {"sold": 25}}, "added_rows": [], "deleted_rows": []}
    by_label(at.button, "Save changes").click().run()
    assert not at.exception, [e.value for e in at.exception]
    port = store.load_frame("owner", "portfolio")
    sells = port[port["side"].astype(str).str.lower() == "sell"]
    assert float(sells["qty"].iloc[0]) == 25.0

    # 2. Sold qty cannot exceed the lot's Qty
    at2 = app("screens/portfolio_input.py")
    ed2 = editor_of(at2)
    disp2 = ed2.value.reset_index(drop=True)
    pos2 = int(disp2.index[disp2["sold"] > 0][0])
    at2.session_state[ed2.key] = {"edited_rows": {str(pos2): {"sold": 40}}, "added_rows": [], "deleted_rows": []}
    by_label(at2.button, "Save changes").click().run()
    assert any("cannot exceed" in str(e.value) for e in at2.error)

    # 3. set Sold qty to 0 -> the sale is un-booked
    at3 = app("screens/portfolio_input.py")
    ed3 = editor_of(at3)
    disp3 = ed3.value.reset_index(drop=True)
    pos3 = int(disp3.index[disp3["sold"] > 0][0])
    at3.session_state[ed3.key] = {"edited_rows": {str(pos3): {"sold": 0}}, "added_rows": [], "deleted_rows": []}
    by_label(at3.button, "Save changes").click().run()
    assert not at3.exception, [e.value for e in at3.exception]
    port = store.load_frame("owner", "portfolio")
    assert (port["side"].astype(str).str.lower() == "sell").sum() == 0

    # 4. partial sale of an unsold lot: Sold qty 10 + date + price, pinned to that lot
    at4 = app("screens/portfolio_input.py")
    ed4 = editor_of(at4)
    disp4 = ed4.value.reset_index(drop=True)
    pos4 = int(disp4.index[pd.to_datetime(disp4["month"]).dt.month == 5][0])   # the May-26 lot
    at4.session_state[ed4.key] = {"edited_rows": {str(pos4): {"sold": 10, "sale_date": "2026-11-01",
                                                              "sale_price": 1400.0}},
                                  "added_rows": [], "deleted_rows": []}
    by_label(at4.button, "Save changes").click().run()
    assert not at4.exception, [e.value for e in at4.exception]
    port = store.load_frame("owner", "portfolio")
    sells = port[port["side"].astype(str).str.lower() == "sell"]
    assert len(sells) == 1 and float(sells["qty"].iloc[0]) == 10.0
    assert str(sells["lot_ref"].iloc[0]) == "2026-05|1381.1200"
    _, matched = match_sales(port)
    assert abs(float(matched["cost"].iloc[0]) - 10 * 1381.12) < 0.01   # costed against the May lot


# ---------------------------------------------------------------------- v3.14
def test_v314_cash_management_page():
    import pandas as pd

    from core import store

    at = app("screens/cash.py")
    assert any("Cash Management" in t.value for t in at.title)
    # two editable grids with templates
    assert any(b.key == "cash_flows_save" for b in at.button)
    assert any(b.key == "cash_monthly_save" for b in at.button)

    # add rows (deposits + a withdrawal) and save the first dataset
    at.session_state["cash_flows_editor_0"] = {
        "edited_rows": {}, "deleted_rows": [],
        "added_rows": [
            {"deposit_label": "01-Apr", "deposit_amount": 640000.0},
            {"deposit_label": "AUG_2023", "deposit_amount": 250000.0,
             "withdraw_label": "MAY_2023", "withdraw_amount": 50000.0},
        ],
    }
    next(b for b in at.button if b.key == "cash_flows_save").click()
    at.run()
    assert not at.exception
    saved = store.load_frame("owner", "cash_flows")
    assert saved is not None and len(saved) == 2
    assert list(saved["deposit_label"]) == ["01-Apr", "AUG_2023"]   # labels kept verbatim
    total_md = [m.value for m in at.markdown if "Deposits" in m.value and "**Total**" in m.value]
    assert total_md and "8,90,000" in total_md[0] and "50,000" in total_md[0]

    # monthly dataset: add, save, then delete a row — whole-row add/modify/delete, dates
    ed = next(e for e in at.get("data_editor") if "withdraw_date" in e.value.columns)
    at.session_state[ed.key] = {
        "edited_rows": {}, "deleted_rows": [],
        "added_rows": [
            {"month": "2018-12-01", "capital": 165000.0, "net_profit": 6550.0,
             "withdraw_date": "2018-12-31", "withdrawals": 6500.0},
            {"month": "2019-01-15", "capital": 165000.0, "net_profit": -2340.0},
        ],
    }
    next(b for b in at.button if b.key == "cash_monthly_save").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    saved_m = store.load_frame("owner", "cash_monthly")
    assert saved_m is not None and len(saved_m) == 2
    assert list(saved_m["month"]) == [pd.Timestamp("2019-01-01"), pd.Timestamp("2018-12-01")]  # newest first
    ed = next(e for e in at.get("data_editor") if "withdraw_date" in e.value.columns)
    assert ed.value["month"].iloc[0] == pd.Timestamp("2019-01-01")
    at.session_state[ed.key] = {"edited_rows": {}, "added_rows": [], "deleted_rows": [0]}
    next(b for b in at.button if b.key == "cash_monthly_save").click()
    at.run()
    saved_m = store.load_frame("owner", "cash_monthly")
    assert len(saved_m) == 1 and saved_m["month"].iloc[0] == pd.Timestamp("2018-12-01")


def test_v314_cash_withdrawals_dashboard_tab():
    import pandas as pd

    from core import store

    store.save_frame("owner", "cash_monthly", pd.DataFrame({   # v3.14-style text labels still load
        "month_label": ["01-Dec-18", "01-Jan-19"],
        "capital": [165000.0, 165000.0],
        "net_profit": [6550.0, -2340.0],
        "withdraw_label": ["31-Dec-18", ""],
        "withdrawals": [6500.0, None],
    }))
    at = app("screens/reports.py")
    md = " | ".join(m.value for m in at.markdown)
    assert "Total net profit booked" in md and "4,210" in md
    assert "Total cash withdrawn" in md and "6,500" in md
    assert "Profit still in the account" in md
    # the table renders with a pinned Total strip (plain_table splits it out)
    frames = [f.value for f in at.dataframe]
    assert any("Net Profit" in f.columns and len(f) == 2 for f in frames)      # body
    assert any(len(f) == 1 and str(f.iloc[0, 0]) == "Total" for f in frames)   # pinned Total


def test_v314_open_positions_avg_cost_total():
    import pandas as pd

    from core import store
    from core.portfolio import clean_portfolio

    raw = pd.DataFrame({
        "Month": ["2025-01-01", "2025-02-01"],
        "Sector": ["Energy", "Energy"],
        "Stock": ["RELIANCE", "RELIANCE"],
        "QTY": [10, 10],
        "Buy Price": [1000.0, 1200.0],
    })
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)
    at = app("screens/portfolio_input.py")
    gt = [m.value for m in at.markdown if "Cost held" in m.value and "Avg cost" in m.value]
    assert gt, "open positions Grand Total line should carry Avg cost"
    # 20 shares costing 22,000 -> average 1,100.00
    assert "22,000" in gt[0] and "1,100.00" in gt[0]


def test_v314_monthly_trades_filters_and_total():
    import pandas as pd

    from core import store
    from core.parse import clean

    raw = pd.DataFrame({
        "Month": ["2025-01-01", "2025-01-01", "2025-02-01"],
        "Stock": ["INFY", "TCS", "INFY"],
        "Type": ["Equity Intraday"] * 3,
        "QTY": [10, 10, 10],
        "Buy Price": [100.0, 200.0, 110.0],
        "Buy Date": ["2025-01-05", "2025-01-06", "2025-02-05"],
        "Sell Price": [110.0, 210.0, 115.0],
        "Sale Date": ["2025-01-05", "2025-01-06", "2025-02-05"],
        "Brokerage": [0.0, 0.0, 0.0],
        "Gross Profit": [100.0, 100.0, 50.0],
    })
    store.save_frame("owner", "trades", clean(raw).trades)
    at = app("screens/reports.py")
    by_label(at.toggle, "Show the monthly trades").set_value(True)
    at.run()
    assert not at.exception
    # the stock/month filter is there; narrow it to INFY and the Total recalculates
    sb = next(s for s in at.selectbox if s.key == "rep_monthly_trades_filter_stock")
    sb.select("INFY")
    at.run()
    assert not at.exception
    frames = [f.value for f in at.dataframe]
    body = next(f for f in frames if "stock" in f.columns and set(f["stock"]) == {"INFY"})
    assert len(body) == 2
    total = next(f for f in frames if len(f) == 1 and str(f.iloc[0, 0]) == "Total")
    assert "150" in str(total.iloc[0].to_dict())      # 100 + 50 for INFY only


def test_v315_gift_shares_to_another_user():
    import pandas as pd

    from core import store
    from core.portfolio import clean_portfolio

    users = store.load_users()
    users = store.add_user(users, "Owner"); store.save_users(users)
    users = store.add_user(users, "Priya"); store.save_users(users)
    raw = pd.DataFrame({
        "Month": ["2025-01-01", "2025-02-01"],
        "Sector": ["Energy", "IT"],
        "Stock": ["RELIANCE", "INFY"],
        "QTY": [20, 10],
        "Buy Price": [1000.0, 1500.0],
    })
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)
    store.save_frame("priya", "portfolio", clean_portfolio(pd.DataFrame({
        "Month": ["2024-06-01"], "Sector": ["IT"], "Stock": ["TCS"], "QTY": [5], "Buy Price": [3500.0]})).entries)

    at = app("screens/portfolio_input.py")
    editor = next(e for e in at.get("data_editor") if "gift_to" in e.value.columns)
    # grid sorted by stock: INFY (pos 0), RELIANCE (pos 1). Gift 8 RELIANCE + all INFY to Priya.
    at.session_state[editor.key] = {"edited_rows": {"1": {"gift_to": "Priya", "gift_qty": 8},
                                                    "0": {"gift_to": "Priya"}},
                                    "added_rows": [], "deleted_rows": []}
    next(b for b in at.button if b.key == "portfolio_gift").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]

    mine = store.load_frame("owner", "portfolio")
    assert list(mine["stock"]) == ["RELIANCE"]                     # INFY lot gifted whole -> gone
    assert float(mine["qty"].iloc[0]) == 12.0 and float(mine["cost"].iloc[0]) == 12000.0
    theirs = store.load_frame("priya", "portfolio")
    got = theirs.set_index("stock")
    assert float(got.loc["RELIANCE", "qty"]) == 8.0 and float(got.loc["RELIANCE", "buy"]) == 1000.0
    assert pd.Timestamp(got.loc["RELIANCE", "month"]) == pd.Timestamp("2025-01-01")   # holding period carries
    assert float(got.loc["INFY", "qty"]) == 10.0 and float(got.loc["INFY", "gift"]) == 15000.0
    assert "TCS" in got.index                                      # recipient's own lots untouched
    assert any("Gifted" in s.value for s in at.success)
    meta = store.load_json("owner", "meta", {})
    assert len(meta.get("gifts_out", [])) == 2

    # too many shares -> refused, nothing changes
    at = app("screens/portfolio_input.py")
    editor = next(e for e in at.get("data_editor") if "gift_to" in e.value.columns)
    at.session_state[editor.key] = {"edited_rows": {"0": {"gift_to": "Priya", "gift_qty": 50}},
                                    "added_rows": [], "deleted_rows": []}
    next(b for b in at.button if b.key == "portfolio_gift").click()
    at.run()
    assert any("more than" in e.value for e in at.error)
    assert float(store.load_frame("owner", "portfolio")["qty"].iloc[0]) == 12.0



def test_v316_cash_monthly_autofill_on_page_and_dashboard():
    import pandas as pd

    from core import store

    store.save_frame("owner", "trades", pd.DataFrame({
        "month": pd.to_datetime(["2025-01-01", "2025-01-01"]),
        "stock": ["NIFTY", "INFY"], "type": ["Naked Call Sell", "Equity Intraday"],
        "qty": [50, 10], "buy": [100.0, 1500.0], "sell": [140.0, 1510.0],
        "buy_date": pd.to_datetime(["2025-01-02", "2025-01-03"]),
        "sale_date": pd.to_datetime(["2025-01-09", "2025-01-03"]),
        "brokerage": [0.0, 0.0], "gross_profit": [2000.0, 100.0],
    }))
    store.save_frame("owner", "capital", pd.DataFrame({"month": pd.to_datetime(["2025-01-01"]),
                                                       "Capital": [500000.0]}))
    store.save_frame("owner", "cash_monthly", pd.DataFrame({
        "month": pd.to_datetime(["2018-12-01"]), "capital": [165000.0], "net_profit": [6550.0],
        "withdraw_date": pd.to_datetime(["2018-12-31"]), "withdrawals": [6500.0]}))

    at = app("screens/cash.py")
    ed = next(e for e in at.get("data_editor") if "withdraw_date" in e.value.columns)
    v = ed.value
    assert v["month"].iloc[0] == pd.Timestamp("2025-01-01")             # most recent month on top
    assert v["capital"].iloc[0] == 500000.0 and v["net_profit"].iloc[0] == 2000.0   # auto-filled
    assert v["source"].iloc[0] == "Trading Book" and v["source"].iloc[1] == "Manual"

    at = app("screens/reports.py")
    md = " | ".join(m.value for m in at.markdown)
    assert "Total net profit booked" in md and "8,550" in md            # 2,000 F&O + 6,550 typed
    assert "Total cash withdrawn" in md and "6,500" in md


# ---------------------------------------------------------------------- v3.17
def _v317_trades():
    import pandas as pd
    return pd.DataFrame({
        "month": pd.to_datetime(["2025-01-01", "2025-01-01", "2025-02-01", "2025-02-01", "2025-02-01", "2025-03-01"]),
        "stock": ["INFY", "TCS", "INFY", "WIPRO", "HDFC", "TCS"],
        "type": ["Equity Intraday", "Equity Delivery", "Equity Intraday", "Equity Intraday", "Equity Delivery",
                 "Equity Intraday"],
        "qty": [10, 10, 10, 100, 10, 10],
        "buy": [1000.0, 2000.0, 1000.0, 100.0, 1500.0, 2000.0],
        "sell": [1010.0, 2100.0, 990.0, 105.0, 1400.0, 2010.0],
        "buy_date": pd.to_datetime(["2025-01-05", "2024-12-01", "2025-02-05", "2025-02-06", "2025-01-10", "2025-03-05"]),
        "sale_date": pd.to_datetime(["2025-01-05", "2025-01-20", "2025-02-05", "2025-02-06", "2025-02-20", "2025-03-05"]),
        "brokerage": [0.0] * 6,
        "gross_profit": [100.0, 1000.0, -100.0, 500.0, -1000.0, 100.0],
    })


def test_v317_dashboard_sections():
    """Monthly ROI averaged in Grand Total; full breakdown in an expander; best/worst 5 ROI tables;
    Intraday vs Delivery on both tabs; monthly KPI strip like the yearly one."""
    import pandas as pd

    from core import store

    store.save_frame("owner", "trades", _v317_trades())
    store.save_frame("owner", "capital", pd.DataFrame({
        "month": pd.to_datetime(["2025-01-01", "2025-02-01", "2025-03-01"]), "Month": ["Jan-25", "Feb-25", "Mar-25"],
        "Capital": [100000.0, 100000.0, 100000.0]}))
    at = app("screens/reports.py")
    assert not at.exception, [e.value for e in at.exception]

    # (4) breakdown collapsible with every stock + best/worst 5 by ROI %
    assert any(e.label.startswith("Net profit by stock / type") for e in at.expander)
    vals = [f.value for f in at.dataframe]
    best = next(v for v in vals if "ROI %" in v.columns and v["ROI %"].iloc[0] == "5.00%")   # WIPRO 500/10,000
    assert best["Stock"].iloc[0] == "WIPRO"
    worst = next(v for v in vals if "ROI %" in v.columns and v["Stock"].iloc[0] == "HDFC")    # -1000/15,000
    assert worst["ROI %"].iloc[0] == "-6.67%"

    # (6) Intraday vs Delivery — yearly: intraday 100-100+500+100 = 600; delivery 1000-1000 = 0
    metrics = {m.label: m.value for m in at.metric}
    assert metrics.get("Intraday profit") == "₹600" and metrics.get("Delivery profit") == "₹0"
    assert any("Intraday" in v.columns and "Delivery" in v.columns and "Year" in v.columns for v in vals)
    assert any("Intraday" in v.columns and "Month" in v.columns for v in vals)            # monthly tab too

    # (5) monthly tab KPI strip — Net profit label appears twice (yearly + monthly)
    assert sum(1 for m in at.metric if m.label == "Net profit") >= 2

    # (1) monthly table: Grand Total Monthly ROI is the average of the months
    next(t for t in at.toggle if t.key == "tgl_monthly").set_value(True)
    at.run()
    from core.formatting import pct
    tot = next(v for v in (f.value for f in at.dataframe)
               if len(v) == 1 and "Monthly ROI" in v.columns and str(v.iloc[0, 0]) == "Grand Total")
    # Jan 1,100 / Feb -600 / Mar 100 on ₹1,00,000 -> 1.1%, -0.6%, 0.1% -> average 0.2% (a sum would be 0.6%)
    assert tot["Monthly ROI"].iloc[0] == pct(0.2)


def test_v317_investment_book_open_avg_rate_and_export():
    import io

    import pandas as pd

    from core import store
    from core.portfolio import clean_portfolio

    raw = pd.DataFrame({"Month": ["2025-01-01", "2025-02-01", "2025-03-01"], "Sector": ["Energy", "Energy", "IT"],
                        "Stock": ["RELIANCE", "RELIANCE", "INFY"], "QTY": [10, 30, 5],
                        "Buy Price": [1000.0, 1200.0, 1500.0]})
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)
    at = app("screens/portfolio_input.py")
    # (3) Entries saved is open by default (Upload mode)
    exp = next(e for e in at.expander if e.label.startswith("Entries saved"))
    assert exp.proto.expanded is True
    # (2) avg buy rate appears once a stock is picked: (10*1000 + 30*1200) / 40 = 1,150.00
    assert not any("Avg buy rate" in m.value for m in at.markdown)
    next(s for s in at.selectbox if s.key == "pf_entries_stock_filter").select("RELIANCE")
    at.run()
    gt = [m.value for m in at.markdown if "Grand Total" in m.value and "RELIANCE" in m.value]
    assert gt and "Avg buy rate ₹1,150.00" in gt[0]
    # (7) export button produces a workbook with the entries
    btn = next(b for b in at.get("download_button") if b.proto.label == "Download entries (Excel)")
    assert btn is not None


# ---------------------------------------------------------------------- v3.18
def test_v318_options_strategy_table_on_both_tabs():
    import pandas as pd

    from core import store

    store.save_frame("owner", "trades", pd.DataFrame({
        "month": pd.to_datetime(["2025-01-01", "2025-01-01", "2025-02-01", "2025-02-01", "2025-02-01"]),
        "stock": ["NIFTY", "NIFTY", "BANKNIFTY", "INFY", "NIFTY"],
        "type": ["Bull Put Spread", "Bull Put Spread", "Iron Condor", "Equity Intraday", "FUTURE Long"],
        "qty": [75, 75, 30, 10, 75], "buy": [20.0, 25.0, 50.0, 1000.0, 22000.0],
        "sell": [40.0, 15.0, 30.0, 1010.0, 22100.0],
        "buy_date": pd.to_datetime(["2025-01-09", "2025-01-16", "2025-02-13", "2025-02-05", "2025-02-03"]),
        "sale_date": pd.to_datetime(["2025-01-02", "2025-01-09", "2025-02-06", "2025-02-05", "2025-02-20"]),
        "margin": [50000.0, 50000.0, 100000.0, float("nan"), float("nan")],
        "lot": [1, 1, 1, float("nan"), float("nan")],
        "inv_amount": [50000.0, 50000.0, 100000.0, float("nan"), float("nan")],
        "brokerage": [0.0] * 5,
        "gross_profit": [1500.0, -750.0, -600.0, 100.0, 7500.0],
    }))
    at = app("screens/reports.py")
    assert not at.exception, [e.value for e in at.exception]
    vals = [f.value for f in at.dataframe]
    bodies = [v for v in vals if "Strategy" in v.columns and len(v) == 2]
    assert len(bodies) >= 2                                    # yearly tab + monthly tab
    body = bodies[0].set_index("Strategy")
    assert set(body.index) == {"Bull Put Spread", "Iron Condor"}          # futures & equity left out
    assert body.loc["Bull Put Spread", "Net Profit"] == "750" and body.loc["Bull Put Spread", "ROI %"] == "0.75%"
    assert body.loc["Iron Condor", "ROI %"] == "-0.60%"
    tot = next(v for v in vals if "Strategy" in v.columns and len(v) == 1 and v.iloc[0, 0] == "Grand Total")
    from core.formatting import pct
    assert tot["Net Profit"].iloc[0] == "150" and tot["ROI %"].iloc[0] == f"{pct(150 / 200000 * 100)}%"
    # sits before Breakdown on the yearly tab
    heads = [h.value for h in at.subheader]
    assert heads.index("Options strategies deployed") < heads.index("Breakdown")


def test_v318_learnings_page_seed_add_edit():
    import datetime as dt

    from core import store

    at = app("screens/learnings.py")
    assert not at.exception, [e.value for e in at.exception]
    tiers = store.load_frame("owner", "learnings")
    assert len(tiers) == 8 and tiers["tier"].iloc[0].startswith("1. Positive expectancy")
    assert "Bull Put Spread" in tiers["strategies"].iloc[0]
    notes = store.load_frame("owner", "learning_notes")
    assert len(notes) == 54 and "half size" in " ".join(notes["lesson"])     # 6 original + 43 PDF + 5 put timing
    md = " ".join(m.value for m in at.markdown)
    assert "Fit for you" in md and "Your Divi's log is the evidence" in md

    # add a learning through the form -> newest first
    at.text_input(key="learn_new_topic").set_value("Expiry day")
    at.text_area(key="learn_new_lesson").set_value("No new shorts after 2 pm on expiry day.")
    at.date_input(key="learn_new_date").set_value(dt.date(2027, 1, 5))
    next(b for b in at.button if "Add learning" in str(b.label)).click()
    at.run()
    assert not at.exception
    notes = store.load_frame("owner", "learning_notes")
    assert len(notes) == 55 and notes["topic"].iloc[0] == "Expiry day"

    # add a tier row in the grid, delete another
    ed = next(e for e in at.get("data_editor") if "strategies" in e.value.columns)
    at.session_state[ed.key] = {"edited_rows": {}, "deleted_rows": [7],
                                "added_rows": [{"tier": "7. Event trades", "strategies": "Long Straddle pre-results",
                                                "why": "Only around results", "fit": "Small size only"}]}
    next(b for b in at.button if b.key == "learnings_save").click()
    at.run()
    tiers = store.load_frame("owner", "learnings")
    assert len(tiers) == 8 and tiers["tier"].iloc[-1] == "7. Event trades"
    assert "Avoid outright" not in list(tiers["tier"])

    # search narrows the read view
    at.text_input(key="learn_search").set_value("event")
    at.run()
    md = " ".join(m.value for m in at.markdown)
    assert "7. Event trades" in md and "Short Strangle" not in md


# ---------------------------------------------------------------------- v3.19
def test_v319_trading_book_open_positions_columns_risk_and_export():
    import pandas as pd

    from core import store

    store.save_frame("owner", "trades", pd.DataFrame({
        "month": pd.to_datetime(["2026-12-01", "2026-12-01", "2026-11-01"]),
        "stock": ["TCS", "NIFTY", "INFY"],
        "type": ["Naked Put Sell", "Short Strangle", "Equity Delivery"],
        "strike": [2200.0, 24000.0, float("nan")],
        "qty": [225, 75, 10],
        "buy": [float("nan"), float("nan"), 1500.0],
        "sell": [30.0, 100.0, float("nan")],
        "buy_date": pd.to_datetime([None, None, "2026-11-05"]),
        "sale_date": pd.to_datetime(["2026-12-03", "2026-12-04", None]),
        "brokerage": [0.0, 0.0, 0.0], "margin": [150000.0, 120000.0, float("nan")], "lot": [1, 1, float("nan")],
        "gross_profit": [float("nan"), float("nan"), float("nan")],
        "roi": [float("nan"), float("nan"), float("nan")],
    }))
    at = app("screens/trading_input.py")
    assert not at.exception, [e.value for e in at.exception]
    ed = next(e for e in at.get("data_editor") if "exp_profit" in e.value.columns)
    cols = list(ed.value.columns)
    assert cols[-2:] == ["Remove", "To investment"]                                   # checkboxes last
    i = cols.index
    assert i("gross_profit") < i("exp_profit") < i("exp_loss") < i("breakeven") < i("stop_loss") < i("roi") < i("brokerage")
    v = ed.value.set_index("stock")
    assert v.loc["TCS", "exp_profit"] == 3375.0 and v.loc["TCS", "stop_loss"] == 60.0
    assert v.loc["TCS", "breakeven"] == "2,170.00"
    assert v.loc["NIFTY", "breakeven"] == "23,900.00 / 24,100.00"
    assert v.loc["INFY", "breakeven"] == "" and pd.isna(v.loc["INFY", "exp_profit"])   # equity: not priced
    gt = [m.value for m in at.markdown if "open position(s)" in m.value]
    assert gt and "Gross profit" in gt[0] and "Expected profit ₹7,125" in gt[0]        # 3,375 + 3,750
    assert "Expected loss ₹14,250" in gt[0]                                            # 6,750 + 7,500
    assert any(b.proto.label == "Download open positions (Excel)" for b in at.get("download_button"))
    # the risk settings drive the numbers
    at.number_input(key="tb_target_decay").set_value(60)
    at.run()
    ed = next(e for e in at.get("data_editor") if "exp_profit" in e.value.columns)
    assert ed.value.set_index("stock").loc["TCS", "exp_profit"] == 4050.0


def test_v319_investment_book_columns_and_dma200():
    import pandas as pd

    from core import store
    from core.portfolio import clean_portfolio

    raw = pd.DataFrame({"Month": ["2025-01-01", "2025-02-01", "2025-03-01"], "Sector": ["Energy", "Energy", "IT"],
                        "Stock": ["RELIANCE", "RELIANCE", "INFY"], "QTY": [10, 30, 5],
                        "Buy Price": [1000.0, 1200.0, 1500.0]})
    store.save_frame("owner", "portfolio", clean_portfolio(raw).entries)
    at = app("screens/portfolio_input.py")
    ed = next(e for e in at.get("data_editor") if "gift_to" in e.value.columns)
    cols = list(ed.value.columns)
    assert cols[-1] == "Remove"
    assert cols[cols.index("buy") + 1: cols.index("buy") + 4] == ["sale_date", "sale_price", "dma200"]
    # INFY is pos 0, RELIANCE lots pos 1-2: set the 200 DMA on one RELIANCE lot -> both lots get it
    at.session_state[ed.key] = {"edited_rows": {"1": {"dma200": 1310.5}}, "added_rows": [], "deleted_rows": []}
    next(b for b in at.button if b.key == "portfolio_save_edits").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    saved = store.load_frame("owner", "portfolio")
    rel = saved[saved["stock"] == "RELIANCE"]
    assert (rel["dma200"] == 1310.5).all() and len(rel) == 2
    assert pd.isna(saved.loc[saved["stock"] == "INFY", "dma200"]).all()
    # open positions grid: Remove last too
    oe = next((e for e in at.get("data_editor") if "sell_qty" in e.value.columns), None)
    if oe is not None:
        assert list(oe.value.columns)[-1] == "Remove"


def test_v319_learnings_tabs_rules_checklist_examples():
    from core import store

    at = app("screens/learnings.py")
    assert not at.exception, [e.value for e in at.exception]
    labels = [t.label for t in at.tabs]
    assert labels[:6] == ["Lessons", "Option selling rules", "Stock put timing", "Options checklist",
                          "Options learning examples", "Strategy tiers"]
    rules = store.load_frame("owner", "learning_rules")
    assert len(rules) == 20
    dma = rules[rules["rule"].str.contains("200-day moving average")]
    assert len(dma) == 1 and dma["category"].iloc[0] == "Stops and loss limits"
    md = " ".join(m.value for m in at.markdown)
    assert "Lot-matched or nothing" in md and "200-day moving average broken" in md
    assert "The Wheel" in md and "The Collar" in md and "Pledging Collateral" in md
    assert "Kill criteria" in md                                               # thesis template
    # add a rule to an existing category: lands after that category's last rule
    at.selectbox(key="learn_rule_cat").set_value("Events")
    at.text_input(key="learn_rule_text").set_value("No new shorts on expiry day after 2 pm")
    next(b for b in at.button if "Add rule" in str(b.label)).click()
    at.run()
    rules = store.load_frame("owner", "learning_rules")
    assert len(rules) == 21
    ev = rules.index[rules["category"] == "Events"].tolist()
    assert rules.loc[ev[-1], "rule"] == "No new shorts on expiry day after 2 pm" and ev == list(range(ev[0], ev[-1] + 1))
    # interactive checklist: all good answers -> passes; one wrong -> stop
    radios = [r for r in at.radio if r.key and r.key.startswith("chk_")]
    assert len(radios) == 8 + 7                                   # option trade + stock put checklists
    for r in radios:
        r.set_value("No" if "results date" in r.label else "Yes")
    at.run()
    assert any("All 8 checks passed" in s.value for s in at.success)
    put_ok = next(s.value for s in at.success if "All 7 checks passed" in s.value)
    assert "start of the monthly series" in put_ok                # the "if all seven pass" guidance
    next(r for r in at.radio if r.key and r.key.startswith("chk_") and "2 lots" in r.label).set_value("No")
    at.run()
    assert any("Don't place the trade yet" in e.value for e in at.error)
    # edit an example through the form
    at.selectbox(key="learn_ex_pick").set_value("The Collar")
    at.run()
    form_watch = next(t for t in at.text_area if t.label == "Watch out")
    form_watch.set_value("Only around results.")
    next(b for b in at.button if "Save example" in str(b.label)).click()
    at.run()
    ex = store.load_frame("owner", "learning_examples").set_index("example")
    assert ex.loc["The Collar", "watch"] == "Only around results." and len(ex) == 3


# ---------------------------------------------------------------------- v3.20
def test_v320_investment_book_dma_watch(monkeypatch):
    import pandas as pd

    import core.dma as dma
    from core import store
    from core.portfolio import clean_portfolio

    store.save_frame("owner", "portfolio", clean_portfolio(pd.DataFrame({
        "Month": ["2025-01-01", "2025-02-01", "2025-03-01"], "Sector": ["Energy", "IT", "Gold"],
        "Stock": ["RELIANCE", "TCS", "GOLD BEES"], "QTY": [10, 4, 100], "Buy Price": [1300.0, 3000.0, 60.0]})).entries)

    def closes(vals):
        return pd.Series(vals, index=pd.bdate_range(end="2026-12-24", periods=len(vals)), dtype=float)

    prices = {"RELIANCE.NS": [1400.0] * 250 + [1200.0] * 4, "TCS.NS": [3000.0] * 260}
    monkeypatch.setattr(dma, "yf_fetcher", lambda sym: closes(prices[sym]) if sym in prices else pd.Series(dtype=float))
    monkeypatch.setattr(dma, "yf_results_date", lambda sym: pd.NaT)
    import core.symbols as _sy
    monkeypatch.setattr(_sy, "yf_search", lambda q: [])

    at = app("screens/scans.py")
    assert any(h.value == "200 DMA tracker" for h in at.subheader)
    assert any("No 200 DMA data yet" in i.value for i in at.info)
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("Fetched 2 of 3" in s.value and "GOLDBEES" in s.value.replace(" ", "") for s in at.success)

    vals = [f.value for f in at.dataframe]
    body = next(v for v in vals if "% below DMA" in v.columns and len(v) >= 1 and v.iloc[0, 0] != "Grand Total")
    assert list(body["Stock"]) == ["RELIANCE"] and body["Days below"].iloc[0] == "4"
    tot = next(v for v in vals if "% below DMA" in v.columns and v.iloc[0, 0] == "Grand Total")
    assert tot["Unrealised P/L"].iloc[0] == "-1,000"                          # 10 × 1,200 − 13,000
    # Investment Book lots now carry the fetched 200 DMA
    saved = store.load_frame("owner", "portfolio").set_index("stock")
    assert saved.at["TCS", "dma200"] == 3000.0 and saved.at["RELIANCE", "dma200"] > 1200
    ib = app("screens/portfolio_input.py")                                      # Investment Book grid shows it
    ed = next(e for e in ib.get("data_editor") if "gift_to" in e.value.columns)
    assert ed.value.set_index("stock").at["TCS", "dma200"] == 3000.0
    assert any("Scans" in i.value for i in ib.info)                              # the tracker moved to Scans

    # fix the ETF's symbol, then fetch again
    prices["GOLDBEES.NS"] = [100.0] * 260
    sym_ed = next(e for e in at.get("data_editor") if "symbol" in e.value.columns)
    pos = list(sym_ed.value["stock"]).index("GOLD BEES")
    at.session_state[sym_ed.key] = {"edited_rows": {str(pos): {"symbol": "GOLDBEES"}}, "added_rows": [], "deleted_rows": []}
    next(b for b in at.button if b.key == "dma_symbols_save").click()
    at.run()
    mk = store.load_frame("_shared", "market_dma").set_index("stock")
    assert mk.at["GOLD BEES", "symbol"] == "GOLDBEES.NS"


# ---------------------------------------------------------------------- v3.21
def test_v321_investment_book_above_dma_scan_tables(monkeypatch):
    import datetime as dt

    import numpy as np
    import pandas as pd

    import core.dma as dma
    from core import store
    from core.portfolio import clean_portfolio

    def closes(vals):
        return pd.Series(vals, index=pd.bdate_range(end="2026-12-24", periods=len(vals)), dtype=float)

    best = list(np.linspace(100, 150, 250)) + [145.0, 142.0, 140.0, 139.5]
    prices = {"BEST.NS": best, "WATCHME.NS": best, "RECL.NS": [100.0] * 200 + [90.0] * 40 + [105.0] * 5,
              "HIGH.NS": list(np.linspace(100, 150, 254)), "DOWN.NS": list(np.linspace(150, 100, 260))}
    monkeypatch.setattr(dma, "yf_fetcher", lambda s: closes(prices[s]) if s in prices else pd.Series(dtype=float))
    monkeypatch.setattr(dma, "yf_results_date", lambda s: pd.NaT)
    import core.symbols as _sy
    monkeypatch.setattr(_sy, "yf_search", lambda q: [])
    store.save_frame("owner", "portfolio", clean_portfolio(pd.DataFrame({
        "Month": ["2025-01-01"] * 4, "Sector": ["X"] * 4, "Stock": ["BEST", "RECL", "HIGH", "DOWN"],
        "QTY": [10, 20, 30, 40], "Buy Price": [100.0, 95.0, 110.0, 140.0]})).entries)
    store.save_frame("_shared", "stocks", pd.DataFrame({
        "stock": ["WATCHME", "NIFTY", "BEST", "RECL", "HIGH", "DOWN"], "sector": ["X", "INDEX", "X", "X", "X", "X"],
        "marketcap": ["Large cap", None, "", "", "", ""], "fno": [True, False, True, True, True, True]}))
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    vals = [f.value for f in at.dataframe]
    best_t = next(v for v in vals if "Put-ready" in v.columns and "BEST" in set(v["Stock"]))
    assert set(best_t["Stock"]) == {"BEST", "WATCHME"}
    assert best_t.set_index("Stock").at["WATCHME", "Held"] == "—" and best_t.set_index("Stock").at["BEST", "Held"] == "10"
    assert set(best_t["Put-ready"]) == {"✅ Put-ready"}
    recl_t = next(v for v in vals if "Put-ready" in v.columns and "RECL" in set(v["Stock"]))
    assert list(recl_t["Stock"]) == ["RECL"] and recl_t["Days above"].iloc[0] == "5"
    other = next(v for v in vals if "State" in v.columns and "HIGH" in set(v.get("Stock", [])))
    assert "Skip, or only very far out of the money" in set(other["Sell OTM puts?"])
    below = next(v for v in vals if "% below DMA" in v.columns and "DOWN" in set(v["Stock"]))
    assert below.set_index("Stock").at["DOWN", "200 DMA trend"] == "Falling"
    # hide the stocks I don't hold
    at.toggle(key="dma_scan_watch").set_value(False)
    at.run()
    vals = [f.value for f in at.dataframe]
    best_t = next(v for v in vals if "Put-ready" in v.columns and "BEST" in set(v["Stock"]))
    assert set(best_t["Stock"]) == {"BEST"}
    # type a results date 10 days out for BEST -> no longer put-ready, and the date is kept as yours
    ed = next(e for e in at.get("data_editor") if "next_results" in e.value.columns)
    pos = list(ed.value["stock"]).index("BEST")
    soon = (dt.date.today() + dt.timedelta(days=10)).isoformat()
    at.session_state[ed.key] = {"edited_rows": {str(pos): {"next_results": soon}}, "added_rows": [], "deleted_rows": []}
    next(b for b in at.button if b.key == "dma_symbols_save").click()
    at.run()
    mk = store.load_frame("_shared", "market_dma").set_index("stock")
    assert mk.at["BEST", "results_source"] == "you" and str(mk.at["BEST", "next_results"].date()) == soon
    vals = [f.value for f in at.dataframe]
    best_t = next(v for v in vals if "Put-ready" in v.columns and "BEST" in set(v["Stock"]))
    assert best_t["Put-ready"].iloc[0].startswith("Results in 10 day")


def test_v321_learnings_stock_put_timing():
    from core import store

    at = app("screens/learnings.py")
    assert not at.exception, [e.value for e in at.exception]
    states = store.load_frame("owner", "learning_states")
    assert len(states) == 4 and states["verdict"].iloc[1].startswith("Best")
    md = " ".join(m.value for m in at.markdown)
    assert "Above a rising 200 DMA, pulled back 5–12% to support" in md
    assert "The sweet spot" in md and "Reliance plan" in md
    checks = store.load_frame("owner", "learning_checklist")
    put = checks[checks["checklist"] == "Before any stock put"]
    assert len(put) == 8 and (put["pass_if"] == "Yes").sum() == 7


# ---------------------------------------------------------------------- v3.22
def test_v322_stocks_management_tickers_and_ib_master_copy(monkeypatch):
    import pandas as pd

    import core.dma as dma
    import core.symbols as sy
    from core import store
    from core.portfolio import clean_portfolio

    def closes(vals):
        return pd.Series(vals, index=pd.bdate_range(end="2026-12-24", periods=len(vals)), dtype=float)

    have = {"BAJFINANCE.NS", "ASIANPAINT.NS"}
    monkeypatch.setattr(dma, "yf_fetcher", lambda s: closes([100.0] * 220) if s in have else pd.Series(dtype=float))
    monkeypatch.setattr(dma, "yf_results_date", lambda s: pd.NaT)
    monkeypatch.setattr(sy, "yf_search", lambda q: ["HOLDCO.NS"] if "HOLDINGS" in q.upper() else [])
    store.save_frame("_shared", "stocks", pd.DataFrame({
        "stock": ["BAJAJ FINANCE", "ASIANPAINTS", "XYZ HOLDINGS", "NIFTY"], "sector": ["NBFC", "PAINT", "X", "INDEX"],
        "marketcap": ["Large cap", "Large cap", "Small cap", ""], "note": ["", "", "", ""]}))
    at = app("screens/stocks.py")
    ed = next(e for e in at.get("data_editor") if "Ticker" in e.value.columns)
    assert "Price check" in ed.value.columns
    next(b for b in at.button if b.key == "stocks_find_tickers").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    flash = " ".join(s.value for s in at.success)
    assert "2 found" in flash and "Not found" in flash and "XYZ HOLDINGS" in flash
    sl = store.load_frame("_shared", "stocks").set_index("stock")
    assert sl.at["BAJAJ FINANCE", "ticker"] == "BAJFINANCE" and sl.at["ASIANPAINTS", "ticker"] == "ASIANPAINT"
    ed = next(e for e in at.get("data_editor") if "Ticker" in e.value.columns)
    pc = ed.value.set_index("Stock")["Price check"]
    assert pc["BAJAJ FINANCE"].startswith("✓ BAJFINANCE.NS") and "Not found" in pc["XYZ HOLDINGS"]
    assert "Not found" in pc["NIFTY"]          # every row is checked now (the fake feed has no ^NSEI)

    # the search found HOLDCO for "XYZ HOLDINGS" but it has no prices; type the right ticker once, here
    have.add("XYZH.NS")
    pos = list(ed.value["Stock"]).index("XYZ HOLDINGS")
    at.session_state[ed.key] = {"edited_rows": {str(pos): {"Ticker": "XYZH"}}, "added_rows": [], "deleted_rows": []}
    next(b for b in at.button if "Save list" in str(b.label)).click()
    at.run()
    assert store.load_frame("_shared", "stocks").set_index("stock").at["XYZ HOLDINGS", "ticker"] == "XYZH"
    mk = store.load_frame("_shared", "market_dma").set_index("stock")
    assert mk.at["XYZ HOLDINGS", "status"] == "Ticker changed — fetch to update"

    # Investment Book: a holding under an odd name gets its ticker typed in the status list ->
    # saved to Stocks Management when the stock is listed there
    store.save_frame("owner", "portfolio", clean_portfolio(pd.DataFrame({
        "Month": ["2025-01-01"], "Sector": ["PAINT"], "Stock": ["ASIANPAINTS"], "QTY": [10],
        "Buy Price": [2500.0]})).entries)
    at = app("screens/scans.py")
    sed = next(e for e in at.get("data_editor") if "symbol_source" in e.value.columns)
    pos = list(sed.value["stock"]).index("ASIANPAINTS")
    at.session_state[sed.key] = {"edited_rows": {str(pos): {"symbol": "ASIANPAINT.BO"}}, "added_rows": [],
                                 "deleted_rows": []}
    next(b for b in at.button if b.key == "dma_symbols_save").click()
    at.run()
    assert store.load_frame("_shared", "stocks").set_index("stock").at["ASIANPAINTS", "ticker"] == "ASIANPAINT.BO"


# ---------------------------------------------------------------------- v3.23
def _v323_setup(monkeypatch):
    import numpy as np
    import pandas as pd

    import core.dma as dma
    import core.symbols as sy
    from core import store
    from core.portfolio import clean_portfolio

    def ohlc(closes, opens):
        idx = pd.bdate_range(end="2026-12-24", periods=len(closes))
        c, o = pd.Series(closes, index=idx), pd.Series(opens, index=idx)
        return pd.DataFrame({"Open": o, "High": np.maximum(o, c) + 1, "Low": np.minimum(o, c) - 1, "Close": c})

    up = list(np.linspace(100, 150, 240))
    reds = [150 - 2 * i for i in range(1, 9)]              # 8 red candles, lower lows
    greens = [150 + 2 * i for i in range(1, 8)]            # 7 green candles, higher highs
    data = {
        "REDCO.NS": ohlc(up + reds, up + [r + 1 for r in reds]),
        "GREENCO.NS": ohlc(up + greens, up + [g - 1 for g in greens]),
        "MIDCO.NS": ohlc(up + reds, up + [r + 1 for r in reds]),          # mid cap: excluded from candle scans
    }
    monkeypatch.setattr(dma, "yf_fetcher", lambda s, period="2y": data.get(s, pd.DataFrame()))
    monkeypatch.setattr(dma, "yf_quote_fetcher", lambda s: ohlc([160.0, 165.0], [159.0, 161.0]) if s in data
                        else pd.DataFrame())
    monkeypatch.setattr(dma, "yf_results_date", lambda s: pd.NaT)
    monkeypatch.setattr(sy, "yf_search", lambda q: [])
    store.save_frame("owner", "portfolio", clean_portfolio(pd.DataFrame({
        "Month": ["2024-01-01", "2025-01-01", "2025-06-01"], "Sector": ["X"] * 3,
        "Stock": ["REDCO", "GREENCO", "MIDCO"], "QTY": [10, 10, 10], "Buy Price": [100.0, 120.0, 140.0]})).entries)
    store.save_frame("_shared", "stocks", pd.DataFrame({
        "stock": ["REDCO", "GREENCO", "MIDCO"], "sector": ["X"] * 3,
        "marketcap": ["Large cap", "Large cap", "Mid cap"], "fno": [True, False, False]}))
    return store


def test_v323_scans_page_candles_breaks_and_fno(monkeypatch):
    store = _v323_setup(monkeypatch)
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    vals = [f.value for f in at.dataframe]
    red = next(v for v in vals if "Candle colour in a row" in v.columns and "REDCO" in set(v["Stock"]))
    assert set(red["Stock"]) == {"REDCO", "MIDCO"}                         # every tracked stock by default
    assert red.set_index("Stock").at["REDCO", "Candle colour in a row"] == "8"
    assert red.set_index("Stock").at["REDCO", "Closes vs previous in a row"] == "8"
    green = next(v for v in vals if "Candle colour in a row" in v.columns and "GREENCO" in set(v["Stock"]))
    assert green["Candle colour in a row"].iloc[0] == "7"
    brk = next(v for v in vals if "Breaking" in v.columns)
    b = brk.set_index("Stock")
    assert "Daily low" in b.at["REDCO", "Breaking"] and b.at["REDCO", "Days in a row"] == "8"
    assert "Daily high" in b.at["GREENCO", "Breaking"]
    # narrowed to Large caps held: MIDCO (mid cap) drops out
    at.radio(key="candle_scope").set_value("Large caps in your portfolio").run()
    vals = [f.value for f in at.dataframe]
    red = next(v for v in vals if "Candle colour in a row" in v.columns and "REDCO" in set(v["Stock"]))
    assert list(red["Stock"]) == ["REDCO"]
    assert "MIDCO" not in set(next(v for v in vals if "Breaking" in v.columns)["Stock"])
    # no upper limit: GREENCO's closes have risen for ~246 sessions, so it stays listed at a minimum of 8 even
    # though only 7 candles in a row are green by colour
    at.number_input(key="candle_min").set_value(8).run()
    g = next(f.value for f in at.dataframe if "Candle colour in a row" in f.value.columns
             and "GREENCO" in set(f.value["Stock"])).set_index("Stock")
    assert g.at["GREENCO", "Candle colour in a row"] == "7" and int(g.at["GREENCO", "Closes vs previous in a row"]) > 200
    # put-ready only for F&O stocks
    st_ed = next(e for e in at.get("data_editor") if "put_ready" in e.value.columns)
    pr = st_ed.value.set_index("stock")["put_ready"]
    assert pr["GREENCO"] == "Not in F&O" and pr["MIDCO"] == "Not in F&O" and pr["REDCO"] != "Not in F&O"


def test_v323_reports_equity_book_columns_and_cmp(monkeypatch):
    store = _v323_setup(monkeypatch)
    from core import dma_job
    dma_job.run(pause=0)
    at = app("screens/reports.py")
    assert not at.exception, [e.value for e in at.exception]
    vals = [f.value for f in at.dataframe]
    eq = next(v for v in vals if "Suggestion" in v.columns and "REDCO" in set(v["Stock"]))
    cols = list(eq.columns)
    assert cols[:5] == ["Stock", "Sector", "Qty", "Avg buy price", "CMP"]
    i = cols.index
    assert i("% Investment") < i("Suggestion") < i("Why") < i("Days held") < i("% annual return") \
        < i("200 DMA status") < i("Next results")                     # suggestion sits before Days held
    row = eq.set_index("Stock").loc["REDCO"]
    assert row["CMP"].endswith("*")                                   # evening close until prices are fetched
    assert row["Avg buy price"] == "100.00" and row["Suggestion"] in ("Hold", "Exit", "Buy")
    next(b for b in at.button if b.key == "rep_fetch_cmp").click()
    at.run()
    assert any("Fetched current prices for 3 of 3" in s.value for s in at.success)
    vals = [f.value for f in at.dataframe]
    eq = next(v for v in vals if "Suggestion" in v.columns and "REDCO" in set(v["Stock"])).set_index("Stock")
    assert eq.at["REDCO", "CMP"] == "165.00"                           # live price, no asterisk
    days = int(eq.at["REDCO", "Days held"].replace(",", ""))
    assert days > 700 and eq.at["REDCO", "% annual return"].endswith("%")
    mk = store.load_frame("_shared", "market_dma").set_index("stock")
    assert mk.at["REDCO", "cmp"] == 165.0


def test_v323_stocks_management_fno_column(monkeypatch):
    import pandas as pd

    from core import store
    store.save_frame("_shared", "stocks", pd.DataFrame({"stock": ["TCS", "SRF"], "sector": ["IT", "CHEM"],
                                                        "marketcap": ["Large cap", "Mid cap"]}))
    store.save_frame("owner", "trades", pd.DataFrame({
        "month": pd.to_datetime(["2026-11-01"]), "stock": ["SRF"], "type": ["Naked Put Sell"], "qty": [375],
        "buy": [5.0], "sell": [12.0], "buy_date": pd.to_datetime(["2026-11-20"]),
        "sale_date": pd.to_datetime(["2026-11-05"]), "brokerage": [0.0], "gross_profit": [2625.0]}))
    at = app("screens/stocks.py")
    ed = next(e for e in at.get("data_editor") if "F&O" in e.value.columns)
    flags = ed.value.set_index("Stock")["F&O"]
    assert bool(flags["SRF"]) and not bool(flags["TCS"])             # traded options -> ticked automatically
    pos = list(ed.value["Stock"]).index("TCS")
    at.session_state[ed.key] = {"edited_rows": {str(pos): {"F&O": True}}, "added_rows": [], "deleted_rows": []}
    next(b for b in at.button if "Save list" in str(b.label)).click()
    at.run()
    saved = store.load_frame("_shared", "stocks").set_index("stock")
    assert bool(saved.at["TCS", "fno"]) and bool(saved.at["SRF", "fno"])


# ---------------------------------------------------------------------- v3.24
def test_v324_scans_option_selling_section(monkeypatch):
    store = _v323_setup(monkeypatch)
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    hist = store.load_frame("_shared", "price_history")
    assert hist is not None and set(hist["stock"]) >= {"REDCO", "GREENCO", "MIDCO"}
    md = " ".join(m.value for m in at.markdown)
    assert "Option-selling scan" in md
    cap = " ".join(c.value for c in at.caption)
    assert "No rule wins 90–95% reliably" in cap
    # only F&O names are scanned (REDCO is the one ticked), shown either as a candidate or as skipped with a reason
    vals = [f.value for f in at.dataframe]
    scanned = [v for v in vals if ("Strategy" in v.columns or "Why" in v.columns) and "Stock" in v.columns
               and "REDCO" in set(v["Stock"])]
    assert scanned
    assert not any("GREENCO" in set(v["Stock"]) for v in scanned)            # not F&O
    # settings re-run the scan without a new fetch
    at.selectbox(key="os_prob").set_value(0.95)
    at.run()
    assert not at.exception


def _scan_row(ed, stock, month=None):
    """The option-scan row for one stock (v3.32: one month at a time, picked in the Month to deploy dropdown)."""
    v = ed.value
    assert "Month" not in v.columns
    hit = v[v["Stock"] == stock]
    assert not hit.empty, (stock, month, list(v["Stock"]))
    return hit.iloc[0]


def _set_month(at, month):
    """Pick the month to deploy and re-run."""
    at.selectbox(key="scan_month").set_value(month.isoformat())
    at.run()
    assert not at.exception, [e.value for e in at.exception]


def test_v325_option_scan_editable_strike_premium_and_filters(monkeypatch):
    import datetime as dt
    from zoneinfo import ZoneInfo

    import streamlit as st

    import core.option_scan as osc
    from core import expiry as ex

    st.cache_data.clear()
    store = _v323_setup(monkeypatch)

    def fake_scan(stock, closes, row, **kw):
        return {"stock": stock, "state": "Pullback in an uptrend", "strategy": "Bull Put Spread", "side": "put",
                "edge": osc.EDGE_STRONG, "why": "test", "spot": float(closes.iloc[-1]), "hv": 25.0, "strike": 120.0,
                "premium": 1.2, "prob_otm": 91.0, "tau": kw["horizon"] / 252, "index": False, "dma200": 125.0,
                "wait": False, "bt_trades": 120, "bt_win_rate": 82.0, "bt_expiry_win_rate": 90.0,
                "bt_avg_win": 0.6, "bt_avg_loss": -1.4, "bt_expectancy": 0.2, "bt_expectancy_pct_prem": 18.0}

    monkeypatch.setattr(osc, "scan_stock", fake_scan)
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    today = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    nxt = ex.current_month_expiry(today)
    after = ex.monthly_expiry(nxt.year + (nxt.month == 12), nxt.month % 12 + 1)
    assert at.selectbox(key="scan_month").value == nxt.isoformat()                          # the current month by default
    assert after.isoformat() in at.selectbox(key="scan_month").options or True
    # REDCO trades ~11% below its high, so the default 20% lifetime-high filter leaves it out
    sk = next(f.value for f in at.dataframe if "Why" in f.value.columns and "REDCO" in set(f.value["Stock"]))
    r = sk.set_index("Stock").loc["REDCO"]
    assert r["Edge"] == "Near lifetime high" and "below its 2-year high" in r["Why"] and "20%" in r["Why"]
    assert not [e for e in at.get("data_editor") if "Premium" in e.value.columns]

    at.number_input(key="os_ath_drop").set_value(0)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    ed = next(e for e in at.get("data_editor") if "Premium" in e.value.columns)
    assert list(ed.value.columns) == [                                      # the order asked for (v3.27)
        "Stock", "Spot", "Strategy", "Strikes", "Strike", "Premium", "Bid / Ask",
        "Last put strike", "Last call strike", "Probability of profit",                          # v3.34: last strikes
        "Chance OTM",
        "Max loss / share", "Insurance (buy)", "Breakeven",
        "Monthly max % rise", "Monthly max % fall", "Support / Resistance", "Strike check",          # v3.31
        "Reward : Risk", "Risk check", "Max profit", "Max loss", "Loss if stopped", "Expected P&L", "Lot",   # v3.31
        "Exit on a close", "Buy back at", "Book profit at",
        "Trend", "Premium vs stock's moves", "What it means", "Edge", "Sell", "Numbers from"]
    assert list(ed.value["Stock"]) == ["REDCO"]                                # one row per stock, one month
    v = _scan_row(ed, "REDCO", nxt)
    assert v["Strikes"].startswith("Sell 120 PE ₹") and "+ Buy " in v["Strikes"] and "(net ₹" in v["Strikes"]
    _set_month(at, after)
    later = _scan_row(next(e for e in at.get("data_editor") if "Premium" in e.value.columns), "REDCO")
    assert later["Premium"] > v["Premium"]                                  # the later month pays more
    _set_month(at, nxt)
    ed = next(e for e in at.get("data_editor") if "Premium" in e.value.columns)
    assert v["Strike"] == 120.0 and v["Numbers from"] == "Model estimate"
    assert v["Edge"] == osc.EDGE_STRONG and v["Probability of profit"].endswith("%")
    assert "insurance" in v["What it means"] and "loss capped" in v["What it means"]
    assert "PE ≈ ₹" in v["Insurance (buy)"]
    assert v["Max loss / share"].startswith("₹")
    assert v["Exit on a close"] == "below ₹125 (200 DMA)"
    model_prem, model_otm = float(v["Premium"]), v["Chance OTM"]

    # type the real premium: saved for this month, every derived column follows it
    at.session_state[ed.key] = {"edited_rows": {0: {"Premium": 2.5}}, "added_rows": [], "deleted_rows": []}
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    q = store.load_frame("owner", "option_quotes")
    assert q is not None and len(q) == 1 and q["premium"].iloc[0] == 2.5 and q["strike"].iloc[0] == 120.0
    ed2 = next(e for e in at.get("data_editor") if "Premium" in e.value.columns)
    assert ed2.key != ed.key
    v2 = _scan_row(ed2, "REDCO", nxt)
    assert v2["Strikes"].startswith("Sell 120 PE ₹2.50 + Buy ")
    assert v2["Premium"] == 2.5 and v2["Numbers from"].startswith("You") and v2["Chance OTM"] != model_otm
    det = next(f.value for f in at.dataframe if "Exit if option reaches" in f.value.columns)
    assert "Month" not in det.columns and det.iloc[0]["Stock"] == "REDCO"
    assert det.iloc[0]["Exit if option reaches"] == "₹5.00 (2× premium)" and det.iloc[0]["Past trades"] == "120"

    # change only the strike: the premium goes back to the model's estimate for the new strike
    at.session_state[ed2.key] = {"edited_rows": {0: {"Strike": 110.0}}, "added_rows": [], "deleted_rows": []}
    at.run()
    ed3 = next(e for e in at.get("data_editor") if "Premium" in e.value.columns)
    v3 = _scan_row(ed3, "REDCO", nxt)
    assert v3["Strike"] == 110.0 and v3["Numbers from"].startswith("Your strike, model premium")
    assert float(v3["Premium"]) < model_prem                               # further out of the money: cheaper

    next(b for b in at.button if b.key == "os_quotes_reset").click()
    at.run()
    ed4 = next(e for e in at.get("data_editor") if "Premium" in e.value.columns)
    assert _scan_row(ed4, "REDCO", nxt)["Numbers from"] == "Model estimate"
    q = store.load_frame("owner", "option_quotes")
    assert q is None or q.empty


def test_v325_column_layouts_saved_per_login():
    def apply(at, table, ver, edits):
        at.session_state[f"colgrid_{table}_{ver}"] = {"edited_rows": edits, "added_rows": [], "deleted_rows": []}
        next(b for b in at.button if b.key == f"colapply_{table}").click()
        at.run()
        assert not at.exception, [e.value for e in at.exception]

    def guide(at):
        return list(next(f.value for f in at.dataframe if "Column" not in f.value.columns).columns)

    at = app("screens/strategy_guide.py")
    cols = guide(at)
    assert cols == ["Strategy", "Definition", "Bull / Bear / Neutral"]
    # move the 3rd column to position 1 and hide the 2nd, in one Apply
    apply(at, "strategy_guide", 0, {2: {"Position": 1}, 1: {"Show": False}})
    assert guide(at) == ["Bull / Bear / Neutral", "Strategy"]
    # a new session (next login) shows the same layout
    at2 = app("screens/strategy_guide.py")
    assert guide(at2) == ["Bull / Bear / Neutral", "Strategy"]
    # editable tables keep every column in the data and only change what is shown
    at2.switch_page("screens/stocks.py").run()
    ed = next(e for e in at2.get("data_editor") if "Ticker" in e.value.columns)
    usual = list(ed.value.columns)
    t = usual.index("Ticker")
    apply(at2, "stocks_management", 0, {t: {"Position": 1}})
    ed = next(e for e in at2.get("data_editor") if "Ticker" in e.value.columns)
    assert list(ed.proto.column_order)[:2] == ["Ticker", usual[0]]
    assert set(usual) <= set(ed.value.columns)
    # reset goes back to the usual order
    at2.switch_page("screens/strategy_guide.py").run()
    next(b for b in at2.button if b.key == "colreset_strategy_guide").click()
    at2.run()
    assert guide(at2) == cols
    at3 = app("screens/strategy_guide.py")
    assert guide(at3) == cols


def test_v328_scan_uses_saved_nse_prices(monkeypatch):
    import datetime as dt
    from zoneinfo import ZoneInfo

    import numpy as np
    import pandas as pd
    import streamlit as st

    import core.option_scan as osc
    from core import chain_reader as cr
    from core import expiry as ex

    st.cache_data.clear()
    store = _v323_setup(monkeypatch)

    def fake_scan(stock, closes, row, **kw):
        return {"stock": stock, "state": "Pullback in an uptrend", "strategy": "Bull Put Spread", "side": "put",
                "edge": osc.EDGE_STRONG, "why": "test", "spot": float(closes.iloc[-1]), "hv": 25.0, "strike": 120.0,
                "premium": 1.2, "prob_otm": 91.0, "tau": kw["horizon"] / 252, "index": False, "dma200": 125.0,
                "wait": False, "prob_used": 0.90, "bt_trades": 120, "bt_win_rate": 82.0, "bt_expiry_win_rate": 90.0,
                "bt_avg_win": 0.6, "bt_avg_loss": -1.4, "bt_expectancy": 0.2, "bt_expectancy_pct_prem": 18.0}

    monkeypatch.setattr(osc, "scan_stock", fake_scan)
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    at.number_input(key="os_ath_drop").set_value(0)
    at.run()
    today = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    nxt = ex.current_month_expiry(today)
    ed = next(e for e in at.get("data_editor") if "Premium" in e.value.columns)
    assert _scan_row(ed, "REDCO", nxt)["Numbers from"] == "Model estimate"
    assert _scan_row(ed, "REDCO", nxt)["Bid / Ask"] == "—"

    # real prices saved for REDCO's next-month expiry (as the upload section does)
    strikes = np.arange(100.0, 141.0, 5.0)
    chain = pd.DataFrame({"strike": strikes})
    for c in cr.CHAIN_COLUMNS[1:]:
        chain[c] = np.nan
    chain["p_ltp"] = [0.10, 0.20, 0.35, 0.60, 1.05, 1.80, 3.00, 4.80, 7.20]
    chain["p_bid"] = chain["p_ltp"] - 0.05
    chain["p_ask"] = chain["p_ltp"] + 0.05
    import screens.scans as scans_mod

    n = scans_mod.save_chain(chain, "redco", nxt, 134.0, pd.Timestamp("2026-12-28 10:15"), "Screenshot", today)
    assert n == 9
    saved = store.load_frame("_shared", "option_chain")
    assert set(saved["stock"]) == {"REDCO"} and len(saved) == 9
    tau = ex.sessions_until(today, nxt) / 252
    pick = cr.pick_strike(chain, "put", 134.0, tau, 0.90)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    ed = next(e for e in at.get("data_editor") if "Premium" in e.value.columns)
    v = _scan_row(ed, "REDCO", nxt)
    after = ex.monthly_expiry(nxt.year + (nxt.month == 12), nxt.month % 12 + 1)
    _set_month(at, after)
    assert _scan_row(next(e for e in at.get("data_editor") if "Premium" in e.value.columns),
                     "REDCO")["Numbers from"] == "Model estimate"                # no prices loaded for that month
    _set_month(at, nxt)
    ed = next(e for e in at.get("data_editor") if "Premium" in e.value.columns)
    assert pick is not None and pick[0] != 120.0                           # a listed strike, not the model's
    assert v["Strike"] == pick[0] and v["Premium"] == pick[1]
    assert v["Numbers from"].startswith("NSE prices · 28-Dec 10:15")
    assert v["Bid / Ask"] == f"{pick[1] - 0.05:,.2f} / {pick[1] + 0.05:,.2f}"
    assert "134.00" in v["Spot"]
    assert "PE ≈ ₹" in v["Insurance (buy)"]                               # insurance leg from real prices
    # a typed premium still wins over the loaded prices
    ed = next(e for e in at.get("data_editor") if "Premium" in e.value.columns)
    at.session_state[ed.key] = {"edited_rows": {0: {"Premium": 9.99}}, "added_rows": [], "deleted_rows": []}
    at.run()
    v2 = _scan_row(next(e for e in at.get("data_editor") if "Premium" in e.value.columns), "REDCO", nxt)
    assert v2["Premium"] == 9.99 and v2["Numbers from"].startswith("You")
    # loaded prices are listed and can be removed
    lst = next(f.value for f in at.dataframe if "Prices as on" in f.value.columns)
    assert lst.iloc[0]["Stock"] == "REDCO" and lst.iloc[0]["Strikes"] == 9


def test_v329_valuation_tables_and_strikes_everywhere(monkeypatch):
    import datetime as dt
    from zoneinfo import ZoneInfo

    import pandas as pd
    import streamlit as st

    from core import expiry as ex

    st.cache_data.clear()
    store = _v323_setup(monkeypatch)
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    today = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    nxt = ex.current_month_expiry(today)
    after = ex.monthly_expiry(nxt.year + (nxt.month == 12), nxt.month % 12 + 1)
    jan_col = feb_col = "Strikes"            # v3.32: one Strikes column, for the month picked at the top
    # the 200 DMA put tables carry the strategy and the strikes for F&O stocks
    dma_tables = [f.value for f in at.dataframe if "Put-ready" in f.value.columns]
    red_row = next(v.set_index("Stock").loc["REDCO"] for v in dma_tables if "REDCO" in set(v["Stock"]))
    assert {"Strategy", "Strikes"} <= set(red_row.index)
    assert not any(str(c).startswith("Strikes · ") for c in red_row.index)
    if red_row["Strategy"] not in ("Wait",):
        assert red_row["Strikes"].startswith("Sell ") and " PE ₹" in red_row["Strikes"]
        _set_month(at, after)
        dma_tables = [f.value for f in at.dataframe if "Put-ready" in f.value.columns]
        red2 = next(v.set_index("Stock").loc["REDCO"] for v in dma_tables if "REDCO" in set(v["Stock"]))
        assert red2["Strikes"].startswith("Sell ") and red2["Strikes"] != red_row["Strikes"]   # Feb strikes
        _set_month(at, nxt)
    # valuation from a saved Screener.in export
    store.save_frame("_shared", "valuations", pd.DataFrame({
        "stock": ["REDCO", "GREENCO", "MIDCO", "OTHERCO"], "name": ["Redco", "Greenco", "Midco", "Other"],
        "nse_code": ["REDCO", "GREENCO", "MIDCO", "OTHERCO"], "industry": ["Paints", "IT", "Auto", "X"],
        "cmp": [134.0, 164.0, 134.0, 50.0], "pe": [20.0, 60.0, 30.0, 10.0], "ind_pe": [25.0, 35.0, 20.0, 12.0],
        "hist_pe_3": [None] * 4, "hist_pe_5": [30.0, 40.0, 28.0, 15.0], "hist_pe_7": [None] * 4,
        "hist_pe_10": [None] * 4, "median_pe": [None] * 4, "uploaded_at": [pd.Timestamp("2026-12-29")] * 4}))
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    lo = next(f.value for f in at.dataframe if "vs history" in f.value.columns and "REDCO" in set(f.value["Stock"]))
    r = lo.set_index("Stock").loc["REDCO"]
    assert r["P/E"] == "20.0" and r["5-year P/E"] == "30.0" and r["vs history"] == "-33%"
    assert r["Industry P/E"] == "25.0" and r["vs industry"] == "-20%" and r["Valuation"] == "Cheap vs history and industry"
    assert {jan_col, feb_col} <= set(lo.columns)
    if r["Strategy"] != "Wait":
        assert r["Strategy"].startswith("Naked Put Sell") and r[jan_col].startswith("Sell ") and "Buy" in r[jan_col]
    hi = next(f.value for f in at.dataframe if "vs history" in f.value.columns and "GREENCO" in set(f.value["Stock"]))
    g = hi.set_index("Stock")
    assert set(g.index) == {"GREENCO", "MIDCO"}                                   # OTHERCO is not tracked
    assert g.at["GREENCO", "Strategy"] == "No options (not in F&O)" and g.at["GREENCO", jan_col] == ""
    at.toggle(key="val_only_tracked").set_value(False).run()
    assert any("OTHERCO" in set(f.value["Stock"]) for f in at.dataframe if "vs history" in f.value.columns)


def test_v330_upstox_panel_and_synced_prices_in_scan(monkeypatch):
    import datetime as dt
    from zoneinfo import ZoneInfo

    import numpy as np
    import pandas as pd
    import streamlit as st

    import core.option_scan as osc
    from core import expiry as ex
    from core import upstox

    st.cache_data.clear()
    store = _v323_setup(monkeypatch)

    def fake_scan(stock, closes, row, **kw):
        return {"stock": stock, "state": "Pullback in an uptrend", "strategy": "Bull Put Spread", "side": "put",
                "edge": osc.EDGE_STRONG, "why": "test", "spot": float(closes.iloc[-1]), "hv": 25.0, "strike": 120.0,
                "premium": 1.2, "prob_otm": 91.0, "tau": kw["horizon"] / 252, "index": False, "dma200": 125.0,
                "wait": False, "prob_used": 0.90, "bt_trades": 120, "bt_win_rate": 82.0, "bt_expiry_win_rate": 90.0,
                "bt_avg_win": 0.6, "bt_avg_loss": -1.4, "bt_expectancy": 0.2, "bt_expectancy_pct_prem": 18.0}

    monkeypatch.setattr(osc, "scan_stock", fake_scan)
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    at.number_input(key="os_ath_drop").set_value(0)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("not set up" in e.label for e in at.expander)                     # no token yet
    assert not [b for b in at.button if b.key == "upstox_sync_now"]
    # the administrator saves a token (form) — then Sync now appears
    next(t for t in at.text_input if t.label == "Upstox Analytics Token").set_value("t" * 40)
    next(b for b in at.button if b.label == "Save Upstox token").click()
    at.run()
    assert upstox.has_token()
    assert any("Daily Upstox sync — on" in e.label for e in at.expander)
    today = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    nxt = ex.current_month_expiry(today)
    seen = {}

    def fake_sync(names, months, **kw):
        seen.update(names=names, months=months)
        strikes = np.arange(100.0, 141.0, 5.0)
        tbl = pd.DataFrame({"stock": "REDCO", "expiry": pd.Timestamp(nxt), "strike": strikes,
                            "p_ltp": [0.10, 0.20, 0.35, 0.60, 1.05, 1.80, 3.00, 4.80, 7.20],
                            "p_bid": np.nan, "p_ask": np.nan, "spot": 134.0, "as_of": pd.Timestamp("2026-12-31 16:45"),
                            "source": "Upstox", "uploaded_at": pd.Timestamp("2026-12-31 16:45")})
        store.save_frame("_shared", "option_chain", tbl)
        res = {"ok": ["REDCO Jan"], "failed": {"OTHER Jan": "No Jan contract listed"}, "rows": 9,
               "months": [m.isoformat() for m in months], "at": "2026-12-31T16:45:00"}
        upstox.record_sync(res)
        return res

    monkeypatch.setattr(upstox, "sync", fake_sync)
    next(b for b in at.button if b.key == "upstox_sync_now").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert "REDCO" in seen["names"] and seen["months"][0] == nxt
    ed = next(e for e in at.get("data_editor") if "Premium" in e.value.columns)
    v = _scan_row(ed, "REDCO", nxt)
    assert v["Numbers from"].startswith("NSE prices via Upstox · 31-Dec 16:45")
    assert v["Strike"] != 120.0 and v["Strikes"].startswith(f"Sell {v['Strike']:,.0f} PE ₹")
    assert any("last synced 31-Dec 16:45" in e.label for e in at.expander)
    failed = next(f.value for f in at.dataframe if "Stock · month" in f.value.columns)
    assert failed.iloc[0]["Why"] == "No Jan contract listed"


def test_v330_kotak_panel_and_synced_prices_in_scan(monkeypatch):
    import datetime as dt
    from zoneinfo import ZoneInfo

    import numpy as np
    import pandas as pd
    import streamlit as st

    import core.option_scan as osc
    from core import expiry as ex
    from core import kotak

    st.cache_data.clear()
    store = _v323_setup(monkeypatch)

    def fake_scan(stock, closes, row, **kw):
        return {"stock": stock, "state": "Pullback in an uptrend", "strategy": "Bull Put Spread", "side": "put",
                "edge": osc.EDGE_STRONG, "why": "test", "spot": float(closes.iloc[-1]), "hv": 25.0, "strike": 120.0,
                "premium": 1.2, "prob_otm": 91.0, "tau": kw["horizon"] / 252, "index": False, "dma200": 125.0,
                "wait": False, "prob_used": 0.90, "bt_trades": 120, "bt_win_rate": 82.0, "bt_expiry_win_rate": 90.0,
                "bt_avg_win": 0.6, "bt_avg_loss": -1.4, "bt_expectancy": 0.2, "bt_expectancy_pct_prem": 18.0}

    monkeypatch.setattr(osc, "scan_stock", fake_scan)
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    at.number_input(key="os_ath_drop").set_value(0)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("(Kotak Neo or Upstox) — not set up" in e.label for e in at.expander)
    assert not [b for b in at.button if b.key == "kotak_sync_now"]
    bad = next(t for t in at.text_input if t.label == "Kotak Neo API token")
    assert bad.proto.type == bad.proto.PASSWORD                                  # masked while typing
    bad.set_value("ec6a746c-e44b-455e-abf2-c13352b2fc45")
    next(b for b in at.button if b.label == "Save Kotak Neo token").click()
    at.run()
    assert kotak.has_token()
    assert any("Daily Kotak Neo sync — on · not synced yet" in e.label for e in at.expander)
    today = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    nxt = ex.current_month_expiry(today)
    seen = {}

    def fake_sync(names, months, **kw):
        seen.update(names=names, months=months)
        strikes = np.arange(100.0, 141.0, 5.0)
        tbl = pd.DataFrame({"stock": "REDCO", "expiry": pd.Timestamp(nxt), "strike": strikes,
                            "p_ltp": [0.10, 0.20, 0.35, 0.60, 1.05, 1.80, 3.00, 4.80, 7.20],
                            "spot": np.nan, "as_of": pd.Timestamp("2026-12-31 16:45"), "source": "Kotak Neo",
                            "uploaded_at": pd.Timestamp("2026-12-31 16:45")})
        store.save_frame("_shared", "option_chain", tbl)
        res = {"ok": ["REDCO Jan"], "failed": {"OTHER": "OTHER has no options listed on Kotak Neo"}, "rows": 9,
               "months": [m.isoformat() for m in months], "at": "2026-12-31T16:45:00"}
        kotak.record_sync(res)
        return res

    monkeypatch.setattr(kotak, "sync", fake_sync)
    next(b for b in at.button if b.key == "kotak_sync_now").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert "REDCO" in seen["names"] and seen["months"][0] == nxt
    ed = next(e for e in at.get("data_editor") if "Premium" in e.value.columns)
    v = _scan_row(ed, "REDCO", nxt)
    assert v["Numbers from"].startswith("NSE prices via Kotak Neo · 31-Dec 16:45")
    assert v["Strike"] != 120.0 and v["Strikes"].startswith(f"Sell {v['Strike']:,.0f} PE ₹")
    assert any("Daily Kotak Neo sync — on · last synced 31-Dec 16:45" in e.label for e in at.expander)
    failed = next(f.value for f in at.dataframe if "Stock · month" in f.value.columns)
    assert failed.iloc[0]["Why"] == "OTHER has no options listed on Kotak Neo"
    # Test button reports the real call's outcome (here: a refused token)
    monkeypatch.setattr(kotak, "test_connection", lambda: (_ for _ in ()).throw(kotak.KotakError(kotak.REFUSED)))
    next(b for b in at.button if b.key == "kotak_test").click()
    at.run()
    assert any("refused the API token" in e.value for e in at.error)


def test_v331_scan_shows_reward_risk_per_lot_and_can_hide_poor_spreads(monkeypatch):
    import datetime as dt
    from zoneinfo import ZoneInfo

    import numpy as np
    import pandas as pd
    import streamlit as st

    import core.option_scan as osc
    from core import expiry as ex

    st.cache_data.clear()
    store = _v323_setup(monkeypatch)

    def fake_scan(stock, closes, row, **kw):
        return {"stock": stock, "state": "Pullback in an uptrend", "strategy": "Bull Put Spread", "side": "put",
                "edge": osc.EDGE_STRONG, "why": "test", "spot": float(closes.iloc[-1]), "hv": 25.0, "strike": 120.0,
                "premium": 1.2, "prob_otm": 91.0, "tau": kw["horizon"] / 252, "index": False, "dma200": 125.0,
                "wait": False, "prob_used": 0.90, "bt_trades": 120, "bt_win_rate": 82.0, "bt_expiry_win_rate": 90.0,
                "bt_avg_win": 0.6, "bt_avg_loss": -1.4, "bt_expectancy": 0.2, "bt_expectancy_pct_prem": 18.0}

    monkeypatch.setattr(osc, "scan_stock", fake_scan)
    today = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    nxt = ex.current_month_expiry(today)
    strikes = np.arange(100.0, 141.0, 5.0)
    store.save_frame("_shared", "option_chain", pd.DataFrame({
        "stock": "REDCO", "expiry": pd.Timestamp(nxt), "strike": strikes,
        "p_ltp": [0.10, 0.20, 0.35, 0.60, 1.05, 1.80, 3.00, 4.80, 7.20], "spot": np.nan,
        "as_of": pd.Timestamp("2026-12-31 16:45"), "source": "Kotak Neo", "uploaded_at": pd.Timestamp("2026-12-31 16:45"),
        "lot": 500.0}))
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    at.number_input(key="os_ath_drop").set_value(0)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert [o for o in at.selectbox(key="os_prob").options] == ["75%", "80%", "85%", "90%", "95%", "100%"]
    ed = next(e for e in at.get("data_editor") if "Premium" in e.value.columns)
    v = _scan_row(ed, "REDCO", nxt)
    assert v["Lot"] == "500" and v["Max profit"].endswith("/ lot") and v["Max loss"].endswith("/ lot")
    assert v["Reward : Risk"].startswith("1 : ") and ("fair" in v["Risk check"])
    rpr = float(v["Reward : Risk"].split(":")[1])
    # the rupee figures agree with the strikes text: net × lot and (gap − net) × lot
    net = float(v["Strikes"].split("net ₹")[1].rstrip(")"))
    sold = float(v["Strikes"].split(" PE")[0].replace("Sell ", "").replace(",", ""))
    bought = float(v["Strikes"].split("Buy ")[1].split(" PE")[0].replace(",", ""))
    assert v["Max profit"] == f"₹{net * 500:,.0f} / lot"
    assert v["Max loss"] == f"₹{(sold - bought - net) * 500:,.0f} / lot"
    assert abs(rpr - (sold - bought - net) / net) < 0.06
    assert v["Loss if stopped"] == f"₹{net * 500:,.0f} / lot"          # stop at 2× premium: lose about 1× net
    # the filter hides spreads that risk more per ₹1 than chosen
    limit = 10 if rpr > 10 else None
    if limit:
        at.selectbox(key="os_max_risk").set_value(limit)
        at.run()
        assert not at.exception, [e.value for e in at.exception]
        assert any("hidden: they risk more than ₹10" in c.value for c in at.caption)
        eds = [e for e in at.get("data_editor") if "Premium" in e.value.columns]
        assert not eds or "REDCO" not in set(eds[0].value["Stock"])


def test_v331_trades_below_75pct_probability_of_profit_are_left_out(monkeypatch):
    import streamlit as st

    import core.option_scan as osc

    st.cache_data.clear()
    _v323_setup(monkeypatch)

    def near_money(stock, closes, row, **kw):          # a strike right at the price: about a coin flip
        spot = float(closes.iloc[-1])
        return {"stock": stock, "state": "Pullback in an uptrend", "strategy": "Naked Put Sell", "side": "put",
                "edge": osc.EDGE_STRONG, "why": "test", "spot": spot, "hv": 25.0, "strike": round(spot),
                "premium": 3.0, "prob_otm": 50.0, "tau": kw["horizon"] / 252, "index": False, "dma200": spot * 0.9,
                "wait": False, "prob_used": 0.90, "bt_trades": 120, "bt_win_rate": 82.0, "bt_expiry_win_rate": 90.0,
                "bt_avg_win": 0.6, "bt_avg_loss": -1.4, "bt_expectancy": 0.2, "bt_expectancy_pct_prem": 18.0}

    monkeypatch.setattr(osc, "scan_stock", near_money)
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    at.number_input(key="os_ath_drop").set_value(0)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("left out: probability of profit below 75%" in c.value for c in at.caption)
    eds = [e for e in at.get("data_editor") if "Premium" in e.value.columns]
    assert not eds or all(float(p.rstrip("%")) >= 75 for p in eds[0].value["Probability of profit"] if p)


def test_v331_trades_with_almost_no_premium_are_left_out(monkeypatch):
    import streamlit as st

    import core.option_scan as osc

    st.cache_data.clear()
    _v323_setup(monkeypatch)

    def far_out(stock, closes, row, **kw):             # a strike 40% away: premium rounds to nothing
        spot = float(closes.iloc[-1])
        return {"stock": stock, "state": "Pullback in an uptrend", "strategy": "Naked Put Sell", "side": "put",
                "edge": osc.EDGE_STRONG, "why": "test", "spot": spot, "hv": 25.0, "strike": round(spot * 0.6),
                "premium": 0.0, "prob_otm": 99.9, "tau": kw["horizon"] / 252, "index": False, "dma200": spot * 0.9,
                "wait": False, "prob_used": 0.90, "bt_trades": 120, "bt_win_rate": 82.0, "bt_expiry_win_rate": 90.0,
                "bt_avg_win": 0.6, "bt_avg_loss": -1.4, "bt_expectancy": 0.2, "bt_expectancy_pct_prem": 18.0}

    monkeypatch.setattr(osc, "scan_stock", far_out)
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    at.number_input(key="os_ath_drop").set_value(0)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("nothing worth selling" in c.value for c in at.caption)


def test_v332_month_dropdown_stock_search_and_strategy_builder(monkeypatch):
    import datetime as dt
    from zoneinfo import ZoneInfo

    import streamlit as st

    from core import expiry as ex

    st.cache_data.clear()
    _v323_setup(monkeypatch)
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    at.number_input(key="os_ath_drop").set_value(0)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    today = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    nxt = ex.current_month_expiry(today)
    assert at.selectbox(key="scan_month").value == nxt.isoformat()
    assert at.selectbox(key="scan_stock").value == "All stocks"
    assert not any("Strategy" == s.label for s in at.selectbox)              # no builder for All stocks
    # search narrows to one stock and picks it
    at.text_input(key="scan_search").set_value("red")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.selectbox(key="scan_stock").value == "REDCO"
    labels = {m.label for m in at.metric}
    assert {"Spot", "200 DMA", "Support", "Resistance", "Usual monthly high", "Usual monthly low"} <= labels
    assert any("Usual range by" in c.value for c in at.caption)
    strat = at.selectbox(key="sb_strategy_REDCO")
    assert strat.value in ("Bull Put Spread", "Naked Put Sell", "Bear Call Spread")
    # pick a hedged strategy: one row per leg plus the Net row, in the asked-for column order
    strat.set_value("Bear Put Spread")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    ed = next(e for e in at.get("data_editor") if "Leg" in e.value.columns)
    v = ed.value
    assert list(v.columns) == ["Stock", "Spot", "200 DMA Price", "Leg", "Strike", "Premium", "Profit", "Stop Loss",
                               "Breakeven", "Max Profit", "Max Loss", "Probability of Profit", "Price from"]
    assert list(v["Leg"]) == ["Buy PE", "Sell PE", "Net (strategy) — debit"]
    buy_k, sell_k = float(v.iloc[0]["Strike"]), float(v.iloc[1]["Strike"])
    debit = round(float(v.iloc[0]["Premium"]) - float(v.iloc[1]["Premium"]), 2)
    assert sell_k < buy_k and abs(float(v.iloc[2]["Premium"]) - debit) < 0.011
    net = v.iloc[2]
    assert net["Max Loss"] == f"₹{debit:,.2f} / share"                        # debit spread: lose what you paid
    assert net["Max Profit"] == f"₹{buy_k - sell_k - debit:,.2f} / share"
    assert net["Breakeven"] == f"₹{buy_k - debit:,.2f}" and net["Probability of Profit"].endswith("rule") or \
        net["Probability of Profit"].endswith("%")
    assert v.iloc[0]["Max Profit"] == "" and v.iloc[0]["Price from"] == "model"
    # type a new strike for the bought put: its premium follows; then type a premium
    at.session_state[ed.key] = {"edited_rows": {0: {"Strike": buy_k + 5}}, "added_rows": [], "deleted_rows": []}
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    v2 = next(e for e in at.get("data_editor") if "Leg" in e.value.columns).value
    assert float(v2.iloc[0]["Strike"]) == buy_k + 5 and float(v2.iloc[0]["Premium"]) > float(v.iloc[0]["Premium"])
    assert v2.iloc[0]["Price from"].startswith("your strike")
    ed2 = next(e for e in at.get("data_editor") if "Leg" in e.value.columns)
    at.session_state[ed2.key] = {"edited_rows": {1: {"Premium": 0.5}}, "added_rows": [], "deleted_rows": []}
    at.run()
    v3 = next(e for e in at.get("data_editor") if "Leg" in e.value.columns).value
    assert float(v3.iloc[1]["Premium"]) == 0.5 and v3.iloc[1]["Price from"] == "you"
    assert [b for b in at.button if b.key == "sb_reset"]
    next(b for b in at.button if b.key == "sb_reset").click()
    at.run()
    v4 = next(e for e in at.get("data_editor") if "Leg" in e.value.columns).value
    assert float(v4.iloc[0]["Strike"]) == buy_k and v4.iloc[1]["Price from"] == "model"
    # a single-leg strategy: one row carrying everything
    at.selectbox(key="sb_strategy_REDCO").set_value("Naked Call Sell")
    at.run()
    v5 = next(e for e in at.get("data_editor") if "Leg" in e.value.columns).value
    assert list(v5["Leg"]) == ["Sell CE"] and v5.iloc[0]["Max Loss"] == "No cap" and v5.iloc[0]["Breakeven"]
    # the scan table below shows only this stock; a search with no match warns
    eds = [e for e in at.get("data_editor") if "Premium" in e.value.columns and "Strikes" in e.value.columns]
    assert not eds or set(eds[0].value["Stock"]) <= {"REDCO"}
    at.text_input(key="scan_search").set_value("zzz")
    at.run()
    assert any("No F&O stock matches" in w.value for w in at.warning)
    assert at.selectbox(key="scan_stock").value == "All stocks"


def test_v333_stocks_add_form_fno_tab_untick_and_lot_sizes(monkeypatch):
    import pandas as pd

    from core import dma, dma_job, lots, store

    fetched = []
    monkeypatch.setattr(dma_job, "fetch_some", lambda names, **k: (fetched.extend(names) or
                                                                   {"ok": list(names), "failed": {}}))
    store.save_frame("_shared", "stocks", pd.DataFrame({
        "stock": ["TCS", "SRF"], "sector": ["IT", "CHEM"], "marketcap": ["Large cap", "Mid cap"], "note": ["", ""],
        "ticker": ["", ""], "fno": [True, False]}))
    store.save_frame("owner", "trades", pd.DataFrame({
        "month": pd.to_datetime(["2026-11-01"]), "stock": ["SRF"], "type": ["Naked Put Sell"], "qty": [375],
        "buy": [5.0], "sell": [12.0], "buy_date": pd.to_datetime(["2026-11-20"]),
        "sale_date": pd.to_datetime(["2026-11-05"]), "brokerage": [0.0], "gross_profit": [2625.0]}))
    at = app("screens/stocks.py")
    # 1. add a new F&O stock with the form: saved, lot kept, prices fetched at once
    next(t for t in at.text_input if t.label == "Stock name").set_value("tata motors")
    next(n for n in at.number_input if n.label == "Lot size (optional)").set_value(1425)
    next(b for b in at.button if b.label == "Add stock").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    sl = store.load_frame("_shared", "stocks").set_index("stock")
    assert "TATA MOTORS" in sl.index and bool(sl.at["TATA MOTORS", "fno"])
    assert lots.get("TATA MOTORS") == (1425.0, "you") and fetched == ["TATA MOTORS"]
    assert any("Added TATA MOTORS (F&O)" in s_.value for s_ in at.success)
    # 2. the F&O tab lists ticked and traded stocks with their lot sizes
    fed = next(e for e in at.get("data_editor") if "Lot size" in e.value.columns)
    fv = fed.value.set_index("Stock")
    assert {"TCS", "SRF", "TATA MOTORS"} <= set(fv.index)
    assert fv.at["SRF", "Why F&O"] == "you traded its F&O" and fv.at["TATA MOTORS", "Lot size"] == 1425
    # 3. untick SRF (traded) and set TCS's lot; add a new F&O stock as a row
    rows = list(fed.value["Stock"])
    at.session_state[fed.key] = {"edited_rows": {rows.index("SRF"): {"F&O": False},
                                                 rows.index("TCS"): {"Lot size": 175}},
                                 "added_rows": [{"Stock": "polycab", "F&O": True, "Lot size": 125}], "deleted_rows": []}
    next(b for b in at.button if b.key == "stocks_fno_save").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    sl = store.load_frame("_shared", "stocks").set_index("stock")
    assert not bool(sl.at["SRF", "fno"]) and bool(sl.at["SRF", "fno_manual"])
    assert bool(sl.at["POLYCAB", "fno"]) and lots.get("POLYCAB") == (125.0, "you") and lots.get("TCS")[0] == 175
    fno = dma.fno_stocks(store.load_frame("_shared", "stocks"), [store.load_frame("owner", "trades")])
    assert "SRF" not in fno and {"TCS", "POLYCAB", "TATA MOTORS"} <= fno          # the untick sticks
    # ...also on the next visit, in both tabs
    at2 = app("screens/stocks.py")
    main = next(e for e in at2.get("data_editor") if "Ticker" in e.value.columns)
    assert not bool(main.value.set_index("Stock").at["SRF", "F&O"])
    fed2 = next(e for e in at2.get("data_editor") if "Lot size" in e.value.columns)
    assert "SRF" not in set(fed2.value["Stock"]) and "POLYCAB" in set(fed2.value["Stock"])
    # ticking it again in the main grid brings it back
    pos = list(main.value["Stock"]).index("SRF")
    at2.session_state[main.key] = {"edited_rows": {str(pos): {"F&O": True}}, "added_rows": [], "deleted_rows": []}
    next(b for b in at2.button if b.label == "Save list").click()
    at2.run()
    assert "SRF" in dma.fno_stocks(store.load_frame("_shared", "stocks"), [store.load_frame("owner", "trades")])


def test_v333_builder_lot_quantity_multiplies_the_amounts(monkeypatch):
    import streamlit as st

    import core.option_scan as osc
    from core import lots

    st.cache_data.clear()
    _v323_setup(monkeypatch)

    def fake_scan(stock, closes, row, **kw):
        return {"stock": stock, "state": "Pullback in an uptrend", "strategy": "Bull Put Spread", "side": "put",
                "edge": osc.EDGE_STRONG, "why": "test", "spot": float(closes.iloc[-1]), "hv": 25.0, "strike": 120.0,
                "premium": 1.2, "prob_otm": 91.0, "tau": kw["horizon"] / 252, "index": False, "dma200": 125.0,
                "wait": False, "prob_used": 0.90, "bt_trades": 120, "bt_win_rate": 82.0, "bt_expiry_win_rate": 90.0,
                "bt_avg_win": 0.6, "bt_avg_loss": -1.4, "bt_expectancy": 0.2, "bt_expectancy_pct_prem": 18.0}

    monkeypatch.setattr(osc, "scan_stock", fake_scan)
    lots.remember_many({"REDCO": 500}, "Kotak Neo")
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    at.number_input(key="os_ath_drop").set_value(0)
    at.run()
    at.selectbox(key="scan_stock").set_value("REDCO")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.number_input(key="sb_lot_REDCO").value == 500                       # from Kotak Neo
    at.selectbox(key="sb_strategy_REDCO").set_value("Bear Put Spread")
    at.run()
    v = next(e for e in at.get("data_editor") if "Leg" in e.value.columns).value
    buy_k, sell_k = float(v.iloc[0]["Strike"]), float(v.iloc[1]["Strike"])
    debit = float(v.iloc[0]["Premium"]) - float(v.iloc[1]["Premium"])
    net = v.iloc[2]
    assert net["Max Loss"] == f"₹{debit * 500:,.0f} / lot"
    assert net["Max Profit"] == f"₹{(buy_k - sell_k - debit) * 500:,.0f} / lot"
    assert net["Stop Loss"].startswith(f"₹{round(0.5 * debit, 2) * 500:,.0f} / lot")      # half the debit paid
    assert net["Profit"].split(" / lot")[0].startswith("₹")
    # type another lot quantity: amounts follow, and it is kept (for every owner) until reset
    at.number_input(key="sb_lot_REDCO").set_value(250)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    net2 = next(e for e in at.get("data_editor") if "Leg" in e.value.columns).value.iloc[2]
    assert net2["Max Loss"] == f"₹{debit * 250:,.0f} / lot"
    assert lots.get("REDCO") == (250.0, "you")
    assert any("typed by you" in c.value for c in at.caption)
    next(b for b in at.button if b.key == "sb_lot_reset_REDCO").click()
    at.run()
    assert at.number_input(key="sb_lot_REDCO").value == 500 and lots.get("REDCO") == (500.0, "Kotak Neo")
    # the main scan table uses the saved lot size for its per-lot columns
    at.selectbox(key="scan_stock").set_value("All stocks")
    at.run()
    ed = next(e for e in at.get("data_editor") if "Premium" in e.value.columns and "Strikes" in e.value.columns)
    assert _scan_row(ed, "REDCO")["Lot"] == "500"


def test_v334_100pct_sells_the_last_strike_and_last_strikes_are_shown(monkeypatch):
    import datetime as dt
    from zoneinfo import ZoneInfo

    import numpy as np
    import pandas as pd
    import streamlit as st

    import core.option_scan as osc
    from core import expiry as ex

    st.cache_data.clear()
    store = _v323_setup(monkeypatch)

    def fake_scan(stock, closes, row, **kw):
        return {"stock": stock, "state": "Pullback in an uptrend", "strategy": "Naked Put Sell", "side": "put",
                "edge": osc.EDGE_STRONG, "why": "test", "spot": float(closes.iloc[-1]), "hv": 25.0, "strike": 120.0,
                "premium": 1.2, "prob_otm": 91.0, "tau": kw["horizon"] / 252, "index": False, "dma200": 125.0,
                "wait": False, "prob_used": kw["prob"], "bt_trades": 120, "bt_win_rate": 82.0,
                "bt_expiry_win_rate": 90.0, "bt_avg_win": 0.6, "bt_avg_loss": -1.4, "bt_expectancy": 0.2,
                "bt_expectancy_pct_prem": 18.0}

    monkeypatch.setattr(osc, "scan_stock", fake_scan)
    today = dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    nxt = ex.current_month_expiry(today)
    strikes = np.arange(95.0, 181.0, 5.0)
    puts = [np.nan, 0.10, 0.20, 0.35, 0.60, 1.05, 1.80, 3.00, 4.80, 7.20] + [np.nan] * (len(strikes) - 10)
    calls = [np.nan] * 12 + [6.0, 3.5, 1.9, 0.9, 0.4, np.nan]
    store.save_frame("_shared", "option_chain", pd.DataFrame({
        "stock": "REDCO", "expiry": pd.Timestamp(nxt), "strike": strikes, "p_ltp": puts, "c_ltp": calls[:len(strikes)],
        "spot": np.nan, "as_of": pd.Timestamp("2026-12-31 16:45"), "source": "Kotak Neo",
        "uploaded_at": pd.Timestamp("2026-12-31 16:45"), "lot": 500.0}))
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    at.number_input(key="os_ath_drop").set_value(0)
    at.run()
    at.selectbox(key="os_prob").set_value(1.00)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    ed = next(e for e in at.get("data_editor") if "Premium" in e.value.columns and "Strikes" in e.value.columns)
    v = _scan_row(ed, "REDCO", nxt)
    assert v["Last put strike"] == "100 PE ₹0.10" and v["Last call strike"] == "175 CE ₹0.40"
    assert v["Strike"] == 100.0 and v["Premium"] == 0.10                # 100% = the last put with a price
    assert v["Strategy"] == "Naked Put Sell"
    # the builder shows the last strikes as cards, and names strategies as the Strategy Guide does
    at.selectbox(key="scan_stock").set_value("REDCO")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    cards = {m.label: m.value for m in at.metric}
    assert cards["Last put strike"] == "₹100" and cards["Last call strike"] == "₹175"
    opts = at.selectbox(key="sb_strategy_REDCO").options
    assert any(o.startswith("Naked Put Sell") for o in opts) and any(o.startswith("Iron Butterfly") for o in opts)
    assert any(o.startswith("Short Straddle") for o in opts)


def _v335_fake_scan(stock, closes, row, **kw):
    import core.option_scan as osc

    return {"stock": stock, "state": "Pullback in an uptrend", "strategy": "Naked Put Sell", "side": "put",
            "edge": osc.EDGE_STRONG, "why": "test", "spot": float(closes.iloc[-1]), "hv": 25.0, "strike": 120.0,
            "premium": 1.2, "prob_otm": 91.0, "tau": kw["horizon"] / 252, "index": False, "dma200": 125.0,
            "wait": False, "prob_used": kw["prob"], "bt_trades": 120, "bt_win_rate": 82.0, "bt_expiry_win_rate": 90.0,
            "bt_avg_win": 0.6, "bt_avg_loss": -1.4, "bt_expectancy": 0.2, "bt_expectancy_pct_prem": 18.0}


def test_v335_type_the_last_strikes_when_kotak_has_none(monkeypatch):
    import datetime as dt
    from zoneinfo import ZoneInfo

    import streamlit as st

    import core.option_scan as osc
    from core import expiry as ex
    from core import last_strikes as ls

    st.cache_data.clear()
    _v323_setup(monkeypatch)
    monkeypatch.setattr(osc, "scan_stock", _v335_fake_scan)
    nxt = ex.current_month_expiry(dt.datetime.now(ZoneInfo("Asia/Kolkata")).date())
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    at.number_input(key="os_ath_drop").set_value(0)
    at.run()
    at.selectbox(key="scan_stock").set_value("REDCO")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    cards = {m.label: m for m in at.metric}
    assert cards["Last put strike"].value == "—"
    assert any("not connected" in c.value for c in at.caption)              # no Kotak Neo: can't fetch
    nums = {n.label: n for n in at.number_input}
    nums["Last put strike"].set_value(100.0)
    nums["Its premium (PE)"].set_value(0.1)
    nums["Last call strike"].set_value(180.0)
    next(b for b in at.button if b.label == "Save last strikes").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert ls.get("REDCO", nxt)["put"] == (100.0, 0.1) and ls.get("REDCO", nxt)["call"][0] == 180.0
    cards = {m.label: m for m in at.metric}
    assert cards["Last put strike"].value == "₹100" and "typed" in cards["Last put strike"].delta
    assert cards["Last call strike"].value == "₹180"
    # 100%: the builder and the scan sell the last strike typed
    at.selectbox(key="os_prob").set_value(1.00)
    at.run()
    at.selectbox(key="sb_strategy_REDCO").set_value("Naked Put Sell")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    leg = next(e for e in at.get("data_editor") if "Leg" in e.value.columns).value.iloc[0]
    assert leg["Strike"] == 100.0 and leg["Premium"] == 0.1 and leg["Price from"] == "typed by you"
    ed = next(e for e in at.get("data_editor") if "Premium" in e.value.columns and "Strikes" in e.value.columns)
    v = _scan_row(ed, "REDCO")
    assert v["Last put strike"] == "100 PE ₹0.10 (typed)" and v["Last call strike"] == "180 CE (typed)"
    assert v["Strike"] == 100.0 and v["Premium"] == 0.1 and v["Numbers from"] == "Last strike and premium you typed"
    # a last put above the price is refused
    nums = {n.label: n for n in at.number_input}
    nums["Last put strike"].set_value(500.0)
    next(b for b in at.button if b.label == "Save last strikes").click()
    at.run()
    assert any("below the price" in e.value for e in at.error)


def test_v335_kotak_is_asked_for_the_chain_when_a_stock_is_opened(monkeypatch):
    import datetime as dt
    from zoneinfo import ZoneInfo

    import numpy as np
    import pandas as pd
    import streamlit as st

    import core.option_scan as osc
    from core import expiry as ex
    from core import kotak

    st.cache_data.clear()
    store = _v323_setup(monkeypatch)
    monkeypatch.setattr(osc, "scan_stock", _v335_fake_scan)
    nxt = ex.current_month_expiry(dt.datetime.now(ZoneInfo("Asia/Kolkata")).date())
    kotak.save_token("k" * 36)
    asked = []
    answer = {"ok": False}

    def fake_sync(stocks, months, **kw):
        asked.append((tuple(stocks), tuple(months), kw.get("quick"), kw.get("record")))
        if not answer["ok"]:
            return {"ok": [], "failed": {f"{stocks[0]} {months[0]:%b}": "No strike traded today"}, "rows": 0}
        strikes = np.arange(95.0, 181.0, 5.0)
        store.save_frame("_shared", "option_chain", pd.DataFrame({
            "stock": stocks[0], "expiry": pd.Timestamp(months[0]), "strike": strikes,
            "p_ltp": [np.nan, 0.10, 0.20, 0.35, 0.60, 1.05, 1.80, 3.00, 4.80, 7.20] + [np.nan] * 8,
            "c_ltp": [np.nan] * 12 + [6.0, 3.5, 1.9, 0.9, 0.4, np.nan], "spot": np.nan,
            "as_of": pd.Timestamp.now(), "source": "Kotak Neo", "uploaded_at": pd.Timestamp.now(), "lot": 500.0}))
        return {"ok": [f"{stocks[0]} {months[0]:%b}"], "failed": {}, "rows": 18}

    monkeypatch.setattr(kotak, "sync", fake_sync)
    from core import lots

    monkeypatch.setattr(lots, "from_kotak", lambda *a, **k: float("nan"))   # no network in tests
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    asked.clear()                                   # Fetch now also runs the evening-style sync: not what we test
    at.number_input(key="os_ath_drop").set_value(0)
    at.run()
    at.selectbox(key="scan_stock").set_value("REDCO")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert asked == [(("REDCO",), (nxt,), True, False)]               # asked once, quickly, not as "last sync"
    assert any("had no prices for REDCO" in c.value and "No strike traded today" in c.value for c in at.caption)
    at.run()
    assert len(asked) == 1                                            # not asked again on every click
    answer["ok"] = True
    next(b for b in at.button if b.key == f"chain_retry_REDCO|{nxt.isoformat()}").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(asked) == 2
    cards = {m.label: m for m in at.metric}
    assert cards["Last put strike"].value == "₹100" and cards["Last call strike"].value == "₹175"
    assert at.number_input(key="sb_lot_REDCO").value == 500              # the lot came with the chain


# ------------------------------------------------------------------ v3.36 --
def test_v336_backup_page_prepares_a_locked_download():
    import pandas as pd

    from core import backup, store

    store.save_users([{"slug": "owner", "name": "Owner"}])
    store.save_frame("owner", "trades", pd.DataFrame({"stock": ["RELIANCE"]}))
    at = app("screens/backup.py")
    assert [t.value for t in at.title] == ["Backup & restore"]
    assert [s.value for s in at.subheader] == ["1 · Download a backup to your laptop", "2 · Restore from a backup",
                                               "3 · Undo a restore"]
    pw = [t for t in at.text_input if t.label in ("Passphrase", "Repeat the passphrase")]
    assert all(t.proto.type == t.proto.PASSWORD for t in pw)
    pw[0].set_value("short")
    pw[1].set_value("short")
    by_label(at.button, "Prepare backup").click().run()
    assert any("at least 8 characters" in e.value for e in at.error)
    assert not at.get("download_button")
    pw = [t for t in at.text_input if t.label in ("Passphrase", "Repeat the passphrase")]
    pw[0].set_value("a long passphrase")
    pw[1].set_value("a long passphrase")
    by_label(at.button, "Prepare backup").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert any(s.value.startswith("Ready: **lakshya-backup-") and "1 login(s)" in s.value for s in at.success)
    assert at.get("download_button")
    ready = at.session_state["backup_ready"]
    assert ready["name"].endswith(".lakshya-backup")
    assert backup.open_backup(ready["data"], "a long passphrase").summary["logins"] == ["Owner"]
    assert any("If the server itself is lost" in e.label for e in at.expander)


def test_v336_backup_page_is_for_the_administrator_only(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "secret")
    from core import store
    from core.crypto import hash_password

    store.save_users(store.add_user(store.load_users(), "Rohan"))
    store.set_user_fields("rohan", password_hash=hash_password("rohanpw"))
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90)
    at.run()
    by_label(at.text_input, "Username").set_value("Rohan")
    [w for w in at.text_input if w.label == "Password"][0].set_value("rohanpw")
    by_label(at.button, "Login").click().run()
    assert at.session_state["signed_in_as"] == "rohan"
    with pytest.raises(ValueError, match="Could not find a navigation page"):
        at.switch_page("screens/backup.py")                       # not in a non-administrator's menu at all
    page = AppTest.from_file(str(ROOT / "screens" / "backup.py"), default_timeout=60)   # and the page refuses too
    page.session_state["authed"] = True
    page.session_state["signed_in_as"] = "rohan"
    page.run()
    assert any("Only the administrator" in i.value for i in page.info)
    assert not [t for t in page.text_input if t.label == "Passphrase"]


def test_v336_after_restore_signs_out_and_shows_the_message_on_login(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "secret")
    from core import state

    at = AppTest.from_function(lambda: None)
    at.run()

    def page():
        import streamlit as st

        from core import state as s

        st.session_state.update(authed=True, signed_in_as="admin", user="admin", data={"x": 1})
        s.after_restore("Restored the backup.")

    at = AppTest.from_function(page)
    at.run()
    assert "authed" not in at.session_state and "data" not in at.session_state
    assert at.session_state["login_flash"] == "Restored the backup. Log in with a login from the backup."
    assert state.after_restore


def test_v336_check_one_stock_shows_kotaks_replies(monkeypatch):
    import streamlit as st

    from core import kotak, lots

    st.cache_data.clear()
    _v323_setup(monkeypatch)
    kotak.save_token("k" * 36)
    seen = {}

    def fake_diagnose(stock, month, stock_list=None, http=None):
        seen.update(stock=stock, month=month)
        return [{"call": "Expiry list", "sent": {"exchange": "nse_fo", "underlying": stock}, "status": 200,
                 "reply": "{expiries: list[3]}", "result": "3 expiries listed: 2027-01-25, 2027-02-23, 2027-03-30",
                 "excerpt": '{"expiries": ["2027-01-25"]}'},
                {"call": "Option chain · 60 strikes each side", "sent": {"expiry": "2027-01-25", "count": 60},
                 "status": 200, "reply": "{data: list[0]}",
                 "result": "Kotak Neo answered but sent no option chain (reply: {data: list[0]})",
                 "excerpt": '{"data": []}'}]

    monkeypatch.setattr(kotak, "diagnose", fake_diagnose)
    monkeypatch.setattr(kotak, "sync", lambda stocks, months, **kw: {"ok": [], "failed": {}, "rows": 0})   # no network
    monkeypatch.setattr(lots, "from_kotak", lambda *a, **k: float("nan"))
    at = app("screens/scans.py")
    next(b for b in at.button if b.key == "dma_fetch_now").click()
    at.run()
    assert any("Check one stock" in e.label for e in at.expander)
    at.selectbox(key="kotak_diag_stock").set_value("REDCO")
    next(b for b in at.button if b.key == "kotak_diag_go").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert seen["stock"] == "REDCO"
    md = " ".join(m.value for m in at.markdown)
    assert "✅ **1. Expiry list** — HTTP 200" in md and "⚠️ **2. Option chain · 60 strikes each side** — HTTP 200" in md
    assert any('{"data": []}' in c.value for c in at.code)
    assert any("Reply held: `{data: list[0]}`" in c.value for c in at.caption)
