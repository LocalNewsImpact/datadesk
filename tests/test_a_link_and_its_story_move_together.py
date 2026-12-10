"""Reconcile moves a link with its story; a new decision earns a new row.

Plan items B10, B9 and V3 (2026-12-08 record-path review):

- B10: the kind rule's link loop had no "answered later" guard, though its
  story loop did, so it moved a link to `article` while the story the
  extraction queue had since answered stayed `labeled` (7 on 2026-12-08).
- B9: any rework row, open or closed, counted as "already asked", so a story
  held, restored, held and restored again had nothing asking for the work
  the second time.
- V3: a plan of rework rows alone printed "Nothing to reconcile." and wrote
  none of them.
"""

import datetime as dt
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from review import reconcile

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

BODY = "A body with real words in it. " * 20
EARLY = timezone.make_aware(dt.datetime(2026, 11, 1, 12))
LATER = timezone.make_aware(dt.datetime(2026, 12, 1, 12))


@pytest.fixture
def corpus(crawler_schema):
    from explorer.models import Dataset, DatasetSource, Source

    dataset = Dataset.objects.create(id="d1", slug="mo", label="Missouri")
    source = Source.objects.create(id="s1", host="a.example", host_norm="a.example")
    DatasetSource.objects.create(id="ds1", dataset=dataset, source=source)
    return source


def _article(source, article_id, status, link_status="extracted", **kw):
    from explorer.models import Article, CandidateLink

    link = CandidateLink.objects.create(
        id=f"cl-{article_id}",
        url=f"https://a.example/{article_id}",
        source=source,
        status=link_status,
    )
    return Article.objects.create(
        id=article_id,
        status=status,
        candidate_link=link,
        dataset_id="d1",
        publish_date=timezone.make_aware(dt.datetime(2026, 3, 10, 12)),
        **kw,
    )


def _decide(queue, subject_type, subject_id, verb, at, value=""):
    from django.contrib.auth.models import User

    from review.models import ReviewDecision

    by, _ = User.objects.get_or_create(
        username="decider", defaults={"email": "decider@example.org"}
    )
    row = ReviewDecision.objects.create(
        queue=queue,
        subject_type=subject_type,
        subject_id=subject_id,
        verb=verb,
        value=value,
        question=f"{queue}:{subject_id}",
        decided_by=by,
    )
    ReviewDecision.objects.filter(pk=row.pk).update(decided_at=at)


def _closed_row(record_type, record_id, stage, requested_at):
    from explorer.models import PipelineRework

    row = PipelineRework.objects.create(
        record_type=record_type,
        record_id=record_id,
        stage=stage,
        reason="earlier",
        requested_by="t",
    )
    PipelineRework.objects.filter(pk=row.pk).update(
        requested_at=requested_at, done_at=requested_at, outcome="cleaned"
    )


# --- B10 ----------------------------------------------------------------------


def test_a_link_stays_with_a_story_the_extraction_queue_answered_later(corpus):
    _article(corpus, "a1", "labeled", link_status="extracted", text=BODY)
    _decide("discovery", "candidate_link", "cl-a1", "story", EARLY, value="news")
    _decide("extraction", "article", "a1", "restore", LATER)

    plan = reconcile.build_plan()

    assert ("cl-a1", "article") not in [(c.pk, c.after) for c in plan.changes]


def test_a_link_with_a_story_is_left_to_the_crawler_even_with_no_later_answer(
    corpus,
):
    """A link with a story takes its status from the story: the crawler's
    repair-link-status sets it each run. Moving it here as well flipped 198
    Mizzou links back and forth on 2026-12-09."""
    _article(corpus, "a2", "labeled", link_status="extracted", text=BODY)
    _decide("discovery", "candidate_link", "cl-a2", "story", LATER, value="news")
    _decide("extraction", "article", "a2", "restore", EARLY)

    plan = reconcile.build_plan()

    assert "cl-a2" not in [c.pk for c in plan.changes]


# --- B9 -----------------------------------------------------------------------


def test_a_restore_after_the_last_row_closed_earns_a_new_row(corpus):
    _article(corpus, "a3", "cleaned", text=BODY)
    _closed_row("article", "a3", "classify", EARLY)
    _decide("extraction", "article", "a3", "restore", LATER)

    plan = reconcile.build_plan()

    assert ("article", "a3", "classify") in [
        (r.record_type, r.record_id, r.stage) for r in plan.rework
    ]


def test_a_row_closed_after_the_decision_already_answered_it(corpus):
    _article(corpus, "a4", "cleaned", text=BODY)
    _decide("extraction", "article", "a4", "restore", EARLY)
    _closed_row("article", "a4", "classify", LATER)

    plan = reconcile.build_plan()

    assert ("article", "a4", "classify") not in [
        (r.record_type, r.record_id, r.stage) for r in plan.rework
    ]


# --- V3 -----------------------------------------------------------------------


def test_a_plan_of_rework_rows_alone_is_reported_not_dropped(corpus):
    _article(corpus, "a5", "cleaned", text=BODY)
    _decide("extraction", "article", "a5", "restore", LATER)
    plan = reconcile.build_plan()
    assert not plan.changes and plan.rework, "the case under test"

    out = StringIO()
    call_command("reconcile_queues", stdout=out)

    printed = out.getvalue()
    assert "Nothing to reconcile." not in printed
    assert "owe a crawler stage" in printed
