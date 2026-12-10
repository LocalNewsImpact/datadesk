"""What has been sent back into the pipeline, and where each one is now.

A decision in a review queue -- Fetch again, Restore, Reject with a type --
writes a rework row (`pipeline_rework`): the story, the step that has to
redo it, who asked and when. Housekeeping serves only those rows while the
pipeline is suspended, and closes each with the status the story reached.
Until now nothing listed them one by one: a reviewer who sent six stories
back had no page that said which six, whether they had been fetched yet, or
how they came out (requested 2026-12-09).

This is a list to watch, not a queue: nothing here is decided. A row is
"waiting" until the step closes it, "can't run" when the work queue will
not serve it (its publisher is paused, or needs a login nobody stored),
and "done" with the outcome the crawler wrote.

Scoped like every review page: the datasets this person may write, and the
dataset and dates in the bar. DATED BY THE STORY, as every story page is
(decided 2026-12-09): its publish date, its capture date where it has none,
and a link that has no story yet by when it was found. First dated by when
the story was sent back, which emptied the page for "Mizzou, March 2026":
every March story was sent back in December.
"""

from __future__ import annotations

from django.db.models import Exists, OuterRef, Q

from accounts.privileges import WRITE
from explorer.models import Article, CandidateLink, Dataset, PipelineRework

WAITING = "waiting"
STUCK = "stuck"
GAVE_UP = "gave_up"
DONE = "done"

#: The crawler's limit (`rework.MAX_ATTEMPTS`): after this many tries it
#: closes the row with `ABANDONED`. Rule, 2026-12-09: a fixed number of
#: tries, then the row is reported here as given up and a person retries or
#: cancels it.
MAX_TRIES = 3
ABANDONED = "failed_max_attempts"

#: What a person's close writes as the outcome, so the table tells it from
#: the crawler's own outcomes.
CANCELLED = "cancelled in datadesk: "
DISMISSED = "dismissed in datadesk: "
RETRIED = "retried in datadesk: "

#: The step a row asks for, as a reader says it.
STAGE_WORDS = {
    "extract": "Fetch",
    "classify": "Classify",
    "enrich": "Enrich",
}

#: Crawler outcomes said the way a reader says them. Anything else is shown
#: as the crawler wrote it.
OUTCOME_WORDS = {
    # Rule, 2026-12-09: a re-fetch that got nothing better keeps the story's
    # prior status and ends the manual review -- "we need that
    # discontinuation noted in the send back queue". The crawler closes the
    # row with this outcome (MizzouNewsCrawler src/pipeline/refetch.py).
    "no_improvement": "Re-fetched, no better: kept as it was",
}

#: How many finished rows are listed below the waiting ones.
DONE_SHOWN = 200


def _dataset_ids(user, chosen_slug):
    """The dataset ids in play: the bar's choice within this person's grants,
    or None for every dataset (an application-wide grant and no choice)."""
    from explorer.scoping import ALL_SCOPES, scopes_for

    scopes = scopes_for(user, WRITE)
    qs = Dataset.objects.all()
    if scopes is not ALL_SCOPES:
        qs = qs.filter(slug__in=list(scopes or ()))
    if chosen_slug:
        qs = qs.filter(slug=chosen_slug)
    elif scopes is ALL_SCOPES:
        return None
    return list(qs.values_list("id", flat=True))


def _story_dated(start, end):
    """An article in the bar's dates: publish date, or capture date where it
    has none -- the extraction queue's rule, in its index-friendly shape."""
    from review.queue import _dated_before, _dated_on_or_after, _dated_within

    if start is not None and end is not None:
        return _dated_within(start, end)
    if start is not None:
        return _dated_on_or_after(start)
    if end is not None:
        return _dated_before(end)
    return Q()


def rows_for(user, selected):
    """The rework rows this person may see, newest first, with their records.

    Scoped through the record itself by a correlated EXISTS, the form
    `explorer.processing.rework` measured at 31 ms against production where
    an IN subquery took 40 seconds: an article row by its article, a link
    row by the story the link holds, or -- no story yet -- by the link.
    """
    rows = PipelineRework.objects.all()
    ids = _dataset_ids(user, selected.dataset)
    start, end = selected.bounds()
    if ids is None and start is None and end is None:
        return rows.order_by("-requested_at")

    dated = _story_dated(start, end)
    articles = Article.objects.filter(dated)
    links = CandidateLink.objects.filter(
        ~Exists(Article.objects.filter(candidate_link_id=OuterRef("id")))
    )
    if ids is not None:
        articles = articles.filter(dataset_id__in=ids)
        links = links.filter(dataset_id__in=ids)
    if start is not None:
        links = links.filter(discovered_at__gte=start)
    if end is not None:
        links = links.filter(discovered_at__lt=end)

    rows = rows.filter(
        Q(record_type="article") & Q(Exists(articles.filter(id=OuterRef("record_id"))))
        | Q(record_type="candidate_link")
        & (
            Q(Exists(articles.filter(candidate_link_id=OuterRef("record_id"))))
            | Q(Exists(links.filter(id=OuterRef("record_id"))))
        )
    )
    return rows.order_by("-requested_at")


def _describe(rows):
    """Each row with its story (title, link, publisher, status) and its state."""
    from explorer.owed import _unservable_sources, why_not_served

    article_ids = [r.record_id for r in rows if r.record_type == "article"]
    link_ids = [r.record_id for r in rows if r.record_type == "candidate_link"]
    articles = {
        a.id: a
        for a in Article.objects.filter(id__in=article_ids)
        .select_related("candidate_link__source")
        .only(
            "id",
            "title",
            "url",
            "status",
            "candidate_link__id",
            "candidate_link__source__id",
            "candidate_link__source__canonical_name",
            "candidate_link__source__host",
        )
    }
    links = {
        link.id: link
        for link in CandidateLink.objects.filter(id__in=link_ids)
        .select_related("source")
        .only(
            "id",
            "url",
            "status",
            "source__id",
            "source__canonical_name",
            "source__host",
        )
    }
    # A link's story, where the fetch has made one: its title is what a
    # reviewer recognises, and its status is where the work got to.
    stories = {
        a.candidate_link_id: a
        for a in Article.objects.filter(candidate_link_id__in=link_ids).only(
            "id", "title", "status", "candidate_link_id"
        )
    }
    unserved = set(
        _unservable_sources()
        .filter(candidate_links__id__in=link_ids)
        .values_list("id", flat=True)
    )

    out = []
    for row in rows:
        source = None
        if row.record_type == "article":
            article = articles.get(row.record_id)
            link = getattr(article, "candidate_link", None)
            source = getattr(link, "source", None)
            title = getattr(article, "title", "") or ""
            url = getattr(article, "url", "") or ""
            status = getattr(article, "status", "") or ""
            article_id = getattr(article, "id", None)
        else:
            link = links.get(row.record_id)
            source = getattr(link, "source", None)
            story = stories.get(row.record_id)
            title = getattr(story, "title", "") or ""
            url = getattr(link, "url", "") or ""
            status = getattr(story, "status", None) or getattr(link, "status", "") or ""
            article_id = getattr(story, "id", None)

        if row.done_at is not None and row.outcome == ABANDONED:
            state, why = GAVE_UP, f"gave up after {MAX_TRIES} tries"
        elif row.done_at is not None:
            state, why = DONE, OUTCOME_WORDS.get(row.outcome, row.outcome or "")
        elif row.record_type == "candidate_link" and (
            source is None or source.id in unserved
        ):
            state, why = STUCK, why_not_served(source)
        else:
            state, why = WAITING, f"waiting for {STAGE_WORDS.get(row.stage, row.stage)}"
            if row.attempts:
                why += f" (try {row.attempts} of {MAX_TRIES} failed)"
        out.append(
            {
                "row": row,
                "stage": STAGE_WORDS.get(row.stage, row.stage),
                "title": title,
                "url": url,
                "article_id": article_id,
                "publisher": (source.canonical_name or source.host) if source else "",
                "status": status,
                "state": state,
                "why": why,
                "link": link,
                "retryable": row.record_type == "candidate_link" and link is not None,
            }
        )
    return out


def listed(user, selected):
    """{gave_up, open, done} for the page: every open row, every row that
    gave up and nobody has retried or cancelled, and the most recent
    finished ones.

    Gave up is drawn on its own, never from the capped finished list: a
    person has something to do with each of those rows, and six Mizzou
    March rows that gave up on Dec 6-7 sat behind 680 newer finished rows
    and were listed nowhere.
    """
    rows = rows_for(user, selected)
    open_rows = list(rows.filter(done_at__isnull=True))
    gave_up_rows = list(
        rows.filter(done_at__isnull=False, outcome=ABANDONED).order_by("-done_at")
    )
    finished = (
        rows.filter(done_at__isnull=False)
        .exclude(outcome=ABANDONED)
        .order_by("-done_at")
    )
    done_rows = list(finished[:DONE_SHOWN])
    described = _describe(open_rows + gave_up_rows + done_rows)
    return {
        "gave_up": [d for d in described if d["state"] == GAVE_UP],
        "open": [d for d in described if d["state"] in (WAITING, STUCK)],
        "done": [d for d in described if d["state"] == DONE],
    }


def open_count(user, selected) -> int:
    """The nav's (nn): what is still waiting, and what gave up and has not
    been retried or cancelled -- the rows a person has something to do with
    or wait for."""
    return (
        rows_for(user, selected)
        .filter(Q(done_at__isnull=True) | Q(outcome=ABANDONED))
        .count()
    )


class Refused(ValueError):
    """An action this module will not carry out; the message is for people."""


def find(user, selected, row_id):
    """A row this person may act on, or None."""
    return rows_for(user, selected).filter(pk=row_id).first()


def cancel(user, row, reason: str):
    """Stop asking for the work.

    An open row is closed, and a link waiting at `refetch` is put back at
    `extracted` -- the story it already holds stands, and the nightly
    repair-link-status sets the link from the story. A row that gave up is
    already closed: cancelling it is a dismissal, recorded on its outcome,
    so it leaves the Gave up list.
    """
    from django.utils import timezone

    from review.services import audited_update

    reason = (reason or "").strip()
    if not reason:
        raise Refused("Say why before cancelling.")
    if row.done_at is None:
        audited_update(
            user,
            [row],
            {"done_at": timezone.now(), "outcome": f"{CANCELLED}{reason}"},
            action="rework:cancel",
            reason=reason,
        )
        if row.record_type == "candidate_link":
            link = CandidateLink.objects.filter(pk=row.record_id).first()
            if link is not None and link.status == "refetch":
                audited_update(
                    user,
                    [link],
                    {"status": "extracted"},
                    action="rework:cancel",
                    reason=reason,
                )
        return
    if row.outcome != ABANDONED:
        raise Refused("That work is already finished.")
    audited_update(
        user,
        [row],
        {"outcome": f"{DISMISSED}{reason} (gave up after {MAX_TRIES} tries)"},
        action="rework:dismiss",
        reason=reason,
    )


def retry(user, row, reason: str):
    """Ask for the work again, with a fresh set of tries.

    A new row, not the old one reset: the old row is the record of three
    failed tries and stays as it was, its outcome noting the retry. A link
    whose story exists goes back to `refetch`, the status a re-fetch is
    served from; a link with no story yet is served from `article`.
    """
    from review.dispositions import _owe_a_fetch
    from review.services import audited_update

    reason = (reason or "").strip()
    if not reason:
        raise Refused("Say why before retrying.")
    if row.done_at is None or row.outcome != ABANDONED:
        raise Refused("Only work that gave up can be retried.")
    if row.record_type != "candidate_link":
        raise Refused("Only a fetch can be retried here.")
    link = CandidateLink.objects.filter(pk=row.record_id).first()
    if link is None:
        raise Refused("That link no longer exists.")
    has_story = Article.objects.filter(candidate_link_id=link.id).exists()
    wanted = "refetch" if has_story else "article"
    if link.status != wanted:
        audited_update(
            user, [link], {"status": wanted}, action="rework:retry", reason=reason
        )
    audited_update(
        user,
        [row],
        {"outcome": f"{RETRIED}{reason} (gave up after {MAX_TRIES} tries)"},
        action="rework:retry",
        reason=reason,
    )
    _owe_a_fetch(link, user=user, reason=f"retried: {reason}")
