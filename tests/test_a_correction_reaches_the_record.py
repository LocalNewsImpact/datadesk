"""An outlet we do not crawl is corrected in the registry table.

Its address, website, town and county had no place in the database: they were
rows in a git-ignored CSV on one laptop, and an import wrote the table over
from the file each time. A correction event holds them now, and an import
leaves such an outlet alone (docs/OUTLET_EVENTS.md).
"""

# ruff: noqa: F401, F811 -- fixtures are imported from the module that owns them.

import csv

import pytest
from django.test import Client

from review import geocode
from tests.test_outlet_events import editor
from visuals.models import Outlet, OutletEvent
from visuals.outlet_events import EventError, clean, load, record
from visuals.outlets import import_registry

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

VAN_BUREN = (37.014426, -91.00688)
MAIN_ST = (36.988348, -91.022216)

OBSERVER = {
    "outlet_id": "o-observer",
    "source_id": "",
    "outlet": "Current River Observer",
    "state": "MO",
    "city": "Van Buren",
    "county": "Carter",
    "county_fips": "29035",
    "address": "",
    "lat": str(VAN_BUREN[0]),
    "lon": str(VAN_BUREN[1]),
    "location_basis": "town centroid",
    "host": "",
    "owner": "Taylor Pettit",
    "status": "print",
    "map": "yes",
    "map_category": "print",
}
BANNER = {
    **OBSERVER,
    "outlet_id": "s-banner",
    "source_id": "s-banner",
    "outlet": "Wayne County Journal-Banner",
    "city": "Piedmont",
}


def _file(tmp_path, *rows):
    path = tmp_path / "registry.csv"
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(OBSERVER))
        w.writeheader()
        w.writerows(rows)
    return str(path)


@pytest.fixture
def registry(tmp_path):
    import_registry(_file(tmp_path, OBSERVER, BANNER))


@pytest.fixture
def census(monkeypatch):
    """The geocoder's answers, by address; nothing here goes to the network."""
    known = {
        "509 Main St, Van Buren, MO 63965": [{"lat": MAIN_ST[0], "lon": MAIN_ST[1]}]
    }
    monkeypatch.setattr(geocode, "census", lambda typed: known.get(typed, []))


def _correct(**kw):
    return {
        "event": "correction",
        "outlet_id": "o-observer",
        "outlet_name": "Current River Observer",
        "sets_current": "on",
        **kw,
    }


def _observer():
    return Outlet.objects.get(pk="o-observer")


def _point(outlet):
    return (outlet.lat, outlet.lon, outlet.location_basis)


class TestACorrection:
    def test_an_address_moves_the_point(self, editor, registry, census):
        record(editor, _correct(new_address="509 Main St, Van Buren, MO 63965"))
        o = _observer()
        assert o.address == "509 Main St, Van Buren, MO 63965"
        assert _point(o) == (*MAIN_ST, "address")

    def test_an_import_keeps_it(self, editor, registry, census, tmp_path):
        record(editor, _correct(new_address="509 Main St, Van Buren, MO 63965"))
        import_registry(_file(tmp_path, OBSERVER, BANNER))
        assert _point(_observer()) == (*MAIN_ST, "address")

    def test_retracting_it_gives_back_what_was_there(self, editor, registry, census):
        event = record(editor, _correct(new_address="509 Main St, Van Buren, MO 63965"))
        record(editor, {"note": "wrong paper"}, retracts=event)
        o = _observer()
        assert o.address == ""
        assert _point(o) == (*VAN_BUREN, "town centroid")

    def test_a_post_office_box_is_drawn_at_the_town(self, editor, registry, census):
        record(editor, _correct(new_address="P.O. Box 9, Van Buren, MO 63965"))
        o = _observer()
        assert o.address.startswith("P.O. Box 9")
        assert _point(o) == (*VAN_BUREN, "town centroid")

    def test_a_geocoder_that_is_down_does_not_lose_it(
        self, editor, registry, monkeypatch
    ):
        def down(typed):
            raise OSError("timed out")

        monkeypatch.setattr(geocode, "census", down)
        record(editor, _correct(new_address="509 Main St, Van Buren, MO 63965"))
        assert _observer().location_basis == "town centroid"

    def test_a_typed_point_is_used_as_typed(self, editor, registry, monkeypatch):
        monkeypatch.setattr(geocode, "census", lambda typed: pytest.fail("asked"))
        record(
            editor,
            _correct(new_address="Highway 60", new_lat="36.9", new_lon="-91.1"),
        )
        assert _point(_observer()) == (36.9, -91.1, "address")

    def test_a_town_moves_an_outlet_drawn_at_its_town(self, editor, registry):
        record(editor, _correct(new_city="Piedmont", new_county="Wayne County"))
        o = _observer()
        assert (o.city, o.county, o.county_fips) == ("Piedmont", "Wayne", "29223")
        assert (o.lat, o.lon) != VAN_BUREN
        assert o.location_basis == "town centroid"

    def test_a_town_leaves_an_address_where_it_is(self, editor, registry, census):
        record(editor, _correct(new_address="509 Main St, Van Buren, MO 63965"))
        record(editor, _correct(new_city="Fremont"))
        assert _point(_observer()) == (*MAIN_ST, "address")

    def test_a_name_and_a_website(self, editor, registry):
        record(editor, _correct(new_name="The Observer", new_host="observer.example"))
        o = _observer()
        assert (o.name, o.host) == ("The Observer", "observer.example")
        record(editor, _correct(new_host="None"))
        assert _observer().host == ""

    def test_history_only_leaves_the_record_alone(self, editor, registry):
        record(editor, _correct(new_city="Fremont", sets_current=""))
        assert _observer().city == "Van Buren"


class TestWhatIsRefused:
    def test_an_outlet_we_crawl_is_corrected_in_sources(self, editor, registry):
        data = _correct(
            outlet_id="s-banner", outlet_name="Banner", new_address="101 W. Elm St."
        )
        with pytest.raises(EventError, match="source page"):
            record(editor, data)
        assert load(editor, [data])[2]
        assert not OutletEvent.objects.exists()

    def test_a_nameplate_on_anothers_site_is_not_one_we_crawl(self, editor, tmp_path):
        """It carries the source's id and has no row of its own there."""
        import_registry(_file(tmp_path, {**OBSERVER, "source_id": "s-banner"}))
        record(editor, _correct(new_city="Fremont"))
        import_registry(_file(tmp_path, {**OBSERVER, "source_id": "s-banner"}))
        assert _observer().city == "Fremont"

    def test_a_county_the_state_does_not_have(self, editor, registry):
        with pytest.raises(EventError, match="no county named"):
            record(editor, _correct(new_county="Clay County, Ray"))

    @pytest.mark.parametrize(
        "point",
        [
            {"new_lat": "36.9"},
            {"new_lat": "north", "new_lon": "-91"},
            {"new_lat": "136.9", "new_lon": "-91"},
            {"new_lat": "36.9", "new_lon": "-91", "new_address": ""},
        ],
    )
    def test_half_a_point(self, point):
        _, errors = clean(_correct(**{"new_address": "Highway 60", **point}))
        assert errors

    def test_a_sale_does_not_move_an_outlet(self):
        _, errors = clean(
            _correct(event="sold", to_owner="A", note="n", new_city="Fremont")
        )
        assert any("Only a correction" in e for e in errors)


class TestTheImport:
    def test_it_adds_an_outlet_we_do_not_crawl_once(self, tmp_path):
        first = import_registry(_file(tmp_path, OBSERVER, BANNER))
        ours = {**OBSERVER, "city": "Fremont"}
        theirs = {**BANNER, "city": "Patterson"}
        again = import_registry(_file(tmp_path, ours, theirs))
        assert (first["created"], first["kept"]) == (2, 0)
        assert (again["updated"], again["kept"]) == (1, 1)
        assert _observer().city == "Van Buren"
        assert Outlet.objects.get(pk="s-banner").city == "Patterson"

    def test_it_removes_only_an_outlet_we_crawl(self, tmp_path):
        import_registry(_file(tmp_path, OBSERVER, BANNER))
        other = {**BANNER, "outlet_id": "s-new", "source_id": "s-new"}
        counts = import_registry(_file(tmp_path, other))
        assert (counts["removed"], counts["kept"]) == (1, 1)
        assert set(Outlet.objects.values_list("pk", flat=True)) == {
            "o-observer",
            "s-new",
        }

    def test_an_outlet_we_start_to_crawl_follows_its_source(self, tmp_path):
        import_registry(_file(tmp_path, OBSERVER))
        row = {**OBSERVER, "source_id": "o-observer", "city": "Fremont"}
        counts = import_registry(_file(tmp_path, row))
        assert (counts["updated"], counts["kept"]) == (1, 0)
        assert _observer().city == "Fremont"


class TestThePage:
    def _get(self, editor, oid):
        client = Client()
        client.force_login(editor)
        return client.get(f"/outlets/{oid}/").content.decode()

    def test_the_form_corrects_one_we_do_not_crawl(self, editor, registry, census):
        assert 'name="new_address"' in self._get(editor, "o-observer")
        client = Client()
        client.force_login(editor)
        response = client.post(
            "/outlets/o-observer/",
            _correct(new_address="509 Main St, Van Buren, MO 63965"),
        )
        assert response.status_code == 302
        page = self._get(editor, "o-observer")
        assert "509 Main St" in page and "placed by address" in page

    def test_one_we_crawl_points_at_its_source_page(self, editor, registry):
        page = self._get(editor, "s-banner")
        assert 'name="new_address"' not in page
        assert "/sources/s-banner/" in page


class TestTheExport:
    """What the crawler's scripts read is the record here, not the file the
    builder published, which has no correction or event in it."""

    def _exported(self, tmp_path):
        from visuals.history_corrections import export

        export(tmp_path / "out")
        with open(tmp_path / "out" / "outlet_registry.csv", encoding="utf-8") as fh:
            return {r["outlet_id"]: r for r in csv.DictReader(fh)}

    def test_it_carries_what_was_corrected(self, editor, registry, census, tmp_path):
        before = self._exported(tmp_path)[_observer().outlet_id]
        record(editor, _correct(new_name="The Observer", to_owner="T. Pettit"))
        o = _observer()
        row = self._exported(tmp_path)[o.outlet_id]
        assert before["outlet"] != row["outlet"] == "The Observer"
        assert row["owner"] == "T. Pettit"
        assert row["map"] == ("yes" if o.on_map else "no")
        assert row["map_category"] == o.category

    def test_it_keeps_the_columns_the_table_has_no_field_for(self, registry, tmp_path):
        o = Outlet.objects.first()
        o.row = {**o.row, "type": "print native", "lists": "mpa"}
        o.save()
        row = self._exported(tmp_path)[o.outlet_id]
        assert (row["type"], row["lists"]) == ("print native", "mpa")

    def test_it_can_be_imported_again_unchanged(self, registry, tmp_path):
        def table():
            return list(
                Outlet.objects.order_by("outlet_id").values_list(
                    "outlet_id", "name", "address", "lat", "status", "on_map"
                )
            )

        was = table()
        self._exported(tmp_path)
        import_registry(tmp_path / "out" / "outlet_registry.csv")
        assert table() == was


class TestTheBuildersIds:
    """The crawler's registry builder reads `outlet_registry_as_built.csv` for
    ids: each outlet as it was imported, with no event over it."""

    def _built(self, tmp_path):
        from visuals.history_corrections import export

        export(tmp_path / "out")
        with open(
            tmp_path / "out" / "outlet_registry_as_built.csv", encoding="utf-8"
        ) as fh:
            return {r["outlet_id"]: r for r in csv.DictReader(fh)}

    def test_it_is_the_row_imported_not_the_row_corrected(
        self, editor, registry, census, tmp_path
    ):
        record(editor, _correct(new_name="The Observer", to_owner="T. Pettit"))
        row = self._built(tmp_path)[_observer().outlet_id]
        assert row["outlet"] == "Current River Observer"
        assert row["owner"] == "Taylor Pettit"
        assert row["source_id"] == ""

    def test_an_outlet_added_here_is_in_it(self, editor, registry, census, tmp_path):
        from visuals.outlet_add import add

        o = add(
            editor,
            {
                "name": "Carter County Courier",
                "type": "print native",
                "status": "print",
                "city": "Van Buren",
                "county": "Carter",
                "note": "a reader sent an issue",
            },
        )
        rows = self._built(tmp_path)
        assert rows[o.outlet_id]["outlet"] == "Carter County Courier"
        assert rows[o.outlet_id]["city"] == "Van Buren"
        assert set(rows) == set(Outlet.objects.values_list("outlet_id", flat=True))
