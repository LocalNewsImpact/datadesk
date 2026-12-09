"""A weather forecast is not a geography question.

A forecast covers a viewing area, not a place, so the only answer to
"where did this happen?" is "No place in it". On 2026-12-09, 56 of the
first 149 such answers in the geography queue were TV forecasts the
crawler had not labelled `weather`. These cases are those stories, and the
news about weather that sat beside them and must stay.
"""

import datetime as dt

import pytest
from django.utils import timezone

from review.forecasts import forecast_shaped, forecast_terms, is_forecast

# (headline, opening) as they stood in the queue.
FORECASTS = [
    # Station markers in the headline.
    (
        "First Alert: Warmer but windy today",
        "(KFVS) - Expect another beautiful but breezy day!",
    ),
    (
        "FIRST ALERT WEATHER: Cold morning, warm afternoon",
        "Brisk start gives way to pleasant afternoon.",
    ),
    (
        "First Alert Weather Day: Tornado Watch issued for the Ozarks",
        "SPRINGFIELD, Mo. (KY3) - The Storm Prediction Center issued",
    ),
    (
        "ALERT DAY: Severe storms likely today into early Saturday morning",
        "Two rounds of severe weather are expected.",
    ),
    (
        "ACTION ALERT DAY: Tracking strong to severe thunderstorms Friday",
        "Today is a KQ2 Storm Tracker Action Alert Day.",
    ),
    (
        "Joe’s Blog: March weather madness (THU-3/5)",
        "The NCAA tournaments are underway here in KC.",
    ),
    # The forecast desk's furniture in the opening.
    (
        "Mild Weather For Now! Sunday Brings Some Big Changes",
        "Dry Until SundaySunday Brings Rain, Thunder &amp; Wind"
        "Download the Free First Alert Weather App Here",
    ),
    (
        "70s Return Sunday!",
        "Clouds Increase Overnight, Not As Cold"
        "Download the Free First Alert Weather App Here",
    ),
    # Forecast language, no marker.
    (
        "Warmer temps making a return to the area",
        "Tuesday brings pleasant conditions with highs reaching the upper 60s "
        "under partly cloudy skies. Winds from the southeast will gust near "
        "20 mph during the afternoon.",
    ),
    (
        "Bitterly cold temperatures and gusty winds continue",
        "Monday begins with light snow and a Wind Advisory featuring gusts up "
        "to 50 mph. Temperatures will fall into the teens and 20s overnight.",
    ),
    # A forecast-shaped headline, little said in the opening.
    (
        "Weekend begins with a freeze, ends with sunshine and 70s",
        "Today’s cold front swept away yesterday’s summer warmth.",
    ),
    (
        "Strong to severe storms moving through tonight, quiet weekend ahead",
        "The quiet weather Friday will give way to a stormy night.",
    ),
]

NEWS = [
    # "First Alert 4" is a station's name, and datelines its news.
    (
        "Ameren encourages customers to apply for energy assistance",
        "ST. LOUIS, Mo. (First Alert 4) - Ameren is encouraging customers to "
        "apply to energy assistance programs.",
    ),
    (
        "DEA removes more than 600,000 doses of fentanyl",
        "ST. LOUIS, Mo. (First Alert 4) - The Drug Enforcement Administration "
        "announced it removed doses.",
    ),
    # News about the weather.
    (
        "Power outages reported in the Heartland 3/11",
        "(KFVS) - Power outages are being reported as storms push through the "
        "Heartland on Wednesday, March 11.",
    ),
    (
        "Homeowners urged to beware of roofing scams after storms",
        "Officials say storm-chasing contractors are back.",
    ),
    (
        "Tips to follow during Red Flag Warnings",
        "CAPE GIRARDEAU, Mo. (KFVS) - As dry weather in the Heartland "
        "continues, experts urge caution when burning.",
    ),
    (
        "Severe Weather Preparedness Week: How to stay safe in hail & wind",
        "KANSAS CITY, Mo. — As part of Weather Preparedness Week, FOX4 "
        "meteorologists share tips.",
    ),
    (
        "HVAC technicians see surge in calls as Ozarks prepares for "
        "near-record warmth",
        "SPRINGFIELD, Mo. - Local HVAC companies say the phones have not "
        "stopped ringing this week.",
    ),
    (
        "Freeze turns green lawns yellow, but recovery is possible",
        "Lawns across the Ozarks turned yellow overnight.",
    ),
    (
        "MoDOT to close lanes on I-270 near I-64 Tuesday",
        "ST. LOUIS (First Alert 4) - Crews will close two lanes.",
    ),
    (
        "Low-income families can apply for help with heating bills",
        "The program opens Monday for households.",
    ),
]


@pytest.mark.parametrize("title,opening", FORECASTS)
def test_a_forecast_is_known_by_its_headline_or_its_opening(title, opening):
    assert is_forecast(title, opening)


@pytest.mark.parametrize("title,opening", NEWS)
def test_news_about_the_weather_is_not_a_forecast(title, opening):
    assert not is_forecast(title, opening)


def test_the_three_ways_a_forecast_is_known():
    assert (
        forecast_terms(
            "Thursday brings southwesterly winds between 15 and 20 mph with gusts "
            "reaching 25 to 30 mph. These winds will push afternoon temperatures "
            "into the middle 70s, with overnight lows near 50."
        )
        >= 4
    )
    assert forecast_shaped(
        "Winter returns to the Tri-States, more snow possible on Tuesday night"
    )
    assert not forecast_shaped("Power outages reported as storms push through Tuesday")


@pytest.mark.django_db(databases=["default", "crawler"])
def test_the_geography_queue_leaves_forecasts_out(crawler_schema):
    from explorer.models import Article, ArticleEnrichment, CandidateLink, Source
    from review.geography import needs_geography

    source = Source.objects.create(id="s-w", host="tv.example", host_norm="tv.example")
    stories = {
        "a-forecast": FORECASTS[0],
        "a-shaped": FORECASTS[10],
        "a-news": NEWS[2],
        "a-station": NEWS[0],
    }
    for n, (article_id, (title, opening)) in enumerate(stories.items()):
        link = CandidateLink.objects.create(
            id=f"c-w{n}",
            source=source,
            url=f"https://tv.example/{n}",
            status="extracted",
        )
        Article.objects.create(
            id=article_id,
            candidate_link=link,
            status="labeled",
            title=title,
            text=opening + " " + "word " * 120,
            publish_date=timezone.make_aware(dt.datetime(2026, 3, 15, 12)),
        )
        ArticleEnrichment.objects.create(
            article_id=article_id, geo_skip_reason="regional_uses_place_set"
        )

    asked = {a.id for a in needs_geography()}
    assert asked == {"a-news", "a-station"}
