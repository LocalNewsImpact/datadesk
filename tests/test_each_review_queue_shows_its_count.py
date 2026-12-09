"""Each review queue in the nav shows "(nn)" for the bar's dataset and dates.

Requested 2026-12-09: the count is for the selected dataset, the selected
dates and the current person's privileges. Decided the same day: the counts
are asked for after the page draws and cached for 15 minutes, because one
dataset's extraction count can take seconds in production.
"""

from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.utils import timezone

from accounts.models import DATADESK, Grant
from explorer.models import (
    Article,
    ArticleEnrichment,
    CandidateLink,
    Dataset,
    DatasetSource,
    Source,
)
from review import nav_counts

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


@pytest.fixture
def corpus(crawler_schema):
    for n, (slug, label) in enumerate((("mo", "Missouri"), ("il", "Illinois"))):
        dataset = Dataset.objects.create(id=f"d{n}", slug=slug, label=label)
        source = Source.objects.create(
            id=f"s{n}", host=f"{slug}.example", host_norm=f"{slug}.example"
        )
        DatasetSource.objects.create(id=f"m{n}", dataset=dataset, source=source)
        link = CandidateLink.objects.create(
            id=f"cl{n}",
            url=f"https://{slug}.example/a",
            source=source,
            dataset_id=dataset.id,
        )
        # A paywall stub the enrichment gate called: a case the queue's
        # landing view shows.
        article = Article.objects.create(
            id=f"a-{slug}",
            candidate_link=link,
            title=f"A flagged {label} story",
            status="enrichment_skipped",
            wire_check_status="complete",
            raw="To continue reading, please subscribe.",
            text="To continue reading, please subscribe.",
            publish_date=timezone.now() - timedelta(days=2),
            created_at=timezone.now() - timedelta(days=2),
            enrichment_attempts=0,
        )
        ArticleEnrichment.objects.create(
            article_id=article.id, skip_reason="paywall_stub"
        )


def _reviewer(client, scope=""):
    user = User.objects.create_user(
        f"rev{scope}", email=f"rev{scope}@localnewsimpact.org"
    )
    Grant.objects.create(user=user, app=DATADESK, scope=scope, role="reviewer")
    client.force_login(user)
    return user


def test_the_nav_marks_each_review_queue_for_a_count(client, corpus):
    _reviewer(client)
    body = client.get("/review/queue/").content.decode()
    for name in nav_counts.QUEUES:
        assert f'data-queue-count="{name}"' in body, name
    # Drawn empty: the page does not wait for the counts.
    assert 'data-queue-count="review:queue" hidden' in body


def test_the_counts_answer_for_every_queue(client, corpus):
    _reviewer(client)
    counts = client.get("/review/counts/").json()

    assert set(counts) == set(nav_counts.QUEUES)
    assert (
        counts["review:queue"]
        == client.get("/review/queue/").context["page"].paginator.count
    ), "the nav and the page count the same rows"


def test_the_count_follows_the_bar_dataset(client, corpus):
    _reviewer(client)
    everything = client.get("/review/counts/").json()["review:queue"]
    client.post("/scope/", {"dataset": "mo", "next": "/"})
    one = client.get("/review/counts/").json()["review:queue"]

    assert everything == 2
    assert one == 1


def test_the_count_is_only_what_the_person_may_act_on(client, corpus):
    _reviewer(client, scope="mo")
    assert client.get("/review/counts/").json()["review:queue"] == 1


def test_the_count_follows_the_bar_dates(client, corpus):
    _reviewer(client)
    Article.objects.filter(id="a-il").update(
        publish_date=timezone.now() - timedelta(days=200),
        created_at=timezone.now() - timedelta(days=200),
    )
    client.post("/scope/", {"days": "30", "next": "/"})
    assert client.get("/review/counts/").json()["review:queue"] == 1


def test_a_viewer_is_not_given_counts(client, corpus):
    user = User.objects.create_user("v", email="v@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="", role="viewer")
    client.force_login(user)
    assert client.get("/review/counts/").status_code in (302, 403)
