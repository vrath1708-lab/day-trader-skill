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
        "calendar_years": (2026,),
        "holiday_calendar_available": True,
        "holidays": dict(_TRADING_HOLIDAYS_2026),
        "settlement_holidays": dict(_SETTLEMENT_HOLIDAYS_2026),
        "special_sessions": _NSE_SPECIAL_SESSIONS_2026,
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
