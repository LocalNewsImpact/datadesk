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


# --- a fixed number of tries, then a person retries or cancels -------------


def _gave_up(corpus, slug, n):
    row = _sent(corpus, slug, n)
    PipelineRework.objects.filter(pk=row.pk).update(
        attempts=3, done_at=timezone.now(), outcome="failed_max_attempts"
    )
    CandidateLink.objects.filter(pk=row.record_id).update(status="extracted")
    return PipelineRework.objects.get(pk=row.pk)


def test_a_row_that_gave_up_is_listed_apart_with_retry_and_cancel(client, corpus):
    _login(client)
    _gave_up(corpus, "mo", 20)
    page = client.get("/review/sent-back/")
    body = page.content.decode()
    assert [i["title"] for i in page.context["gave_up"]] == ["Story mo 20"]
    assert "Gave up after 3 tries" in body
    assert 'value="retry"' in body and 'value="cancel"' in body
    assert client.get("/review/counts/").json()["review:sent_back"] == 1


def test_a_failed_try_is_shown_while_it_waits(client, corpus):
    _login(client)
    row = _sent(corpus, "mo", 21)
    PipelineRework.objects.filter(pk=row.pk).update(attempts=1)
    assert "try 1 of 3 failed" in client.get("/review/sent-back/").content.decode()


def test_retry_asks_again_with_fresh_tries_and_keeps_the_old_row(client, corpus):
    _login(client)
    old = _gave_up(corpus, "mo", 22)
    client.post(
        "/review/sent-back/",
        {"row": old.pk, "verb": "retry", "reason": "login fixed"},
    )
    old.refresh_from_db()
    fresh = PipelineRework.objects.filter(
        record_id=old.record_id, done_at__isnull=True
    ).get()
    assert old.outcome.startswith("retried in datadesk: login fixed")
    assert (fresh.attempts or 0) == 0 and fresh.stage == "extract"
    assert CandidateLink.objects.get(pk=old.record_id).status == "refetch"


def test_cancel_closes_a_waiting_row_and_releases_its_link(client, corpus):
    _login(client)
    row = _sent(corpus, "mo", 23)
    client.post("/review/sent-back/", {"row": row.pk, "verb": "cancel", "reason": "x"})
    row.refresh_from_db()
    assert row.done_at is not None
    assert row.outcome == "cancelled in datadesk: x"
    assert CandidateLink.objects.get(pk=row.record_id).status == "extracted"


def test_cancel_dismisses_a_row_that_gave_up(client, corpus):
    _login(client)
    row = _gave_up(corpus, "mo", 24)
    client.post("/review/sent-back/", {"row": row.pk, "verb": "cancel", "reason": "y"})
    row.refresh_from_db()
    assert row.outcome.startswith("dismissed in datadesk: y")
    assert client.get("/review/sent-back/").context["gave_up"] == []


def test_an_action_needs_a_reason(client, corpus):
    _login(client)
    row = _gave_up(corpus, "mo", 25)
    client.post("/review/sent-back/", {"row": row.pk, "verb": "retry", "reason": " "})
    row.refresh_from_db()
    assert row.outcome == "failed_max_attempts"


def test_a_gave_up_row_is_listed_however_much_has_finished_since(
    client, corpus, monkeypatch
):
    """Six Mizzou March rows gave up behind 680 newer finished rows and
    the page listed them nowhere: Gave up came from the capped list."""
    from review import sent_back

    monkeypatch.setattr(sent_back, "DONE_SHOWN", 1)
    _login(client)
    _gave_up(corpus, "mo", 30)
    _sent(corpus, "mo", 31, done=True)
    _sent(corpus, "mo", 32, done=True)
    page = client.get("/review/sent-back/")
    assert [i["title"] for i in page.context["gave_up"]] == ["Story mo 30"]


# --- dated by the story, as every story page is ----------------------------


def _march(client):
    client.post(
        "/scope/",
        {
            "dataset": "mo",
            "days": "custom",
            "since": "2026-03-01",
            "until": "2026-03-31",
            "next": "/",
        },
    )


def test_a_march_story_sent_back_in_december_is_under_march(client, corpus):
    """Dated by when it was sent back, "Mizzou, March 2026" showed nothing:
    every March story was sent back in December."""
    _login(client)
    row = _sent(corpus, "mo", 40)
    _sent(corpus, "mo", 41)
    Article.objects.filter(candidate_link_id=row.record_id).update(
        publish_date="2026-03-15T12:00:00Z"
    )
    _march(client)
    page = client.get("/review/sent-back/")
    assert [i["title"] for i in page.context["open"]] == ["Story mo 40"]
    assert client.get("/review/counts/").json()["review:sent_back"] == 1


def test_a_link_with_no_story_yet_is_dated_by_when_it_was_found(client, corpus):
    _login(client)
    dataset, source = corpus["mo"]
    link = CandidateLink.objects.create(
        id="cl-mo-found",
        url="https://mo.example/found",
        source=source,
        dataset_id=dataset.id,
        status="article",
        discovered_at="2026-03-10T12:00:00Z",
    )
    PipelineRework.objects.create(
        record_type="candidate_link",
        record_id=link.id,
        stage="extract",
        reason="review: fetch",
        requested_by="chair@localnewsimpact.org",
    )
    _march(client)
    page = client.get("/review/sent-back/")
    assert [i["url"] for i in page.context["open"]] == ["https://mo.example/found"]


def test_another_datasets_row_cannot_be_touched(client, corpus):
    row = _gave_up(corpus, "il", 26)
    _login(client, scope="mo")
    answer = client.post(
        "/review/sent-back/", {"row": row.pk, "verb": "cancel", "reason": "z"}
    )
    assert answer.status_code == 404


def test_a_refetch_no_better_says_it_was_kept_as_it_was(client, corpus):
    """Rule, 2026-12-09: the discontinuation is noted in the send back
    queue."""
    _login(client)
    row = _sent(corpus, "mo", 50, done=True)
    PipelineRework.objects.filter(pk=row.pk).update(outcome="no_improvement")
    page = client.get("/review/sent-back/")
    assert [i["why"] for i in page.context["done"]] == [
        "Re-fetched, no better: kept as it was"
    ]
