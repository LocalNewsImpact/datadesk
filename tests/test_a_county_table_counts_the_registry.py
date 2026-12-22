"""A county table of local newsrooms, read from the outlet registry.

So it says what the registry says now -- an outlet added or closed on the
Outlets pages is in the next snapshot -- rather than an upload that went stale
the day it was made (docs/OUTLET_COUNTY_TABLE.md).
"""

# ruff: noqa: F401, F811 -- fixtures are imported from the module that owns them.

import datetime as dt

import pytest
from django.test import Client

from tests.test_outlet_events import editor
from visuals import outlets
from visuals.models import REGISTRY, Outlet, OutletEvent, Visual
from visuals.outlet_counties import (
    COUNTY,
    NAMES,
    NAMES_COLLECTED,
    NEWSROOMS,
    OTHER_STATE,
    rows,
)

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

COLLECTED = "Collected in March 2026"
NOT_COLLECTED = "Not collected in March 2026"


def _outlet(
    oid,
    name,
    fips,
    county,
    category,
    on_map=True,
    status="active",
    state="MO",
    march=0,
):
    return Outlet.objects.create(
        march_articles=march,
        outlet_id=oid,
        source_id=oid,
        name=name,
        state=state,
        county=county,
        county_fips=fips,
        category=category,
        on_map=on_map,
        status=status,
        row={"outlet": name},
    )


@pytest.fixture
def registry(editor, monkeypatch):
    _outlet("a", "Columbia Missourian", "29019", "Boone", "collected", march=249)
    _outlet("b", "Boone County Journal", "29019", "Boone", "collected", march=159)
    # A reviewer said replica; its March articles still make it collected,
    # as the report counts it.
    _outlet("c", "The Dixon Pilot", "29169", "Pulaski", "replica", march=3)
    # Published only on Facebook: a newsroom, counted in its county.
    _outlet("f", "Pulaski County Mirror", "29169", "Pulaski", "social")
    # Published in March, closed in June: counted in March.
    _outlet("d", "Barry County Advertiser", "29009", "Barry", "", False, "closed")
    # Launched in August: not counted in March.
    _outlet("s", "StoneCounty.news", "29209", "Stone", "not collected")
    _outlet("e", "KMBZ", "20091", "Johnson", "collected", state="KS", march=40)
    for oid, name, kind, day in (
        ("d", "Barry County Advertiser", "closed", dt.date(2026, 6, 1)),
        ("s", "StoneCounty.news", "launched", dt.date(2026, 8, 5)),
    ):
        OutletEvent.objects.create(
            outlet_id=oid,
            outlet_name=name,
            event=kind,
            effective_date=day,
            date_precision="month",
            note="test",
            recorded_by=editor,
        )
    march = {"a": 249, "b": 159, "c": 3, "d": 12, "e": 40}
    monkeypatch.setattr(
        outlets,
        "_articles_in",
        # Articles in March only: a closed paper with none since stays gone.
        lambda ids, first, last: (
            {i: march[i] for i in ids if i in march} if first.month == 3 else {}
        ),
    )


def _row(table, county):
    return next(r for r in table if r[COUNTY] == county)


def test_every_county_is_a_row_then_other_state(registry):
    table = rows("2026-03")
    assert len(table) == 116 and table[-1][COUNTY] == OTHER_STATE
    counties = [r[COUNTY] for r in table[:-1]]
    assert counties == sorted(counties)
    carter = _row(table, "Carter")
    assert (carter[NEWSROOMS], carter[COLLECTED], carter[NAMES]) == (0, 0, None)


def test_newsrooms_and_those_collected_are_counted(registry):
    table = rows("2026-03-01")
    boone = _row(table, "Boone")
    assert (boone[NEWSROOMS], boone[COLLECTED], boone[NOT_COLLECTED]) == (2, 2, 0)
    assert boone[NAMES] == ["Boone County Journal", "Columbia Missourian"]
    pulaski = _row(table, "Pulaski")
    assert (pulaski[NEWSROOMS], pulaski[COLLECTED], pulaski[NOT_COLLECTED]) == (2, 1, 1)
    assert pulaski[NAMES] == ["Pulaski County Mirror", "The Dixon Pilot"]
    assert pulaski[NAMES_COLLECTED] == ["The Dixon Pilot"]


def test_a_social_only_outlet_is_a_newsroom_in_its_county(registry):
    """Pulaski County Mirror publishes only on Facebook: Pulaski has two
    newsrooms, as the report counts it."""
    for table in (rows("2026-03"), rows()):
        assert _row(table, "Pulaski")[NEWSROOMS] == 2


def test_a_replica_with_articles_is_collected(registry):
    """The Dixon Pilot: a replica edition with March articles, counted
    collected, as the report's 182 count it."""
    assert _row(rows("2026-03"), "Pulaski")[COLLECTED] == 1


def test_march_counts_what_was_there_in_march(registry):
    """The report's count: closed since is in, launched since is out."""
    table = rows("2026-03")
    assert _row(table, "Barry")[COLLECTED] == 1
    assert _row(table, "Stone")[NEWSROOMS] == 0
    assert _row(table, OTHER_STATE)[NAMES] == ["KMBZ"]
    assert sum(r[NEWSROOMS] for r in table) == 6
    assert sum(r[COLLECTED] for r in table) == 5


def test_empty_is_the_registry_now(registry):
    """Closed since March is out, launched since is in, and collected is the
    March count the registry carries."""
    table = rows()
    assert _row(table, "Barry")[NEWSROOMS] == 0
    assert _row(table, "Stone")[NEWSROOMS] == 1
    assert _row(table, "Boone")[COLLECTED] == 2
    assert sum(r[NEWSROOMS] for r in table) == 6


def test_a_date_that_is_not_one_is_refused(registry):
    with pytest.raises(ValueError):
        rows("March 1, 2026")


def test_the_look_step_offers_a_date_for_a_registry_table_only(editor):
    from visuals.panels import _chart_options

    registry = Visual(source_kind=REGISTRY, config={"kind": "table"})
    upload = Visual(source_kind="inline", config={"kind": "table"})
    assert "as_of" in [o.id for o in _chart_options(registry)]
    assert "as_of" not in [o.id for o in _chart_options(upload)]


def test_another_month_can_be_counted(registry):
    table = rows("2026-09")
    assert _row(table, "Barry")[NEWSROOMS] == 0
    assert _row(table, "Stone")[NEWSROOMS] == 1
    assert "Collected in September 2026" in table[0]


def test_a_visual_can_take_the_registry(editor, registry):
    client = Client()
    client.force_login(editor)
    client.post(
        "/visuals/builder/new/",
        {"title": "Newsrooms by county", "source_kind": "registry"},
    )
    visual = Visual.objects.get(slug="newsrooms-by-county")
    assert visual.source_kind == REGISTRY
    assert len(visual.snapshots.get().data) == 116


def test_a_published_table_follows_the_registry(editor, registry, monkeypatch):
    """An event recorded on an outlet's page is how the table changes; a
    published table that went on showing the old record would be wrong in
    every report."""
    from visuals.services import publish, refresh_snapshot

    visual = Visual.objects.create(
        slug="by-county",
        title="By county",
        template="builder",
        source_kind=REGISTRY,
        created_by=editor,
        config={"kind": "table"},
    )
    refresh_snapshot(visual, editor)
    publish(visual, editor)
    client = Client()
    client.force_login(editor)
    r = client.post(
        "/outlets/a/",
        {
            "event": "renamed",
            "effective_date": "2026-12-01",
            "new_name": "The Missourian",
            "note": "new nameplate",
            "sets_current": "1",
        },
    )
    assert r.status_code == 302, r.content.decode()[:300]
    visual.refresh_from_db()
    boone = _row(visual.pinned_snapshot.data, "Boone")
    assert boone[NAMES] == ["Boone County Journal", "The Missourian"]
