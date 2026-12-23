"""Exchange-published Indian equity trading and settlement calendars."""

_TRADING_HOLIDAYS_2026 = {
    "2026-01-15": "Municipal Corporation Election in Maharashtra",
    "2026-01-26": "Republic Day",
    "2026-03-03": "Holi",
    "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id",
    "2026-06-26": "Muharram",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-10": "Diwali Balipratipada",
    "2026-11-24": "Prakash Gurpurb Sri Guru Nanak Dev",
    "2026-12-25": "Christmas",
}

_SETTLEMENT_HOLIDAYS_2026 = {
    "2026-01-15": "Municipal Corporation Election in Maharashtra",
    "2026-01-26": "Republic Day",
    "2026-02-15": "Mahashivratri",
    "2026-02-19": "Chhatrapati Shivaji Maharaj Jayanti",
    "2026-03-03": "Holi (Second Day)",
    "2026-03-19": "Gudi Padwa",
    "2026-03-21": "Ramzan-Id (Id-Ul-Fitra)",
    "2026-03-26": "Ram Navami",
    "2026-03-31": "Mahavir Jayanti",
    "2026-04-01": "Annual Bank Closing",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Babasaheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Din / Buddha Pournima",
    "2026-05-28": "Bakri Id (Id-Uz-Zuha)",
    "2026-06-26": "Moharum",
    "2026-08-15": "Independence Day / Parsi New Year (Shahenshahi)",
    "2026-08-26": "Id-E-Milad",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussera",
    "2026-11-08": "Diwali Amavasya (Laxmi Pujan)",
    "2026-11-10": "Diwali (Bali Pratipada)",
    "2026-11-24": "Guru Nanak Jayanti",
    "2026-12-25": "Christmas",
}

# 2027 NSE trading holidays, from NSE circular NSE/CMTR/78111 (Capital Market
# Segment, 22 Dec 2026, circular ref. 173/2026), first supplied by the user and
# then checked against the official PDF on 23 Dec 2026. The F&O circular
# NSE/FAOP/78112 (ref. 179/2026) lists the same ten dates.
# Holidays falling on a weekend need no entry; the circular lists them as
# 2027-03-06 Mahashivratri (Sat), 2027-05-01 Maharashtra Day (Sat),
# 2027-08-15 Independence Day (Sun), 2027-09-04 Ganesh Chaturthi (Sat),
# 2027-10-02 Mahatma Gandhi Jayanti (Sat), 2027-10-09 Dussehra (Sat),
# 2027-10-30 Diwali-Balipratipada (Sat), 2027-11-14 Prakash Gurpurb Sri Guru
# Nanak Dev (Sun) and 2027-12-25 Christmas (Sat).
# 2027 settlement (clearing) holidays are NOT included: no clearing circular
# has been checked yet.
_TRADING_HOLIDAYS_2027 = {
    "2027-01-26": "Republic Day",
    "2027-03-10": "Id-Ul-Fitr",
    "2027-03-22": "Holi",
    "2027-03-26": "Good Friday",
    "2027-04-14": "Ambedkar Jayanti",
    "2027-04-15": "Shri Ram Navami",
    "2027-04-19": "Mahavir Jayanti",
    "2027-05-17": "Bakri Id",
    "2027-06-16": "Muharram",
    "2027-10-29": "Diwali Laxmi Pujan",
}

_NSE_SPECIAL_SESSIONS_2027 = {
    "2027-10-29": {
        "name": "Diwali Muhurat Trading",
        "trading_open": None,
        "trading_close": None,
        "source": "https://nsearchives.nseindia.in/content/circulars/CMTR78111.pdf",
        "note": ("Special session, timings to be announced by NSE: not a normal trading day, and the "
                 "tools do not model it. Add the timings here once NSE publishes them."),
    },
}

_NSE_SPECIAL_SESSIONS_2026 = {
    "2026-11-08": {
        "name": "Diwali Muhurat Trading",
        "trading_open": "14:20",
        "trading_close": "15:30",
        "source": "https://nsearchives.nseindia.com/content/circulars/CMTR76941.pdf",
        "note": "Special session, not regular hours; pre-open and auction phases are not modeled.",
    },
}

_BSE_SPECIAL_SESSIONS_2026 = {
    "2026-11-08": {
        "name": "Diwali Muhurat Trading",
        "trading_open": "14:20",
        "trading_close": "15:30",
        "source": "https://www.bseindia.com/downloads/UploadDocs/Notices/20261019-9/20261019-9.pdf",
        "note": "Special session, not regular hours; pre-open and auction phases are not modeled.",
    },
}

INDIA_CALENDARS = {
    "NSE": {
        "exchange": "NSE",
        "exchange_name": "NSE",
        "calendar_years": (2026, 2027),
        "holiday_calendar_available": True,
        "holidays": dict(_TRADING_HOLIDAYS_2026, **_TRADING_HOLIDAYS_2027),
        "settlement_holidays": dict(_SETTLEMENT_HOLIDAYS_2026),
        "special_sessions": dict(_NSE_SPECIAL_SESSIONS_2026, **_NSE_SPECIAL_SESSIONS_2027),
        "calendar_sources": {
            "2026": {
                "verified_on": "2026-12-15",
                "trading": [
                    "https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf",
                    "https://nsearchives.nseindia.com/content/circulars/CMTR72260.pdf",
                    "https://www.nseindia.com/resources/exchange-communication-holidays",
                ],
                "settlement": [
                    "https://nsearchives.nseindia.com/content/circulars/CMPT71904.pdf",
                    "https://nsearchives.nseindia.com/content/circulars/CMPT72278.pdf",
                ],
                "special_sessions": [
                    "https://nsearchives.nseindia.com/content/circulars/CMTR76941.pdf",
                ],
            },
            "2027": {
                "verified_on": "2026-12-23",
                "verified_by": "checked against the official NSE PDFs (CM and F&O segments)",
                "trading": ["https://nsearchives.nseindia.in/content/circulars/CMTR78111.pdf",
                            "https://nsearchives.nseindia.in/content/circulars/FAOP78112.pdf"],
                "settlement": [],
                "special_sessions": ["https://nsearchives.nseindia.in/content/circulars/CMTR78111.pdf"],
            },
        },
    },
    "BSE": {
        "exchange": "BSE",
        "exchange_name": "BSE",
        "calendar_years": (2026,),
        "holiday_calendar_available": True,
        "holidays": dict(_TRADING_HOLIDAYS_2026),
        "settlement_holidays": dict(_SETTLEMENT_HOLIDAYS_2026),
        "special_sessions": _BSE_SPECIAL_SESSIONS_2026,
        "calendar_sources": {
            "2026": {
                "verified_on": "2026-12-15",
                "trading": [
                    "https://www.bseindia.com/markets/MarketInfo/DispNewNoticesCirculars.aspx?page=20251212-8",
                    "https://www.bseindia.com/markets/MarketInfo/DispNewNoticesCirculars.aspx?page=20260112-8",
                ],
                "settlement": [
                    "https://www.bseindia.com/markets/MarketInfo/DispNewNoticesCirculars.aspx?page=20251224-1",
                    "https://www.bseindia.com/markets/MarketInfo/DispNewNoticesCirculars.aspx?page=20260109-66",
                ],
                "special_sessions": [
                    "https://www.bseindia.com/downloads/UploadDocs/Notices/20261019-9/20261019-9.pdf",
                ],
            },
        },
    },
}


def validate_calendar(calendar):
    """Return a list of problems with one exchange calendar; empty when it is clean.

    Checks only what can be checked without the circular itself: every date is
    a real ISO date in a year the calendar claims, trading holidays never fall
    on a weekend (exchanges list weekday closures only), each year has its
    sources recorded, and the claimed years match the dates present.
    Settlement holidays may fall on a weekend (banks list those too), so they
    are only checked for format and year.
    """
    import datetime as _dt
    problems = []
    name = calendar.get("exchange", "?")
    years = tuple(calendar.get("calendar_years") or ())
    if not years:
        problems.append("%s: no calendar_years" % name)
    for field in ("holidays", "settlement_holidays"):
        seen_years = set()
        for key, label in (calendar.get(field) or {}).items():
            try:
                day = _dt.date.fromisoformat(key)
            except (TypeError, ValueError):
                problems.append("%s %s: %r is not an ISO date" % (name, field, key))
                continue
            if day.isoformat() != key:
                problems.append("%s %s: %r is not written YYYY-MM-DD" % (name, field, key))
            if day.year not in years:
                problems.append("%s %s: %s is outside calendar_years %s" % (name, field, key, years))
            if field == "holidays" and day.weekday() >= 5:
                problems.append("%s holidays: %s (%s) falls on a weekend" % (name, key, label))
            if not str(label or "").strip():
                problems.append("%s %s: %s has no name" % (name, field, key))
            seen_years.add(day.year)
        if field == "holidays":
            for year in years:
                if year not in seen_years:
                    problems.append("%s holidays: none listed for %s" % (name, year))
    sources = calendar.get("calendar_sources") or {}
    for year in years:
        entry = sources.get(str(year)) or {}
        if not entry.get("trading"):
            problems.append("%s: no trading-holiday source recorded for %s" % (name, year))
        if not entry.get("verified_on"):
            problems.append("%s: no verified_on date for %s" % (name, year))
    return problems
