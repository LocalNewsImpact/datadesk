"""Every story not finished is somebody's, for the rows the run is given.

On 2026-12-10 eleven Mizzou March stories were found at `labeled` with no
label and no work item; every sweep had passed over them. The nightly run
now checks each Active row of Nightly reconciliation: a story that is not
final has a work item, is in a review queue, or waits on a paused
publisher -- or it is given a work item, or reported.

It acts only inside an Active row: never on another dataset, another date,
a final status, or a Frozen or Complete row.
"""

import datetime as dt
from io import StringIO

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from explorer.models import (
    Article,
    CandidateLink,
    Dataset,
    DatasetSource,
    PipelineRework,
    Source,
)
from review import nightly
from review.models import NightlyReconciliation as Row
from review.models import ReviewDecision

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

ACTOR = "datadesk-run@lnic-datadesk.iam.gserviceaccount.com"
MARCH = (dt.date(2026, 3, 1), dt.date(2026, 3, 31))


@pytest.fixture
def actor(db):
    user, _ = User.objects.get_or_create(
        email=ACTOR, defaults={"username": "nightly-reconciliation"}
    )
    return user


@pytest.fixture
def corpus(crawler_schema):
    for pk, slug in (("d1", "mizzou"), ("d2", "wsu")):
        dataset = Dataset.objects.create(id=pk, slug=slug, label=slug)
        source = Source.objects.create(
            id=f"s-{pk}", host=f"{slug}.example", host_norm=f"{slug}.example"
        )
        source.status = "active"
        source.save()
        DatasetSource.objects.create(id=f"ds-{pk}", dataset=dataset, source=source)


def story(pk, status, *, dataset="d1", day=10, month=3, link_status="extracted", **kw):
    link = CandidateLink.objects.create(
        id=f"cl-{pk}",
        url=f"https://x.example/{pk}",
        source_id=f"s-{dataset}",
        dataset_id=dataset,
        status=link_status,
    )
    return Article.objects.create(
        id=pk,
        status=status,
        candidate_link=link,
        dataset_id=dataset,
        publish_date=timezone.make_aware(dt.datetime(2026, month, day, 12)),
        **kw,
    )


def row(actor, slug="mizzou", dates=MARCH, **kw):
    kw.setdefault("collecting_until", dates[1])
    kw.setdefault("opened_by", Row.BY_HAND)
    return Row.objects.create(
        dataset_slug=slug,
        stories_from=dates[0],
        stories_until=dates[1],
        created_by=actor,
        **kw,
    )


def run(apply=True):
    out = StringIO()
    args = ["--apply", "--actor", ACTOR] if apply else []
    call_command("reconcile_queues", *args, stdout=out)
    return out.getvalue()


def work(pk):
    return list(
        PipelineRework.objects.filter(record_id=pk).values_list("stage", "done_at")
    )


def status(pk):
    return Article.objects.get(pk=pk).status


# --- golden path --------------------------------------------------------------


def test_a_labeled_story_with_no_label_goes_to_classification(actor, corpus):
    story("a", "labeled")
    row(actor)
    run()
    assert status("a") == "local"
    assert work("a") == [("classify", None)]


def test_a_second_night_asks_for_nothing_more(actor, corpus):
    story("a", "labeled")
    row(actor)
    run()
    run()
    assert len(work("a")) == 1


def test_a_labeled_story_with_its_label_goes_to_enrichment(actor, corpus):
    story("a", "labeled", primary_label="Civic information")
    row(actor)
    run()
    assert status("a") == "labeled"
    assert work("a") == [("enrich", None)]


def test_a_cleaned_story_goes_to_classification(actor, corpus):
    story("a", "cleaned")
    row(actor)
    run()
    assert work("a") == [("classify", None)]


def test_a_story_that_is_somebodys_is_left_alone(actor, corpus):
    """An open work item, a review queue, a paused publisher."""
    story("owed", "labeled", primary_label="x")
    PipelineRework.objects.create(
        record_type="article", record_id="owed", stage="enrich", requested_by="damon"
    )
    story("held", "in_review")
    story("waits", "labeled", dataset="d1", primary_label="x")
    waiting = CandidateLink.objects.get(pk="cl-waits")
    paused = Source.objects.create(
        id="s-paused", host="p.example", host_norm="p.example", status="paused"
    )
    waiting.source_id = paused.id
    waiting.save()
    target = row(actor)

    out = run()

    assert len(work("owed")) == 1
    assert work("held") == [] and status("held") == "in_review"
    assert work("waits") == []
    target.refresh_from_db()
    assert (target.open_count, target.dead_ends) == (3, 0), out


def test_a_work_item_given_up_is_left_for_sent_back(actor, corpus):
    story("a", "labeled", primary_label="x")
    PipelineRework.objects.create(
        record_type="article",
        record_id="a",
        stage="enrich",
        requested_by="damon",
        done_at=timezone.now(),
        outcome="failed_max_attempts",
    )
    row(actor)
    run()
    assert len(work("a")) == 1


def test_three_quiet_nights_after_collection_ended_complete_the_row(actor, corpus):
    story("done", "enriched")
    target = row(actor)
    for night in range(Row.QUIET_NIGHTS):
        target.refresh_from_db()
        assert target.state == Row.ACTIVE, night
        run()
    target.refresh_from_db()
    assert target.state == Row.COMPLETE
    assert target.open_count == 0


def test_a_later_ruling_reopens_a_complete_row(actor, corpus):
    story("done", "enriched")
    target = row(actor)
    for _ in range(Row.QUIET_NIGHTS):
        run()
    ReviewDecision.objects.create(
        queue="extraction",
        subject_type="article",
        subject_id="done",
        verb="accept",
        question="q",
        decided_by=actor,
    )
    run()
    target.refresh_from_db()
    assert target.state == Row.ACTIVE
    assert target.zero_nights <= 1


def _held_by_the_gate(pk, **kw):
    return story(
        pk,
        "in_review",
        metadata={"review": {"stage": "enrichment", "claim": "not_news_gate"}},
        **kw,
    )


def _rule(actor, pk, verb, claim="not_news_gate", after=""):
    return ReviewDecision.objects.create(
        queue="extraction",
        subject_type="article",
        subject_id=pk,
        verb=verb,
        claim=claim,
        after=after,
        question=f"{claim}:enrichment",
        decided_by=actor,
    )


@pytest.mark.parametrize("verb", ["restore", "reject"])
def test_a_ruled_story_the_gate_held_is_released_without_a_flag(actor, corpus, verb):
    """The release rules run for an Active row; no `--release` is given. A
    rejected not-a-story claim is the same ruling as a restore."""
    _held_by_the_gate("a")
    _rule(actor, "a", verb, after="labeled")
    row(actor)
    run()
    assert status("a") == "labeled"
    assert work("a") == [("enrich", None)]


def test_a_claim_rejected_as_wire_is_not_released_as_a_story(actor, corpus):
    """The reviewer rejected "not news" and said what it is: wire. That is
    kept; the story is not sent to enrichment."""
    _held_by_the_gate("a")
    _rule(actor, "a", "reject", after="wire")
    row(actor)
    run()
    assert status("a") == "wire"
    assert work("a") == []


# --- error paths --------------------------------------------------------------


def test_with_no_row_the_run_touches_nothing(actor, corpus):
    story("a", "labeled")
    _held_by_the_gate("b")
    _rule(actor, "b", "restore")
    run()
    assert status("a") == "labeled" and work("a") == []
    assert status("b") == "in_review" and work("b") == []


@pytest.mark.parametrize("state", [Row.FROZEN, Row.COMPLETE])
def test_a_frozen_or_complete_row_is_never_acted_in(actor, corpus, state):
    story("a", "labeled")
    target = row(actor, state=state)
    run()
    assert status("a") == "labeled" and work("a") == []
    target.refresh_from_db()
    assert target.last_run_at is None


def test_another_dataset_or_another_date_is_not_touched(actor, corpus):
    """38 WSU stories and 3 Mizzou stories outside March were reached by a
    rule with no window on 2026-12-10."""
    story("wsu", "labeled", dataset="d2")
    story("april", "labeled", month=4)
    story("march", "labeled")
    row(actor)
    run()
    assert work("wsu") == [] and status("wsu") == "labeled"
    assert work("april") == [] and status("april") == "labeled"
    assert work("march") == [("classify", None)]


@pytest.mark.parametrize(
    "final", ["wire", "obituary", "opinion", "curated_out", "enriched", "expired"]
)
def test_a_final_status_is_never_touched_or_counted(actor, corpus, final):
    story("a", final)
    target = row(actor)
    run()
    target.refresh_from_db()
    assert status("a") == final and work("a") == []
    assert (target.open_count, target.dead_ends) == (0, 0)


def test_a_failure_status_a_person_reviewed_is_final(actor, corpus):
    """`fetch_failed` is final once the story has been through a review or
    a rewind, and not before (rule, 2026-12-10)."""
    story("rewound", "fetch_failed")
    PipelineRework.objects.create(
        record_type="candidate_link",
        record_id="cl-rewound",
        stage="extract",
        requested_by="damon",
        done_at=timezone.now(),
        outcome="failed_max_attempts",
    )
    story("ruled", "text_unavailable")
    _rule(actor, "ruled", "accept", claim="text_unavailable")
    story("unseen", "text_unavailable")
    target = row(actor)

    out = run()

    target.refresh_from_db()
    assert (target.open_count, target.dead_ends) == (1, 1)
    assert "unseen  text_unavailable: never reviewed" in out
    assert status("unseen") == "text_unavailable" and work("unseen") == []


def test_collection_still_running_does_not_complete_a_row(actor, corpus):
    story("done", "enriched")
    target = row(
        actor,
        dates=(dt.date(2026, 3, 1), timezone.localdate() + dt.timedelta(days=5)),
    )
    for _ in range(Row.QUIET_NIGHTS + 1):
        run()
    target.refresh_from_db()
    assert target.state == Row.ACTIVE and target.zero_nights == 0


def test_two_rows_that_overlap_ask_once(actor, corpus):
    story("a", "labeled")
    row(actor)
    row(actor, dates=(dt.date(2026, 3, 5), dt.date(2026, 3, 20)))
    run()
    assert work("a") == [("classify", None)]


def test_a_row_whose_dataset_is_gone_is_reported_not_fatal(actor, corpus):
    story("a", "labeled")
    gone = row(actor, slug="deleted")
    row(actor)
    out = run()
    assert "its dataset no longer exists" in out
    assert work("a") == [("classify", None)]
    gone.refresh_from_db()
    assert gone.last_run_ok is False


def test_a_row_is_refused_for_no_dataset_or_dates_backwards(actor, corpus):
    with pytest.raises(nightly.Refused, match="No dataset"):
        nightly.add_by_hand("nowhere", *MARCH, actor)
    with pytest.raises(nightly.Refused, match="after the last"):
        nightly.add_by_hand("mizzou", MARCH[1], MARCH[0], actor)
    assert not Row.objects.exists()


def test_a_failed_run_writes_no_work_and_says_so_on_the_row(actor, corpus, monkeypatch):
    from django.db import DatabaseError

    story("a", "labeled")
    target = row(actor)

    def down(*args, **kwargs):
        raise DatabaseError("the crawler database is unreachable")

    monkeypatch.setattr(nightly, "check", down)
    with pytest.raises(CommandError, match="unreachable"):
        run()
    target.refresh_from_db()
    assert target.last_run_ok is False
    assert "unreachable" in target.last_run_note
    assert status("a") == "labeled" and work("a") == []


def test_a_link_that_disagrees_with_its_story_is_reported_not_changed(actor, corpus):
    story("a", "enriched", link_status="article")
    target = row(actor)
    out = run()
    assert "1 with a link marked unfetched" in out
    assert CandidateLink.objects.get(pk="cl-a").status == "article"
    target.refresh_from_db()
    assert "link marked unfetched" in target.last_run_note


def test_a_story_asked_for_three_times_is_reported_instead(actor, corpus):
    """A stage that closes its work item without moving the story is not
    asked again every night for ever."""
    story("a", "labeled", primary_label="x")
    for _ in range(nightly.MAX_ASKS):
        PipelineRework.objects.create(
            record_type="article",
            record_id="a",
            stage="enrich",
            reason=f"{nightly.RULE}: at labeled, no work",
            requested_by="nightly-reconciliation",
            done_at=timezone.now(),
            outcome="done",
        )
    row(actor)
    out = run()
    assert len(work("a")) == nightly.MAX_ASKS
    assert "asked for enrich 3 times" in out


def test_work_a_person_closed_is_not_asked_for_again(actor, corpus):
    story("a", "labeled", primary_label="x")
    PipelineRework.objects.create(
        record_type="article",
        record_id="a",
        stage="enrich",
        requested_by="damon",
        done_at=timezone.now(),
        outcome="cancelled in datadesk: not wanted",
    )
    row(actor)
    out = run()
    assert len(work("a")) == 1
    assert "closed by a person" in out


def test_a_status_nobody_listed_is_reported_and_keeps_the_row_open(actor, corpus):
    story("a", "reprocessing")
    target = row(actor)
    out = run()
    target.refresh_from_db()
    assert "1 at unknown status reprocessing" in out
    assert target.open_count == 1 and target.zero_nights == 0


def test_a_dry_run_writes_nothing(actor, corpus):
    story("a", "labeled")
    target = row(actor)
    out = run(apply=False)
    assert "1 open, 1 with nobody" in out
    assert status("a") == "labeled" and work("a") == []
    target.refresh_from_db()
    assert target.last_run_at is None


def test_a_row_still_open_thirty_days_after_collection_is_stuck(actor, corpus):
    target = row(actor)
    target.open_count = 2
    assert target.stuck(dt.date(2026, 5, 1))
    assert not target.stuck(dt.date(2026, 4, 30))
    target.open_count = 0
    assert not target.stuck(dt.date(2026, 5, 1))


def test_the_march_curation_is_in_no_review_queue(actor, corpus):
    """`curated_out` was a one-time removal made before the console
    existed. It is final, and no queue shows it (rule, 2026-12-10)."""
    from review.queue import CASE_STATUS, base_queryset_unscoped

    story("a", "curated_out")
    assert "curated_out" not in CASE_STATUS.values()
    assert not base_queryset_unscoped().filter(id="a").exists()
    assert nightly._in_a_review_queue(["a"]) == set()
