"""A county table of local newsrooms, read from the outlet registry.

So it says what the registry says now -- an outlet added or closed on the
Outlets pages is in the next snapshot -- rather than an upload that went stale
the day it was made (docs/OUTLET_COUNTY_TABLE.md).
"""

# ruff: noqa: F401, F811 -- fixtures are imported from the module that owns them.

import pytest
from django.test import Client

from tests.test_outlet_events import editor
from visuals.models import REGISTRY, Outlet, Visual
from visuals.outlet_counties import (
    COLLECTED,
    COUNTY,
    NAMES,
    NAMES_COLLECTED,
    NEWSROOMS,
    NOT_COLLECTED,
    rows,
)

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


def _outlet(oid, name, fips, county, category, on_map=True, articles=0, state="MO"):
    return Outlet.objects.create(
        outlet_id=oid,
        name=name,
        state=state,
        county=county,
        county_fips=fips,
        category=category,
        on_map=on_map,
        status="active",
        march_articles=articles,
        row={"outlet": name},
    )


@pytest.fixture
def registry():
    _outlet("a", "Columbia Missourian", "29019", "Boone", "collected", articles=249)
    _outlet("b", "Boone County Journal", "29019", "Boone", "collected", articles=159)
    # A reviewer said print; the articles on its site do not make it collected.
    _outlet("c", "The Dixon Pilot", "29169", "Pulaski", "replica", articles=3)
    _outlet("d", "Barry County Advertiser", "29009", "Barry", "", on_map=False)
    _outlet("e", "KMBZ", "20091", "Johnson", "collected", articles=40, state="KS")


def _row(table, county):
    return next(r for r in table if r[COUNTY] == county)


def test_every_county_is_a_row(registry):
    table = rows()
    assert len(table) == 115
    assert [r[COUNTY] for r in table] == sorted(r[COUNTY] for r in table)
    carter = _row(table, "Carter")
    assert (carter[NEWSROOMS], carter[COLLECTED], carter[NAMES]) == (0, 0, None)


def test_newsrooms_and_those_collected_are_counted(registry):
    table = rows()
    boone = _row(table, "Boone")
    assert (boone[NEWSROOMS], boone[COLLECTED], boone[NOT_COLLECTED]) == (2, 2, 0)
    assert boone[NAMES] == ["Boone County Journal", "Columbia Missourian"]
    pulaski = _row(table, "Pulaski")
    assert (pulaski[NEWSROOMS], pulaski[COLLECTED], pulaski[NOT_COLLECTED]) == (1, 0, 1)
    assert pulaski[NAMES_COLLECTED] is None


def test_a_closed_outlet_and_one_out_of_state_are_not_counted(registry):
    table = rows()
    assert _row(table, "Barry")[NEWSROOMS] == 0
    assert sum(r[NEWSROOMS] for r in table) == 3


def test_a_visual_can_take_the_registry(editor, registry):
    client = Client()
    client.force_login(editor)
    client.post(
        "/visuals/builder/new/",
        {"title": "Newsrooms by county", "source_kind": "registry"},
    )
    visual = Visual.objects.get(slug="newsrooms-by-county")
    assert visual.source_kind == REGISTRY
    assert len(visual.snapshots.get().data) == 115


def test_a_published_table_follows_the_registry(editor, registry, monkeypatch):
    """Closing an outlet on its page is how the table changes; a published
    table that went on counting it would be wrong in every report."""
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
        "/outlets/b/",
        {
            "event": "closed",
            "effective_date": "2026-12-01",
            "note": "last issue",
            "sets_current": "1",
        },
    )
    assert r.status_code == 302, r.content.decode()[:300]
    visual.refresh_from_db()
    boone = _row(visual.pinned_snapshot.data, "Boone")
    assert (boone[NEWSROOMS], boone[NAMES]) == (1, ["Columbia Missourian"])
