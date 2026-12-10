"""A story a person sent back reaches an end, and nothing asks for it again.

Mizzou March, 2026-12-09, after a day spent removing dead ends:

- 6 stories sat at `in_review` in no queue: a person had ruled each a story
  (a restore, or a fetch again), and enrichment's gate held it again;
- 12 stories a person called "an article, but the body is garbage" sat at
  `paused` since September, with no fetch ever asked for;
- the nightly reconcile moved 198 links with stories back to `article`
  (the crawler's repair set them from their stories, and set them back),
  and moved links whose page answered 404 back to `article` every night --
  three of them 87 to 90 times.
"""

import datetime as dt

import pytest
from django.utils import timezone

from review import reconcile

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

SEPT = timezone.make_aware(dt.datetime(2026, 9, 6, 13))
DEC = timezone.make_aware(dt.datetime(2026, 12, 8, 15))


@pytest.fixture
def corpus(crawler_schema):
    from explorer.models import Dataset, DatasetSource, Source

    dataset = Dataset.objects.create(id="d1", slug="mo", label="Missouri")
    source = Source.objects.create(
        id="s1", host="a.example", host_norm="a.example", status="active"
    )
    DatasetSource.objects.create(id="ds1", dataset=dataset, source=source)
    return source


def _link(source, pk, status):
    from explorer.models import CandidateLink

    return CandidateLink.objects.create(
        id=f"cl-{pk}", url=f"https://a.example/{pk}", source=source, status=status
    )


MARCH = reconcile.Window(
    "d1",
    timezone.make_aware(dt.datetime(2026, 3, 1)),
    timezone.make_aware(dt.datetime(2026, 4, 1)),
)
IN_MARCH = timezone.make_aware(dt.datetime(2026, 3, 15, 12))


def _release():
    return reconcile.build_plan(release=MARCH)


def _article(
    source, pk, status, *, link_status="extracted", metadata=None, published=IN_MARCH
):
    from explorer.models import Article

    return Article.objects.create(
        id=pk,
        status=status,
        candidate_link=_link(source, pk, link_status),
        dataset_id="d1",
        text="A body with real words in it. " * 20,
        metadata=metadata or {},
        publish_date=published,
    )


def _decide(queue, subject, verb, *, after="", value="", wrote=None, at=SEPT):
    from django.contrib.auth.models import User

    from review.models import ReviewDecision

    by, _ = User.objects.get_or_create(
        username="decider", defaults={"email": "decider@example.org"}
    )
    row = ReviewDecision.objects.create(
        queue=queue,
        subject_type="article" if queue == "extraction" else "candidate_link",
        subject_id=subject,
        verb=verb,
        value=value,
        after=after,
        wrote=wrote or {},
        question=f"{queue}:{subject}:{verb}:{at.isoformat()}",
        decided_by=by,
    )
    ReviewDecision.objects.filter(pk=row.pk).update(decided_at=at)
    return row


def _changes(plan, pk):
    return {(c.model, c.after) for c in plan.changes if c.pk == pk}


def _asked(plan, pk):
    return {(r.record_type, r.stage) for r in plan.rework if r.record_id == pk}


HELD_AT_ENRICHMENT = {
    "review": {
        "claim": "boilerplate_dump",
        "stage": "enrichment",
        "held_at": "2026-12-08T18:10:53+00:00",
        "status_before": "not_article",
    }
}


# --- a story a person ruled, held again by the gate ---------------------------


@pytest.mark.parametrize("verb", ["restore", "fetch_again", "fetch_logged_in"])
def test_a_ruled_story_held_by_the_gate_goes_back_to_enrichment(corpus, verb):
    _article(corpus, "h1", "in_review", metadata=HELD_AT_ENRICHMENT)
    _decide("extraction", "h1", verb, at=DEC)
    plan = _release()
    assert _changes(plan, "h1") == {("article", "labeled")}
    assert _asked(plan, "h1") == {("article", "enrich")}


def test_an_accept_after_the_ruling_is_the_person_agreeing_with_the_gate(corpus):
    _article(corpus, "h2", "in_review", metadata=HELD_AT_ENRICHMENT)
    _decide("extraction", "h2", "restore", at=SEPT)
    _decide("extraction", "h2", "accept", at=DEC)
    assert _changes(_release(), "h2") == set()


def test_a_hold_raised_at_extraction_is_the_queues_to_answer(corpus):
    held = {"review": {**HELD_AT_ENRICHMENT["review"], "stage": "extraction"}}
    _article(corpus, "h3", "in_review", metadata=held)
    _decide("extraction", "h3", "restore", at=DEC)
    assert _changes(_release(), "h3") == set()


# --- a garbage body is owed a fetch -------------------------------------------

GARBAGE = {"body": "garbage", "rewound_to": "paused", "content_type": "text_is_garbage"}


def test_a_garbage_body_parked_in_september_is_fetched_again(corpus):
    _article(corpus, "g1", "paused")
    _decide("extraction", "g1", "reject", after="paused", wrote=GARBAGE)
    plan = _release()
    assert _changes(plan, "cl-g1") == {("candidate_link", "refetch")}
    assert _asked(plan, "cl-g1") == {("candidate_link", "extract")}
    assert _changes(plan, "g1") == set(), "the story stays parked until then"


def test_a_fetch_that_answered_the_ruling_is_not_asked_again(corpus):
    """A no-better re-fetch closes its row `no_improvement`; that row,
    written after the ruling, is the answer."""
    from explorer.models import PipelineRework

    _article(corpus, "g2", "paused")
    _decide("extraction", "g2", "reject", after="paused", wrote=GARBAGE)
    PipelineRework.objects.create(
        record_type="candidate_link",
        record_id="cl-g2",
        stage="extract",
        reason="extraction: the body is garbage, fetch it again",
        requested_by="reconcile",
        done_at=timezone.now(),
        outcome="no_improvement",
    )
    assert _changes(_release(), "cl-g2") == set()


def test_a_garbage_body_on_a_paused_publisher_waits_with_it(corpus):
    from explorer.models import Source

    Source.objects.filter(pk=corpus.pk).update(status="paused")
    _article(corpus, "g3", "paused")
    _decide("extraction", "g3", "reject", after="paused", wrote=GARBAGE)
    assert _changes(_release(), "cl-g3") == set()


def test_another_reject_type_is_not_a_fetch(corpus):
    _article(corpus, "g4", "paused")
    _decide(
        "extraction",
        "g4",
        "reject",
        after="obituary",
        wrote={"content_type": "obituary"},
    )
    assert ("candidate_link", "refetch") not in _changes(_release(), "cl-g4")


def test_a_garbage_ruling_now_asks_for_the_page_at_once(corpus):
    """The same rule at decision time: parked, and the link rewound."""
    from django.contrib.auth.models import User

    from explorer.models import Article, CandidateLink, PipelineRework
    from review.dispositions import EXTRACTION, REEXTRACT_TO, record

    reviewer = User.objects.create_user("rv", email="rv@localnewsimpact.org")
    article = _article(
        corpus,
        "g5",
        "cleaned",
        metadata={
            "review": {
                "claim": "not_article",
                "stage": "extraction",
                "held_at": "2026-09-01T00:00:00+00:00",
                "status_before": "cleaned",
            }
        },
    )
    article = Article.objects.select_related("candidate_link__source").get(pk="g5")
    record(
        article,
        decision="reject",
        stage=EXTRACTION,
        user=reviewer,
        content_type="text_is_garbage",
    )
    article.refresh_from_db()
    assert article.status == REEXTRACT_TO
    assert CandidateLink.objects.get(pk="cl-g5").status == "refetch"
    assert PipelineRework.objects.filter(
        record_id="cl-g5", stage="extract", done_at__isnull=True
    ).exists()


# --- the link rule leaves the crawler's answers alone -------------------------


def test_a_link_with_a_story_keeps_the_status_the_crawler_set(corpus):
    _article(corpus, "k1", "obituary", link_status="obituary")
    _decide("discovery", "cl-k1", "story", value="news")
    assert _changes(reconcile.build_plan(), "cl-k1") == set()


@pytest.mark.parametrize("answered", ["404", "not_found", "duplicate"])
def test_a_link_whose_page_answered_is_not_fetched_again(corpus, answered):
    _link(corpus, "k2", answered)
    _decide("discovery", "cl-k2", "story", value="obituary")
    plan = reconcile.build_plan()
    assert _changes(plan, "cl-k2") == set()
    assert _asked(plan, "cl-k2") == set()


def test_an_unfetched_link_is_still_sent_to_be_fetched(corpus):
    _link(corpus, "k3", "discovered")
    _decide("discovery", "cl-k3", "story", value="news")
    plan = reconcile.build_plan()
    assert _changes(plan, "cl-k3") == {("candidate_link", "article")}
    assert _asked(plan, "cl-k3") == {("candidate_link", "extract")}


# --- the release rules run only for the window a person names ---------------


def test_the_nightly_run_releases_nothing(corpus):
    """Decided 2026-12-10: the 38 WSU stories and 3 Mizzou stories outside
    March the first dry run reached are not to be processed."""
    _article(corpus, "n1", "in_review", metadata=HELD_AT_ENRICHMENT)
    _decide("extraction", "n1", "restore", at=DEC)
    _article(corpus, "n2", "paused")
    _decide("extraction", "n2", "reject", after="paused", wrote=GARBAGE)
    plan = reconcile.build_plan()
    assert _changes(plan, "n1") == set()
    assert _changes(plan, "cl-n2") == set()


def test_a_story_outside_the_window_is_not_released(corpus):
    april = timezone.make_aware(dt.datetime(2026, 4, 2))
    _article(corpus, "w1", "in_review", metadata=HELD_AT_ENRICHMENT, published=april)
    _decide("extraction", "w1", "restore", at=DEC)
    _article(corpus, "w2", "paused", published=april)
    _decide("extraction", "w2", "reject", after="paused", wrote=GARBAGE)
    plan = _release()
    assert _changes(plan, "w1") == set()
    assert _changes(plan, "cl-w2") == set()


def test_another_datasets_story_is_not_released(corpus):
    from explorer.models import Article, Dataset

    Dataset.objects.create(id="d2", slug="wa", label="Washington")
    _article(corpus, "w3", "in_review", metadata=HELD_AT_ENRICHMENT)
    Article.objects.filter(pk="w3").update(dataset_id="d2")
    _decide("extraction", "w3", "restore", at=DEC)
    assert _changes(_release(), "w3") == set()
