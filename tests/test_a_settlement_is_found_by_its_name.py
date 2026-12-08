"""A reviewer typing an unincorporated settlement is offered its county.

Minnith is a hamlet in Ste. Genevieve County, Missouri. The crawler's
statewide gazetteer has it and the pipeline resolves it to its county
(MizzouNewsCrawler #782), but the place search read Census places and
counties only, so typing "Minnith" returned nothing -- and "Greenview"
offered Grandview, which is how a Grandview row was recorded for a Camden
County story on 2026-12-07.
"""

import pytest

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


def _settlement(cur, i, name, state, county):
    cur.execute(
        "INSERT INTO gazetteer_features (id, state, name, name_norm, category, "
        "county_geoid) VALUES (%s, %s, %s, %s, 'settlements', %s)",
        [f"s{i}", state, name, name.lower(), county],
    )


@pytest.fixture
def settlements(crawler_schema):
    from django.db import connections

    with connections["crawler"].cursor() as cur:
        _settlement(cur, 1, "Minnith", "MO", "29186")
        _settlement(cur, 2, "Greenview", "MO", "29029")
        _settlement(cur, 3, "Greenview", "MO", "29169")
        # A named place in a town is not a settlement: it has a Census place.
        cur.execute(
            "INSERT INTO gazetteer_features (id, state, name, name_norm, "
            "category, place_geoid, county_geoid) VALUES ('p1', 'MO', "
            "'Minnith', 'minnith', 'settlements', '2900000', '29186')"
        )


def test_a_settlement_is_offered_as_its_county(settlements):
    from review.geography import suggest

    hits = suggest("Minnith", publisher_state="MO")
    first = hits[0]
    assert first["settlement"] == "Minnith"
    assert (first["kind"], first["geoid"], first["name"], first["state"]) == (
        "county",
        "29186",
        "Ste. Genevieve",
        "MO",
    )
    assert first["exact"] is True
    # Offered once: the row with a Census place is the place rung's.
    assert sum(1 for h in hits if h.get("settlement")) == 1


def test_a_shared_name_offers_each_county(settlements):
    from review.geography import suggest

    hits = suggest("Greenview", publisher_state="MO")
    hits = [h for h in hits if h.get("settlement")]
    assert {(h["geoid"], h["name"]) for h in hits} == {
        ("29029", "Camden"),
        ("29169", "Pulaski"),
    }


def test_what_is_recorded_is_the_county(settlements):
    """The pick is written the way the county rung is: "<name> County, ST",
    which the write path reads as a county."""
    from review.geography import parse_places, suggest

    first = suggest("Minnith", publisher_state="MO")[0]
    written = first["name"] + " County, " + first["state"]
    assert parse_places(written) == [("Ste. Genevieve County", "MO")]


def test_the_slots_still_hold_the_county_rung(settlements):
    from review.geography import suggest

    hits = suggest("Greenview", publisher_state="MO")
    assert len(hits) <= 10
    assert len([h for h in hits if h["kind"] == "place"]) <= 4


def test_without_the_crawler_table_the_search_still_answers():
    """The test database has no crawler tables unless asked: the rung is
    empty, the rest of the search is unchanged."""
    from review.geography import suggest, suggest_settlements

    assert suggest_settlements("Minnith", "MO") == []
    assert suggest("Osage", publisher_state="MO")[0]["name"] == "Osage"


def test_the_search_endpoint_carries_the_settlement(settlements, client, admin_user):
    client.force_login(admin_user)
    from django.urls import reverse

    got = client.get(
        reverse("review:geography_suggest"), {"q": "Minnith", "state": "MO"}
    )
    assert got.status_code == 200
    assert got.json()["results"][0]["settlement"] == "Minnith"
