"""What a decision sent back into the pipeline is listed, with where it is.

Requested 2026-12-09: "I sent 5-6 articles back into processing - where do
I see those". A Review nav entry, "Sent back (nn)", lists each rework row:
the story, the step it was sent to, who sent it and when, and whether it is
waiting, cannot run (its publisher is paused), or done with its outcome.
"""

from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.utils import timezone

from accounts.models import DATADESK, Grant
from explorer.models import (
    Article,
    CandidateLink,
    Dataset,
    DatasetSource,
    PipelineRework,
    Source,
)

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


@pytest.fixture
def corpus(crawler_schema):
    out = {}
    for n, (slug, status) in enumerate((("mo", "active"), ("il", "active"))):
        dataset = Dataset.objects.create(id=f"d{n}", slug=slug, label=slug.upper())
        source = Source.objects.create(
            id=f"s{n}",
            host=f"{slug}.example",
            host_norm=f"{slug}.example",
            canonical_name=f"The {slug.upper()} Paper",
            status=status,
        )
        DatasetSource.objects.create(id=f"m{n}", dataset=dataset, source=source)
        out[slug] = (dataset, source)
    return out


def _sent(corpus, slug, n, *, done=False, paused=False):
    dataset, source = corpus[slug]
    if paused:
        Source.objects.filter(pk=source.pk).update(status="paused")
    link = CandidateLink.objects.create(
        id=f"cl-{slug}-{n}",
        url=f"https://{slug}.example/{n}",
        source=source,
        dataset_id=dataset.id,
        status="refetch",
    )
    Article.objects.create(
        id=f"a-{slug}-{n}",
        candidate_link=link,
        title=f"Story {slug} {n}",
        status="cleaned",
        dataset_id=dataset.id,
        publish_date=timezone.now() - timedelta(days=3),
    )
    row = PipelineRework.objects.create(
        record_type="candidate_link",
        record_id=link.id,
        stage="extract",
        reason="review: fetch again",
        requested_by="chair@localnewsimpact.org",
    )
    if done:
        PipelineRework.objects.filter(pk=row.pk).update(
            done_at=timezone.now(), outcome="cleaned"
        )
    return row


def _login(client, scope=""):
    user = User.objects.create_user(f"r{scope}", email=f"r{scope}@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope=scope, role="reviewer")
    client.force_login(user)
    return user


def test_it_is_in_the_review_nav_with_a_count(client, corpus):
    _login(client)
    body = client.get("/review/queue/").content.decode()
    assert "/review/sent-back/" in body
    assert 'data-queue-count="review:sent_back"' in body


def test_each_sent_back_story_is_listed_with_where_it_is(client, corpus):
    _login(client)
    _sent(corpus, "mo", 1)
    _sent(corpus, "mo", 2, done=True)

    page = client.get("/review/sent-back/")
    body = page.content.decode()

    assert page.status_code == 200
    assert "Story mo 1" in body and "Waiting for Fetch" in body
    assert "Story mo 2" in body
    assert [i["title"] for i in page.context["open"]] == ["Story mo 1"]
    assert [i["title"] for i in page.context["done"]] == ["Story mo 2"]
    assert "chair@localnewsimpact.org" in body


def test_a_story_whose_publisher_is_paused_says_it_cannot_run(client, corpus):
    _login(client)
    _sent(corpus, "mo", 3, paused=True)
    body = client.get("/review/sent-back/").content.decode()
    assert "Can&#x27;t run:" in body or "Can't run:" in body
    assert "source paused" in body


def test_only_the_reviewers_datasets_and_the_bar_dataset(client, corpus):
    _sent(corpus, "mo", 4)
    _sent(corpus, "il", 5)
    _login(client, scope="mo")
    titles = [i["title"] for i in client.get("/review/sent-back/").context["open"]]
    assert titles == ["Story mo 4"]


def test_the_nav_count_is_what_is_still_waiting(client, corpus):
    _login(client)
    _sent(corpus, "mo", 6)
    _sent(corpus, "mo", 7)
    _sent(corpus, "mo", 8, done=True)
    assert client.get("/review/counts/").json()["review:sent_back"] == 2
