"""Learnings: a personal, growing record of trading lessons.

Two per-owner frames (encrypted at rest like every other frame):

* ``learnings``       — strategy tiers: ``tier | strategies | why | fit``
* ``learning_notes``  — dated lessons: ``date | topic | lesson``

Both start with the default content below the first time an owner opens the
page; after that every row can be changed, deleted or added to.
"""

from __future__ import annotations

import datetime as dt

import pandas as pd

TIER_COLUMNS = ["tier", "strategies", "why", "fit"]
TIER_HEADERS = {"tier": "Tier", "strategies": "Strategies", "why": "Why", "fit": "Fit for you"}
NOTE_COLUMNS = ["date", "topic", "lesson"]
NOTE_HEADERS = {"date": "Date", "topic": "Topic", "lesson": "Lesson"}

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


def default_notes() -> pd.DataFrame:
    df = pd.DataFrame(DEFAULT_NOTES, columns=["topic", "lesson"])
    df.insert(0, "date", pd.Timestamp(_SEED_DATE))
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
        return pd.DataFrame({"date": pd.Series(dtype="datetime64[ns]"), "topic": pd.Series(dtype=str),
                             "lesson": pd.Series(dtype=str)})
    out = pd.DataFrame(index=df.index)
    out["date"] = pd.to_datetime(df["date"] if "date" in df.columns else pd.NaT, errors="coerce")
    out["topic"] = df["topic"].map(_text) if "topic" in df.columns else ""
    out["lesson"] = df["lesson"].map(_text) if "lesson" in df.columns else ""
    out = out[(out["topic"] != "") | (out["lesson"] != "")]
    # newest first; rows of the same day keep the order they were written in
    out = out.reset_index(drop=True)
    out["_pos"] = range(len(out))
    out = out.sort_values(["date", "_pos"], ascending=[False, True], na_position="last").drop(columns="_pos")
    return out.reset_index(drop=True)


def add_note(notes: pd.DataFrame | None, topic: str, lesson: str, when: dt.date | None = None) -> pd.DataFrame:
    row = pd.DataFrame([{"date": pd.Timestamp(when or dt.date.today()), "topic": _text(topic),
                         "lesson": _text(lesson)}])
    base = clean_notes(notes)
    return clean_notes(pd.concat([row, base], ignore_index=True))


def markdown_table(df: pd.DataFrame, headers: dict[str, str]) -> str:
    """Readable wrapped table (st.markdown) — pipes and newlines escaped so cells stay intact."""
    cols = [c for c in headers if c in df.columns]

    def cell(v) -> str:
        if isinstance(v, pd.Timestamp):
            return "" if pd.isna(v) else v.strftime("%d-%b-%y")
        return _text(v).replace("|", "\\|").replace("\n", "<br>")

    lines = ["| " + " | ".join(headers[c] for c in cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join(cell(r[c]) for c in cols) + " |")
    return "\n".join(lines)


__all__ = [
    "TIER_COLUMNS", "TIER_HEADERS", "NOTE_COLUMNS", "NOTE_HEADERS",
    "default_tiers", "default_notes", "clean_tiers", "clean_notes", "add_note", "markdown_table",
]
