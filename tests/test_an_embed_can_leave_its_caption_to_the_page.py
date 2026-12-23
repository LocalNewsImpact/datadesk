"""`?caption=off`: an embed whose page prints its own caption.

The report carries each figure's headline, caption and source line as text
its authors edit. With `?headline=off` alone the embed still drew its
subtitle under the report's caption, so the caption appeared twice. The
flag leaves the subtitle out; without it the subtitle stays, with or
without `?headline=off`.
"""

from unittest import mock

import pytest
from django.contrib.auth.models import User

from visuals.models import Visual
from visuals.services import publish, refresh_snapshot

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

HIDDEN = ".dd-subtitle { display: none; }"
SUBTITLE = "Stories per county, March 2026"


@pytest.fixture
def visual():
    author = User.objects.create_user("author", email="author@localnewsimpact.org")
    v = Visual.objects.create(
        slug="story-map",
        title="Story map",
        source_kind="bigquery",
        query="SELECT county, stories FROM x",
        template="builder",
        config={"kind": "bar", "title": "Story map", "subtitle": SUBTITLE},
        created_by=author,
    )
    rows = [{"county": "Boone", "stories": 41}]
    with mock.patch("explorer.analytics.query_rows", return_value=rows):
        refresh_snapshot(v, author)
    publish(v, author)
    return v


@pytest.mark.parametrize("query", ["", "?headline=off", "?caption=on", "?caption="])
def test_the_subtitle_stays_unless_told_not_to(client, visual, query):
    body = client.get(f"/embed/{visual.slug}/{query}").content.decode()
    assert HIDDEN not in body
    assert SUBTITLE in body


@pytest.mark.parametrize("query", ["?caption=off", "?headline=off&caption=OFF"])
def test_the_flag_hides_the_subtitle(client, visual, query):
    assert HIDDEN in client.get(f"/embed/{visual.slug}/{query}").content.decode()


@pytest.mark.urls("datadesk.urls_data")
def test_the_flag_survives_the_move_from_slug_to_uuid(client, visual):
    hop = client.get(f"/embed/{visual.slug}/?headline=off&caption=off")
    assert hop["Location"].endswith(f"/embed/{visual.uuid}/?headline=off&caption=off")
    assert HIDDEN in client.get(hop["Location"]).content.decode()
