"""A rewound record owes the crawler work, and the reconciler says so in
the table the crawler reads.

Changing a status is not enough. Every crawler stage selects by status,
and a rewound record shares its status with the whole backlog -- so the
nightly housekeeping run cannot tell "the 14 a reviewer sent back" from
"the 450 sitting at `cleaned`", and the first time it tried it took 4,802
records nobody had asked about. `pipeline_rework` is the list of what
was asked. The reconciler writes it; a stage reads only it.

Steps 6 and 7 of MizzouNewsCrawler/docs/HOUSEKEEPING_PLAN.md.
"""

import datetime as dt

import pytest
from django.utils import timezone

from review import reconcile

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


@pytest.fixture
def reviewer(db):
    from django.contrib.auth.models import User

    return User.objects.create_user("ed", email="ed@localnewsimpact.org")


@pytest.fixture
def corpus(crawler_schema):
    from explorer.models import Dataset, DatasetSource, Source

    dataset = Dataset.objects.create(id="d1", slug="mo", label="Missouri")
    source = Source.objects.create(id="s1", host="a.example", host_norm="a.example")
    DatasetSource.objects.create(id="ds1", dataset=dataset, source=source)
    return source


def _link(source, link_id, status):
    from explorer.models import CandidateLink

    return CandidateLink.objects.create(
        id=link_id, url=f"https://a.example/{link_id}", source=source, status=status
    )


def _article(source, article_id, status, link_status="extracted", **kw):
    from explorer.models import Article

    link = _link(source, f"cl-{article_id}", link_status)
    return Article.objects.create(
        id=article_id,
        status=status,
        candidate_link=link,
        dataset_id="d1",
        publish_date=timezone.make_aware(dt.datetime(2026, 3, 10, 12)),
        **kw,
    )


def _decide(queue, subject_type, subject_id, verb, value="", question=None):
    from django.contrib.auth.models import User

    from review.models import ReviewDecision

    by, _ = User.objects.get_or_create(
        username="decider", defaults={"email": "decider@example.org"}
    )
    return ReviewDecision.objects.create(
        queue=queue,
        subject_type=subject_type,
        subject_id=subject_id,
        verb=verb,
        value=value,
        question=question or f"{queue}:{subject_id}",
        decided_by=by,
    )


def _owed():
    from explorer.models import PipelineRework

    return sorted(
        (r.record_type, r.record_id, r.stage)
        for r in PipelineRework.objects.filter(done_at__isnull=True)
    )


BODY = "A body with real words in it. " * 20
REJECTED = reconcile.REJECTED


# --- step 6: a rewind produces a row naming the stage --------------------------


def test_an_accepted_article_owes_a_classification(corpus):
    """Back to `cleaned` is what classification selects; the row is what
    makes housekeeping's classifier take THIS one and not the 450."""
    _article(corpus, "a1", "paused", text=BODY)
    _decide("extraction", "article", "a1", "accept")

    plan = reconcile.build_plan()

    assert plan.rework == [
        reconcile.Rework(
            "article", "a1", "classify", "review: accept, back to classification"
        )
    ]


def test_a_retraction_owes_nothing(corpus):
    """`not_article` is terminal. No stage selects it and none should."""
    _article(corpus, "a2", "enriched")
    _decide("extraction", "article", "a2", "reject")

    plan = reconcile.build_plan()

    assert [c.after for c in plan.changes] == ["not_article"]
    assert plan.rework == []


def test_a_restored_link_is_verified_and_owes_a_fetch(corpus):
    """StorySniffer verified it, a reviewer approved that, and the record's
    place is AFTER verification: `article`, which is what extraction
    selects. It used to be `discovered` -- verification's input -- so the
    approval was handed back to the process it had just approved, and 449
    such links sat there unable to move."""
    _link(corpus, "l3", "not_article")
    _decide("discovery", "candidate_link", "l3", "story", value="news")

    plan = reconcile.build_plan()

    assert [(c.pk, c.after) for c in plan.changes] == [("l3", "article")]
    assert plan.rework == [
        reconcile.Rework("candidate_link", "l3", "extract", "discovery: kind is news")
    ]


def test_a_verified_link_that_already_has_an_article_owes_no_fetch(corpus):
    """Extraction skips a link that already has an article (`NOT EXISTS`
    in its batch query), so a row for one would never be closed. The
    article in front of it is what the remaining stages act on."""
    _article(corpus, "a3b", "cleaned", link_status="not_article", text=BODY)
    _decide("discovery", "candidate_link", "cl-a3b", "story", value="news")

    plan = reconcile.build_plan()

    assert ("candidate_link", "cl-a3b", "extract") not in [
        (r.record_type, r.record_id, r.stage) for r in plan.rework
    ]
    assert ("article", "a3b", "classify") in [
        (r.record_type, r.record_id, r.stage) for r in plan.rework
    ]


def test_a_restored_link_whose_article_has_a_body_sends_the_article(corpus):
    """The link's own move is verification's business. The article is
    housekeeping's: a superseded "not a story" decision retracted it on
    an earlier night, latest-wins stops the retraction rule firing but
    does not undo the write, and nothing else puts it back. It has a
    body, so `cleaned` is where it re-enters."""
    _article(corpus, "a4", REJECTED, link_status="not_article", text=BODY)
    _decide("discovery", "candidate_link", "cl-a4", "story", value="news")

    plan = reconcile.build_plan()

    assert plan.rework == [
        reconcile.Rework(
            "article", "a4", "classify", "discovery: restored, back to classification"
        )
    ]
    article = next(c for c in plan.changes if c.pk == "a4")
    assert article.after == "cleaned"


def test_a_restored_link_whose_article_has_no_body_is_refused(corpus):
    """Nothing to classify and nothing re-fetches it. A method, not a
    retry -- reported, so it is not silently nothing."""
    _article(corpus, "a5", REJECTED, link_status="not_article", text="")
    _decide("discovery", "candidate_link", "cl-a5", "story", value="news")

    plan = reconcile.build_plan()

    assert plan.rework == []
    assert any(pk == "cl-a5" for pk, _ in plan.skipped)


def test_a_withheld_kind_owes_nothing(corpus):
    """Opinion is a status no stage selects. The record stops; no row."""
    _article(corpus, "a6", "enriched")
    _decide("discovery", "candidate_link", "cl-a6", "story", value="opinion")

    plan = reconcile.build_plan()

    assert plan.rework == []


# --- step 7: by record, and conflicts are refused --------------------------------


def test_the_latest_decision_on_a_subject_is_the_one_that_counts(corpus):
    """A person who said "not a story" and then "story" changed their
    mind, and the second is the verdict.

    `one_review_decision_per_question` means re-answering the SAME
    question replaces the row, so a change of mind there needs nothing
    from this module. Two rows for one subject are what the constraint
    permits: a different question -- the queue asked again about a
    different claim, or in a different stage. Reading both makes two
    rules disagree about a record the reviewer was clear on, so the
    latest row is the verdict and the verb filter comes after it.
    """
    _link(corpus, "l7", "not_article")
    _decide("discovery", "candidate_link", "l7", "not_story", question="first ask")
    _decide(
        "discovery", "candidate_link", "l7", "story", value="news", question="again"
    )

    plan = reconcile.build_plan()

    assert [(c.pk, c.after) for c in plan.changes] == [("l7", "article")]


def test_two_rules_that_disagree_about_a_record_are_both_refused(corpus):
    """Discovery said the URL was never a story; extraction accepted its
    article. `not_article` and `cleaned` cannot both be right, and the
    last rule to run must not win by being last. Neither is applied and
    the record is reported.

    Made at the same moment, so neither is the later answer: where one is
    later, it is the one a person holds now and it is applied
    (tests/test_a_rejection_keeps_the_type_the_reviewer_chose.py)."""
    from review.models import ReviewDecision

    _article(corpus, "a8", "paused", text=BODY)
    _decide("discovery", "candidate_link", "cl-a8", "not_story")
    _decide("extraction", "article", "a8", "accept")
    ReviewDecision.objects.update(decided_at=ReviewDecision.objects.first().decided_at)

    plan = reconcile.build_plan()

    assert [c for c in plan.changes if c.pk == "a8"] == []
    assert plan.rework == []
    why = dict(plan.skipped)["a8"]
    assert "not_article" in why and "cleaned" in why


def test_two_rules_that_agree_count_the_record_once(corpus):
    """Two articles were double-counted the first night: two rules, same
    answer, two changes. A record moves once."""
    _article(corpus, "a9", "enriched")
    _decide("discovery", "candidate_link", "cl-a9", "not_story")
    _decide("extraction", "article", "a9", "reject")

    plan = reconcile.build_plan()

    assert len([c for c in plan.changes if c.pk == "a9"]) == 1
    assert sum(plan.by_rule().values()) == 1


# --- applying writes the rows, once ---------------------------------------------


def test_applying_writes_the_rows_through_the_audited_boundary(corpus, reviewer):
    from audit.models import AuditLogEntry
    from explorer.models import PipelineRework

    _article(corpus, "a10", "paused", text=BODY)
    _decide("extraction", "article", "a10", "accept")

    reconcile.apply_plan(reconcile.build_plan(), reviewer)

    row = PipelineRework.objects.get(record_id="a10")
    assert (row.record_type, row.stage, row.done_at) == ("article", "classify", None)
    assert row.requested_by == reviewer.username
    assert row.reason == "review: accept, back to classification"
    entry = AuditLogEntry.objects.get(action="reconcile:rework")
    assert entry.target_table == "pipeline_rework"
    assert entry.actor == reviewer


def test_a_second_run_does_not_ask_twice(corpus, reviewer):
    """The status is already `cleaned`, so there is no change and no
    row. And if the crawler has not yet taken the row, it is still
    outstanding: asking again is the same ask, not a second one."""
    _article(corpus, "a11", "paused", text=BODY)
    _decide("extraction", "article", "a11", "accept")

    reconcile.apply_plan(reconcile.build_plan(), reviewer)
    reconcile.apply_plan(reconcile.build_plan(), reviewer)

    assert _owed() == [("article", "a11", "classify")]


def test_a_row_the_crawler_settled_is_not_reopened_by_the_same_decision(
    corpus, reviewer
):
    """Housekeeping classified it (`labeled`, row closed). The decision
    that sent it back is still in the queue's history; it has been
    carried out and must not send it back again."""
    from explorer.models import Article, PipelineRework

    _article(corpus, "a12", "paused", text=BODY)
    _decide("extraction", "article", "a12", "accept")
    reconcile.apply_plan(reconcile.build_plan(), reviewer)
    PipelineRework.objects.filter(record_id="a12").update(
        done_at=timezone.now(), outcome="classified"
    )
    Article.objects.filter(id="a12").update(status="labeled")

    plan = reconcile.build_plan()

    assert plan.changes == []
    # The classify row stays closed -- it is not reopened -- and the
    # article, now `labeled`, owes the NEXT stage. Carrying a record means
    # to a terminal status, not to the end of one stage.
    assert plan.rework == [
        reconcile.Rework(
            "article", "a12", "enrich", "review: accept, waiting for enrich"
        )
    ]
    assert _owed() == []


def test_a_row_is_written_only_for_a_change_that_was_applied(corpus, reviewer):
    """A refused record gets no row: the row is the instruction and a
    refusal is the absence of one."""
    _article(corpus, "a13", REJECTED, link_status="not_article", text="")
    _decide("discovery", "candidate_link", "cl-a13", "story", value="news")

    reconcile.apply_plan(reconcile.build_plan(), reviewer)

    assert _owed() == []


def test_the_rework_table_is_created_closed_and_never_deleted(corpus):
    """Created through `audited_create`. Closed here only by a person, for
    work no stage will serve (explorer/owed.py, decided 2026-12-09: the
    console is the crawler's control plane) -- `done_at` and `outcome` and
    nothing else. Never deleted: closed is the record."""
    from explorer.models import PipelineRework
    from review import services

    assert PipelineRework in services.CREATABLE
    assert set(services.WRITABLE[PipelineRework]) == {"done_at", "outcome"}
    assert PipelineRework not in services.DELETABLE


# --- what the nightly run says it did ------------------------------------------


def test_the_command_reports_what_owes_a_stage(corpus, reviewer):
    """ "Did the run schedule anything" is a different question from "did
    it change anything", and only the first one predicts whether tonight's
    housekeeping does any work."""
    from io import StringIO

    from django.core.management import call_command

    _article(corpus, "a14", "paused", text=BODY)
    _decide("extraction", "article", "a14", "accept")

    out = StringIO()
    call_command("reconcile_queues", stdout=out)
    report = out.getvalue()

    assert "1 records owe a crawler stage:" in report
    assert "classify" in report
    assert "Nothing written" in report


def test_a_report_only_run_writes_no_rows(corpus):
    from django.core.management import call_command

    from explorer.models import PipelineRework

    _article(corpus, "a15", "paused", text=BODY)
    _decide("extraction", "article", "a15", "accept")

    call_command("reconcile_queues")

    assert not PipelineRework.objects.exists()


# --- a run that died halfway ------------------------------------------------------


def _reconciler_moved(reviewer, ids, status="cleaned"):
    """An audit entry of the kind `apply_plan` writes. The repair rule
    reads these, not statuses."""
    from audit.models import AuditLogEntry

    return AuditLogEntry.objects.create(
        actor=reviewer,
        action="reconcile:article",
        target_table="articles",
        target_ids=list(ids),
        before=None,
        after={"status": status},
        reason="review: accept, back to classification",
    )


def test_a_record_moved_without_its_row_is_asked_for_again(corpus, reviewer):
    """The status change and the rework row are two writes and cannot be
    one transaction -- the audit entry lands in the console's database and
    the row in the crawler's. A run that dies between them leaves a record
    sitting in the status a stage selects with nothing telling that stage
    to take it, and every other rule keys on the status it moves FROM, so
    the next run plans nothing.

    On 2026-09-12 the nightly reconciliation moved two articles to
    `cleaned` and then failed on `permission denied for table
    pipeline_rework`. Both were invisible to every run after it."""
    from explorer.models import PipelineRework

    _article(corpus, "a20", "cleaned", text=BODY)
    _decide("extraction", "article", "a20", "accept")
    _reconciler_moved(reviewer, ["a20"])

    plan = reconcile.build_plan()

    assert plan.changes == [], "the status is already right; nothing to move"
    assert plan.rework == [
        reconcile.Rework(
            "article",
            "a20",
            "classify",
            "review: accept, waiting for classify",
        )
    ]

    reconcile.apply_plan(plan, reviewer)
    row = PipelineRework.objects.get(record_id="a20")
    assert (row.stage, row.done_at) == ("classify", None)


def test_a_repair_is_not_repeated_once_a_stage_has_carried_it(corpus, reviewer):
    """A closed row means housekeeping did the work. The disposition that
    sent the article back never goes away, so re-asking on the strength of
    it would redo the work every night forever."""
    from explorer.models import PipelineRework

    _article(corpus, "a21", "cleaned", text=BODY)
    _decide("extraction", "article", "a21", "accept")
    _reconciler_moved(reviewer, ["a21"])
    PipelineRework.objects.create(
        record_type="article",
        record_id="a21",
        stage="classify",
        requested_by="nightly-reconciliation",
        done_at=timezone.now(),
        outcome="classified",
    )

    plan = reconcile.build_plan()

    assert plan.rework == []
    assert plan.changes == []


def test_a_repair_is_not_asked_twice_while_it_is_outstanding(corpus, reviewer):
    from explorer.models import PipelineRework

    _article(corpus, "a22", "cleaned", text=BODY)
    _decide("extraction", "article", "a22", "accept")
    _reconciler_moved(reviewer, ["a22"])

    reconcile.apply_plan(reconcile.build_plan(), reviewer)
    reconcile.apply_plan(reconcile.build_plan(), reviewer)

    assert PipelineRework.objects.filter(record_id="a22").count() == 1


def test_a_record_this_run_moves_is_not_also_reported_as_needing_repair(
    corpus, reviewer
):
    """The repair rule runs after the rules that move records. An article
    moved to `cleaned` by this very run already has its row from that
    move, and must not get a second one."""
    _article(corpus, "a23", "paused", text=BODY)
    _decide("extraction", "article", "a23", "accept")

    plan = reconcile.build_plan()

    assert [c.after for c in plan.changes] == ["cleaned"]
    assert len(plan.rework) == 1
    assert plan.rework[0].reason == "review: accept, back to classification"


def test_an_article_nobody_decided_about_is_never_repaired(corpus):
    """450 articles sit at `cleaned` because the pipeline put them there.
    A repair rule that read the status alone would ask for all of them --
    the sweep this whole design exists to prevent."""
    _article(corpus, "a24", "cleaned", text=BODY)

    plan = reconcile.build_plan()

    assert plan.rework == []


def test_an_article_the_pipeline_cleaned_is_carried_too_when_a_decision_names_it(
    corpus, reviewer
):
    """Whichever process put it at `cleaned`, a reviewer accepted this
    article and the pipeline's crons are suspended: nothing else will
    classify it. The disposition is what makes it housekeeping's, and the
    status only says which stage it is ready for."""
    _article(corpus, "a25", "cleaned", text=BODY)
    _decide("extraction", "article", "a25", "accept")

    plan = reconcile.build_plan()

    assert plan.changes == [], "the status is already right"
    assert plan.rework == [
        reconcile.Rework(
            "article", "a25", "classify", "review: accept, waiting for classify"
        )
    ]


def test_a_record_the_reconciler_moved_somewhere_else_is_not_repaired(corpus, reviewer):
    """A retraction is terminal. An audit entry for `not_article` must not
    make the record look like something owed a classification."""
    _article(corpus, "a26", "not_article", text=BODY)
    _reconciler_moved(reviewer, ["a26"], status="not_article")

    plan = reconcile.build_plan()

    assert plan.rework == []


def test_a_record_that_has_moved_on_since_is_not_repaired(corpus, reviewer):
    """It was `cleaned` when the reconciler moved it and is `labeled` now:
    housekeeping or the pipeline carried it, and the work is done."""
    _article(corpus, "a27", "labeled", text=BODY)
    _reconciler_moved(reviewer, ["a27"])

    plan = reconcile.build_plan()

    assert plan.rework == []


# --- links written before the mapping was corrected ------------------------------


def test_a_link_left_at_verifications_input_is_moved_and_asked_for(corpus):
    """449 links carrying a human story verdict sat at `discovered`,
    because `link_status_for` used to answer verification's INPUT for a
    post-verification review. They are moved to `article` -- verification's
    output, which extraction selects -- and asked for the fetch in the same
    run, so one run carries them rather than two."""
    _link(corpus, "l30", "discovered")
    _decide("discovery", "candidate_link", "l30", "story", value="news")

    plan = reconcile.build_plan()

    change = next(c for c in plan.changes if c.pk == "l30")
    assert (change.before, change.after) == ("discovered", "article")
    assert reconcile.Rework("candidate_link", "l30", "extract", change.rule) in (
        plan.rework
    )


def test_such_a_link_with_an_article_is_left_to_the_crawler_and_owes_no_fetch(
    corpus,
):
    """The crawler's repair-link-status sets a link from its story."""
    _article(corpus, "a31", "cleaned", link_status="discovered", text=BODY)
    _decide("discovery", "candidate_link", "cl-a31", "story", value="news")

    plan = reconcile.build_plan()

    assert "cl-a31" not in [c.pk for c in plan.changes]
    assert ("candidate_link", "cl-a31", "extract") not in [
        (r.record_type, r.record_id, r.stage) for r in plan.rework
    ]


def test_a_link_nobody_reviewed_is_left_at_discovered(corpus):
    """Verification's queue is verification's. Only a reviewed link is
    moved past it."""
    _link(corpus, "l32", "discovered")

    plan = reconcile.build_plan()

    assert [c.pk for c in plan.changes] == []


def test_a_withheld_kind_is_not_moved_to_article(corpus):
    """`wire` keeps a link out of the fetch queue. Moving it to `article`
    would fetch what a reviewer said never to fetch."""
    _link(corpus, "l33", "discovered")
    _decide("discovery", "candidate_link", "l33", "story", value="wire")

    plan = reconcile.build_plan()

    change = next(c for c in plan.changes if c.pk == "l33")
    assert change.after == "wire"
    assert plan.rework == []


# --- the kind decides the status, wherever the article has got to ------------------


def test_a_reviewed_column_is_taken_out_of_the_enrichment_path(corpus):
    """A column is an opinion type: kept, never CIN-coded, never enriched.

    This fired only on an article already in the export, so a column
    sitting at `labeled` was left there -- and `labeled` is what enrichment
    selects. Housekeeping carried reviewed columns straight into
    enrichment: 2 columns and 3 wire articles were in the enrich set in
    production, and 4 more columns had reached `enrichment_skipped` only
    because the content gate happened to catch them."""
    _article(corpus, "a40", "labeled", text=BODY)
    _decide("discovery", "candidate_link", "cl-a40", "story", value="column")

    plan = reconcile.build_plan()

    change = next(c for c in plan.changes if c.pk == "a40")
    assert change.after == "opinion", "the status IS the instruction not to enrich"
    assert plan.rework == [], "and it owes no stage"


def test_a_reviewed_wire_article_is_not_left_where_enrichment_reads(corpus):
    """`wire` has no article status of its own from `status_for` -- nothing
    should have been fetched -- but one exists, and at `labeled` it is one
    housekeeping run from being enriched."""
    _article(corpus, "a41", "labeled", text=BODY)
    _decide("discovery", "candidate_link", "cl-a41", "story", value="wire")

    plan = reconcile.build_plan()

    change = next(c for c in plan.changes if c.pk == "a41")
    assert change.after == "wire"
    assert plan.rework == []


@pytest.mark.parametrize("status", ["cleaned", "local", "labeled"])
def test_it_catches_the_kind_at_every_status_a_stage_reads(corpus, status):
    """Any of the three is a stage away from enrichment."""
    _article(corpus, f"a42{status}", status, text=BODY)
    _decide("discovery", "candidate_link", f"cl-a42{status}", "story", value="column")

    plan = reconcile.build_plan()

    assert next(c for c in plan.changes if c.pk == f"a42{status}").after == "opinion"


def test_an_article_already_in_its_kind_status_is_left_alone(corpus):
    """A second run must find nothing: it runs nightly against a queue
    people are still working."""
    _article(corpus, "a43", "opinion", text=BODY)
    _decide("discovery", "candidate_link", "cl-a43", "story", value="column")

    plan = reconcile.build_plan()

    assert [c for c in plan.changes if c.pk == "a43"] == []


def test_an_ordinary_story_is_not_given_a_kind_status(corpus):
    """`news`, and an unnamed kind, are the pipeline's to decide. Writing a
    status for them would stop articles the corpus wants enriched."""
    _article(corpus, "a44", "labeled", text=BODY)
    _decide("discovery", "candidate_link", "cl-a44", "story", value="news")

    plan = reconcile.build_plan()

    assert [c for c in plan.changes if c.pk == "a44"] == []


def test_a_non_english_story_is_kept_and_never_enriched(corpus):
    """The new kind, through the same path: a story, not fetched, and
    counted under a status of its own."""
    from lnic_contracts import discovery_verdict

    _link(corpus, "l45", "discovered")
    _decide("discovery", "candidate_link", "l45", "story", value="non_english")

    plan = reconcile.build_plan()

    change = next(c for c in plan.changes if c.pk == "l45")
    assert change.after == "non_english"
    assert change.after == discovery_verdict.UNFETCHED_STATUS["non_english"]
    assert plan.rework == [], "never fetched, so it owes no stage"
