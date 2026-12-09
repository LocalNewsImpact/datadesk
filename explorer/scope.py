"""One dataset and one date range for every page, kept per person.

Each page used to carry its own dataset select and its own date window, and
they disagreed: the extraction queue opened on the last 30 days, discovery
and geography on March 2026, Articles on everything; discovery keyed
datasets by id where every other page used the slug; two pages offered
datasets the person could not open and answered a choice with a 403. A
reviewer moving from one queue to the next re-chose both every time.

Now there is one selection, in the session, set from the bar under the
header (`templates/_scope_bar.html`) and read by every page through
`params(request)`. The per-page selects are gone.

WHAT THE DATES MEAN (decided 2026-12-09). A story is dated by its publish
date, and by when it was captured where it has none -- the undated rows are
often the ones a queue exists for. A link nobody has fetched has no publish
date, so discovery dates a link by when it was found. Pages with nothing to
date (proposals, paywalls, bylines, costs) say so instead of pretending.

A link that carries `?dataset=` or `?days=` -- the landing page's to-do
links, a link somebody pasted -- still works: it sets the selection, which
then sticks like one chosen from the bar.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.http import QueryDict
from django.utils import timezone

SESSION_KEY = "datadesk_scope"
KEYS = ("dataset", "days", "since", "until")

#: The windows, and what the bar says for each. Same values the extraction
#: queue has always used, so its links and its helpers keep working.
WINDOWS = (
    ("30", "Last 30 days"),
    ("90", "Last 90 days"),
    ("365", "Last year"),
    ("all", "Everything"),
    ("custom", "Custom…"),
)
DEFAULT_DAYS = "30"
CUSTOM = "custom"
ALL = "all"


def _date(value) -> date | None:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


@dataclass(frozen=True)
class Scope:
    dataset: str = ""
    days: str = DEFAULT_DAYS
    since: str = ""
    until: str = ""

    def as_dict(self) -> dict:
        return {key: getattr(self, key) for key in KEYS}

    def bounds(self) -> tuple[datetime | None, datetime | None]:
        """The range as aware datetimes, end exclusive; None is unbounded."""
        if self.days == ALL:
            return None, None
        if self.days == CUSTOM:
            start, end = _date(self.since), _date(self.until)
            tz = timezone.get_current_timezone()
            return (
                datetime.combine(start, time.min, tz) if start else None,
                (
                    datetime.combine(end + timedelta(days=1), time.min, tz)
                    if end
                    else None
                ),
            )
        return timezone.now() - timedelta(days=int(self.days)), None

    def describe(self) -> str:
        if self.days == CUSTOM:
            return f"{self.since or 'the start'} to {self.until or 'now'}"
        return dict(WINDOWS)[self.days]


def _clean(raw: dict, allowed: set[str] | None) -> Scope:
    dataset = (raw.get("dataset") or "").strip()
    if allowed is not None and dataset not in allowed:
        dataset = ""
    days = (raw.get("days") or DEFAULT_DAYS).strip()
    if days not in dict(WINDOWS):
        days = DEFAULT_DAYS
    since = raw.get("since") or ""
    until = raw.get("until") or ""
    since = since if _date(since) else ""
    until = until if _date(until) else ""
    if days == CUSTOM and not (since or until):
        # A custom range with neither end is the whole corpus by accident;
        # restored on a later visit it cost the queue 254 seconds once.
        days = DEFAULT_DAYS
    if days != CUSTOM:
        since = until = ""
    return Scope(dataset=dataset, days=days, since=since, until=until)


#: How long the bar's dataset list is kept for a person. It is on every
#: page, and a query on every page for a list that changes when a grant
#: does is a query too many; a new grant shows within five minutes.
CHOICES_SECONDS = 300


def choices(user):
    """The datasets the bar offers, as (slug, label): the ones this person
    may read."""
    from django.core.cache import cache
    from django.db import DatabaseError

    from accounts.privileges import READ
    from explorer.scoping import datasets_for

    def fetch():
        return [
            (d.slug, d.label or d.slug)
            for d in datasets_for(user, READ).only("slug", "label")
        ]

    try:
        return cache.get_or_set(f"scope.choices.{user.pk}", fetch, CHOICES_SECONDS)
    except DatabaseError:  # crawler database not reachable
        return []


def _allowed_slugs(user) -> set[str] | None:
    """The dataset slugs this person may read; None means every one."""
    from accounts.privileges import READ
    from explorer.scoping import ALL_SCOPES, scopes_for

    scopes = scopes_for(user, READ)
    if scopes is ALL_SCOPES:
        return None
    return set(scopes or ())


def current(request) -> Scope:
    """This person's selection, as stored, checked against their grants."""
    cached = getattr(request, "_datadesk_scope", None)
    if cached is not None:
        return cached
    user = getattr(request, "user", None)
    stored = request.session.get(SESSION_KEY, {}) if hasattr(request, "session") else {}
    allowed = _allowed_slugs(user) if user and user.is_authenticated else set()
    scope = _clean(stored, allowed)
    request._datadesk_scope = scope
    return scope


def remember(request, raw) -> Scope:
    """Store a new selection (from the bar, or a link's query string)."""
    user = request.user
    allowed = _allowed_slugs(user) if user.is_authenticated else set()
    stored = dict(request.session.get(SESSION_KEY, {}))
    stored.update({key: raw.get(key, "") for key in KEYS if key in raw})
    scope = _clean(stored, allowed)
    request.session[SESSION_KEY] = scope.as_dict()
    request._datadesk_scope = scope
    return scope


def params(request) -> QueryDict:
    """The request's query string with the selection written over it.

    What a page passes to its filters in place of `request.GET`: its own
    keys as the person set them, and the dataset and dates from the bar.
    """
    out = request.GET.copy()
    for key, value in current(request).as_dict().items():
        out[key] = value
    return out


class ScopeMiddleware:
    """A link carrying the selection sets it, then reads as any other visit."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (
            request.method == "GET"
            and user is not None
            and user.is_authenticated
            and any(key in request.GET for key in KEYS)
        ):
            remember(request, request.GET)
        return self.get_response(request)


#: Where the bar is shown: the pages that read it, and no others. A bar on
#: the schema page or the audit log would offer a choice that changes
#: nothing. Visuals carry their own dataset and dates inside each saved
#: spec, and the landing page lists every dataset's to-do at once.
PAGES = (
    "/review/queue/",
    "/review/discovery/",
    "/review/geography/",
    "/review/proposals/",
    "/review/bylines/",
    "/review/bylines/report/",
    "/review/paywalls/",
    "/review/sent-back/",
    "/explorer/articles/",
    "/explorer/enrichment/",
    "/explorer/sources/",
    "/explorer/processing/",
)


def context(request):
    """Template context for the bar, on the pages that read it."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    if request.path not in PAGES:
        return {"scope": current(request)}
    return {
        "show_scope_bar": True,
        "scope": current(request),
        "scope_datasets": choices(user),
        "scope_windows": WINDOWS,
    }
