"""Paused publishers: what they hold, and resuming or pausing one.

The console is the crawler's control plane (decided 2026-12-09). Since
crawler #790 a publisher that refuses the crawler -- a challenge page, an
HTTP 403 wall -- pauses its SOURCE: `sources.status = 'paused'` with
`paused_at` and `paused_reason`. Every stage serves only active sources, so
the pause holds the publisher's links and their open rework rows, and the
30-day expiry leaves them alone while it stands (crawler #794).

Only a person can say a refusal is over, and until this module there was no
way to say it but hand-written SQL: the pause was a dead end. So the
extraction review queue lists every paused publisher a reviewer can act on,
with why and since when and what it is holding, and resumes one.

Resume writes `status = 'active'` and clears the date and the reason. The
audit entry keeps what they were, which is the record of the pause.

A retired source is not paused and is not resumed here: retirement is the
registry's decision (sources, registry and datadesk stay in sync).
"""

from __future__ import annotations

from django.db.models import Count, F, IntegerField, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from accounts.privileges import WRITE
from explorer.models import CandidateLink, PipelineRework, Source
from explorer.scoping import narrow
from review.services import audited_update

PAUSED = "paused"
ACTIVE = "active"

#: The two verbs, and the audit action each writes.
RESUME = "resume"
PAUSE = "pause"
ACTIONS = {RESUME: "source:resume", PAUSE: "source:pause"}


class Refused(ValueError):
    """A request this module will not carry out; the message is for people."""


#: Link statuses a stage would serve if the source were active.
WAITING_LINK_STATUSES = ("article", "discovered")


def _correlated_count(queryset, group_by: str):
    """`count(*)` of a queryset correlated to the outer source, as a column.

    Grouped by a column that is constant within the correlation, so the
    subquery returns one row; Coalesce makes "none" a 0, not a NULL.
    """
    return Coalesce(
        Subquery(
            queryset.order_by()
            .values(group_by)
            .annotate(n=Count("pk"))
            .values("n")[:1],
            output_field=IntegerField(),
        ),
        0,
    )


def paused(user):
    """Every paused source this person may act on, newest pause first.

    Each carries `held_rows` -- open rework rows on its links, work a person
    already asked for -- and `waiting_links`, its links at `article` or
    `discovered` that no stage will serve while the pause stands.
    """
    waiting = CandidateLink.objects.filter(
        source_id=OuterRef("pk"), status__in=WAITING_LINK_STATUSES
    )
    held = PipelineRework.objects.filter(
        done_at__isnull=True,
        record_type="candidate_link",
        record_id__in=CandidateLink.objects.filter(
            source_id=OuterRef(OuterRef("pk"))
        ).values("id"),
    )
    qs = narrow(Source.objects.filter(status=PAUSED), user, WRITE, source_path="id")
    return qs.annotate(
        waiting_links=_correlated_count(waiting, "source_id"),
        held_rows=_correlated_count(held, "record_type"),
    ).order_by(F("paused_at").desc(nulls_last=True), "canonical_name")


def reachable(user, source_id):
    """The source, if this person may act on it; otherwise None."""
    return narrow(
        Source.objects.filter(pk=source_id), user, WRITE, source_path="id"
    ).first()


def resume(user, source, reason: str):
    """Put a paused source back to work. The reason is required."""
    reason = (reason or "").strip()
    if source.status != PAUSED:
        raise Refused(f"{source.canonical_name or source.host} is not paused.")
    if not reason:
        raise Refused("Say why the refusal is over before resuming.")
    audited_update(
        user,
        [source],
        {"status": ACTIVE, "paused_at": None, "paused_reason": None},
        action=ACTIONS[RESUME],
        reason=reason,
    )


def pause(user, source, reason: str):
    """Hold a source: no stage serves it and nothing of it expires."""
    reason = (reason or "").strip()
    if source.status not in (None, ACTIVE):
        raise Refused(
            f"{source.canonical_name or source.host} is {source.status}, not active."
        )
    if not reason:
        raise Refused("Say why before pausing.")
    audited_update(
        user,
        [source],
        {"status": PAUSED, "paused_at": timezone.now(), "paused_reason": reason},
        action=ACTIONS[PAUSE],
        reason=reason,
    )
