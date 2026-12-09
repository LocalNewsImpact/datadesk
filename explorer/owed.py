"""Work a person asked for that no crawler stage will serve, and closing it.

A rework row (`pipeline_rework`) is how a decision reaches the crawler while
the pipeline is suspended: housekeeping serves only flagged records. The work
queue still hands out only links on an active source that it can fetch, so a
row whose source is paused or retired, or needs a login nobody stored, stays
open for ever and keeps counting as owed (crawler `rework.unservable`).

Most of the time the remedy is the source -- resume it (review/paused_sources),
store the login -- and the row is then served. Sometimes the work is no longer
wanted, and until now only the crawler could close a row. The console is the
crawler's control plane (decided 2026-12-09), so a person closes one here,
with a reason, and the row records that a person closed it: `done_at` set,
`outcome` "closed in datadesk: <reason>". Closed rather than deleted, like
every row the crawler closes, so "what happened to this work" stays a
question with an answer.
"""

from __future__ import annotations

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from explorer.models import CandidateLink, PipelineRework, Source
from explorer.scoping import narrow
from review.services import audited_update

#: Prefix of the outcome a person's close writes, so a reader of the table
#: can tell it from the outcomes the crawler's stages write.
CLOSED_PREFIX = "closed in datadesk: "

#: Why the work queue will not serve a link, in the crawler's own words
#: (src/pipeline/rework.py `unservable`).
NO_SOURCE = "link has no source"
NEEDS_LOGIN = "needs a login and has no credentials"


class Refused(ValueError):
    """A close this module will not carry out; the message is for people."""


def _unservable_sources():
    """Sources whose links the work queue will not hand out."""
    return Source.objects.filter(
        Q(status__isnull=True)
        | ~Q(status="active")
        | Q(requires_login=True)
        & (Q(auth_type__isnull=True) | Q(auth_secret_name__isnull=True))
    )


def why_not_served(source) -> str:
    """The reason, as the crawler states it."""
    if source is None:
        return NO_SOURCE
    if source.status != "active":
        return f"source {source.status or 'has no status'}"
    return NEEDS_LOGIN


def owed(user, privilege):
    """Open link rows no stage will serve, on sources this person may see.

    Each row carries `link` (its candidate link, with `source`) and
    `why` (the crawler's reason).
    """
    links = narrow(
        CandidateLink.objects.select_related("source"),
        user,
        privilege,
        source_path="source_id",
    )
    unserved = links.filter(
        Q(source__isnull=True) | Q(source__in=_unservable_sources())
    )
    rows = list(
        PipelineRework.objects.filter(
            done_at__isnull=True,
            record_type="candidate_link",
        )
        .filter(Exists(unserved.filter(id=OuterRef("record_id"))))
        .order_by("requested_at")
    )
    by_id = {
        link.id: link for link in unserved.filter(id__in=[r.record_id for r in rows])
    }
    for row in rows:
        row.link = by_id.get(row.record_id)
        row.why = why_not_served(row.link.source if row.link else None)
    return rows


def reachable(user, privilege, row_id):
    """The open row, if this person may close it; otherwise None."""
    for row in owed(user, privilege):
        if str(row.id) == str(row_id):
            return row
    return None


def close(user, row, reason: str):
    """Close an open row with a reason, in the audit log."""
    reason = (reason or "").strip()
    if row.done_at is not None:
        raise Refused("That work is already closed.")
    if not reason:
        raise Refused("Say why the work is no longer wanted before closing it.")
    audited_update(
        user,
        [row],
        {"done_at": timezone.now(), "outcome": f"{CLOSED_PREFIX}{reason}"},
        action="rework:close",
        reason=reason,
    )
