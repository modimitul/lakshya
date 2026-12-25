"""Learnings: a personal, growing record of trading lessons.

Per-owner frames (encrypted at rest like every other frame):

* ``learnings``           — strategy tiers: ``tier | strategies | why | fit``
* ``learning_rules``      — option-selling rules: ``category | rule | detail``
* ``learning_examples``   — worked option examples: ``example | what | how | watch``
* ``learning_checklist``  — checklists: ``checklist | item | pass_if`` (pass_if Yes/No makes it a pre-trade check)
* ``learning_states``     — where a stock should be before selling a put: ``state | example | verdict``
* ``learning_notes``      — dated lessons: ``date | section | topic | lesson``

Each starts with the default content below the first time an owner opens the page
(``upgrade_learnings`` adds newer default content to owners who already had the page,
without touching what they typed); after that every row can be changed, deleted or added to.
"""

from __future__ import annotations

import datetime as dt

import pandas as pd

TIER_COLUMNS = ["tier", "strategies", "why", "fit"]
TIER_HEADERS = {"tier": "Tier", "strategies": "Strategies", "why": "Why", "fit": "Fit for you"}
NOTE_COLUMNS = ["date", "section", "topic", "lesson"]
NOTE_HEADERS = {"date": "Date", "section": "Section", "topic": "Topic", "lesson": "Lesson"}
RULE_COLUMNS = ["category", "rule", "detail"]
RULE_HEADERS = {"category": "Category", "rule": "Rule", "detail": "Detail"}
EXAMPLE_COLUMNS = ["example", "what", "how", "watch"]
EXAMPLE_HEADERS = {"example": "Example", "what": "What it is", "how": "How it works (one step per line)",
                   "watch": "Watch out"}
CHECK_COLUMNS = ["checklist", "item", "pass_if"]
CHECK_HEADERS = {"checklist": "Checklist", "item": "Item", "pass_if": "Good answer"}
STATE_COLUMNS = ["state", "example", "verdict"]
STATE_HEADERS = {"state": "State", "example": "Example", "verdict": "Sell OTM puts?"}
SEED_VERSION = 3

DEFAULT_TIERS = [
    ("1. Positive expectancy, defined risk (the professional core)",
     "Bull Put Spread, Bear Call Spread, Iron Condor / Short Iron Condor (same trade), Short Iron Butterfly, "
     "Calendar Spread",
     "Collect the volatility premium with the tail capped. This is what most disciplined Indian desks run on "
     "Nifty/Bank Nifty",
     "Best upgrade path. A bull put spread is your naked put with a floor under it"),
    ("2. Positive expectancy, open tail",
     "Naked Put Sell, Short Strangle, Short Straddle",
     "Highest premium capture. One gap month can erase a year",
     "Naked puts on quality large caps where assignment is acceptable is your proven edge. Short strangles only "
     "on index, never on stocks"),
    ("3. Positive only when tied to holdings",
     "Covered Call, Collar",
     "Income or protection on shares you already own",
     "Covered calls, lot-matched (the wheel and the TCS ladder). Collars only for a specific event"),
    ("4. Directional, roughly neutral edge",
     "Bull Call Spread, Bear Put Spread, Future Long/Short",
     "Pay or earn nothing structural. Returns depend entirely on your view",
     "Fine for an occasional view trade (like your Divi's put spread). Not an income engine"),
    ("5. Negative expectancy on average (where retail money is lost)",
     "Naked Call Buy, Naked Put Buy, Long Straddle, Long Strangle, Long Iron Butterfly, Long Iron Condor",
     "You pay the volatility premium and theta every day. These work only around specific events, or as insurance",
     "Avoid, except a put bought as a hedge"),
    ("6. Niche, hard to manage",
     "Ratio Spreads, Bull Call Ratio, Bear Put Ratio, Call/Put Ratio Back Spread, Bear Call Ladder",
     "Front ratios carry a naked leg; backspreads bleed in quiet markets. Used by experienced desks with intraday "
     "monitoring",
     "Skip. They recreate the November tail in a different shape"),
    ("Unclear / hedge",
     "\"Long & Short Straddle\", Protective Put / Synthetic Call",
     "The first isn't a standard name. A protective put is insurance: it costs money and earns nothing",
     "Buy protection only when you need it"),
    ("Avoid outright",
     "Naked Call Sell (stocks)",
     "No skew premium, you fight the market's upward drift, and stocks gap",
     "Your Divi's log is the evidence"),
]

_SEED_DATE = dt.date(2026, 12, 21)
DEFAULT_NOTES = [
    ("What this means for your book",
     "You're already in the tier that works. The improvement is moving from tier 2 toward tier 1."),
    ("Core",
     "Nifty bull put spreads, or naked puts with a far wing bought, at half size until two clean months are done."),
    ("Stock puts",
     "Keep naked puts only on buy-list large caps at buy-list prices, max 2 lots per name and 2 names per sector."),
    ("Calls",
     "Covered and lot-matched only (wheel or ladder). Occasional far-OTM Nifty weekly calls outside event weeks."),
    ("Index iron condor",
     "Only in quiet weeks, with the same stops: max lots, new-strike-listed rule, monthly loss ceiling."),
    ("Cost of the wing",
     "The wing on a spread costs you roughly 0.2–0.4% a month of return. In exchange, a −13% month becomes, at "
     "worst, a −3 to −4% month. Given your November table, that trade-off is worth making."),
]


def default_tiers() -> pd.DataFrame:
    return pd.DataFrame(DEFAULT_TIERS, columns=TIER_COLUMNS)


V1_SECTION = "Strategy upgrade path"


def default_notes() -> pd.DataFrame:
    df = pd.DataFrame(DEFAULT_NOTES, columns=["topic", "lesson"])
    df.insert(0, "date", pd.Timestamp(_SEED_DATE))
    df.insert(1, "section", V1_SECTION)
    return df[NOTE_COLUMNS]


def _text(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    return str(v).strip()


def clean_tiers(df: pd.DataFrame | None) -> pd.DataFrame:
    """Editor/stored frame -> TIER_COLUMNS as text, blank rows dropped, order kept."""
    if df is None or df.empty:
        return pd.DataFrame(columns=TIER_COLUMNS)
    out = pd.DataFrame({c: (df[c] if c in df.columns else "") for c in TIER_COLUMNS}, index=df.index)
    out = out.apply(lambda col: col.map(_text))
    out = out[(out != "").any(axis=1)]
    return out.reset_index(drop=True)


def clean_notes(df: pd.DataFrame | None) -> pd.DataFrame:
    """Editor/stored frame -> NOTE_COLUMNS (date as Timestamp), blank rows dropped, newest first."""
    if df is None or df.empty:
        return pd.DataFrame({"date": pd.Series(dtype="datetime64[ns]"), "section": pd.Series(dtype=str),
                             "topic": pd.Series(dtype=str), "lesson": pd.Series(dtype=str)})
    out = pd.DataFrame(index=df.index)
    out["date"] = pd.to_datetime(df["date"] if "date" in df.columns else pd.NaT, errors="coerce")
    out["section"] = df["section"].map(_text) if "section" in df.columns else ""
    out["topic"] = df["topic"].map(_text) if "topic" in df.columns else ""
    out["lesson"] = df["lesson"].map(_text) if "lesson" in df.columns else ""
    out = out[(out["topic"] != "") | (out["lesson"] != "")]
    # newest first; rows of the same day keep the order they were written in
    out = out.reset_index(drop=True)
    out["_pos"] = range(len(out))
    out = out.sort_values(["date", "_pos"], ascending=[False, True], na_position="last").drop(columns="_pos")
    return out.reset_index(drop=True)


def add_note(notes: pd.DataFrame | None, topic: str, lesson: str, when: dt.date | None = None,
             section: str = "") -> pd.DataFrame:
    row = pd.DataFrame([{"date": pd.Timestamp(when or dt.date.today()), "section": _text(section),
                         "topic": _text(topic), "lesson": _text(lesson)}])
    base = clean_notes(notes)
    return clean_notes(pd.concat([row, base], ignore_index=True))


def markdown_table(df: pd.DataFrame, headers: dict[str, str]) -> str:
    """Readable wrapped table (st.markdown) — pipes and newlines escaped so cells stay intact."""
    cols = [c for c in headers if c in df.columns]

    def cell(v) -> str:
        if isinstance(v, pd.Timestamp):
            return "" if pd.isna(v) else v.strftime("%d\u2011%b\u2011%y")   # non-breaking hyphens: no wrap
        return _text(v).replace("|", "\\|").replace("\n", "<br>")

    lines = ["| " + " | ".join(headers[c] for c in cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join(cell(r[c]) for c in cols) + " |")
    return "\n".join(lines)


def clean_text_table(df: pd.DataFrame | None, columns: list[str]) -> pd.DataFrame:
    """Editor/stored frame -> `columns` as text, blank rows dropped, order kept."""
    if df is None or df.empty:
        return pd.DataFrame(columns=columns)
    out = pd.DataFrame({c: (df[c] if c in df.columns else "") for c in columns}, index=df.index)
    out = out.apply(lambda col: col.map(_text))
    key_cols = [c for c in columns if c != "pass_if"]
    out = out[(out[key_cols] != "").any(axis=1)]
    return out.reset_index(drop=True)


# ------------------------------------------------- v2 content (Dec 2026 PDF) --
_PDF_DATE = dt.date(2026, 12, 25)

DEFAULT_RULES = [
    # Structure and size
    ("Structure and size", "Lot-matched or nothing",
     "Sell a stock call only when you hold at least one full lot of the shares and being assigned is the plan. "
     "Otherwise use a GTT sell order."),
    ("Structure and size", "No standalone stock calls",
     "Far-OTM Nifty weekly calls are allowed as a minority leg, outside event weeks."),
    ("Structure and size", "Maximum 2 lots per underlying, in any strikes",
     "A new strike requires closing an old one: roll, never stack."),
    ("Structure and size", "New strike listed beyond your short = close or roll that session",
     "The exchange is telling you the buffer is gone."),
    ("Structure and size", "Book at 50–60% decay", "Do not hold for the last rupees."),
    ("Structure and size", "Options capital cap about ₹35L",
     "Excess capital goes to the equity, liquid-fund or gold book. Efficiency fell to 0.75% a month above ₹40L."),
    # Events
    ("Events", "Pre-results: half size, puts only",
     "Only on names you want to own at that strike. Decide in advance whether to hold through or close the day "
     "before."),
    ("Events", "No new shorts within 5 sessions after a results gap", ""),
    ("Events", "Skip far calls in known event weeks",
     "Budget, election results, Fed/RBI decisions, US CPI on an expiry day."),
    ("Events", "Anything carried through an event becomes a spread: buy the wing",
     "The wing is a stop that cannot be whipsawed."),
    # Stops and loss limits
    ("Stops and loss limits", "Monthly stop: month-to-date loss of 3.5% of capital (about ₹1.05L)",
     "Flatten everything; no new positions until the 1st."),
    ("Stops and loss limits", "Per-name ceiling about ₹1.5L (your previous worst month)",
     "Hit it and that name goes flat."),
    ("Stops and loss limits", "Close stock options before expiry week",
     "Avoids physical-delivery margin and forced square-off."),
    ("Stops and loss limits", "200-day moving average broken = stop-loss for any trade",
     "If the underlying closes below its 200 DMA (above it, for a bearish position), exit or roll the trade the "
     "next session. No averaging down, no waiting for a bounce. For a long-term holding the same break is the "
     "prompt to re-read the thesis (exit framework)."),
    # Put selling
    ("Put selling", "Strike must be a price from your buy list", "Not a delta picked from the chain."),
    ("Put selling", "Maximum two names per sector at a time", "Four IT puts are one trade."),
    ("Put selling", "Cap total put exposure",
     "Total strike × quantity across open puts must not exceed the capital you are willing to see converted into "
     "stock after a 20% sector month."),
    # Books and rebuilding
    ("Books and rebuilding", "No options on anything held in a long-term account",
     "Keep the books physically and in the record separate."),
    ("Books and rebuilding", "Rebuild: half size, index puts only, for two months",
     "Return to normal size only after two positive months at half size."),
    ("Books and rebuilding", "Measure monthly",
     "Premium per ₹1L of margin, split by index vs stock and pre-results vs normal."),
]

DEFAULT_EXAMPLES = [
    ("The Wheel",
     "A four-step income cycle on one stock you are happy to own. Lot-matched by construction, so there is never "
     "a naked call leg.",
     "Sell a put at a price you would buy at (TCS, lot 225: say 2200 PE for ₹30). If it expires, keep the "
     "premium and repeat.\n"
     "Get assigned: buy 225 shares at ₹2,200; effective cost ₹2,170.\n"
     "Sell a covered call at or above cost (say 2300 CE).\n"
     "Get called away at ₹2,300: about ₹155 a share including premiums. Then start again at step 1.",
     "Only on stocks from your buy list, at buy-list prices. The covered call must match the lot you hold."),
    ("The Collar",
     "Own the shares, buy a put below (the floor) and sell a call above (the cap). Locks a range for an event "
     "such as results.",
     "Hold the shares (PI: 400 @ ₹2,167.54).\n"
     "Buy the Feb 1200 PE — the floor.\n"
     "Sell the Feb 1500 CE on one lot of 225 shares — the cap that pays for the floor.\n"
     "Illustrative result with a ₹30 net cost: worst about −₹28K, best about +₹40K on those 225 shares, "
     "whatever the results show.",
     "Use for a specific event, not as a permanent income trade. The call side must stay lot-matched."),
    ("Pledging Collateral",
     "Pledge long-term shares and a liquid fund (such as LIQUIDBEES) to get F&O margin without selling them.",
     "At least 50% of F&O margin must be cash or cash-equivalent; a pledged liquid fund counts and earns about "
     "6–7%.\n"
     "Unpledging needs free margin, not cash: with open positions you can only unpledge the surplus.\n"
     "MTM losses and buybacks need real cash in the ledger: keep 10–15% of deployed margin as cash.",
     "Pledged stock collateral shrinks when the stock falls — exactly when your puts need more margin."),
]

DEFAULT_CHECKLIST = [
    ("Before any option trade", "Is the quantity a whole multiple of the lot I hold (for calls) or am willing to "
                                "buy (for puts)?", "Yes"),
    ("Before any option trade", "Is the put strike a price on my buy list?", "Yes"),
    ("Before any option trade", "Will this keep me at 2 lots or fewer on this underlying?", "Yes"),
    ("Before any option trade", "Is there a results date, Budget, election, Fed/RBI or CPI event before expiry?",
     "No"),
    ("Before any option trade", "Have I written the stop (premium, spot and new-strike triggers) before entering?",
     "Yes"),
    ("Before any option trade", "Is the maximum loss inside my per-name and monthly limits?", "Yes"),
    ("Before any option trade", "Is the underlying trading above its 200-day moving average (below it, for a "
                                "bearish trade)?", "Yes"),
    ("Before any option trade", "Would I place this exact trade on a stock I had never traded before?", "Yes"),
    ("The first 48 hours after a shock", "Do not trade at a locked circuit.", ""),
    ("The first 48 hours after a shock", "Write down what happened and which box it is: price fear, earnings fall "
                                         "or thesis event.", ""),
    ("The first 48 hours after a shock", "List the facts still missing (call commentary, root-cause report, "
                                         "regulator statement).", ""),
    ("The first 48 hours after a shock", "Write the rule for the position.", ""),
    ("The first 48 hours after a shock", "Trade it the next session, not today.", ""),
    ("Thesis template (every long-term holding)", "Why I own it (one or two lines)", ""),
    ("Thesis template (every long-term holding)", "Kill criteria (3–4 measurable items)", ""),
    ("Thesis template (every long-term holding)", "Buy levels and the fall type each assumes", ""),
    ("Thesis template (every long-term holding)", "Maximum size (rupees and % of equity)", ""),
    ("Thesis template (every long-term holding)", "Review trigger (% drawdown) and next results date", ""),
]

# (section, topic, lesson) — lessons consolidated from "Trading and Investing Learnings, Dec 2026"
PDF_NOTES = [
    ("Record at a glance", "Options book Dec 2018 – Sep 2026",
     "94 months: 249% cumulative (compounded, after brokerage and tax), CAGR 15.32%. 6 of 94 months negative "
     "(94% positive). Worst month to Sep 2026 −7.22% (Apr 2025, −₹1.44L). Positive in both crashes: Mar 2020 "
     "+1.94% (Nifty −23%), Mar 2026 +2.40% (Nifty −11%). Same window: Nifty 8.71%, Gold BEES 18.75%, NASDAQ "
     "15.98% CAGR."),
    ("Record at a glance", "FY27 so far (Apr–Nov 2026)",
     "Apr–Oct averaged about 1.9% a month; Nov 2026 was −12.96% (−₹3,88,745) and erased eight months: Apr–Nov "
     "total ₹4,979 (0.03%). One bad month moved the long-run CAGR from about 15.3% to roughly 14% — it did not "
     "break the strategy; it showed that the size of a blow-up scales with the aggression used to chase 2% a "
     "month. The record was built at about 1.35% a month."),
    ("Record at a glance", "Capacity ceiling around ₹35L",
     "₹40L+ capital (Jul-25 to Feb-26) averaged 0.75% a month; ₹25–38L (Mar-26 to Sep-26) 1.85%; ₹30–35L "
     "(H1 2024) 2.28%. At ₹55L you made fewer rupees than at ₹28L."),
    ("What I do well", "Consistency",
     "94% positive months over nine years, and profits in both the 2020 and 2026 crashes."),
    ("What I do well", "Holding a pre-committed level",
     "The TCS ₹2,000 order was held 'no matter what' while the stock ran 25% away. The hardest discipline and the "
     "one that works."),
    ("What I do well", "Conviction where the facts support it", "LTTS was held through doubt and rose about 43%."),
    ("What I do well", "Taking losses the same day",
     "The November Divi's losses were booked rather than hoped away."),
    ("What I do well", "Honest post-mortems",
     "Wrote the Divi's lesson (quantity must match the lot) and applied it immediately to ICICI."),
    ("What I do well", "Self-awareness", "Asked whether a trade was driven by anger. Most traders skip that question."),
    ("Post-mortem: Divi's (Aug–Nov 2026)", "What happened",
     "Q2 FY27 profit about 50% above estimates, record 42.6% operating margin; the stock gapped from about "
     "₹10,320 to ₹11,824 in two sessions. Aug–Oct options +₹17,075; November event −₹4,50,500; all Divi's "
     "options −₹4,33,425; 50 shares +₹3,98,236; net −₹35,190. The November event cost about 80 months of the "
     "income this trade produced. Peak short calls about 1,100 shares against 50 held — 22 times the holding."),
    ("Post-mortem: Divi's (Aug–Nov 2026)", "Lessons",
     "1) Never sell stock calls without holding the same quantity. 2) When a short is stuck, roll it; never add "
     "lots. 3) A results re-rating can keep a stock 'overbought' for weeks; RSI above 80 is not a sell signal in "
     "that setting. 4) Keep long-term holdings out of the options book: the calls consumed the entire gain on a "
     "10–20 year holding."),
    ("Post-mortem: PI Industries (Nov–Dec 2026)", "What happened",
     "Q2 FY27: revenue −9%, EBITDA margin 14% (from 29%), PAT −70%. Lower circuits, an add of 20 @ ₹1,858.9 at "
     "a circuit, MSCI exclusion, BofA and Citi downgrades, and Kumiai guiding Axeev sales about 60% lower — a "
     "structural price reset after loss of exclusivity. Shares now 400 @ ₹2,167.54. Jan put structure built by "
     "selling lower strikes as each went in the money; the protection bought kept the loss capped."),
    ("Post-mortem: PI Industries (Nov–Dec 2026)", "Lessons",
     "1) Classify the fall before buying: TCS fell with flat earnings (price fear); PI fell with earnings down "
     "56–76% (earnings fall). The 'buy extreme fear' rule only fits the first. 2) The ₹1,700/1,650/1,600 adds "
     "were price-only adds into an earnings fall. 3) 'Sell one strike lower' on puts is the same reflex as 'one "
     "strike higher' on calls. 4) The pyroxasulfone patent risk was public years earlier; a written thesis with "
     "kill criteria would have flagged it."),
    ("Post-mortem: eMudhra (Oct 2026)", "What happened",
     "Weak private keys on eight intermediate certificates; browsers blocked them, Google and Mozilla pulled "
     "trust in a root, and the stock fell about 34% in three sessions. The position grew 100 → 300 → 320 shares "
     "(average about ₹499); the add ladder was revised four times in six sessions, each time to the day's "
     "circuit price."),
    ("Post-mortem: eMudhra (Oct 2026)", "Lessons",
     "1) For a thesis event, wait for the facts (root-cause report, revenue exposure) before adding. 2) A circuit "
     "is a frozen queue, not a price. 3) Levels change only on new information, never because the price moved."),
    ("What worked: TCS, LTTS, ICICI", "TCS (Sep–Dec 2026)",
     "Fell 35% with flat earnings, PE near 14x, dividend yield over 5%. The ₹2,000 level was set in advance and "
     "held; the stock rose from about ₹2,075 to about ₹2,700. Price fear on an intact business is the setup the "
     "contrarian style was built for: pre-commit levels, then do nothing."),
    ("What worked: TCS, LTTS, ICICI", "LTTS",
     "Held with conviction from about ₹3,293 to about ₹4,700 (+43%). Zero exit signals fired; the only open "
     "question is position size after the rally."),
    ("What worked: TCS, LTTS, ICICI", "ICICI",
     "Chose not to sell a 700-share call lot against 250 shares — the Divi's lesson applied correctly."),
    ("Recurring mistake patterns", "1. Adding while the move is still in progress",
     "Before new information. eMudhra crash day; PI at circuit; Divi's 1 → 6 lots."),
    ("Recurring mistake patterns", "2. Buying at lower circuits", "eMudhra, PI."),
    ("Recurring mistake patterns", "3. Moving pre-set levels after the fact", "eMudhra ladder revised four times."),
    ("Recurring mistake patterns", "4. Size drifting away from the written plan",
     "eMudhra 50–75 planned → 320; PI ₹2L budget → 400 shares; Divi's 22x."),
    ("Recurring mistake patterns", "5. Applying the 'extreme fear' rule to the wrong kind of fall",
     "PI (earnings collapse), eMudhra (trust failure)."),
    ("Recurring mistake patterns", "6. Shorting calls into a fundamental re-rating", "Divi's after a 50% profit beat."),
    ("Recurring mistake patterns", "7. Option lot not matching the holding",
     "Divi's 50 vs lot 100; ICICI 250 vs 700 (avoided)."),
    ("Recurring mistake patterns", "8. Adding strikes instead of rolling when stuck",
     "Divi's calls (upwards), PI puts (downwards)."),
    ("Recurring mistake patterns", "9. Chasing 2% a month instead of the 1.35% that built the record",
     "Aggressive sizing in 2025–26."),
    ("Recurring mistake patterns", "The common root",
     "Every pattern happens in the gap between a shock and the next piece of information, when the price is "
     "moving and the facts have not arrived. The edge comes from pre-committed rules executed calmly; the losses "
     "come from improvising inside that gap. Fix: a mechanical pause — when something gaps, first write the rule; "
     "a day later, trade it."),
    ("Long-term investing rules", "1. Classify the fall",
     "Price fear (earnings stable, multiple down): buy the ladder. Earnings fall: no add until one margin-stable "
     "quarter. Thesis event (trust, patent, regulation): no add until the facts are published. Write the box name "
     "next to the order."),
    ("Long-term investing rules", "2. No order at a locked circuit",
     "Act only on a session where the stock trades freely for at least an hour."),
    ("Long-term investing rules", "3. 48-hour rule",
     "No second add within two sessions of the first unless a pre-written non-price trigger fires."),
    ("Long-term investing rules", "4. Levels change only on information",
     "One re-price per event, never because the stock moved."),
    ("Long-term investing rules", "5. Hard caps in rupees per name and per bucket",
     "Single small and mid caps together: 5–8% of equity. Changing a cap is a weekend decision with a written "
     "reason."),
    ("Long-term investing rules", "Where to own what",
     "Core: large caps you understand, bought on fear (the TCS pattern). Mid and small caps: through an index ETF "
     "(MOM100 has a 15-year record; MID150BEES is the most liquid Midcap 150). Single mid or small caps: small "
     "satellites only, each with a written thesis and kill criteria."),
    ("Exit framework", "Sell when the thesis breaks, not when the price falls",
     "Signals: 1) moat breaks (patent expiry, regulator change, competitor taking share on price); 2) earnings "
     "down 2+ years; 3) ROCE below 12–15% and staying there; 4) management credibility breaks (guidance misses, "
     "accounting surprises, promoter selling or pledging); 5) bad capital allocation; 6) concentration or "
     "opportunity cost."),
    ("Exit framework", "Drawdown review",
     "Down 25–30% from cost or peak: re-read the thesis and record which signals fired. None fired: hold, and add "
     "if valuation allows (TCS, LTTS). One or more fired: reduce by a third to a half; sell the rest if the next "
     "quarter confirms (PI had signals 1, 2 and 4 live). Test at each review: with this money in cash today, "
     "would I buy this stock at this price?"),
    ("Exit framework", "200-day moving average",
     "For trades, a break of the 200 DMA is the stop-loss (see Option selling rules). For a 7–10 year holding, "
     "price is a prompt to check the thesis, not a verdict."),
    ("Strategy edge", "Who wins in F&O",
     "SEBI's studies found about 90% of individual F&O traders lost money, mostly option buyers. Index options "
     "carry a volatility risk premium: sellers are paid for crash risk that mostly does not arrive, at the cost of "
     "occasional sharp drawdowns."),
    ("Strategy edge", "Win rate is not the measure",
     "A strategy that wins 90% of the time usually earns a small amount and occasionally loses a large one. Judge "
     "by expectancy: win rate × average win − loss rate × average loss, after costs."),
    ("Strategy edge", "In-the-money spreads",
     "Both legs are mostly intrinsic value, so there is little premium to harvest (PI Jan: buy 1600 PE / sell "
     "1400 PE for ₹180.5, max value ₹200 — high chance of ₹4,388 against a ₹40,613 maximum loss). Fair both "
     "ways; useful for hedging or a directional view, not an income strategy."),
    ("Tax notes (confirm with your CA)", "Options P&L",
     "Non-speculative business income, taxed at the slab rate. A net F&O business loss can generally be set off "
     "against other income except salary in the same year, including capital gains."),
    ("Tax notes (confirm with your CA)", "Equity gains",
     "Listed equity held over 12 months: LTCG at 12.5% above ₹1.25L per person per year — spreading sales across "
     "financial years uses the exemption more than once. Demat shares are sold first-in, first-out for tax lots."),
    ("Tax notes (confirm with your CA)", "Hedges and records",
     "Futures profit is business income while share losses are capital losses, so a hedge can leave one side "
     "taxed and the other side's loss not fully usable. Record the Divi's shares (+₹3,98,236 LTCG) in the equity "
     "book and the Divi's options (−₹4,33,425) in the options book, with a memo line linking them."),
]


# ------------------------------------------- v3 content: stock put timing --
_V3_DATE = dt.date(2026, 12, 25)
V3_SECTION = "Stock put timing"

DEFAULT_STATES = [
    ("At a 52-week or all-time high, at resistance, calm market", "Premiums thin, little room left",
     "Skip, or only very far out of the money"),
    ("Above a rising 200 DMA, pulled back 5–12% to support", "Dip to the 50 DMA or a prior breakout level",
     "Best. Trend still with you, richer premium, strike below a real floor"),
    ("Just back above the 200 DMA after building a base", "Two closes back above it, floor already tested",
     "Good. An early, confirmed trend"),
    ("Below a falling 200 DMA", "Reliance now, PI in November",
     "Skip. Only exception: a price-fear fall (business intact, like TCS at ₹2,000) where the floor has already "
     "held a test. Even then use half size or a bull put spread"),
]

STOCK_PUT_CHECKLIST = "Before any stock put"
DEFAULT_STOCK_PUT_CHECKS = [
    (STOCK_PUT_CHECKLIST, "Trend: is the price above the 200 DMA, with the 200 DMA flat or rising (or two closes "
                          "back above it)?", "Yes"),
    (STOCK_PUT_CHECKLIST, "Location: is it 5–12% below the recent high, near support — not at a high or at "
                          "resistance?", "Yes"),
    (STOCK_PUT_CHECKLIST, "Strike: is it below a support level you'd genuinely buy at (usually 6–10% out of the "
                          "money for a monthly large-cap put)?", "Yes"),
    (STOCK_PUT_CHECKLIST, "Option prices: are they higher than usual for this stock (often after a market-wide dip "
                          "when the business hasn't changed)?", "Yes"),
    (STOCK_PUT_CHECKLIST, "Calendar: no results inside the expiry (or half size if there are), not within 5 sessions "
                          "of a results gap, and no Budget or RBI decision in the window?", "Yes"),
    (STOCK_PUT_CHECKLIST, "Business: none of the exit signals fired — and if it fell, is the fall type price fear?",
     "Yes"),
    (STOCK_PUT_CHECKLIST, "Size: at most 2 lots per name and 2 names per sector, and does assignment fit your "
                          "per-name cap (counting what you already hold)?", "Yes"),
    (STOCK_PUT_CHECKLIST, "If all seven pass: sell at the start of the monthly series, about four weeks out, and buy "
                          "it back at 50–60% decay.", ""),
]

V3_NOTES = [
    ("The sweet spot",
     "A pullback inside an uptrend sits between the two places to avoid. Not at its highs (thin premium, nowhere "
     "left to run) and not below a falling 200 DMA (the trend is against you). You want it trending up but having "
     "just dipped toward support, ideally while option prices are elevated because of general market nervousness."),
    ("When all seven checks pass",
     "Sell at the start of the monthly series, about four weeks out, and buy it back at 50–60% decay."),
    ("What this means right now (Dec 2026)",
     "Almost every large cap on the screens is at or below its 200 DMA: Reliance, Infosys, NTPC, Bajaj Auto, Maruti, "
     "Bharti, TCS. When the whole market is like that, very few stocks pass the trend check — that's normal. In "
     "phases like this the right tool is the index put: diversified, no single-stock gap risk. That matches the "
     "January index-only plan. Stock puts come back as names get back above their 200 DMAs, and the first ones to "
     "do it after results are usually the best candidates."),
    ("Reliance plan",
     "The earliest good moment is a few sessions after its Q3 results, if ₹1,160 has held. Two closes back above "
     "~₹1,300 would make it a clean trade."),
    ("200 DMA tracker",
     "The Investment Book's 200 DMA tracker shows a put-ready column (above the 200 DMA, % below the 52-week high, "
     "next results date) and two scan tables — pullback in an uptrend, and just back above the 200 DMA — so the "
     "checklist can be scanned in seconds each evening."),
]


def default_states() -> pd.DataFrame:
    return pd.DataFrame(DEFAULT_STATES, columns=STATE_COLUMNS)


def default_rules() -> pd.DataFrame:
    return pd.DataFrame(DEFAULT_RULES, columns=RULE_COLUMNS)


def default_examples() -> pd.DataFrame:
    return pd.DataFrame(DEFAULT_EXAMPLES, columns=EXAMPLE_COLUMNS)


def default_checklist() -> pd.DataFrame:
    return pd.DataFrame(DEFAULT_CHECKLIST, columns=CHECK_COLUMNS)


def pdf_notes() -> pd.DataFrame:
    df = pd.DataFrame(PDF_NOTES, columns=["section", "topic", "lesson"])
    df.insert(0, "date", pd.Timestamp(_PDF_DATE))
    return df[NOTE_COLUMNS]


def upgrade_learnings(frames: dict, seed: int) -> tuple[dict, int]:
    """Bring an owner's learnings up to SEED_VERSION.

    `frames` maps frame name -> stored frame (or None). Returns the frames to save and the new
    seed number. Nothing the owner typed is removed: missing collections get their defaults, and
    lessons are appended only when the same topic+lesson is not already there."""
    out: dict = {}
    if seed < 1:
        if frames.get("learnings") is None:
            out["learnings"] = default_tiers()
        if frames.get("learning_notes") is None:
            out["learning_notes"] = default_notes()
    if seed < 2:
        if frames.get("learning_rules") is None:
            out["learning_rules"] = default_rules()
        if frames.get("learning_examples") is None:
            out["learning_examples"] = default_examples()
        if frames.get("learning_checklist") is None:
            out["learning_checklist"] = default_checklist()
        notes = out.get("learning_notes", frames.get("learning_notes"))
        notes = clean_notes(notes)
        v1_topics = {t for t, _ in DEFAULT_NOTES}
        blank = (notes["section"] == "") & notes["topic"].isin(v1_topics)
        notes.loc[blank, "section"] = V1_SECTION
        have = set(zip(notes["topic"], notes["lesson"]))
        extra = pdf_notes()
        extra = extra[[(t, l) not in have for t, l in zip(extra["topic"], extra["lesson"])]]
        out["learning_notes"] = clean_notes(pd.concat([extra, notes], ignore_index=True))
    if seed < 3:
        if frames.get("learning_states") is None:
            out["learning_states"] = default_states()
        checks = out.get("learning_checklist", frames.get("learning_checklist"))
        checks = clean_text_table(checks, CHECK_COLUMNS)
        if not (checks["checklist"] == STOCK_PUT_CHECKLIST).any():
            add = pd.DataFrame(DEFAULT_STOCK_PUT_CHECKS, columns=CHECK_COLUMNS)
            # put the stock-put checklist right after "Before any option trade"
            opt = checks.index[checks["checklist"] == "Before any option trade"]
            cut = int(opt[-1]) + 1 if len(opt) else 0
            checks = pd.concat([checks.iloc[:cut], add, checks.iloc[cut:]], ignore_index=True)
            out["learning_checklist"] = checks
        notes = clean_notes(out.get("learning_notes", frames.get("learning_notes")))
        have = set(zip(notes["topic"], notes["lesson"]))
        extra = pd.DataFrame([{"date": pd.Timestamp(_V3_DATE), "section": V3_SECTION, "topic": t, "lesson": l}
                              for t, l in V3_NOTES if (t, l) not in have])
        if not extra.empty:
            out["learning_notes"] = clean_notes(pd.concat([extra, notes], ignore_index=True))
    return out, max(seed, SEED_VERSION)


__all__ = [
    "TIER_COLUMNS", "TIER_HEADERS", "NOTE_COLUMNS", "NOTE_HEADERS", "RULE_COLUMNS", "RULE_HEADERS",
    "EXAMPLE_COLUMNS", "EXAMPLE_HEADERS", "CHECK_COLUMNS", "CHECK_HEADERS", "SEED_VERSION",
    "STATE_COLUMNS", "STATE_HEADERS", "V3_SECTION", "STOCK_PUT_CHECKLIST", "default_states",
    "default_tiers", "default_notes", "default_rules", "default_examples", "default_checklist", "pdf_notes",
    "clean_tiers", "clean_notes", "clean_text_table", "add_note", "markdown_table", "upgrade_learnings",
]
