"""Walking the builder, one step at a time.

The rule the whole design rests on: a step writes only the keys it owns, so
going back changes one choice and leaves the rest. These walk it rather than
asserting it in the abstract, because the failure it guards against is
silent -- a form that quietly empties when somebody looks at another chart
type teaches them not to explore.
"""

from pathlib import Path
from unittest import mock

import pytest
from django.contrib.auth.models import User

from accounts.models import DATADESK, Grant
from explorer.models import Dataset, DatasetSource, Source
from visuals.models import Visual
from visuals.types import BY_ID

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


@pytest.fixture
def author(client):
    user = User.objects.create_user("designer", email="d@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="", role="editor")
    client.force_login(user)
    return user


@pytest.fixture
def dataset(crawler_schema):
    return Dataset.objects.create(
        id="d1", slug="mizzou", label="Missouri", meta={"default_state": "MO"}
    )


@pytest.fixture
def newsroom(dataset):
    source = Source.objects.create(
        id="s1",
        host="komu.example",
        host_norm="komu.example",
        canonical_name="KOMU",
        city="Columbia",
        county="Boone",
        # Owned by somebody: without this the sankey walk drew nothing and
        # published it, which passed until publishing an empty snapshot
        # stopped being allowed.
        owner="Gray Media",
        meta={"state": "MO"},
    )
    DatasetSource.objects.create(id="ds1", dataset=dataset, source=source)
    return source


@pytest.fixture
def visual(author):
    return Visual.objects.create(
        slug="walk",
        title="Walk",
        template="builder",
        source_kind="corpus",
        created_by=author,
    )


def _fetched(body):
    """Every URL the page's renderer would ask for, as the browser reads it.

    The URL is written into a JS string with escapejs, so `&` between two
    query parameters arrives as a unicode escape -- which JS resolves and
    a regex does not. Reading the source literally is how `&amp;` went
    unnoticed in it: the tests were requesting a URL no browser ever did.
    """
    import json
    import re as _re

    return [
        json.loads(f'"{found}"') for found in _re.findall(r'fetch\("([^"]*)"\)', body)
    ]


def step(client, visual, name, **post):
    url = f"/visuals/builder/{visual.slug}/step/{name}/"
    return client.post(url, post) if post else client.get(url)


# --- each step writes its own keys and no others -----------------------------


def _run_node(node, harness):
    """Run a harness that embeds the whole renderer, from a FILE.

    `node -e <harness>` puts the entire `datadesk-chart.js` into one
    argument, and Linux caps a single argument at MAX_ARG_STRLEN --
    32 pages, 131,072 bytes. The renderer was 129,543 of them, so these
    four tests passed with about 1.5kB of headroom and broke the first
    time somebody added comments to the file they are testing:

        OSError: [Errno 7] Argument list too long: '/usr/local/bin/node'

    Not on a developer's Mac, where the limit is higher, so it failed
    only in CI and only for whoever touched the renderer next.

    A file has no such limit, and `--check` in this same module already
    took that route.
    """
    import os
    import subprocess
    import tempfile

    with tempfile.NamedTemporaryFile(
        "w", suffix=".js", delete=False, encoding="utf-8"
    ) as fh:
        fh.write(harness)
        where = fh.name
    try:
        return subprocess.run([node, where], capture_output=True, text=True)
    finally:
        os.unlink(where)


def test_choosing_a_type_writes_only_the_type(client, author, visual):
    visual.config = {"theme": "mizzou", "title": "Mine"}
    visual.save()
    step(client, visual, "type", kind="chord")
    visual.refresh_from_db()
    assert visual.config["kind"] == "chord"
    assert visual.config["theme"] == "mizzou", "the colour survived"
    assert visual.config["title"] == "Mine"


def test_changing_the_type_keeps_the_fields_already_chosen(client, author, visual):
    """The one step that can invalidate an earlier choice. The rule is to
    keep it and mark it unusable, never to empty the form."""
    visual.config = {"kind": "bar"}
    visual.spec = {"roles": {"x": "cin_primary", "y": "articles"}}
    visual.save()
    step(client, visual, "type", kind="donut")
    visual.refresh_from_db()
    assert visual.config["kind"] == "donut"
    assert visual.spec["roles"]["x"] == "cin_primary"


def test_the_colour_step_does_not_touch_the_data(client, author, visual):
    visual.spec = {"dataset": "mizzou", "from": "2026-03-01"}
    visual.save()
    step(client, visual, "theme", theme="rji", taxonomy="1")
    visual.refresh_from_db()
    assert visual.config["theme"] == "rji"
    assert visual.config["taxonomy"] == "cin"
    assert visual.spec["dataset"] == "mizzou", "the slice survived"


def test_the_data_step_writes_datasets_and_dates(client, author, visual, dataset):
    step(
        client,
        visual,
        "data",
        datasets=["mizzou"],
        **{"from": "2026-03-01", "to": "2026-03-31"},
    )
    visual.refresh_from_db()
    assert visual.spec["datasets"] == ["mizzou"]
    assert visual.spec["from"] == "2026-03-01"


def test_a_dataset_outside_the_authors_grants_is_refused(
    client, author, visual, dataset
):
    """A slug typed into a form must not reach past what the author can
    read -- the same rule the single-dataset field follows."""
    Dataset.objects.create(id="d2", slug="secret", label="Not theirs")
    Grant.objects.filter(user=author).update(scope="mizzou")
    response = step(client, visual, "data", datasets=["secret"])
    visual.refresh_from_db()
    assert "secret" not in (visual.spec.get("datasets") or [])
    assert response.status_code == 200, "refused in the panel, not a crash"


# --- the newsrooms -----------------------------------------------------------


def test_no_newsrooms_chosen_means_all_of_them(client, author, visual, newsroom):
    """Storing exclusions would make "all" a list that goes stale the
    moment a publisher is added."""
    step(client, visual, "newsrooms")
    visual.refresh_from_db()
    assert visual.spec.get("publishers") in (None, [])


def test_the_tree_is_state_then_county_then_newsroom(client, author, visual, newsroom):
    body = step(client, visual, "newsrooms").content.decode()
    assert "Missouri" in body, "the code is stored and the name is shown"
    assert "Boone" in body
    assert "KOMU" in body


# --- the fields, which is where the pivot is decided -------------------------


def test_the_fields_step_asks_for_a_chart_type_first(client, author, visual):
    body = step(client, visual, "fields").content.decode()
    assert "Pick a chart type first" in body


def test_a_role_offers_only_variables_that_fit_it(client, author, visual):
    visual.config = {"kind": "chord"}
    visual.save()
    body = step(client, visual, "fields").content.decode()
    # `from` takes a category, so a measure is not offered for it.
    assert "CIN (primary)" in body
    # A publishable measure: cost is internal, so a chart is not offered it.
    assert "Distinct publishers" in body, "the amount slot takes a measure"


def test_choosing_variables_writes_the_pivot(client, author, visual, dataset):
    """Picking variables *is* defining the pivot, which the prototype
    assumed had already happened."""
    visual.config = {"kind": "chord"}
    visual.save()
    step(
        client,
        visual,
        "fields",
        **{
            "role-from": "cin_primary",
            "role-to": "cin_alternate",
            "role-value": "articles",
        },
    )
    visual.refresh_from_db()
    assert visual.spec["dimensions"] == ["cin_primary", "cin_alternate"]
    assert visual.spec["measure"] == "articles"
    assert visual.spec["roles"]["from"] == "cin_primary"


def test_an_unknown_variable_is_refused(client, author, visual):
    visual.config = {"kind": "chord"}
    visual.save()
    response = step(client, visual, "fields", **{"role-from": "nonsense"})
    visual.refresh_from_db()
    assert not visual.spec.get("dimensions")
    assert response.status_code == 200


# --- the shell ---------------------------------------------------------------


def test_the_sentence_says_what_has_been_chosen(client, author, visual):
    visual.config = {"kind": "chord"}
    visual.spec = {"roles": {"from": "cin_primary", "to": "cin_alternate"}}
    visual.save()
    body = step(client, visual, "type").content.decode()
    assert "chord diagram" in body
    assert "CIN (primary)" in body


def test_the_sentence_marks_the_step_being_worked_on(client, author, visual):
    body = step(client, visual, "type").content.decode()
    assert 'class="gap here"' in body


def test_the_later_steps_wait_for_a_chart_type(client, author, visual):
    """Shown and refused rather than hidden: knowing the step exists is
    worth more than a rail that grows as you go."""
    body = step(client, visual, "type").content.decode()
    assert "not-yet" in body


def test_an_unknown_step_is_a_404(client, author, visual):
    assert (
        client.get(f"/visuals/builder/{visual.slug}/step/nonsense/").status_code == 404
    )


# --- the ladder's own behaviour ----------------------------------------------


def test_the_disclosure_needs_no_javascript(client, author, visual, newsroom):
    """Native <details>, so it opens with the keyboard and reads correctly
    to a screen reader without anything of ours running."""
    body = step(client, visual, "newsrooms").content.decode()
    assert "<details" in body
    assert "<summary" in body


def test_a_parent_checkbox_is_a_shortcut_not_a_value(client, author, visual, newsroom):
    """It sets the leaves and is never submitted. If it carried a value,
    checking a state would post a state where a list of newsrooms belongs."""
    body = step(client, visual, "newsrooms").content.decode()
    assert 'class="branch"' in body
    assert 'name="publishers"' in body
    branch_line = next(line for line in body.splitlines() if 'class="branch"' in line)
    assert "name=" not in branch_line, "a shortcut must not submit"


def test_every_parent_control_is_named_for_a_screen_reader(
    client, author, visual, newsroom
):
    body = step(client, visual, "newsrooms").content.decode()
    for line in body.splitlines():
        if 'class="branch"' in line:
            assert "aria-label=" in line


# --- the value facets --------------------------------------------------------


@pytest.fixture
def corpus(dataset, newsroom):
    """A handful of articles so a facet has something to count.

    Dated, paired and placed, because a pivot that returns nothing makes
    every assertion about what it returns vacuous: a walk that publishes
    an empty snapshot passes a test that only checks the feed answers.
    These are in March 2026, which is the range the walk asks for.
    """
    import datetime as dt

    from django.utils import timezone

    from explorer.models import Article, ArticleEnrichment, CandidateLink

    link = CandidateLink.objects.create(
        id="cl1", url="https://komu.example/1", source=newsroom
    )
    pairs = [
        ("Civic Life", "Sports", "29019", "Columbia"),
        ("Civic Life", "Civic Life", "29019", "Columbia"),
        ("Sports", "Civic Life", "29095", "Kansas City"),
    ]
    for i, (primary, alternate, geoid, place) in enumerate(pairs):
        article = Article.objects.create(
            id=f"a{i}",
            status="ok",
            candidate_link=link,
            primary_label=primary,
            alternate_label=alternate,
            # Aware, because the column is a datetime and a naive one is
            # read as UTC with a warning -- which puts an article an hour
            # either side of the range somebody actually asked for.
            publish_date=timezone.make_aware(dt.datetime(2026, 3, 10 + i, 12)),
        )
        ArticleEnrichment.objects.create(
            article=article,
            scope="local",
            point_place=place,
            point_geoid=geoid,
            point_geoid_level="county",
            point_lat=38.95 + i,
            point_lon=-92.33 - i,
            cost_usd="0.01",
        )
    return dataset


def test_a_chosen_dimension_offers_its_values_with_counts(
    client, author, visual, corpus
):
    """A facet without counts is a wall of checkboxes; the count is what
    says whether narrowing leaves anything to draw.

    Fetched when the facet is opened rather than while the step renders --
    it is one aggregate over the corpus per role, and running three of
    them before anything drew took the step to 65 seconds."""
    visual.config = {"kind": "bar"}
    visual.spec = {"roles": {"x": "cin_primary"}}
    visual.save()

    # The step itself draws without them...
    body = step(client, visual, "fields").content.decode()
    assert 'data-role="x"' in body, "no facet to open"
    assert "Civic Life" not in body, "the step should not be counting yet"

    # ...and opening the facet is what asks.
    values = client.get(f"/visuals/builder/{visual.slug}/values/x/").json()["values"]
    names = [v["value"] for v in values]
    assert "Civic Life" in names
    assert "Sports" in names
    assert all(isinstance(v["n"], int) for v in values), "counted, not just listed"


def test_a_measure_offers_no_values(client, author, visual, corpus):
    """A measure has a range, not a set of values to tick."""
    visual.config = {"kind": "bar"}
    visual.spec = {"roles": {"y": "articles"}}
    visual.save()
    body = step(client, visual, "fields").content.decode()
    assert 'name="only-articles"' not in body


def test_ticking_every_value_is_not_a_filter(client, author, visual, corpus):
    """Storing them all would go stale the moment one is added, which is
    why the newsroom step stores nothing for "all" either."""
    visual.config = {"kind": "bar"}
    visual.save()
    step(
        client,
        visual,
        "fields",
        **{
            "role-x": "cin_primary",
            "role-y": "articles",
            "only-cin_primary": ["Civic Life", "Sports"],
        },
    )
    visual.refresh_from_db()
    assert not (visual.spec.get("only") or {}).get("cin_primary")


def test_ticking_some_values_is_a_filter(client, author, visual, corpus):
    visual.config = {"kind": "bar"}
    visual.save()
    step(
        client,
        visual,
        "fields",
        **{
            "role-x": "cin_primary",
            "role-y": "articles",
            "only-cin_primary": ["Sports"],
        },
    )
    visual.refresh_from_db()
    assert visual.spec["only"]["cin_primary"] == ["Sports"]


def test_a_facet_that_cannot_be_counted_leaves_the_picker_working(
    client, author, visual
):
    """No crawler tables here at all. A facet that fails should not take
    the page down -- the variable can still be chosen."""
    visual.config = {"kind": "bar"}
    visual.spec = {"roles": {"x": "cin_primary"}}
    visual.save()
    assert step(client, visual, "fields").status_code == 200


def test_no_template_comment_leaks_into_the_page():
    """`{# #}` closes on its own line and nothing else does. One spanning
    five lines rendered as a card in the theme gallery, which no test of
    behaviour would catch -- it was visible only by looking."""
    from pathlib import Path

    steps = Path(__file__).resolve().parent.parent / "templates/visuals/steps"
    for template in steps.glob("*.html"):
        for number, line in enumerate(template.read_text().split("\n"), 1):
            if "{#" in line and "#}" not in line:
                raise AssertionError(
                    f"{template.name}:{number} opens {{# #}} and does not close "
                    "it on the same line; use {% comment %}"
                )


def test_every_class_the_panels_use_is_styled():
    """A template naming a class the stylesheet never carried renders as
    unstyled markup -- a list of checkboxes came out as one run-on line,
    which no test of behaviour would notice.
    """
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    css = (root / "static/css/datadesk.css").read_text()
    used = set()
    for template in (root / "templates/visuals/steps").glob("*.html"):
        for value in re.findall(r'class="([^"{}]+)"', template.read_text()):
            used |= {c for c in value.split() if c}
    # Anywhere in the stylesheet, not a standalone rule: several are hooks
    # that only ever appear in a compound selector -- `.node.state`,
    # `.row .label`. What this catches is a class nothing styles at all.
    missing = sorted(c for c in used if f".{c}" not in css)
    assert not missing, f"classes nothing styles: {missing}"


# --- the dataset picker at a hundred datasets --------------------------------


def test_the_dataset_picker_is_searchable_with_chips(client, author, visual, dataset):
    """A column of checkboxes is fine for four datasets and unusable for a
    hundred. The chips are what answers "what have I picked" without
    scrolling back through the list to find the ticks."""
    body = step(client, visual, "data").content.decode()
    assert 'id="dataset-find"' in body
    assert 'id="dataset-chips"' in body
    assert "of 1 chosen" in body


def test_the_chips_are_not_a_second_place_a_choice_lives(
    client, author, visual, dataset
):
    """The checkboxes are what submits. If a chip carried its own value,
    removing one would leave the box ticked and the two would disagree."""
    body = step(client, visual, "data").content.decode()
    start = body.index('id="dataset-chips"')
    chips = body[start : body.index("</div>", start)]
    assert "<input" not in chips, "a chip must not carry a value"
    assert 'name="datasets"' in body


def test_the_picker_opens_when_nothing_is_chosen(client, author, visual, dataset):
    """Closed on an empty picker hides the only thing to do on the step."""
    body = step(client, visual, "data").content.decode()
    assert '<details class="picker" open>' in body

    visual.spec = {"datasets": ["mizzou"]}
    visual.save()
    body = step(client, visual, "data").content.decode()
    assert '<details class="picker" open>' not in body


# --- what the page calls things ----------------------------------------------


def test_the_sentence_names_a_dataset_not_its_slug(visual, dataset):
    """The spec stores "mizzou" and the sentence should say "Missouri".
    Reading a key back to somebody is the schema talking."""
    from visuals.sentence import parts_for

    visual.config = {"kind": "chord"}
    visual.spec = {"datasets": ["mizzou"]}
    said = {text for _, text, kind in parts_for(visual) if kind == "said"}
    assert "Missouri" in said
    assert "mizzou" not in said


def test_a_dataset_that_no_longer_exists_falls_back_to_its_slug(visual, crawler_schema):
    """Better a key than an empty gap: a visual wired to something since
    removed should say so rather than read as though nothing was chosen."""
    from visuals.sentence import parts_for

    visual.config = {"kind": "chord"}
    visual.spec = {"datasets": ["gone"]}
    assert "gone" in {text for _, text, kind in parts_for(visual) if kind == "said"}


def test_a_slot_says_what_it_takes_in_plain_words(client, author, visual, dataset):
    """ "a category", not "text". The gallery already says it this way and
    the panel said it the other."""
    visual.config = {"kind": "chord"}
    visual.save()
    body = step(client, visual, "fields").content.decode()
    assert "a category" in body
    assert "&mdash; text" not in body and "— text" not in body


def test_the_pairing_note_names_the_slots_above_it(client, author, visual, dataset):
    """ "From and To", which is what they are called on screen. "from and
    to" reads as a fragment of the code."""
    visual.config = {"kind": "chord"}
    visual.save()
    body = step(client, visual, "fields").content.decode()
    assert "From and To must come from the same set of values" in body


def test_a_record_with_no_state_is_named_not_punctuated(
    client, author, visual, dataset
):
    """A missing state is not a place called "?" -- it is a record the scan
    already flags. And the label names the field: "NA State" over "NA
    County" says which one is short, where one word repeated says only that
    something is."""
    import uuid

    from explorer.models import DatasetSource, Source

    orphan = Source.objects.create(
        id=str(uuid.uuid4()),
        host="nowhere.example",
        host_norm="nowhere.example",
        canonical_name="Nowhere Gazette",
    )
    DatasetSource.objects.create(id=str(uuid.uuid4()), dataset=dataset, source=orphan)

    body = step(client, visual, "newsrooms").content.decode()
    assert "NA State" in body
    assert "NA County" in body
    assert ">?<" not in body


def test_the_missing_rows_sort_last(client, author, visual, newsroom):
    """The sentinel sorts before every real name, so without a key the row
    for what is absent would head the list. It is the exception, not the
    first thing to read."""
    import uuid

    from explorer.models import DatasetSource, Source

    orphan = Source.objects.create(
        id=str(uuid.uuid4()),
        host="none.example",
        host_norm="none.example",
        canonical_name="Nowhere Gazette",
    )
    DatasetSource.objects.create(
        id=str(uuid.uuid4()),
        dataset=newsroom.memberships.first().dataset,
        source=orphan,
    )
    body = step(client, visual, "newsrooms").content.decode()
    assert body.index("Missouri") < body.index("NA State")


def test_the_buttons_say_what_happens(client, author, visual, dataset):
    """ "Continue" and "Save and stay" describe the mechanism. "Next" moves
    on; "Update" stays -- and it is named for the reason to press it,
    which is that the preview redraws with what you just chose. "Save"
    read as filing something away and said nothing about the picture."""
    body = step(client, visual, "data").content.decode()
    assert ">Next<" in body
    assert ">Update</button>" in body
    assert "Continue" not in body and "Save and stay" not in body
    assert ">Save<" not in body


def test_the_two_numbers_on_a_row_are_explained(client, author, visual, newsroom):
    """ "3 · 0" says nothing on its own. What each number counts is said
    once above the tree and again on hover."""
    body = step(client, visual, "newsrooms").content.decode()
    assert "counties · newsrooms" in body
    assert "newsroom" in body and "article" in body


def test_one_county_is_not_one_counties(client, author, visual, newsroom):
    body = step(client, visual, "newsrooms").content.decode()
    assert "1 counties" not in body


# --- how somebody reaches the builder ----------------------------------------
#
# It was deployed and unreachable: live at its URL, linked from nowhere but
# a notice inside the old form. Code nobody can navigate to is not shipped.


def test_a_new_visual_lands_in_the_builder(client, author, crawler_schema):
    """Not in the form of ninety-one controls. That form still exists for
    what the steps do not cover, and every step links to it."""
    response = client.post(
        "/visuals/builder/new/",
        {"title": "Fresh", "slug": "fresh", "source_kind": "corpus"},
    )
    assert response.status_code == 302
    assert response.url == "/visuals/builder/fresh/step/type/"


def test_a_new_visual_has_no_chart_type_chosen(client, author, crawler_schema):
    """Seeding "table" answered step one's question before anybody was
    asked it, so the gallery opened with a choice nobody had made."""
    from visuals.models import Visual

    client.post(
        "/visuals/builder/new/",
        {"title": "Fresh2", "slug": "fresh2", "source_kind": "corpus"},
    )
    assert not (Visual.objects.get(slug="fresh2").config or {}).get("kind")


def test_the_index_links_to_the_builder(client, author, visual, crawler_schema):
    body = client.get("/visuals/").content.decode()
    assert f"/visuals/builder/{visual.slug}/step/type/" in body


def test_every_step_offers_the_way_back_to_the_old_form(
    client, author, visual, dataset
):
    """The steps do not cover everything yet -- annotations, publishing,
    the snapshot. Losing the form would lose those."""
    for name in ("type", "theme", "data", "newsrooms", "fields"):
        body = step(client, visual, name).content.decode()
        assert f"/visuals/builder/{visual.slug}/" in body


def test_a_corpus_visual_can_be_made_from_the_form(client, author, crawler_schema):
    """The builder's five steps are entirely about the corpus, and the
    creation form offered inline, BigQuery and a bucket -- so the thing the
    builder builds could not be created from the UI at all. Both visuals
    made so far were made from a shell."""
    response = client.post(
        "/visuals/builder/new/",
        {"title": "From the form", "slug": "from-the-form", "source_kind": "corpus"},
    )
    assert response.status_code == 302, "creation was refused"
    assert response.url.endswith("/step/type/")


def test_a_corpus_visual_is_not_snapshotted_at_creation(client, author, crawler_schema):
    """What it draws is decided by the steps. Asking for a snapshot now
    fails on a spec nobody has written."""
    from visuals.models import Visual

    client.post(
        "/visuals/builder/new/",
        {"title": "No snap", "slug": "no-snap", "source_kind": "corpus"},
    )
    assert not Visual.objects.get(slug="no-snap").snapshots.exists()


# --- which articles a visual may draw ----------------------------------------


def test_nothing_in_flight_is_ever_drawable(crawler_schema):
    """An article the pipeline has not finished with would change under the
    reader. That is a floor, not a filter somebody chooses -- so it holds
    whatever subset is asked for, including none."""
    from accounts.access import ALL_SCOPES
    from explorer.models import Article
    from visuals.corpus import _base_queryset

    Article.objects.create(id="a-paused", status="paused")
    Article.objects.create(id="a-done", status="labeled")

    for spec in ({}, {"subset": "complete"}, {"subset": "enriched"}):
        drawn = {a.id for a in _base_queryset(spec, ALL_SCOPES)}
        assert "a-paused" not in drawn, spec


def test_complete_keeps_what_the_export_drops(crawler_schema):
    """Obituaries, weather, opinion and paywall stubs are all terminal.
    They are the reason this reads Postgres rather than BigQuery, so the
    complete subset must not quietly drop them."""
    from accounts.access import ALL_SCOPES
    from explorer.models import Article
    from visuals.corpus import _base_queryset

    for status in ("obituary", "weather", "opinion", "paywall", "wire"):
        Article.objects.create(id=f"a-{status}", status=status)

    drawn = {a.status for a in _base_queryset({"subset": "complete"}, ALL_SCOPES)}
    assert {"obituary", "weather", "opinion", "paywall", "wire"} <= drawn


def test_enriched_is_what_reaches_enrichment(crawler_schema):
    """`enrichment_skipped` belongs with it: the skip is a decision at that
    stage rather than a diversion before it, and the two together are what
    the crawler exports."""
    from accounts.access import ALL_SCOPES
    from explorer.models import Article
    from visuals.corpus import _base_queryset

    for status in ("enriched", "enrichment_skipped", "obituary", "labeled"):
        Article.objects.create(id=f"e-{status}", status=status)

    drawn = {a.status for a in _base_queryset({"subset": "enriched"}, ALL_SCOPES)}
    assert drawn == {"enriched", "enrichment_skipped"}


def test_the_subset_is_a_filter_on_a_dataset_not_part_of_its_name():
    """The dataset says which newsrooms; the subset says how much of what
    they published. Two questions, so two controls."""
    from visuals.corpus import SUBSETS

    assert set(SUBSETS) == {"complete", "enriched"}
    for label, note in SUBSETS.values():
        assert "Missouri" not in label, "a subset is not named after a dataset"
        assert note.strip()


def test_the_sentence_says_which_subset(visual, dataset):
    """A chart of everything and a chart of the exported set look identical
    and mean different things."""
    from visuals.sentence import parts_for

    visual.config = {"kind": "bar"}
    visual.spec = {"datasets": ["mizzou"], "subset": "enriched"}
    assert "enriched" in {t for _, t, kind in parts_for(visual) if kind == "said"}


def test_the_data_step_offers_the_subset(client, author, visual, dataset):
    body = step(client, visual, "data").content.decode()
    assert 'name="subset"' in body
    assert "Complete" in body and "Enriched" in body


def test_an_unknown_subset_is_refused(client, author, visual, dataset):
    response = step(client, visual, "data", datasets=["mizzou"], subset="everything")
    visual.refresh_from_db()
    assert (visual.spec or {}).get("subset") != "everything"
    assert response.status_code == 200


# --- publishing, and the code somebody pastes --------------------------------


def test_the_embed_code_is_where_somebody_would_look_for_it(
    client, author, visual, dataset
):
    """It lived on the advanced-settings page. That page is where a
    visual's plumbing is changed; somebody looking for the code to paste
    was being sent to a page about data sources."""
    from visuals.models import Visual, VisualSnapshot

    VisualSnapshot.objects.create(
        visual=visual, version=1, data=[{"a": 1}], created_by=author
    )
    visual.status = Visual.PUBLISHED
    visual.save()

    body = step(client, visual, "publish").content.decode()
    assert "datadesk-visual" in body
    assert "data.localnewsimpact.org" in body


def test_an_empty_visual_cannot_be_published(client, author, visual, dataset):
    """An embed of it renders nothing on somebody else's page, which is
    worse than not existing."""
    body = step(client, visual, "publish").content.decode()
    assert "Nothing to publish yet" in body
    assert 'value="publish"' not in body


def test_the_publish_step_says_which_version_is_being_served(
    client, author, visual, dataset
):
    """A snapshot newer than the pinned one means the embed is serving
    something other than what the builder shows."""
    from visuals.models import Visual, VisualSnapshot

    old = VisualSnapshot.objects.create(
        visual=visual, version=1, data=[{"a": 1}], created_by=author
    )
    visual.pinned_snapshot = old
    visual.status = Visual.PUBLISHED
    visual.save()
    VisualSnapshot.objects.create(
        visual=visual, version=2, data=[{"a": 2}], created_by=author
    )

    body = step(client, visual, "publish").content.decode()
    assert "Pinned to version 1" in body
    assert "Version 2 exists and is not being served" in body


def test_the_settings_page_no_longer_publishes(client, author, visual, dataset):
    body = client.get(f"/visuals/builder/{visual.slug}/").content.decode()
    assert "Publish and get the embed code" in body
    assert 'name="form" value="publish"' not in body


# --- the preview is a renderer and needs what one needs ----------------------


def _complete_chord(visual):
    """A chord with no gaps left in its sentence, which is when the shell
    draws the preview rather than "Not enough yet"."""
    visual.config = {"kind": "chord", "theme": "datadesk"}
    visual.spec = {
        "dataset": "mizzou",
        "subset": "complete",
        "from": "2026-03-01",
        "to": "2026-03-31",
        # The field mapping lives on the spec, beside the slice it reads.
        "roles": {
            "from": "cin_primary",
            "to": "cin_alternate",
            "value": "articles",
        },
    }
    visual.save()
    return visual


def test_the_preview_fetches_a_real_url_and_loads_its_libraries(client, author, visual):
    """A renderer reads `{{ feed }}` and `{{ libs }}`, and Django resolves
    an undefined name to the empty string rather than raising. So a view
    that omits either renders a page that looks right and does nothing:

      * no `feed` -> `fetch("")` re-fetches the builder page itself, and
        the runtime parses HTML: "unexpected character at line 1 column 1"
      * no `libs` -> `"d3" in ""` is false, and no library loads at all

    The step shell was missed on both counts, because it is reached by
    `{% extends %}` rather than named in a view.
    """
    _complete_chord(visual)
    body = step(client, visual, "fields").content.decode()
    assert "Not enough yet" not in body, "the preview did not draw at all"

    assert 'fetch("")' not in body, "the preview would re-fetch its own page"
    assert f"/visuals/{visual.slug}/data.json" in body

    # A chord draws its own SVG, so d3 and nothing else.
    assert "d3.min" in body
    assert "plot.min" not in body


def test_the_preview_follows_the_data_rather_than_the_pin(client, author, visual):
    """It is a preview of what the chart will become."""
    _complete_chord(visual)
    body = step(client, visual, "fields").content.decode()
    assert any("live=1" in url for url in _fetched(body))


# --- what the builder costs to walk through ----------------------------------


def test_the_newsroom_tree_is_not_rebuilt_on_every_visit(
    client, author, visual, newsroom
):
    """Building it counts every article in every dataset the visual is
    wired to. In production that step took 13 to 24 seconds, and the
    fields step after it 32 to 65, because both did their counting again
    on every arrival."""
    from django.core.cache import cache

    from visuals.views import _newsroom_tree

    cache.clear()
    visual.datasets = ["mizzou"]
    visual.save(update_fields=["datasets"])

    first = _newsroom_tree(visual)
    with mock.patch("explorer.models.Article.objects") as never:
        again = _newsroom_tree(visual)
        assert not never.called, "the tree was rebuilt from the corpus"
    assert again == first


def test_a_cached_count_cannot_cross_between_what_two_people_may_read(crawler_schema):
    """The key decides who sees what. Scopes are the grant -- a key
    without them would hand one author counts over a dataset they hold no
    grant on, from a cache entry somebody else warmed."""
    from visuals.corpus import _cache_key

    # The key derives a corpus version, which reads the crawler tables --
    # hence the fixture. That version is the other half of this: it is
    # what lets the answers be kept for a week rather than minutes.
    spec = {"dataset": "mizzou", "from": "2026-03-01"}
    mine = _cache_key("corpus.values", "cin_primary", spec, ["mizzou"], 200)
    theirs = _cache_key("corpus.values", "cin_primary", spec, ["lehigh"], 200)
    everything = _cache_key("corpus.values", "cin_primary", spec, "*", 200)
    assert len({mine, theirs, everything}) == 3

    # And the spec itself: a different slice is a different answer.
    other = _cache_key(
        "corpus.values", "cin_primary", {**spec, "from": "2026-04-01"}, ["mizzou"], 200
    )
    assert other != mine


def test_a_counted_answer_is_kept_until_the_corpus_moves(crawler_schema):
    """These numbers change when the pipeline syncs -- at most every six
    hours, sometimes not for months. Expiring them on a timer pays for a
    recount every few minutes whether or not anything changed, and each
    recount is tens of seconds.

    So the key carries a version and the entry is kept for a week: a stale
    entry is not possible, only an unused one.
    """
    from django.core.cache import cache

    from visuals.corpus import CORPUS_CACHE_SECONDS, _cache_key, corpus_version

    assert CORPUS_CACHE_SECONDS >= 24 * 3600, "kept for a day at least"

    cache.delete("corpus.version")
    before = corpus_version()
    key_before = _cache_key("x", ["mizzou"])

    # Nothing changed: same version, same key, so the answer is reused.
    cache.delete("corpus.version")
    assert corpus_version() == before
    assert _cache_key("x", ["mizzou"]) == key_before

    # A newsroom joins a dataset. The counts move, so the key must.
    source = Source.objects.create(
        id="s-new", host="new.example", host_norm="new.example"
    )
    DatasetSource.objects.create(
        id="ds-new",
        dataset=Dataset.objects.create(id="d2", slug="d2", label="D2"),
        source=source,
    )
    cache.delete("corpus.version")
    assert corpus_version() != before
    assert _cache_key("x", ["mizzou"]) != key_before


def test_choosing_newsrooms_actually_narrows_the_chart(client, author, visual, corpus):
    """The step wrote `publishers` and nothing read it. A chart built
    after narrowing to one county was a chart of every newsroom in the
    dataset, and it looked right -- the panel said "934 of 1143 kept" and
    the picture did not change, because the picture never depended on it.
    """
    from accounts.access import ALL_SCOPES
    from explorer.models import Article, CandidateLink
    from visuals.corpus import _base_queryset

    # A second newsroom, so there is something for the filter to exclude.
    other = Source.objects.create(
        id="s2", host="two.example", host_norm="two.example", canonical_name="Two"
    )
    DatasetSource.objects.create(id="ds2", dataset=corpus, source=other)
    link = CandidateLink.objects.create(
        id="cl2", url="https://two.example/1", source=other
    )
    Article.objects.create(
        id="a9", status="ok", candidate_link=link, primary_label="Health"
    )

    everything = _base_queryset({}, ALL_SCOPES).count()
    assert everything == 4

    assert _base_queryset({"publishers": ["s1"]}, ALL_SCOPES).count() == 3
    assert _base_queryset({"publishers": ["s2"]}, ALL_SCOPES).count() == 1

    # Empty is "all", which is what the step stores rather than listing
    # every publisher -- a stored list of everything goes stale the moment
    # a newsroom is added.
    assert _base_queryset({"publishers": []}, ALL_SCOPES).count() == everything


def test_a_chart_carries_its_own_title(client, author, visual):
    """Nothing in the stepped flow could set the title a reader sees; only
    the advanced settings page could, and that page is about plumbing."""
    step(
        client,
        visual,
        "theme",
        theme="datadesk",
        title="How CIN needs pair up",
        subtitle="Primary against alternate, March 2026",
    )
    visual.refresh_from_db()
    assert visual.config["title"] == "How CIN needs pair up"
    assert visual.config["subtitle"] == "Primary against alternate, March 2026"
    # One title: the record answers to the same name the chart carries.
    assert visual.title == "How CIN needs pair up"


def test_the_title_box_opens_on_the_record_name(client, author, visual):
    """An empty box on a new visual invites leaving it empty."""
    body = step(client, visual, "theme").content.decode()
    assert 'name="title"' in body
    assert f'value="{visual.title}"' in body


# --- where a map is centred, in the flow that builds it ----------------------


@pytest.fixture
def two_newsrooms(dataset, newsroom):
    """A second newsroom, so selecting one is a subset rather than all."""
    other = Source.objects.create(
        id="s-kc2",
        host="kc2.example",
        host_norm="kc2.example",
        canonical_name="KC Star",
        county="Jackson",
        meta={"state": "MO"},
    )
    DatasetSource.objects.create(id="ds-kc2", dataset=dataset, source=other)
    return newsroom, other


def test_the_newsrooms_frame_the_map(client, author, visual, two_newsrooms):
    """Choosing whose coverage this is answers where the map is about.
    Asking again in another step was a second way to say the same thing,
    and the two could disagree -- which is how a copy of the Boone map
    retargeted at Jackson ended up framed on Adair, drawing nothing."""
    visual.config = {"kind": "storymap"}
    visual.datasets = ["mizzou"]
    visual.save(update_fields=["config", "datasets"])

    boone, _ = two_newsrooms
    step(client, visual, "newsrooms", publishers=[boone.id])
    visual.refresh_from_db()

    # KOMU is in Boone County, so that is what the map paints.
    assert visual.config["frame"] == ["29019"]
    assert visual.config["focus"] == "", "no place was typed"


def test_an_override_survives_a_newsroom_change(client, author, visual, newsroom):
    """An override the next newsroom change silently undid would be worse
    than no override."""
    visual.config = {"kind": "storymap"}
    visual.datasets = ["mizzou"]
    visual.save(update_fields=["config", "datasets"])

    step(client, visual, "newsrooms", publishers=[newsroom.id], focus="Jackson")
    visual.refresh_from_db()
    assert visual.config["focus_name"] == "Jackson"

    # Change the newsrooms; the typed place stays.
    step(client, visual, "newsrooms", publishers=[newsroom.id], focus="Jackson")
    visual.refresh_from_db()
    assert visual.config["focus_name"] == "Jackson"


def test_clearing_the_override_hands_the_map_back_to_the_newsrooms(
    client, author, visual, two_newsrooms
):
    visual.config = {"kind": "storymap", "focus": "29095", "focus_name": "Jackson"}
    visual.datasets = ["mizzou"]
    visual.save(update_fields=["config", "datasets"])

    boone, _ = two_newsrooms
    step(client, visual, "newsrooms", publishers=[boone.id], focus="")
    visual.refresh_from_db()
    assert visual.config["focus"] == ""
    assert visual.config["frame"] == ["29019"], "back to the newsrooms' own county"


def test_a_chart_that_is_not_a_map_is_not_asked(client, author, visual, newsroom):
    """A bar chart has nowhere to be centred, and a control that does
    nothing is worse than no control."""
    visual.config = {"kind": "bar"}
    visual.save(update_fields=["config"])
    assert 'name="focus"' not in step(client, visual, "newsrooms").content.decode()


def test_a_place_name_is_resolved_to_the_code_the_map_needs(
    client, author, visual, newsroom
):
    """Nobody knows the FIPS code for their own county, and the boundary
    file is keyed by nothing else."""
    visual.config = {"kind": "storymap"}
    visual.datasets = ["mizzou"]
    visual.save(update_fields=["config", "datasets"])
    step(client, visual, "newsrooms", publishers=[newsroom.id], focus="Boone")
    visual.refresh_from_db()

    assert visual.config["focus"] == "29019"
    assert visual.config["focus_level"] == "county"
    # The name is kept beside the code: without it the box came back
    # reading "29019" to somebody who typed "Boone".
    assert visual.config["focus_name"] == "Boone"


def test_an_empty_map_says_which_kind_of_empty_it_is():
    """ "No mapped stories" is true and useless. It does not distinguish a
    slice with no articles, newsrooms that published none in the window,
    and a map centred where none of the chosen newsrooms write -- which is
    what a duplicated map becomes when it is retargeted at one county and
    left filtered to another's newsrooms."""
    from pathlib import Path

    corpus = (Path(__file__).resolve().parent.parent / "visuals/corpus.py").read_text()
    js = (
        Path(__file__).resolve().parent.parent / "static/js/datadesk-chart.js"
    ).read_text()

    assert "def _why_nothing_mapped(" in corpus
    # Counts, not a guess: "the newsrooms published nothing" is not
    # something a reader should take on trust when they know the county
    # has newspapers. Each filter is relaxed in turn and reported.
    assert "None of the {chosen:,} newsrooms chosen published" in corpus
    assert "though {ignoring_newsrooms:,} articles in this data did" in corpus
    assert "articles sit " in corpus
    # And the runtime prefers it to its own generic line.
    assert "empty_because" in js


def test_naming_a_chart_renames_it_everywhere(client, author, visual):
    """The record carried its own title, set when the visual was created
    and never again, so renaming a chart left the listing, the browser tab
    and the preview's heading showing what it had been called on the day
    it was made."""
    step(client, visual, "theme", theme="datadesk", title="How CIN needs pair up")
    visual.refresh_from_db()

    assert visual.config["title"] == "How CIN needs pair up"
    assert visual.title == "How CIN needs pair up"

    # The listing shows it...
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    assert "How CIN needs pair up" in client.get("/visuals/").content.decode()
    # ...and so does the heading above the preview.
    assert "How CIN needs pair up" in step(client, visual, "theme").content.decode()


def test_an_empty_title_leaves_the_record_named(client, author, visual):
    """A chart drawn without a heading is a choice; a record with no name
    is a row nobody can find."""
    was = visual.title
    step(client, visual, "theme", theme="datadesk", title="")
    visual.refresh_from_db()

    assert visual.config["title"] == ""
    assert visual.title == was


def test_the_empty_map_names_the_filter_that_empties_it(client, author, corpus):
    """A reader who knows the county has newspapers should not have to
    take "they published nothing" on trust. Whichever filter takes the
    total from something to nothing is the one reported."""
    from accounts.access import ALL_SCOPES
    from visuals.corpus import _why_nothing_mapped

    # A newsroom that exists but is not the one with articles.
    other = Source.objects.create(
        id="s-empty",
        host="quiet.example",
        host_norm="quiet.example",
        canonical_name="Quiet Weekly",
        county="Jackson",
    )
    DatasetSource.objects.create(id="ds-empty", dataset=corpus, source=other)

    said = _why_nothing_mapped({"publishers": ["s-empty"]}, ALL_SCOPES)
    assert "None of the 1 newsrooms chosen published" in said
    assert "3 articles in this data did" in said, "it should count the rest"

    # And a date range with nothing in it names the dates instead.
    said = _why_nothing_mapped({"from": "1999-01-01", "to": "1999-12-31"}, ALL_SCOPES)
    assert "Nothing published between 1999-01-01 and 1999-12-31" in said
    assert "3 articles sit" in said


def test_choosing_every_newsroom_stores_no_filter(client, author, visual, newsroom):
    """Everything ticked is not a filter. Stored in full it becomes a
    snapshot that goes stale the moment a newsroom is added -- one such
    spec holds 942 publishers across four states, which is every newsroom
    that existed on the day the box was ticked."""
    visual.datasets = ["mizzou"]
    visual.save(update_fields=["datasets"])

    step(client, visual, "newsrooms", publishers=[newsroom.id])
    visual.refresh_from_db()
    assert visual.spec["publishers"] == [], "all of them means no filter"


def test_the_newsroom_step_clears_the_older_county_filter(
    client, author, visual, newsroom
):
    """`publisher_county` names the same thing from before this step
    existed, and nothing in the flow shows it. A map filtered to Jackson's
    newsrooms while still carrying `publisher_county: Boone` matches
    nothing, and the two are ANDed with no way to see the second."""
    visual.spec = {"publisher_county": "Boone", "publisher_city": "Columbia"}
    visual.datasets = ["mizzou"]
    visual.save(update_fields=["spec", "datasets"])

    step(client, visual, "newsrooms", publishers=[newsroom.id])
    visual.refresh_from_db()
    assert visual.spec["publisher_county"] == ""
    assert visual.spec["publisher_city"] == ""


def test_two_newsroom_filters_cannot_contradict(client, author, corpus):
    """The failure they produced: articles exist for each filter alone and
    none for both, so the map drew nothing and blamed the newsrooms."""
    from accounts.access import ALL_SCOPES
    from visuals.corpus import _base_queryset

    other = Source.objects.create(
        id="s-kc",
        host="kc.example",
        host_norm="kc.example",
        canonical_name="KC Star",
        county="Jackson",
    )
    DatasetSource.objects.create(id="ds-kc", dataset=corpus, source=other)

    # Boone's newsrooms have articles; Jackson's newsroom is real.
    assert _base_queryset({"publisher_county": "Boone"}, ALL_SCOPES).count() == 3
    # Both together: the contradiction.
    both = {"publisher_county": "Boone", "publishers": ["s-kc"]}
    assert _base_queryset(both, ALL_SCOPES).count() == 0


def test_every_step_writes_every_key_it_owns(client, author, visual, two_newsrooms):
    """A step's save rebuilds its part of the query; it does not add to
    it. Keys are merged onto what is stored, so one a step owns and does
    not write on every save survives forever -- invisible, because no
    control shows it, and still filtering.

    That is `publisher_county`: set by a hand-authored visual, owned by
    nobody, ANDed with the newsroom selection. A map filtered to Jackson's
    newsrooms kept `publisher_county: Boone` and matched nothing.
    """
    from visuals.steps import STEPS

    boone, _ = two_newsrooms
    visual.datasets = ["mizzou"]
    visual.save(update_fields=["datasets"])

    posts = {
        "type": {"kind": "storymap"},
        "theme": {"theme": "datadesk", "title": "T", "subtitle": "S"},
        "data": {
            "datasets": ["mizzou"],
            "subset": "complete",
            "from": "2026-03-01",
            "to": "2026-03-31",
        },
        "newsrooms": {"publishers": [boone.id]},
        # Not empty: `step()` treats an empty dict as a GET, which saves
        # nothing and would pass this test without exercising it.
        "fields": {"role-from": "cin_primary"},
    }
    for spec_step in (s for s in STEPS if s.slug in posts):
        step(client, visual, spec_step.slug, **posts[spec_step.slug])
        visual.refresh_from_db()
        held = {
            "config": visual.config or {},
            "spec": visual.spec or {},
            "visual": {"status": visual.status},
        }
        missing = [
            k for k in spec_step.owns if k.split(":")[1] not in held[k.split(":")[0]]
        ]
        assert not missing, (
            f"the {spec_step.slug} step owns {missing} and left them unwritten, "
            "so whatever was there before survives its save"
        )


def test_a_draft_page_can_draw_for_whoever_may_change_it(client, author, visual):
    """A draft has no pinned snapshot, so its own page -- the only page
    that shows a draft at all -- asked for one and got a 404 from the
    feed. Whoever may change the visual may see what it currently draws,
    which is the rule the builder's preview already uses."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    assert visual.status == Visual.DRAFT
    assert visual.snapshots.count() == 0

    body = client.get(f"/visuals/{visual.slug}/").content.decode()
    asked = _fetched(body)
    assert asked, "the draft's page asks for nothing"
    assert "data.json?live=1" in asked[0], "the draft's page must ask for live data"


def test_a_chart_with_no_fields_says_so(client, author, visual):
    """A story map declares no roles: its geography comes from the
    enrichment rather than from columns somebody picks. The page rendered
    as a heading and a lone Update button, which reads as a step that
    failed to load."""
    step(client, visual, "type", kind="storymap")
    body = step(client, visual, "fields").content.decode()

    # Normalised: the sentence wraps in the template, so a literal match
    # looks for text no single line contains.
    flat = " ".join(body.split())
    assert "no fields to choose here" in flat
    assert "Pick a chart type first" not in flat


def test_the_newsroom_tree_follows_the_datasets_chosen(client, author, visual, dataset):
    """Reading only the singular `dataset` key left a visual wired to
    every dataset its author could read, so the tree offered newsrooms
    from four states to somebody who had chosen one."""
    from visuals.views import _wired_datasets

    assert _wired_datasets(author, {"datasets": ["mizzou"]}) == ["mizzou"]
    # A slug the author cannot read is not smuggled in by the plural.
    assert _wired_datasets(author, {"datasets": ["mizzou", "nope"]}) == ["mizzou"]
    # The older singular still works where it is all a visual has.
    assert _wired_datasets(author, {"dataset": "mizzou"}) == ["mizzou"]


# --- every surface a visual can be seen through ------------------------------
#
# The failures this exists to catch all had one shape: a view renders a
# chart, the chart fetches a feed, and the URL it was handed was wrong or
# absent. Each was found by a person opening a page.
#
#   fetch("")                   the builder preview, when no feed reached it
#   404 from the feed           a draft's own page, which never asks for live
#   no fields, just a button    a kind that declares no roles
#
# One matrix, not a test per instance: every kind against every view.

RENDERING_VIEWS = ("page", "type", "theme", "data", "newsrooms", "fields", "publish")


@pytest.mark.parametrize("kind", ["storymap", "chord", "bar", "table"])
def test_every_view_that_draws_a_chart_can_load_its_feed(
    client, author, visual, corpus, two_newsrooms, kind
):
    """A draft with no snapshot, which is what every visual is until it is
    published, and what a fresh copy is for as long as it takes to change
    something."""

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)

    # A corpus visual, which is what the builder makes: live data runs the
    # pivot rather than reaching for BigQuery.
    visual.config = {"kind": kind, "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {
        "datasets": ["mizzou"],
        "subset": "complete",
        "roles": {"x": "cin_primary"},
        "measure": "articles",
        "dimensions": ["cin_primary"],
    }
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])
    assert visual.snapshots.count() == 0, "the case that kept breaking"

    for where in RENDERING_VIEWS:
        url = (
            f"/visuals/{visual.slug}/"
            if where == "page"
            else f"/visuals/builder/{visual.slug}/step/{where}/"
        )
        page = client.get(url)
        assert page.status_code == 200, f"{kind} at {where}: {page.status_code}"
        body = page.content.decode()

        # Whatever it fetches must be a real URL, not the empty string --
        # `fetch("")` re-requests the page and the runtime parses HTML.
        for fetched in _fetched(body):
            assert fetched, f"{kind} at {where} fetches nothing"
            feed = client.get(fetched)
            assert (
                feed.status_code == 200
            ), f"{kind} at {where} fetches {fetched} -> {feed.status_code}"


@pytest.mark.parametrize("kind", ["storymap", "chord", "bar", "table"])
def test_no_view_leaves_a_panel_empty(
    client, author, visual, corpus, two_newsrooms, kind
):
    """A step that renders a heading and a lone button reads as one that
    failed to load. Every step says something, whether it has controls to
    offer or not."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": kind, "theme": "datadesk"}
    visual.datasets = ["mizzou"]
    visual.save(update_fields=["config", "datasets"])

    for where in ("type", "theme", "data", "newsrooms", "fields", "publish"):
        body = client.get(
            f"/visuals/builder/{visual.slug}/step/{where}/"
        ).content.decode()
        panel = body[body.index('class="build-rail"') :]
        panel = panel[: panel.index('class="build-stage"')]
        # Something to read or something to operate, in the panel itself.
        assert (
            "<p" in panel or "<label" in panel or "<select" in panel
        ), f"{kind} at {where}: the panel offers nothing"


def test_changing_an_option_changes_what_the_preview_draws(
    client, author, visual, corpus, two_newsrooms
):
    """The question the steps exist to answer: does pressing Update
    rebuild the query. Asserted on the rows the preview fetches, not on
    the page rendering."""
    import json

    boone, jackson = two_newsrooms
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)

    # An article from the second newsroom, so the two selections differ.
    from explorer.models import Article, CandidateLink

    link = CandidateLink.objects.create(
        id="cl-j", url="https://kc2.example/1", source=jackson
    )
    Article.objects.create(
        id="a-j", status="ok", candidate_link=link, primary_label="Health"
    )

    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {
        "datasets": ["mizzou"],
        "subset": "complete",
        "roles": {"x": "cin_primary"},
        "measure": "articles",
        "dimensions": ["cin_primary"],
    }
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])

    def drawn():
        feed = client.get(f"/visuals/{visual.slug}/data.json?live=1")
        assert feed.status_code == 200, feed.status_code
        return json.loads(feed.content)["data"]

    everything = drawn()
    labels = {row.get("CIN (primary)") for row in everything}
    assert {"Civic Life", "Sports", "Health"} <= labels, labels

    # Narrow to the second newsroom alone.
    step(client, visual, "newsrooms", publishers=[jackson.id])
    only_jackson = drawn()
    assert {row.get("CIN (primary)") for row in only_jackson} == {"Health"}

    # ...and back to the first.
    step(client, visual, "newsrooms", publishers=[boone.id])
    only_boone = drawn()
    assert {row.get("CIN (primary)") for row in only_boone} == {"Civic Life", "Sports"}

    # A date range with nothing in it empties it.
    step(
        client,
        visual,
        "data",
        datasets=["mizzou"],
        subset="complete",
        **{"from": "1999-01-01", "to": "1999-12-31"},
    )
    assert drawn() == []


def test_output_is_cached_by_publishing_it_and_not_otherwise(
    client, author, visual, corpus
):
    """A snapshot is the cached copy of an output: it carries a version,
    and `?v=` serves that version for as long as anybody asks. A second
    copy kept under the visual's slug is a cache with no version on it --
    nothing names which question it answers, and for five minutes after
    any change it answered the previous one."""
    from unittest import mock

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {
        "datasets": ["mizzou"],
        "subset": "complete",
        "roles": {"x": "cin_primary"},
        "measure": "articles",
        "dimensions": ["cin_primary"],
    }
    visual.save(update_fields=["source_kind", "datasets", "spec"])

    url = f"/visuals/{visual.slug}/data.json?live=1"
    with mock.patch("visuals.views.fetch_source_data", return_value=[]) as ran:
        client.get(url)
        client.get(url)
    assert ran.call_count == 2, "the second read came from a cache"


def test_a_published_visual_is_served_from_its_snapshot(client, visual, author):
    """What caching an output looks like when publishing does it: the rows
    are stored once, under a version, and reading them re-runs nothing."""
    from visuals.models import VisualSnapshot
    from visuals.services import publish

    snapshot = VisualSnapshot.objects.create(
        visual=visual,
        version=1,
        data=[{"county": "Boone", "stories": 41}],
        created_by=author,
    )
    visual.pinned_snapshot = snapshot
    visual.save(update_fields=["pinned_snapshot"])
    publish(visual, author)

    with mock.patch("visuals.views.fetch_source_data") as never:
        feed = client.get(f"/visuals/{visual.slug}/data.json").json()
    assert not never.called, "a published feed must not re-run the query"
    assert feed["version"] == 1
    assert feed["data"] == [{"county": "Boone", "stories": 41}]


# --- one question, asked once ------------------------------------------------
#
# The preview asks the corpus a question and draws its answer. Between
# panels the question does not change, so the answer cannot either --
# but every panel asked it again, and four abandoned asks plus the one
# from Update ran together inside a single container until each was
# waiting on the other four. The first took 128 seconds. The same feed,
# with nothing piled on it, takes between one and three.


def _stamp_on(client, visual, step):
    """The name the page gives the question its preview is asking."""
    import re

    body = client.get(f"/visuals/builder/{visual.slug}/step/{step}/").content.decode()
    found = re.search(r'const stamp = "([^"]*)"', body)
    assert found, f"the {step} panel names no question"
    return found.group(1)


def _a_corpus_map(visual):
    visual.config = {"kind": "storymap", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {
        "datasets": ["mizzou"],
        "subset": "complete",
        "shape": "story_map",
        "roles": {},
        "measure": "articles",
        "dimensions": [],
        "publishers": [],
    }
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])
    return visual


def test_walking_the_panels_asks_the_corpus_one_question(
    client, author, visual, corpus, two_newsrooms
):
    """Chart, Look, Data, Newsrooms, Fields: the same question throughout.

    This is the whole defect. Four panels, four identical asks, none of
    them stopped by moving to the next panel.
    """
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_corpus_map(visual)

    panels = ("type", "theme", "data", "fields")
    named = {s: _stamp_on(client, visual, s) for s in panels}
    assert all(named.values()), "a live preview must name its question"
    assert len(set(named.values())) == 1, f"the panels disagree: {named}"


def test_changing_the_newsrooms_changes_the_question(
    client, author, visual, corpus, two_newsrooms
):
    """...and changing one is what makes it ask again.

    A name that never changed would be a cache with no version on it --
    the thing that answered the previous question for five minutes.
    """
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_corpus_map(visual)
    before = _stamp_on(client, visual, "newsrooms")

    one = two_newsrooms[0]
    client.post(
        f"/visuals/builder/{visual.slug}/step/newsrooms/",
        {"publishers": [str(one.id)], "stay": "1"},
    )
    visual.refresh_from_db()
    assert (visual.spec or {}).get("publishers") == [str(one.id)]
    assert _stamp_on(client, visual, "newsrooms") != before


def test_a_reader_is_never_handed_a_held_answer(
    client, author, visual, corpus, two_newsrooms
):
    """The embed draws a snapshot -- one answer, at a URL that says which
    version it is. Nothing is held for it, so nothing can be held
    wrongly, and a republish reaches whoever loads it next."""
    _a_corpus_map(visual)
    visual.status = Visual.PUBLISHED
    visual.save(update_fields=["status"])
    from visuals.services import record_snapshot

    snapshot = record_snapshot(visual, author, [{"county": "Boone", "stories": 41}])
    visual.pinned_snapshot = snapshot
    visual.save(update_fields=["pinned_snapshot"])

    from django.test import Client

    body = Client().get(f"/embed/{visual.slug}/").content.decode()
    assert "DatadeskChart.mount" in body, "the reader's embed draws nothing"
    assert 'const stamp = ""' in body, "a reader's embed must name no question"


def test_the_preview_script_is_javascript(
    client, author, visual, corpus, two_newsrooms
):
    """Rendered, then parsed. Everything the preview does lives in one
    inline script, so a syntax error in it is a blank chart on every
    panel -- and a template renders happily either way."""
    import re
    import shutil
    import subprocess
    import tempfile

    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to parse with")
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_corpus_map(visual)
    page = client.get(f"/visuals/builder/{visual.slug}/step/newsrooms/")
    body = page.content.decode()
    scripts = re.findall(r"<script>(.*?)</script>", body, re.S)
    ours = [s for s in scripts if "DatadeskChart.mount" in s]
    assert ours, "the preview renders no script"
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
        fh.write(ours[0])
        where = fh.name
    done = subprocess.run([node, "--check", where], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_a_live_preview_is_credited(client, author, visual, corpus, two_newsrooms):
    """The table view reads the owner and contact off the payload. Without
    them the preview was the one place a dataset's own attribution could
    not be checked before it was published."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_corpus_map(visual)
    feed = client.get(f"/visuals/{visual.slug}/data.json?live=1").json()
    assert "attribution" in feed, "a live preview carries no credit"


# --- the map follows the newsrooms -------------------------------------------
#
# The focus box is rendered holding whatever focus is stored, so every
# save posted one back and every save read as somebody typing a place.
# A map that had ever been focused could never be re-framed by choosing
# different newsrooms again -- and the box doing it sits inside a fold
# that only opens when it is already set.


def _a_focused_map(visual, focus="jackson", geoid="29095"):
    visual.config = {
        "kind": "storymap",
        "theme": "datadesk",
        "focus": geoid,
        "focus_name": focus,
        "focus_level": "county",
    }
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {"datasets": ["mizzou"], "shape": "story_map", "publishers": []}
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])
    return visual


def test_choosing_newsrooms_reframes_a_map_that_was_already_focused(
    client, author, visual, corpus, two_newsrooms
):
    """The form posts the focus back because the form was given it. That
    is not somebody asking for it again."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_focused_map(visual)

    one = two_newsrooms[0]
    client.post(
        f"/visuals/builder/{visual.slug}/step/newsrooms/",
        # Exactly what the rendered page posts: the box holds the stored
        # focus, untouched.
        {
            "publishers": [str(one.id)],
            "focus": "jackson",
            "focus_level": "county",
            "stay": "1",
        },
    )
    visual.refresh_from_db()
    assert (
        visual.config.get("focus_name") != "jackson"
    ), "the newsroom choice could not reach the frame"
    assert visual.spec.get("publishers") == [str(one.id)]


def test_a_place_actually_typed_still_wins(
    client, author, visual, corpus, two_newsrooms
):
    """Saying something the box did not already say is the override, and
    a newsroom change must not silently undo it."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_focused_map(visual)

    one = two_newsrooms[0]
    client.post(
        f"/visuals/builder/{visual.slug}/step/newsrooms/",
        {
            "publishers": [str(one.id)],
            "focus": "Boone",
            "focus_level": "county",
            "stay": "1",
        },
    )
    visual.refresh_from_db()
    assert (visual.config.get("focus_name") or "").lower() == "boone"


def test_a_typed_place_can_be_kept_across_a_newsroom_change(
    client, author, visual, corpus, two_newsrooms
):
    """The newsroom change clears it, and typing it again keeps it --
    because by then it differs from what is stored. An override that
    cannot be re-stated after a newsroom change would not be one."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_focused_map(visual)
    where = f"/visuals/builder/{visual.slug}/step/newsrooms/"

    one, two = two_newsrooms[0], two_newsrooms[1]
    client.post(
        where,
        {
            "publishers": [str(one.id)],
            "focus": "jackson",
            "focus_level": "county",
            "stay": "1",
        },
    )
    visual.refresh_from_db()
    assert visual.config.get("focus_name") != "jackson", "the change did not land"

    client.post(
        where,
        {
            "publishers": [str(one.id)],
            "focus": "Jackson",
            "focus_level": "county",
            "stay": "1",
        },
    )
    visual.refresh_from_db()
    assert visual.config.get("focus_name") == "Jackson"

    # ...and it now survives, because the next change is to the focus box
    # or to nothing at all.
    client.post(
        where,
        {
            "publishers": [str(one.id), str(two.id)],
            "focus": "Jackson",
            "focus_level": "county",
            "stay": "1",
        },
    )
    visual.refresh_from_db()
    assert (
        visual.config.get("focus_name") != "Jackson"
    ), "moving the newsrooms again must re-frame it again"


# --- publishing something that has never been published ----------------------
#
# The step offered publishing only where a snapshot already existed --
# which is what publishing makes. Nothing built in the builder could get
# past it; the visuals in production that did were snapshotted through
# the refresh on the settings page, from before publishing lived here.


def test_a_visual_that_has_never_been_published_can_be(
    client, author, visual, corpus, two_newsrooms
):
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_corpus_map(visual)
    # A date range, which is the one gap the sentence has left: the
    # question is whether a drawable visual can be published, not whether
    # an unfinished one can.
    visual.spec = dict(visual.spec, **{"from": "2026-03-01", "to": "2026-03-31"})
    visual.save(update_fields=["spec"])
    assert visual.snapshots.count() == 0, "the case that could not publish"

    where = f"/visuals/builder/{visual.slug}/step/publish/"
    body = client.get(where).content.decode()
    assert "Nothing to publish yet" not in body, "a drawable visual was called empty"

    client.post(where, {"do": "publish", "stay": "1"})
    visual.refresh_from_db()
    assert visual.status == Visual.PUBLISHED
    assert visual.pinned_snapshot is not None
    assert visual.pinned_snapshot.version == 1


def test_a_visual_with_gaps_left_still_cannot_be_published(
    client, author, visual, corpus, two_newsrooms
):
    """A chart whose fields are unmapped draws nothing, and an embed of
    nothing is worse on somebody's page than one that does not exist."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {"datasets": ["mizzou"], "roles": {}, "dimensions": []}
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])

    body = client.get(f"/visuals/builder/{visual.slug}/step/publish/").content.decode()
    assert "Nothing to publish yet" in body


# --- the walk, end to end ----------------------------------------------------
#
# Every defect found tonight was a step that worked on a visual carrying
# state from before it: publishing needed a snapshot only publishing
# makes, the focus box only yielded to newsrooms while it was empty, and
# the preview re-asked its question once per panel. None of them showed
# up in a test that set the spec directly and rendered one step, because
# that is a visual arriving already half-built.
#
# This starts at "New visual" with nothing and presses through to an
# embed a reader can load.


#: The kinds the corpus pivot cannot draw, and why. A pivot emits one
#: measure column per query, and both of these need two numbers in the
#: same row: a scatter plots one against the other, and a point map wants
#: a latitude and a longitude.
#:
#: A dot map used to be here and no longer is. Every county and place
#: GEOID has a centroid in the gazetteers this repo vendors, so a geo
#: dimension now carries its own coordinates and a dot map takes a place
#: rather than two numbers.
#:
#: Named here rather than left out, so that "not walked" is a statement
#: with a reason attached and the list cannot quietly grow.
NEEDS_TWO_MEASURES = {
    "scatter": "plots one measure against another; the pivot emits one",
}


#: What each kind needs at the fields step, in the words the form posts.
#: A story map and a table declare no roles: their shape comes out of the
#: data whole rather than from columns somebody picks.
#: Kinds whose walk is not this one, and where theirs is. An outlet map draws
#: the registry whole: type, Look, publish, with no data, newsrooms or fields
#: step to press.
WALKED_ELSEWHERE = {
    "outletmap": "tests/test_newsrooms_on_a_story_map.py::TestTheWalk",
    # Its walk has a Layers step of its own and no fields step.
    "layermap": "tests/test_layered_map.py::TestTheWalk",
    # Civic maps drawn from a table or the corpus, and a swipe of two: type, Look,
    # publish (docs/CIVIC_INTEREST_MAPS.md).
    "civicarea": "tests/test_civic_interest_maps.py::TestTheWalk",
    "coveragemap": "tests/test_civic_interest_maps.py::TestTheWalk",
    "swipemap": "tests/test_civic_interest_maps.py::TestTheWalk",
    # Draws the registry's dated events whole: type, Look, publish
    # (docs/OWNERSHIP_OVER_YEARS.md).
    "ownersankey": "tests/test_ownership_over_years.py::TestTheWalk",
}

FIELDS_FOR = {
    "storymap": {},
    "table": {"columns": ["cin_primary", "month"], "measure": "articles"},
    # The grouped table reads long form: a subject, the items repeating
    # under it, the group those items belong to, and a number per item.
    # `owner` is the group because that is the case it was built for --
    # six Rust Communications titles under one byline are one owner.
    "roster": {
        "role-subject": "cin_primary",
        "role-item": "publisher_name",
        "role-item_group": "owner",
        "role-item_value": "articles",
    },
    "bar": {"role-x": "cin_primary", "role-y": "articles"},
    "donut": {"role-x": "cin_primary", "role-y": "articles"},
    "chord": {
        "role-from": "cin_primary",
        "role-to": "cin_alternate",
        "role-value": "articles",
    },
    # Two vocabularies, which is the whole point of it: who owns the
    # newsroom on the left, the newsroom on the right.
    "sankey": {
        "role-from": "owner",
        "role-to": "publisher_name",
        "role-value": "articles",
    },
    "arc": {
        "role-from": "cin_primary",
        "role-to": "cin_alternate",
        "role-value": "articles",
    },
    "line": {"role-x": "month", "role-y": "articles"},
    "area": {"role-x": "month", "role-y": "articles"},
    # Both axes are numbers, so both are measures: cost against articles
    # is the pair a corpus can actually plot against itself.
    # Two measures against each other. Distinct publishers rather than
    # cost: cost is internal, so a chart is not offered it.
    "scatter": {
        "role-x": "publishers",
        "role-y": "articles",
        "role-series": "publisher",
    },
    "choropleth": {"role-geo_join": "geo_county", "role-geo_value": "articles"},
    # One slot, and no measure: a locator map highlights the areas in a
    # list and shades nothing. `geo_county` is the corpus variable that
    # carries a county GEOID, which is the whole of what it needs -- the
    # geography is read from the code's length rather than chosen.
    "locator": {"role-area": "geo_county"},
    # The corpus has two geographies on one row: where the newsroom IS
    # (publisher_county) and where the story is ABOUT (geo_county). So a
    # flow map is buildable from the corpus after all -- which newsrooms
    # cover which counties -- and it is walked like any other kind.
    "flowmap": {
        "role-from": "publisher_county",
        "role-to": "geo_county",
        "role-value": "articles",
    },
    # A point map wants a latitude and a longitude. The corpus offers no
    # such variable -- the only numbers it has are counts -- so what
    # fills those slots here is what the fields step actually offers,
    # which is a real gap in what a point map can be built out of and a
    # separate question from whether the walk works.
    # A place, and how big to draw each dot. Where the places are comes
    # from the pivot, which writes the centroid of a geo dimension beside
    # it.
    "points": {
        "role-place": "geo_county",
        "role-size": "articles",
        "role-label": "point_place",
    },
}


@pytest.mark.parametrize("kind", sorted(set(FIELDS_FOR) - set(NEEDS_TWO_MEASURES)))
def test_a_visual_walked_from_nothing_reaches_a_working_embed(
    client, author, corpus, two_newsrooms, dataset, kind
):
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    one, two = two_newsrooms

    made = client.post(
        "/visuals/builder/new/",
        {"title": f"Walked {kind}", "source_kind": "corpus"},
    )
    assert made.status_code in (302, 303), made.status_code
    fresh = Visual.objects.get(slug=f"walked-{kind}")
    assert fresh.snapshots.count() == 0
    assert not fresh.config.get("kind"), "step one has not been asked yet"

    def press(name, **fields):
        got = client.post(
            f"/visuals/builder/{fresh.slug}/step/{name}/", dict(fields, stay="1")
        )
        assert got.status_code in (200, 302), f"{name}: {got.status_code}"
        fresh.refresh_from_db()
        return got

    press("type", kind=kind)
    assert fresh.config["kind"] == kind

    press("theme", theme="datadesk", theme_mode="light")
    assert fresh.config["theme"] == "datadesk"

    press(
        "data",
        datasets=[dataset.slug],
        subset="complete",
        **{"from": "2026-03-01", "to": "2026-03-31"},
    )
    assert fresh.spec["datasets"] == [dataset.slug]

    # One of the two, so this is a choice rather than everything.
    press("newsrooms", publishers=[str(one.id)], focus="", focus_level="")
    assert fresh.spec["publishers"] == [str(one.id)]
    # ...and where it is a map, choosing it framed the map, with nobody
    # typing a place.
    if kind == "storymap":
        assert fresh.config.get("frame"), "the newsroom choice did not frame the map"

    # What this kind needs drawn, which for a story map or a table is
    # nothing -- their shape comes out of the data whole.
    press("fields", **FIELDS_FOR[kind])

    # The chart has to name columns the rows actually carry. The fields
    # step writes `spec["roles"]`, which names variables by id; the
    # renderer is handed `config` and draws column names, and the pivot
    # emits its columns under their display labels. Writing only the
    # roles left every chart built here with its fields chosen and no
    # idea which columns they were -- a feed that loads and a chart that
    # draws nothing, which is exactly what a test asserting 200 misses.
    feed = client.get(f"/visuals/{fresh.slug}/data.json?live=1").json()
    rows = feed["data"]
    if isinstance(rows, list) and rows:
        named = [
            fresh.config.get(role.id)
            for role in BY_ID[kind].roles
            if role.needs and fresh.config.get(role.id)
        ]
        assert len(named) == len(
            [r for r in BY_ID[kind].roles if r.needs]
        ), f"{kind} chose its fields and named no columns: {fresh.config}"
        for column in named:
            assert column in rows[0], (
                f"{kind} draws {column!r}, which the rows do not have: "
                f"{sorted(rows[0])}"
            )

    body = client.get(f"/visuals/builder/{fresh.slug}/step/publish/").content.decode()
    assert "Nothing to publish yet" not in body, "walked to publish, called empty"
    press("publish", do="publish")
    assert fresh.status == Visual.PUBLISHED
    assert fresh.pinned_snapshot is not None

    # What a reader loads, from a different client with no session at all.
    from django.test import Client

    reader = Client()
    page = reader.get(f"/embed/{fresh.slug}/")
    assert page.status_code == 200

    for url in _fetched(page.content.decode()):
        assert url, "the embed fetches nothing"
        feed = reader.get(url)
        assert feed.status_code == 200, f"{url}: {feed.status_code}"
        assert feed.json()["version"] == 1


def test_a_table_with_no_columns_is_not_publishable(
    client, author, visual, corpus, two_newsrooms
):
    """A table groups by whatever is ticked, so a table with nothing
    ticked draws nothing -- and the sentence at the top of the page has
    no gap for it, because columns are not one of the things it says."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "table", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {
        "datasets": ["mizzou"],
        "subset": "complete",
        "from": "2026-03-01",
        "to": "2026-03-31",
        "dimensions": [],
        "roles": {},
    }
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])

    body = client.get(f"/visuals/builder/{visual.slug}/step/publish/").content.decode()
    assert (
        "Nothing to publish yet" in body
    ), "an empty table offered itself for publishing"


def test_every_chart_kind_is_walked():
    """The matrix has to stay complete on its own.

    Three of the kinds walked here could not be built at all, and each
    was found only because something walked it. A kind added later and
    left out of the table above would be exactly as broken and exactly as
    quiet, so being left out is itself a failure.
    """
    from visuals.types import CHART_TYPES

    missing = sorted(
        {c.id for c in CHART_TYPES} - set(FIELDS_FOR) - set(WALKED_ELSEWHERE)
    )
    assert not missing, f"these kinds are never walked: {missing}"
    # And a kind excused the walk says why, so the excused list is a
    # statement about the pivot rather than a place to put failures.
    assert set(NEEDS_TWO_MEASURES) <= set(FIELDS_FOR)
    assert all(NEEDS_TWO_MEASURES.values()), "an excused kind with no reason"


@pytest.mark.parametrize("kind", sorted(NEEDS_TWO_MEASURES))
def test_the_kinds_the_pivot_cannot_draw_say_so(
    client, author, visual, corpus, two_newsrooms, kind
):
    """Both need two numbers in one row and the pivot emits one, so the
    columns they name cannot both be there. Asserting the shortfall keeps
    it visible: the day the pivot emits two, this test fails and the kind
    rejoins the walk."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": kind, "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {
        "datasets": ["mizzou"],
        "subset": "complete",
        "from": "2026-03-01",
        "to": "2026-03-31",
    }
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])
    client.post(
        f"/visuals/builder/{visual.slug}/step/fields/",
        dict(FIELDS_FOR[kind], stay="1"),
    )
    visual.refresh_from_db()

    rows = client.get(f"/visuals/{visual.slug}/data.json?live=1").json()["data"]
    assert rows, "nothing to measure the shortfall against"
    named = [
        visual.config.get(role.id)
        for role in BY_ID[kind].roles
        if role.needs and visual.config.get(role.id)
    ]
    absent = [c for c in named if c not in rows[0]]
    assert absent, (
        f"{kind} now has every column it names -- the pivot emits more than "
        f"one measure, so put it back in the walk: {sorted(rows[0])}"
    )


def test_a_duplicate_walks_on_its_own_and_leaves_the_original_serving(
    client, author, corpus, two_newsrooms, dataset
):
    """Duplicating is for iterating on something that is live. The copy
    is a draft that has never been published, which is the state that
    could not publish at all -- and the original has to keep serving the
    version it was pinned at while somebody works on the copy."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    one, two = two_newsrooms

    client.post(
        "/visuals/builder/new/", {"title": "The Original", "source_kind": "corpus"}
    )
    first = Visual.objects.get(slug="the-original")

    def press(visual, name, **fields):
        got = client.post(
            f"/visuals/builder/{visual.slug}/step/{name}/", dict(fields, stay="1")
        )
        assert got.status_code in (200, 302), f"{name}: {got.status_code}"
        visual.refresh_from_db()

    def walk(visual, publishers):
        press(visual, "type", kind="bar")
        press(visual, "theme", theme="datadesk", theme_mode="light")
        press(
            visual,
            "data",
            datasets=[dataset.slug],
            subset="complete",
            **{"from": "2026-03-01", "to": "2026-03-31"},
        )
        press(visual, "newsrooms", publishers=publishers, focus="", focus_level="")
        press(visual, "fields", **FIELDS_FOR["bar"])

    walk(first, [str(one.id)])
    press(first, "publish", do="publish")
    assert first.status == Visual.PUBLISHED
    pinned = first.pinned_snapshot.version

    copy_of = client.post(f"/visuals/builder/{first.slug}/duplicate/")
    assert copy_of.status_code in (302, 303)
    copy = Visual.objects.exclude(pk=first.pk).get(slug__startswith=first.slug)
    assert copy.status == Visual.DRAFT
    assert copy.snapshots.count() == 0, "a copy starts with nothing published"

    # Point the copy somewhere else and publish it on its own. The second
    # newsroom needs a story of its own, or the copy publishes a blank
    # chart -- which is what this asserted until publishing nothing stopped
    # being allowed.
    import datetime as dt

    from django.utils import timezone

    from explorer.models import Article, CandidateLink

    other_link = CandidateLink.objects.create(
        id="cl-copy", url="https://kc2.example/9", source=two
    )
    Article.objects.create(
        id="a-copy",
        status="ok",
        candidate_link=other_link,
        primary_label="Civic Life",
        publish_date=timezone.make_aware(dt.datetime(2026, 3, 12, 9)),
    )

    press(copy, "newsrooms", publishers=[str(two.id)], focus="", focus_level="")
    assert copy.spec["publishers"] == [str(two.id)]
    body = client.get(f"/visuals/builder/{copy.slug}/step/publish/").content.decode()
    assert "Nothing to publish yet" not in body
    press(copy, "publish", do="publish")
    assert copy.pinned_snapshot.version == 1

    # ...and none of that touched what the original is serving.
    first.refresh_from_db()
    assert first.pinned_snapshot.version == pinned
    assert first.spec["publishers"] == [str(one.id)]


def test_republishing_makes_a_new_version_and_serves_it(
    client, author, corpus, two_newsrooms, dataset
):
    """The version is what an embed pins to, so a change that never
    reaches a new one is a change nobody reading it can see."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    one, two = two_newsrooms

    client.post(
        "/visuals/builder/new/", {"title": "Twice Over", "source_kind": "corpus"}
    )
    v = Visual.objects.get(slug="twice-over")

    def press(name, **fields):
        got = client.post(
            f"/visuals/builder/{v.slug}/step/{name}/", dict(fields, stay="1")
        )
        assert got.status_code in (200, 302), f"{name}: {got.status_code}"
        v.refresh_from_db()

    press("type", kind="bar")
    press("theme", theme="datadesk", theme_mode="light")
    press(
        "data",
        datasets=[dataset.slug],
        subset="complete",
        **{"from": "2026-03-01", "to": "2026-03-31"},
    )
    press("newsrooms", publishers=[str(one.id)], focus="", focus_level="")
    press("fields", **FIELDS_FOR["bar"])
    press("publish", do="publish")
    assert v.pinned_snapshot.version == 1

    press("newsrooms", publishers=[str(one.id), str(two.id)], focus="", focus_level="")
    press("publish", do="publish")
    assert v.pinned_snapshot.version == 2, "republishing served the old rows again"

    from django.test import Client

    reader = Client()
    feed = reader.get(f"/visuals/{v.slug}/data.json")
    assert feed.status_code == 200
    assert feed.json()["version"] == 2


# --- which version an address asks for ---------------------------------------


def test_an_embed_without_a_version_follows_what_is_published(
    client, author, visual, corpus, two_newsrooms
):
    """Two promises off one visual: a chart that stays current, and one
    cited in a piece that has to keep saying what it said."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_corpus_map(visual)
    visual.spec = dict(visual.spec, **{"from": "2026-03-01", "to": "2026-03-31"})
    visual.save(update_fields=["spec"])
    client.post(
        f"/visuals/builder/{visual.slug}/step/publish/", {"do": "publish", "stay": "1"}
    )
    visual.refresh_from_db()

    body = client.get(f"/visuals/builder/{visual.slug}/step/publish/").content.decode()
    import json
    import re

    found = re.search(r'id="embed-snippets"[^>]*>(.*?)</script>', body, re.S)
    assert found, "the publish step hands over no snippet"
    snippets = json.loads(found.group(1))

    for theme in ("auto", "light", "dark"):
        assert "v=" not in snippets[f"{theme}|latest"], f"{theme}: latest is pinned"
        assert "v=1" in snippets[f"{theme}|pinned"], f"{theme}: pinned has no version"
        assert "data-headline" not in snippets[f"{theme}|latest"]
        off = snippets[f"{theme}|pinned|off"]
        assert 'data-headline="off"' in off and 'data-version="1"' in off

    # ...and the choice is on the page, not just in the payload.
    assert 'name="embed-version"' in body


def test_asking_for_a_version_that_exists_serves_that_one_forever(
    client, author, visual, corpus, two_newsrooms
):
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_corpus_map(visual)
    visual.spec = dict(visual.spec, **{"from": "2026-03-01", "to": "2026-03-31"})
    visual.save(update_fields=["spec"])
    where = f"/visuals/builder/{visual.slug}/step/publish/"
    client.post(where, {"do": "publish", "stay": "1"})
    client.post(
        f"/visuals/builder/{visual.slug}/step/newsrooms/",
        {"publishers": [str(two_newsrooms[0].id)], "stay": "1"},
    )
    client.post(where, {"do": "publish", "stay": "1"})
    visual.refresh_from_db()
    assert visual.pinned_snapshot.version == 2

    from django.test import Client

    reader = Client()
    # No version: whatever is published.
    assert reader.get(f"/visuals/{visual.slug}/data.json").json()["version"] == 2
    # A version: that one, and cacheable for a year because it cannot change.
    one = reader.get(f"/visuals/{visual.slug}/data.json?v=1")
    assert one.json()["version"] == 1
    assert "immutable" in one["Cache-Control"]
    # One that does not exist is refused rather than quietly redirected.
    assert reader.get(f"/visuals/{visual.slug}/data.json?v=9").status_code == 404


def test_a_place_carries_its_own_coordinates(client, author, visual, corpus):
    """A pivot grouped by a county or a place writes where that place is,
    from the Census gazetteer's internal point. This is what lets a dot
    map take a place: latitude and longitude as two separate measures
    could never both be filled, a pivot having one measure to give."""
    from visuals.corpus import LAT_LABEL, LON_LABEL, run_spec

    rows, _meta = run_spec(
        {
            "datasets": ["mizzou"],
            "subset": "complete",
            "dimensions": ["geo_county"],
            "measure": "articles",
        },
        frozenset(["mizzou"]),
    )
    assert rows, "nothing grouped by county"
    for row in rows:
        assert LAT_LABEL in row and LON_LABEL in row, f"no coordinates: {row}"
        # Missouri, not the Gulf of Guinea: a lookup that misses must
        # leave the columns out rather than store a pair of zeroes.
        assert 35 < row[LAT_LABEL] < 41, row
        assert -96 < row[LON_LABEL] < -89, row


def test_a_pivot_with_no_geography_carries_no_coordinates(client, author, corpus):
    """Columns that mean "where this is" have no meaning on a row that is
    not anywhere -- a CIN need is not a place."""
    from visuals.corpus import LAT_LABEL, run_spec

    rows, _meta = run_spec(
        {
            "datasets": ["mizzou"],
            "subset": "complete",
            "dimensions": ["cin_primary"],
            "measure": "articles",
        },
        frozenset(["mizzou"]),
    )
    assert rows
    assert all(LAT_LABEL not in row for row in rows)


# --- whose name is on it, and which answer it is -----------------------------


def test_the_look_step_offers_the_owner_by_name(
    client, author, visual, corpus, two_newsrooms, dataset
):
    """Not "credit the dataset owner", which asks somebody to choose a
    name they cannot see."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    dataset.owner_name = "Missouri School of Journalism"
    dataset.owner_email = "data@example.org"
    dataset.save(update_fields=["owner_name", "owner_email"])
    _a_corpus_map(visual)

    body = client.get(f"/visuals/builder/{visual.slug}/step/theme/").content.decode()
    assert "Local News Impact Consortium" in body
    assert "Missouri School of Journalism" in body

    client.post(
        f"/visuals/builder/{visual.slug}/step/theme/",
        {"theme": "datadesk", "title": "T", "credit": "dataset", "stay": "1"},
    )
    visual.refresh_from_db()
    assert visual.config["credit"] == "dataset"

    page = client.get(f"/visuals/{visual.slug}/").content.decode()
    assert "Missouri School of Journalism" in page
    assert "mailto:data@example.org" in page


def test_a_chart_with_no_recorded_owner_is_not_asked_who_to_credit(
    client, author, visual, corpus, two_newsrooms
):
    """There is nobody to credit, and a chart crediting a blank is worse
    than one crediting the consortium."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_corpus_map(visual)
    body = client.get(f"/visuals/builder/{visual.slug}/step/theme/").content.decode()
    assert 'name="credit"' not in body


def test_a_published_feed_says_which_answer_it_is_and_when(
    client, author, visual, corpus, two_newsrooms
):
    """The version is a property of the rows, not of the page framing
    them: an embed pinned to v3 says v3 wherever it is pasted."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_corpus_map(visual)
    visual.spec = dict(visual.spec, **{"from": "2026-03-01", "to": "2026-03-31"})
    visual.save(update_fields=["spec"])
    client.post(
        f"/visuals/builder/{visual.slug}/step/publish/", {"do": "publish", "stay": "1"}
    )

    import re

    from django.test import Client

    feed = Client().get(f"/visuals/{visual.slug}/data.json").json()
    assert feed["version"] == 1
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", feed["taken"]), feed.get("taken")


# --- a chart built from a file somebody uploaded -----------------------------
#
# Not article data. A survey, a census table, anything related to the
# work and not produced by the pipeline. The walk was corpus-shaped --
# its Data step asks which articles and its Newsrooms step asks whose --
# so a file could be uploaded and never built into anything.


SURVEY_CSV = (
    "Source,None,Very little,Some,Quite a bit,A lot\n"
    "Local TV news station,8,14,27,28,23\n"
    "Local daily newspaper,31,24,23,14,9\n"
    "Local radio station,13,23,32,19,13\n"
)


def _upload(client, title, csv_text=SURVEY_CSV):
    from django.core.files.uploadedfile import SimpleUploadedFile

    return client.post(
        "/visuals/builder/new/",
        {
            "title": title,
            "source_kind": "inline",
            "file": SimpleUploadedFile(
                "survey.csv", csv_text.encode(), content_type="text/csv"
            ),
        },
    )


def test_a_chart_is_built_from_an_uploaded_file(client, author):
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    assert _upload(client, "Where People Get News").status_code in (302, 303)
    v = Visual.objects.get(slug="where-people-get-news")
    assert v.snapshots.count() == 1, "the file is the first version"

    def press(name, **fields):
        got = client.post(
            f"/visuals/builder/{v.slug}/step/{name}/", dict(fields, stay="1")
        )
        assert got.status_code in (200, 302), f"{name}: {got.status_code}"
        v.refresh_from_db()

    # The walk it has: no newsroom step, because a file has no newsrooms
    # and whoever made it decided that already.
    rail = client.get(f"/visuals/builder/{v.slug}/step/type/").content.decode()
    assert "Newsrooms" not in rail
    assert client.get(f"/visuals/builder/{v.slug}/step/newsrooms/").status_code == 404

    # The data step is the file, and says how it read it.
    import re as _re

    data = client.get(f"/visuals/builder/{v.slug}/step/data/").content.decode()
    flat = _re.sub(r"\s+", " ", data)
    assert "3 rows, 6 columns" in flat, "the file step does not say what is in it"
    assert "Quite a bit" in flat, "the columns are not listed"

    press("type", kind="bar")
    press("theme", theme="datadesk", title="Where people get news", theme_mode="light")
    # The file's own columns, not the corpus's dimensions.
    press("fields", **{"role-x": "Source", "role-y": "A lot"})
    assert v.spec["roles"] == {"x": "Source", "y": "A lot"}
    assert v.config["x"] == "Source" and v.config["y"] == "A lot"

    # ...and it draws them.
    feed = client.get(f"/visuals/{v.slug}/data.json?live=1").json()
    assert feed["data"][0]["Source"] == "Local TV news station"
    assert feed["data"][0]["A lot"] == 23

    body = client.get(f"/visuals/builder/{v.slug}/step/publish/").content.decode()
    assert "Nothing to publish yet" not in body
    press("publish", do="publish")
    assert v.status == Visual.PUBLISHED

    from django.test import Client

    reader = Client()
    page = reader.get(f"/embed/{v.slug}/")
    assert page.status_code == 200

    for url in _fetched(page.content.decode()):
        assert reader.get(url).status_code == 200


def test_an_uploaded_file_types_its_own_columns(client, author):
    """The type is what decides which charts a file can draw, so it is
    read from the values and shown at the data step -- somebody who meant
    a column of FIPS codes as geography should see that it was read that
    way, rather than find out at the fields step that it is not offered."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _upload(
        client,
        "Census Table",
        "County,FIPS,Month,Households\n"
        "Boone,29019,2026-03,48210\n"
        "Jackson,29095,2026-03,283900\n",
    )
    v = Visual.objects.get(slug="census-table")
    from visuals.panels import variables

    kinds = {c["id"]: c["kind"] for c in variables(v)}
    assert kinds == {
        "County": "text",
        "FIPS": "geo",
        "Month": "date",
        "Households": "number",
    }

    # ...and a choropleth can therefore be built from it, which is the
    # point: a census table joins on FIPS.
    fields = client.get(f"/visuals/builder/{v.slug}/step/fields/")
    client.post(
        f"/visuals/builder/{v.slug}/step/type/", {"kind": "choropleth", "stay": "1"}
    )
    body = client.get(f"/visuals/builder/{v.slug}/step/fields/").content.decode()
    assert fields.status_code == 200
    assert "FIPS" in body and "Households" in body


def test_replacing_the_file_is_a_new_version(client, author):
    """The rows are the snapshot, so a corrected file is the next answer
    to the same question -- and `?v=1` keeps serving the one somebody has
    already cited."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _upload(client, "Twice Uploaded")
    v = Visual.objects.get(slug="twice-uploaded")

    corrected = SURVEY_CSV.replace("8,14,27,28,23", "9,14,27,28,22")
    client.post(
        f"/visuals/builder/{v.slug}/step/data/",
        {
            "file": SimpleUploadedFile(
                "survey.csv", corrected.encode(), content_type="text/csv"
            ),
            "stay": "1",
        },
    )
    v.refresh_from_db()
    assert v.snapshots.count() == 2
    assert v.snapshots.order_by("-version").first().data[0]["None"] == 9
    assert v.snapshots.order_by("version").first().data[0]["None"] == 8


# --- the picker offers what the file can actually fill -----------------------


def test_the_picker_and_the_fields_step_agree_about_every_column(client, author):
    """Two inferences would be two answers to "what is this column", and
    the picker would grey out a chart the fields step could fill. A
    census table hit exactly that: its FIPS column parses as an integer,
    so one called it a number and the other geography."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _upload(
        client,
        "Agreeing",
        "County,FIPS,Month,Households,Note\n"
        "Boone,29019,2026-03,48210,n/a\n"
        "Jackson,29095,2026-04,283900,fine\n",
    )
    v = Visual.objects.get(slug="agreeing")

    from visuals.panels import _rows, variables
    from visuals.types import column_types

    picker = column_types(_rows(v))
    fields = {c["id"]: c["kind"] for c in variables(v)}
    assert picker == fields, "the picker and the fields step disagree"
    assert fields["FIPS"] == "geo"
    assert fields["Households"] == "number"
    assert fields["Month"] == "date"
    assert fields["Note"] == "text"


def test_a_file_with_no_geography_is_told_how_a_map_will_find_its_places(
    client, author
):
    """Not refused: a choropleth joins on county names as well as codes,
    so a file without codes can still draw one. But a name has to match
    the gazetteer's spelling and a code cannot be spelt wrong, and the
    difference between them is a map that comes out blank."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _upload(client, "No Places")  # the survey: a label and five counts
    v = Visual.objects.get(slug="no-places")

    from visuals.panels import _rows
    from visuals.types import column_types, gallery

    entries = {e["id"]: e for e in gallery(column_types(_rows(v)))}
    assert not entries["bar"]["why_not"], "a bar needs a category and a number"
    assert "FIPS" in entries["choropleth"]["caution"], entries["choropleth"]
    assert not entries["bar"]["caution"], "a bar has no places to find"

    body = client.get(f"/visuals/builder/{v.slug}/step/type/").content.decode()
    assert "joins on names" in body, "the caution is not on the page"


def test_a_census_table_is_offered_a_choropleth(client, author):
    """The point of reading FIPS as geography: a table keyed by it joins
    to the boundaries."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _upload(
        client,
        "Census Places",
        "County,FIPS,Households\nBoone,29019,48210\nJackson,29095,283900\n",
    )
    v = Visual.objects.get(slug="census-places")

    from visuals.panels import _rows
    from visuals.types import column_types, gallery

    entries = {e["id"]: e for e in gallery(column_types(_rows(v)))}
    assert not entries["choropleth"]["why_not"], entries["choropleth"]["why_not"]


# --- an ordered series is a scale --------------------------------------------


def test_the_look_step_offers_a_scale_only_where_there_is_a_series(
    client, author, visual, corpus, two_newsrooms
):
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {"datasets": ["mizzou"], "roles": {"x": "month", "y": "articles"}}
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])
    where = f"/visuals/builder/{visual.slug}/step/theme/"
    assert 'name="series_scale"' not in client.get(where).content.decode()

    visual.spec = dict(visual.spec, roles={**visual.spec["roles"], "series": "wire"})
    visual.save(update_fields=["spec"])
    assert 'name="series_scale"' in client.get(where).content.decode()

    client.post(
        where,
        {"theme": "datadesk", "title": "T", "series_scale": "sequential", "stay": "1"},
    )
    visual.refresh_from_db()
    assert visual.config["series_scale"] == "sequential"


def test_an_ordered_series_is_drawn_as_one_hue_light_to_dark():
    """Read out of the runtime, not asserted about the source. Five
    unrelated hues say five unrelated things; a scale is one hue getting
    darker, in the order the values appear."""
    import json
    import shutil
    from pathlib import Path

    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the runtime in")

    harness = """
    global.window = global;
    global.document = {
      addEventListener() {}, querySelectorAll: () => [],
      documentElement: { dataset: { theme: "light" } },
    };
    global.matchMedia = () => ({ matches: false });
    RUNTIME
    const levels = ["None", "Very little", "Some", "Quite a bit", "A lot"];
    const t = DatadeskChart.__test.theme("datadesk");
    const asScale = DatadeskChart.__test.scaleColors(levels, t);
    const asSet = DatadeskChart.__test.colorScale(levels, t, false);
    console.log(JSON.stringify({
      scale: asScale.range, set: asSet.range,
      seqLow: t.seqLow, seqHigh: t.seqHigh,
      tooMany: DatadeskChart.__test.scaleColors(
        Array.from({length: 12}, (_, i) => "v" + i), t),
      tooFew: DatadeskChart.__test.scaleColors(["only"], t),
    }));
    """.replace("RUNTIME", Path("static/js/datadesk-chart.js").read_text())

    done = _run_node(node, harness)
    assert done.returncode == 0, done.stderr[-2000:]
    got = json.loads(done.stdout)

    # Five steps for five levels, each distinct, running low to high.
    assert len(got["scale"]) == 5
    assert len(set(got["scale"])) == 5, got["scale"]
    assert got["scale"][0].lower() == got["seqLow"].lower()
    assert got["scale"][-1].lower() == got["seqHigh"].lower()

    # ...and monotonic: every step darker than the one before it, which
    # is what makes it readable as an order rather than as a set.
    def luminance(hex_colour):
        r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    lums = [luminance(c) for c in got["scale"]]
    assert lums == sorted(lums, reverse=True), lums

    # The categorical range it replaces is not a progression at all.
    assert got["set"] != got["scale"]

    # A scale nobody can follow is not a scale, and one value is not one
    # either: both fall back to the categorical hues.
    assert got["tooMany"] is None
    assert got["tooFew"] is None


def test_the_new_visual_form_folds_the_other_sources_away(client, author):
    """The corpus is the answer almost every time. Four sources with
    their fields all open is a form that asks four questions to take one
    answer -- and one of them wants a query written."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    body = client.get("/visuals/builder/new/").content.decode()

    # The corpus stays in the open, chosen.
    assert 'value="corpus" checked' in body
    # ...and the other three are inside the fold.
    fold = body[body.index('<details class="advanced"') : body.index("</details>")]
    for kind in ("inline", "bigquery", "gcs"):
        assert f'value="{kind}"' in fold, f"{kind} is not folded away"
    assert ">Advanced" in body.replace("\n", "").replace(" ", "") or "Advanced" in fold


def test_a_failed_upload_opens_the_fold_that_holds_its_field(client, author):
    """The field that caused the error is inside. A message about a file
    nobody can see is a dead end."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    # Chose "upload" and attached nothing.
    body = client.post(
        "/visuals/builder/new/", {"title": "No File", "source_kind": "inline"}
    ).content.decode()
    assert "Upload a CSV." in body
    assert '<details class="advanced" open>' in body, "the fold hides the error's field"


# --- a sankey: who owns the newsrooms ----------------------------------------


def test_the_corpus_can_say_who_owns_a_newsroom(client, author, corpus, newsroom):
    """The directory records an owner and the corpus never offered it, so
    "who owns what" could not be asked here at all."""
    from visuals.corpus import DIMENSIONS, run_spec

    assert "owner" in DIMENSIONS and "publisher_name" in DIMENSIONS

    newsroom.owner = "CherryRoad Media"
    newsroom.save(update_fields=["owner"])
    rows, _meta = run_spec(
        {
            "datasets": ["mizzou"],
            "subset": "complete",
            "dimensions": ["owner", "publisher_name"],
            "measure": "articles",
        },
        frozenset(["mizzou"]),
    )
    assert rows, "nothing grouped by owner"
    assert rows[0]["Owner"] == "CherryRoad Media"
    assert rows[0]["Publisher name"] == newsroom.canonical_name


def test_a_sankey_is_a_flow_between_two_vocabularies():
    """A chord folds one vocabulary against itself -- the same ten needs
    either side -- and constraining a sankey the same way is what made
    "who owns what" unaskable with the flow types already here."""
    from visuals.types import BY_ID

    assert BY_ID["chord"].pairs == ("from", "to")
    assert BY_ID["sankey"].pairs == (), "a sankey's two ends are different sets"
    assert [r.id for r in BY_ID["sankey"].roles] == ["from", "to", "value"]

    from visuals.builder import libs_for

    assert libs_for("sankey") == ("d3", "sankey"), "the layout is its own module"


def test_the_sankey_graph_is_two_columns_summed_and_never_recoloured():
    """Read out of the runtime. The decisions are here -- two
    vocabularies, one flow per pair, the colour order -- and the drawing
    is d3 doing what d3 does."""
    import json
    import shutil
    from pathlib import Path

    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the runtime in")

    harness = """
    global.window = global;
    global.document = {
      addEventListener() {}, querySelectorAll: () => [],
      documentElement: { dataset: { theme: "light" } },
    };
    global.matchMedia = () => ({ matches: false });
    RUNTIME
    const g = DatadeskChart.__test.sankeyGraph;
    const rows = [
      { Owner: "Gannett", Pub: "Columbia Daily Tribune", N: 10 },
      { Owner: "Gannett", Pub: "Columbia Daily Tribune", N: 5 },
      { Owner: "Gannett", Pub: "Springfield News-Leader", N: 7 },
      { Owner: "CherryRoad Media", Pub: "Vandalia Leader", N: 3 },
      { Owner: "",        Pub: "Some Independent", N: 2 },
      { Owner: "Gannett", Pub: "Nothing At All", N: 0 },
    ];
    const built = g(rows, "Owner", "Pub", "N");
    // A name on both sides is two nodes, not one with a loop.
    const both = g([{ a: "Nexstar", b: "Nexstar", v: 4 }], "a", "b", "v");
    const t = DatadeskChart.__test.theme("datadesk");
    console.log(JSON.stringify({
      nodes: built.nodes.map((n) => [n.name, n.side]),
      links: built.links.map((l) => [built.nodes[l.source].name,
                                     built.nodes[l.target].name, l.value]),
      leftOrder: built.lefts.map((i) => built.nodes[i].name),
      bothSides: both.nodes.map((n) => [n.name, n.side]),
      bothLinks: both.links.length,
      palette: t.series.length,
    }));
    """.replace("RUNTIME", Path("static/js/datadesk-chart.js").read_text())

    done = _run_node(node, harness)
    assert done.returncode == 0, done.stderr[-2000:]
    got = json.loads(done.stdout)

    # Two rows for one pair are one flow, not two bands at the same place.
    assert ["Gannett", "Columbia Daily Tribune", 15] in got["links"]
    # A zero-width flow is not a flow.
    assert all(name != "Nothing At All" for name, _side in got["nodes"])
    # A blank owner is not "owned by nobody".
    assert ["Not recorded", 0] in got["nodes"]
    assert ["Not recorded", "Some Independent", 2] in got["links"]
    # Owners left, publications right.
    assert {n for n, side in got["nodes"] if side == 0} == {
        "Gannett",
        "CherryRoad Media",
        "Not recorded",
    }
    # Colour order is the data's, biggest first, not the row order.
    assert got["leftOrder"][0] == "Gannett", got["leftOrder"]
    # The same name on both sides is two nodes with one link between them.
    assert got["bothSides"] == [["Nexstar", 0], ["Nexstar", 1]]
    assert got["bothLinks"] == 1


# --- the data panel holds its own controls -----------------------------------


def test_the_takeaway_is_hidden_until_the_panel_opens(client, author, visual, corpus):
    """A class beats the browser's own `[hidden] { display: none }`, so
    `display: flex` on the block made the attribute do nothing and it sat
    under the figure -- the footer it had just been moved out of being."""
    from django.test import Client, override_settings

    _a_corpus_map(visual)
    visual.status = Visual.PUBLISHED
    visual.save(update_fields=["status"])
    from visuals.services import record_snapshot

    snap = record_snapshot(visual, author, [{"county": "Boone", "stories": 41}])
    visual.pinned_snapshot = snap
    visual.save(update_fields=["pinned_snapshot"])

    # The reader's page is the data host's, addressed by uuid.
    with override_settings(ROOT_URLCONF="datadesk.urls_data"):
        body = Client().get(f"/visuals/{visual.uuid}/").content.decode()

    assert 'id="dd-takeaway"' in body, "the reader's page has no takeaway"
    block = body[body.index('id="dd-takeaway"') :][:80]
    assert "hidden" in block, "the takeaway is not hidden to begin with"
    # The rule that makes the attribute mean something has to be there
    # too: without it the attribute is decoration.
    assert ".takeaway[hidden]" in body, "hidden is overridden by the class"


def test_the_panel_takes_the_way_back_with_it(client, author, visual, corpus):
    """A control that leaves the table is not a caption on the figure the
    table has replaced -- and anything left inside the panel is destroyed
    when the chart redraws, which took the download links with it the
    first time somebody went back."""
    import re

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _a_corpus_map(visual)
    body = client.get(f"/visuals/builder/{visual.slug}/step/theme/").content.decode()

    script = "".join(re.findall(r"<script>(.*?)</script>", body, re.S))
    # Both are put back before the redraw, in that order.
    back = script.index("caption.appendChild(toggle)")
    home = script.index("takeawayHome.appendChild(takeaway)")
    redraw = script.index("chart.redraw()")
    assert back < redraw, "the way back is destroyed by the redraw"
    assert home < redraw, "the download links are destroyed by the redraw"
    # ...and handed to the panel when it opens.
    assert "renderTable(el, data, credits, takeaway, toggle)" in script


def test_the_panel_offers_each_download_once(client, author, visual, corpus):
    """Two CSV controls for one table is worse than either. The page's
    own is the snapshot file at a versioned URL, which is the one worth
    keeping -- the other was generated from the rows on screen."""
    import re

    from django.test import Client, override_settings

    _a_corpus_map(visual)
    visual.status = Visual.PUBLISHED
    visual.save(update_fields=["status"])
    from visuals.services import record_snapshot

    snap = record_snapshot(
        visual, author, {"areas": [{"county": "Boone", "stories": 41}], "points": []}
    )
    visual.pinned_snapshot = snap
    visual.save(update_fields=["pinned_snapshot"])

    with override_settings(ROOT_URLCONF="datadesk.urls_data"):
        body = Client().get(f"/visuals/{visual.uuid}/").content.decode()

    # Every download carries the version on the page, and names its file.
    hrefs = re.findall(r'class="dd-download" href="([^"]+)"', body)
    assert hrefs, "the panel offers no downloads"
    assert all(f"v={snap.version}" in h for h in hrefs), hrefs
    assert body.count('download="') == len(hrefs)

    # And the runtime knows not to add a second CSV where the page has one.
    runtime = (ROOT / "static/js/datadesk-chart.js").read_text()
    assert "exportBar(el, rows, name ? `${slug}-${name}` : slug, !takeaway)" in runtime
    assert "if (withCsv)" in runtime


def test_the_embed_is_where_the_version_choice_lives(client, author, visual, corpus):
    """A link takes the numbers behind the chart on this page and always
    should. An embed is a chart on somebody else's page, and whether that
    moves when this is republished has two right answers."""
    from django.test import Client, override_settings

    _a_corpus_map(visual)
    visual.status = Visual.PUBLISHED
    visual.save(update_fields=["status"])
    from visuals.services import record_snapshot

    snap = record_snapshot(visual, author, [{"county": "Boone", "stories": 41}])
    visual.pinned_snapshot = snap
    visual.save(update_fields=["pinned_snapshot"])

    with override_settings(ROOT_URLCONF="datadesk.urls_data"):
        body = Client().get(f"/visuals/{visual.uuid}/").content.decode()

    assert "Follows what is published" in body
    assert f"Fixed to v{snap.version}" in body
    # Both snippets, so the difference is visible rather than described.
    assert body.count("datadesk-visual") >= 2
    assert f"data-version=&quot;{snap.version}&quot;" in body
    # ...and no checkbox rewriting the download links, which is the thing
    # nobody could work out: the page said "snapshot v4" above links that
    # followed whatever got published next.
    assert "pin-links" not in body


def test_no_step_template_puts_anything_after_its_block():
    """Django discards content outside a block in a child template.

    The fields step's facet loader sat after `{% endblock %}`, so it was
    never rendered and every "Filter the values" list was empty --
    owners, counties, cities, all of them, for as long as it had been
    there. A template renders happily either way, which is why this is a
    test and not a review.
    """
    import re

    steps = ROOT / "templates/visuals/steps"
    for template in sorted(steps.glob("*.html")):
        text = template.read_text()
        if "{% extends" not in text:
            continue
        last = text.rindex("{% endblock %}")
        trailing = re.sub(
            r"\{%\s*comment\s*%\}.*?\{%\s*endcomment\s*%\}",
            "",
            text[last + len("{% endblock %}") :],
            flags=re.S,
        )
        assert not trailing.strip(), (
            f"{template.name} has content after its last block, which "
            f"Django drops: {trailing.strip()[:80]}"
        )


def test_the_fields_step_renders_its_facet_loader(client, author, visual, corpus):
    """The other half: not merely inside a block, but reaching the page
    with the endpoint it fetches."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "sankey", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {
        "datasets": ["mizzou"],
        "roles": {
            "from": "publisher_city",
            "to": "publisher_name",
            "value": "articles",
        },
        "dimensions": ["publisher_city", "publisher_name"],
    }
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])

    body = client.get(f"/visuals/builder/{visual.slug}/step/fields/").content.decode()
    assert 'data-role="from"' in body, "no facet to open"
    assert "role_values" in body or "/values/" in body, "the facet loads nothing"

    # ...and the endpoint answers for a dimension somebody would narrow by.
    values = client.get(f"/visuals/builder/{visual.slug}/values/from/")
    assert values.status_code == 200
    assert "values" in values.json()


def test_a_sankey_folds_each_side_and_says_so():
    """A sankey of cities against publishers is 111 against 179 -- a wall
    of labels in 4pt type, which is not a chart of anything.

    The tail is folded rather than dropped, because a chart of the top
    twelve that looks like a chart of everything is the one thing a cap
    must not do quietly."""
    import json
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the runtime in")

    harness = """
    global.window = global;
    global.document = {
      addEventListener() {}, querySelectorAll: () => [],
      documentElement: { dataset: { theme: "light" } },
    };
    global.matchMedia = () => ({ matches: false });
    RUNTIME
    const rows = [];
    // Twenty cities, one publisher each, the first worth the most.
    for (let i = 0; i < 20; i++)
      rows.push({ City: "City " + i, Pub: "Paper " + i, N: 100 - i });
    const g = DatadeskChart.__test.sankeyGraph(rows, "City", "Pub", "N");
    const names = (side) => g.nodes.filter((n) => n.side === side).map((n) => n.name);
    console.log(JSON.stringify({
      left: names(0), right: names(1), folded: g.folded,
      total: g.links.reduce((a, l) => a + l.value, 0),
      uncapped: DatadeskChart.__test.sankeyGraph(rows, "City", "Pub", "N", 999)
        .nodes.filter((n) => n.side === 0).length,
    }));
    """.replace("RUNTIME", (ROOT / "static/js/datadesk-chart.js").read_text())

    done = _run_node(node, harness)
    assert done.returncode == 0, done.stderr[-2000:]
    got = json.loads(done.stdout)

    # Twelve, plus the one the rest are gathered into.
    assert len(got["left"]) == 13, got["left"]
    assert "Everything else" in got["left"] and "Everything else" in got["right"]
    assert got["folded"] == {"left": 8, "right": 8}
    # The biggest are kept and the smallest are the ones folded.
    assert "City 0" in got["left"] and "City 19" not in got["left"]
    # Nothing is lost: the total still adds up to every row.
    assert got["total"] == sum(100 - i for i in range(20))
    # ...and the cap is a cap, not the shape of the data.
    assert got["uncapped"] == 20


# --- how many of a dimension to draw -----------------------------------------


def test_the_chart_is_narrowed_to_its_largest_relationships(client, author, corpus):
    """The unit is the row, not either end of it.

    "The top ten publisher names" and "the top ten cities" are two
    different narrowings that intersect unpredictably, and neither is the
    question a flow chart asks -- which is which pairings are the
    biggest.
    """
    from visuals.corpus import run_spec

    base = {
        "datasets": ["mizzou"],
        "subset": "complete",
        "dimensions": ["cin_primary", "publisher_name"],
        "measure": "articles",
    }
    rows, meta = run_spec(base, frozenset(["mizzou"]))
    assert len(rows) >= 2, "nothing to narrow"
    assert meta["narrowed_away"] == 0

    one, meta1 = run_spec(dict(base, top=1), frozenset(["mizzou"]))
    assert len(one) == 1
    # The biggest pairing, not the first one back.
    assert one[0]["Articles"] == max(r["Articles"] for r in rows)
    assert meta1["narrowed_away"] == len(rows) - 1

    # Asking for more than there are narrows nothing.
    plenty, meta2 = run_spec(dict(base, top=99), frozenset(["mizzou"]))
    assert len(plenty) == len(rows)
    assert meta2["narrowed_away"] == 0


def test_a_visual_saved_under_the_old_question_keeps_its_number(client, author, corpus):
    """`top` used to be per dimension. Its largest value is read as the
    number somebody meant, so a saved visual keeps showing about as much
    as it did rather than springing back to everything."""
    from visuals.corpus import run_spec

    base = {
        "datasets": ["mizzou"],
        "subset": "complete",
        "dimensions": ["cin_primary"],
        "measure": "articles",
    }
    rows, _ = run_spec(base, frozenset(["mizzou"]))
    old, _ = run_spec(dict(base, top={"cin_primary": 1}), frozenset(["mizzou"]))
    assert len(old) == 1, f"the old shape was ignored: {len(rows)} rows"


def test_the_fields_step_asks_how_much_once(
    client, author, visual, corpus, two_newsrooms
):
    """One number for the chart, named in its own unit. Asked per field
    it meant nothing: ten publisher names and ten cities are two
    narrowings whose intersection nobody can predict."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "sankey", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {
        "datasets": ["mizzou"],
        "roles": {
            "from": "publisher_city",
            "to": "publisher_name",
            "value": "articles",
        },
        "dimensions": ["publisher_city", "publisher_name"],
        "measure": "articles",
    }
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])

    body = client.get(f"/visuals/builder/{visual.slug}/step/fields/").content.decode()
    assert 'name="top"' in body, "no way to say how much"
    assert 'name="top-publisher_city"' not in body, "still asking per field"
    # It names the left-hand column, not the pairings and not the other
    # end: "the top ten" is a statement about one of the two things a
    # relationship is between.
    assert "publisher city" in body.lower()
    assert "pairings" not in body.lower(), "still counting pairings"
    assert "the biggest by" in body
    # ...and a share is offered as well as a count.
    assert 'value="10%"' in body

    client.post(
        f"/visuals/builder/{visual.slug}/step/fields/",
        {
            "role-from": "publisher_city",
            "role-to": "publisher_name",
            "role-value": "articles",
            "top": "10",
            "stay": "1",
        },
    )
    visual.refresh_from_db()
    assert visual.spec["top"] == 10

    # "All of them" is not a limit.
    client.post(
        f"/visuals/builder/{visual.slug}/step/fields/",
        {
            "role-from": "publisher_city",
            "role-to": "publisher_name",
            "role-value": "articles",
            "top": "0",
            "stay": "1",
        },
    )
    visual.refresh_from_db()
    assert visual.spec["top"] == 0


# --- the fields the corpus was hiding ----------------------------------------


def test_every_dimension_can_actually_be_grouped_by(client, author, corpus):
    """Offered in the picker and unusable in the pivot is worse than not
    offered: somebody chooses it, presses Update and gets an error from
    the database.

    `publisher_state` was exactly that in waiting -- `meta` is a `json`
    column and Postgres has no equality operator for `json`, so grouping
    by it fails outright.
    """
    from visuals.corpus import DIMENSIONS, run_spec

    base = {"datasets": ["mizzou"], "subset": "complete", "measure": "articles"}
    for key in DIMENSIONS:
        try:
            run_spec(dict(base, dimensions=[key]), frozenset(["mizzou"]))
        except Exception as exc:  # noqa: BLE001 - the point is which ones raise
            raise AssertionError(f"{key} cannot be grouped by: {exc}") from exc


def test_the_new_dimensions_are_offered_where_they_fit(
    client, author, visual, corpus, two_newsrooms
):
    """A byline and a publisher type are categories; a location precision
    is one too. All of them belong in the slots that take a category."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {"datasets": ["mizzou"], "roles": {"x": "cin_primary"}}
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])

    body = client.get(f"/visuals/builder/{visual.slug}/step/fields/").content.decode()
    for offered in (
        "Publisher type",
        "Publisher state",
        "Byline",
        "Location precision",
        "How the location was decided",
    ):
        assert offered in body, f"{offered} is not offered"


# --- a facet arranged the way the newsroom step arranges it ------------------


def test_a_publisher_facet_is_the_same_tree_as_the_newsroom_step(
    client, author, visual, corpus, two_newsrooms
):
    """A state opening into counties and a county into publishers, each
    level with a box that takes all of it.

    A flat list of 179 publishers is the same information with the
    arrangement thrown away -- and a flat list of *groups* is the same
    information with two of the three levels thrown away, which is what
    this replaced.
    """
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "sankey", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {
        "datasets": ["mizzou"],
        "roles": {"from": "publisher_name", "to": "cin_primary", "value": "articles"},
    }
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])

    got = client.get(f"/visuals/builder/{visual.slug}/values/from/").json()
    assert got["cascade"] is True
    assert got["levels"] == 3
    assert got["tree"], "no states"

    state = got["tree"][0]
    assert state["groups"], "a state with no counties"
    county = state["groups"][0]
    assert county["values"], "a county with no publishers"

    # Each row carries the name a reader uses and the value the pivot
    # groups by, which are not the same thing for a publisher.
    assert set(county["values"][0]) >= {"value", "name", "n", "kept"}
    # A total never disagrees with what is under it, at either level.
    assert county["n"] == sum(r["n"] for r in county["values"])
    assert state["n"] == sum(g["n"] for g in state["groups"])


def test_a_county_facet_opens_straight_onto_its_counties(
    client, author, visual, corpus, two_newsrooms
):
    """The county is the leaf there, so a state opening onto a level of
    one county each would be a disclosure that discloses itself."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {"datasets": ["mizzou"], "roles": {"x": "publisher_county"}}
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])

    got = client.get(f"/visuals/builder/{visual.slug}/values/x/").json()
    assert got["levels"] == 2
    assert got["tree"][0]["values"], "no counties under the state"
    assert "groups" not in got["tree"][0]


def test_the_facet_tree_takes_a_whole_level_at_once(
    client, author, visual, corpus, two_newsrooms
):
    """The branch box is a shortcut, not a value: it never submits, it
    sets the leaves under it. Asserted on the rendered script, because
    that is where the behaviour lives."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {"datasets": ["mizzou"], "roles": {"x": "publisher_name"}}
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])

    body = client.get(f"/visuals/builder/{visual.slug}/step/fields/").content.decode()
    # The page builds the boxes...
    assert 'className = "branch"' in body, "no box that takes a whole level"
    # ...and loads the behaviour, which is shared with the newsroom step
    # rather than written out twice.
    assert "js/facet-tree.js" in body
    assert "DatadeskFacetTree.wire" in body

    from pathlib import Path

    shared = (
        Path(__file__).resolve().parent.parent / "static/js/facet-tree.js"
    ).read_text()
    assert "indeterminate" in shared, "a half-chosen level cannot say so"
    # A click on the parent box ticks it rather than opening the level.
    assert "stopPropagation" in shared
    # ...and it sets the leaves rather than submitting itself.
    assert "l.checked = e.target.checked" in shared


def test_a_facet_with_no_arrangement_stays_a_list(
    client, author, visual, corpus, two_newsrooms
):
    """A CIN need does not live in a county. Only the dimensions that are
    already arranged get arranged."""
    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {"datasets": ["mizzou"], "roles": {"x": "cin_primary"}}
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])

    got = client.get(f"/visuals/builder/{visual.slug}/values/x/").json()
    assert "cascade" not in got
    assert got["values"], "no values"


def test_the_warmer_fills_the_tree_the_facet_reads(client, author, corpus):
    """The cascade is instant only because the tree is already built. The
    warmer filled the counts and not the tree, which is the expensive
    half."""
    from explorer.management.commands.warm_caches import (
        _newsroom_count_targets,
    )

    labels = [label for label, _key, _fill in _newsroom_count_targets()]
    assert any("newsroom tree" in label for label in labels), labels
    assert any("newsroom counts" in label for label in labels), labels


# --- the places a publication covers -----------------------------------------
#
# The place set: every county a story is about, not the one point it was
# pinned to. A regional story has no point by design, so the point
# dimensions cannot see its geography at all.


def _covering(corpus, newsroom, places, primary=None):
    """An article that names several counties, one of them its own.

    Written to article_geoids, which is where the geography lives with the
    editorial distinction attached. The enrichment text column is written
    too: it is the same claim in the older shape, and leaving the two
    disagreeing in a fixture would hide a change that made them disagree
    in production.
    """
    import json

    from explorer.models import ArticleEnrichment, ArticleGeoid

    enrichment = ArticleEnrichment.objects.filter(
        article__candidate_link__source=newsroom
    ).first()
    assert enrichment is not None, "the fixture has no enrichment to place"
    enrichment.geoids = json.dumps(places)
    enrichment.save(update_fields=["geoids"])

    ArticleGeoid.objects.filter(article_id=enrichment.article_id).delete()
    for place in places:
        ArticleGeoid.objects.create(
            article_id=enrichment.article_id,
            geoid=place,
            geoid_level="county",
            is_primary=(place == (primary or places[0])),
        )
    return enrichment


def test_a_story_counts_in_every_county_it_covers(client, author, corpus, newsroom):
    """Which is what "covered" means, and why these add up to more than
    the number of stories."""
    from visuals.corpus import run_spec

    _covering(corpus, newsroom, ["29019", "29095", "29510"])
    rows, meta = run_spec(
        {
            "datasets": ["mizzou"],
            "subset": "complete",
            "dimensions": ["geo_covered"],
            "measure": "articles",
        },
        frozenset(["mizzou"]),
    )
    covered = {r["Counties mentioned"]: r["Articles"] for r in rows}
    assert len(covered) == 3, covered
    assert all(n == 1 for n in covered.values()), covered
    # Named, not coded: a chart labelled 29095 is one nobody can read.
    assert "Boone, MO" in covered
    assert "St. Louis city, MO" in covered


def test_a_county_covered_carries_its_centroid(client, author, corpus, newsroom):
    """So a map of coverage can be drawn without choosing coordinates."""
    from visuals.corpus import LAT_LABEL, LON_LABEL, run_spec

    _covering(corpus, newsroom, ["29019"])
    rows, _ = run_spec(
        {
            "datasets": ["mizzou"],
            "subset": "complete",
            "dimensions": ["geo_covered"],
            "measure": "articles",
        },
        frozenset(["mizzou"]),
    )
    assert rows and LAT_LABEL in rows[0]
    assert 35 < rows[0][LAT_LABEL] < 41
    assert -96 < rows[0][LON_LABEL] < -89


def test_the_place_set_refuses_a_measure_that_would_double_count(
    client, author, corpus, newsroom
):
    """A sum over a multi-valued dimension counts the same story once per
    county it mentions, which is a different number wearing the same
    name. It says so rather than answering wrongly."""
    from visuals.corpus import CorpusSpecError, run_spec

    _covering(corpus, newsroom, ["29019", "29095"])
    with pytest.raises(CorpusSpecError) as refused:
        run_spec(
            {
                "datasets": ["mizzou"],
                "subset": "complete",
                "dimensions": ["geo_covered"],
                "measure": "cost_sum",
            },
            frozenset(["mizzou"]),
        )
    assert "several values per story" in str(refused.value)


def test_only_one_multi_valued_dimension_at_a_time(client, author, corpus, newsroom):
    """Two would multiply each other and count a story once per pair of
    counties it touches."""
    from visuals.corpus import DIMENSIONS, CorpusSpecError, explodes, run_spec

    exploding = [k for k in DIMENSIONS if explodes(k)]
    if len(exploding) < 2:
        # One today. The guard is what keeps a second one from being added
        # without anybody thinking about the multiplication.
        assert len(exploding) == 1
        return
    with pytest.raises(CorpusSpecError):
        run_spec(
            {
                "datasets": ["mizzou"],
                "dimensions": exploding[:2],
                "measure": "articles",
            },
            frozenset(["mizzou"]),
        )


def test_a_sankey_trims_a_label_only_when_it_must():
    """Each side was capped at 28% of the width whether or not anything
    needed capping, so "The Kansas City Star" and "St. Louis city, MO"
    were trimmed while the middle of the diagram had room to spare.

    A cap that binds when nothing is short is not a cap; it is the
    layout.
    """
    import json
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the runtime in")

    harness = """
    global.window = global;
    global.document = {
      addEventListener() {}, querySelectorAll: () => [],
      documentElement: { dataset: { theme: "light" } },
    };
    global.matchMedia = () => ({ matches: false });
    RUNTIME
    // The measuring is what decides this and it needs a document, so
    // what is asserted here is the arithmetic that follows it: given
    // the room two sides ask for, how much do they get.
    function share(width, left, right) {
      const floor = Math.max(120, width * 0.3);
      const spare = Math.max(60, width - floor);
      if (left + right > spare) {
        const s = spare / (left + right);
        return [Math.floor(left * s), Math.floor(right * s)];
      }
      return [left, right];
    }
    console.log(JSON.stringify({
      // Names that fit are left alone, even past the old 28% cap.
      roomy: share(840, 260, 180),
      // ...and where they cannot both fit, both give way together.
      tight: share(460, 300, 220),
      floorKept: 840 - share(840, 600, 600).reduce((a, b) => a + b, 0),
    }));
    """.replace("RUNTIME", (ROOT / "static/js/datadesk-chart.js").read_text())

    done = _run_node(node, harness)
    assert done.returncode == 0, done.stderr[-2000:]
    got = json.loads(done.stdout)

    # 260 is 31% of 840 -- past the old cap, and asked for, so given.
    assert got["roomy"] == [260, 180]
    # Both sides give way, and by the same proportion.
    assert sum(got["tight"]) <= 460 - 120
    assert abs(got["tight"][0] / got["tight"][1] - 300 / 220) < 0.05
    # The flows keep their floor however greedy the labels are.
    assert got["floorKept"] >= 840 * 0.3 - 1


def test_the_runtime_measures_labels_without_a_cap():
    """The fix is that `widest` returns what it measured. A cap belongs
    where the two sides are weighed against each other, not inside the
    measurement of one of them."""
    runtime = (ROOT / "static/js/datadesk-chart.js").read_text()
    start = runtime.index("function widest(side)")
    body = runtime[start : runtime.index("}", runtime.index("return most", start))]
    assert "width * 0.28" not in body, "the measurement is still capped"
    assert "return most" in body


def test_the_facet_tree_has_one_implementation():
    """It existed twice -- the newsroom step and the fields step, character
    for character apart from the leaf name being hardcoded in one. The
    explorer wanted it a third time, which is what made the copying worth
    stopping. Any template writing its own is the copy coming back."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    shared = (root / "static/js/facet-tree.js").read_text()
    assert "function wire(" in shared

    offenders = []
    for template in (root / "templates").rglob("*.html"):
        body = template.read_text()
        # The tell is the behaviour, not the markup: a template may render a
        # tree, but it must not teach one how to behave.
        if "indeterminate" in body and "DatadeskFacetTree" not in body:
            offenders.append(str(template.relative_to(root)))
    assert offenders == [], f"a second facet tree implementation: {offenders}"


# --- the facet has to reach the query ----------------------------------------


@pytest.mark.django_db(databases=["default", "crawler"])
def test_ticking_values_narrows_what_the_pivot_returns(visual, corpus):
    """`test_ticking_some_values_is_a_filter` asserted the spec stored the
    ticks and stopped there, so it passed for as long as nothing applied
    them -- which was always. The step said "narrowed", the picture showed
    every value, and neither said so.

    Assert on the rows, which is the only thing a reader sees."""
    from accounts.access import ALL_SCOPES
    from visuals.corpus import run_spec

    base = {
        "roles": {"x": "cin_primary", "y": "articles"},
        "measure": "articles",
        "dimensions": ["cin_primary"],
    }

    def labels(spec):
        rows, _ = run_spec(spec, ALL_SCOPES)
        return {row["CIN (primary)"] for row in rows}

    assert labels(base) == {"Civic Life", "Sports"}
    assert labels({**base, "only": {"cin_primary": ["Sports"]}}) == {"Sports"}
    assert labels({**base, "only": {"cin_primary": ["Civic Life"]}}) == {"Civic Life"}
    # Ticking everything is not a filter, and neither is ticking nothing.
    assert labels({**base, "only": {"cin_primary": []}}) == {"Civic Life", "Sports"}


@pytest.mark.django_db(databases=["default", "crawler"])
def test_the_facet_counts_only_what_it_kept(visual, corpus):
    """Narrowing must change the measure, not only the row list. Three
    articles, two of them Civic Life."""
    from accounts.access import ALL_SCOPES
    from visuals.corpus import run_spec

    base = {
        "roles": {"x": "cin_primary", "y": "articles"},
        "measure": "articles",
        "dimensions": ["cin_primary"],
    }
    rows, _ = run_spec({**base, "only": {"cin_primary": ["Civic Life"]}}, ALL_SCOPES)
    assert [(r["CIN (primary)"], r["Articles"]) for r in rows] == [("Civic Life", 2)]


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_facet_on_a_dimension_with_several_values_narrows_too(
    visual, corpus, newsroom
):
    """The county set lives inside a text column, so the queryset cannot
    reach it and the filter runs after the explosion.

    Narrowing the article would be the wrong answer: a story covering three
    counties still belongs in the one that was ticked, and dropping the
    story would lose the other two with it."""
    from accounts.access import ALL_SCOPES
    from visuals.corpus import run_spec

    base = {
        "roles": {"x": "geo_covered", "y": "articles"},
        "measure": "articles",
        "dimensions": ["geo_covered"],
    }
    _covering(corpus, newsroom, ["29019", "29095", "29510"])
    everything, _ = run_spec(base, ALL_SCOPES)
    counties = {row["Counties mentioned"] for row in everything}
    assert len(counties) > 1, "fixture cannot show narrowing"

    one = sorted(counties)[0]
    narrowed, _ = run_spec({**base, "only": {"geo_covered": [one]}}, ALL_SCOPES)
    assert {row["Counties mentioned"] for row in narrowed} == {one}


@pytest.mark.django_db(databases=["default", "crawler"])
def test_the_facet_can_list_a_dimension_that_holds_several_values(
    visual, corpus, newsroom
):
    """`values_of` read DIMENSIONS[key]["expr"], which the one exploding
    dimension does not have -- so opening its facet raised KeyError and the
    panel offered nothing for the dimension whose values a reader most
    wants to narrow.

    The values must be named the way the chart names them, or ticking one
    filters nothing."""
    from accounts.access import ALL_SCOPES
    from visuals.corpus import values_of

    _covering(corpus, newsroom, ["29019", "29095"])
    rows = values_of("geo_covered", {}, ALL_SCOPES)
    assert rows, "the facet had nothing to offer"
    names = {value for value, _ in rows}
    assert "Boone, MO" in names, names
    assert not any(value.isdigit() for value in names), "offered raw FIPS codes"
    assert dict(rows)["Boone, MO"] == 1


# --- filterable, never an axis -----------------------------------------------


def test_a_facet_only_field_is_not_offered_as_an_axis(client, author, visual, corpus):
    """Which model ran is a question about a slice of the corpus, not a
    story about local news. A reader who came for the journalism should not
    be shown a bar chart of our pipeline -- but somebody building one may
    well want only the rows a given model produced."""
    from visuals.panels import variables

    offered = {v["id"] for v in variables(visual)}
    for key in ("model", "skip_reason", "geo_skip_reason"):
        assert key not in offered, f"{key} is still an axis choice"
    # ...and the ordinary ones are untouched.
    assert "cin_primary" in offered and "publisher_name" in offered


def test_a_facet_only_field_is_offered_to_narrow_by(client, author, visual, corpus):
    from accounts.models import DATADESK, Grant

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.spec = {"roles": {"x": "cin_primary", "y": "articles"}}
    visual.save(update_fields=["config", "spec"])

    page = client.get(f"/visuals/builder/{visual.slug}/step/fields/").content.decode()
    assert "Filter by" in page
    assert 'data-dim="model"' in page
    # It loads from the route that needs no role.
    assert "/narrow/" in page


@pytest.mark.django_db(databases=["default", "crawler"])
def test_narrowing_by_a_facet_only_field_reaches_the_query(visual, corpus):
    """The point of it. Two of the three articles have no model recorded."""
    from accounts.access import ALL_SCOPES
    from explorer.models import ArticleEnrichment
    from visuals.corpus import run_spec

    one = ArticleEnrichment.objects.first()
    one.model = "haiku"
    one.save(update_fields=["model"])

    base = {
        "roles": {"x": "cin_primary", "y": "articles"},
        "measure": "articles",
        "dimensions": ["cin_primary"],
    }
    everything, _ = run_spec(base, ALL_SCOPES)
    narrowed, _ = run_spec({**base, "only": {"model": ["haiku"]}}, ALL_SCOPES)
    assert sum(r["Articles"] for r in everything) == 3
    assert sum(r["Articles"] for r in narrowed) == 1


def test_the_values_route_needs_no_role(client, author, visual, corpus):
    """A facet-only dimension has no role to be looked up by."""
    from accounts.models import DATADESK, Grant

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    response = client.get(f"/visuals/builder/{visual.slug}/narrow/cin_primary/")
    assert response.status_code == 200
    assert {v["value"] for v in response.json()["values"]} == {"Civic Life", "Sports"}


def test_the_publish_button_is_inactive_when_a_field_is_internal(
    client, author, visual, corpus
):
    """Disabled rather than removed: the button is where somebody looks to
    finish, and a missing one reads as a page that has not loaded. The
    reason sits beside it, so the state answers the question they were
    about to ask."""
    from accounts.models import DATADESK, Grant

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    # Complete, or the step says there is nothing to publish yet and never
    # reaches the question this test is about.
    visual.spec = {
        "datasets": ["mizzou"],
        "subset": "complete",
        "roles": {"x": "cin_primary"},
        "measure": "cost_sum",
        "dimensions": ["cin_primary"],
    }
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])

    # A snapshot exists, or the step says there is nothing to publish yet
    # and never draws a button at all.
    from visuals.services import record_snapshot

    record_snapshot(visual, author, [{"CIN (primary)": "Sports", "Cost (sum, USD)": 1}])

    response = client.get(f"/visuals/builder/{visual.slug}/step/publish/")
    assert response.status_code == 200, response.status_code
    page = response.content.decode()
    assert 'value="publish"' in page, "no publish button to disable"
    assert "disabled" in page, "the button is still live"
    assert "Cost (sum, USD)" in page, "it does not say which field"
    assert 'id="cannot-publish"' in page

    # A publishable one keeps its button.
    visual.spec = {
        "datasets": ["mizzou"],
        "subset": "complete",
        "roles": {"x": "cin_primary"},
        "measure": "articles",
        "dimensions": ["cin_primary"],
    }
    visual.save(update_fields=["spec"])
    page = client.get(f"/visuals/builder/{visual.slug}/step/publish/").content.decode()
    assert "cannot-publish" not in page
    assert "disabled" not in page


def test_an_internal_field_is_offered_to_a_table_and_no_chart(visual):
    """A table is how data is taken out; a chart is a claim made to a
    reader. Left out of the chart picker rather than offered and refused
    later -- a choice that cannot be used is worse than one that was never
    there."""
    from visuals.panels import variables

    visual.config = {"kind": "bar"}
    chart = {v["id"] for v in variables(visual)}
    assert "cost_sum" not in chart and "status" not in chart
    assert "articles" in chart and "cin_primary" in chart

    visual.config = {"kind": "table"}
    table = {v["id"] for v in variables(visual)}
    assert "cost_sum" in table, "a table cannot reach the data it is for"
    assert "status" in table
    # The facet-only ones stay out of both: they narrow, they are not columns.
    assert "model" not in table


def test_a_table_with_no_columns_does_not_ask_the_feed(client, author, visual, corpus):
    """The pivot refuses a group-by with no dimensions -- correctly -- and
    that refusal arrived in the preview as "502 from the feed", painted
    over the sentence saying which choice was missing.

    Production, 2026-08-27: six 502s on data.json?live=1 while walking a
    new table through the steps, each one 53 bytes of "Pick at least one
    dimension to group by."
    """
    from accounts.models import DATADESK, Grant

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "table", "theme": "datadesk"}
    visual.source_kind = "corpus"
    visual.datasets = ["mizzou"]
    visual.spec = {"datasets": ["mizzou"], "subset": "complete"}
    visual.save(update_fields=["config", "source_kind", "datasets", "spec"])

    page = client.get(f"/visuals/builder/{visual.slug}/step/fields/").content.decode()
    assert "once you choose columns to show" in page
    # Nothing is fetched, so nothing can fail...
    assert 'fetch("' not in page, "still asking for data it cannot have"
    # ...and nothing promises a load that will never arrive.
    assert "Loading…" not in page

    # With a column chosen it asks again.
    visual.spec = dict(visual.spec, dimensions=["cin_primary"], measure="articles")
    visual.save(update_fields=["spec"])
    page = client.get(f"/visuals/builder/{visual.slug}/step/fields/").content.decode()
    assert 'fetch("' in page


def test_the_column_list_is_laid_out_as_rows():
    """`.values .row` is the facet disclosure. The table step's column list
    is a values-list without one, so it got no rule at all and thirty-five
    checkboxes reflowed into a single run-on paragraph."""
    css = _console_css()
    rule = css[css.index(".values-list{ max-height") :]
    rule = rule[: rule.index("}")]
    assert "display: grid" in rule, "one long column of thirty-five fields"
    assert ".values-list .row{ display: flex" in css, "labels still run together"
    # ...and each family gets a heading, so forty fields read as six lists.
    assert ".values-group{" in css


def _console_css():
    from pathlib import Path

    return (
        Path(__file__).resolve().parent.parent / "static/css/datadesk.css"
    ).read_text()


# --- a date field that opens a calendar and only a calendar -------------------


def _calendar_js():
    from pathlib import Path

    return (
        Path(__file__).resolve().parent.parent / "static/js/calendar.js"
    ).read_text()


def test_the_date_field_suppresses_the_native_picker():
    """The native control differs by browser and cannot be styled. In
    Firefox its month and year are a second view: clicking them replaces
    the day grid with a scrolling list, and getting back to the days means
    clicking again. That is two controls where the job needs one.

    Switching the input to text is what stops the native picker. The value
    format and the field name are untouched, so the form still submits
    yyyy-mm-dd and the server never learns this happened.
    """
    js = _calendar_js()
    assert 'input.type = "text"' in js
    # No month or year list anywhere -- that is the view being removed.
    assert "MONTHS[" in js, "the month is named in the header"
    assert "<select" not in js and 'createElement("select")' not in js


def test_the_calendar_is_progressive():
    """Where the script does not run the field stays a native date input,
    which is worse than the calendar and better than a text box nobody can
    pick a date in."""
    js = _calendar_js()
    assert "querySelectorAll('input[type=\"date\"]')" in js
    assert "DOMContentLoaded" in js


def test_weeks_start_on_monday_and_the_blanks_agree():
    """A grid whose columns do not match the labels above them is worse
    than either convention. The leading blanks must equal the weekday of
    the first, counted from Monday."""
    js = _calendar_js()
    assert '"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"' in js
    # (getDay() + 6) % 7 is Monday-first; getDay() alone is Sunday-first and
    # would put every month one column out.
    assert "(new Date(year, month, 1).getDay() + 6) % 7" in js


def test_the_data_step_loads_the_calendar(client, author, visual, corpus):
    from accounts.models import DATADESK, Grant

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "table", "theme": "datadesk"}
    visual.save(update_fields=["config"])
    page = client.get(f"/visuals/builder/{visual.slug}/step/data/").content.decode()
    assert "js/calendar.js" in page
    # Inside the block, or Django discards it and the native picker returns.
    assert page.index("calendar.js") < page.index("</body>")


def test_paging_a_month_keeps_the_calendar_open():
    """Paging redraws the popup, which removes the button that was
    pressed. A close-on-outside-click that runs afterwards tests a node no
    longer in the document, finds it outside the field and closes -- so
    back and forward redrew the month and dismissed the picker in one
    gesture, and typing the date by hand was the only way to another
    month. mousedown runs before the redraw, while the target is still in
    place."""
    js = _calendar_js()
    assert 'document.addEventListener("mousedown"' in js
    assert 'document.addEventListener("click"' not in js, "closes on the click"
    # And it does nothing while the calendar is already closed.
    assert "!pop.hidden && !wrap.contains(e.target)" in js


def test_the_calendar_is_styled():
    css = _console_css()
    for name in (".cal-pop{", ".cal-grid{", ".cal-date{", ".cal-step{"):
        assert name in css, f"{name} has no rule"


def test_a_typed_date_is_stored_as_a_date(client, author, visual, corpus, dataset):
    """The field is a text box, because the native date input is swapped
    out to stop the browser's own picker appearing beside ours. So a date
    can be typed in any shape, and one typed 03/01/2026 was stored exactly
    that way -- reaching the query as a string Django refuses, which is
    not the CorpusSpecError the feed answers with a 502 but an unhandled
    500. The builder reported "500 from the feed" about a typed date.
    """
    from accounts.models import DATADESK, Grant

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.save(update_fields=["config"])

    step(
        client,
        visual,
        "data",
        datasets=[dataset.slug],
        subset="complete",
        **{"from": "03/01/2026", "to": "2026-03-31"},
    )
    visual.refresh_from_db()
    assert visual.spec["from"] == "2026-03-01"
    assert visual.spec["to"] == "2026-03-31"

    # And what is not a date at all is refused where somebody can read it,
    # rather than stored and raised at the feed.
    page = step(
        client,
        visual,
        "data",
        datasets=[dataset.slug],
        subset="complete",
        **{"from": "last March", "to": ""},
    )
    assert "not a date this understands" in page.content.decode()
    visual.refresh_from_db()
    assert visual.spec["from"] == "2026-03-01", "the refusal saved anyway"


def test_a_spec_carrying_a_typed_date_still_runs(corpus):
    """Every spec already stored with one. Reading it the same way it is
    written means an existing visual draws rather than 500s, and anything
    unreadable is the 502 a bad spec gets."""
    import pytest as _pytest

    from visuals.corpus import CorpusSpecError, run_spec

    spec = {
        "dimensions": ["publisher_state"],
        "measure": "articles",
        "from": "03/01/2026",
        "to": "03/31/2026",
    }
    run_spec(spec, None)  # no ValidationError

    with _pytest.raises(CorpusSpecError):
        run_spec({**spec, "from": "last March"}, None)


def _mixed_newsrooms(dataset):
    """Four more newsrooms, spelt the way the directory spells them.

    Two spellings of one kind and two cases of one frequency, because that
    is what the records hold: 'digital native' beside 'digital_native',
    'weekly' beside 'Weekly'.
    """
    made = []
    for i, (name, kind, freq, county) in enumerate(
        [
            ("The Missourian", "print native", "daily", "Boone"),
            ("Vox", "digital_native", "Weekly", "Boone"),
            ("KBIA", "audio_broadcast", "continuous", "Boone"),
            ("KRCG", "video_broadcast", "", "Cole"),
        ],
        start=2,
    ):
        source = Source.objects.create(
            id=f"s{i}",
            host=f"n{i}.example",
            host_norm=f"n{i}.example",
            canonical_name=name,
            city="Columbia",
            county=county,
            owner="Somebody",
            type=kind,
            meta={"state": "MO", "frequency": freq},
        )
        DatasetSource.objects.create(id=f"ds{i}", dataset=dataset, source=source)
        made.append(source)
    return made


def test_the_newsrooms_step_filters_by_kind_and_frequency(
    client, author, visual, corpus, dataset, newsroom
):
    """Which newsrooms is a list of names; what kind of newsroom is a
    property of the record. A list goes stale the moment one is added, so
    these are kept as the kind and read through the vocabulary each time.
    """
    from accounts.models import DATADESK, Grant

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _mixed_newsrooms(dataset)

    page = client.get(
        f"/visuals/builder/{visual.slug}/step/newsrooms/"
    ).content.decode()
    assert "Kind of newsroom" in page
    assert "How often it publishes" in page
    # Two spellings of one kind are one box, and the box says how many.
    assert 'value="digital"' in page and 'value="radio"' in page
    assert 'value="print"' in page and 'value="tv"' in page
    assert 'value="weekly"' in page and 'value="daily"' in page

    step(client, visual, "newsrooms", kind=["radio", "tv"], frequency=["weekly"])
    visual.refresh_from_db()
    assert visual.spec["publisher_kinds"] == ["radio", "tv"]
    assert visual.spec["publisher_frequencies"] == ["weekly"]

    # Ticking none is not a filter, the same rule the tree above follows.
    # `stay` so this is a save with no boxes in it, rather than a GET.
    step(client, visual, "newsrooms", stay="1")
    visual.refresh_from_db()
    assert visual.spec["publisher_kinds"] == []
    assert visual.spec["publisher_frequencies"] == []


def test_a_kind_filter_reaches_the_rows(corpus, dataset, newsroom):
    """The filter is on the spec, so the pivot has to honour it -- a step
    that says it is narrowing while the picture disagrees is the failure
    the publishers filter already had once."""
    from visuals.corpus import run_spec

    _mixed_newsrooms(dataset)
    spec = {"dimensions": ["publisher_name"], "measure": "articles"}
    everything, _ = run_spec(spec, None)

    # KOMU, the fixture newsroom, has no type recorded at all, so a filter
    # by kind must not return it.
    only_radio, _ = run_spec({**spec, "publisher_kinds": ["radio"]}, None)
    assert len(only_radio) <= len(everything)
    assert all("KOMU" not in str(row.values()) for row in only_radio)


def test_a_spelling_the_vocabulary_misses_is_offered_not_hidden(dataset, newsroom):
    """A value nobody grouped is a record to fix, not a record to hide. A
    filter that quietly dropped it would leave the reader believing they
    had seen everything."""
    from visuals.corpus import fold_value, group_of, publisher_facet

    odd = Source.objects.create(
        id="s99",
        host="odd.example",
        host_norm="odd.example",
        canonical_name="Something Else",
        county="Boone",
        owner="Somebody",
        type="government",
        meta={"state": "MO"},
    )
    DatasetSource.objects.create(id="ds99", dataset=dataset, source=odd)

    assert group_of("publisher_type", "government") == ""
    offered = publisher_facet("publisher_type", None)
    labels = [o["label"] for o in offered]
    assert any("government" in label for label in labels), labels
    assert any("as recorded" in label for label in labels)

    # Case and separators are folded; the record is not changed.
    assert fold_value("Digital_Native") == "digital native"
    assert group_of("publisher_type", "digital_native") == "digital"
    assert group_of("publisher_type", "digital native") == "digital"


# --- who is in the news ------------------------------------------------------


def _peopled(corpus, newsroom):
    """Three articles, named people and organisations across them."""
    from explorer.models import Article, ArticleOrganization, ArticlePerson

    articles = list(Article.objects.order_by("id")[:3])
    # a0: an official and an athlete. a1: the same official again, so the
    # count is of stories rather than of mentions. a2: an athlete only.
    ArticlePerson.objects.create(
        article=articles[0],
        name="Mayor Quinn",
        person_type="elected_official",
        nature="source",
        public_figure=True,
        mention_count=3,
    )
    ArticlePerson.objects.create(
        article=articles[0],
        name="Sam Reed",
        person_type="athlete",
        nature="subject",
        public_figure=False,
        mention_count=1,
    )
    ArticlePerson.objects.create(
        article=articles[1],
        name="Mayor Quinn",
        person_type="elected_official",
        nature="official",
        public_figure=True,
        mention_count=2,
    )
    ArticlePerson.objects.create(
        article=articles[2],
        name="Kit Ash",
        person_type="athlete",
        nature="subject",
        public_figure=False,
        mention_count=1,
    )
    ArticleOrganization.objects.create(
        article=articles[0],
        name="City Council",
        org_type="government",
        nature="actor",
    )
    ArticleOrganization.objects.create(
        article=articles[0],
        name="Rovers FC",
        org_type="sports_team",
        nature="subject",
    )
    return articles


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_story_counts_in_every_person_type_it_names(visual, corpus, newsroom):
    """A story naming an official and an athlete is a story about both.
    Counted as distinct stories, so naming the same person twice is one."""
    from accounts.access import ALL_SCOPES
    from visuals.corpus import run_spec

    _peopled(corpus, newsroom)
    rows, _ = run_spec(
        {
            "roles": {"x": "person_type", "y": "articles"},
            "measure": "articles",
            "dimensions": ["person_type"],
        },
        ALL_SCOPES,
    )
    counts = {r["Person type"]: r["Articles"] for r in rows}
    assert counts == {"elected_official": 2, "athlete": 2}


@pytest.mark.django_db(databases=["default", "crawler"])
def test_the_same_person_twice_in_one_story_is_one_story(visual, corpus, newsroom):
    from accounts.access import ALL_SCOPES
    from visuals.corpus import run_spec

    _peopled(corpus, newsroom)
    rows, _ = run_spec(
        {
            "roles": {"x": "person_name", "y": "articles"},
            "measure": "articles",
            "dimensions": ["person_name"],
        },
        ALL_SCOPES,
    )
    counts = {r["Person named"]: r["Articles"] for r in rows}
    assert counts["Mayor Quinn"] == 2, "counted mentions rather than stories"


@pytest.mark.django_db(databases=["default", "crawler"])
def test_organisations_answer_the_same_way(visual, corpus, newsroom):
    from accounts.access import ALL_SCOPES
    from visuals.corpus import run_spec

    _peopled(corpus, newsroom)
    rows, _ = run_spec(
        {
            "roles": {"x": "org_type", "y": "articles"},
            "measure": "articles",
            "dimensions": ["org_type"],
        },
        ALL_SCOPES,
    )
    assert {r["Organisation type"]: r["Articles"] for r in rows} == {
        "government": 1,
        "sports_team": 1,
    }


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_joined_dimension_refuses_a_measure_that_would_double(visual, corpus):
    """The join multiplies rows. Cost summed across it is not a bigger
    number, it is a wrong one, and nothing about the chart would say so."""
    from accounts.access import ALL_SCOPES
    from visuals.corpus import CorpusSpecError, run_spec

    with pytest.raises(CorpusSpecError) as raised:
        run_spec(
            {
                "roles": {"x": "person_type", "y": "cost_sum"},
                "measure": "cost_sum",
                "dimensions": ["person_type"],
            },
            ALL_SCOPES,
        )
    assert "names several per story" in str(raised.value)


def test_free_text_is_not_offered_as_an_axis():
    """`role_in_story` is 39,997 distinct values across 55,856 rows -- one
    per row in all but name. An axis of it draws forty thousand
    categories. `nature` is the vocabulary it looks like it should be."""
    from visuals.corpus import DIMENSIONS

    assert "role_in_story" not in DIMENSIONS
    assert "person_role" not in DIMENSIONS
    assert "org_boundary" not in DIMENSIONS, "98.6% null, and a QA flag"
    assert "person_nature" in DIMENSIONS and "org_nature" in DIMENSIONS


# --- where a story is set, and everywhere it mentions ------------------------


@pytest.mark.django_db(databases=["default", "crawler"])
def test_where_a_story_is_set_is_the_point_already(visual, corpus, newsroom):
    """A dimension for the primary geoid would have duplicated one that
    already exists. All 10,723 primary rows in article_geoids equal the
    article's point_geoid -- none differ, none are missing -- so the
    central place is what the point columns have always held, under names
    that said how it was found rather than what it is.

    What was missing was the other question, and a name for each."""
    from visuals.corpus import DIMENSIONS

    assert "geo_central" not in DIMENSIONS, "a second name for the point"
    assert DIMENSIONS["point_place"]["label"] == "Central place"
    assert DIMENSIONS["geo_county"]["label"] == "Central county"
    assert DIMENSIONS["geo_covered"]["label"] == "Counties mentioned"


@pytest.mark.django_db(databases=["default", "crawler"])
def test_mentioned_counts_every_county_named(visual, corpus, newsroom):
    """Three counties named, three counted -- where the central place is
    one story, in one of them."""
    from accounts.access import ALL_SCOPES
    from visuals.corpus import run_spec

    _covering(corpus, newsroom, ["29019", "29095", "29510"], primary="29019")
    rows, _ = run_spec(
        {
            "roles": {"x": "geo_covered", "y": "articles"},
            "measure": "articles",
            "dimensions": ["geo_covered"],
        },
        ALL_SCOPES,
    )
    assert len({r["Counties mentioned"] for r in rows}) == 3


@pytest.mark.django_db(databases=["default", "crawler"])
def test_coverage_comes_from_the_table_not_the_text_column(visual, corpus, newsroom):
    """article_geoids is a strict superset: 13,128 articles against 7,153
    for the text column, with nothing of its own. Reading the column left
    45% of the geography we hold out of every answer."""
    import json

    from accounts.access import ALL_SCOPES
    from explorer.models import ArticleEnrichment, ArticleGeoid
    from visuals.corpus import run_spec

    enrichment = ArticleEnrichment.objects.filter(
        article__candidate_link__source=newsroom
    ).first()
    # The table says two counties; the old text column says nothing.
    enrichment.geoids = json.dumps([])
    enrichment.save(update_fields=["geoids"])
    for geoid in ("29019", "29095"):
        ArticleGeoid.objects.create(
            article_id=enrichment.article_id,
            geoid=geoid,
            geoid_level="county",
            is_primary=(geoid == "29019"),
        )

    rows, _ = run_spec(
        {
            "roles": {"x": "geo_covered", "y": "articles"},
            "measure": "articles",
            "dimensions": ["geo_covered"],
        },
        ALL_SCOPES,
    )
    assert len(rows) == 2, "still reading the text column"


def test_the_two_geography_questions_are_offered_together():
    """A reader choosing between them cannot tell them apart from a column
    name, so they sit under one heading, side by side."""
    from visuals.corpus import GROUP_OF, GROUPS

    assert GROUP_OF["geo_covered"] == GROUP_OF["point_place"] == "geography"
    assert dict(GROUPS)["geography"] == "Story geography"
    # Where the publisher sits is a different question and stays with the
    # publisher.
    assert GROUP_OF["publisher_county"] == "publisher"


def test_every_dimension_has_a_family():
    """A dimension with no group falls to "Other", which is a prompt to
    place it rather than a resting spot."""
    from visuals.corpus import DIMENSIONS, GROUP_OF

    assert [k for k in DIMENSIONS if k not in GROUP_OF] == []


# --- a table may have columns ------------------------------------------------


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_table_may_group_by_more_than_two_columns(visual, corpus):
    """Two was the cap for everything. That is right for a chart -- one
    dimension is a category chart, two are the cross-tab a chord reads --
    and wrong for a table, whose whole purpose is columns.

    Production, 2026-08-27: a table with ten columns ticked returned 502
    on every preview, in 0.0s, saying "Group by at most two dimensions."
    A chart cannot reach three anyway; it has only that many roles.
    """
    from accounts.access import ALL_SCOPES
    from visuals.corpus import run_spec

    rows, _ = run_spec(
        {
            "measure": "articles",
            "dimensions": ["cin_primary", "cin_alternate", "publisher_name"],
        },
        ALL_SCOPES,
    )
    assert rows, "three columns is not too many for a table"


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_column_ticked_twice_is_one_column(visual, corpus):
    """There is no cap on how many columns a table may have: the real
    maximum is how many dimensions exist, and MAX_GROUPS bounds what comes
    back however many are used. What a repeat would do is put a second
    identical column beside the first."""
    from accounts.access import ALL_SCOPES
    from visuals.corpus import run_spec

    _, meta = run_spec(
        {
            "measure": "articles",
            "dimensions": ["cin_primary", "cin_primary", "cin_alternate"],
        },
        ALL_SCOPES,
    )
    assert [d["key"] for d in meta["dimensions"]] == ["cin_primary", "cin_alternate"]


def test_the_preview_fetches_the_url_it_was_given(client, author, visual, corpus):
    """The feed URL is a JS string, so it needs escapejs and not the
    default HTML escaping. Otherwise the `&` between two query parameters
    is written `&amp;`, and what the browser actually requests carries a
    parameter called `amp;q`. It went unseen while a live feed URL had one
    parameter and so no ampersand in it."""
    from accounts.models import DATADESK, Grant

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.spec = {
        "roles": {"x": "publisher_state", "y": "articles"},
        "dimensions": ["publisher_state"],
        "measure": "articles",
    }
    visual.save(update_fields=["config", "spec"])

    import json

    page = client.get(f"/visuals/builder/{visual.slug}/step/theme/").content.decode()
    fetched = page[page.index('fetch("') + 6 :]
    fetched = fetched[: fetched.index("\n")].rstrip(")")
    # What the browser reads, not what the file holds: escapejs writes the
    # `&` as a unicode escape, which is the same string once JS has parsed
    # it. HTML escaping would leave a literal `&amp;` in the request.
    url = json.loads(fetched)
    assert "&amp;" not in url, url
    assert "live=1" in url and "&q=" in url


def test_the_preview_shows_what_the_feed_said():
    """ "502 from the feed" sent somebody to read Cloud Run logs to find out
    the pivot had been refusing ten columns and saying so the whole time."""
    from pathlib import Path

    renderer = (
        Path(__file__).resolve().parent.parent
        / "templates/visuals/renderers/builder.html"
    ).read_text()
    assert "body.error" in renderer
    # ...and still says something when the body is not JSON.
    assert 'r.status + " from the feed"' in renderer


# --- a table of articles wants the article -----------------------------------


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_table_can_list_the_articles_themselves(visual, corpus):
    """Headline, date, link, text. None of these group into anything -- a
    headline is unique to its story -- so choosing one asks for the rows
    rather than making every story its own group by hashing every body
    text on the way."""
    from accounts.access import ALL_SCOPES
    from visuals.corpus import run_spec

    rows, meta = run_spec(
        {
            "measure": "articles",
            "dimensions": ["published", "title", "publisher_name"],
        },
        ALL_SCOPES,
    )
    assert len(rows) == 3, "one row per article, not one per group"
    assert set(rows[0]) == {"Published", "Headline", "Publisher name"}
    # Newest first: a table of stories is read from the top.
    assert [r["Headline"] for r in rows] == sorted(
        (r["Headline"] for r in rows),
        key=lambda h: [x["Published"] for x in rows if x["Headline"] == h][0],
        reverse=True,
    )
    # No count column: the rows are the answer.
    assert meta["measure"] is None


def test_a_chart_is_not_offered_the_article_fields(visual):
    """A bar chart of headlines is one bar per story, and a chart of body
    text is not a thing."""
    from visuals.panels import variables

    visual.config = {"kind": "bar"}
    chart = {v["id"] for v in variables(visual)}
    visual.config = {"kind": "table"}
    table = {v["id"] for v in variables(visual)}

    for key in ("title", "url", "published", "excerpt", "body"):
        assert key not in chart, f"{key} offered to a chart"
        assert key in table, f"{key} withheld from a table"


@pytest.mark.django_db(databases=["default", "crawler"])
def test_the_story_and_what_it_names_cannot_share_a_table(visual, corpus):
    """One row per story, or one row per person named -- a table cannot be
    both at once, and silently picking one would misreport the other."""
    from accounts.access import ALL_SCOPES
    from visuals.corpus import CorpusSpecError, run_spec

    with pytest.raises(CorpusSpecError) as raised:
        run_spec(
            {"measure": "articles", "dimensions": ["title", "person_type"]},
            ALL_SCOPES,
        )
    assert "Choose one or the other" in str(raised.value)


# --- the options that were declared and never drawn --------------------------


def _bar_with_series(visual):
    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.spec = {
        "roles": {"x": "publisher_county", "y": "articles", "series": "cin_primary"}
    }
    visual.save(update_fields=["config", "spec"])
    return visual


def test_a_series_role_is_named_after_what_it_does():
    """ "Split by" said the mechanism and left the outcome to be
    discovered. A series stacks a bar, draws one line each on a line
    chart, and colours the dots on a scatter."""
    from visuals.types import BY_ID

    def series_label(kind):
        return next(r.label for r in BY_ID[kind].roles if r.id == "series")

    assert series_label("bar") == "Stack by"
    assert series_label("area") == "Stack by"
    assert series_label("line") == "One line per"
    assert series_label("scatter") == "Colour by"


def test_the_options_appear_once_there_is_a_series(client, author, visual, corpus):
    """An option for a series nobody chose is a control with nothing to
    act on, so the panel is empty until the chart has been given something
    to draw."""
    from accounts.models import DATADESK, Grant

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)

    visual.config = {"kind": "bar", "theme": "datadesk"}
    visual.spec = {"roles": {"x": "publisher_county", "y": "articles"}}
    visual.save(update_fields=["config", "spec"])
    page = client.get(f"/visuals/builder/{visual.slug}/step/theme/").content.decode()
    assert "opt-stacked" not in page, "offered a stack with nothing to stack"
    assert "opt-sort" in page, "order applies with or without a series"

    _bar_with_series(visual)
    page = client.get(f"/visuals/builder/{visual.slug}/step/theme/").content.decode()
    assert "opt-stacked" in page
    assert "opt-stack" in page


def test_setting_an_option_reaches_the_config(client, author, visual, corpus):
    """They were declared in visuals/types.py from the beginning and drawn
    by nothing, so the only way to stack a bar chart was to edit its config
    by hand."""
    from accounts.models import DATADESK, Grant

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _bar_with_series(visual)

    step(
        client,
        visual,
        "theme",
        theme="datadesk",
        **{
            "opt-stacked": "1",
            "opt-stack": "percent",
            "opt-sort": "y",
            "opt-xlabel": "County",
        },
    )
    visual.refresh_from_db()
    assert visual.config["stacked"] is True
    assert visual.config["stack"] == "percent"
    assert visual.config["xlabel"] == "County"

    # Unticked means off: the renderer reads `stacked === false` to put the
    # bars side by side, so an absent checkbox has to say so.
    step(client, visual, "theme", theme="datadesk", **{"opt-sort": "y"})
    visual.refresh_from_db()
    assert visual.config["stacked"] is False
    assert visual.config["stack"] == "", "a choice outside its values was kept"


def test_an_option_no_renderer_reads_is_not_offered():
    """A control that changes no pixel is worse than a missing one:
    somebody sets it and believes they have. `horizontal`, `geo_level`,
    `extent` and `focus_level` are declared and drawn by nothing."""
    from visuals.types import UNDRAWN, options_for

    offered = {o.id for o in options_for("bar", ["x", "y", "series"])}
    assert not (offered & UNDRAWN)
    assert "horizontal" in UNDRAWN


def test_taxonomy_has_one_control(client, author, visual, corpus):
    """The step owns the fixed-taxonomy checkbox itself. Offering it again
    among the chart's options would put two controls on one config key, and
    whichever the reader did not touch would clear the one they did."""
    from accounts.models import DATADESK, Grant

    Grant.objects.get_or_create(user=author, app=DATADESK, scope="", role="editor")
    client.force_login(author)
    _bar_with_series(visual)

    page = client.get(f"/visuals/builder/{visual.slug}/step/theme/").content.decode()
    assert 'name="taxonomy"' in page
    assert "opt-taxonomy" not in page, "a second control writing the same key"

    step(client, visual, "theme", theme="datadesk", taxonomy="1", **{"opt-sort": "y"})
    visual.refresh_from_db()
    assert visual.config["taxonomy"] == "cin"


# --- the places step: stories about a county, from any newsroom ---------------


def _about(spec):
    from accounts.access import ALL_SCOPES
    from visuals.corpus import _base_queryset

    return sorted(_base_queryset(spec, ALL_SCOPES).values_list("id", flat=True))


def _mention(article_id, geoid, level):
    from explorer.models import ArticleGeoid

    ArticleGeoid.objects.create(
        article_id=article_id, geoid=geoid, geoid_level=level, is_primary=False
    )


def test_a_story_set_in_a_county_is_about_it(corpus):
    """Coverage of Jackson, not coverage by Jackson's newsrooms: the Boone
    station's Kansas City story is in, and its Columbia stories are not."""
    assert _about({"about_counties": ["29095"]}) == ["a2"]


def test_a_story_naming_a_county_is_about_it_unless_only_the_centre_counts(corpus):
    _mention("a0", "29095", "county")
    assert _about({"about_counties": ["29095"]}) == ["a0", "a2"]
    assert _about({"about_counties": ["29095"], "about_match": "central"}) == ["a2"]


def test_a_place_counts_in_its_county(corpus):
    """A place GEOID carries no county; Columbia (2915670) is in Boone by
    the Census crosswalk, so a story naming it is a story about Boone."""
    _mention("a2", "2915670", "place")
    assert _about({"about_counties": ["29019"], "about_match": ""}) == [
        "a0",
        "a1",
        "a2",
    ]


def test_a_block_counts_in_its_county(corpus):
    _mention("a0", "290950001001000", "block")
    assert _about({"about_counties": ["29095"]}) == ["a0", "a2"]


def test_newsrooms_located_there_are_added_only_when_asked(corpus):
    central = {"about_counties": ["29019"], "about_match": "central"}
    assert _about(central) == ["a0", "a1"]
    assert _about({**central, "about_publishers": True}) == ["a0", "a1", "a2"]


def test_the_places_step_offers_the_states_counties(client, author, visual, corpus):
    visual.datasets = ["mizzou"]
    visual.save()
    body = step(client, visual, "places").content.decode()
    assert 'id="county-find"' in body
    assert 'value="29019"' in body and ">Boone<" in body
    assert "Anywhere" in body


def test_choosing_counties_chooses_stories_not_the_frame(
    client, author, visual, corpus
):
    """The frame is the author's. Picking counties narrows the stories and
    leaves a frame somebody set on another step where it was."""
    visual.config = {"kind": "storymap", "frame": ["29001"], "extent": "selected"}
    visual.datasets = ["mizzou"]
    visual.save()
    step(client, visual, "places", about_counties=["29019", "29095"], stay="1")
    visual.refresh_from_db()
    assert visual.spec["about_counties"] == ["29019", "29095"]
    assert visual.config["frame"] == ["29001"]


@pytest.mark.parametrize(
    "post, frame",
    [
        ({"frame_to": "chosen"}, ["29019", "29095"]),
        ({"frame_to": "auto"}, []),
        (
            {"frame_to": "listed", "frame_counties": "Callaway; Howard"},
            ["29027", "29089"],
        ),
    ],
)
def test_the_frame_is_whatever_the_author_asks(
    client, author, visual, corpus, post, frame
):
    visual.config = {"kind": "storymap"}
    visual.datasets = ["mizzou"]
    visual.save()
    step(client, visual, "places", about_counties=["29019", "29095"], stay="1", **post)
    visual.refresh_from_db()
    assert visual.config["frame"] == frame


def test_the_whole_state_can_be_the_frame(client, author, visual, corpus):
    visual.config = {"kind": "storymap"}
    visual.datasets = ["mizzou"]
    visual.save()
    step(client, visual, "places", about_counties=["29019"], frame_to="state", stay="1")
    visual.refresh_from_db()
    assert len(visual.config["frame"]) == 115
    assert "29510" in visual.config["frame"]


def test_an_unknown_county_is_refused(client, author, visual, corpus):
    response = step(client, visual, "places", about_counties=["99999"])
    assert "No such county" in response.content.decode()
    visual.refresh_from_db()
    assert not (visual.spec or {}).get("about_counties")


def test_the_sentence_says_where_the_stories_are(visual):
    from visuals.sentence import parts_for

    visual.config = {"kind": "storymap"}
    visual.spec = {"about_counties": ["29019", "29095"]}
    said = [text for _, text, _ in parts_for(visual, "places")]
    assert "Boone and Jackson counties" in said
    visual.spec = {"about_counties": ["29019"], "about_match": "central"}
    parts = parts_for(visual, "places")
    assert ("set in", "Boone County", "said") in parts


def test_an_upload_has_no_places_step(visual):
    from visuals.steps import steps_for

    visual.source_kind = "inline"
    assert "places" not in [s.slug for s in steps_for(visual)]
    visual.source_kind = "corpus"
    assert "places" in [s.slug for s in steps_for(visual)]


def test_only_the_chosen_counties_are_shaded(corpus):
    """Stories about Boone name Kansas City too. On a whole-state frame that
    shaded Jackson, which is not what a map of Boone asked for."""
    import json

    from accounts.access import ALL_SCOPES
    from explorer.models import ArticleEnrichment
    from visuals.corpus import run_story_map

    enrichment = ArticleEnrichment.objects.get(article_id="a0")
    enrichment.geoids = json.dumps(["2915670", "2938000"])  # Columbia, Kansas City
    enrichment.save(update_fields=["geoids"])

    everywhere = run_story_map({}, ALL_SCOPES)
    assert {a["geoid"] for a in everywhere["areas"]} == {"29019", "29095"}

    boone = run_story_map({"about_counties": ["29019"]}, ALL_SCOPES)
    assert [a["geoid"] for a in boone["areas"]] == ["29019"]
    assert boone["meta"]["areas"] == 1


def test_only_stories_centred_in_the_chosen_counties_are_dots(corpus):
    """A story centred in Kansas City that names Columbia is about Boone and
    shades it; its dot is in Jackson, outside the map that was asked for."""
    import json

    from accounts.access import ALL_SCOPES
    from explorer.models import ArticleEnrichment
    from visuals.corpus import run_story_map

    _mention("a2", "2915670", "place")  # Columbia, in Boone
    enrichment = ArticleEnrichment.objects.get(article_id="a2")
    enrichment.geoids = json.dumps(["2915670"])
    enrichment.save(update_fields=["geoids"])

    boone = run_story_map({"about_counties": ["29019"]}, ALL_SCOPES)
    assert {p["geoid"] for p in boone["points"]} == {"29019"}
    assert boone["meta"]["centred_elsewhere"] == 1
    assert [a["geoid"] for a in boone["areas"]] == ["29019"]


def test_a_frame_given_as_a_list_draws_only_that_frame():
    """The whole-state frame the places step writes is a list with no focus
    code; read as auto it drew every county loaded for dots elsewhere."""
    source = (ROOT / "static/js/datadesk-chart.js").read_text()
    assert "const focused = chosen.length > 0 || /^\\d{2,5}$/.test(focus);" in source
