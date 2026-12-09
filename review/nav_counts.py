"""How much is waiting in each review queue, for the bar's dataset and dates.

The review nav shows "(nn)" beside each queue (requested 2026-12-09), for
the dataset and dates in the bar every page shares (explorer/scope.py) and
only the records this person may act on. Each number is what the queue's
own page would show as left to answer on its landing view -- counted from
the same querysets, so the nav and the page cannot disagree.

NEVER IN THE PAGE. One dataset's extraction count is up to 11 seconds
against production (review/todo.py). The nav draws at once and asks
`/review/counts/` afterwards; the answer is cached for 15 minutes per set
of grants, dataset and dates (decided 2026-12-09), so a second person with
the same access, or the same person on the next page, pays nothing.
"""

from __future__ import annotations

import hashlib
import logging

from django.core.cache import cache
from django.db import DatabaseError

LOG = logging.getLogger(__name__)

CACHE_SECONDS = 15 * 60

#: The queues counted, by the route name the nav links to.
QUEUES = (
    "review:proposals",
    "review:discovery",
    "review:queue",
    "review:geography",
    "review:bylines",
    "review:sent_back",
)


def _grants_key(user) -> str:
    """What this person may write, as a cache key part. Two people with
    the same grants see the same counts and share the entry."""
    from accounts.privileges import WRITE
    from explorer.scoping import ALL_SCOPES, scopes_for

    scopes = scopes_for(user, WRITE)
    if scopes is ALL_SCOPES:
        return "all"
    return hashlib.sha256(",".join(sorted(scopes or ())).encode()).hexdigest()[:16]


def _extraction(user, selected, params):
    from review import queue as review_queue

    with review_queue.hash_joins_for_the_queue():
        return review_queue.queued(params, user).count()


def _proposals(user, selected, params):
    from django.db.models import F

    from review.models import ChangeProposal
    from review.views import _within_reach

    qs = _within_reach(
        ChangeProposal.objects.filter(target="sources", state=ChangeProposal.PENDING),
        user,
    ).exclude(proposed_value=F("current_value"), flag="value_disputed")
    if selected.dataset:
        qs = qs.filter(dataset=selected.dataset)
    return qs.count()


def _discovery(user, selected, params):
    from explorer.models import Dataset
    from review import discovery
    from review.views import _decided_candidate_links, _discovery_rows, _subject_of

    # What is waiting: never older than the queue's MAX_AGE_DAYS, as on
    # the page.
    start, end = discovery.waiting_window(
        *discovery.window_for(params, default_days=discovery.MAX_AGE_DAYS)
    )
    dataset = ""
    if selected.dataset:
        dataset = (
            Dataset.objects.filter(slug=selected.dataset)
            .values_list("id", flat=True)
            .first()
            or ""
        )
    rows = []
    for key, _label, _description in discovery.STRATA:
        drawn, _size, _p = _discovery_rows(key, start, end, dataset, user)
        rows.extend(drawn)
    answered = _decided_candidate_links(rows)
    return sum(1 for row in rows if _subject_of(row) not in answered)


def _geography(user, selected, params):
    from accounts.privileges import WRITE
    from explorer.scoping import narrow
    from review import discovery, geography
    from review.views import _decided_articles

    start, end = discovery.window_for(params)
    candidates = narrow(
        geography.needs_geography(
            dataset=selected.dataset or None, since=start, until=end
        ),
        user,
        WRITE,
    ).only("id")
    rows = list(candidates)
    answered = _decided_articles(rows)
    return sum(1 for a in rows if str(a.id) not in answered)


def _bylines(user, selected, params):
    from accounts.privileges import WRITE
    from explorer.scoping import datasets_for
    from review import bylines

    datasets = datasets_for(user, WRITE)
    if selected.dataset:
        datasets = datasets.filter(slug=selected.dataset)
    return sum(
        count
        for dataset in datasets
        for _signal, _label, count in bylines.signal_counts(dataset.id)
    )


def _sent_back(user, selected, params):
    from review import sent_back

    return sent_back.open_count(user, selected)


COUNTERS = {
    "review:proposals": _proposals,
    "review:discovery": _discovery,
    "review:queue": _extraction,
    "review:geography": _geography,
    "review:bylines": _bylines,
    "review:sent_back": _sent_back,
}


def counts_for(request) -> dict[str, int | None]:
    """{route name: count} for this person and the bar's selection.

    A queue whose count fails is None and the nav shows nothing for it,
    rather than the whole answer failing or a wrong zero.
    """
    from explorer import scope

    selected = scope.current(request)
    params = scope.params(request)
    key = "review.navcounts.{}.{}".format(
        _grants_key(request.user),
        hashlib.sha256(repr(sorted(selected.as_dict().items())).encode()).hexdigest()[
            :16
        ],
    )

    def fetch():
        out = {}
        for name in QUEUES:
            try:
                out[name] = COUNTERS[name](request.user, selected, params)
            except DatabaseError:
                LOG.warning("nav count for %s failed", name, exc_info=True)
                out[name] = None
        return out

    return cache.get_or_set(key, fetch, CACHE_SECONDS)
