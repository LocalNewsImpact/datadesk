"""An outlet on no source and no directory is added on a page.

It was a row in a CSV in the crawler's repo, added by pull request and brought
here by the next rebuild (docs/OUTLET_EVENTS.md, "Adding an outlet").
"""

# ruff: noqa: F401, F811 -- fixtures are imported from the module that owns them.

import datetime as dt

import pytest
from django.test import Client
from django.urls import reverse

from audit.models import AuditLogEntry
from review import geocode
from tests.test_a_correction_reaches_the_record import (
    BANNER,
    MAIN_ST,
    OBSERVER,
    _file,
    census,
    registry,
)
from tests.test_outlet_events import editor, viewer
from visuals.models import Outlet, OutletEvent
from visuals.outlet_add import add
from visuals.outlet_events import EventError, apply_current, record
from visuals.outlets import import_registry

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

NEW = {
    "name": "Carter County Courier",
    "type": "print native",
    "status": "print",
    "city": "Van Buren",
    "county": "Carter County",
    "address": "509 Main St, Van Buren, MO 63965",
    "owner": "A. Publisher",
    "note": "a reader sent an issue",
}


def test_an_added_outlet_has_a_place_an_id_and_an_audit_entry(editor, census):
    o = add(editor, NEW)
    o = Outlet.objects.get(pk=o.outlet_id)
    assert (o.lat, o.lon, o.location_basis) == (*MAIN_ST, "address")
    assert (o.county, o.county_fips, o.source_id) == ("Carter", "29035", "")
    assert (o.category, o.on_map, o.crawled) == ("print", True, False)
    assert o.row["type"] == "print native" and o.row["map"] == "yes"
    entry = AuditLogEntry.objects.get(action="outlet:add")
    assert entry.target_ids == [o.outlet_id] and entry.actor == editor


def test_an_address_nobody_knows_is_drawn_at_the_town(editor, census):
    o = add(editor, {**NEW, "address": "P.O. Box 5, Van Buren, MO"})
    assert o.location_basis == "town centroid" and o.lat is not None


def test_an_import_leaves_it_as_it_was_added(editor, census, tmp_path):
    o = add(editor, NEW)
    before = Outlet.objects.filter(pk=o.pk).values().get()
    import_registry(_file(tmp_path, OBSERVER, BANNER))
    assert Outlet.objects.filter(pk=o.pk).values().get() == before


def test_a_withdrawn_event_gives_back_what_was_added(editor, census):
    o = add(editor, NEW)
    sale = record(
        editor,
        {
            "event": "sold",
            "outlet_id": o.outlet_id,
            "outlet_name": o.name,
            "to_owner": "Someone Else",
            "note": "said so",
            "sets_current": "1",
        },
    )
    o.refresh_from_db()
    assert o.owner == "Someone Else"
    record(editor, {"note": "wrong"}, retracts=sale)
    apply_current()
    o.refresh_from_db()
    assert (o.owner, o.status, o.on_map, o.lat) == (
        "A. Publisher",
        "print",
        True,
        MAIN_ST[0],
    )


def test_a_launch_date_is_its_first_event(editor, census):
    o = add(editor, {**NEW, "launched": "2026-08-01", "date_precision": "month"})
    e = OutletEvent.objects.get(outlet_id=o.outlet_id)
    assert (e.event, e.effective_date) == ("launched", dt.date(2026, 8, 1))
    assert e.date_precision == "month"


def test_nothing_is_added_when_the_launch_is_refused(editor, census):
    with pytest.raises(EventError):
        add(editor, {**NEW, "launched": "2999-01-01"})
    assert not Outlet.objects.exists() and not AuditLogEntry.objects.exists()


@pytest.mark.parametrize(
    "same",
    (
        {"name": "The Current River Observer"},
        {"host": "https://www.observer.example/", "city": "Ellington"},
    ),
)
def test_an_outlet_already_here_is_not_added_twice(editor, census, registry, same):
    Outlet.objects.filter(pk="o-observer").update(host="observer.example")
    with pytest.raises(EventError, match="already here"):
        add(editor, {**NEW, **same})
    assert Outlet.objects.count() == 2
    add(editor, {**NEW, **same, "different": "1"})
    assert Outlet.objects.count() == 3


def test_every_missing_field_is_named_at_once(editor):
    with pytest.raises(EventError) as e:
        add(editor, {"county": "Cook", "name": "x" * 301})
    said = " ".join(e.value.errors)
    for words in (
        "town",
        "publishes in",
        "what the outlet is",
        "a link or a note",
        "no county named Cook",
        "name is too long",
    ):
        assert words in said


def test_the_page_adds_one_and_opens_it(editor, census):
    c = Client()
    c.force_login(editor)
    url = reverse("visuals:outlet_new")
    assert url in c.get(reverse("visuals:outlets")).content.decode()
    assert c.get(url).status_code == 200
    r = c.post(url, {**NEW, "county": "Cook"})
    assert r.status_code == 400
    assert "no county named Cook" in r.content.decode()
    assert "Carter County Courier" in r.content.decode()
    r = c.post(url, NEW)
    o = Outlet.objects.get()
    assert r.status_code == 302 and o.outlet_id in r["Location"]
    assert "Carter County Courier" in c.get(r["Location"]).content.decode()


def test_a_viewer_cannot_add_one(viewer, census):
    c = Client()
    c.force_login(viewer)
    url = reverse("visuals:outlet_new")
    assert url not in c.get(reverse("visuals:outlets")).content.decode()
    assert c.get(url).status_code == 403
    assert c.post(url, NEW).status_code == 403
    assert not Outlet.objects.exists()
