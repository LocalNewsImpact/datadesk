"""Ownership over the years: who held each newsroom at the end of each year.

A chart type (`ownersankey`) drawn from the outlet registry and its dated
events. One owner -- the focus -- is in colour; the newsrooms drawn are the
ones it has held and the ones its sellers still hold. The rules are in
`visuals.ownership`; `renderOwnerSankey` only lays them out.
"""

import datetime as dt
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import User

from accounts.models import DATADESK, Grant
from visuals.models import Outlet, OutletEvent, Visual
from visuals.ownership import (
    CLOSED,
    MERGED,
    NOT_ON_RECORD,
    End,
    OwnershipError,
    exits_of,
    first_year_of,
    holder_at,
    holder_name,
    order_holders,
    run_ownership,
)

D = dt.date
ROOT = Path(__file__).resolve().parent.parent
JS = (ROOT / "static/js/datadesk-chart.js").read_text()
TODAY = D(2026, 12, 30)
CHERRY = "CherryRoad Media"
GANNETT = "GateHouse Media / Gannett"

db = pytest.mark.django_db(databases=["default", "crawler"])


def ev(kind, day, frm="", to="", pk=0):
    return SimpleNamespace(
        event=kind, effective_date=day, from_owner=frm, to_owner=to, pk=pk
    )


def end_of(year):
    return D(year, 12, 31)


# --- one company, however it is spelled ---------------------------------------


class TestAHolderIsOneCompany:
    @pytest.mark.parametrize(
        "spelled,holder",
        [
            ("CherryRoad Media, Inc.", CHERRY),
            ("CherryRoad Media", CHERRY),
            ("GateHouse Media", GANNETT),
            ("Gannett Co., Inc.", GANNETT),
            ("Mike and Sue Scott", "NEMOnews Media Group"),
            ("NEMOnews Media Group, LLC (Mike and Sue Scott)", "NEMOnews Media Group"),
            ("Concord Publishing House Inc., Cape Girardeau", "Rust Communications"),
            ("Gary W. Rust (Butler County Publishing)", "Rust Communications"),
            ("Rust Communications", "Rust Communications"),
        ],
    )
    def test_the_groups_file_names_it(self, spelled, holder):
        assert holder_name(spelled) == holder

    def test_what_follows_a_parenthesis_is_dropped(self):
        assert (
            holder_name("Williams Communications (Dennis and Debra Williams)")
            == "Williams Communications"
        )

    def test_an_unlisted_name_is_itself_without_its_company_suffix(self):
        assert holder_name("Lakeway Publishers, Inc.") == "Lakeway Publishers"
        assert holder_name("Phillips Media Group  LLC") == "Phillips Media Group"

    def test_no_name_is_no_holder(self):
        assert holder_name("") == ""
        assert holder_name(None) == ""
        assert holder_name("Unknown") == ""

    def test_a_rule_fits_a_whole_name_or_a_part_of_one(self):
        rules = (("is", "scottpublishing", "Scott"), ("contains", "ridge", "Ridge"))
        assert holder_name("Scott Publishing", rules) == "Scott"
        assert holder_name("Scott Publishing West", rules) == "Scott Publishing West"
        assert holder_name("Blue Ridge Papers", rules) == "Ridge"

    def test_every_line_of_the_file_is_a_rule(self):
        from visuals.ownership import GROUPS_FILE, groups

        lines = GROUPS_FILE.read_text().strip().splitlines()
        assert lines[0] == "holder,match,text"
        assert len(groups()) == len(lines) - 1
        assert {kind for kind, _text, _holder in groups()} <= {"is", "contains"}


# --- who held it on a day -----------------------------------------------------


class TestTheHolderOnADay:
    def test_before_a_sale_the_seller_held_it(self):
        """A sale names who owned the paper until then, which is the only
        record of the years before it."""
        sale = [ev("sold", D(2021, 6, 1), "GateHouse Media", "CherryRoad Media, Inc.")]
        assert holder_at(sale, end_of(2020)) == GANNETT
        assert holder_at(sale, end_of(2021)) == CHERRY
        assert holder_at(sale, end_of(2026)) == CHERRY

    def test_the_next_sale_decides_not_the_last_one(self):
        """Between two sales that disagree, the later one's seller is who
        held it: the earlier buyer sold on undated."""
        history = [
            ev("sold", D(2016, 9, 23), "Waters family", "GateHouse Media", pk=1),
            ev("sold", D(2022, 3, 1), "Westplex Media Group", CHERRY, pk=2),
        ]
        assert holder_at(history, end_of(2015)) == "Waters family"
        assert holder_at(history, end_of(2019)) == "Westplex Media"
        assert holder_at(history, end_of(2022)) == CHERRY

    def test_a_sale_naming_no_seller_falls_back_to_the_buyer_before(self):
        history = [
            ev("sold", D(2010, 1, 1), "", "Lakeway Publishers", pk=1),
            ev("sold", D(2024, 5, 1), "", CHERRY, pk=2),
        ]
        assert holder_at(history, end_of(2023)) == "Lakeway Publishers"

    def test_a_sale_naming_no_seller_and_nothing_before_is_not_on_record(self):
        sale = [ev("sold", D(2024, 5, 1), "", CHERRY)]
        assert holder_at(sale, end_of(2023), "CherryRoad Media") == NOT_ON_RECORD

    def test_before_its_launch_a_newsroom_does_not_exist(self):
        launch = [ev("launched", D(2023, 8, 5), "", "Sue Jones Curry")]
        assert holder_at(launch, end_of(2022)) is None
        assert holder_at(launch, end_of(2023)) == "Sue Jones Curry"

    def test_a_launch_naming_nobody_leaves_the_registrys_owner(self):
        launch = [ev("launched", D(2023, 8, 5))]
        assert holder_at(launch, end_of(2022), "Troutman Media LLC") is None
        assert holder_at(launch, end_of(2024), "Troutman Media LLC") == "Troutman Media"

    def test_a_dated_closure_ends_it(self):
        history = [
            ev("sold", D(2021, 6, 1), "Gannett", CHERRY, pk=1),
            ev("closed", D(2024, 2, 1), pk=2),
        ]
        assert holder_at(history, end_of(2023)) == CHERRY
        assert holder_at(history, end_of(2024)) == End(CLOSED)
        assert holder_at(history, end_of(2026)) == End(CLOSED)

    def test_a_dated_merger_ends_it(self):
        merged = [ev("merged", D(2022, 7, 1))]
        assert holder_at(merged, end_of(2021), "Paxton Media Group LLC") == (
            "Paxton Media Group"
        )
        assert holder_at(merged, end_of(2022), "Paxton Media Group LLC") == End(MERGED)

    def test_a_relaunch_reopens_it(self):
        """The Branson Tri-Lakes News closed July 16 and relaunched Aug. 4:
        a newsroom at the end of that year."""
        history = [ev("closed", D(2026, 7, 16)), ev("relaunched", D(2026, 8, 4))]
        assert holder_at(history, D(2026, 7, 20), "Lancaster Management") == End(CLOSED)
        assert holder_at(history, end_of(2026), "Lancaster Management") == (
            "Lancaster Management"
        )

    def test_with_no_ownership_event_the_registrys_owner_held_it_throughout(self):
        assert holder_at([], end_of(2018), "News-Press & Gazette Co.") == (
            "News-Press & Gazette"
        )
        assert holder_at([], end_of(2026), "News-Press & Gazette Co.") == (
            "News-Press & Gazette"
        )

    def test_with_no_event_and_no_owner_nobody_is_on_record(self):
        assert holder_at([], end_of(2020), "") == NOT_ON_RECORD


# --- leaving the focus --------------------------------------------------------


class TestAnExitIsAStub:
    def test_a_sale_by_the_focus_is_one_labelled_period_then_nothing(self):
        states = ["Gannett", CHERRY, CHERRY, "Lisa Craft", "Lisa Craft"]
        assert exits_of(states, CHERRY) == [
            "Gannett",
            CHERRY,
            CHERRY,
            End("Sold to Lisa Craft"),
            None,
        ]

    def test_a_closure_under_the_focus_says_closed(self):
        states = [CHERRY, End(CLOSED), End(CLOSED)]
        assert exits_of(states, CHERRY) == [CHERRY, End(CLOSED), None]

    def test_a_closure_under_another_holder_simply_stops(self):
        states = ["Rust Communications", End(CLOSED), End(CLOSED)]
        assert exits_of(states, CHERRY) == ["Rust Communications", None, None]

    def test_a_sale_between_two_others_is_followed(self):
        states = ["Gannett", "Westplex Media", "Westplex Media"]
        assert exits_of(states, CHERRY) == states


# --- where each band is drawn -------------------------------------------------


class TestTheOrderOfTheBands:
    def test_first_sellers_above_exits_then_the_focus_then_later_sellers(self):
        seqs = [
            ["Gannett", CHERRY, CHERRY, CHERRY],
            ["Gannett", "Gannett", "Gannett", "Gannett"],
            ["Rust", "Rust", CHERRY, CHERRY],
            ["Lakeway", "Lakeway", "Lakeway", CHERRY],
            ["Gannett", CHERRY, End("Sold to Lisa Craft"), None],
        ]
        assert [(h["holder"], h["kind"]) for h in order_holders(seqs, CHERRY)] == [
            ("Gannett", "holder"),
            ("Sold to Lisa Craft", "exit"),
            (CHERRY, "focus"),
            ("Rust", "holder"),
            ("Lakeway", "holder"),
        ]

    def test_nobody_is_above_a_focus_that_already_held_newsrooms(self):
        """A ribbon arriving from above would cross everything the band
        already holds."""
        seqs = [[CHERRY, CHERRY, CHERRY], ["Gannett", CHERRY, CHERRY]]
        assert [h["holder"] for h in order_holders(seqs, CHERRY)] == [CHERRY, "Gannett"]

    def test_a_buyer_shares_the_row_of_the_seller_it_replaced(self):
        """Guy and Leslie Speckman sold their one paper to Ken and Brent
        Rosenauer, who sold it to CherryRoad: one row, one paper."""
        seqs = [
            ["Gannett", CHERRY, CHERRY, CHERRY],
            ["Speckman", "Rosenauer", "Rosenauer", CHERRY],
        ]
        rows = {h["holder"]: h["row"] for h in order_holders(seqs, CHERRY)}
        assert rows["Speckman"] == rows["Rosenauer"]
        assert len(set(rows.values())) == 3

    def test_a_buyer_with_newsrooms_of_its_own_keeps_its_own_row(self):
        seqs = [
            ["Gannett", CHERRY, CHERRY],
            ["Speckman", "Rosenauer", CHERRY],
            ["Rosenauer", "Rosenauer", "Rosenauer"],
        ]
        rows = {h["holder"]: h["row"] for h in order_holders(seqs, CHERRY)}
        assert rows["Speckman"] != rows["Rosenauer"]

    def test_a_holder_that_never_sold_to_the_focus_sits_beyond_its_buyer(self):
        seqs = [
            ["Gannett", CHERRY, CHERRY, CHERRY],
            ["Rust", "Rust", CHERRY, CHERRY],
            ["Rust", "Rust", "Rust", "Rust"],
            ["Waters", "Waters", "Rust", "Rust"],
        ]
        assert [h["holder"] for h in order_holders(seqs, CHERRY)] == [
            "Gannett",
            CHERRY,
            "Rust",
            "Waters",
        ]

    def test_the_order_is_the_same_whatever_order_the_newsrooms_come_in(self):
        seqs = [
            ["Gannett", CHERRY, CHERRY],
            ["Rust", "Rust", CHERRY],
            ["Lakeway", "Lakeway", CHERRY],
            ["Westplex", "Westplex", CHERRY],
        ]
        assert order_holders(seqs, CHERRY) == order_holders(seqs[::-1], CHERRY)


# --- the first year -----------------------------------------------------------


class TestTheFirstYear:
    def test_a_year(self):
        assert first_year_of("2019", TODAY) == 2019
        assert first_year_of("", TODAY) is None

    @pytest.mark.parametrize("bad", ["19", "2019-03", "soon", "2027", "1950"])
    def test_anything_else_is_refused(self, bad):
        with pytest.raises(OwnershipError):
            first_year_of(bad, TODAY)


# --- the feed -----------------------------------------------------------------


def _outlet(oid, name, owner, *, state="MO", on_map=True, status="active"):
    return Outlet.objects.create(
        outlet_id=oid,
        name=name,
        owner=owner,
        state=state,
        city="Somewhere",
        status=status,
        on_map=on_map,
        category="not collected",
        row={},
    )


@pytest.fixture
def recorder():
    return User.objects.create_user("recorder", email="r@localnewsimpact.org")


def _event(recorder, oid, kind, day, frm="", to="", **more):
    return OutletEvent.objects.create(
        outlet_id=oid,
        outlet_name=more.pop("name", oid),
        event=kind,
        effective_date=day,
        date_precision="day" if day else "",
        from_owner=frm,
        to_owner=to,
        recorded_by=recorder,
        **more,
    )


@pytest.fixture
def registry(recorder):
    """CherryRoad bought two papers from Gannett in 2021 and one from Rust
    in 2022, sold one on in 2023 and closed one in 2024."""
    _outlet("a", "Mexico Ledger", "CherryRoad Media, Inc.")
    _event(recorder, "a", "sold", D(2021, 6, 1), "GateHouse Media", "CherryRoad Media")
    _outlet("b", "Boonville Daily News", "Lisa Craft")
    _event(recorder, "b", "sold", D(2021, 6, 1), "Gannett", "CherryRoad Media, Inc.")
    _event(recorder, "b", "sold", D(2023, 4, 1), "CherryRoad Media", "Lisa Craft")
    _outlet("c", "Cassville Democrat", "CherryRoad Media")
    _event(recorder, "c", "sold", D(2022, 3, 1), "Rust Communications", CHERRY)
    _outlet("d", "Old Paper", "CherryRoad Media", on_map=False, status="closed")
    _event(recorder, "d", "sold", D(2021, 6, 1), "Gannett", CHERRY)
    _event(recorder, "d", "closed", D(2024, 2, 1))
    # What the sellers still hold, with no event at all.
    _outlet("e", "Columbia Daily Tribune", "Gannett Co., Inc.")
    _outlet("f", "Southeast Missourian", "Rust Communications")
    _outlet("g", "Daily American Republic", "Concord Publishing House")
    # Nobody the chart is about.
    _outlet("h", "Columbia Missourian", "Missourian Publishing Association")
    # Rust's, and in Illinois.
    _outlet("i", "Illinois Paper", "Rust Communications", state="IL")
    # Rust's on paper, but a legal sheet the map does not draw.
    _outlet("j", "Legal Record", "Rust Communications", on_map=False, status="legal")


CONFIG = {"focus_owner": "cherryroad media, inc.", "first_year": "2020"}


def _feed(**more):
    return run_ownership({**CONFIG, **more}, today=TODAY)


@db
class TestTheFeed:
    def test_columns_run_from_the_year_before_the_first_to_this_year(self, registry):
        meta = _feed()["meta"]
        assert meta["periods"] == [str(y) for y in range(2019, 2027)]
        # The first column is where things stood before the first year.
        assert meta["labels"][0] == ""
        assert meta["labels"][1:] == [str(y) for y in range(2020, 2027)]
        assert meta["focus"] == CHERRY

    def test_it_draws_what_the_focus_held_and_what_its_sellers_still_hold(
        self, registry
    ):
        names = {n["Newsroom"] for n in _feed()["newsrooms"]}
        assert names == {
            "Mexico Ledger",
            "Boonville Daily News",
            "Cassville Democrat",
            "Old Paper",
            "Columbia Daily Tribune",
            "Southeast Missourian",
            "Daily American Republic",
        }

    def test_a_newsroom_is_a_cell_per_period(self, registry):
        rows = {n["Newsroom"]: n for n in _feed()["newsrooms"]}
        ledger = rows["Mexico Ledger"]
        assert (ledger["2019"], ledger["2020"], ledger["2021"], ledger["2026"]) == (
            GANNETT,
            GANNETT,
            CHERRY,
            CHERRY,
        )
        assert rows["Southeast Missourian"]["2019"] == "Rust Communications"
        # Two spellings of one company are one band.
        assert rows["Daily American Republic"]["2026"] == "Rust Communications"

    def test_a_newsroom_the_focus_sold_ends_at_its_buyer(self, registry):
        sold = next(n for n in _feed()["newsrooms"] if n["Newsroom"].startswith("Boon"))
        assert (sold["2022"], sold["2023"], sold["2024"], sold["2026"]) == (
            CHERRY,
            "Sold to Lisa Craft",
            "",
            "",
        )

    def test_a_newsroom_the_focus_closed_ends_at_closed(self, registry):
        closed = next(n for n in _feed()["newsrooms"] if n["Newsroom"] == "Old Paper")
        assert (closed["2023"], closed["2024"], closed["2025"]) == (CHERRY, CLOSED, "")

    def test_the_bands_are_listed_top_to_bottom(self, registry):
        assert [(h["holder"], h["kind"]) for h in _feed()["holders"]] == [
            (GANNETT, "holder"),
            ("Sold to Lisa Craft", "exit"),
            (CLOSED, "exit"),
            (CHERRY, "focus"),
            ("Rust Communications", "holder"),
        ]

    def test_a_retracted_sale_did_not_happen(self, registry, recorder):
        sale = OutletEvent.objects.get(outlet_id="c", event="sold")
        _event(recorder, "c", "retraction", None, retracts=sale)
        rows = {n["Newsroom"]: n for n in _feed()["newsrooms"]}
        # With no sale on record the registry's owner held it throughout.
        assert rows["Cassville Democrat"]["2019"] == CHERRY

    def test_an_undated_event_places_nothing(self, registry, recorder):
        _event(recorder, "f", "owner_changed", None, "Rust Communications", CHERRY)
        rows = {n["Newsroom"]: n for n in _feed()["newsrooms"]}
        assert rows["Southeast Missourian"]["2026"] == "Rust Communications"

    def test_an_exit_with_no_date_is_left_out_and_named(self, registry, recorder):
        """The events leave it with the focus; the registry says another
        owner has it. It left on a day nobody recorded."""
        _outlet("k", "Kirksville Daily Express", "Carpenter Media Group")
        _event(recorder, "k", "sold", D(2021, 6, 1), "Gannett", CHERRY)
        feed = _feed()
        assert "Kirksville Daily Express" not in {
            n["Newsroom"] for n in feed["newsrooms"]
        }
        assert feed["meta"]["left_out"] == ["Kirksville Daily Express"]

    def test_with_no_first_year_it_starts_the_year_before_the_first_purchase(
        self, registry
    ):
        meta = _feed(first_year="")["meta"]
        assert meta["periods"][0] == "2019"
        assert meta["labels"][1] == "2020"

    def test_the_noun_is_the_authors(self, registry):
        assert _feed()["meta"]["noun"] == "newsroom"
        assert _feed(unit_noun=" paper ")["meta"]["noun"] == "paper"

    def test_no_owner_named_is_refused(self, registry):
        with pytest.raises(OwnershipError, match="Name the owner"):
            run_ownership({}, today=TODAY)

    def test_an_owner_that_held_nothing_is_refused(self, registry):
        with pytest.raises(OwnershipError, match="Nobody Media"):
            run_ownership({"focus_owner": "Nobody Media"}, today=TODAY)


# --- the walk -----------------------------------------------------------------


@pytest.fixture
def author(client):
    user = User.objects.create_user("designer", email="d@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="", role="editor")
    client.force_login(user)
    return user


def _visual(author, **config):
    return Visual.objects.create(
        slug="who-owns",
        title="Who owns",
        template="builder",
        source_kind="corpus",
        created_by=author,
        config={"kind": "ownersankey", **config},
    )


@db
class TestTheChartType:
    def test_it_is_offered_and_needs_no_sankey_library(self):
        from visuals.builder import CHART_KINDS, libs_for
        from visuals.types import BY_ID

        assert "ownersankey" in CHART_KINDS
        assert libs_for("ownersankey") == ("d3",), "its layout is its own"
        assert BY_ID["ownersankey"].family == BY_ID["sankey"].family
        assert BY_ID["ownersankey"].roles == ()

    def test_its_walk_is_type_look_publish(self, author):
        from visuals.steps import steps_for

        assert [s.slug for s in steps_for(_visual(author))] == [
            "type",
            "theme",
            "publish",
        ]

    def test_the_look_step_offers_its_options(self, client, author, crawler_schema):
        visual = _visual(author)
        body = client.get(
            f"/visuals/builder/{visual.slug}/step/theme/"
        ).content.decode()
        for name in ("focus_owner", "first_year", "unit_noun", "focus_colour"):
            assert f'name="opt-{name}"' in body, name

    def test_the_look_step_saves_them(self, client, author, crawler_schema):
        visual = _visual(author)
        client.post(
            f"/visuals/builder/{visual.slug}/step/theme/",
            {
                "opt-focus_owner": " CherryRoad Media ",
                "opt-first_year": "2019",
                "opt-unit_noun": "newsroom",
                "opt-focus_colour": "2",
            },
        )
        visual.refresh_from_db()
        assert visual.config["focus_owner"] == "CherryRoad Media"
        assert visual.config["first_year"] == "2019"
        assert visual.config["focus_colour"] == "2"

    def test_a_first_year_that_is_not_a_year_is_refused_where_it_was_typed(
        self, client, author, crawler_schema
    ):
        visual = _visual(author)
        page = client.post(
            f"/visuals/builder/{visual.slug}/step/theme/",
            {"opt-focus_owner": "CherryRoad Media", "opt-first_year": "last spring"},
        )
        assert "First year is a year" in page.content.decode()
        visual.refresh_from_db()
        assert "first_year" not in visual.config

    def test_its_sentence_names_the_owner_and_the_year(self, author):
        from visuals.sentence import is_complete, parts_for

        visual = _visual(author)
        assert not is_complete(visual), "it cannot draw until an owner is named"
        visual.config.update({"focus_owner": "CherryRoad Media", "first_year": "2019"})
        text = " ".join(p for lead, t, _ in parts_for(visual) for p in (lead, t) if p)
        assert text == "ownership over the years of CherryRoad Media since 2019"
        assert is_complete(visual)

    def test_its_feed_is_the_registrys_whatever_source_it_was_made_with(
        self, author, registry, crawler_schema
    ):
        from visuals.services import fetch_source_data

        for source in ("corpus", "registry"):
            visual = Visual(
                source_kind=source, config={"kind": "ownersankey", **CONFIG}
            )
            assert set(fetch_source_data(visual)) == {"newsrooms", "holders", "meta"}

    def test_a_feed_it_cannot_draw_says_why(self, author, registry, crawler_schema):
        from visuals.services import DataSourceError, fetch_source_data

        with pytest.raises(DataSourceError, match="Name the owner"):
            fetch_source_data(_visual(author))


@db
class TestTheWalk:
    def test_to_a_working_embed(self, client, author, registry, crawler_schema):
        """Made on the new-visual form, typed, styled, published, and read by
        somebody with no session -- the walk every chart type must survive."""
        from django.test import Client

        client.post(
            "/visuals/builder/new/",
            {"title": "CherryRoad over the years", "source_kind": "corpus"},
        )
        visual = Visual.objects.get(slug="cherryroad-over-the-years")

        def press(name, **fields):
            got = client.post(
                f"/visuals/builder/{visual.slug}/step/{name}/", dict(fields, stay="1")
            )
            assert got.status_code in (200, 302), f"{name}: {got.status_code}"
            visual.refresh_from_db()

        press("type", kind="ownersankey")
        press(
            "theme",
            theme="rji",
            **{"opt-focus_owner": "CherryRoad Media", "opt-first_year": "2020"},
        )
        press("publish", do="publish")
        assert visual.status == Visual.PUBLISHED
        pinned = visual.pinned_snapshot.data
        assert len(pinned["newsrooms"]) == 7
        assert pinned["meta"]["focus"] == CHERRY
        page = Client().get(f"/embed/{visual.slug}/")
        assert page.status_code == 200
        body = page.content.decode()
        assert '"kind": "ownersankey"' in body
        assert "d3.min.js" in body and "d3-sankey" not in body


# --- the renderer -------------------------------------------------------------


def _body(fn):
    body = JS[JS.index(f"function {fn}(") :]
    return body[: body.index("\n  function ")]


def test_the_runtime_routes_the_kind_to_its_renderer():
    route = 'if (kind === "ownersankey") return renderOwnerSankey('
    assert route + "el, config, rows, t, width);" in JS
    # Its payload is an object of lists, so "no rows" is its own to judge.
    payload = JS[JS.index("const objectPayload =") :]
    assert '"ownersankey"' in payload[: payload.index("if (!objectPayload")]


def test_the_renderer_reads_only_what_the_type_declares():
    from visuals.types import BY_ID, SHARED_OPTIONS

    declared = {o.id for o in BY_ID["ownersankey"].options} | set(SHARED_OPTIONS)
    read = set(
        re.findall(r"config\.([a-zA-Z_][a-zA-Z_0-9]*)", _body("renderOwnerSankey"))
    )
    assert read <= declared, read - declared


def test_it_carries_the_hover_layer_and_no_native_title():
    body = _body("renderOwnerSankey")
    assert "tooltip(el)" in body
    # A ribbon, a band at a year, and a name each answer the pointer.
    assert body.count("interactive(") == 3, "a mark stopped answering"
    assert 'append("title")' not in body


def test_a_ribbon_isolates_its_branch_and_a_band_what_the_holder_held_then():
    body = _body("renderOwnerSankey")
    assert "branchOf(other) === target" in body
    assert "branchOf(other).seq[target.k] === target.h" in body


def test_the_focus_takes_a_palette_slot_and_the_rest_one_grey():
    """Solid fills and no node bars: one colour that follows the theme, and
    the report's warm grey for everybody else."""
    body = _body("renderOwnerSankey")
    assert "t.series[" in body and "config.focus_colour" in body
    assert '"#c9c6bc"' in body
    assert "d3.sankey" not in body
    # A band is solid: a ribbon has no edge of the page's colour, and is
    # edged in its own fill so two that touch leave no seam. The lines
    # inside a band are the page's colour, in dark as in light, each with
    # an id of its own.
    ribbons = body[body.index("const ribbons =") : body.index("const FADES =")]
    assert "t.surface" not in ribbons
    assert '.attr("stroke", run.fill)' in ribbons
    assert '.attr("stop-color", t.surface)' in body
    assert 'uid("dd-own-cut")' in body
    assert '.attr("gradientUnits", "userSpaceOnUse")' in body


def test_it_is_laid_out_in_the_width_it_is_given():
    body = _body("renderOwnerSankey")
    assert "svgRoot(width, height, t, { centred: false })" in body
    assert "roomFor" not in body, "it is handed its width; it does not measure one"
    # In the document before a label is measured.
    assert body.index("el.replaceChildren(svg.node());") < body.index(
        "getComputedTextLength"
    )
    assert "trimTo(" in body


def test_the_labels_are_the_ones_the_figure_reads_by():
    body = _body("renderOwnerSankey")
    assert "`Still owns ${many(counts[h][last])}`" in body
    # The count in regular weight, then the name bold in its colour.
    assert "{ text: name, bold: true, fill: gold }" in body
    # The focus and the holders that still own something are a point larger.
    assert "const big = fs + 1;" in body
    assert "size: owns ? big : fs" in body


HARNESS = """
global.window = global;
global.document = {
  addEventListener() {}, querySelectorAll: () => [],
  documentElement: { dataset: { theme: "light" } },
};
global.matchMedia = () => ({ matches: false });
RUNTIME
const T = DatadeskChart.__test;
const data = DATA;
const graph = T.ownerSankeyGraph(data);
const lay = T.ownerSankeyLayout(graph, 4, 18, 20);
const name = (h) => (h < 0 ? null : graph.holders[h].holder);
console.log(JSON.stringify({
  branches: graph.branches.map((b) => ({
    n: b.n, names: b.names, seq: b.seq.map(name), y: b.y,
  })),
  counts: Object.fromEntries(graph.holders.map((h, i) => [h.holder, graph.counts[i]])),
  slot: Object.fromEntries(graph.holders.map((h, i) => [h.holder, lay.slot[i]])),
  focus: name(graph.focus),
  height: lay.height,
  cuts: T.ownerSankeyDividers(graph, 4).map((d) => ({
    k: d.k, upper: d.upper.names, lower: d.lower.names, fade: d.fade,
    y0: d.y0, y1: d.y1,
  })),
}));
"""

DATA = {
    "meta": {
        "periods": ["2019", "2020", "2021"],
        "labels": ["", "2020", "2021"],
        "noun": "newsroom",
    },
    "holders": [
        {"holder": "Gannett", "kind": "holder", "row": 0},
        {"holder": "Sold to Lisa Craft", "kind": "exit", "row": 1},
        {"holder": CHERRY, "kind": "focus", "row": 2},
        {"holder": "Speckman", "kind": "holder", "row": 3},
        {"holder": "Rosenauer", "kind": "holder", "row": 3},
    ],
    "newsrooms": [
        {"Newsroom": "A", "2019": "Gannett", "2020": CHERRY, "2021": CHERRY},
        {"Newsroom": "B", "2019": "Gannett", "2020": CHERRY, "2021": CHERRY},
        {"Newsroom": "C", "2019": "Gannett", "2020": "Gannett", "2021": "Gannett"},
        {
            "Newsroom": "D",
            "2019": "Gannett",
            "2020": CHERRY,
            "2021": "Sold to Lisa Craft",
        },
        {"Newsroom": "E", "2019": "Speckman", "2020": "Rosenauer", "2021": CHERRY},
        {"Newsroom": "F", "2019": "", "2020": "", "2021": ""},
    ],
}


def test_the_graph_and_its_layout(tmp_path):
    """Read out of the runtime: the branches, each band's count per year,
    and where the layout puts them."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the runtime in")
    # From a file: the runtime is longer than one argument may be.
    where = tmp_path / "harness.js"
    where.write_text(HARNESS.replace("RUNTIME", JS).replace("DATA", json.dumps(DATA)))
    done = subprocess.run([node, str(where)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-2000:]
    got = json.loads(done.stdout)

    # Newsrooms with the same holder in every period are one branch; a
    # newsroom held by nobody drawn is in none.
    by_names = {tuple(b["names"]): b for b in got["branches"]}
    assert set(by_names) == {("A", "B"), ("C",), ("D",), ("E",)}
    assert by_names[("A", "B")]["n"] == 2
    assert by_names[("D",)]["seq"] == ["Gannett", CHERRY, "Sold to Lisa Craft"]
    # A band is as thick as what the holder held at the end of that year.
    assert got["counts"]["Gannett"] == [4, 1, 1]
    assert got["counts"][CHERRY] == [0, 3, 3]
    assert got["focus"] == CHERRY

    # Every band keeps one row, top to bottom in the feed's order.
    slot = got["slot"]
    assert (
        slot["Gannett"] < slot["Sold to Lisa Craft"] < slot[CHERRY] < slot["Speckman"]
    )
    # Two holders of one row share its line.
    assert slot["Speckman"] == slot["Rosenauer"]

    # Inside Gannett's band in 2019 what stays is above what leaves
    # downward for the focus.
    assert by_names[("C",)]["y"][0] < by_names[("A", "B")]["y"][0]
    # Inside the focus band what leaves upward, to its exit, is on top,
    # and a later purchase is stacked under an earlier one.
    assert by_names[("D",)]["y"][1] < by_names[("A", "B")]["y"][1]
    assert by_names[("A", "B")]["y"][2] < by_names[("E",)]["y"][2]
    # A branch has no place in a year nobody drawn held it.
    assert by_names[("D",)]["y"][2] is not None
    assert by_names[("E",)]["y"][0] == slot["Speckman"]
    # The branches of a band stack without a gap: 4px a newsroom.
    assert by_names[("A", "B")]["y"][1] - by_names[("D",)]["y"][1] == 4


STAYS = {
    "meta": {
        "periods": ["2019", "2020", "2021", "2022"],
        "labels": ["", "2020", "2021", "2022"],
        "noun": "newsroom",
    },
    "holders": [
        {"holder": "Gannett", "kind": "holder", "row": 0},
        {"holder": CHERRY, "kind": "focus", "row": 1},
        {"holder": "Rust", "kind": "holder", "row": 2},
    ],
    "newsrooms": [
        {
            "Newsroom": "G1",
            "2019": "Gannett",
            **dict.fromkeys(["2020", "2021", "2022"], CHERRY),
        },
        {
            "Newsroom": "G2",
            "2019": "Gannett",
            "2020": "Gannett",
            "2021": CHERRY,
            "2022": CHERRY,
        },
        {
            "Newsroom": "G3",
            **dict.fromkeys(["2019", "2020", "2021", "2022"], "Gannett"),
        },
        {
            "Newsroom": "R1",
            "2019": "Rust",
            **dict.fromkeys(["2020", "2021", "2022"], CHERRY),
        },
        {
            "Newsroom": "R2",
            "2019": "Rust",
            "2020": "Rust",
            "2021": CHERRY,
            "2022": CHERRY,
        },
        {
            "Newsroom": "R3",
            "2019": "Rust",
            "2020": "Rust",
            "2021": "Rust",
            "2022": CHERRY,
        },
        {"Newsroom": "R4", **dict.fromkeys(["2019", "2020", "2021", "2022"], "Rust")},
        {"Newsroom": "R5", **dict.fromkeys(["2019", "2020", "2021", "2022"], "Rust")},
    ],
}


def test_a_branch_keeps_its_place_in_a_band(tmp_path):
    """Restacked every year, the papers Rust kept bent upward the year four
    others were sold, and a reader takes a bend for an event. A branch has
    one height for as long as one holder has it; what leaves leaves a gap."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the runtime in")
    where = tmp_path / "harness.js"
    where.write_text(HARNESS.replace("RUNTIME", JS).replace("DATA", json.dumps(STAYS)))
    done = subprocess.run([node, str(where)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-2000:]
    got = json.loads(done.stdout)

    by_names = {tuple(b["names"]): b for b in got["branches"]}
    for names, branch in by_names.items():
        for k in range(1, len(branch["seq"])):
            if branch["seq"][k] == branch["seq"][k - 1]:
                assert branch["y"][k] == branch["y"][k - 1], (names, k, branch["y"])
    # What stays is one straight bar from the first year to the last.
    assert len(set(by_names[("R4", "R5")]["y"])) == 1
    assert len(set(by_names[("G3",)]["y"])) == 1

    # Leavers sit on the side they leave by, the first to go outermost:
    # under what Gannett keeps, over what Rust keeps.
    gannett = [by_names[(n,)]["y"][0] for n in ("G3", "G2", "G1")]
    assert gannett == sorted(gannett) and len(set(gannett)) == 3
    rust = [by_names[n]["y"][0] for n in (("R1",), ("R2",), ("R3",), ("R4", "R5"))]
    assert rust == sorted(rust) and len(set(rust)) == 4
    # Nothing shares a place in a year: 4px a newsroom, no overlap.
    for k in range(4):
        spans = sorted(
            (b["y"][k], b["y"][k] + 4 * b["n"], b["seq"][k])
            for b in got["branches"]
            if b["y"][k] is not None
        )
        for (_y0, foot, _h0), (y1, _f, _h1) in zip(spans, spans[1:], strict=False):
            assert foot <= y1, (k, spans)


def test_a_dividing_line_shows_only_near_a_branch(tmp_path):
    """A band reads as solid. The line between two of its ribbons fades in
    over the year before they part and out over the year after they join;
    anywhere else it rules a band into strips that mean nothing."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the runtime in")
    where = tmp_path / "harness.js"
    where.write_text(HARNESS.replace("RUNTIME", JS).replace("DATA", json.dumps(STAYS)))
    done = subprocess.run([node, str(where)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-2000:]
    got = json.loads(done.stdout)
    cuts = {
        (c["k"], tuple(c["upper"]), tuple(c["lower"])): c["fade"] for c in got["cuts"]
    }
    assert len(cuts) == len(got["cuts"]), "a boundary was drawn twice"

    # Rust keeps R4 and R5 throughout, sells R1 in 2020, R2 in 2021 and R3
    # in 2022. Columns are 2019, 2020, 2021, 2022; segment k runs k to k+1.
    # R2 leaves after segment 0, so its line to R3 fades in there.
    assert cuts[(0, ("R2",), ("R3",))] == "in"
    # R3 leaves after segment 1: its line to what stays fades in on the
    # segment ending the last year it is there, and on no other.
    assert cuts[(1, ("R3",), ("R4", "R5"))] == "in"
    assert (0, ("R3",), ("R4", "R5")) not in cuts
    # What Rust keeps, alone in its band, has no line at all.
    assert not [c for c in cuts if c[0] == 2 and "R4" in c[1] + c[2]]
    # R1 is gone before segment 0 ends: never together with R2, no line.
    assert not [c for c in cuts if c[1] == ("R1",) and c[2] == ("R2",)]

    # G1 and R1 join the focus in 2020: their line fades out over the
    # segment that starts there and is gone after it.
    assert cuts[(1, ("G1",), ("R1",))] == "out"
    assert (2, ("G1",), ("R1",)) not in cuts
    # G2 joins under R1 in 2021: out over the last segment, with no fade
    # in toward the chart's right edge.
    assert cuts[(2, ("R1",), ("G2",))] == "out"
    # Nothing fades out from the first column: it is not a branch.
    assert all(fade == "in" for (k, _u, _l), fade in cuts.items() if k == 0)
    # A line lies on the boundary: the top of the lower ribbon.
    by_names = {tuple(b["names"]): b for b in got["branches"]}
    for c in got["cuts"]:
        lower = by_names[tuple(c["lower"])]
        assert (c["y0"], c["y1"]) == (lower["y"][c["k"]], lower["y"][c["k"] + 1])


def test_a_gap_a_departed_branch_left_is_not_divided(tmp_path):
    """Gannett sells D in 2020 and keeps C above and nothing below it; the
    focus holds A, B over the space D left. Ribbons that do not touch have
    no boundary to draw."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the runtime in")
    where = tmp_path / "harness.js"
    where.write_text(HARNESS.replace("RUNTIME", JS).replace("DATA", json.dumps(DATA)))
    done = subprocess.run([node, str(where)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-2000:]
    got = json.loads(done.stdout)
    by_names = {tuple(b["names"]): b for b in got["branches"]}
    # In 2021 the focus holds A, B and E with D's old place empty above.
    assert by_names[("A", "B")]["y"][2] + 8 == by_names[("E",)]["y"][2]
    for c in got["cuts"]:
        upper, lower = by_names[tuple(c["upper"])], by_names[tuple(c["lower"])]
        for k in (c["k"], c["k"] + 1):
            assert upper["y"][k] + 4 * upper["n"] == lower["y"][k], c
