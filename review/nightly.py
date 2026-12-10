"""The nightly check: every story not finished is somebody's.

WHAT IT ASKS
------------
For each Active row of `NightlyReconciliation` -- one dataset, one range
of story dates -- and for nothing outside it: is every story finished,
and if not, who has it.

"Finished" is `lnic_contracts.pipeline_status`: the one list both
services read. A story that is not finished has to be one of

    the pipeline's    an open work item names it or its link, or its link
                      is rewound for another fetch
    its publisher's   the source is paused, retired or lacks a login; the
                      story waits with it
    a person's        it is in the review queue, unanswered; or its work
                      item was given up after three tries and is listed
                      under Review, Sent back

A story that is none of those is a dead end. Where a crawler stage reads
its status, the check gives it a work item for that stage. Where only a
person can move it, the check reports it by name and changes nothing.

WHAT IT NEVER DOES
------------------
It never touches a story at a final status, a story of another dataset,
or a story dated outside the row (rule, 2026-12-10: "decisions that have
already been made ... are terminal"). It never acts in a Frozen or
Complete row. It asks for the same work at most `MAX_ASKS` times; after
that the story is reported instead, so a stage that closes its work item
without moving the story cannot be asked again every night for ever.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from django.db.models import Count, Exists, OuterRef
from django.utils import timezone
from lnic_contracts import pipeline_rework
from lnic_contracts import pipeline_status as standing_of

ARTICLE = standing_of.ARTICLE

#: The start of every reason this check writes on a work item, so its own
#: requests can be counted.
RULE = "dead end"

#: How many times the check asks a stage for the same story.
MAX_ASKS = 3

#: Discovery looks back this many days, so a collection switched on today
#: holds stories from this many days before.
LOOKBACK_DAYS = 7

#: Link statuses that say the page has not been fetched. A story whose
#: link says so disagrees with its own link.
UNFETCHED_LINK = ("discovered", "verification_uncertain", "article")


@dataclass(frozen=True)
class Ask:
    """A story with nobody, and the stage that is to take it."""

    article_id: str
    before: str
    after: str
    stage: str
    reason: str
    reset_attempts: bool = False


@dataclass
class Findings:
    """What one row's check found."""

    open: int = 0
    asks: list = field(default_factory=list)
    #: (article id, status, why): nobody's, and only a person can move it.
    reported: list = field(default_factory=list)
    #: status -> count, for a status neither list names.
    unknown: dict = field(default_factory=dict)
    #: Stories whose link says the page was never fetched.
    link_disagrees: list = field(default_factory=list)

    @property
    def dead_ends(self):
        return len(self.asks) + len(self.reported)


def window_of(row):
    """The dataset and story dates a row names, or None for a dataset that
    no longer exists."""
    from explorer.models import Dataset
    from review.reconcile import Window

    dataset = Dataset.objects.filter(slug=row.dataset_slug).first()
    if dataset is None:
        return None
    start = timezone.make_aware(dt.datetime.combine(row.stories_from, dt.time()))
    end = timezone.make_aware(
        dt.datetime.combine(row.stories_until + dt.timedelta(days=1), dt.time())
    )
    return Window(dataset.id, start, end)


def _in_a_review_queue(article_ids):
    """Which of these the extraction queue is asking a person about now."""
    from review.queue import _without_answered, base_queryset_unscoped

    if not article_ids:
        return set()
    asked = _without_answered(base_queryset_unscoped().filter(id__in=article_ids))
    return set(asked.order_by().values_list("id", flat=True))


def _decided(subject_type, ids):
    from review.models import ReviewDecision

    ids = [str(i) for i in ids if i]
    found = set()
    for at in range(0, len(ids), 2000):
        found.update(
            ReviewDecision.objects.filter(
                subject_type=subject_type, subject_id__in=ids[at : at + 2000]
            ).values_list("subject_id", flat=True)
        )
    return found


def check(window, spoken_for=frozenset()):
    """Find the dead ends in one window. Reads only.

    `spoken_for`: article ids another rule of this run is already moving.
    """
    from explorer.models import Article, ArticleEnrichment, PipelineRework
    from explorer.owed import CLOSED_PREFIX, _unservable_sources
    from review.queue import HUMAN_REMOVAL_SKIP_REASON, with_the_pipeline
    from review.reconcile import _in_window
    from review.sent_back import ABANDONED, CANCELLED, DISMISSED

    found = Findings()
    articles = _in_window(Article.objects.all(), window)

    working, waiting = [], []
    counts = articles.order_by().values_list("status").annotate(n=Count("id"))
    for status, n in counts:
        if status in standing_of.ARTICLE_IN_PROGRESS:
            working.append(status)
        elif status in standing_of.ARTICLE_FINAL_AFTER_REVIEW:
            waiting.append(status)
        elif standing_of.standing(ARTICLE, status) == standing_of.UNKNOWN:
            found.unknown[status or "(none)"] = n

    any_row = PipelineRework.objects.filter(
        record_type="article", record_id=OuterRef("pk")
    )
    any_link_row = PipelineRework.objects.filter(
        record_type="candidate_link", record_id=OuterRef("candidate_link_id")
    )
    march_review = ArticleEnrichment.objects.filter(
        article_id=OuterRef("pk"), skip_reason=HUMAN_REMOVAL_SKIP_REASON
    )
    rows = list(
        articles.filter(status__in=working + waiting)
        .annotate(
            has_row=Exists(any_row),
            has_link_row=Exists(any_link_row),
            in_march_review=Exists(march_review),
        )
        .select_related("candidate_link")
        .only(
            "id",
            "status",
            "primary_label",
            "enrichment_attempts",
            "metadata",
            "candidate_link__id",
            "candidate_link__status",
            "candidate_link__source",
        )
    )

    # Reviewed: a person decided about the story or its link, or it has
    # ever been sent back. It settles only the statuses that wait on it.
    decided = _decided("article", [a.id for a in rows if a.status in waiting])
    link_decided = _decided(
        "candidate_link",
        [a.candidate_link_id for a in rows if a.status in waiting],
    )

    def reviewed(article):
        return (
            article.has_row
            or article.has_link_row
            or article.in_march_review
            or article.id in decided
            or article.candidate_link_id in link_decided
            or bool((article.metadata or {}).get("review_decided"))
        )

    open_rows = [
        a
        for a in rows
        if standing_of.standing(ARTICLE, a.status, reviewed=reviewed(a))
        == standing_of.IN_PROGRESS
    ]
    found.open = len(open_rows) + sum(found.unknown.values())
    if not open_rows:
        found.link_disagrees = _link_disagrees(articles, with_the_pipeline)
        return found

    ids = [a.id for a in open_rows]
    link_ids = [a.candidate_link_id for a in open_rows if a.candidate_link_id]
    owed = PipelineRework.objects.filter(done_at__isnull=True)
    owed_articles = set(
        owed.filter(record_type="article", record_id__in=ids).values_list(
            "record_id", flat=True
        )
    )
    owed_links = set(
        owed.filter(record_type="candidate_link", record_id__in=link_ids).values_list(
            "record_id", flat=True
        )
    )
    unserved = set(_unservable_sources().values_list("id", flat=True))
    queued = _in_a_review_queue(ids)

    # What became of the last work item for each (story, stage), and how
    # many this check has itself asked for.
    last, asked = {}, {}
    history = PipelineRework.objects.filter(
        record_type="article", record_id__in=ids, done_at__isnull=False
    ).order_by("requested_at", "id")
    for record_id, stage, outcome, reason in history.values_list(
        "record_id", "stage", "outcome", "reason"
    ):
        last[(record_id, stage)] = outcome or ""
        if (reason or "").startswith(RULE):
            asked[(record_id, stage)] = asked.get((record_id, stage), 0) + 1

    by_a_person = (CANCELLED, DISMISSED, CLOSED_PREFIX)
    for article in open_rows:
        if article.id in spoken_for:
            continue
        link = article.candidate_link
        if article.id in owed_articles:
            continue
        if link is not None and (link.id in owed_links or link.status == "refetch"):
            continue
        if link is None or link.source_id is None:
            found.reported.append(
                (article.id, article.status, "has no link to a publisher")
            )
            continue
        if link.source_id in unserved:
            continue

        holder = standing_of.held_by(ARTICLE, article.status)
        if holder not in pipeline_rework.STAGES:
            if article.id in queued:
                continue
            found.reported.append((article.id, article.status, _why(article, holder)))
            continue

        stage, after, reason = holder, article.status, f"at {article.status}, no work"
        if article.status == "labeled" and not article.primary_label:
            # Enrichment reads the label. A story marked labeled without
            # one is classification's.
            stage, after = pipeline_rework.CLASSIFY, "local"
            reason = "labeled with no label, back to classification"
        outcome = last.get((article.id, stage))
        if outcome == ABANDONED:
            continue
        if outcome is not None and outcome.startswith(by_a_person):
            found.reported.append(
                (
                    article.id,
                    article.status,
                    f"its {stage} work was closed by a person; still not finished",
                )
            )
            continue
        if asked.get((article.id, stage), 0) >= MAX_ASKS:
            found.reported.append(
                (
                    article.id,
                    article.status,
                    f"asked for {stage} {MAX_ASKS} times and still not finished",
                )
            )
            continue
        found.asks.append(
            Ask(
                article.id,
                article.status,
                after,
                stage,
                reason,
                reset_attempts=stage == pipeline_rework.ENRICH
                and (article.enrichment_attempts or 0) >= MAX_ASKS,
            )
        )

    found.link_disagrees = _link_disagrees(articles, with_the_pipeline)
    return found


def _why(article, holder):
    if holder == standing_of.CLEANING:
        return "extracted and never cleaned"
    if article.status in standing_of.ARTICLE_FINAL_AFTER_REVIEW:
        return "never reviewed, and in no review queue"
    return "waiting on a person, and in no review queue"


def _link_disagrees(articles, with_the_pipeline):
    """Stories whose link says the page was never fetched. Reported only."""
    return list(
        articles.filter(candidate_link__status__in=UNFETCHED_LINK)
        .exclude(with_the_pipeline())
        .order_by()
        .values_list("id", "status", "candidate_link__status")[:200]
    )


def apply(findings, actor):
    """Give every dead end a stage reads its work item. Returns how many.

    `findings` is one per row; two rows that overlap name the same story
    once.
    """
    from explorer.models import Article, PipelineRework
    from review.services import audited_create, audited_update

    asks = {}
    for found in findings:
        for ask in found.asks:
            asks.setdefault((ask.article_id, ask.stage), ask)
    if not asks:
        return 0

    moves, resets = {}, []
    for ask in asks.values():
        if ask.before != ask.after:
            moves.setdefault((ask.after, ask.reason), []).append(ask.article_id)
        if ask.reset_attempts:
            resets.append(ask.article_id)
    for (after, reason), ids in moves.items():
        rows = list(Article.objects.filter(pk__in=ids))
        if rows:
            audited_update(
                actor,
                rows,
                {"status": after},
                action="reconcile:article",
                reason=f"{RULE}: {reason} ({len(rows)} rows)",
            )
    if resets:
        rows = list(Article.objects.filter(pk__in=resets))
        if rows:
            audited_update(
                actor,
                rows,
                {"enrichment_attempts": 0},
                action="reconcile:article",
                reason=f"{RULE}: tries reset for a new enrich request",
            )

    # Read again, here: a row another rule of this run wrote a moment ago
    # is the same ask, and the crawler's index refuses a second open row.
    outstanding = set(
        PipelineRework.objects.filter(
            record_type="article",
            record_id__in=[article_id for article_id, _ in asks],
            done_at__isnull=True,
        ).values_list("record_id", "stage")
    )
    fresh = [
        PipelineRework(
            record_type="article",
            record_id=ask.article_id,
            stage=ask.stage,
            reason=f"{RULE}: {ask.reason}",
            requested_by=actor.get_username(),
        )
        for key, ask in asks.items()
        if key not in outstanding
    ]
    if fresh:
        audited_create(
            actor,
            fresh,
            action="reconcile:rework",
            reason=f"{RULE}: {len(fresh)} stories had nobody",
        )
    return len(fresh)


# --- the rows ---------------------------------------------------------------


def _audit(actor, action, row, before, after, reason):
    from audit.models import AuditLogEntry

    return AuditLogEntry.objects.create(
        actor=actor,
        action=action,
        target_table=row._meta.db_table,
        target_ids=[str(row.pk)],
        before=before,
        after=after,
        reason=reason,
    )


def _dates(row):
    return {
        "dataset": row.dataset_slug,
        "stories_from": str(row.stories_from),
        "stories_until": str(row.stories_until),
        "collecting_until": str(row.collecting_until),
        "state": row.state,
    }


class Refused(ValueError):
    """A row this module will not write; the message is for people."""


def add_by_hand(dataset_slug, since, until, actor, collecting_until=None):
    """A row for a collection made before the switch wrote them."""
    from explorer.models import Dataset
    from review.models import NightlyReconciliation as Row

    if not Dataset.objects.filter(slug=dataset_slug).exists():
        raise Refused(f"No dataset {dataset_slug!r}.")
    if since > until:
        raise Refused(f"The first story date {since} is after the last {until}.")
    collecting_until = collecting_until or until
    row, made = Row.objects.get_or_create(
        dataset_slug=dataset_slug,
        stories_from=since,
        stories_until=until,
        defaults={
            "collecting_until": collecting_until,
            "opened_by": Row.BY_HAND,
            "created_by": actor,
        },
    )
    if made:
        _audit(actor, "reconciliation:add", row, None, _dates(row), "added by hand")
    return row, made


def open_for_switch(dataset, until, actor, today=None):
    """The row a dataset gets when its collection is switched on.

    One open row per dataset: a form posted twice opens one.
    """
    from review.models import NightlyReconciliation as Row

    today = today or timezone.localdate()
    if until is None:
        raise Refused("Collection needs an end date before it is switched on.")
    if until < today:
        raise Refused(f"The end date {until} has already passed.")
    current = Row.objects.filter(
        dataset_slug=dataset.slug,
        opened_by=Row.SWITCH,
        state=Row.ACTIVE,
        collecting_until__gte=today,
    ).first()
    if current is not None:
        return current, False
    row = Row.objects.create(
        dataset_slug=dataset.slug,
        stories_from=today - dt.timedelta(days=LOOKBACK_DAYS),
        stories_until=until,
        collecting_until=until,
        opened_by=Row.SWITCH,
        created_by=actor,
    )
    _audit(
        actor, "reconciliation:open", row, None, _dates(row), "collection switched on"
    )
    return row, True


def close_for_switch(dataset, actor, today=None, reason="collection switched off"):
    """End a dataset's open row today. No open row is not an error."""
    from review.models import NightlyReconciliation as Row

    today = today or timezone.localdate()
    closed = []
    for row in Row.objects.filter(
        dataset_slug=dataset.slug,
        opened_by=Row.SWITCH,
        state=Row.ACTIVE,
        collecting_until__gt=today,
    ):
        before = _dates(row)
        row.collecting_until = today
        row.stories_until = max(today, row.stories_from)
        row.save(update_fields=["collecting_until", "stories_until"])
        _audit(actor, "reconciliation:close", row, before, _dates(row), reason)
        closed.append(row)
    return closed


def set_state(row, state, actor, reason=""):
    """A person freezes a row, or puts it back to Active."""
    from review.models import NightlyReconciliation as Row

    if state not in (Row.ACTIVE, Row.FROZEN):
        raise Refused(f"A person sets a row Active or Frozen, not {state!r}.")
    if row.state == state:
        return row
    before = _dates(row)
    row.state = state
    row.zero_nights = 0
    row.completed_at = None
    row.save(update_fields=["state", "zero_nights", "completed_at"])
    _audit(actor, "reconciliation:state", row, before, _dates(row), reason)
    return row


# --- the nightly run --------------------------------------------------------


def active_rows():
    from review.models import NightlyReconciliation as Row

    return list(Row.objects.filter(state=Row.ACTIVE))


def reopen_on_a_new_ruling(actor):
    """A Complete row one of whose stories a person has ruled on since."""
    from explorer.models import Article
    from review.models import NightlyReconciliation as Row
    from review.models import ReviewDecision
    from review.reconcile import _in_window

    reopened = []
    for row in Row.objects.filter(state=Row.COMPLETE, completed_at__isnull=False):
        window = window_of(row)
        if window is None:
            continue
        ruled = list(
            ReviewDecision.objects.filter(
                subject_type="article", decided_at__gt=row.completed_at
            ).values_list("subject_id", flat=True)
        )
        if not ruled:
            continue
        if not _in_window(Article.objects.filter(id__in=ruled), window).exists():
            continue
        before = _dates(row)
        row.state = Row.ACTIVE
        row.zero_nights = 0
        row.completed_at = None
        row.save(update_fields=["state", "zero_nights", "completed_at"])
        _audit(
            actor,
            "reconciliation:reopen",
            row,
            before,
            _dates(row),
            "a story in it was ruled on after it completed",
        )
        reopened.append(row)
    return reopened


def switch_off_where_the_end_passed(actor, today=None):
    """A dataset still switched on after its planned end is switched off."""
    from explorer.models import Dataset
    from review.models import NightlyReconciliation as Row
    from review.services import audited_update

    today = today or timezone.localdate()
    off = []
    for dataset in Dataset.objects.filter(cron_enabled=True):
        rows = Row.objects.filter(dataset_slug=dataset.slug, opened_by=Row.SWITCH)
        if not rows.exists():
            # Switched on before this table existed, or by another hand:
            # not this rule's to end.
            continue
        if rows.filter(collecting_until__gte=today).exclude(state=Row.FROZEN).exists():
            continue
        audited_update(
            actor,
            [dataset],
            {"cron_enabled": False},
            action="dataset:edit",
            reason="collection's planned end passed",
        )
        off.append(dataset.slug)
    return off


def record(row, found, actor, today=None, note=""):
    """Write what the run found on the row, and complete it when it is done."""
    from review.models import NightlyReconciliation as Row

    today = today or timezone.localdate()
    row.open_count = found.open
    row.dead_ends = found.dead_ends
    row.last_run_at = timezone.now()
    row.last_run_ok = True
    row.last_run_note = note
    if found.open == 0 and today > row.collecting_until:
        row.zero_nights += 1
    else:
        row.zero_nights = 0
    completed = row.zero_nights >= Row.QUIET_NIGHTS
    before = _dates(row)
    if completed:
        row.state = Row.COMPLETE
        row.completed_at = timezone.now()
    row.save()
    if completed:
        _audit(
            actor,
            "reconciliation:complete",
            row,
            before,
            _dates(row),
            f"nothing open for {Row.QUIET_NIGHTS} nights after collection ended",
        )
    return row


def record_failure(rows, note):
    """The run failed before it finished: say so on every row it was for."""
    for row in rows:
        row.last_run_at = timezone.now()
        row.last_run_ok = False
        row.last_run_note = note[:500]
        row.save(update_fields=["last_run_at", "last_run_ok", "last_run_note"])


def note_of(found):
    """One line for the row: what the run found, in words."""
    parts = []
    if found.asks:
        parts.append(f"{len(found.asks)} given a work item")
    if found.reported:
        parts.append(f"{len(found.reported)} need a person")
    for status, n in sorted(found.unknown.items()):
        parts.append(f"{n} at unknown status {status}")
    if found.link_disagrees:
        parts.append(f"{len(found.link_disagrees)} with a link marked unfetched")
    return "; ".join(parts)
