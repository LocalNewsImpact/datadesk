"""Suggestions to a dataset's source list from the public (docs/PUBLIC_SUGGESTIONS.md).

A suggestion form is a link -- `/suggest/<uuid>/` -- made for one dataset and
reached from one page: the report or site that invites readers to say which
newsroom is missing or wrong. What a reader sends lands in the review queue
as `ChangeProposal` rows, the same rows the signed-in "propose a change" and
"report a publisher" forms write, so a reviewer decides it where every other
proposal is decided. Nothing a reader sends writes to `sources`.

A public form is a target. Each of these turns away a different kind of
traffic, and none is enough alone:

- the referring page: the form opens only from the page it was made for, and
  only that page may frame it;
- a signed ticket from that opening, so a post has to follow a page view,
  and not within a few seconds of it;
- a field no person sees, which a form-filling script fills;
- Cloudflare Turnstile, checked on the server -- and with no key configured
  the form takes nothing, rather than everything;
- a daily cap per form and per address, so a script that passes all of the
  above still cannot bury the queue.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.parse
import urllib.request
import uuid as uuid_lib

from django.conf import settings
from django.core import signing
from django.db import models
from django.utils import timezone

#: A post sooner than this after the page was served is a script's.
MIN_SECONDS = 3
#: A ticket older than this is a page left open overnight: reload it.
MAX_SECONDS = 2 * 60 * 60
SALT = "review.suggestions"
TURNSTILE_VERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
#: The field no person sees. Named like one a script would want to fill.
HONEYPOT = "homepage"


class SuggestionForm(models.Model):
    """One public link: which dataset, from which page, how much a day."""

    uuid = models.UUIDField(default=uuid_lib.uuid4, unique=True, editable=False)
    dataset = models.CharField(max_length=100)
    # The one page the form is reached from and framed by.
    referrer_url = models.URLField(max_length=500)
    # A link printed in a PDF or scanned from a QR code arrives with no
    # Referer. Such a link opens directly; every other check still applies.
    direct_visits = models.BooleanField(default=False)
    daily_limit = models.PositiveIntegerField(default=50)
    per_address_daily_limit = models.PositiveIntegerField(default=5)
    # What the reader is told, set per link: a report's form is titled for
    # the report. Empty: the defaults below, named for the dataset.
    headline = models.CharField(max_length=200, blank=True, default="")
    intro = models.TextField(blank=True, default="")
    thanks = models.TextField(blank=True, default="")
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["dataset", "-created_at"]

    def __str__(self):
        return f"{self.dataset} from {self.referrer_url}"


#: The wording a link shows when it sets none of its own.
DEFAULT_HEADLINE = "Suggest a newsroom for {dataset}"
DEFAULT_INTRO = (
    "Tell us about a local newsroom missing from the list, or one we have "
    "wrong. Give its website; we match it to the list ourselves."
)
DEFAULT_THANKS = (
    "Thank you. A reviewer reads every suggestion and may write to you at "
    "the address you gave. Nothing changes in the list until they have "
    "checked it."
)
#: The wording fields, as the manage page posts them.
WORDING = ("headline", "intro", "thanks")


def wording(form, dataset_label):
    """{headline, intro, thanks} for a link: its own, or the defaults."""
    return {
        "headline": form.headline or DEFAULT_HEADLINE.format(dataset=dataset_label),
        "intro": form.intro or DEFAULT_INTRO,
        "thanks": form.thanks or DEFAULT_THANKS,
    }


class SuggestionReceipt(models.Model):
    """One accepted submission: what the daily caps count."""

    form = models.ForeignKey(
        SuggestionForm, on_delete=models.CASCADE, related_name="receipts"
    )
    submission = models.UUIDField(db_index=True)
    # A keyed hash, so the caps can count an address without keeping it.
    address_hash = models.CharField(max_length=64, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)


# --- the referring page ------------------------------------------------------


def _origin(parts):
    return f"{parts.scheme}://{parts.netloc}".lower()


def referred(form, referer):
    """Whether a page view came from the form's page.

    The origin must be the page's. A browser sends only the origin to
    another site unless the page asks otherwise (`referrerpolicy`), so the
    path is compared when it is there and not required when it is not; the
    frame-ancestors header is what holds an embed to the exact page.
    """
    if not referer:
        return False
    allowed = urllib.parse.urlsplit(form.referrer_url)
    came = urllib.parse.urlsplit(referer)
    if _origin(came) != _origin(allowed):
        return False
    path = came.path.rstrip("/")
    return not path or path == allowed.path.rstrip("/")


def frame_ancestors(form):
    """The CSP header value that lets only the form's page frame it."""
    return f"frame-ancestors {form.referrer_url}"


# --- the ticket --------------------------------------------------------------


def ticket(form, now=None):
    """Signed when the page is served; a post must carry it back."""
    return signing.dumps(
        {"f": str(form.uuid), "t": int(now if now is not None else time.time())},
        salt=SALT,
    )


def ticket_problem(form, value, now=None):
    """Why a ticket is not good for a post, or "" when it is."""
    now = now if now is not None else time.time()
    try:
        data = signing.loads(value or "", salt=SALT, max_age=MAX_SECONDS)
    except signing.SignatureExpired:
        return "This page was open too long. Reload it and send again."
    except signing.BadSignature:
        return "Open this form from the page that links to it."
    if data.get("f") != str(form.uuid):
        return "Open this form from the page that links to it."
    if now - data.get("t", 0) < MIN_SECONDS:
        return "That was sent too quickly. Wait a moment and send again."
    return ""


# --- Turnstile ---------------------------------------------------------------


def turnstile_configured():
    return bool(settings.TURNSTILE_SITE_KEY and settings.TURNSTILE_SECRET_KEY)


def turnstile_passed(response, address):
    """Cloudflare's answer for the widget's token. No key, no pass."""
    if not (turnstile_configured() and response):
        return False
    body = urllib.parse.urlencode(
        {
            "secret": settings.TURNSTILE_SECRET_KEY,
            "response": response,
            "remoteip": address,
        }
    ).encode()
    try:
        with urllib.request.urlopen(TURNSTILE_VERIFY, data=body, timeout=8) as r:
            return bool(json.load(r).get("success"))
    except (OSError, ValueError):
        return False


# --- the caps ----------------------------------------------------------------


def client_address(request):
    """The reader's address: Cloud Run's front end puts it first."""
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (forwarded.split(",")[0] if forwarded else "").strip() or request.META.get(
        "REMOTE_ADDR", ""
    )


def address_hash(address):
    return hashlib.sha256(f"{settings.SECRET_KEY}:{address}".encode()).hexdigest()


def over_cap(form, hashed, now=None):
    """Why the caps refuse another submission today, or ""."""
    since = (now or timezone.now()) - timezone.timedelta(days=1)
    today = form.receipts.filter(created_at__gte=since)
    if today.count() >= form.daily_limit:
        return "This form has taken all it can today. Try again tomorrow."
    if today.filter(address_hash=hashed).count() >= form.per_address_daily_limit:
        return "That is as many as one person can send in a day."
    return ""


# --- what the reader sends ---------------------------------------------------

#: The fields a reader may give, as the signed-in forms name them.
FIELDS = (
    "canonical_name",
    "host",
    "city",
    "county",
    "state",
    "owner",
    "type",
    "meta.address1",
    "meta.frequency",
)
#: A field the form posts under a plainer name than the schema's key.
POSTED = {"meta.address1": "address", "meta.frequency": "frequency"}
#: The longest a field may be. A name, a host and a county are short; a
#: field that is not is somebody pasting a page into it.
MAX_FIELD = 300
#: What a correction can change: the fields a source record carries. State
#: is asked of a new publisher only; a record has none to correct.
REVISABLE = (
    "canonical_name",
    "city",
    "county",
    "owner",
    "type",
    "meta.address1",
    "meta.frequency",
)
MAX_TEXT = 4000
#: What a reader may say happened to a newsroom, in the outlet events' own
#: words (docs/OUTLET_EVENTS.md). The form records no event: what the reader
#: says is carried to the reviewer, who records it with its evidence.
EVENTS = (
    ("sold", "Sold"),
    ("merged", "Merged"),
    ("closed", "Closed"),
    ("launched", "Launched"),
    ("renamed", "Renamed"),
)
#: No Missouri newspaper is older than 1808; a year before it is a typo.
FIRST_EVENT_YEAR = 1800


def event_note(event, year):
    """The line a reviewer reads for an ownership event, or ""."""
    if not event:
        return ""
    label = dict(EVENTS).get(event, event)
    when = f", {year}" if year else ""
    return f"Ownership event: {label}{when}."


def host_of(text):
    """A website as a host: no scheme, path, port or case."""
    text = (text or "").strip().lower()
    if "//" not in text:
        text = f"//{text}"
    host = urllib.parse.urlsplit(text).hostname or ""
    return host.strip(".")


def match_source(dataset_slug, host):
    """(source, in this dataset) for a host, or (None, False)."""
    from explorer.models import DatasetSource, Source

    bare = host.removeprefix("www.")
    candidates = list(
        Source.objects.using("crawler").filter(
            host_norm__in={host, bare, f"www.{bare}"}
        )
    )
    if not candidates:
        return None, False
    ids = set(
        DatasetSource.objects.using("crawler")
        .filter(dataset__slug=dataset_slug, source_id__in=[s.pk for s in candidates])
        .values_list("source_id", flat=True)
    )
    for s in candidates:
        if s.pk in ids:
            return s, True
    return candidates[0], False


def proposals_for(form, values, submitter, citation, detail, submission):
    """The ChangeProposal rows a submission makes, unsaved.

    A website the dataset has is a correction: one row per field the reader
    gave a different value for, or one report row with no field when they
    only said what is wrong. A website it does not have is a new publisher,
    grouped by the submission. A website some other dataset has is a report
    for the reviewer: the record exists, it is not in this list.

    Raises ValueError, in words for the reader, for a submission that would
    make no decision: a new publisher with no name, or a correction that
    changes nothing and says nothing.
    """
    from datasets.schema import read
    from review.proposals import ChangeProposal

    source, here = match_source(form.dataset, values["host"])
    if source is None and not values["canonical_name"]:
        raise ValueError("Give the newsroom's name.")
    common = {
        "target": "sources",
        "submission": submission,
        "dataset": form.dataset,
        "origin": "public",
        "citation": citation,
        "detail": detail,
        "submitter_name": submitter["name"],
        "submitter_email": submitter["email"],
        "state": ChangeProposal.PENDING,
    }

    if source is None:
        return [
            ChangeProposal(
                record_id="",
                record_label=values["canonical_name"],
                field=field,
                current_value="",
                proposed_value=value,
                flag="no_match",
                **common,
            )
            for field, value in values.items()
            if value
        ]
    label = source.canonical_name or source.host
    if not here:
        return [
            ChangeProposal(
                record_id=source.pk,
                record_label=label,
                field="",
                flag="reported",
                **{
                    **common,
                    "detail": (
                        f"Suggested for {form.dataset}, which does not list "
                        f"this source. {detail}"
                    ).strip(),
                },
            )
        ]
    changed = {
        f: v for f, v in values.items() if f in REVISABLE and v and v != read(source, f)
    }
    if not changed:
        if not detail:
            raise ValueError("Say what should change.")
        return [
            ChangeProposal(
                record_id=source.pk,
                record_label=label,
                field="",
                flag="reported",
                **common,
            )
        ]
    return [
        ChangeProposal(
            record_id=source.pk,
            record_label=label,
            field=field,
            current_value=read(source, field),
            proposed_value=value,
            flag="reported",
            **common,
        )
        for field, value in changed.items()
    ]
