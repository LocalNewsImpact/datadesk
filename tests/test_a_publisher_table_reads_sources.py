"""A table of newsrooms, one row each, read from the outlet registry and the
crawler's source records.

Table 4 of the Missouri report was a stored upload, and its Medium column
said "newspaper" for papers `sources` calls print native, and nothing for
papers we do not crawl. Read from the records instead, a correction to a
source's type is in the next snapshot (docs/OUTLET_COUNTY_TABLE.md).
"""

# ruff: noqa: F401, F811 -- fixtures are imported from the modules that own them.

import pytest

from explorer.models import Source
from tests.test_a_county_table_counts_the_registry import _outlet, registry
from tests.test_outlet_events import editor
from visuals.models import REGISTRY, Visual
from visuals.outlet_counties import (
    ADDRESS,
    COUNTY,
    MEDIUM,
    OWNER,
    PUBLISHER,
    URL,
    newsrooms,
)

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


def _source(sid, kind):
    Source.objects.using("crawler").update_or_create(
        id=sid, defaults={"host": f"{sid}.example", "host_norm": sid, "type": kind}
    )


@pytest.fixture
def typed(crawler_schema, registry):
    _source("a", "print native")
    _source("b", "print_native")
    _source("e", "audio broadcast")
    _source("s", "digital native")


def _by_name(table):
    return {r[PUBLISHER]: r for r in table}


def test_one_row_per_newsroom_on_the_map(typed):
    table = newsrooms()
    names = set(_by_name(table))
    assert "Barry County Advertiser" not in names  # closed, off the map
    assert {"Columbia Missourian", "StoneCounty.news", "KMBZ"} <= names
    assert set(table[0]) == {PUBLISHER, OWNER, URL, ADDRESS, COUNTY, MEDIUM}


def test_the_medium_is_the_source_record_in_one_spelling(typed):
    rows = _by_name(newsrooms())
    assert rows["Columbia Missourian"][MEDIUM] == "print native"
    assert rows["Boone County Journal"][MEDIUM] == "print native"
    assert rows["KMBZ"][MEDIUM] == "audio broadcast"


def test_a_corrected_source_is_in_the_next_read(typed):
    _source("a", "digital native")
    assert _by_name(newsrooms())["Columbia Missourian"][MEDIUM] == "digital native"


def test_an_uncrawled_print_paper_is_print_native(typed):
    _outlet("u", "Sarcoxie Record", "29097", "Jasper", "print")
    rows = _by_name(newsrooms())
    assert rows["Sarcoxie Record"][MEDIUM] == "print native"
    # The Dixon Pilot: a replica edition with no source record.
    assert rows["The Dixon Pilot"][MEDIUM] == "print native"


def test_a_date_of_record_draws_that_month(typed):
    names = set(_by_name(newsrooms("2026-03")))
    assert "Barry County Advertiser" in names
    assert "StoneCounty.news" not in names


def test_a_registry_visual_can_ask_for_newsroom_rows(editor, typed):
    from visuals.services import refresh_snapshot

    visual = Visual.objects.create(
        slug="publishers",
        title="Publishers",
        template="builder",
        source_kind=REGISTRY,
        created_by=editor,
        config={"kind": "table", "registry_rows": "newsrooms"},
    )
    refresh_snapshot(visual, editor)
    data = visual.snapshots.get().data
    assert PUBLISHER in data[0] and len(data) == len(newsrooms())


def test_the_rows_option_is_offered_for_a_registry_table_only(editor):
    from visuals.panels import _chart_options

    registry = Visual(source_kind=REGISTRY, config={"kind": "table"})
    upload = Visual(source_kind="inline", config={"kind": "table"})
    assert "registry_rows" in [o.id for o in _chart_options(registry)]
    assert "registry_rows" not in [o.id for o in _chart_options(upload)]


def test_a_month_and_since_lists_both_each_once(typed):
    """Table 4: every newsroom active in March 2026, and every one newly
    active since. Closed after March is in; launched after it is in."""
    table = newsrooms("2026-03", since=True)
    names = [r[PUBLISHER] for r in table]
    assert "Barry County Advertiser" in names  # closed in June
    assert "StoneCounty.news" in names  # launched in August
    assert len(names) == len(set(names))


def test_a_registry_visual_can_ask_for_a_month_and_since(editor, typed):
    from visuals.services import refresh_snapshot

    visual = Visual.objects.create(
        slug="publishers-since",
        title="Publishers",
        template="builder",
        source_kind=REGISTRY,
        created_by=editor,
        config={
            "kind": "table",
            "registry_rows": "newsrooms",
            "as_of": "2026-03",
            "registry_since": True,
        },
    )
    refresh_snapshot(visual, editor)
    names = {r[PUBLISHER] for r in visual.snapshots.get().data}
    assert {"Barry County Advertiser", "StoneCounty.news"} <= names


def test_the_url_is_a_link_the_table_can_draw(typed):
    import re

    from visuals.outlet_counties import site_link

    # The cell form static/js/datadesk-chart.js draws as a link (CELL_LINK).
    cell_link = re.compile(r"^\[([^\]]+)\]\((https?://[^\s)]+)\)$")
    assert site_link("columbiamissourian.com") == (
        "[columbiamissourian.com](https://columbiamissourian.com)"
    )
    assert site_link("https://kbia.org/") == "[kbia.org](https://kbia.org/)"
    assert site_link("") == "" and site_link(None) == ""
    from visuals.models import Outlet

    Outlet.objects.filter(name="Columbia Missourian").update(
        host="columbiamissourian.com"
    )
    rows = _by_name(newsrooms())
    assert cell_link.match(rows["Columbia Missourian"][URL])
    for row in rows.values():
        assert not row[URL] or cell_link.match(row[URL]), row[URL]
