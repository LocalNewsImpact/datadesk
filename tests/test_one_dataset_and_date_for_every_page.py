"""One dataset and one date range for every page, kept per person.

Requested 2026-12-09: a master dataset selector and date-range selector,
sticky between the review queues, the article views and enrichment, with
the per-page selectors removed. Decided the same day: stories are dated by
publish date (capture date where there is none), discovery by when a link
was found; before anyone chooses, the last 30 days; Bylines with "All my
datasets" asks for one.
"""

import pytest
from django.contrib.auth.models import User

from accounts.models import DATADESK, Grant
from explorer import scope
from explorer.models import Dataset

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


@pytest.fixture
def datasets(crawler_schema):
    Dataset.objects.create(id="d1", slug="mo", label="Missouri")
    Dataset.objects.create(id="d2", slug="il", label="Illinois")


@pytest.fixture
def reviewer(client):
    """A reviewer on Missouri only."""
    user = User.objects.create_user("rev", email="rev@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="mo", role="reviewer")
    client.force_login(user)
    return user


def test_before_anyone_chooses_it_is_the_last_30_days(monkeypatch):
    monkeypatch.setattr(scope, "DEFAULT_DAYS", "30")
    assert scope._clean({}, None).days == "30"


def test_the_bar_sets_the_selection_and_goes_back(client, datasets, reviewer):
    answer = client.post(
        "/scope/", {"dataset": "mo", "days": "90", "next": "/review/queue/"}
    )

    assert answer.status_code == 302
    assert answer["Location"] == "/review/queue/"
    assert client.session[scope.SESSION_KEY] == {
        "dataset": "mo",
        "days": "90",
        "since": "",
        "until": "",
    }


def test_it_goes_back_only_to_this_site(client, datasets, reviewer):
    answer = client.post("/scope/", {"days": "90", "next": "https://evil.example/"})
    assert answer["Location"] == "/"


def test_a_dataset_the_person_cannot_read_is_not_kept(client, datasets, reviewer):
    client.post("/scope/", {"dataset": "il", "next": "/"})
    assert client.session[scope.SESSION_KEY]["dataset"] == ""


def test_the_bar_offers_only_readable_datasets_and_sticks(client, datasets, reviewer):
    client.post("/scope/", {"dataset": "mo", "days": "365", "next": "/"})

    for url in ("/review/queue/", "/explorer/articles/", "/review/proposals/"):
        body = client.get(url).content.decode()
        assert 'id="scope-bar"' in body, url
        assert "Illinois" not in body, url
        assert '<option value="mo" selected>' in body, url
        assert '<option value="365" selected>' in body, url


def test_a_link_with_a_dataset_sets_the_selection(client, datasets, reviewer):
    client.get("/review/queue/", {"dataset": "mo"})
    assert client.session[scope.SESSION_KEY]["dataset"] == "mo"


def test_pages_without_dates_say_so(client, datasets, reviewer):
    body = client.get("/review/proposals/").content.decode()
    assert "Dates don&#x27;t apply on this page." in body or (
        "Dates don't apply on this page." in body
    )


def test_bylines_with_all_datasets_asks_for_one(client, datasets, reviewer):
    body = client.get("/review/bylines/").content.decode()
    assert "Choose a dataset in the bar above." in body


def test_discovery_takes_the_bar_dataset_without_a_403(client, datasets, reviewer):
    """Discovery keyed datasets by id and the guard checks slugs, so a scoped
    reviewer choosing a dataset there was refused."""
    client.post("/scope/", {"dataset": "mo", "next": "/"})
    assert client.get("/review/discovery/").status_code == 200
