"""A story a person ruled on is not asked about again when it is exported
unenriched.

2026-12-10: "Community care for local students" was held as not-news. A
reviewer chose "fetch again, logged in". The page came back the same
782-character teaser, and enrichment exported it unenriched as a paywall
stub. The queue keys an answered question on (article, status), read
`enrichment_skipped` as a new question, and showed the story again with
its own ruling printed on the row.
"""

import pytest
from django.contrib.auth.models import User

from accounts.models import DATADESK, Grant
from explorer.models import (
    Article,
    ArticleEnrichment,
    CandidateLink,
    Dataset,
    DatasetSource,
    Source,
)
from review.models import ReviewDecision
from review.queue import PAYWALL_STUB, queued


@pytest.fixture
def reviewer(db):
    user = User.objects.create_user("ed", email="ed@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="", role="editor")
    return user


@pytest.fixture
def stubs(crawler_schema):
    dataset = Dataset.objects.create(id="d1", slug="mo", label="Missouri")
    source = Source.objects.create(id="s1", host="a.example", host_norm="a.example")
    DatasetSource.objects.create(id="ds1", dataset=dataset, source_id=source.id)
    for pk in ("ruled", "unruled", "rejected-then-stub"):
        link = CandidateLink.objects.create(id=f"c{pk}", source_id=source.id, url="u")
        article = Article.objects.create(
            id=pk,
            candidate_link=link,
            status="enrichment_skipped",
            wire_check_status="complete",
            raw="A teaser, and then a login prompt.",
            title=pk,
        )
        ArticleEnrichment.objects.create(article=article, skip_reason="paywall_stub")


def _decide(reviewer, article_id, verb, claim="not_news_gate", after="refetch"):
    return ReviewDecision.objects.create(
        queue="extraction",
        subject_type="article",
        subject_id=article_id,
        claim=claim,
        stage="enrichment",
        question=f"{claim}:enrichment",
        verb=verb,
        before="in_review",
        after=after,
        decided_by=reviewer,
    )


def _in_queue(reviewer, params=None):
    return {a.id for a in queued(params or {"case": PAYWALL_STUB}, reviewer)}


@pytest.mark.django_db(databases=["default", "crawler"])
@pytest.mark.parametrize("verb", ["restore", "fetch_again", "fetch_logged_in"])
def test_a_ruled_story_exported_unenriched_is_not_asked_again(reviewer, stubs, verb):
    _decide(reviewer, "ruled", verb)
    assert "ruled" not in _in_queue(reviewer)


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_stub_nobody_ruled_on_is_still_asked(reviewer, stubs):
    _decide(reviewer, "ruled", "fetch_logged_in")
    assert "unruled" in _in_queue(reviewer)


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_ruling_that_was_not_a_story_ruling_does_not_settle_it(reviewer, stubs):
    """An earlier answer to a different question -- a rejected
    not-an-article claim -- is not a ruling that the story is a story."""
    _decide(
        reviewer, "rejected-then-stub", "accept", claim="byline", after="not_article"
    )
    assert "rejected-then-stub" in _in_queue(reviewer)


@pytest.mark.django_db(databases=["default", "crawler"])
def test_including_decided_still_shows_it(reviewer, stubs):
    _decide(reviewer, "ruled", "fetch_logged_in")
    assert "ruled" in _in_queue(reviewer, {"case": PAYWALL_STUB, "decision": "any"})
