# Lakshya

Trading and long-term-investment dashboards for up to any number of portfolio
owners, built from Excel uploads or simple entry forms. Python + Streamlit.

**Screens**

| Screen | What it does |
|---|---|
| Home | Status card per owner, owner names, how the numbers are calculated |
| Trading Book | Trades by upload or an adaptive *Add trade* form (pick the Type first; Brokerages needs only date, description, amount; strike mandatory for option strategies); strategy guide; **editable saved-trades grid** (fill Sell/Sale date to square off; P&L, gross profit and ROI recalculate on Save); monthly capital |
| Benchmarks | Monthly % returns of indices/ETFs (Nifty, Nifty BEES, Bank Nifty, NIFTY IT, NASDAQ, DJI, MAFANG, Gold BEES, Silver BEES), shared by all owners; grid or upload; ships with Apr-2022 → Oct-2026 built in |
| Investment Book | Holdings by upload (full template MONTH/SECTORS/STOCK/QTY/BUY/COST, **or a simple lot list with just Buy Date, STOCK, QTY, Buy, Cost — missing sectors are auto-filled from Stocks Management, anything unmapped lands in OTHER with a warning**) or an *Add entry* form: month, sector, stock, qty, buy, gift; *Record a sale* (month, stock, qty up to what is held, sell price, charges); uploads may carry a SIDE column (BUY/SELL); **editable entries grid** with an *All entries / Remaining holdings (after sales)* toggle — the Remaining view is also editable: corrections write back to the original lot, leaving sold portions and past profit untouched; **SIP plans** auto-post one BUY row per month per active plan (fund, amount, day, start month; Cost = amount, sector default MUTUAL FUND, Qty blank), catching up months missed while the app was closed |
| Dashboard Reports → Trading | Year basis toggle (calendar Jan–Dec or financial Apr–Mar) and Year filter; KPIs incl. CAGR; Yearly performance (chart, then table); *My returns vs benchmarks* (default: Gold BEES, Silver BEES, Nifty, Bank Nifty, NIFTY IT, NASDAQ, DJI): total-return table + one bar of Grand Totals, then CAGR table + one bar of Overall CAGR; Monthly performance with its own *Months to show* selector (charts open, table collapsed); Capital and charges (chart open, tables collapsed); breakdown; trade log; Excel download. Charts sit above tables throughout. |
| Dashboard Reports → Investments | Reconciliation line (purchase/sale rows and value on file); Year / sector / month filters; asset-class overview (Equity, ETF, Equity MF, Debt, Liquid Fund); *Profit booked on sales* (matched cost — LIFO by default, FIFO selectable in the Investment Book — profit, ROI, years held, CAGR, per sale and overall); a sub-tab per class with remaining holdings by stock, % Investment, sector allocation, gifts; Excel download |

A **Portfolio owner** selector in the sidebar switches between owners. Each
owner's data is saved in a SQL database on the server (SQLite file
`data/lakshya.db` by default), so it survives refreshes and restarts and two
owners can save at the same moment safely.

## How the numbers work

| Figure | Source |
|---|---|
| Net Profit | Sum of each trade's `Gross Profit` for the month (P&L minus brokerage and charges). Derived from Qty × (Sell − Buy) − charges if the file lacks it. |
| Average of Capital | Entered per month on the Trading Book screen (or the per-month mean of a `Capital` column). Grand Total = average of months. |
| Brokerage | Sum of `Brokerage & Other Charges` per month. Grand Total = sum. |
| Charge entries | Rows whose Strike Price reads BROKERAGE / …CHARGES (or with Buy = Sell = P/L = 0 and charges > 0) become Type = **Brokerages** with the strike cleared (the label is kept in `strike_label`). They count in Net Profit and Brokerage but not in trade counts or win rate. Rows labelled FUTURE / EQUITY / MF with real prices remain trades. |
| Types | The Type column is matched case-insensitively to the strategy catalogue in `core/strategies.py` (Naked Put Sell, Iron Condor, FUTURE Long, Long Build Up, Brokerages …), each with a definition and Bull/Bear/Neutral bias shown in the form, the Strategy guide and the breakdown by Type. Strike Price is mandatory in the form for option strategies and not applicable to Brokerages, Equity, Debt, Futures and OI types. |
| Win rate | Trades with positive gross profit ÷ trades, excluding charge entries. |
| Monthly ROI | Net Profit ÷ Average of Capital × 100. The monthly Grand Total and the comparison's `Z ROI%` = sum of monthly ROI. |
| CAGR (trading) | Monthly ROIs compounded and annualised: (∏(1 + ROI))^(12 ÷ months) − 1, over months with capital. Shown under Avg monthly ROI and, per period and overall, in the benchmark comparison (benchmarks compounded over the same months). |
| SIP plans | Managed on Investment Book. Due instalments post automatically when the Investment Book or Investments dashboard opens; `last_applied` on each plan makes posting idempotent. Posted rows carry the marker `SIP`. |
| Sales (long-term) | SELL rows are matched to BUY rows of the same stock — **LIFO (latest lots first) by default; switch to FIFO** with the Profit booking method control in the Investment Book. Profit = net sale value − cost of matched lots; ROI = profit ÷ cost; years held = cost-weighted months ÷ 12 (minimum one month); CAGR = (sale value ÷ cost)^(1 ÷ years) − 1. Holdings everywhere are what remains after sales. |
| Yearly ROI | Period's Net Profit ÷ Investments × 100, where Investments = average of that period's monthly capital; period = calendar year or financial year (Apr–Mar, labelled e.g. FY 2024-25). Grand Total averages Investments and ROI across periods. |
| Benchmarks | Monthly % returns kept on the Benchmarks screen. In the comparison, `Z ROI%` and each benchmark are the SUM of monthly values per calendar or financial year, summed over the same months the owner has ROI. Grand Total = sum of listed periods. |
| % Investment | Stock cost ÷ total cost of the holdings currently shown × 100 (inside a class tab, the class total). |
| Asset class | From the SECTORS label, then the stock name, checked in order: LIQUID/OVERNIGHT/MONEY MARKET/ULTRA SHORT/ARBITRAGE → Liquid Fund; DEBT/BOND/SGB/GILT/FD/NCD → Debt; ETF/BEES → ETF; MF/MUTUAL/FUND → Equity MF; otherwise Equity. Adjust per owner under *Asset class rules* on the Investments tab. |

Rows whose period is not a calendar month (e.g. `YEAR 2026`) are shown under
"Excluded rows" and left out of monthly totals. Formatted-but-empty Excel rows,
`#NUM!` / `#DIV/0!` cells, text months like `Jul-23` and Indian-formatted numbers
like `1,08,959` are all handled.

## What's new in 3.0

- **Personal passwords**: each login has its own password. `APP_PASSWORD` is now the
  *invite code* for creating a login and the administrator's master password.
  Users from the shared-password era log in once with the old shared password,
  which then becomes their personal one. **Forgot password?** The administrator
  resets it in *User management*.
- **Administrator**: the login `ModiMitul` (slug `modimitul`). Only the
  administrator can switch portfolio owners, manage owners/users, and see the
  family dashboards; every other login sees only its own data.
- **User management** (menu): change your own password; the administrator can
  reset passwords, delete a user (with all their data), and tick **Family** on
  logins — family members' combined dashboards appear on the administrator's Home.
- **Stocks** (menu): one shared list of instruments with add / edit / delete /
  save; it feeds the Stock dropdown in the Trading Book's manual entry, and a
  newly typed name is added to the list automatically.
- **Encrypted at rest**: all books are stored in the database as encrypted
  blobs (Fernet/AES). The key lives in `LAKSHYA_SECRET_KEY` (optional) or in
  `<data dir>/.secret.key` (created automatically, mode 600). **Back up the key
  file together with the database** — without it the data is unreadable. Data
  from older versions is migrated (and the plaintext removed) on first read.
- **Second upload template**: Sharekhan-style intraday sheets (Buy Date, Stock,
  Qty, Buy, Sell, Profit/Loss, Brokerage and Other Charges, numeric month;
  no Type/Sale Date/Strike) import correctly: rows become Equity trades with
  same-day exits, the running Gross-Profit column is recomputed per row, and
  EQUITY charge rows count against net profit.

## Login and owners

Set `APP_PASSWORD` in the environment (the Lightsail setup script passes it into
the service) and the app shows one login screen with two tabs:

- **Login** — an existing username plus the shared password. An unknown
  username is refused with a pointer to the New user tab.
- **New user** — creates a new portfolio owner (no limit on users) with the
  same shared password and signs them in.

The sidebar shows who is logged in, lets you switch owner, has *Rename or add
owner* and *Make this the default owner* (the default owner is shown first when
nobody has logged in; also settable on Home), and a **Logout** button. There
are no per-user passwords: anyone with the shared password can view every
owner's data. If you need strict separation, ask for per-user passwords; it is
a small change.

Without `APP_PASSWORD` (for example when running locally) there is no login
screen and a single owner called "Owner" is used.

## Strategy Guide and open positions

- **Strategy Guide** is its own page in the menu (after Home): every trade
  Type with its definition and Bull/Bear/Neutral bias, searchable.
- **Trading Book → Open positions** lists trades with one leg still missing
  (e.g. sold, not yet bought back): they stay out of every dashboard figure
  until closed. Fill the missing price + date (0 with the expiry date for an
  option that expired worthless) and press **Close / save** — the row moves to
  Trades saved and starts counting in the Dashboard, which also notes how many
  open positions are excluded.
- **Investment Book → Open positions** lists everything still held (purchases
  minus matched sales) one row per stock; fill Sell qty / Sell price /
  charges / sale month and press **Record sales** to book sales in bulk —
  the SELL rows land in Entries saved and profit booked flows to the Dashboard.
- **Dashboard Reports → Trading** shows Avg yearly ROI (with avg yearly CAGR)
  beside Avg monthly ROI; **→ Investments** shows Profit booked at the bottom
  of the page, table above chart.

## Storage

All data lives in one SQL database. By default that is a SQLite file,
`data/lakshya.db` (set `LAKSHYA_DATA_DIR` to move the folder). Tables:
`owners`, `meta`, `trades`, `excluded`, `capital`, `benchmarks`, `portfolio`,
each keyed by owner. Writes are transactional; a save replaces that owner's
rows atomically.

**Backup:** use **Settings → Backup & restore** (administrator): it downloads one passphrase-locked file
with the database and its key, and restores it on this or a new server (see v3.36 below). The database alone
is useless without `data/.secret.key`. On the server, `bash deploy/backup-lakshya.sh` keeps dated copies in
`~/lakshya-backups`, and a Lightsail snapshot covers the whole disk — but both are lost with the server.

**MariaDB / MySQL instead of SQLite:** create an empty database, then set
`LAKSHYA_DB_URL=mysql+pymysql://user:password@host/lakshya` in the service
environment and `pip install pymysql`. Tables are created on first start. No
code change.

**Upgrading from the earlier CSV version:** on first start the app imports
`data/<owner>/*.csv` and `data/users.json` into the database automatically and
renames the old folders to `<owner>.imported`. Delete those once you have
checked the dashboards.

**Removing an owner:** `sqlite3 data/lakshya.db "DELETE FROM owners WHERE slug='name'"`
plus the same `DELETE FROM <table> WHERE owner='name'` for the data tables, or
ask for a Remove button if you need it often.

## Importing a workbook with one tab per year

Upload the whole workbook on Trading Book. Tabs that look like trade logs are
pre-selected; untick pivot or summary tabs. Then choose how to import:
**Replace only the months covered by the file** (default once data exists:
existing rows for the months present in the file are removed and the file's
rows added; other months are untouched, so a corrected 2024 tab replaces only
2024), **Add to existing** (keeps everything, skips exact duplicates), or
**Replace ALL** (deletes every trade for this owner first). Each row remembers its tab in
`source_sheet`. Investment Book works the same way for holdings.

Large workbooks: only the file bytes are kept in memory; tab detection reads
header rows, and import streams one tab at a time, dropping the tens of
thousands of formatted-but-empty rows that broker exports carry before any
table is built (calamine engine; openpyxl fallback). Peak memory for a 9-tab
export is a few MB, so the $5 (512 MB) VM copes. While the server is working
the page fades and a spinner shows; that is normal.

If the service ever dies on upload, check for an out-of-memory kill with
`sudo dmesg | grep -i "out of memory"` and `journalctl -u lakshya -n 50`; the
fix is the larger $7 plan (1 GB).

Monthly capital can be uploaded under *2. Monthly capital*: any sheet with a
Month (or "Row Labels") column and a Capital (or "Average of Capital") column;
Grand Total rows are ignored. A `Capital` column in the trade rows is also used.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

Opens at http://localhost:8501.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q
```

## What's new in v3.37

- **Kotak Neo option prices are now read correctly.** Kotak's real option-chain reply (seen with Check one
  stock) uses short field names — `inst` {optType, strkPrc, exp}, `quote` {ltp, c, pc, vol}, `oi` — where its
  documentation uses long ones, so v3.36 found all 75 strikes but read none ("0 strikes"). Both sets of names
  are read now.
- **The share price saved with a chain is Kotak's own** (`spot.ltp` in the same reply), instead of the one
  implied by option prices. Strikes of another expiry in a reply are ignored.
- **Check one stock only shows ✅ when it read strikes with today's prices**; otherwise ⚠️ with the reason
  ("none could be read — fields are …", or "none traded today"). It also shows the share price and the call
  and put nearest the money.
- Note: on weekends and holidays no strike trades, so a check then says "none traded today" — Lakshya never
  uses an old price as today's. The weekday 4:45 pm sync saves the day's prices, and those stay in use
  until the next sync.

## What's new in v3.36

- **Month to deploy defaults to the current month** (the nearest monthly expiry still live — after its
  expiry day, next month). The daily option-price sync and **Sync now** fetch all three listed monthly
  contracts: this month, next month and the one after.
- **Kotak Neo "sent no option chain" fixed and explained.** Kotak's expiry list was working but its
  option-chain replies didn't match the documented shape. Lakshya now:
  - finds the chain under `data`, inside a one-item `data` list, or at the top level of the reply;
  - sends the expiry back exactly as Kotak listed it;
  - when a reply has no chain, asks again at Kotak's default width (remembered if that works) and, for the
    nearest expiry, with no date;
  - says what the reply held (key names and sizes only, e.g. `{data: list[0]}`) in the "Why" column and
    the builder;
  - stops a run after 5 stocks in a row get no chain, so it doesn't make hundreds of useless calls;
  - never saves a chain whose strikes don't match the share price (e.g. strikes sent in paise).
- **🔍 Check one stock** (Scans → 🔄 Daily sync → Kotak Neo): shows Kotak's real replies for one stock and
  month, step by step: what was sent (never the token), the HTTP status, what the reply held, and a short
  excerpt. Nothing is saved. A screenshot is enough to pin down a remaining mismatch.
- **Backup & restore** (Settings, below User management; administrator only):
  - **Download a backup** of the whole environment to your laptop: every login, book, setting, the stock
    list, synced prices and the broker token, plus the encryption key. The file is locked with your
    passphrase (scrypt + AES-256-GCM); without the passphrase it can't be opened or recovered.
  - **Restore**: upload the file and its passphrase. Lakshya checks every part first (passphrase,
    checksums, SQLite integrity, the tables, that the key reads the data), shows what's inside, and
    restores only after you confirm. A copy of the current data is kept on the server first (newest 5).
  - **Undo** puts that copy back.
  - **Steps for a crashed server** are on the page: new Lightsail instance → usual setup → restore in the
    app or with `bash ~/lakshya/deploy/restore-lakshya.sh <file>` (has `--check` for a dry run).
  - Command line: `python -m core.backup make|check|restore <file>`.

## What's new in v3.35

- **Last strikes fetched on demand** — when you open a stock in Scans whose option chain for the chosen month
  is not loaded, Lakshya asks Kotak Neo (or Upstox) for that one stock's chain right away (one quick call,
  once per stock and month per visit) and saves it like the evening sync does, so the **Last put / call
  strike** (furthest strikes that traded today), premiums, lot size and everything after them come from the
  market. If it gets nothing, the reason is shown with a **🔄 Fetch from Kotak Neo again** button.
- **Type them yourself** when Kotak Neo has none (or is not connected): *✏️ Type the last strikes from your
  broker* — last put strike and last call strike, premiums optional. Saved for everyone, per stock and month
  (dropped when the month expires); NSE prices, when loaded, always win. They feed the cards, the *Last put /
  call strike* columns ("(typed)") and the **100%** choice in the scan and the builder.
- The lot quantity box fills itself as soon as a lot size becomes known (e.g. with the chain just fetched).

## What's new in v3.34

- **Last put and call strike** — the scan table has **Last put strike** and **Last call strike** columns (the
  lowest put / highest call strike with a price today in the loaded NSE prices, with its premium), and the
  strategy builder shows them as cards. "—" / "needs NSE prices" when the month is not synced.
- **100%** in *Chance of expiring worthless*: sells the last strike that has a price today (the furthest out).
  No strike is truly certain — without NSE prices the model uses 99.9%, and the premium there is tiny. The
  minimum premium is now one NSE tick (₹0.05).
- **Strategy names as in the Strategy Guide** everywhere in Scans: Naked Put Sell, Naked Call Sell, Bull Put
  Spread, Bear Call Spread, Bear Put Spread, Bull Call Spread, Iron Condor, Short Strangle, Covered Call.
  Qualifiers go in brackets: "Bull Put Spread (at support)", "Bear Call Spread (at resistance)",
  "Naked Put Sell (far OTM)"; large caps: "Naked Put Sell or Bull Put Spread".
- The builder adds two Strategy Guide strategies: **Iron Butterfly** and **Short Straddle** (sold at the money,
  the same strike for put and call).

## What's new in v3.33

- **Stocks Management**
  - **➕ Add a stock (or change one)** form: name, NSE ticker (optional), sector, marketcap, **F&O**, **lot size**,
    note. A new stock's prices and 200 DMA are fetched straight away, so it shows up in Scans without
    waiting for the evening run (up to 10 at a time; the rest come in the evening).
  - New tab **F&O stocks & lot sizes**: every stock the option scans work on, with its lot size and where it
    came from. Untick **F&O** (or delete the row) to take a stock out, add a row for a new F&O stock, type a
    lot size to set it by hand (clear it to go back to Kotak Neo's) — then **Save F&O list**. **Fetch lot sizes
    from Kotak Neo** fills them all (lot sizes you typed are kept).
  - **Unticking F&O now sticks** — before, a stock you had traded options on was ticked again automatically.
    Ticking it again brings it back. (Saved as `fno_manual` in the stock list.)
- **Strategy builder — Lot quantity**: an editable box next to the strategy, filled from Kotak Neo by default
  (the synced NSE prices carry the lot size; otherwise one quick call to Kotak Neo, saved for next time).
  **Profit, Stop Loss, Max Profit and Max Loss** are premium × lot quantity (premiums stay per share, as your
  broker shows them). A quantity you type is kept for everyone until **↺ Use Kotak Neo's lot**.
- The evening Kotak Neo / Upstox sync saves each stock's lot size; the main scan table's per-lot columns use
  the saved lot size when the month's prices are not synced.

## What's new in v3.32

- **Month to deploy** — one dropdown at the top of the option-selling scan picks the expiry month (next month
  by default). The Month column is gone: every table and strike on the Scans page follows the month chosen
  (the valuation and 200 DMA tables show one **Strikes** column for it). The evening sync still fetches next
  month and the month after, plus the month chosen.
- **Find a stock** — an optional search box (type part of a name) and a **Stock** dropdown. *All stocks* shows
  the scan table; a single stock narrows the table and opens the strategy builder.
- **Strategy builder** (when a stock is chosen):
  - **Levels**: spot, 200 DMA, nearest **support** and **resistance** (with how many swings formed each), the
    **usual monthly high / low** (average monthly max rise / fall applied to today's price) and the usual
    range by expiry, plus further levels.
  - **Strategy** dropdown: naked put, naked call, bull put spread, bear call spread, bear put spread, bull call
    spread, iron condor, short strangle, covered call — the scan's suggestion (or the trend's side) first.
  - A **row per leg** (Buy/Sell, CE/PE) with **editable Strike and Premium**, and a **Net (strategy)** row for
    spreads: Stock, Spot, 200 DMA Price, Leg, Strike, Premium, **Profit** (target), **Stop Loss**, **Breakeven**,
    **Max Profit**, **Max Loss**, **Probability of Profit**, Price from. Column order is adjustable (⚙ Columns)
    and saved per login.
  - Legs follow the scan's rules: sold puts below support and sold calls above resistance, beyond the usual
    move by expiry; insurance at the best reward : risk strike; debit spreads buy at the money and sell at
    the support / resistance the price is expected to reach. NSE prices when synced or uploaded, else model.
  - A typed strike gets its own price; a typed premium is used as is; **Reset strikes** forgets them.
  - Probability of profit below 75% is flagged ⚠️ (debit spreads usually are: they need the move to happen).

## What's new in v3.31

- **Puts are sold below support, calls above resistance.** Support and resistance come from the stock's own
  swing lows and highs of the last year (merged when within 1.5%; "3×" = formed by three swings). The strike
  starts at the target chance of expiring worthless, is pushed beyond the stock's usual move by expiry, and,
  when a support / resistance sits just past it (within 3%), goes past that level too.
- **A stock with no clear trend is still traded at a level**: within 4% above a support formed by at least two
  swings → *Bull put spread at support* (indices: naked put); within 4% below such a resistance → *Bear call
  spread at resistance*. Otherwise it is skipped as before. (Its past test is run without the trend filter.)
- **Monthly max % rise / fall** columns: on average over the last two years of complete months, how far the
  stock rose above / fell below the previous month's close at its high / low — and that price from today's.
  The strike is also checked against the usual move **by its own expiry** (a two-month contract against a
  two-month range).
- **Support / Resistance** and **Strike check** columns: ✅ when a level stands between the price and the
  strike and the strike is beyond the usual move by expiry; plus how many past months moved that far.
- **Probability of profit never below 75%**: the lowest "chance of expiring worthless" is now 75%, and a trade
  whose probability of profit at the real prices is below 75% is left out (a strike you type yourself stays,
  marked ⚠️).
- **Reward : risk** shown for every spread, with a **Risk check** against what a fairly priced trade with the
  same probability offers ((1 − p) ÷ p: about 1 : 9 at 90%, 1 : 4 at 80%, 1 : 3 at 75%). ⚠️ = the insurance
  leg costs too much for what it protects.
- **Smarter insurance leg**: instead of always ~5% away, the strike (out to 5%) with the best reward : risk that
  still keeps at least a quarter of the premium — on real prices when synced.
- Per-lot **Max profit, Max loss, Loss if stopped, Expected P&L** (lot size from the Kotak Neo / Upstox sync;
  per share otherwise). Expected P&L = average result held to expiry with the stock's own volatility.
- **Hide spreads that risk more than ₹X to make ₹1** (off by default).

## What's new in v3.30

- **Daily sync of real strikes and premiums from your broker — Kotak Neo (or Upstox).** Every weekday
  evening, right after the 200 DMA fetch (16:45 IST), the server reads each F&O stock's option chain for
  the next two expiry months (in December: January and February) and saves it, so the strike, premium,
  insurance leg and **Strikes** columns in every scan come from the market instead of a model.
  **Numbers from** shows "NSE prices via Kotak Neo · date time".
- **Kotak Neo** (used when its token is saved): set it up once under Scans → **🔄 Daily sync of real option
  prices** → **Kotak Neo** tab (administrator). In the Neo app or website: More → Trade API → Generate
  application → copy the token and paste it in. It is stored encrypted (the server's existing key) and
  never shown again.
  - **No daily login.** Kotak's market-data calls (expiries, option chain) authenticate with that token
    alone — per Kotak's official SDK (kotakneoapi 3.0.13) and its docs. Lakshya never asks for your
    authenticator code or MPIN, which Kotak needs for orders, so it cannot trade.
  - Kotak gives the **last traded price** of each strike (no bid/ask). A strike that hasn't traded today
    is left blank (or uses Kotak's settlement close once published), so a days-old price never passes for
    today's premium — the scan then picks the nearest strike that did trade, or falls back to the model
    and says so.
  - It asks for a wide chain (60 strikes) so far out-of-the-money strikes are included, and drops to
    Kotak's default (40) by itself if the wider one is refused.
  - If **Test** says the token was refused: regenerate it, and if Kotak's Trade API page lists
    whitelisted IPs, add the server's (Lightsail) static IP there.
- **Upstox** remains as a standby (read-only Analytics Token, valid one year) in the second tab; it is
  used only when no Kotak token is saved.
- **Test** checks the token with one real call (NIFTY); **Sync now** fetches immediately (use it in
  market hours for live prices). The box shows the last sync and any stock not found.
- Synced prices replace earlier screenshots/CSVs for the same stock and month; uploads still work for
  anything the sync misses. Retries with back-off on network errors and rate limits (429).
- Command line: `python -m core.dma_job --no-options` skips the sync; the timer's time limit is now 40 min.
- Not yet run against Kotak's live servers from the build machine (no network there): tests use fake
  responses in the documented shape. Press **Test** after deploying.
- NSE's own website is still never read automatically (its terms forbid automated collection).

## What's new in v3.29

- **Candle streaks: every stock with 7 or more in a row, counted two ways.** The old tables showed only
  7–9 candles closing below/above their own open, so a 10+ run was just a footnote and a gap-down day
  that closed above its open broke the run. Now both counts are shown — **Candle colour** (close vs its
  own open) and **Closes vs previous** (close vs the day before, as most apps colour a day) — and a stock
  is listed when either reaches the minimum (7 by default, adjustable, no upper limit). Counted straight
  from the stored daily prices. **Stocks to scan**: all stocks tracked (default), all your holdings, or
  Large caps in your portfolio; the previous-day low/high table follows the same choice.
- **Valuation vs history and industry (Screener.in).** Upload your Screener.in screen export (Export →
  CSV, with *Industry PE* and *Historical PE 5Years* — or 3/7/10 years — added under Edit columns). Two
  tables: stocks **below** and **at or above** their historical P/E, each with industry P/E, % gaps, the
  200 DMA trend, a suggested strategy and strikes. Strategy = valuation + trend: puts where cheap and the
  trend is not against you; a call spread where expensive and the trend has turned; covered calls where
  expensive, rising and held; mixed valuations follow the trend (or a far iron condor when there is none).
  The app never fetches from screener.in (no API; personal-use terms) — the file stays on your server.
- **Two expiry months everywhere.** The option-selling scan shows a row per stock for each month picked
  under **Expiry months** — next month and the month after by default (in December: January and
  February); the later month pays more premium for the same distance. The valuation and 200 DMA put
  tables get a strikes column per month.
- **Strikes next to every strategy.** A **Strikes** column lists every leg with its strike and premium —
  e.g. *Sell 1,350 CE ₹3.85 + Buy 1,410 CE ₹1.75 (net ₹2.10)*; iron condors show all four legs. Real NSE
  prices are used where loaded for that stock and month, otherwise model estimates (marked "model").
- Column layouts: a column added to a table after you saved its layout now appears next to the column it
  follows (e.g. Strikes right after Strategy), not at the far end.

## What's new in v3.28

- **Real NSE option prices in the option-selling scan, from your screenshots or CSV.** The model's
  premiums assume one volatility for every strike; the market prices each strike differently (in a
  28-Dec Reliance chain, implied volatility ran from about 20% at the money to 37% for far puts), so
  they could not match. Now, under **📷 Use real NSE option prices**, upload screenshots of NSE's option
  chain page (or the page's own **Download (.csv)**, which is exact). Screenshots are read automatically
  (Tesseract OCR): the table's columns are found from its grid lines, every price column is read three
  times with different image preparations and settled by majority, and NSE's two-decimal format restores
  dropped decimal points. The stock, spot, time and expiry come from the page header when it is in the
  shot; otherwise pick the stock, and the spot is worked out from call and put prices (put-call parity).
  Review the numbers (rows where a reading was unsure are flagged in **Check**), fix any, and **Save**.
  Tested on two real Reliance screenshots: all 38 strikes and 304 prices read exactly.
- With prices loaded for the scan's expiry, each row uses the **listed strike nearest the price whose own
  market premium gives at least your chance of expiring worthless**, its real premium (last traded price,
  or mid of bid/ask when not traded), a new **Bid / Ask** column, the chain's spot, and the insurance leg's
  real price for spreads. **Numbers from** says "NSE prices · date time". A strike or premium you type
  still overrides. Loaded prices are shared by all logins on the server and listed with a Remove option.
- Nothing is fetched from NSE by the app (NSE's terms forbid automated collection); you take the
  screenshot or download the CSV yourself.
- Server: the setup script now installs `tesseract-ocr`; `pytesseract` added to requirements.

## What's new in v3.27

- **⚙ Columns is now a short list with an Apply button.** Each column has a **Position** (type a new
  number to move it there — typing 10 makes it 10th and shifts the old 10th along) and a **Show** tick
  (untick to hide). Nothing changes until **Apply**, which saves once and redraws once — no more reruns
  of the whole page on every click, which on slow pages could leave the table showing the old order.
  "Saved layout in use ✓" under the list confirms a layout is saved for your login.
- **Option-selling scan: new default column order** — Month, Stock, Spot, Strategy, Strike, Premium,
  Probability of profit, Chance OTM, Max loss / share, **Insurance (buy)**, Breakeven, Exit on a close,
  Buy back at, Book profit at, Trend, Premium vs stock's moves, What it means, Edge, then Sell and
  Numbers from. Columns hidden with the earlier picker stay hidden.

## What's new in v3.26

- **Arrange the columns of any table, saved for your login.** Every table with a ⚙ Columns button
  (above its top-right corner) lets you set the column order and hide columns (see v3.27 for how). The rest follow in their usual order. The layout is saved per login (not per
  portfolio being viewed) and used every time that table is shown, on any device; **Reset to the usual
  order** undoes it. Editable tables keep every column underneath, so saving works the same with
  columns hidden. Streamlit's own drag-to-reorder still works for a quick look but is not remembered
  (Streamlit does not report it back to the app).
- Covers the Dashboard Reports tables, Home, Scans, Strategy Guide and the editable tables (Trading Book
  trades and open positions, Investment Book entries, sales, remaining lots, open holdings and SIPs, Cash
  Management, Stocks Management, Learnings, Benchmarks, User management, trade log, option scan, DMA
  symbol list). Not covered: the two-column capital grid and short upload previews.

## What's new in v3.25

- **Scans → Option-selling scan: Strike ✏️ and Premium ✏️ are editable.** Type the real strike and
  premium from your broker's option chain; the row is worked out again from your numbers: the volatility
  the premium implies, **Chance OTM**, **Probability of profit** (beyond the breakeven), the insurance leg
  and maximum loss for spreads, the stop prices and the book-profit price. Typed numbers are saved per
  stock and expiry month ("Numbers from" shows Model estimate / You · date); **Reset to model numbers**
  forgets them. Live option prices are not fetched: NSE's website terms forbid automated data collection,
  and a broker API would need a paid plan or a daily login.
- **Next-month expiry by default.** An **Expiry month** setting lists the next NSE monthly expiries
  (last Tuesday, or the trading day before when that is a holiday — the 2027 holiday list is built in,
  so January 2027 expires on Monday 25-Jan). Sessions to expiry, the past test and the results check all
  use the chosen month, and a **Month** column follows the strike.
- **Lifetime-high filter**: only stocks at least 20% (adjustable, 0 = off) below their lifetime high are
  scanned; the others are listed under Skipped with the high and its month. Indices are exempt unless
  ticked. The evening fetch now stores each stock's lifetime high (Yahoo's full monthly history, re-checked
  every 30 days and topped up from the daily highs); until then the 2-year high stands in.
- **Clearer columns**: Edge now reads "✅ Made money in past test" / "🟡 Made money, but won less often than
  the target" / "⏳ … wait — results DD-Mon", with **Probability of profit** right beside it; **What it means**
  explains naked puts, bull put spreads and bear call spreads in plain words; **Premium vs stock's moves**
  says whether the premium is rich or thin against the stock's own volatility.
- The per-stock past results and exit rules moved into a collapsible **table** (past trades, win rates,
  average win and loss, average result per trade, exit on a close, exit if the option reaches, results).

## What's new in v3.24

- **Scans → Option-selling scan** (first section). For each F&O stock: the side from the trend (puts above a
  non-falling 200 DMA, calls below a falling one), a strike with a target chance of expiring worthless
  (85 / 90 / 95%) from the stock's 60-day volatility, and a backtest of that exact rule on the stock's own
  2-year history with your profit target and stop. Shows the win rate with the stop and held to expiry,
  average win/loss, win/loss ratio, expectancy, a spot stop (200 DMA or strike) and a premium stop, and a
  strategy that follows your rules (naked puts only on large caps or an index, bull put / bear call spreads
  otherwise, never a naked stock call, wait when results fall before expiry). **Edge** requires positive
  expectancy. Premiums are Black-Scholes estimates (adjustable implied-vol premium) because Yahoo carries no
  NSE option prices. Price history is now kept in a shared table so the scan re-runs instantly when its
  settings change; F&O names (indices included) are fetched every evening.
- **Dashboard Reports → Investments → Equity**: Suggestion and Why now sit before Days held.

## What's new in v3.23

- **Books → Scans** (new page): the 200 DMA tracker, put-selling scan, stocks below their 200 DMA and
  the status list moved here from the Investment Book, plus two new scans for the **Large caps in your
  portfolio** (Large cap per Stocks Management):
  - **Candle streaks** — 🔴 7–9 red candles in a row and 🟢 7–9 green candles in a row (close vs open),
    with the move over the streak.
  - **Breaking the previous day's low or high** — lower lows / higher highs, with the number of days in a
    row (minimum adjustable).
- **Put-ready only for F&O stocks.** Stocks Management has an **F&O** column (ticked automatically for
  anything traded as futures or options in a Trading Book; editable; F&O column accepted in uploads).
  The put scan shows F&O stocks only by default; other stocks read "Not in F&O".
- **Dashboard Reports → Investments → Equity (and ETF)**: Avg buy price, **CMP**, Days held (cost-weighted),
  % annual return, 200 DMA status, Next results and a mechanical **Hold / Exit / Buy** suggestion with the
  reason; **Fetch current market prices** button.
- **Tickers**: every Stocks Management row is now checked (indices, ETFs and funds too); newly listed stocks
  get their ticker even before 200 days of prices; JIO FINANCE → JIOFIN, JIO PLATFORM → JPL,
  HDB FINANCE → HDBFS and index tickers (NIFTY → ^NSEI …) added; the Yahoo search also tries "Ltd"/"India".
- Daily prices are now full candles (open/high/low/close).

## What's new in v3.22

- **Tickers found automatically** (fixes "No price history — check the symbol"). Stock names such as
  BAJAJ FINANCE or ASIANPAINTS are matched to their NSE tickers (BAJFINANCE, ASIANPAINT): the Stocks
  Management Ticker column first, then a ticker that worked before, a built-in list of common names, the
  name itself, and finally a Yahoo Finance search (NSE first, then BSE). The ticker that works is saved.
- **Stocks Management → Ticker column** — one master copy for every user: filled automatically, editable,
  accepted in uploads (Ticker / NSE Symbol column), with a **Price check** column and a **Find & check
  tickers** button. A ticker typed in the Investment Book's status list for a listed stock is saved here too.
- Clearer statuses: "Not found on NSE/BSE — type its ticker in Stocks Management", "newly listed?" for short
  histories; a "Ticker from" column shows where each ticker came from.

## What's new in v3.21

- **Investment Book → 200 DMA tracker** now scans for put-selling candidates:
  - **Stocks above their 200 DMA** in two tables — 🟢 *Best*: above a rising 200 DMA, pulled back 5–12%
    from the 52-week high; 🔵 *Good*: just back above the 200 DMA (2–15 closes) after a base of 10+
    sessions below. Other above-DMA stocks (at highs, deep pullbacks, falling DMA) are in a collapsible list
    with their state and what to do.
  - New columns: 200 DMA trend (rising/flat/falling over 20 sessions), 52-week high, % below high, 50 DMA,
    days above, next results date and **Put-ready** (trend + location + no results within 30 days).
  - Scans your holdings plus the large/mid/small caps in Stocks Management (toggle), so stocks you don't
    hold yet show up as candidates. Next results dates come from Yahoo where published (often estimates);
    type the confirmed date in the status list and it is kept.
  - A note appears when most scanned stocks are below their 200 DMA: use the index put instead.
- **Learnings → Stock put timing** tab: the four states a stock can be in, the sweet-spot notes, the
  Reliance plan; **Options checklist → Before any stock put**: the 7-point Yes/No check.

## What's new in v3.20

- **200 DMA fetched automatically.** Every weekday at 16:45 IST a server timer (`lakshya-dma.timer`)
  fetches daily closing prices for every family member's held Equity/ETF stocks, computes the 200-day
  moving average (average of the last 200 closes) and writes it into the Investment Book's 200 DMA
  column. Prices come from Yahoo Finance's NSE listing via `yfinance` (BSE fallback), not
  dividend-adjusted. Screener.in shows its DMA only to logged-in users and has no API, so it is not used.
- **Investment Book → Stocks below their 200 DMA**: held stocks whose last close is under the 200 DMA,
  deepest break first, with the day it broke below, days below, cost, value and unrealised P/L, plus a
  **Fetch now** button and a status list where a stock's ticker symbol can be corrected (or `-` to skip).
- Manual run on the server: `sudo systemctl start lakshya-dma`; log: `journalctl -u lakshya-dma -n 30`;
  dry run: `cd ~/lakshya && LAKSHYA_DATA_DIR=~/lakshya/data .venv/bin/python -m core.dma_job --dry-run`.

## What's new in v3.19

- **Learnings** is now organised in tabs and updated from "Trading and Investing Learnings, Dec 2026":
  - **Lessons** — 43 lessons from the PDF added (record, strengths, Divi's / PI / eMudhra post-mortems,
    what worked, the nine mistake patterns, long-term investing rules, exit framework, strategy edge,
    tax notes), grouped by section with a section filter. Anything already typed is kept.
  - **Option selling rules** — the 19 rules in one table by category, plus **200-day moving average
    broken = stop-loss for any trade**. Add with the form (it lands in its category) or edit in the grid.
  - **Options checklist** — the pre-trade Yes/No check (now with a 200-DMA question; tells you whether
    the trade fits your rules), the first-48-hours-after-a-shock steps and the thesis template.
  - **Options learning examples** — The Wheel, The Collar and Pledging Collateral as cards; add, change
    or delete examples with a form.
- **Trading Book → Open positions**: Remove and To investment moved to the last columns; Gross profit and
  ROI % before Brokerage; new auto-calculated **Expected profit, Expected loss, Breakeven and Stop-loss
  price** after Gross profit (sold options: book at 50% decay, stop at 2× premium — both adjustable; bought
  options: stop at half the premium, target premium doubles); Grand Total with gross, expected profit and
  expected loss; **Download open positions (Excel)**.
- **Investment Book**: Remove is the last column (All entries and Open positions); Sale date and Sale price
  sit right after Buy price, followed by an editable **200 DMA** (one value per stock).

## What's new in v3.18

- **Options strategies deployed** — a table on Dashboard Reports, before Breakdown on the yearly tab and
  on the monthly tab: one row per option strategy with trades, win rate, consolidated net profit, amount
  deployed and ROI %, plus a pinned Grand Total. Futures, equity and charge entries are left out.
- **Learnings** — a new sidebar section below Reports. It starts with the options strategy tier table
  (Tier · Strategies · Why · Fit for you) and the "what this means for your book" lessons. Add a new
  learning with the form, edit or delete any row in the edit grids, search across everything, and
  download it all to Excel. Kept per user.

## What's new in v3.17

- **Trading Monthly performance → monthly table**: the Grand Total's Monthly ROI is now the **average**
  of the months (capital stays an average; profit, brokerage and trades stay sums).
- **Trading Monthly performance** shows net profit the same way as the yearly tab: a KPI strip
  (Net profit, Avg monthly ROI, Win rate, Best/Worst month) and one "Net profit and ROI by month" chart.
- **Yearly Trading Performance → Breakdown** lists **every** stock/type (not only the top 12) inside a
  collapsible section, with **Top 5 best and worst return stocks (ROI %)** beneath it.
- **Intraday vs Delivery profit** section on both the yearly tab (by year) and the monthly tab (by month).
- **Investment Book → Entries saved** stays open, shows **Avg buy rate** in the Grand Total once a stock is
  picked in the filter, and has **Download entries (Excel)** (all purchases, sale entries, sales booked,
  remaining holdings and gifts given).
- **Backups**: `deploy/backup-lakshya.sh` makes a dated archive of the database and its key
  (`~/lakshya-backups`, newest 30 kept). Restore = stop the service, extract into `~/lakshya/data`, start.
- Fix: the Delivery profit-by-stock table no longer fails for trade books without a Profit/Loss column.

## What's new in v3.16

- **Cash Management → Monthly capital deployed, net profit booked and withdrawn** reworked:
  - **Month** and **Withdrawal Date** are real date columns (calendar pickers). Month is stored as the 1st
    of the month. Rows saved in v3.14 as text (`01-Dec-18`, `AUG_2023`) are converted automatically.
  - **Most recent month on top**, on the page and on Dashboard Reports → Cash withdrawals.
  - **Capital Deployed** fills itself from Trading Book → Monthly capital.
  - **Net Profit** fills itself from Futures & Options trades (the same figure as Dashboard Reports
    with Category = Futures & Options; equity trades and charges are not counted).
  - Auto-filled months are marked **Trading Book** in a new *Filled from* column; older months you typed
    stay as entered (*Manual*). Cash withdrawals are always yours to enter.

## What's new in v3.15

- **Gift shares to another user** — Investment Book → Entries saved → All entries now has **Gift to**
  (a dropdown of the other users) and **Gift qty** columns. Pick the recipient on a lot (and a quantity,
  or leave it blank for everything still held in that lot) and press **Gift shares**. The shares leave
  the giver's book (the lot shrinks, or disappears if gifted whole) and are added to the recipient's
  Investment Book at the **same buy month and buy price**, with the Gift amount set to the cost value —
  no profit is booked. A **Gifts given** list keeps the history.

## What's new in v3.14

- **Cash Management page** (Books, after Investment Book) with two datasets, each with a downloadable
  template, an upload importer, an editable grid (add, change or delete whole rows) and totals at the bottom:
  **Cash deposits & withdrawals** (`Date | Amount | Withdraw Month | Withdraw Amt` — labels like `01-Apr`,
  `AUG_2023` and Indian-formatted amounts like `6,40,000` are understood and kept verbatim) and
  **Monthly capital deployed, net profit booked and withdrawn**
  (`Month | Capital Deployed | Net Profit | Month | Cash Withdrawals`, negative profits allowed).
- **Dashboard Reports → Cash withdrawals** — a new tab after Investments that shows the monthly
  capital/net-profit/withdrawals table with a pinned Total row and the totals of net profit booked,
  cash withdrawn and profit still in the account.
- **Investment Book → Open positions** — the Grand Total line now also shows the **Average cost**
  (total cost held ÷ total quantity) beside Qty and Cost held.
- **Stay signed in for 10 hours** — after login the page URL carries a signed token (HMAC over the
  server's secret key), so a reload, a dropped connection or a sleeping laptop no longer logs you out;
  Logout forgets the token at once.
- **Trading Monthly performance → Show the monthly trades** — stock and month filters above the list,
  with the Total line recalculated on the filtered rows.

## What's new in v3.13
- Investment Book → All entries: the **Sold qty column is editable**. On a sold lot, change it to
  correct the sale's quantity, or set it to **0 to un-book the sale** (the lot is fully held again and
  the profit leaves the Dashboard). On an unsold lot, fill Sold qty together with Sale date/price to
  book a **partial sale** of that exact lot (leave it blank to sell the whole lot). Sold qty can never
  exceed the lot's quantity.

## What's new in v3.12
- **FIFO/LIFO removed — profit is booked per the trade taken.** The Profit booking method radio is
  gone from the Investment Book. A sale booked on a lot in **Entries saved → All entries** is now
  pinned to that exact lot, and its profit everywhere (Dashboard Delivery pivot, yearly/monthly
  figures, holdings) is computed against that lot's cost. Sales recorded without a specific lot
  (uploads, Record a sale, Open positions bulk-sell) are matched to the earliest lots bought before
  the sale month. Existing sales keep working; book future sales from All entries to pin the lot.

## What's new in v3.11
- Yearly Trading Performance: a **Category** dropdown between Year and Year basis — Equity,
  Futures & Options, ETF, Debt, Liquid Fund, Mutual Fund — that re-builds the whole tab (yearly
  table, KPIs, benchmarks, CAGR, breakdown, monthly tab) from that category's trades.
- The by-year composite covers all six categories (Liquid Fund and Mutual Fund added).
- Trading Monthly performance: a **Show the monthly trades** toggle under the monthly table lists
  every settled trade behind the selected months, with a pinned Total.
- New **Options Greeks** page (Overview section, before Strategy Guide): Delta, Theta, Vega and
  Gamma each explained in plain words with the seller's playbook — the 0.15–0.30 Delta band, Theta
  decay timing, IV-Rank selling, gamma risk — plus summary rules and ideal selling conditions.

## What's new in v3.10
- Trade log (Yearly Trading Performance): a **Filter by trade type** dropdown (Equity Delivery,
  Equity Intraday, every other type present) next to the stock/month filters.
- Trade log rows can be **removed**: tick Remove and press *Remove selected* — the trade is deleted
  from the Trading Book itself, so it disappears from every figure (Yearly and Monthly performance,
  pivots, downloads). Rows that came from Investment Book sales are protected: remove the sale in
  Investment Book → Record a sale → Sales recorded instead.

## What's new in v3.9
- **Investment Book sales now book straight into the Yearly Trading Performance figures**: every
  recorded sale becomes a settled Equity Delivery row (LIFO/FIFO cost basis per the owner's setting),
  so it counts in the yearly table, KPIs, monthly figures, trade log, Excel download and the Delivery
  pivot. The separate "Profit booked on sales (Investment Book)" section (metrics, by-year, per-sale)
  is gone.
- The three analysis sections — **Profit booked by stock**, **Profit booked by year — Equity vs
  Futures & Options**, **KPIs by category** — moved to the **bottom** of the yearly tab as
  **collapsible** panels: the pivots have per-tab stock/month filters, the other two a Categories filter.

## What's new in v3.8
- **Profit booked on sales moved**: the whole section (metrics, by-year table and chart, per-sale table
  and chart) now lives under **Yearly Trading Performance → Profit booked by stock → Delivery**, since
  those profits are delivery-based. The Delivery pivot combines Trading Book Equity Delivery trades and
  Investment Book profit booked per stock, and respects the Year basis/filter. The Investments tab ends
  after the holdings tables (a one-line pointer shows where the section went; the Excel download still
  carries the sales sheets). With no settled trades, the section still shows from the Investment Book.

## What's new in v3.7
- Yearly Trading Performance tab gains, under the yearly table:
  - **Profit booked by stock** — Intraday and Delivery tabs, each a per-stock pivot (Intraday sums
    Gross Profit, Delivery sums Profit/Loss) sorted highest first with a Grand Total.
  - **Profit booked by year — Equity vs Futures & Options** — a composite table per year with Equity,
    ETF, MF, Debt and Futures & Options columns plus a Total and a Grand Total row.
  - **KPIs by category** — Net profit, Avg monthly ROI, CAGR, Avg yearly ROI/CAGR, Win rate, Best and
    Worst month, one row each for Equity, ETF, MF, Debt and Futures & Options.
- The trade log is now shown with a **radio button** (Hide / Show).

## What's new in v3.6
- Investment Book → All entries: a **fully-sold lot** (buy + a matched sale for its whole quantity)
  no longer clutters the list — its profit shows under Dashboard Reports → Investments → Profit
  booked, and its sale rows stay editable in Record a sale → Sales recorded. Partly-sold lots stay.
- Home: every owner card shows the **long-term breakup by class** (Equity · ETF · Equity MF ·
  Liquid Fund · Debt) under the Long term line.
- Home: a **Total investment — capital deployed** table in each user's Investments section, with
  gold and silver ETFs counted as **Gold** and **Silver** and the rest of the ETFs as **Equity ETF**.
- Family dashboards: the asset-class allocation table and pie use the same split — **Gold, Silver
  and Equity ETF** instead of one ETF bucket.

## What's new in v3.5
- Home class tables (Equity and ETF): a **Qty** column now sits before Buy price, on every user's
  section and in the Family dashboards.
- **Grand Total strips are glued and aligned**: the pinned total under every table now uses the same
  column widths as the table and sits directly beneath it (Home and Dashboard Reports).
- Dashboard Reports: the Trading tab is now **Yearly Trading Performance**, and a new
  **Trading Monthly performance** tab holds the monthly charts, monthly table and
  capital & brokerage sections (the Year filter on the yearly tab applies to both).

## What's new in v3.4
- Investment Book: **SIP plans moved to the bottom** of the page.
- **Filter by stock and by month** dropdowns on: Trading Book → Open positions and Trades saved,
  Investment Book → Open positions (filters the buy-month's lots) and All entries,
  Dashboard → Trading → trade log, and Dashboard → Investments → all entries.
- Dashboard → Investments: every table is now **sorted by Cost, highest first** (holdings, sector
  table, all entries, per-sale profit booked).
- Home: the **Stocks (Equity) and ETF** class tables gained a **Buy price** column
  (invested ÷ quantity still held).

## What's new in v3.3
- **Trading Book → Open positions** gets a **To investment** column and a *Move to Investment Book*
  button, same as Trades saved (the Buy side must be filled first).
- **Grand Total rows are pinned**: in every report table the total renders as a fixed strip under the
  table, so sorting any column never moves it.
- **Option strategies** get an optional **Expiry date** next to the strike — in the manual form, in
  both trade grids, and from uploads (an `Expiry Date` column is recognised).
- **Investment Book → Open positions** gets a **Remove** column: ticking a wrongly-held position drops
  its unsold quantity while sold portions (and profit already booked) stay.

## What's new in v3.2
- **Co-administrators** — in User management the **Administrator** column is now a checkbox: tick any
  user and they get full access to every family member's data (owner switcher, all pages for any owner,
  family dashboards, user management). The main administrator stays protected.
- **Home — holdings split by asset class**: the family "holdings by stock" table is now one table per
  class — Stocks (Equity), ETF, Equity MF, Liquid Funds, Debt — each sorted by highest investment with
  a Grand Total row; every user's own "Investments" section gets the same per-class tables.

## What's new in v3.1
- **Sector editable everywhere** — Trading Book grids now carry a Sector column (prefilled from Stocks
  Management, editable, saved with the trades); in the Investment Book, Sector can be changed in All
  entries, Remaining holdings (written back to the lot) and Open positions (applies to every entry of
  that stock).
- **Equity Intraday** manual trades set the Sale date automatically to the Buy date.
- Investment Book: **Entries saved now sits above Open positions**; All entries has a **stock filter**;
  every book table is **sorted by stock** with a **Grand Total** underneath (Trades saved stays sorted
  by latest Buy date).
- Dashboard Reports: tables are plain again (no header filters) and the Asset class table shows all
  rows without a scroll bar.
- Home: long-term figures = what the Dashboard shows (remaining holdings); no table filters; per-user
  **asset-class pie** and a **marketcap pie** whose slices click through to the stocks in that cap;
  the admin's Family dashboards get the same two pies family-wide.
- Navigation: Benchmarks sits right after Home, and the sidebar is split into
  Overview / Books / Reports / Settings sections.

## Backup and restore

```
bash ~/lakshya/deploy/backup-lakshya.sh                      # backup now -> ~/lakshya-backups
(crontab -l 2>/dev/null; echo "30 2 * * * bash $HOME/lakshya/deploy/backup-lakshya.sh >/dev/null 2>&1") | crontab -   # daily 2:30 am
scp ubuntu@<ip>:~/lakshya-backups/*.tgz .                     # copy backups to your own computer
```
Restore: `sudo systemctl stop lakshya && tar xzf lakshya-backup-<date>.tgz -C ~/lakshya/data && sudo systemctl start lakshya`.
Both `lakshya.db` and `.secret.key` are needed — the key is the only way to read the data.

## Deploy

### Option A — Streamlit Community Cloud (free; data does not persist between redeploys)

1. Push this folder to a **private** GitHub repository (the `.gitignore` already
   excludes `*.xlsx` / `*.csv`, so trade data never lands in the repo).
2. Go to share.streamlit.io, sign in with GitHub, **New app**, pick the repo,
   branch and `app.py`, then **Deploy**.
3. In the app's **Settings → Sharing**, keep it private and add the email
   addresses allowed to view it. Free accounts get one private app.

You get a `https://<name>.streamlit.app` URL. Free apps sleep after a period of
inactivity and take ~30–60 s to wake on the next visit.

### Option B — AWS Lightsail VM ($5–7/month, fixed price; recommended for multi-owner data)

Everything is done in the AWS Console; no command-line tools on your laptop.

1. **Account.** Sign in at console.aws.amazon.com (create an account if needed;
   if offered a Free vs Paid plan, Paid avoids the account closing after six
   months — the sign-up credits apply either way). Turn on MFA for the root
   user, then under **Billing → Budgets** create a $10/month alert.
2. **Create the instance.** Search "Lightsail" → **Create instance** →
   Region *Mumbai (ap-south-1)* → Platform *Linux/Unix* → Blueprint *OS only →
   Ubuntu 24.04 LTS* → Network type *Dual-stack* → plan *$5 (512 MB)* or
   *$7 (1 GB)* → name it `lakshya` → **Create instance**.
3. **Static IP.** Instance → **Networking** tab → **Create static IP** →
   attach to `lakshya`. (Free while attached to a running instance.)
4. **Firewall.** Same tab, **IPv4 Firewall → Add rule**: *Custom TCP 8501* for
   the plain-HTTP setup, or *HTTP 80* and *HTTPS 443* if you will use a domain.
   Optionally restrict the existing SSH rule to your own IP.
5. **Get the code onto the VM**, either way:
   - *GitHub (recommended):* create a free account, a public repository named
     `lakshya`, and upload this folder's contents through the browser
     ("uploading an existing file", drag the folders in). No git commands needed.
     Folders starting with a dot (`.streamlit`) are hidden on Windows and are
     often skipped by drag-and-drop; the setup script restores the theme config
     from `deploy/streamlit-config.toml` if it is missing.
     For a private repo run `gh auth login` on the server before step 6.
   - *No GitHub:* download the Lightsail default SSH key (Account → SSH keys)
     and copy the zip from your laptop:
     `scp -i LightsailDefaultKey-ap-south-1.pem lakshya.zip ubuntu@<static-ip>:~`
6. **Install.** Instance → **Connect using SSH** (browser terminal) and run
   one of these, with your GitHub username and a password of your choice:

   ```bash
   # from GitHub
   curl -fsSL https://raw.githubusercontent.com/<user>/lakshya/main/deploy/setup-lightsail.sh -o setup.sh
   REPO_URL=https://github.com/<user>/lakshya.git APP_PASSWORD='choose-a-strong-password' bash setup.sh

   # from the zip you copied with scp
   unzip -o lakshya.zip && ZIP_PATH=~/lakshya.zip APP_PASSWORD='choose-a-strong-password' bash lakshya/deploy/setup-lightsail.sh
   ```

   The script adds swap, installs Python, clones the repo, creates a systemd
   service that survives reboots, and prints the URL: `http://<static-ip>:8501`.
7. **Optional HTTPS with a free hostname.** Create an account at duckdns.org,
   add a subdomain (e.g. `lakshya`) and set its IP to your static IP. Then
   re-run the script with `DOMAIN=lakshya.duckdns.org REPO_URL=... bash setup.sh`.
   It installs Caddy, which obtains and renews the certificate itself.
   Your URL becomes `https://lakshya.duckdns.org`.

**Updating later:** push (or re-upload) to GitHub, or `scp` a new zip, then SSH
in and re-run the same command; the database under `data/` is kept. **Logs:**
`journalctl -u lakshya -f`. **Restart:** `sudo systemctl restart lakshya`.

### Option C — Google Cloud Run (pay per use, scales to zero)

```bash
gcloud run deploy lakshya --source . --region asia-south1 --allow-unauthenticated
```

Then put Identity-Aware Proxy or Cloud Run's built-in authentication in front
of it, or drop `--allow-unauthenticated` and grant `roles/run.invoker` to the
people who should see it. Low-traffic use typically stays inside Cloud Run's
free tier; confirm current pricing on cloud.google.com before relying on that.

### Any Docker host

```bash
docker build -t lakshya . && docker run -p 8080:8080 lakshya
```

## Project layout

```
app.py                      router (st.navigation), owner selector, password gate
screens/home.py             status per owner, owner management
screens/trading_input.py    Trading Book: trades (upload / form), monthly capital, benchmarks
screens/portfolio_input.py  Investment Book: long-term holdings (upload / form)
screens/benchmarks.py       Benchmarks: shared monthly index returns (grid / upload / reset)
screens/reports.py          Dashboard Reports: Trading and Investments tabs
core/parse.py               header matching, type coercion, derived trade columns, charge detection, templates
core/strategies.py          strategy catalogue: definitions, bias, strike requirement
core/portfolio.py           portfolio parsing, holdings, sector allocation
core/benchmarks.py          monthly benchmark store, FY/CY period labels, comparison tables
core/seed/benchmarks_monthly.csv  built-in monthly returns Apr-2022 → Oct-2026
core/metrics.py             monthly summary, KPIs, capital/brokerage pivots, Excel export
core/store.py               per-owner persistence (SQLAlchemy; SQLite default, MariaDB optional)
core/state.py               Streamlit-side cache and write-through
core/formatting.py          Indian number formatting (37,00,000)
tests/test_core.py          unit tests (pytest -q)
deploy/setup-lightsail.sh   one-shot VM setup (Lightsail or any Ubuntu VM)
deploy/streamlit-config.toml copy of the theme config, restored by the setup script
Dockerfile                  for Cloud Run or any container host
.streamlit/config.toml      theme and upload limit
```

## Renaming

Change `APP_NAME` in `core/__init__.py`; every screen reads it from there.

## Data handling

Uploaded files are parsed in memory and only the cleaned rows are saved, into
the database described under Storage. Nothing is sent anywhere other than the
host you deploy to. On Streamlit Community Cloud and Cloud Run the disk is not
persistent, so a SQLite file disappears on redeploy; there, point
`LAKSHYA_DB_URL` at a managed database or use the Lightsail VM.
