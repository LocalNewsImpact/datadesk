"""The nightly reconciler keeps the status a reviewer's decision wrote.

A rejection in the extraction queue comes with a type -- wire, column,
obituary, paywalled stub, garbage body -- and the type decides the status.
The reconciler wrote `not_article` over every rejection whatever the type:
1,466 articles sat at `not_article` on 2026-12-07 that a reviewer had
called something else, 48 of them paywalled stubs taken out of the export.

And two queues can answer about one story. The later answer is the one a
person holds now; the earlier one must not be enforced over it.
"""

import datetime as dt

import pytest
from django.utils import timezone

from review import reconcile

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

SEPT = timezone.make_aware(dt.datetime(2026, 9, 9, 13))
LATER = timezone.make_aware(dt.datetime(2026, 9, 13, 21))


@pytest.fixture
def corpus(crawler_schema):
    from explorer.models import Dataset, DatasetSource, Source

    dataset = Dataset.objects.create(id="d1", slug="mo", label="Missouri")
    source = Source.objects.create(id="s1", host="a.example", host_norm="a.example")
    DatasetSource.objects.create(id="ds1", dataset=dataset, source=source)
    return source


def _article(source, pk, status, text="A body with real words in it. " * 20):
    from explorer.models import Article, CandidateLink

    link = CandidateLink.objects.create(
        id=f"cl-{pk}", url=f"https://a.example/{pk}", source=source, status="extracted"
    )
    return Article.objects.create(
        id=pk, status=status, candidate_link=link, dataset_id="d1", text=text
    )


def _decide(queue, subject, verb, *, after="", value="", wrote=None, at=LATER):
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
        question=f"{queue}:{subject}",
        decided_by=by,
    )
    # `decided_at` is stamped on create; set it to the time under test.
    ReviewDecision.objects.filter(pk=row.pk).update(decided_at=at)
    return row


def _wanted(plan, pk):
    return {c.after for c in plan.changes if c.pk == pk}


@pytest.mark.parametrize(
    "kind,after",
    [
        ("wire", "wire"),
        ("column", "opinion"),
        ("obituary", "obituary"),
        ("paywall", "enrichment_skipped"),
    ],
)
def test_a_rejection_is_kept_as_the_type_the_reviewer_chose(corpus, kind, after):
    _article(corpus, "a1", "not_article")
    _decide("extraction", "a1", "reject", after=after, wrote={"content_type": kind})
    assert _wanted(reconcile.build_plan(), "a1") == {after}


def test_a_rejection_with_no_type_still_retracts(corpus):
    _article(corpus, "a2", "enriched")
    _decide("extraction", "a2", "reject")
    assert _wanted(reconcile.build_plan(), "a2") == {"not_article"}


def test_a_stub_fetched_again_and_enriched_is_not_put_back(corpus):
    """A stub ruling and the story it became are both published; the full
    story is the better of the two."""
    _article(corpus, "a3", "enriched")
    _decide(
        "extraction",
        "a3",
        "reject",
        after="enrichment_skipped",
        wrote={"content_type": "paywall"},
    )
    assert _wanted(reconcile.build_plan(), "a3") == set()


def test_a_ruling_that_asked_for_a_fetch_leaves_the_status_to_extraction(corpus):
    _article(corpus, "a4", "enriched")
    _decide(
        "extraction",
        "a4",
        "reject",
        after="enrichment_skipped",
        wrote={"content_type": "paywall", "link_status": "refetch"},
    )
    assert _wanted(reconcile.build_plan(), "a4") == set()


def test_a_garbage_body_retracted_by_the_reconciler_goes_back_to_paused(corpus):
    _article(corpus, "a5", "not_article")
    _decide(
        "extraction",
        "a5",
        "reject",
        after="paused",
        wrote={"content_type": "text_is_garbage"},
    )
    assert _wanted(reconcile.build_plan(), "a5") == {"paused"}


def test_a_rewind_the_pipeline_has_carried_on_is_left_alone(corpus):
    """`cleaned` hands the record to classification. Whatever it reaches
    next is the pipeline's work, not a contradiction."""
    _article(corpus, "a6", "enriched")
    _decide("extraction", "a6", "restore", after="cleaned")
    assert _wanted(reconcile.build_plan(), "a6") == set()


def test_a_restored_story_retracted_since_goes_back_to_classification(corpus):
    _article(corpus, "a7", "not_article")
    _decide("extraction", "a7", "restore", after="cleaned")
    plan = reconcile.build_plan()
    assert _wanted(plan, "a7") == {"cleaned"}
    assert any(r.record_id == "a7" and r.stage == "classify" for r in plan.rework)


def test_a_later_extraction_answer_overrules_an_earlier_not_a_story(corpus):
    """ "Missouri lawmaker proposes repeal of stadium tax credit": not a
    story in discovery on 09-09, restored in extraction on 09-13, retracted
    again by the discovery rule on 12-07."""
    _article(corpus, "a8", "enriched")
    _decide("discovery", "cl-a8", "not_story", value="other", at=SEPT)
    _decide("extraction", "a8", "restore", after="cleaned", at=LATER)
    assert _wanted(reconcile.build_plan(), "a8") == set()


def test_a_later_discovery_answer_overrules_an_earlier_rejection(corpus):
    _article(corpus, "a9", "obituary")
    _decide(
        "extraction",
        "a9",
        "reject",
        after="wire",
        wrote={"content_type": "wire"},
        at=SEPT,
    )
    _decide("discovery", "cl-a9", "story", value="obituary", at=LATER)
    assert _wanted(reconcile.build_plan(), "a9") == set()


def test_a_link_waiting_to_be_fetched_again_is_left_to_extraction(corpus):
    """KOLR's "Greene County pursuit ends" was queued for a re-fetch at
    00:53 on 2026-12-07; the 02:30 run moved its link back to `article`, and
    the crawler closed the request unfetched."""
    from explorer.models import CandidateLink

    _article(corpus, "c1", "enrichment_skipped")
    CandidateLink.objects.filter(id="cl-c1").update(status="refetch")
    _decide("discovery", "cl-c1", "story", value="news", at=SEPT)
    plan = reconcile.build_plan()
    assert not [c for c in plan.changes if c.pk == "cl-c1"]


def test_a_kept_type_is_not_moved_again_the_next_night(corpus):
    """The 8-and-14 a night the reconciler reported for weeks was the same
    columns and obituaries moved back and forth."""
    from django.contrib.auth.models import User

    _article(corpus, "b1", "not_article")
    _decide(
        "extraction", "b1", "reject", after="opinion", wrote={"content_type": "column"}
    )
    actor = User.objects.create_user("run", email="run@example.org")
    reconcile.apply_plan(reconcile.build_plan(), actor)
    assert _wanted(reconcile.build_plan(), "b1") == set()


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_reconciled_rewind_resets_the_enrichment_count(corpus):
    """ "Wild Turkey Numbers Falling" was restored to classification eight
    times (2026-09-26 to 10-10) with its count at 3, so enrichment refused it
    at `labeled` on every run after. A rewind resets the count, as a
    reviewer's does (dispositions.py)."""
    from django.contrib.auth.models import User

    from explorer.models import Article

    article = _article(corpus, "a20", "not_article")
    Article.objects.filter(pk="a20").update(enrichment_attempts=3)
    _decide("extraction", "a20", "restore", after="cleaned")
    actor, _ = User.objects.get_or_create(username="night")

    reconcile.apply_plan(reconcile.build_plan(), actor)

    article.refresh_from_db()
    assert (article.status, article.enrichment_attempts) == ("cleaned", 0)


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_move_that_is_not_a_rewind_keeps_the_count(corpus):
    """A kind no enrichment stage selects (an obituary) is not a rewind:
    its count is history and stays."""
    from django.contrib.auth.models import User

    from explorer.models import Article

    article = _article(corpus, "a21", "labeled")
    Article.objects.filter(pk="a21").update(enrichment_attempts=2)
    _decide("discovery", "cl-a21", "story", value="obituary")
    actor, _ = User.objects.get_or_create(username="night2")

    reconcile.apply_plan(reconcile.build_plan(), actor)

    article.refresh_from_db()
    assert (article.status, article.enrichment_attempts) == ("obituary", 2)
