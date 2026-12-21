"""`?headline=off`: an embed whose page prints its own title and source.

A report carries its visuals under figure titles set in the CMS, with one
source line of its own. Each embed then repeated its headline ("March 2026 -
Missouri story map - rollup") and "Source: Missouri School of Journalism v6
12/20/2026" beneath it. The flag leaves both out; the default, and the code
the visual's own page hands out, keep them.
"""

from pathlib import Path
from unittest import mock

import pytest
from django.contrib.auth.models import User

from visuals.embed import snippet
from visuals.models import Visual
from visuals.services import publish, refresh_snapshot

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

ROOT = Path(__file__).resolve().parent.parent
LOADER = (ROOT / "static/js/datadesk-embed.js").read_text()
STEP = (ROOT / "templates/visuals/steps/publish.html").read_text()
HIDDEN = ".dd-title, .dd-source { display: none; }"


@pytest.fixture
def visual():
    author = User.objects.create_user("author", email="author@localnewsimpact.org")
    v = Visual.objects.create(
        slug="story-map",
        title="March 2026 - Missouri story map - rollup",
        source_kind="bigquery",
        query="SELECT county, stories FROM x",
        template="builder",
        config={"kind": "bar", "title": "March 2026 - Missouri story map - rollup"},
        created_by=author,
    )
    rows = [{"county": "Boone", "stories": 41}]
    with mock.patch("explorer.analytics.query_rows", return_value=rows):
        refresh_snapshot(v, author)
    publish(v, author)
    return v


@pytest.mark.parametrize("query", ["", "?headline=on", "?headline=", "?theme=light"])
def test_an_embed_says_what_it_is_unless_told_not_to(client, visual, query):
    assert HIDDEN not in client.get(f"/embed/{visual.slug}/{query}").content.decode()


@pytest.mark.parametrize("query", ["?headline=off", "?theme=light&headline=OFF&v=1"])
def test_the_flag_hides_the_headline_and_the_source(client, visual, query):
    body = client.get(f"/embed/{visual.slug}/{query}").content.decode()
    assert HIDDEN in body
    # The frame still has a name, and the way into the numbers stays.
    assert f"<title>{visual.title}</title>" in body
    assert "View data" in body


@pytest.mark.urls("datadesk.urls_data")
def test_the_flag_survives_the_move_from_slug_to_uuid(client, visual):
    hop = client.get(f"/embed/{visual.slug}/?headline=off")
    assert hop["Location"].endswith(f"/embed/{visual.uuid}/?headline=off")
    assert HIDDEN in client.get(hop["Location"]).content.decode()


@pytest.mark.urls("datadesk.urls_data")
def test_the_public_page_hands_out_the_code_with_the_headline(client, visual):
    body = client.get(f"/visuals/{visual.uuid}/?headline=off").content.decode()
    assert "datadesk-embed.js" in body
    assert "data-headline" not in body


def test_the_code_can_carry_the_choice(visual):
    assert "headline" not in snippet(visual)
    code = snippet(visual, headline=False)
    assert ' data-headline="off"' in code
    # Its fallback link lands on the visual's own page, headline and all.
    assert "headline=off" not in code
    assert 'getAttribute("data-headline") === "off"' in LOADER
    assert 'params.push("headline=off")' in LOADER


def test_every_renderer_draws_them_under_the_names_the_flag_hides():
    """A renderer that titled itself some other way would keep its headline."""
    for path in (ROOT / "templates/visuals/renderers").glob("*.html"):
        for line in path.read_text().splitlines():
            if "{{ visual.config.title }}" in line:
                assert 'class="dd-title' in line, path.name
            if "Source: {{" in line:
                assert 'class="dd-source"' in line, path.name


def test_the_publish_step_offers_it():
    assert 'name="embed-headline" value="off"' in STEP
    assert '"|off"' in STEP
