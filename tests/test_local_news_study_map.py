"""The local news landscape study map: a one-off renderer over a reviewed
list of studies kept in the repository, loaded by a command that can be run
twice, and published like every other visual."""

import json
from io import StringIO

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError

from accounts.models import DATADESK, Grant
from visuals.management.commands.import_local_news_study_map import CONFIG, DATA, SLUG
from visuals.models import Visual

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin():
    user = User.objects.create_user("boss", email="boss@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="", role="admin")
    return user


def _load(admin, **kwargs):
    out = StringIO()
    call_command("import_local_news_study_map", actor=admin.email, stdout=out, **kwargs)
    return out.getvalue()


def test_every_place_names_studies_that_are_listed():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    known = {s["id"] for s in data["studies"]}
    assert len(known) == len(data["studies"])
    for place in data["places"]:
        assert place["kind"] in {"state", "county", "city", "region"}
        assert place["count"] == len(place["studies"])
        assert set(place["studies"]) <= known
        # a city or a region is drawn at a point; a state or county by its FIPS
        if place["kind"] in {"city", "region"}:
            assert "lat" in place and "lon" in place
        else:
            assert place["id"].isdigit()
    # every study is on the map somewhere
    assert {i for p in data["places"] for i in p["studies"]} == known


def test_every_study_links_to_our_copy_and_only_to_the_web():
    """The table links each study to its PDF in the shared Drive and, where
    one was found, to the publisher's own page. Nothing else may be an
    address: the renderer writes these into href."""
    data = json.loads(DATA.read_text(encoding="utf-8"))
    for study in data["studies"]:
        assert study["pdf"].startswith("https://drive.google.com/file/d/")
        assert study["url"] == "" or study["url"].startswith(("https://", "http://"))
    assert len({s["pdf"] for s in data["studies"]}) == len(data["studies"])


def test_loading_twice_takes_one_snapshot(admin):
    assert "snapshot v1" in _load(admin)
    assert "unchanged at v1" in _load(admin)
    visual = Visual.objects.get(slug=SLUG)
    assert visual.snapshots.count() == 1
    # loading is not publishing: an embed serves nothing until somebody pins
    assert visual.status == Visual.DRAFT


def test_the_caption_is_the_one_the_page_shows(client, admin):
    _load(admin, publish=True)
    text = client.get(f"/embed/{SLUG}/").content.decode()
    assert CONFIG["subtitle"] in text
    assert text.count("Studies collected by the LNIC") == 1


def test_the_embed_draws_with_the_sites_own_scripts_and_is_cacheable(client, admin):
    _load(admin, publish=True)
    visual = Visual.objects.get(slug=SLUG)
    assert visual.status == Visual.PUBLISHED and visual.pinned_snapshot.version == 1
    response = client.get(f"/embed/{SLUG}/")
    body = response.content.decode()
    assert 'id="sm-map"' in body and 'id="sm-rows"' in body
    # the table is on the page, not folded away: it is half of what was asked for
    assert "Places and their studies" in body and "<details" not in body
    assert 'data-kind="county"' in body
    assert "d3.min.js" in body and "topojson-client.min.js" in body
    assert "cdn.jsdelivr.net" not in body and "cdnjs" not in body
    assert "geo/counties-10m.json" in body
    assert f"/visuals/{SLUG}/data.json" in body
    # current, checked on every load; a ?v= link names one snapshot for good
    assert response["Cache-Control"] == "public, no-cache"
    pinned = client.get(f"/visuals/{SLUG}/data.json?v=1")
    assert "immutable" in pinned["Cache-Control"]
    assert len(pinned.json()["data"]["studies"]) >= 79


def test_the_shading_is_the_lnic_ramp(client, admin):
    """The data colours are the LNIC theme's: its blues for the states and
    its second series colour for the counties (static/js/datadesk-chart.js)."""
    _load(admin, publish=True)
    body = client.get(f"/embed/{SLUG}/").content.decode()
    for colour in ("#59bbeb", "#00618f", "#003a56", "#eb6834"):
        assert colour in body


def test_a_place_naming_an_unlisted_study_is_refused(admin, tmp_path):
    data = json.loads(DATA.read_text(encoding="utf-8"))
    data["places"][0]["studies"].append(9999)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(CommandError, match="not listed"):
        _load(admin, file=str(bad))
    assert not Visual.objects.filter(slug=SLUG).exists()
