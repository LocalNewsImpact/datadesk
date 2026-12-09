"""Is this story a weather forecast?

Forecasts have no place to give: they cover a viewing area, not a town,
and a reviewer asked "where did this happen?" can only answer "no place".
On 2026-12-09, 56 of the 149 stories marked "No place in it" in the
geography queue were TV forecasts, and 40-odd more were still waiting.

The crawler labels a story `weather` only from bulletin-style headlines
("PM Weather Update For Thursday"), and these slip past it. Its content
type detector is the right long-term home for this; until it has it, the
review queues read the story here.

A forecast is caught one of two ways:

- A MARKER: a station's forecast branding in the headline ("First Alert:",
  "FIRST ALERT WEATHER:", "ALERT DAY:", "Joe's Blog:") or its opening
  ("Download the Free First Alert Weather App", "SEVERE WEATHER OUTLOOK").
  "First Alert 4" alone is not one: it is a St. Louis station's name and
  datelines all of its news.
- FORECAST LANGUAGE: the opening reads as a forecast -- highs, lows,
  "upper 80s", mph, gusts, fronts -- in more terms than a news story about
  the weather uses. "Power outages reported as storms push through" and
  "Tips to follow during Red Flag Warnings" stay; "Thursday brings
  southwesterly winds between 15 and 20 mph" goes.
- A FORECAST-SHAPED HEADLINE: when, and what the sky does, and nothing that
  makes it news ("Weekend begins with a freeze, ends with sunshine and 70s").
"""

from __future__ import annotations

import html
import re

#: How much of the story's opening is read.
OPENING_CHARS = 600

#: Words at least one of which every forecast uses, headline or opening. A
#: cheap first pass the database can run (a PostgreSQL regular expression:
#: no \\b, so the words are plain stems); only stories that pass are read
#: in full by `is_forecast`.
WEATHER_WORDS = (
    "alert|weather|forecast|temp|storm|rain|snow|shower|flurr|sleet|freez|frost|"
    "wintry|wind|gust|breez|sun|cloud|warm|cold|cool|chill|mild|humid|degree|mph|"
    "highs|lows|front|meteorolog|[0-9]0s"
)

#: A headline that is the station's forecast slot.
_TITLE_MARKERS = re.compile(
    r"""
      ^\W*first\s*alert\b(?!\s*4\b)       # "First Alert: ...", not the station name
    | \bfirst\s*alert\s+weather\b         # "FIRST ALERT WEATHER: ..."
    | \bfirst\s*alert\s+action\s+day\b
    | \b(action\s+)?alert\s+day\b         # KOAM "ALERT DAY:", KQ2 "ACTION ALERT DAY:"
    | \bweather\s+days?\b                 # "First Alert Weather Day(s)"
    | ^\W*joe[’']s\s+blog\b               # FOX4's meteorologist
    """,
    re.IGNORECASE | re.VERBOSE,
)

#: An opening that carries the forecast desk's own furniture.
_OPENING_MARKERS = re.compile(
    r"""
      first\s*alert\s+weather
    | first\s*alert\s+meteorolog
    | download\s+the\s+free\s+\w+(\s+\w+)?\s+weather\s+app
    | severe\s+weather\s+outlook
    | skywatch\s+weather\s+blog
    | storm\s*tracker
    | \balert\s+day\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

#: The vocabulary of a forecast. Each kind counts once, however often it
#: appears; a forecast uses many kinds, a news story about weather few.
_FORECAST_TERMS = [
    r"\bhighs?\b",
    r"\blows?\b(?! income| cost| prices?)",
    r"\b(upper|middle|mid|lower|low)[\s-]\d0s\b",
    r"\b\d{1,3}\s?(°|degrees)",
    r"\bmph\b",
    r"\bgust(s|ing|y)?\b",
    r"\b(cold|warm)\s+front\b",
    r"\bdew\s?points?\b",
    r"\bhumidity\b",
    r"\bpartly\s+(cloudy|sunny)\b",
    r"\b(mostly\s+)?(sunny|cloudy)\s+skies\b",
    r"\bchance(s)?\s+of\s+(rain|showers|storms|snow)\b",
    r"\b(rain|storm|shower)\s+chances\b",
    r"\bovernight\b",
    r"\bforecast\b",
    r"\b(wind|winter\s+weather|heat|frost|freeze)\s+(advisory|warning|watch)\b",
    r"\bwarming\s+trend\b",
    r"\bseasonal\s+average\b|\babove[\s-](normal|average)\b",
    r"\b(record[\s-])?(highs|lows)\b",
    r"\bthis\s+(morning|afternoon|evening)\b",
]
_FORECAST_PATTERNS = [re.compile(p, re.IGNORECASE) for p in _FORECAST_TERMS]
#: How many kinds of forecast term make an opening a forecast. Measured on
#: the 2026-12-09 queue: forecasts used up to 11, weather news at most 3.
FORECAST_TERMS_NEEDED = 4

#: A headline shaped like a forecast: when, and what the sky does, with
#: nothing that makes it a news story about weather. Catches the forecasts
#: that say little in their opening ("Weekend begins with a freeze, ends
#: with sunshine and 70s"); spares "Power outages reported as storms push
#: through" and "Homeowners urged to beware of roofing scams after storms".
_WHEN = re.compile(
    r"\b(today|tonight|tomorrow|this\s+(morning|afternoon|evening)|(this\s+|the\s+)?weekend|"
    r"(next\s+|this\s+|the\s+)?week(\s+ahead)?|(mon|tues|wednes|thurs|fri|satur|sun)day|"
    r"(morning|afternoon|night)\b)",
    re.IGNORECASE,
)
_SKY = re.compile(
    r"\b(storms?|thunderstorms?|rain|showers?|snow|flurries|sleet|freeze|frost|wintry|"
    r"sunny|sunshine|cloudy|clouds|breezy|windy|gusty|warm(th|er|ing)?|cold(er)?|cool(er)?|"
    r"chilly|mild|humid|temps|temperatures|\d0s|severe\s+weather)\b",
    re.IGNORECASE,
)
_WEATHER_NEWS = re.compile(
    r"\b(outages?|power|scams?|damage[sd]?|crash\w*|clos(e|ed|es|ing|ure)|lanes?|schools?|"
    r"tips|prepar\w+|safe(ty)?|checklist|recover\w*|surge|calls|lawns?|crops?|farm\w*|"
    r"hunt|training|rescue|shelters?|insurance|cancel\w*|postpon\w*|delay\w*|injur\w*|"
    r"killed|dead|deaths?|fire\s+department|sports?|preview|game)\b",
    re.IGNORECASE,
)


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(text or "")).strip()


def forecast_terms(opening: str) -> int:
    """How many kinds of forecast term the opening uses."""
    return sum(1 for p in _FORECAST_PATTERNS if p.search(opening))


def forecast_shaped(headline: str) -> bool:
    """A headline that says when and what the sky does, and nothing else."""
    return bool(
        _WHEN.search(headline)
        and _SKY.search(headline)
        and not _WEATHER_NEWS.search(headline)
    )


def is_forecast(title: str | None, text: str | None) -> bool:
    """True when the story is a weather forecast, by its headline and its
    opening."""
    headline = _clean(title)
    opening = _clean(text)[:OPENING_CHARS]
    if _TITLE_MARKERS.search(headline) or _OPENING_MARKERS.search(opening):
        return True
    if forecast_shaped(headline):
        return True
    return forecast_terms(opening) >= FORECAST_TERMS_NEEDED
