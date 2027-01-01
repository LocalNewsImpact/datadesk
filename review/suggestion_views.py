"""The public suggestion form and the page that makes its links.

docs/PUBLIC_SUGGESTIONS.md. The checks themselves are in review/suggestions.py;
this is the order they are asked in and what a reader is told.
"""

from __future__ import annotations

import uuid as uuid_lib

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt

from accounts.decorators import requires
from accounts.privileges import WRITE
from datasets.publishers import PUBLISHER_FREQUENCIES, PUBLISHER_KINDS
from review import suggestions as s

TEMPLATE = "review/suggest.html"
#: The medium choices, as the corpus spells them.
MEDIA = [(spelling, label) for _k, label, spelling, _c in PUBLISHER_KINDS if spelling]
#: How often it publishes: the answers the corpus has one spelling for.
FREQUENCIES = [
    (spelling, label) for _k, label, spelling, _c in PUBLISHER_FREQUENCIES if spelling
]


def _dataset_label(slug):
    from explorer.models import Dataset

    d = Dataset.objects.using("crawler").filter(slug=slug).first()
    return d.label if d else slug


def _page(request, form, status=200, **context):
    label = _dataset_label(form.dataset)
    context = {
        "form": form,
        "dataset_label": label,
        "words": s.wording(form, label),
        "site_key": s.settings.TURNSTILE_SITE_KEY,
        "configured": s.turnstile_configured(),
        "media": MEDIA,
        "frequencies": FREQUENCIES,
        "events": s.EVENTS,
        "honeypot": s.HONEYPOT,
        **context,
    }
    response = render(request, TEMPLATE, context, status=status)
    response["Content-Security-Policy"] = s.frame_ancestors(form)
    # The reader's own page is not told what was typed here.
    response["Referrer-Policy"] = "same-origin"
    return response


def _read(post):
    """(values, submitter, citation, detail, errors, event) from a posted form.

    `event` is {event, event_year} as posted, for showing the form again; what
    it says is already the first line of `detail`.
    """
    from datasets.schema import BY_KEY, check

    values = {f: (post.get(s.POSTED.get(f, f)) or "").strip() for f in s.FIELDS}
    values["host"] = s.host_of(values["host"])
    values["state"] = values["state"].upper()[:2]
    submitter = {
        "name": (post.get("submitter_name") or "").strip(),
        "email": (post.get("submitter_email") or "").strip(),
    }
    citation = (post.get("citation") or "").strip()
    detail = (post.get("detail") or "").strip()
    event = {
        "event": (post.get("event") or "").strip(),
        "event_year": (post.get("event_year") or "").strip(),
    }

    errors = []
    if not values["host"] or "." not in values["host"]:
        errors.append("Give the newsroom's website, e.g. example-news.com.")
    if any(len(v) > s.MAX_FIELD for v in (*values.values(), *submitter.values())):
        errors.append(f"Keep each field under {s.MAX_FIELD} characters.")
    if len(citation) > s.MAX_TEXT or len(detail) > s.MAX_TEXT:
        errors.append(f"Keep each box under {s.MAX_TEXT} characters.")
    if values["type"] and values["type"] not in {m for m, _ in MEDIA}:
        errors.append("Choose the newsroom type from the list.")
    if values["meta.frequency"] and values["meta.frequency"] not in {
        f for f, _ in FREQUENCIES
    }:
        errors.append("Choose how often it publishes from the list.")
    if not check(BY_KEY["meta.address1"], values["meta.address1"])[0]:
        errors.append("Give the street address as a number and a street.")
    if event["event"] and event["event"] not in dict(s.EVENTS):
        errors.append("Choose the ownership event from the list.")
    year = event["event_year"]
    if year and not event["event"]:
        errors.append("Say which ownership event the year is for.")
    elif year and not (
        year.isdigit() and s.FIRST_EVENT_YEAR <= int(year) <= timezone.localdate().year
    ):
        errors.append("Give the year of the event as four digits.")
    elif event["event"]:
        # Carried to the reviewer with everything else the reader said.
        detail = f"{s.event_note(event['event'], year)} {detail}".strip()
    if not submitter["name"]:
        errors.append("Give your name.")
    try:
        validate_email(submitter["email"])
    except ValidationError:
        errors.append("Give an email address a reviewer can reply to.")
    if not citation:
        errors.append("Say how you know: a link, a masthead, a call.")
    return values, submitter, citation, detail, errors, event


@csrf_exempt  # Framed on another site, the CSRF cookie is not sent; the
# signed ticket is what ties a post to a page view (review/suggestions.py).
@xframe_options_exempt  # The CSP header names the one page that may frame it.
def suggest(request, token):
    """A reader's suggestion: a newsroom missing from the list, or one wrong."""
    form = s.SuggestionForm.objects.filter(uuid=token, active=True).first()
    if form is None:
        raise Http404

    if request.method != "POST":
        if not form.direct_visits and not s.referred(
            form, request.META.get("HTTP_REFERER", "")
        ):
            # The form is shown, so a reader sees what it asks, and cannot be
            # sent from here: it points them at the page it is sent from.
            return _page(request, form, status=403, refused=True, values={})
        return _page(request, form, ticket=s.ticket(form), values={})

    post = request.POST
    problem = s.ticket_problem(form, post.get("ticket"))
    if problem:
        return _page(request, form, status=400, errors=[problem], values={})
    if post.get(s.HONEYPOT):
        # Told it worked, so a script has nothing to learn from the answer.
        return _page(request, form, sent=True)

    values, submitter, citation, detail, errors, event = _read(post)
    address = s.client_address(request)
    hashed = s.address_hash(address)
    if not errors:
        cap = s.over_cap(form, hashed)
        if cap:
            errors.append(cap)
    if not errors and not s.turnstile_passed(
        post.get("cf-turnstile-response", ""), address
    ):
        errors.append("The check that you are a person did not pass. Try again.")

    rows = []
    if not errors:
        submission = uuid_lib.uuid4()
        try:
            rows = s.proposals_for(
                form, values, submitter, citation, detail, submission
            )
        except ValueError as exc:
            errors.append(str(exc))
    if errors:
        return _page(
            request,
            form,
            status=400,
            errors=errors,
            # Under the names the form posts, so each box shows what was typed.
            values={
                **{s.POSTED.get(f, f): v for f, v in values.items()},
                **{f"submitter_{k}": v for k, v in submitter.items()},
                **event,
            },
            citation=citation,
            detail=(post.get("detail") or "").strip(),
            ticket=s.ticket(form),
        )

    from review.proposals import ChangeProposal

    ChangeProposal.objects.bulk_create(rows)
    s.SuggestionReceipt.objects.create(
        form=form, submission=rows[0].submission, address_hash=hashed
    )
    return _page(request, form, sent=True)


def _posted_wording(post, errors):
    """{headline, intro, thanks} as posted; empty keeps the default."""
    words = {f: (post.get(f) or "").strip() for f in s.WORDING}
    if len(words["headline"]) > 200:
        errors.append("Keep the headline under 200 characters.")
    if any(len(words[f]) > s.MAX_TEXT for f in ("intro", "thanks")):
        errors.append(f"Keep the introduction and thanks under {s.MAX_TEXT}.")
    return words


@requires(WRITE)
def suggestion_forms(request):
    """Make, list and switch off the links a dataset's readers suggest through."""
    from audit.models import AuditLogEntry
    from explorer.scoping import datasets_for

    datasets = datasets_for(request.user, WRITE)
    slugs = set(datasets.values_list("slug", flat=True))
    errors = []

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create":
            slug = (request.POST.get("dataset") or "").strip()
            referrer = (request.POST.get("referrer_url") or "").strip()
            try:
                URLValidator(schemes=["https"])(referrer)
            except ValidationError:
                errors.append("The page is a full https:// address.")
            if slug not in slugs:
                errors.append("Choose a dataset you can write.")
            limits = {}
            for name in ("daily_limit", "per_address_daily_limit"):
                raw = (request.POST.get(name) or "").strip()
                if raw:
                    if not raw.isdigit() or int(raw) < 1:
                        errors.append("A limit is a whole number above 0.")
                    else:
                        limits[name] = int(raw)
            words = _posted_wording(request.POST, errors)
            direct = bool(request.POST.get("direct_visits"))
            if not errors:
                made = s.SuggestionForm.objects.create(
                    dataset=slug,
                    referrer_url=referrer,
                    direct_visits=direct,
                    created_by=request.user,
                    **limits,
                    **words,
                )
                AuditLogEntry.objects.create(
                    actor=request.user,
                    action="suggestion_form:create",
                    target_table="review_suggestionform",
                    target_ids=[str(made.uuid)],
                    after={
                        "dataset": slug,
                        "referrer_url": referrer,
                        "direct_visits": direct,
                        **limits,
                        **words,
                    },
                    reason="public suggestion link",
                )
                return redirect("review:suggestion_forms")
        elif action == "wording":
            form = s.SuggestionForm.objects.filter(
                uuid=request.POST.get("uuid"), dataset__in=slugs
            ).first()
            words = _posted_wording(request.POST, errors)
            if form is not None and not errors:
                before = {f: getattr(form, f) for f in s.WORDING}
                for f, v in words.items():
                    setattr(form, f, v)
                form.save(update_fields=list(s.WORDING))
                AuditLogEntry.objects.create(
                    actor=request.user,
                    action="suggestion_form:wording",
                    target_table="review_suggestionform",
                    target_ids=[str(form.uuid)],
                    before=before,
                    after=words,
                    reason="public suggestion link",
                )
            if not errors:
                return redirect("review:suggestion_forms")
        elif action in ("direct_on", "direct_off"):
            form = s.SuggestionForm.objects.filter(
                uuid=request.POST.get("uuid"), dataset__in=slugs
            ).first()
            if form is not None:
                before = form.direct_visits
                form.direct_visits = action == "direct_on"
                form.save(update_fields=["direct_visits"])
                AuditLogEntry.objects.create(
                    actor=request.user,
                    action="suggestion_form:direct_visits",
                    target_table="review_suggestionform",
                    target_ids=[str(form.uuid)],
                    before={"direct_visits": before},
                    after={"direct_visits": form.direct_visits},
                    reason="public suggestion link",
                )
            return redirect("review:suggestion_forms")
        elif action in ("activate", "deactivate"):
            form = s.SuggestionForm.objects.filter(
                uuid=request.POST.get("uuid"), dataset__in=slugs
            ).first()
            if form is not None:
                before = form.active
                form.active = action == "activate"
                form.save(update_fields=["active"])
                AuditLogEntry.objects.create(
                    actor=request.user,
                    action=f"suggestion_form:{action}",
                    target_table="review_suggestionform",
                    target_ids=[str(form.uuid)],
                    before={"active": before},
                    after={"active": form.active},
                    reason="public suggestion link",
                )
            return redirect("review:suggestion_forms")

    forms = s.SuggestionForm.objects.filter(dataset__in=slugs)
    return render(
        request,
        "review/suggestion_forms.html",
        {
            "forms": forms,
            "datasets": datasets,
            "errors": errors,
            "configured": s.turnstile_configured(),
            "base": request.build_absolute_uri("/")[:-1],
            "defaults": {
                "headline": s.DEFAULT_HEADLINE,
                "intro": s.DEFAULT_INTRO,
                "thanks": s.DEFAULT_THANKS,
            },
        },
        status=400 if errors else 200,
    )
