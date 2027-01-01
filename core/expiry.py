"""NSE monthly F&O expiry dates and trading-session counts.

NSE monthly stock and index options expire on the **last Tuesday** of the month; when that day is a
trading holiday the expiry moves to the previous trading day (NSE circulars, in force since
September 2025).

Holidays: the official NSE list for the years in ``NSE_HOLIDAYS`` (2027: NSE circular
NSE/FAOP/78112, 22-Dec-2026). For years not listed, only the fixed-date national holidays are
known, so an expiry or session count can be a day out until that year's list is added here —
NSE publishes it every December.
"""

from __future__ import annotations

import datetime as dt

# Weekday trading holidays (equity and equity derivatives).
NSE_HOLIDAYS: dict[int, set[dt.date]] = {
    2027: {dt.date(2027, 1, 26),   # Republic Day
           dt.date(2027, 3, 10),   # Id-ul-Fitr (Ramzan Eid)
           dt.date(2027, 3, 22),   # Holi
           dt.date(2027, 3, 26),   # Good Friday
           dt.date(2027, 4, 14),   # Dr. Babasaheb Ambedkar Jayanti
           dt.date(2027, 4, 15),   # Shri Ram Navami
           dt.date(2027, 4, 19),   # Shri Mahavir Jayanti
           dt.date(2027, 5, 17),   # Bakri Id
           dt.date(2027, 6, 16),   # Muharram
           dt.date(2027, 10, 29)}, # Diwali Laxmi Pujan (Muhurat session only)
}
FIXED_HOLIDAYS = ((1, 26), (5, 1), (8, 15), (10, 2), (12, 25))   # always closed when on a weekday


def is_holiday(d: dt.date) -> bool:
    if d.year in NSE_HOLIDAYS:
        return d in NSE_HOLIDAYS[d.year]
    return (d.month, d.day) in FIXED_HOLIDAYS


def is_trading_day(d: dt.date) -> bool:
    return d.weekday() < 5 and not is_holiday(d)


def monthly_expiry(year: int, month: int) -> dt.date:
    """Last Tuesday of the month, moved back to the previous trading day when it is a holiday."""
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    d = nxt - dt.timedelta(days=1)
    while d.weekday() != 1:              # Tuesday
        d -= dt.timedelta(days=1)
    while not is_trading_day(d):
        d -= dt.timedelta(days=1)
    return d


def _add_months(year: int, month: int, k: int) -> tuple[int, int]:
    m = month - 1 + k
    return year + m // 12, m % 12 + 1


def upcoming_expiries(today: dt.date, n: int = 3) -> list[dt.date]:
    """The next n monthly expiries on or after today (an expiry day still counts as live)."""
    out: list[dt.date] = []
    k = 0
    while len(out) < n:
        y, m = _add_months(today.year, today.month, k)
        e = monthly_expiry(y, m)
        if e >= today:
            out.append(e)
        k += 1
    return out


def next_month_expiry(today: dt.date) -> dt.date:
    """The expiry in the next calendar month (in December: the January contract)."""
    y, m = _add_months(today.year, today.month, 1)
    return monthly_expiry(y, m)


def current_month_expiry(today: dt.date) -> dt.date:
    """The nearest monthly expiry still live (on or after today) — the current-month contract. After this
    month's expiry day it is next month's."""
    return upcoming_expiries(today, 1)[0]


def sync_months(today: dt.date) -> list[dt.date]:
    """The three monthly contracts NSE lists for stock options (current, next, far) — what the daily
    option-price sync fetches."""
    return upcoming_expiries(today, 3)


def default_months(today: dt.date) -> list[dt.date]:
    """Next month and the month after (in December: January and February) — what the scans show."""
    nxt = next_month_expiry(today)
    y, m = _add_months(nxt.year, nxt.month, 1)
    return [nxt, monthly_expiry(y, m)]


def sessions_until(today: dt.date, expiry: dt.date) -> int:
    """Trading sessions after today up to and including expiry day (the scan runs after the close)."""
    n, d = 0, today + dt.timedelta(days=1)
    while d <= expiry:
        n += is_trading_day(d)
        d += dt.timedelta(days=1)
    return n


def label(expiry: dt.date, today: dt.date) -> str:
    return f"{expiry:%b-%Y} · expires {expiry:%a %d-%b} · {sessions_until(today, expiry)} sessions"


__all__ = ["NSE_HOLIDAYS", "is_trading_day", "monthly_expiry", "upcoming_expiries", "next_month_expiry",
           "default_months", "current_month_expiry", "sync_months",
           "sessions_until", "label"]
