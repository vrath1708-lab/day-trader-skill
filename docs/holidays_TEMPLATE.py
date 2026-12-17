"""Template for adding a year of NSE/BSE holidays. NOT imported by any tool.

TODO (you, from the official circulars only; never guess a date):
1. Find the NSE circular "Trading holidays for the calendar year YYYY"
   (nseindia.com > Resources > Exchange communication > Holidays) and the
   matching BSE notice, plus the clearing (settlement) holiday circulars.
2. Copy the dates below into market_calendar_data.py as
   _TRADING_HOLIDAYS_YYYY and _SETTLEMENT_HOLIDAYS_YYYY, in date order,
   one "YYYY-MM-DD": "Name" pair per line. List only weekday trading
   holidays; settlement holidays may include weekends.
3. In INDIA_CALENDARS, for both NSE and BSE: add YYYY to calendar_years,
   merge the new dicts into holidays and settlement_holidays, and add a
   calendar_sources["YYYY"] entry with verified_on and the circular URLs.
4. Run: python3 -m unittest tests.test_calendar_data
   (validate_calendar checks the format, years, weekends, order,
   duplicates and sources; it cannot check that a date is right.)
"""

YEAR = None  # TODO: e.g. 2027, once the official circular is out

TRADING_HOLIDAYS = {
    # "YYYY-MM-DD": "Holiday name as written in the circular",
}

SETTLEMENT_HOLIDAYS = {
    # "YYYY-MM-DD": "Holiday name as written in the circular",
}

SOURCES = {
    "verified_on": None,   # TODO: the date you checked the circulars
    "trading": [],         # TODO: NSE and BSE circular URLs
    "settlement": [],      # TODO: clearing holiday circular URLs
}
