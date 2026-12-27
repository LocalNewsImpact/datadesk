"""Review and cleanup views (SCOPE.md §2.2). Editor role throughout."""

import io
from datetime import UTC, datetime
from types import SimpleNamespace

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import DatabaseError, connections
from django.db.models import Count, F, Q
from django.http import (
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from accounts.access import is_application_admin
from accounts.decorators import APP, requires, requires_admin, requires_import
from accounts.privileges import CLASSIFY, EXPORT_PRIVILEGE, WRITE
from audit.models import AuditLogEntry
from explorer.models import Article, ArticleEnrichment
from explorer.scoping import scopes_for
from explorer.views import _filtered_articles
from review import audit_entries
from review import kernel as _kernel
from review import queue as review_queue
from review.exports import EXPORT_COLUMNS, csv_response
from review.imports import (
    TARGETS,
    ImportError_,
    compute_diff,
    guess_key_column,
    guess_target,
    importable_fields,
    parse_csv,
)
from review.models import ExportDefinition, ImportBatch
from review.services import (
    BoundaryViolation,
    audited_update,
    audited_update_rows,
    repair_text,
    revert,
)

# The inline-editable columns (SCOPE.md §1: they change only through
# explicit, audited human actions — this is that path). `text` is the cleaned
# body, the one field every downstream stage reads; the console never shows
# or edits the capture (`raw`) unless a view is built to compare the two.
TEXT_FIELDS = ("author", "title", "text")

# The queue is browsed, not paged through: a smaller page keeps the text
# lengths and reasons on one screen.
QUEUE_PAGE_SIZE = 50

#: The extraction queue's own filters, kept between visits. Everything the
#: queue reads from the query string except `page` -- coming back to page
#: seven of a queue that has been worked since is not where anybody was --
#: and except the dataset and dates, which every page shares and the bar
#: keeps (explorer/scope.py).
QUEUE_FILTER_KEYS = (
    "case",
    "band",
    "skip",
    "service",
    "method",
    "label",
    "byline",
    "publisher",
    "state",
    "all",
)

QUEUE_FILTERS = "queue_filters"


def _get_article(article_id):
    article = Article.objects.filter(id=article_id).first()
    if article is None:
        raise Http404("No such article")
    return article


@requires(WRITE)
def edit_field(request, article_id, field):
    """Inline edit with mojibake preview: the form shows ftfy's repair of
    the stored value before anything is applied (SCOPE.md §2.2)."""
    if field not in TEXT_FIELDS:
        raise Http404("Not an editable field")
    article = _get_article(article_id)

    if request.method == "POST":
        if request.POST.get("use_repaired"):
            value = repair_text(getattr(article, field) or "")
        else:
            value = request.POST.get("value", "")
        reason = request.POST.get("reason", "")
        audited_update(
            request.user,
            [article],
            {field: value},
            action=f"edit:{field}",
            reason=reason,
        )
        return redirect("explorer:article_detail", article.id)

    current = getattr(article, field) or ""
    repaired = repair_text(current)
    return render(
        request,
        "review/edit_field.html",
        {
            "article": article,
            "field": field,
            "current": current,
            "repaired": repaired if repaired != current else None,
        },
    )


@requires(WRITE)
@require_POST
def bulk_disposition(request):
    """Bulk dispositions with recorded reasons (SCOPE.md §2.2), mirroring
    the enrichment status machine — the form offers only statuses the
    data already knows."""
    ids = request.POST.getlist("ids")
    if not ids:
        return HttpResponseBadRequest("No articles selected")
    disposition = request.POST.get("disposition")
    reason = request.POST.get("reason", "").strip()
    articles = list(Article.objects.filter(id__in=ids))
    if not articles:
        return HttpResponseBadRequest("No matching articles")

    if disposition == "out_of_scope":
        if not reason:
            return HttpResponseBadRequest("A reason is required")
        audited_update(
            request.user,
            articles,
            {"status": "out_of_scope"},
            action="disposition:out_of_scope",
            reason=reason,
        )
        enrichment = list(ArticleEnrichment.objects.filter(article_id__in=ids))
        if enrichment:
            audited_update(
                request.user,
                enrichment,
                {"skip_reason": reason},
                action="disposition:skip_reason",
                reason=reason,
            )
    elif disposition == "wire":
        wire_status = request.POST.get("wire_status", "").strip()
        if not wire_status:
            return HttpResponseBadRequest("A wire status is required")
        audited_update(
            request.user,
            articles,
            {"wire_check_status": wire_status},
            action="disposition:wire_override",
            reason=reason,
        )
    else:
        return HttpResponseBadRequest("Unknown disposition")

    back = request.POST.get("next") or "/explorer/articles/"
    if not back.startswith("/"):
        back = "/explorer/articles/"
    return redirect(back)


@requires_admin
def audit_log(request):
    """The audit trail with the revert path (SCOPE.md §2.2: every action
    is reversible from the audit record)."""
    try:
        page_number = int(request.GET.get("page", "1"))
    except ValueError:
        page_number = 1
    entries = AuditLogEntry.objects.select_related("actor").prefetch_related(
        "reverted_by"
    )
    paginator = Paginator(entries, 50)
    return render(
        request,
        "review/audit_log.html",
        {"page": paginator.get_page(page_number)},
    )


@requires_admin
def nightly_reconciliation(request):
    """What the nightly run is responsible for, row by row.

    A row is one dataset and a range of story dates (`NightlyReconciliation`).
    A person freezes a row here, or puts it back to Active; everything else
    on it is written by the run.
    """
    from review import nightly
    from review.models import NightlyReconciliation as Row

    if request.method == "POST":
        row = get_object_or_404(Row, pk=request.POST.get("row"))
        try:
            nightly.set_state(
                row,
                request.POST.get("state", ""),
                request.user,
                reason=request.POST.get("reason", ""),
            )
        except nightly.Refused as e:
            messages.error(request, str(e))
        return redirect("review:nightly_reconciliation")

    today = timezone.localdate()
    rows = list(Row.objects.all())
    for row in rows:
        row.is_stuck = row.stuck(today)
        row.collecting = row.collecting_until >= today
    return render(
        request,
        "review/nightly_reconciliation.html",
        {"rows": rows, "quiet_nights": Row.QUIET_NIGHTS, "Row": Row},
    )


@requires_admin
def audit_entry(request, entry_id):
    """One entry, with what it changed and what reverting it would do.

    Revert used to be a button on a list row showing an action name and
    sixty characters of reason. Nothing there says whether the rows still
    hold what the entry wrote -- and where they do not, a revert discards
    whatever moved them. review/audit_entries.py reads the rows; this
    renders the comparison.
    """
    entry = get_object_or_404(
        AuditLogEntry.objects.select_related("actor", "reverts"), pk=entry_id
    )
    return render(request, "review/audit_entry.html", audit_entries.detail(entry))


@requires(WRITE)
@require_POST
def revert_entry(request, entry_id):
    """Write an entry's recorded values back, as a new entry.

    Returns to the entry rather than to the log: what a revert did is
    read on the page that proposed it, and a failure that the write
    boundary refuses has to be said rather than raised as a 500 --
    the log offered this button on tables `revert()` cannot write.
    """
    entry = get_object_or_404(AuditLogEntry, pk=entry_id)
    try:
        compensating = revert(
            request.user, entry, reason=request.POST.get("reason", "")
        )
    except BoundaryViolation as exc:
        messages.error(request, str(exc))
        return redirect("review:audit_entry", entry_id=entry.pk)
    messages.success(
        request,
        f"Reverted. Entry {compensating.pk} records what was written back.",
    )
    return redirect("review:audit_entry", entry_id=entry.pk)


# --- import (SCOPE.md §2.4: diff report first, then explicit apply) ---------


@requires_import
def import_batches(request):
    if request.method == "POST":
        upload = request.FILES.get("file")
        if upload is None:
            return HttpResponseBadRequest("No file uploaded")
        try:
            columns, rows = parse_csv(upload, upload.name)
        except ImportError_ as exc:
            return render(
                request,
                "review/import_batches.html",
                {"batches": ImportBatch.objects.all(), "error": str(exc)},
                status=400,
            )
        target = request.POST.get("target") or guess_target(columns)
        batch = ImportBatch.objects.create(
            created_by=request.user,
            filename=upload.name,
            target=target,
            columns=columns,
            rows=rows,
            key_column=guess_key_column(columns, target),
        )
        return redirect("review:import_map", batch.pk)
    return render(
        request,
        "review/import_batches.html",
        {"batches": ImportBatch.objects.all()},
    )


@requires_import
def import_map(request, batch_id):
    batch = get_object_or_404(ImportBatch, pk=batch_id)
    if batch.status == ImportBatch.APPLIED:
        return redirect("review:import_diff", batch.pk)

    fields = importable_fields(batch.target)
    if request.method == "POST":
        key_column = request.POST.get("key_column", "")
        if key_column not in batch.columns:
            return HttpResponseBadRequest(
                f"Pick the {TARGETS[batch.target]['key_label']} column"
            )
        column_map = {}
        for column in batch.columns:
            field = request.POST.get(f"map_{column}", "")
            if field:
                if field not in fields:
                    return HttpResponseBadRequest(f"{field} is not importable")
                column_map[column] = field
        if not column_map:
            return HttpResponseBadRequest("Map at least one column")
        batch.key_column = key_column
        batch.column_map = column_map
        batch.status = ImportBatch.MAPPED
        batch.save(update_fields=["key_column", "column_map", "status"])
        return redirect("review:import_diff", batch.pk)

    return render(
        request,
        "review/import_map.html",
        {
            "batch": batch,
            "fields": fields,
            "target": TARGETS[batch.target],
            "column_rows": [
                (column, batch.column_map.get(column, "")) for column in batch.columns
            ],
        },
    )


@requires_import
def import_diff(request, batch_id):
    """The diff report — and, on POST, the explicit apply."""
    batch = get_object_or_404(ImportBatch, pk=batch_id)
    if not batch.column_map:
        return redirect("review:import_map", batch.pk)
    diff = compute_diff(batch)

    if request.method == "POST":
        if batch.status == ImportBatch.APPLIED:
            return HttpResponseBadRequest("Batch already applied")
        if not diff["changes"]:
            return HttpResponseBadRequest("Nothing to apply")
        entry = audited_update_rows(
            request.user,
            TARGETS[batch.target]["model"],
            diff["changes"],
            action="import:apply",
            reason=f"import batch {batch.pk}: {batch.filename}",
        )
        batch.status = ImportBatch.APPLIED
        batch.applied_at = timezone.now()
        batch.audit_entry = entry
        batch.save(update_fields=["status", "applied_at", "audit_entry"])
        return redirect("review:import_diff", batch.pk)

    return render(
        request,
        "review/import_diff.html",
        {"batch": batch, "diff": diff},
    )


@requires_import
@require_POST
def import_revert(request, batch_id):
    batch = get_object_or_404(ImportBatch, pk=batch_id)
    if batch.status != ImportBatch.APPLIED or batch.audit_entry is None:
        return HttpResponseBadRequest("Batch is not applied")
    revert(
        request.user,
        batch.audit_entry,
        reason=f"revert of import batch {batch.pk}: {batch.filename}",
    )
    batch.status = ImportBatch.REVERTED
    batch.save(update_fields=["status"])
    return redirect("review:import_diff", batch.pk)


# --- export (SCOPE.md §2.4: BOM CSVs, saved definitions) --------------------


@requires(EXPORT_PRIVILEGE)
def export(request):
    """Choose columns for the current filter set; download or save the
    definition for re-running against current data."""
    if request.method == "POST":
        columns = [c for c in request.POST.getlist("columns") if c in EXPORT_COLUMNS]
        if not columns:
            return HttpResponseBadRequest("Pick at least one column")
        # `.lists()`, not `.items()`: a facet chosen more than once arrives
        # as one key with many values, and `.items()` would keep the last.
        # `_filtered_articles` takes a list for those.
        params = {}
        for key, values in request.POST.lists():
            if not key.startswith("f_"):
                continue
            kept = [value for value in values if value]
            if kept:
                params[key[2:]] = kept if len(kept) > 1 else kept[0]
        if request.POST.get("save_as"):
            ExportDefinition.objects.update_or_create(
                name=request.POST["save_as"],
                defaults={
                    "created_by": request.user,
                    "params": params,
                    "columns": columns,
                },
            )
        # Scoped like the grid it mirrors: an export that returned rows
        # from a dataset the reader cannot open would be the worst
        # version of a missing filter, because it leaves the building.
        queryset = _filtered_articles(params, request.user)
        return csv_response(queryset, columns, "datadesk-export.csv")

    return render(
        request,
        "review/export.html",
        {
            "columns": EXPORT_COLUMNS,
            "params": request.GET,
            "definitions": ExportDefinition.objects.all(),
        },
    )


@requires(EXPORT_PRIVILEGE)
def export_run(request, definition_id):
    """Re-run a saved definition against current data."""
    definition = get_object_or_404(ExportDefinition, pk=definition_id)
    # A saved definition is re-run as whoever runs it, not as whoever
    # saved it: the rows follow the reader's grants.
    queryset = _filtered_articles(definition.params, request.user)
    filename = f"{definition.name}.csv".replace("/", "-")
    return csv_response(queryset, definition.columns, filename)


# --- extraction review queue (SCOPE.md §2.3) --------------------------------
#
# Read-only. Any assigned role may look; Phase 2b adds the three
# dispositions as audited writes behind the editor role, in the
# placeholder the template already marks.


def _by_publisher(page):
    """The page's articles grouped by publisher, in the page's own order.

    Order is preserved rather than sorted by name: the queue is ordered
    longest-capture-first for a reason, and regrouping must not quietly
    reorder what a reviewer is being shown.
    """
    groups = []
    index = {}
    for article in page:
        source = getattr(article.candidate_link, "source", None)
        key = str(getattr(source, "id", "")) or "—"
        if key not in index:
            index[key] = {
                "key": key,
                "source": source,
                "label": str(source) if source else "Unknown publisher",
                "articles": [],
            }
            groups.append(index[key])
        index[key]["articles"].append(article)
    return groups


def _receipt_counts(receipt):
    """A receipt with its counts in the order the queue declares its verbs.

    The template renders whatever is here, so a queue that adds a verb
    gets it reported without a template change.
    """
    if not receipt or receipt.get("nothing"):
        return receipt
    from review import kernel

    try:
        queue = kernel.get(receipt.get("queue", ""))
    except LookupError:
        return receipt
    receipt = dict(receipt)
    receipt["counts"] = [
        {"past": verb.past, "n": receipt.get(verb.past, 0)} for verb in queue.verbs
    ]
    return receipt


@requires(WRITE)
def extraction_problems(request):
    """Publishers whose extraction is producing garbage.

    A reviewer saying "this is an article and the body is unusable" is
    answering about one story and reporting about a site: ROT47 that
    never decoded, JavaScript captured instead of prose, a list of
    counties where the story should be. Those come from a parser meeting
    a page shape it does not handle, and the shape belongs to the site.

    Acting on the row is not enough. Without this the only trace is a
    status that says nothing about what was wrong or where it came from.
    """
    from review import extraction_problems as report

    return render(
        request,
        "review/extraction_problems.html",
        {
            "publishers": report.reported(),
            "total": report.total(),
            # What the corpus shows without anybody reporting it.
            "repeated": report.boilerplate_patterns(),
        },
    )


def _without_an_unbounded_range(remembered):
    """Drop `days=custom` when the bounds that give it meaning are absent.

    A custom range with neither bound reads as the whole corpus -- the
    honest reading of a range somebody chose and did not fill in, and a
    disaster to restore somebody INTO. Production measured one such
    restored visit at 254 seconds.

    `since` and `until` are remembered now, so this state is no longer
    created. It is still restored: every session saved before that fix
    holds `days=custom` alone, and its owner is redirected into the hang
    on every visit until something overwrites it. Sessions outlive
    deploys; that is what they are for.

    Dropping `days` falls back to the default window rather than the
    corpus, which is what a reader wants from a range that no longer says
    anything.
    """
    if not remembered:
        return remembered
    if remembered.get("days") != review_queue.CUSTOM:
        return remembered
    if remembered.get("since") or remembered.get("until"):
        return remembered
    return {key: value for key, value in remembered.items() if key != "days"} or None


def _queue_as_it_was_left(request):
    """Keep the queue's filters, and return to them.

    A reviewer working one dataset, one window and one case left the page
    to look something up and came back to the unfiltered queue, having to
    choose all three again. The filters are the working position, so they
    are kept on the session and a bare visit is sent back to them.

    Clearing stays possible because clearing is an explicit act: "Clear
    all", and taking the last facet off, are htmx requests, so an htmx
    request carrying no filters means somebody has just removed them and
    the memory goes with them. A full page load carrying none is arriving
    from somewhere else in the console, which is the case this is for.

    Returns a redirect when there is a remembered position to restore,
    and None when the view should render what was asked for.
    """
    chosen = {
        key: value
        for key, value in request.GET.items()
        if key in QUEUE_FILTER_KEYS and value
    }
    if chosen:
        request.session[QUEUE_FILTERS] = chosen
        return None
    if request.headers.get("HX-Request"):
        request.session.pop(QUEUE_FILTERS, None)
        return None
    remembered = _without_an_unbounded_range(request.session.get(QUEUE_FILTERS))
    if not remembered:
        return None
    return redirect(f"{reverse('review:queue')}?{urlencode(remembered)}")


@requires(WRITE)
def sent_back(request):
    """What has been sent back into the pipeline and where each story is now
    (review/sent_back.py). A list to watch, not a queue: nothing here is
    decided."""
    from explorer import scope
    from review import sent_back as rework_list

    selected = scope.current(request)
    if request.method == "POST":
        row = rework_list.find(request.user, selected, request.POST.get("row", ""))
        if row is None:
            raise Http404("No such sent-back story")
        verb = request.POST.get("verb", "")
        reason = request.POST.get("reason", "")
        try:
            if verb == "retry":
                rework_list.retry(request.user, row, reason)
                messages.success(request, "Sent back again, with fresh tries.")
            elif verb == "cancel":
                rework_list.cancel(request.user, row, reason)
                messages.success(request, "Cancelled.")
            else:
                raise rework_list.Refused("Nothing was asked.")
        except rework_list.Refused as refused:
            messages.error(request, str(refused))
        return redirect("review:sent_back")
    try:
        listing = rework_list.listed(request.user, selected)
        connected = True
    except DatabaseError:
        listing, connected = {"gave_up": [], "open": [], "done": []}, False
    return render(
        request,
        "review/sent_back.html",
        {
            "crawler_connected": connected,
            "max_tries": rework_list.MAX_TRIES,
            **listing,
        },
    )


@requires(WRITE)
def nav_counts(request):
    """The review nav's "(nn)", as JSON: one count per queue for the bar's
    dataset and dates and this person's datasets (review/nav_counts.py).
    Asked by the page after it has drawn, because one count can take
    seconds against production."""
    from review import nav_counts as counting

    return JsonResponse(counting.counts_for(request))


@requires(WRITE)
def queue(request):
    """Articles automated triage flagged, with what a human needs to judge
    them: captured text length, the reason given, the CIN label, the
    byline (SCOPE.md §2.3)."""
    if request.method == "POST":
        return _submit_queue_decisions(request)

    restored = _queue_as_it_was_left(request)
    if restored is not None:
        return restored

    from explorer import scope

    # The page's own filters, with the bar's dataset and dates over them.
    scoped = scope.params(request)
    vocabulary = review_queue.vocab(request.user, scoped)
    params = request.GET.copy()
    params.pop("page", None)
    # Facet links replace their own dimension rather than appending a
    # second value to it, so each facet builds on the query string with
    # its own key removed.
    case_params = params.copy()
    case_params.pop("case", None)
    band_params = params.copy()
    band_params.pop("band", None)
    state_params = params.copy()
    state_params.pop("state", None)
    context = {
        "crawler_connected": vocabulary is not None,
        "vocab": vocabulary,
        "params": params,
        "case_params": case_params,
        "band_params": band_params,
        "state_params": state_params,
        "state": params.get("state", ""),
        # The window, and what it is when nobody has chosen. A default
        # that narrows the page has to be on the page.
        "sorts": [(key, label) for key, label, _fields in review_queue.SORTS],
        "sort": review_queue.sort_of(params),
        "bands": [],
        "cases": [],
        # What the last submission did. Written to the session by
        # `_submit_queue_decisions` since it was built and never read, so a
        # reviewer submitted a session of decisions and got back a page
        # that looked exactly as it had -- with the rows gone, which is
        # also what a submission that silently did nothing looks like.
        "receipt": _receipt_counts(request.session.pop("queue_receipt", None)),
        # The dock's tallies, one per verb the queue declares. Written by
        # hand it went stale the moment a verb was added, and because the
        # script counted the dock rather than the rows, the stale dock
        # disabled Submit.
        "queue_verbs": _kernel.get("extraction").verbs,
        "paused_sources": [],
    }

    if vocabulary is not None:
        # Publishers the crawler paused because they refused it, above the
        # articles: until somebody resumes one, everything of it waits.
        from review import paused_sources

        context["paused_sources"] = list(paused_sources.paused(request.user))
        try:
            page_number = int(request.GET.get("page", "1"))
        except ValueError:
            page_number = 1
        with review_queue.hash_joins_for_the_queue():
            paginator = Paginator(
                review_queue.queued(scoped, request.user), QUEUE_PAGE_SIZE
            )
            page = paginator.get_page(page_number)
            # Pulled inside the pin: the paginator's count and the page
            # rows are what walk the population.
            rows = list(page.object_list)
            page.object_list = rows
        # Which verbs each row can actually carry out, decided per row
        # rather than in the template: a button that cannot act is worse
        # than no button.
        from review import dispositions, kernel

        extraction_queue = kernel.get("extraction")

        for article in page:
            stage = dispositions.stage_of_row(article)
            article.stage = stage
            article.verbs = dispositions.verbs_for(article, stage)
            article.rewind_to = dispositions.rewind_target(stage) or ""
            # What the template renders: the queue's declared verbs,
            # narrowed to the ones this row can carry out.
            article.offered_verbs = extraction_queue.offered(article)
            # An article held for review whose note cannot be read is
            # stranded: there is nothing to restore it to. Shown as a
            # defect on the row rather than treated as never held, which
            # is how it would go missing without anybody seeing it.
            article.note_problem = dispositions.unreadable_note_reason(article)
            # What this row was flagged AS -- the recorded reason, not the
            # status it ended up with. "Exported unenriched" is where a
            # paywalled stub went; `paywall_stub` is why.
            article.flag, article.flag_hint = review_queue.flag_of(article)
        # Decisions already made, for the rows shown under `state=all`.
        # Read in one query for the page rather than per row.
        decided = dispositions.decisions_for([a.id for a in page])
        # What each has been through before, one query for the page.
        history = dispositions.history_for(list(page))
        # And every ruling a person already made on each, whatever it was
        # asked at the time. `decided` above finds only an answer to the
        # question the row is asking NOW, so a story ruled wire and later
        # asked "is this a story?" was drawn as never decided.
        rulings = dispositions.rulings_for([a.id for a in page])
        for article in page:
            article.decision = decided.get(
                (str(article.id), dispositions.current_question(article, article.stage))
            )
            article.history = history.get(str(article.id), [])
            article.rulings = rulings.get(str(article.id), [])
            article.ruled_out_before = [r for r in article.rulings if r["excluded"]]
        # Clustered by publisher, the way the proposals queue clusters by
        # record: one header, then the rows under it. Fifty separate cards
        # each repeating the same publisher is fifty headings to read past,
        # and the publisher is exactly the thing a reviewer uses to judge
        # a run of them at once.
        context["page"] = page
        context["publishers"] = _by_publisher(page)
        context["exported_statuses"] = dispositions.EXPORTED_STATUSES
        with review_queue.hash_joins_for_the_queue():
            # One pass where the two populations coincide, which is the
            # unfiltered queue. See review_queue.facets.
            context["bands"], context["cases"] = review_queue.facets(
                scoped, request.user
            )

    # The shared header's shapes. `cases` keeps its own name because the
    # results partial reads it; this is the same list under the name the
    # partial every queue includes expects.
    context["facets"] = [
        dict(
            case,
            href=(
                "?"
                + case_params.urlencode()
                + ("" if case.get("selected") else f"&case={case['key']}")
            ),
        )
        for case in context.get("cases", [])
    ]
    context["facet_label"] = "What was flagged"
    context["datasets"] = (vocabulary or {}).get("datasets", [])
    context["decisions"] = _kernel.get("extraction").verbs

    template = (
        "review/_queue_results.html"
        if request.headers.get("HX-Request")
        else "review/queue.html"
    )
    return render(request, template, context)


@require_POST
@requires(WRITE)
def paused_source(request, source_id):
    """Resume a paused publisher, or pause one, with a reason.

    The console is the crawler's control plane (review/paused_sources.py).
    Answered back on the queue it was asked from; a source this person may
    not act on is a 404, as on the source edit page.
    """
    from review import paused_sources

    source = paused_sources.reachable(request.user, source_id)
    if source is None:
        raise Http404("No such source")
    name = source.canonical_name or source.host
    verb = request.POST.get("verb", "")
    try:
        if verb == paused_sources.RESUME:
            paused_sources.resume(request.user, source, request.POST.get("reason"))
            messages.success(request, f"{name} resumed.")
        elif verb == paused_sources.PAUSE:
            paused_sources.pause(request.user, source, request.POST.get("reason"))
            messages.success(request, f"{name} paused.")
        else:
            raise paused_sources.Refused("Nothing was asked.")
    except paused_sources.Refused as refused:
        messages.error(request, str(refused))
    if request.POST.get("return_to") == "source":
        edit = reverse("datasets:source_edit", args=[source.id])
        return redirect(f"{edit}#crawler-state")
    return redirect(f"{reverse('review:queue')}#paused-sources")


def _submit_queue_decisions(request):
    """Apply a session of extraction-queue decisions.

    The rules stay in review/dispositions.py; what runs the session is
    review/submit.py, shared with every other queue. There were two submit
    paths answering the same questions differently -- what counts as a
    decision, what happens to a verb a row can no longer carry out, what a
    person is told afterwards -- and the shorter one was shorter mostly by
    not doing what the longer one had learned to do.
    """
    from review import dispositions, kernel
    from review import submit as review_submit

    queue = kernel.get("extraction")
    decisions = review_submit.posted(request.POST)

    # Narrowed to what this person may act on. The narrowing IS the access
    # check; the submit path counts what falls outside it rather than
    # repeating it.
    reachable = review_queue.base_queryset(request.user)
    subjects = {str(a.id): a for a in reachable.filter(id__in=list(decisions))}

    receipt = review_submit.submit(
        queue,
        decisions,
        subjects,
        request.user,
        stage_of=dispositions.stage_of_row,
        claim_of=lambda article: getattr(article, "status", ""),
    )
    request.session["queue_receipt"] = receipt
    return redirect(f"{reverse('review:queue')}?{request.GET.urlencode()}")


# --- the proposal queue (SCOPE.md §2.2) -------------------------------------


def _one_per_field(qs):
    """One question per field.

    Loading a file twice could leave two pending proposals for the same
    field; asking about both is asking the same question twice, and
    deciding one leaves the other behind to reappear.

    Keyed on the group, not the record. Two reported publishers both have
    an empty record_id, so keying on that made the second one's fields
    dedupe away the first's -- and which survived depended on alphabetical
    order of the names.
    """
    seen, out = set(), []
    for p in qs.order_by("record_label", "field", "-created_at"):
        key = (p.group_key, p.flag, p.field)
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def _within_reach(qs, user):
    """Proposals on datasets this person may write.

    A proposal with no dataset is one nothing could place -- a scan of the
    corpus, an import that matched no membership. Those stay visible to
    anyone who reviews, because hiding them would leave them decided by
    nobody.
    """
    from accounts.access import ALL_SCOPES
    from accounts.privileges import WRITE
    from explorer.scoping import scopes_for

    scopes = scopes_for(user, WRITE)
    if scopes is ALL_SCOPES:
        return qs
    return qs.filter(Q(dataset__in=scopes) | Q(dataset=""))


def _proposal_groups(proposals):
    """Group proposals by record, because one publisher is one decision."""
    groups = {}
    for p in proposals:
        g = groups.setdefault(
            p.group_key,
            {
                "record_id": p.record_id,
                "creates_a_record": p.creates_a_record,
                "label": p.record_label,
                "dataset": p.dataset,
                "origin": p.origin,
                # A person's report is weighed differently from a scan's: the
                # reviewer is deciding on somebody's word, so the name and the
                # evidence belong on the record rather than in a column.
                "reported_by": (
                    (p.proposed_by.get_full_name() or p.proposed_by.email)
                    if p.proposed_by_id
                    else (
                        (
                            f"{p.submitter_name} <{p.submitter_email}>, "
                            "on the public suggestion form"
                        )
                        if p.submitter_email
                        else ""
                    )
                ),
                "citation": p.citation,
                "fields": [],
            },
        )
        g["fields"].append(p)
    return sorted(groups.values(), key=lambda g: g["label"])


@requires(WRITE)
def proposals(request):
    """Publisher records with something wrong, for review (REVIEW.md)."""
    from review.flags import ALL_FLAGS
    from review.proposals import ChangeProposal, ScanRun

    if request.method == "POST":
        return _submit_proposals(request)

    flag = request.GET.get("flag") or ""
    # `decision` is the shared control every queue now carries; `state` is
    # the name this one used before it was shared, kept working because
    # bookmarks and the old "Including decided" chip still send it.
    #
    # The values line up without translation: a proposal's state IS what
    # was decided about it.
    wanted = request.GET.get("decision")
    if wanted == "any":
        state = "all"
    elif wanted:
        state = wanted
    else:
        state = request.GET.get("state") or ChangeProposal.PENDING
    # Which directory to work in. Scanning every dataset is what makes
    # the queue complete and what makes it long: 894 Vermont publishers
    # with no owner recorded would otherwise sit on top of the twelve
    # Missouri questions somebody came here to answer.
    from explorer import scope

    # The bar's dataset (explorer/scope.py). Proposals have no date.
    dataset = scope.current(request).dataset
    # A proposal is reviewed by whoever may write the dataset it belongs
    # to. Without this every reviewer sees every dataset's queue, and the
    # first person through decides other people's records.
    qs = _within_reach(ChangeProposal.objects.filter(target="sources"), request.user)
    qs = qs.exclude(proposed_value=F("current_value"), flag="value_disputed")
    if state != "all":
        qs = qs.filter(state=state)
    if flag:
        qs = qs.filter(flag=flag)
    # Before the dataset filter: the chips have to count what the rest of
    # this view holds, or selecting one contradicts the number on it.
    in_view = qs
    if dataset:
        qs = qs.filter(dataset=dataset)

    pending = _within_reach(
        ChangeProposal.objects.filter(target="sources", state=ChangeProposal.PENDING),
        request.user,
    )
    # Flag counts are for the directory being worked in, or every one
    # of them. A count that ignores the dataset filter promises rows the
    # filter then hides.
    scoped = pending.filter(dataset=dataset) if dataset else pending
    counts = dict(
        scoped.values_list("flag").annotate(n=Count("id")).values_list("flag", "n")
    )
    # Every directory this reviewer may write, including the ones with
    # nothing left in them.
    #
    # Built from `pending` alone, a directory left the page the moment its
    # last question was answered: Missouri's queue was worked to zero on
    # 28 August and Missouri disappeared, taking its 139 accepted and 140
    # fixed proposals with it -- unreachable, because the only way to
    # filter to them was a chip that was no longer drawn. With one
    # directory left the template then hid the row entirely, so the
    # control did not shrink, it vanished.
    #
    # Counted against the current view rather than against pending, so a
    # chip promises what selecting it delivers.
    counted = dict(
        in_view.values_list("dataset")
        .annotate(n=Count("id"))
        .values_list("dataset", "n")
    )
    from explorer.scoping import datasets_for as _datasets_for

    reachable_datasets = list(
        _datasets_for(request.user, WRITE).values_list("slug", "label")
    )
    by_dataset = [
        (slug, label or slug, counted.get(slug, 0))
        for slug, label in reachable_datasets
    ]
    # A proposal on a record in no dataset is still somebody's to answer,
    # so that bucket appears when it holds anything.
    if counted.get("", 0):
        by_dataset.append(("", "In no dataset", counted[""]))
    # Work first, then the finished ones in a stable order.
    by_dataset.sort(key=lambda row: (-row[2], row[1].lower()))
    return render(
        request,
        "review/proposals.html",
        {
            "groups": _proposal_groups(_one_per_field(qs)),
            "flags": [
                (f.key, f.label, f.defect, counts.get(f.key, 0))
                for f in ALL_FLAGS
                if counts.get(f.key, 0)
            ],
            "flag": flag,
            "state": state,
            "dataset": dataset,
            # The shared header's shapes. The chips keep their own names
            # for this template's other uses; these are the same lists
            # under the names the partial every queue includes expects.
            "facets": [
                {
                    "key": "",
                    "label": "Review all",
                    "count": scoped.count(),
                    "selected": not flag,
                    "href": f"?dataset={dataset}&state={state}",
                }
            ]
            + [
                {
                    "key": f.key,
                    "label": f.label,
                    "note": f.defect,
                    "count": counts.get(f.key, 0),
                    "selected": flag == f.key,
                    "href": f"?dataset={dataset}&flag={f.key}&state={state}",
                }
                for f in ALL_FLAGS
                if counts.get(f.key, 0)
            ],
            "facet_label": "What is wrong",
            "decisions": [
                {"name": ChangeProposal.ACCEPTED, "past": "accepted"},
                {"name": ChangeProposal.REJECTED, "past": "rejected"},
                {"name": ChangeProposal.FIXED, "past": "fixed"},
            ],
            # The count travels in the label. The directory used to be a
            # row of chips, each carrying its own number, and a bare
            # select would have dropped the one thing that says where the
            # work is -- including the zero that says a directory is
            # finished rather than unscanned.
            "datasets_for_filter": [
                {"slug": slug, "label": f"{label} ({n})"}
                for slug, label, n in by_dataset
            ],
            "params": request.GET,
            "scope_dates_apply": False,
            # Every directory with something pending in it, biggest
            # first, and what "" means said in words: a proposal on a
            # record in no dataset is still somebody's to answer.
            "datasets": by_dataset,
            "pending_total": pending.count(),
            "pending_here": scoped.count(),
            # An empty queue means nothing wrong or nothing looked, and a
            # reviewer cannot tell which without this.
            "last_scan": ScanRun.objects.filter(state=ScanRun.DONE).first(),
            "scan_running": ScanRun.running(),
            "receipt": request.session.pop("proposal_receipt", None),
        },
    )


def _create_proposed_sources(user, creates, proposals_by_id):
    """Make the publishers a reviewer accepted that did not exist.

    An ordinary proposal names a record and changes a field on it. This
    names none, because the proposal *is* that the record should exist. The
    reviewer decides field by field as everywhere else, so a rejected city
    simply does not reach the new row.

    The host is the exception. It is the record's only unique column, and a
    source without one cannot be crawled, so rejecting the host rejects the
    publisher and nothing is created.

    Returns (created, refused) for the receipt. A refusal is not an error a
    reviewer can act on twice -- if the host is already taken, the record
    they wanted exists, and the change belongs on it.
    """
    import uuid

    from explorer.models import Dataset, DatasetSource, Source
    from review.services import audited_create

    made, refused = 0, 0
    for submission, fields in creates.items():
        host = (fields.get("host") or "").strip().lower()
        if not host:
            refused += 1
            continue
        # Not a name match -- the schema's own uniqueness. A second row for
        # one host cannot be written, and the reviewer wanting this
        # publisher already has it.
        if Source.objects.filter(host_norm=host).exists():
            refused += 1
            continue

        # From the schema rather than field by field. This named five
        # columns and one key, so a reported publisher arrived without the
        # address, ZIP or telephone number the person reporting it had
        # taken the trouble to give -- accepted on the page, and dropped
        # between the page and the row.
        from datasets.schema import FIELDS as SCHEMA_FIELDS

        columns, meta = {}, {}
        for field in SCHEMA_FIELDS:
            if field.key == "host":
                continue
            # A proposal names the field the schema does, and the older
            # ones name the key inside `meta` on its own.
            inner = field.key.partition(".")[2]
            value = (
                fields.get(field.key) or (inner and fields.get(inner)) or ""
            ).strip()
            if field.key == "meta.state":
                value = value.upper()
            if not value:
                continue
            if field.in_meta:
                meta[inner] = value
            else:
                columns[field.key] = value
        source = Source(
            id=str(uuid.uuid4()),
            host=host,
            host_norm=host,
            meta=meta,
            **columns,
        )
        audited_create(
            user,
            [source],
            action="proposal:create_source",
            reason=f"accepted a reported publisher: {host}",
        )

        # Into the dataset whose queue it was reviewed in, so an accepted
        # publisher is a member of something rather than an orphan row.
        slug = next(
            (
                proposals_by_id[pid].dataset
                for pid in proposals_by_id
                if proposals_by_id[pid].submission == submission
                and proposals_by_id[pid].dataset
            ),
            "",
        )
        if slug and (dataset := Dataset.objects.filter(slug=slug).first()):
            audited_create(
                user,
                [DatasetSource(id=str(uuid.uuid4()), dataset=dataset, source=source)],
                action="dataset:add_source",
                reason=f"{host} into {slug} on accepting a report",
            )
        made += 1
    return made, refused


def _back_to(request, route, keys):
    """The page as it was being worked, not the whole of it.

    Saving redirected to the bare page, so somebody working one directory
    was returned to every dataset -- with the record they had just
    answered somewhere in it. That reads as a save that did not take, and
    it means re-choosing the filter after every row.
    """
    keep = {key: value for key, value in request.GET.items() if key in keys and value}
    url = reverse(route)
    return redirect(f"{url}?{urlencode(keep)}" if keep else url)


def _back_to_queue(request):
    """The review queue, still filtered to what was being worked."""
    return _back_to(request, "review:proposals", ("dataset", "flag", "state"))


def _back_to_paywalls(request):
    """The paywalls page, still filtered to what was being worked."""
    return _back_to(request, "review:paywalls", ("dataset", "sign_in"))


def _submit_proposals(request):
    """Apply a session of decisions as one audited batch per record set."""
    from django.utils import timezone

    from explorer.models import Source
    from review.proposals import ChangeProposal

    decisions = {}
    for key, value in request.POST.items():
        if not key.startswith("d-") or not value:
            continue
        decisions[int(key[2:])] = value
    if not decisions:
        # Said, not swallowed. A submission carrying nothing redirected in
        # silence, so "the page lost my decisions" and "it worked" looked
        # exactly the same -- and the queue coming back with the same
        # questions was the only evidence either way.
        request.session["proposal_receipt"] = {"nothing": True}
        return _back_to_queue(request)

    proposals_by_id = ChangeProposal.objects.in_bulk(list(decisions))
    writes = {}  # record pk -> {field: value}
    creates = {}  # submission -> {field: value}, for publishers not yet known
    accepted, rejected, fixed = [], [], []
    incomplete = 0
    for pid, verb in decisions.items():
        p = proposals_by_id.get(pid)
        if p is None or p.state != ChangeProposal.PENDING:
            continue
        if verb == "reject":
            rejected.append(p)
            continue
        value = (
            request.POST.get(f"v-{pid}", "").strip()
            if verb == "fix"
            else p.proposed_value
        )
        if verb == "fix" and not value:
            # A fix with nothing typed is not a decision. It stays in the
            # queue; the decisions around it still go through.
            incomplete += 1
            continue
        # A field with a controlled vocabulary takes one of its words. The
        # page offers them as a menu, so this refuses what no menu could
        # have produced -- a stale page, a second tab, a posted form --
        # rather than writing the defect the queue exists to clear.
        if verb == "fix":
            allowed = p.vocabulary_words
            if allowed and value not in allowed:
                incomplete += 1
                continue
        if not p.field:
            # A report rather than a change. `value_malformed` names
            # several fields at once -- a ZIP that is not a ZIP, a host
            # that is not a host -- so it carries no single field to
            # write, and the value to put right is on the record itself.
            #
            # Accepted as read: the question is answered and nothing is
            # written. Adding it to `writes` put an empty field name in
            # the batch, which the write boundary refuses -- and refusing
            # is all-or-nothing, so one of these in a submission threw
            # away every decision beside it. Seven of them sit in one
            # dataset's queue, which is why answering anything there
            # appeared to do nothing at all.
            accepted.append(p)
            continue
        if p.creates_a_record:
            creates.setdefault(p.submission, {})[p.field] = value
        else:
            writes.setdefault(p.record_id, {})[p.field] = value
        p.final_value = value
        (fixed if verb == "fix" else accepted).append(p)

    entry = None
    if writes:
        try:
            entry = audited_update_rows(
                request.user,
                Source,
                writes,
                action="proposal:apply",
                reason=f"{len(accepted) + len(fixed)} reviewed changes",
            )
        except BoundaryViolation as exc:
            # A proposal the queue can raise and cannot apply. The flag
            # vocabulary and the write boundary are kept apart, so a check
            # can name a field outside it -- `frequency_spelling` did, and
            # submitting a filtered queue of thirty-one answered with a
            # server error and no clue which of them caused it.
            #
            # Nothing is decided here. The proposals stay pending,
            # including the rejections in the same submission: a
            # half-applied batch is worse than one that did not go
            # through, because what was refused is the part nobody sees.
            request.session["proposal_receipt"] = {"refused_write": str(exc)}
            return redirect("review:proposals")

    made, refused = _create_proposed_sources(request.user, creates, proposals_by_id)

    now = timezone.now()
    for group, state in (
        (accepted, ChangeProposal.ACCEPTED),
        (fixed, ChangeProposal.FIXED),
        (rejected, ChangeProposal.REJECTED),
    ):
        for p in group:
            p.state = state
            p.decided_by = request.user
            p.decided_at = now
            if state != ChangeProposal.REJECTED:
                p.audit_entry = entry
        ChangeProposal.objects.bulk_update(
            group,
            ["state", "decided_by", "decided_at", "final_value", "audit_entry"],
        )

    request.session["proposal_receipt"] = {
        "accepted": len(accepted),
        "fixed": len(fixed),
        "rejected": len(rejected),
        "incomplete": incomplete,
        "created": made,
        "refused": refused,
        "entry": entry.pk if entry else None,
        # What was submitted and did not become a decision: a proposal
        # somebody else had already answered, or one the page was showing
        # from before it was. Counted, because a submission that lands as
        # nothing is otherwise indistinguishable from one that worked.
        "stale": len(decisions)
        - len(accepted)
        - len(fixed)
        - len(rejected)
        - incomplete,
    }
    return _back_to_queue(request)


@requires(WRITE)
def rescan_sources(request):
    """Run the publisher scan from the queue.

    The scan is what puts questions here, and the only way to run it was a
    command somebody had to remember. A reviewer looking at an empty queue
    could not tell whether nothing was wrong or nothing had looked.

    Guarded against a second run while one is in flight: two scans would
    each sweep rows the other had just made, and the queue would end up
    holding whichever finished last.
    """
    from django.core.management import call_command
    from django.utils import timezone

    from review.proposals import ScanRun

    if request.method != "POST":
        return redirect("review:proposals")

    if ScanRun.running():
        request.session["proposal_receipt"] = {
            "scan": "A scan is already running. Wait for it to finish."
        }
        return redirect("review:proposals")

    dataset = (request.POST.get("dataset") or "").strip()
    run = ScanRun.objects.create(dataset=dataset, started_by=request.user)
    try:
        # Inline rather than dispatched: the scan reads a few hundred
        # publisher rows and takes seconds. A job would need somewhere to
        # report back to, which is what this row already is.
        out = io.StringIO()
        # "" rather than None: with no dataset named the command scans
        # every one, and None is not a string the option can hold.
        call_command("scan_sources", dataset=dataset or "", stdout=out)
        summary = out.getvalue().strip()
    except Exception as exc:  # noqa: BLE001 - recorded, not swallowed
        run.state = ScanRun.FAILED
        run.note = str(exc)[:500]
        run.finished_at = timezone.now()
        run.save(update_fields=["state", "note", "finished_at"])
        request.session["proposal_receipt"] = {"scan": f"The scan failed: {exc}"}
        return redirect("review:proposals")

    run.state = ScanRun.DONE
    run.note = summary[:500]
    run.finished_at = timezone.now()
    # Summed, not taken from the last line. A run over every dataset
    # writes one of these per dataset, and reading only the last would
    # report the smallest directory's numbers as the whole scan's.
    import re as _re

    run.scanned = run.queued = run.withdrawn = 0
    for line in summary.splitlines():
        counted = _re.search(
            r"(\d+) publishers scanned; (?:would queue|queued) (\d+)", line
        )
        if counted:
            run.scanned += int(counted.group(1))
            run.queued += int(counted.group(2))
        elif "withdrew" in line:
            run.withdrawn += int(line.split()[1])
    run.save(
        update_fields=["state", "note", "finished_at", "scanned", "queued", "withdrawn"]
    )
    request.session["proposal_receipt"] = {"scan": summary}
    return redirect("review:proposals")


@requires_admin
def schema(request):
    """What a publisher record is, and the words its fields accept.

    The schema itself is a declaration in `datasets/schema.py` and is read
    here rather than edited: which fields are required, and what a value
    has to look like, are decisions that belong in a change somebody
    reviews.

    The vocabularies are not. A new kind of publication is a Tuesday, and
    making somebody ship a deploy for one word means the word waits for a
    deploy -- so the words are rows, and this is where they are added.

    Admin, because it decides what the whole console treats as correct: a
    word added here stops the queue asking about every record that uses
    it, and one retired starts it asking again.
    """
    from datasets.models import VocabularyTerm
    from datasets.publishers import fold_value
    from datasets.schema import ALIASES, FIELDS, VOCABULARY
    from datasets.terms import forget
    from review import syndicators
    from review import vocabulary as review_vocabulary

    notice = ""
    if request.method == "POST":
        vocabulary = (request.POST.get("vocabulary") or "").strip()
        names = {f.vocabulary for f in FIELDS if f.vocabulary}
        # The extraction review's words are kept the same way. What a type
        # or a flag is CALLED is a word; which status a type writes is not,
        # and is not editable here (review/vocabulary.py says why).
        names |= {review_vocabulary.TYPE_WORDS, review_vocabulary.FLAG_WORDS}
        # Syndicator spellings are the same kind of list: what the corpus
        # writes for one wire service, folded to one label. Editable here
        # for the same reason the publisher kinds are -- a new spelling
        # arrives on a Tuesday and should not wait for a deploy.
        names |= {syndicators.SYNDICATOR_WORDS}
        if vocabulary not in names:
            raise Http404("No such vocabulary")
        retire = (request.POST.get("retire") or "").strip()
        if retire:
            # Retired, never deleted. A word no longer offered is still on
            # the records written while it was, and deleting it turns a
            # filter that matched them into one that matches nothing.
            changed = VocabularyTerm.objects.filter(
                vocabulary=vocabulary, value=retire
            ).update(retired=True)
            notice = f"{retire} is no longer offered." if changed else ""
        else:
            # Folded for a publisher vocabulary, where the value is a word
            # somebody typed on a record and "Digital Native" and
            # "digital native" are the same word. NOT folded for the
            # review's, where the value is a key the pipeline writes:
            # folding turns `paywall_stub` into `paywall stub`, which
            # matches no flag and no type, so the rename saved a row
            # nothing would ever read.
            raw = request.POST.get("value") or ""
            value = (
                raw.strip()
                if vocabulary
                in (review_vocabulary.TYPE_WORDS, review_vocabulary.FLAG_WORDS)
                else fold_value(raw)
            )
            if not value:
                raise ValueError("Type the word to add")
            # A word is added to a kind, so it carries that kind's name and
            # the spelling the kind is written as. Adding a kind is the
            # same form with a new name typed into it.
            label = (request.POST.get("label") or "").strip()
            spelling = (request.POST.get("spelling") or "").strip()
            term, made = VocabularyTerm.objects.get_or_create(
                vocabulary=vocabulary,
                value=value,
                defaults={
                    "label": label,
                    "spelling": spelling,
                    "added_by": request.user,
                },
            )
            # A word being RE-said is a revision, not a duplicate. The
            # review vocabularies post an existing value with new words
            # in it -- that is what the rename form is -- and
            # get_or_create alone would find the row and leave it as it
            # was, so the form would report success and change nothing.
            if not made and (
                (label and term.label != label)
                or (spelling and term.spelling != spelling)
            ):
                term.label = label or term.label
                term.spelling = spelling or term.spelling
                term.retired = False
                term.save(update_fields=["label", "spelling", "retired"])
                notice = f"{value} is now {term.label}."
            elif not made and term.retired:
                # Adding a word that was retired brings it back rather
                # than refusing it as already there, which is what
                # somebody typing it again means.
                term.retired = False
                term.save(update_fields=["retired"])
                notice = f"{value} is offered again."
            else:
                notice = f"{value} added." if made else f"{value} was already there."
            AuditLogEntry.objects.create(
                actor=request.user,
                action="schema:term",
                target_table="datasets_vocabularyterm",
                target_ids=[f"{vocabulary}:{value}"],
                after={"value": value, "label": label, "spelling": spelling},
                reason=f"added {value} to {vocabulary}",
            )
        forget(vocabulary)
        # The review's words are cached separately, and a revision nobody
        # can see until the cache expires reads as a form that did
        # nothing.
        review_vocabulary.forget()
        request.session["schema_notice"] = notice
        return redirect("review:schema")

    # Grouped by what a word means, not listed as words.
    #
    # A flat list read "digital counts as Digital written digital native"
    # -- three values in a row with nothing saying which was which. What
    # a reader needs to know is the other way round: these are the kinds a
    # publication can be, and these are the words that mean each one.
    held = {}
    for term in VocabularyTerm.objects.all():
        by_vocabulary = held.setdefault(term.vocabulary, {})
        # The label is the kind; the spelling is what the kind is written
        # as on a record. A kind with no one spelling -- "broadcast",
        # which does not say television or radio -- groups under its own
        # name and offers none.
        kind = by_vocabulary.setdefault(
            term.label or term.value,
            {"kind": term.label or term.value, "spelling": term.spelling, "words": []},
        )
        if term.spelling and not kind["spelling"]:
            kind["spelling"] = term.spelling
        kind["words"].append(term)
    rows = []
    for field in FIELDS:
        kinds = sorted(held.get(field.vocabulary, {}).values(), key=lambda k: k["kind"])
        for kind in kinds:
            kind["words"].sort(key=lambda t: (t.retired, t.value))
        rows.append(
            {
                "key": field.key,
                "label": field.label,
                "need": field.need,
                "required": field.required,
                "asked": field.asked,
                "rule": field.rule,
                "rule_name": field.rule_name,
                "vocabulary": field.vocabulary,
                "note": field.note,
                "kinds": kinds,
                "aliases": sorted(k for k, v in ALIASES.items() if v == field.key),
            }
        )
    return render(
        request,
        "review/schema.html",
        {
            "fields": rows,
            "notice": request.session.pop("schema_notice", ""),
            "vocabulary_rule": VOCABULARY,
            "review": _extraction_review_schema(),
            "syndicators": _syndicator_groups(),
        },
    )


def _syndicator_groups():
    """The syndicator labels and the spellings each covers.

    Seeded in `review/syndicators.py` and overridden by rows, so this
    shows both: the groups that ship and the ones somebody added. A seed
    group with no row still appears, or the page would say the corpus
    folds nothing while it is folding five names into two.
    """
    from datasets.models import VocabularyTerm
    from review.syndicators import SEED, SYNDICATOR_WORDS

    held = {}
    for label, spellings in SEED:
        held[label] = {"label": label, "words": list(spellings), "seeded": True}
    for term in VocabularyTerm.objects.filter(
        vocabulary=SYNDICATOR_WORDS, retired=False
    ):
        label = term.label or term.value
        group = held.setdefault(label, {"label": label, "words": [], "seeded": False})
        if term.value not in group["words"]:
            group["words"].append(term.value)
    return sorted(held.values(), key=lambda g: g["label"])


def _extraction_review_schema():
    """What an extraction review is: the verbs, the types, the flags.

    The half that is declared is shown as declared, with what it writes;
    the half that is words is shown with a form beside it. Read from the
    modules that define them rather than restated here, so a verb or a
    flag added there appears without a second edit -- restating a
    vocabulary on the page that documents it is the drift this page
    exists to make visible.
    """
    from review import dispositions, kernel
    from review import vocabulary as review_vocabulary

    queue = kernel.get("extraction")
    types = []
    for entry in review_vocabulary.content_types():
        value = entry["value"]
        writes = dispositions.TYPE_BECOMES.get(value, "")
        types.append(
            {
                "value": value,
                "label": entry["label"],
                "writes": (
                    "back to where the stage rewinds to"
                    if writes == dispositions.REWIND
                    else writes
                ),
            }
        )
    return {
        "verbs": [
            {"name": verb.name, "label": verb.label, "sublabel": verb.sublabel}
            for verb in queue.verbs
        ],
        "types": types,
        "type_vocabulary": review_vocabulary.TYPE_WORDS,
        "flags": [
            {
                "value": flag,
                "label": review_vocabulary.flag_words(flag, flag, hint)[0],
                "hint": review_vocabulary.flag_words(flag, flag, hint)[1],
            }
            for flag, hint in review_vocabulary.declared_flags()
        ],
        "flag_vocabulary": review_vocabulary.FLAG_WORDS,
    }


PAYWALL_COUNTS_CACHE_KEY = "review.paywall_corpus_counts"
# An hour, because `warm_caches` runs every 45 minutes and a cache that
# expires before the next warm is not warmed at all. At 300s this entry
# was expired for 40 of every 45 minutes, so nearly every visit paid the
# uncached cost -- 104 seconds on 2026-08-29, against a warm 1.7s. The
# other warmed targets (costs, dashboard, crawler counts) were already
# 3600 and did not have the symptom. Keep this above the warm interval.
PAYWALL_COUNTS_CACHE_SECONDS = 3600


def paywall_corpus_counts():
    """What the pipeline could not read past a paywall, and what it did read.

    One query rather than one per publisher, and cached rather than run on
    every load: it aggregates every enrichment row through articles and
    candidate links with no bound, which measured 13 seconds cold and 0.8
    warm against production. The page is a working surface -- somebody
    saves a price and comes straight back to it -- so it was paying that
    on every return.

    An hour, matching the other warmed caches and outliving the
    45-minute `warm_caches` cycle. These numbers move when the pipeline
    runs, which is not while somebody is editing a record.

    The cost is not the 13s the first version measured. The production
    database is db-g1-small on PD_HDD, whose sustained random reads are
    about 0.75 IOPS per GB -- roughly 11 IOPS at 15GB -- against a join
    over `articles` (1.4GB) and `candidate_links` (446MB) with 128MB of
    shared buffers and a 54% buffer hit ratio. Cold, this query has been
    measured at 104 seconds.

    The second half is the evidence for "verified": a sign-in that is
    configured is not a sign-in that works. Seven publishers carry
    credentials and six of them have never produced an article.
    """

    def fetch():
        lost, read = {}, {}
        with connections["crawler"].cursor() as cur:
            cur.execute("""
                SELECT cl.source_id,
                       count(*) FILTER (WHERE e.skip_reason LIKE 'paywall%%'),
                       count(*) FILTER (WHERE e.skip_reason IS NULL)
                FROM article_enrichment e
                JOIN articles a ON a.id = e.article_id
                JOIN candidate_links cl ON cl.id = a.candidate_link_id
                GROUP BY 1
                """)
            for source_id, blocked, extracted in cur.fetchall():
                if blocked:
                    lost[source_id] = blocked
                if extracted:
                    read[source_id] = extracted
        return lost, read

    try:
        return cache.get_or_set(
            PAYWALL_COUNTS_CACHE_KEY, fetch, PAYWALL_COUNTS_CACHE_SECONDS
        )
    except DatabaseError:
        # A cold cache is slow, not broken; an unreachable one must not
        # take the page down with it.
        return fetch()


@requires(WRITE)
def byline_queue(request):
    """The byline strings one dataset shows a defect in, 25 to a page.

    NOT every byline: `byline_review_candidates` is computed by the crawler --
    near-duplicate spellings, a job title riding along after a name, a
    publication name, a contact address, a string that names no person at all.
    On Mizzou that is about 150 strings against 1,824 people, which is a
    session's work rather than a project.

    Everything on a page is answered in ONE submit at the bottom. A decision
    writes `byline_normalizations` and drops the candidate; the crawler applies
    it to `articles.author`, so the permanent record carries the corrected name
    and a re-extraction that writes the raw form again is corrected the same
    way, without anybody reviewing it twice.
    """
    from explorer import scope
    from explorer.scoping import datasets_for
    from review import bylines

    # The bar's dataset (explorer/scope.py). A byline ruling is per
    # dataset, so "All my datasets" asks for one rather than quietly
    # answering for the first (decided 2026-12-09).
    choices = list(datasets_for(request.user, WRITE))
    chosen = scope.current(request).dataset
    dataset = next((d for d in choices if d.slug == chosen), None)

    if request.method == "POST":
        return _submit_bylines(request)

    signal = request.GET.get("signal", "")
    rows, signals, decided = [], [], []
    connected = True
    try:
        if dataset is not None:
            rows = list(bylines.candidates(dataset.id, signal=signal))
            signals = bylines.signal_counts(dataset.id)
            decided = list(bylines.decided(dataset.id))
            for row in decided:
                row.label = bylines.DECISION_LABELS.get(row.decision, row.decision)
    except DatabaseError:
        connected = False

    page = Paginator(rows, PAGE_OF_BYLINES).get_page(request.GET.get("page"))
    shown = list(page.object_list)
    if connected and shown:
        try:
            # The stories of every row on the page in ONE query. Reading them per
            # row was two unindexed `author LIKE '%name%'` scans a row -- 50 a
            # page, and a page is re-read after every submit.
            stories = bylines.articles_naming_any(
                dataset.id, [row.raw_byline for row in shown]
            )
            for row in shown:
                row.newsrooms = bylines.host_choices(row, stories[row.raw_byline])
                # THE OWNERS AS THE CORPUS READS THEM NOW, not as the candidate
                # recorded them. `candidate.owners` is a snapshot the crawler
                # wrote when it computed the row, so a correction to
                # `sources.owner` is invisible here until the next refresh: the
                # misspelling "McClathy" was fixed on www.kansascity.com on
                # 2026-09-23 and six candidate rows went on printing it.
                #
                # The candidate's own list is the fallback, for a row whose
                # stories nothing matches -- a byline the page prints and
                # nothing stored has no articles carrying the name.
                row.owners_now = sorted(
                    {room["owner"] for room in row.newsrooms if room["owner"]}
                ) or list(row.owners or ())
        except DatabaseError:
            connected = False
    params = request.GET.copy()
    params.pop("page", None)
    return render(
        request,
        "review/bylines.html",
        {
            "crawler_connected": connected,
            "rows": shown,
            "page": page,
            "params": params,
            "remaining": sum(count for _, _, count in signals),
            "signals": signals,
            "signal": signal,
            "datasets": choices,
            # Only a dataset this person may work: one they can read but
            # not write reads as "choose a dataset", not as an empty page.
            "dataset": dataset.slug if dataset is not None else "",
            "scope_dates_apply": False,
            "decided": decided,
            "decision_labels": bylines.DECISION_LABELS,
            # The extraction queue's own dispositions, not a second list beside
            # it: "these are wire stories" is the same answer that queue takes.
            "exclusion_types": bylines.exclusion_types(),
        },
    )


#: How many bylines make a page, and so how many one submit disposes of.
PAGE_OF_BYLINES = 25


@require_POST
@requires(WRITE)
def _submit_bylines(request):
    """Dispose of everything on the page at once, and come back to the queue.

    Redirect rather than render: the decided strings are gone from the queue, and
    a re-POST on refresh would decide them again with whatever was in the form.
    Back to the first page, because what was decided has left it.

    A page with anything wrong in it is refused whole and writes nothing.
    """
    from explorer.scoping import datasets_for
    from review import bylines

    slug = request.POST.get("dataset", "")
    dataset = next(
        (d for d in datasets_for(request.user, WRITE) if d.slug == slug), None
    )
    if dataset is None:
        return HttpResponseBadRequest("Not a dataset you can review")

    query = urlencode(
        {
            k: v
            for k, v in (("dataset", slug), ("signal", request.POST.get("signal", "")))
            if v
        }
    )
    back = f"{reverse('review:bylines')}?{query}"

    try:
        instructions = bylines.read_page(request.POST)
        if not instructions:
            messages.info(request, "Nothing on the page was changed.")
            return redirect(back)
        done = bylines.apply_page(dataset, instructions, request.user)
    except bylines.PageError as error:
        for problem in error.problems:
            messages.error(request, problem)
        messages.error(request, "Nothing was saved. Fix those and submit again.")
        return redirect(back)
    except ValueError as problem:
        return HttpResponseBadRequest(str(problem))

    messages.success(
        request,
        f"{done['rows']} bylines dealt with: {done['decisions']} decided, "
        f"{done['stories']} stories re-disposed, {done['edited']} bylines "
        f"changed on single stories.",
    )
    return redirect(back)


@requires(WRITE)
def byline_report(request):
    """The two reports the review exists to produce, for one dataset.

    Unique local bylines with the hosts each appears on, and unique hosts with
    how many distinct bylines each carries. Both read the decisions, so both
    say what the review has established rather than what a parser produced.
    """
    from explorer import scope
    from explorer.scoping import datasets_for
    from review import bylines

    # The bar's dataset (explorer/scope.py). A byline ruling is per
    # dataset, so "All my datasets" asks for one rather than quietly
    # answering for the first (decided 2026-12-09).
    choices = list(datasets_for(request.user, WRITE))
    chosen = scope.current(request).dataset
    dataset = next((d for d in choices if d.slug == chosen), None)
    which = "hosts" if request.GET.get("report") == "hosts" else "bylines"

    rows = []
    connected = True
    try:
        if dataset is not None:
            rows = (
                bylines.hosts_with_bylines(dataset.id)
                if which == "hosts"
                else bylines.bylines_with_hosts(dataset.id)
            )
    except DatabaseError:
        connected = False

    if request.GET.get("format") == "csv" and dataset is not None:
        import csv as csv_module

        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="{which}-{dataset.slug}.csv"'
        )
        response.write("\ufeff")
        writer = csv_module.writer(response, lineterminator="\n")
        if which == "hosts":
            writer.writerow(["host", "owner", "unique bylines", "articles"])
            for row in rows:
                writer.writerow(
                    [row["host"], row["owner"], row["bylines"], row["articles"]]
                )
        else:
            writer.writerow(["byline", "articles", "hosts", "owners"])
            for row in rows:
                # " | " between hosts: a comma inside a CSV cell reads as a
                # column break to every viewer that is not a CSV parser.
                writer.writerow(
                    [
                        row["byline"],
                        row["articles"],
                        " | ".join(row["hosts"]),
                        " | ".join(row["owners"]),
                    ]
                )
        return response

    page = Paginator(rows, 100).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(
        request,
        "review/byline_report.html",
        {
            "crawler_connected": connected,
            "rows": page.object_list,
            "page": page,
            "params": params,
            "total": len(rows),
            "which": which,
            "datasets": choices,
            # Only a dataset this person may work: one they can read but
            # not write reads as "choose a dataset", not as an empty page.
            "dataset": dataset.slug if dataset is not None else "",
            "scope_dates_apply": False,
        },
    )


@requires(WRITE)
def paywalls(request):
    """Publishers we cannot read, and what it would take to read them.

    The pipeline already knows: an article it could not extract because a
    paywall stood in the way is skipped with a paywall reason, and 57
    publishers have those. None of them was marked as paywalled, because
    until now there was nowhere to mark it and nothing showing who to
    mark. So this ranks them by how many articles are being lost.

    Whoever reviews a dataset can work its paywalls: which publishers are
    behind one, what a subscription costs and where to sign in are the
    same kind of judgement as the rest of the queue, made about the
    datasets that person already reviews.

    Storing a credential is not. It writes a secret into the crawler's
    project, where the extractor reads it, so it stays with the
    administrators -- and the page shows the rest to everybody else
    rather than hiding a list somebody can act on.
    """

    from accounts.access import is_application_admin
    from datasets.paywall import PERIODS
    from explorer.models import DatasetSource, Source
    from explorer.scoping import datasets_for, narrow
    from review.credentials import PROJECT, CredentialError, secret_name_for, store

    reachable = narrow(Source.objects.all(), request.user, WRITE, source_path="id")

    if request.method == "POST":
        source = reachable.filter(id=request.POST.get("source_id", "")).first()
        if source is None:
            raise Http404("No such publisher")
        notice = ""
        # The same validator the record page uses, so the two cannot
        # disagree about what an amount is -- and the price and the
        # sign-in page are recorded here because this is where somebody
        # decides them: they are looking at the site to answer whether it
        # has a paywall at all.
        from datasets.paywall import paywall_from_form

        errors = []
        changes = paywall_from_form(request.POST, errors)
        if errors:
            request.session["paywall_notice"] = " ".join(errors)
            return _back_to_paywalls(request)

        # The box says "no paywall", so saving with it ticked is somebody
        # ruling the publisher out and saving without it is confirming
        # what the page already says: these are publishers the extractor
        # could not read past a paywall.
        from review.models import PaywallDismissal

        ruled_out = bool(request.POST.get("no_paywall"))
        changes["has_paywall"] = not ruled_out
        if ruled_out:
            # Kept here rather than on the record: `has_paywall` is false
            # on every publisher nobody has looked at, so it cannot tell
            # "decided against" from "not yet decided" and the page would
            # ask again for ever.
            PaywallDismissal.objects.update_or_create(
                source_id=source.id,
                defaults={
                    "source_label": source.canonical_name or source.host,
                    "decided_by": request.user,
                },
            )
        else:
            PaywallDismissal.objects.filter(source_id=source.id).delete()
        username = (request.POST.get("username") or "").strip()
        password = (request.POST.get("password") or "").strip()
        if (username or password) and not is_application_admin(request.user, APP):
            # Refused rather than ignored: a credential somebody typed and
            # believes is stored is worse than one they were told to hand
            # to an administrator.
            #
            # Kept in `notice` rather than written to the session here:
            # the save below writes its own, and a message written twice
            # is the second one.
            notice = (
                "Credentials are stored by an administrator. The rest of "
                "this row was saved."
            )
            username = password = ""
        if username or password:
            try:
                name = store(
                    source.host_norm or source.host,
                    {"username": username, "password": password},
                )
            except CredentialError as exc:
                request.session["paywall_notice"] = str(exc)
                return _back_to_paywalls(request)
            changes["auth_secret_name"] = name
            notice = f"Credentials stored as {name}."
        audited_update(
            request.user,
            [source],
            changes,
            action="source:paywall",
            reason=request.POST.get("reason", "") or "reviewed the paywall",
        )
        request.session["paywall_notice"] = notice or "Saved."
        return _back_to_paywalls(request)

    lost, read = paywall_corpus_counts()

    # One directory at a time. Fifty-seven publishers across four states
    # is a list nobody works end to end, and whose paywalls are worth
    # paying for is a question somebody asks about one directory.
    #
    # Offered from the datasets this person may write, because that is
    # what the page acts on -- and `requires` has already refused a
    # dataset in the query string they have no grant for.
    choices = datasets_for(request.user, WRITE)
    from explorer import scope

    # The bar's dataset (explorer/scope.py). Paywalls have no date.
    chosen = scope.current(request).dataset
    # What somebody has already ruled out, so the page does not ask again.
    # A record that says it is paywalled is on the page whatever was
    # ruled here: the record is the stronger statement, and ticking the
    # box on it is how a publisher comes back.
    from review.models import PaywallDismissal

    ruled_out = set(PaywallDismissal.objects.values_list("source_id", flat=True))
    candidates = reachable.filter(
        Q(id__in=list(lost)) | Q(has_paywall=True) | Q(requires_login=True)
    ).exclude(Q(id__in=ruled_out) & Q(has_paywall=False))
    if chosen and choices.filter(slug=chosen).exists():
        candidates = candidates.filter(
            id__in=DatasetSource.objects.filter(dataset__slug=chosen).values_list(
                "source_id", flat=True
            )
        )
    else:
        chosen = ""

    # Whether the extractor already signs in. The two halves are
    # different work: one needs a subscription bought and a credential
    # stored, the other is being read today and is on the page because it
    # was once not.
    # Three states, because credentials alone are not enough:
    #
    #   credentialed  a subscription exists and its secret is stored
    #   configured    the extractor is set to sign in with it
    #   verified      it worked -- articles have been read since
    #
    # "Automated" was all three at once and true of seven publishers, six
    # of which have never produced an article.
    sign_in = (request.GET.get("sign_in") or "").strip()
    if sign_in == "none":
        candidates = candidates.filter(auth_secret_name__isnull=True)
    elif sign_in == "credentialed":
        candidates = candidates.filter(auth_secret_name__isnull=False)
    elif sign_in == "configured":
        candidates = candidates.filter(
            auth_secret_name__isnull=False, requires_login=True
        )
    elif sign_in == "verified":
        candidates = candidates.filter(
            auth_secret_name__isnull=False, requires_login=True, id__in=list(read)
        )
    else:
        sign_in = ""

    # The last thing somebody wrote about each publisher, so the comment
    # box is not written into a void. `reason` already reaches the audit
    # entry -- the form posts it and `record` stores it -- it just had
    # nowhere to be typed and nowhere to be read.
    from audit.models import AuditLogEntry

    last_comment = {}
    for entry in (
        AuditLogEntry.objects.filter(target_table="sources")
        .exclude(reason="")
        .exclude(reason="reviewed the paywall")
        .order_by("-timestamp")[:400]
    ):
        for target in entry.target_ids or []:
            last_comment.setdefault(
                str(target), (entry.reason, entry.timestamp, entry.actor)
            )

    rows = []
    for source in candidates:
        rows.append(
            {
                "id": source.id,
                "name": source.canonical_name or source.host,
                "host": source.host_norm or source.host,
                "owner": (source.owner or "").strip(),
                "lost": lost.get(source.id, 0),
                "read": read.get(source.id, 0),
                # What stage this publisher's sign-in has reached. Named
                # rather than counted, because each is a different piece
                # of work: buy a subscription, configure the extractor,
                # then prove it reads.
                "stage": (
                    "verified"
                    if source.auth_secret_name
                    and source.requires_login
                    and read.get(source.id)
                    else (
                        "configured"
                        if source.auth_secret_name and source.requires_login
                        else "credentialed" if source.auth_secret_name else ""
                    )
                ),
                "has_paywall": source.has_paywall,
                "requires_login": source.requires_login,
                "auth_type": source.auth_type or "",
                # Whether one exists, never what is in it.
                "secret": source.auth_secret_name or "",
                "expected_secret": secret_name_for(source.host_norm or source.host),
                "cost": source.subscription_cost,
                "period": source.subscription_period or "",
                "login_url": source.login_url
                or (source.auth_config or {}).get("login_url", ""),
                "last_comment": last_comment.get(str(source.id), ("", None, None)),
            }
        )
    # The most articles first: that is the size of the hole each one
    # leaves, and the order somebody would work them in.
    rows.sort(key=lambda r: (-r["lost"], r["name"].lower()))

    if request.GET.get("format") == "csv":
        # The same list, in the same order, filtered the same way: a
        # report of one directory's paywalls is what somebody takes to
        # the person who decides what to subscribe to.
        import csv as csv_module
        import io

        buffer = io.StringIO()
        writer = csv_module.writer(buffer)
        writer.writerow(
            [
                "publisher",
                "url",
                "login page",
                "subscription cost",
                "per",
                "articles lost",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row["name"],
                    f"https://{row['host']}",
                    row["login_url"],
                    "" if row["cost"] is None else row["cost"],
                    # The period travels with the amount. A cost without
                    # it is a number nobody can read: $12 a month and $12
                    # a year are different subscriptions.
                    row["period"],
                    row["lost"],
                ]
            )
        stem = "-".join(part for part in ("paywalls", chosen, sign_in) if part)
        response = HttpResponse(
            buffer.getvalue(), content_type="text/csv; charset=utf-8"
        )
        response["Content-Disposition"] = f'attachment; filename="{stem}.csv"'
        return response

    return render(
        request,
        "review/paywalls.html",
        {
            "scope_dates_apply": False,
            "rows": rows,
            "total_lost": sum(r["lost"] for r in rows),
            "datasets": choices,
            "dataset": chosen,
            "periods": PERIODS,
            "sign_in": sign_in,
            # Who may store one. The rest of the page is the same for
            # everybody who reviews these datasets.
            "may_store": is_application_admin(request.user, APP),
            "project": PROJECT,
            "notice": request.session.pop("paywall_notice", ""),
        },
    )


# --------------------------------------------------------------------
# The discovery queue
# --------------------------------------------------------------------

#: The cohort the queue opens on. March is where the reviewed corpus is,
#: and a queue that opens on 236,160 rows opens on nothing anybody can
#: act on. Timezone-aware, because `discovered_at` is compared against
#: these and a naive bound is read in whatever zone the process happens
#: to be in.
DISCOVERY_COHORT = (
    datetime(2026, 3, 1, tzinfo=UTC),
    datetime(2026, 4, 1, tzinfo=UTC),
)


def _subject_of(verification):
    """What a decision about this row is keyed on."""
    return str(verification.candidate_link_id or verification.id)


def _decided_candidate_links(rows):
    """{subject id: verb} for the links already answered, in one query.

    The verb and not just the fact, because the Decision filter offers
    "restored" and "confirmed" separately -- a reviewer asking what they
    marked last week is asking which way.
    """
    from review.models import ReviewDecision

    ids = {_subject_of(row) for row in rows}
    if not ids:
        return {}
    return dict(
        ReviewDecision.objects.filter(
            subject_type="candidate_link", subject_id__in=list(ids)
        ).values_list("subject_id", "verb")
    )


def _discovery_rows(stratum, start, end, dataset="", user=None):
    """One stratum's rows, drawn and annotated with how they were drawn.

    `dataset` is the dataset's id (links carry the id). Narrowed to the
    publishers `user` may write on, as every other queue is: a scoped
    reviewer used to see, and be offered decisions on, every dataset's
    links.
    """
    from django.db.models import Exists, OuterRef

    from explorer.models import Article, UrlVerification
    from explorer.scoping import narrow
    from review import discovery

    base = (
        UrlVerification.objects.select_related(
            "candidate_link", "candidate_link__source"
        )
        # Whether the pipeline ever fetched it, which is what tells a
        # rejection by the URL rule apart from one made after reading the
        # body. Both live in the crawler database, so this is a plain
        # subquery rather than a cross-database round trip.
        .annotate(
            was_fetched=Exists(
                Article.objects.filter(candidate_link_id=OuterRef("candidate_link_id"))
            )
        ).filter(discovery.predicate(stratum))
    )
    base = discovery.in_cohort(base, start, end)
    if dataset:
        base = base.filter(candidate_link__dataset_id=dataset)
    if user is not None:
        base = narrow(base, user, WRITE, source_path="candidate_link__source_id")
    population = base.count()
    rows = list(discovery.drawn(base, stratum))
    probability = discovery.inclusion_probability(stratum, population)
    for row in rows:
        row._stratum = stratum
        row._probability = probability
    return rows, population, probability


@requires(WRITE)
def discovery_queue(request):
    """URLs the pipeline judged before any body was fetched.

    The subject is a candidate link: a URL, its publisher, and the
    verdict verification recorded. There is nothing to read, so the live
    URL is the record's primary affordance and opens in its own tab --
    a reviewer cannot answer "is this a story" without looking at it.
    """
    from review import discovery

    if request.method == "POST":
        return _submit_discovery_decisions(request)

    from explorer import scope
    from explorer.models import Dataset

    # The bar's dates, on when each link was found: an unfetched link has
    # no publish date. Its dataset by id, which is what links carry.
    selected = scope.current(request)
    start, end = discovery.window_for(
        scope.params(request), default_days=discovery.MAX_AGE_DAYS
    )
    if not request.GET.get("decision"):
        # The work to do is never older than MAX_AGE_DAYS; looking back
        # at answers (the Decision filter) keeps the chosen window.
        start, end = discovery.waiting_window(start, end)
    dataset = ""
    if selected.dataset:
        dataset = (
            Dataset.objects.filter(slug=selected.dataset)
            .values_list("id", flat=True)
            .first()
            or ""
        )
    chosen = request.GET.get("stratum", discovery.DOUBTFUL)
    if chosen not in discovery.STRATUM_LABELS:
        chosen = discovery.DOUBTFUL

    params = request.GET.copy()
    params.pop("page", None)
    stratum_params = params.copy()
    stratum_params.pop("stratum", None)

    queue_def = _kernel.get(discovery.DISCOVERY_QUEUE_KEY)
    # What has already been said about a row. "Including decided" was a
    # link that could only be on or off; this is the same control the
    # other two queues now carry, named by the verb's own past tense.
    wanted = request.GET.get("decision", "")

    strata, rows, population, probability = [], [], 0, 1.0
    # The chosen stratum's own progress. "Showing 50 of 746" set a
    # page length against the whole band: both true, unrelated, and
    # the 746 never moved however many rows were answered.
    chosen_drawn = chosen_decided = 0
    connected = True
    try:
        drawn = {}
        for key, _label, _description in discovery.STRATA:
            drawn[key] = _discovery_rows(key, start, end, dataset, request.user)

        # Every stratum's rows, resolved against the decisions in one
        # query. The counts on the chips used to be `len(drawn)`, taken
        # before the decided rows were removed, so a chip said 746 and
        # went on saying 746 however many of them had been answered --
        # the one number a reviewer works down.
        answered = _decided_candidate_links(
            row for rows_, _size, _p in drawn.values() for row in rows_
        )

        def _left(rows_):
            if wanted == "any":
                return list(rows_)
            if wanted:
                # Answered with this verb, which is the question a
                # reviewer asks afterwards: what did I mark, and was I
                # right.
                return [r for r in rows_ if answered.get(_subject_of(r)) == wanted]
            return [r for r in rows_ if _subject_of(r) not in answered]

        for key, label, description in discovery.STRATA:
            drawn_rows, size, _p = drawn[key]
            remaining = _left(drawn_rows)
            strata.append(
                {
                    "key": key,
                    "label": label,
                    "description": description,
                    "count": len(remaining),
                    "drawn": len(drawn_rows),
                    "decided": len(drawn_rows) - len(remaining),
                    "population": size,
                    "selected": key == chosen,
                }
            )
            if key == chosen:
                rows, population, probability = remaining, size, _p
                chosen_drawn = len(drawn_rows)
                chosen_decided = len(drawn_rows) - len(remaining)
    except DatabaseError:
        connected = False
        answered = {}

    # The margin is a log-odds score whose scale means nothing to a
    # reader. Its percentile within the cohort does.
    cuts = discovery.margin_cuts(start, end) if rows else []
    for row in rows:
        row.offered_verbs = queue_def.offered(row)
        row.percentile = discovery.percentile(row.verification_confidence, cuts)
        # Two columns, two different questions, and they used to answer
        # each other's. "What the pipeline said" printed a raw status
        # while "What the model said" printed "the pipeline dropped it
        # anyway" -- so a wire row read `wire` in one cell and "dropped"
        # in the next, which are opposite claims about the same event.
        # Two questions, in the order they happened. storysniffer decided
        # whether the URL went any further; what happened next is only
        # meaningful where it said yes.
        row.sniffer_verdict, row.sniffer_confidence = discovery.what_storysniffer_said(
            row.storysniffer_result, row.verification_confidence
        )
        row.outcome_kind, row.outcome = discovery.what_happened_after(
            row.storysniffer_result,
            row.new_status,
            getattr(row, "was_fetched", None),
        )
        row.disagrees = discovery.storysniffer_was_wrong(
            row.storysniffer_result,
            row.new_status,
            getattr(row, "was_fetched", None),
        )

    # Before pagination: what is left to answer in this stratum, which is
    # the number that moves as a reviewer works.
    remaining_here = len(rows)
    page = Paginator(rows, 50).get_page(request.GET.get("page"))
    return render(
        request,
        "review/discovery.html",
        {
            "crawler_connected": connected,
            "strata": strata,
            "facets": [
                dict(
                    stratum,
                    href=(
                        "?"
                        + stratum_params.urlencode()
                        + ("" if stratum["selected"] else f"&stratum={stratum['key']}")
                    ),
                    note=stratum["description"],
                )
                for stratum in strata
            ],
            "facet_label": "Which rows",
            "decisions": queue_def.verbs,
            "stratum": chosen,
            "stratum_label": discovery.STRATUM_LABELS.get(chosen, ""),
            "population": population,
            "remaining": remaining_here,
            "drawn_count": chosen_drawn,
            "decided_here": chosen_decided,
            "probability": probability,
            "params": params,
            "stratum_params": stratum_params,
            "state": request.GET.get("state", ""),
            "cohort_start": start,
            "cohort_end": end,
            "page": page,
            "rows": page.object_list,
            "queue_verbs": queue_def.verbs,
            "decided": sum(s["decided"] for s in strata),
            "receipt": _receipt_counts(request.session.pop("discovery_receipt", None)),
        },
    )


@require_POST
@requires(WRITE)
def _submit_discovery_decisions(request):
    """Apply a session of discovery decisions.

    The same submit path every other queue uses, so the receipt, the
    audit entry and the already-answered filter are the ones that already
    exist rather than a second implementation of them.
    """
    from explorer.models import UrlVerification
    from review import discovery
    from review import submit as review_submit

    queue_def = _kernel.get(discovery.DISCOVERY_QUEUE_KEY)
    decisions = review_submit.posted(request.POST)

    subjects = {}
    for row in UrlVerification.objects.select_related("candidate_link").filter(
        candidate_link_id__in=list(decisions)
    ):
        key = str(row.candidate_link_id or row.id)
        # The stratum travels on the form: sample membership follows from
        # nothing about the row, so it cannot be recomputed here.
        row._stratum = request.POST.get(f"stratum-{key}", "")
        row._probability = float(request.POST.get(f"probability-{key}", "1") or 1)
        subjects[key] = row

    receipt = review_submit.submit(queue_def, decisions, subjects, request.user)
    request.session["discovery_receipt"] = dict(receipt, queue=queue_def.key)
    # The same fault as the geography queue's: `urlencode(QueryDict)`
    # writes list reprs and resets every filter on submit.
    return redirect(f"{reverse('review:discovery')}?{request.GET.urlencode()}")


# --------------------------------------------------------------------
# The classification queue
# --------------------------------------------------------------------


def _story_text(article):
    """The whole cleaned body, as paragraphs (`readable_text`).

    The whole story, as the V1 coders read it: the pilot compares V2
    answers with V1 answers on the same stories, and an answer given on
    the first 250 words is not an answer on the same story. The queue
    used to cut the body to about what the model reads (512 BERT tokens,
    350-400 words); that measured the coder against the model's window
    at the cost of measuring them against each other.

    `text` only, never `raw`. The raw capture is the whole page: dates,
    photo captions, menus, cookie notices. A coder is given the headline
    and the story text and nothing else, and a story with no cleaned
    text is shown with none -- which the coder rejects as a technical
    error rather than coding from page furniture. Classifying the raw
    capture is also how 3% of stored articles got a CIN label derived
    from a list of section names.
    """
    from review.classification import readable_text

    value = getattr(article, "text", None)
    return readable_text(value) if isinstance(value, str) else ""


@requires(CLASSIFY)
def geography_labeling_queue(request):
    """The geography question's queue: the same queue, geography
    assignments only (Labeling -> Story geography)."""
    from review.geography_icr import GEOGRAPHY

    return classification_queue(request, task=GEOGRAPHY)


@requires(CLASSIFY)
def classification_queue(request, task=None):
    """One assigned story at a time: headline, body, and a judgement.

    No filters. Not by dataset, not by date, not by publisher — choosing
    what to look at is how a sample stops being one, and the coder is
    shown what the draw assigned them.

    Nothing about the pipeline's own opinion appears: no CIN label, no
    confidence, no status, no wire flag. A label produced by somebody who
    has seen the model's answer cannot be used to score the model.
    """
    from review.classification import (
        ClassificationAssignment,
        ClassificationCohort,
        ClassificationDecision,
        CodebookVersion,
        give_a_coder_their_stories,
        stories_for,
    )
    from review.geography_icr import CIN, GEOGRAPHY, GeographyDecision, is_geography

    # Each labeling question has its own queue in the sidebar. This one
    # is CIN; Story geography calls it with the geography task.
    task = task or CIN

    if request.method == "POST":
        if "answer_class" in request.POST:
            return _submit_geography(request)
        return _submit_classification(request)

    # A coder added before they had ever signed in has a grant from
    # their first sign-in and no stories. They get them here, not when
    # an admin remembers to press a button.
    give_a_coder_their_stories(request.user)
    # An admin's answer is "everything", which is not a list of slugs.
    # Read as one it matched no cohort, and an admin who had been given
    # stories opened the queue to an empty page.
    from accounts.access import ALL_SCOPES

    scopes = scopes_for(request.user, CLASSIFY)
    cohorts = ClassificationCohort.objects.all()
    if scopes is not ALL_SCOPES:
        cohorts = cohorts.filter(slug__in=scopes or [])
    if task == GEOGRAPHY:
        cohorts = cohorts.filter(round__task=GEOGRAPHY)
    else:
        cohorts = cohorts.exclude(round__task=GEOGRAPHY)
    outstanding = (
        ClassificationAssignment.objects.filter(
            assigned_to=request.user, completed_at__isnull=True, cohort__in=cohorts
        )
        # A story this coder has already answered, wherever, is not
        # offered again: one answer per coder per story is a database
        # rule, and saving a second was a server error. Two batches
        # drawn at once before the batch lock could share a story. Per
        # question: a story placed on the map can still be categorised.
        .exclude(
            Q(
                article_id__in=ClassificationDecision.objects.filter(
                    decided_by=request.user
                ).values("article_id")
            )
            & ~Q(cohort__round__task=GEOGRAPHY)
        )
        .exclude(
            Q(
                article_id__in=GeographyDecision.objects.filter(
                    decided_by=request.user
                ).values("article_id")
            )
            & Q(cohort__round__task=GEOGRAPHY)
        )
        .select_related("cohort", "cohort__round")
        # A random order, fixed when each assignment was made. Work made
        # in one step -- a batch stored category by category, a set of
        # check stories -- is then not met in the order it was made.
        .order_by("position", "id")
    )

    assignment = outstanding.first()
    article = None
    if assignment is not None:
        # A crawler article, or a story loaded from outside the crawler.
        article = stories_for([assignment.article_id]).get(assignment.article_id)

    body = _story_text(article) if article is not None else ""

    if assignment is not None and is_geography(assignment.cohort):
        return _geography_screen(
            request,
            assignment,
            article,
            body,
            remaining=outstanding.count(),
            done=GeographyDecision.objects.filter(decided_by=request.user).count(),
        )

    done = ClassificationDecision.objects.filter(decided_by=request.user).count()
    # An admin is offered each open batch of this question to preview:
    # the coding screen on its stories, answers checked and never saved.
    preview_batches = []
    if is_application_admin(request.user, APP):
        open_batches = ClassificationCohort.objects.filter(
            closed_at__isnull=True, round__isnull=False
        ).select_related("round")
        if task == GEOGRAPHY:
            open_batches = open_batches.filter(round__task=GEOGRAPHY)
        else:
            open_batches = open_batches.exclude(round__task=GEOGRAPHY)
        preview_batches = list(open_batches.order_by("-number"))
    # Everything a coder is shown comes from the codebook version their
    # cohort is coded under, so two cohorts under different definitions
    # can be open at once and neither sees the other's.
    codebook = assignment.cohort.codebook if assignment else CodebookVersion.current()
    return render(
        request,
        "review/classification.html",
        {
            "assignment": assignment,
            "article": article,
            "body": body,
            # (stored, shown). The stored label is the model's class
            # name; the version may show it under another.
            "labels": codebook.label_choices(),
            # What each category covers and the action test for it.
            "guidance": codebook.guidance_rows(),
            "instructions": codebook.paragraphs(),
            "rejections": codebook.rejection_choices(),
            "remaining": outstanding.count(),
            "done": done,
            # The geography queue, empty, is not about information needs.
            "geography_only": task == GEOGRAPHY,
            "preview_batches": preview_batches,
        },
    )


@require_POST
@requires(CLASSIFY)
def _submit_classification(request):
    """Record one coder's judgement and close their assignment."""
    from django.utils import timezone

    from review.classification import (
        CIN_LABELS,
        ClassificationAssignment,
        ClassificationDecision,
        ClassificationSample,
        add_third_coder,
        judge_check_stories,
    )

    assignment = (
        ClassificationAssignment.objects.filter(
            pk=request.POST.get("assignment"),
            assigned_to=request.user,
            completed_at__isnull=True,
        )
        .select_related("cohort")
        .first()
    )
    if assignment is None:
        # Somebody else's assignment, or one already answered. Not an
        # error worth a page: the queue simply moves on.
        return redirect("review:classification")

    primary = (request.POST.get("primary") or "").strip()
    secondary = (request.POST.get("secondary") or "").strip()
    reject = (request.POST.get("reject") or "").strip()
    if not primary and not reject:
        messages.error(request, "Choose a category, or say why you cannot.")
        return redirect("review:classification")

    # A rejection is not a label. Storing one as a category is what made
    # the historical primary column unusable without filtering.
    if reject:
        primary, secondary = "", ""

    # Only what this cohort's codebook offers. A V1 cohort cannot record
    # a rejection V2 added, and nothing outside the vocabulary is stored.
    codebook = assignment.cohort.codebook
    if (
        (primary and primary not in CIN_LABELS)
        or (secondary and secondary not in CIN_LABELS)
        or (reject and reject not in codebook.rejections)
    ):
        messages.error(request, "That is not one of the choices offered.")
        return redirect("review:classification")

    # Already answered in another batch: the first answer stands, and the
    # duplicate assignment is closed rather than failing the insert.
    if ClassificationDecision.objects.filter(
        article_id=assignment.article_id, decided_by=request.user
    ).exists():
        assignment.completed_at = timezone.now()
        assignment.save(update_fields=["completed_at"])
        return redirect("review:classification")

    sample = ClassificationSample.objects.filter(
        cohort=assignment.cohort, article_id=assignment.article_id
    ).first()

    ClassificationDecision.objects.create(
        cohort=assignment.cohort,
        article_id=assignment.article_id,
        decided_by=request.user,
        primary_label=primary,
        secondary_label=secondary,
        reject_reason=reject,
        codebook_version=codebook,
        is_check=assignment.is_check,
        stratum=getattr(sample, "stratum", ""),
        inclusion_probability=getattr(sample, "inclusion_probability", 1.0),
        dataset_id=getattr(sample, "dataset_id", ""),
        seconds_spent=_seconds_spent(request.POST.get("opened_at")),
    )
    assignment.completed_at = timezone.now()
    assignment.save(update_fields=["completed_at"])
    if assignment.is_check:
        # Judged once, when a coder reaches their fortieth.
        if assignment.cohort.round is not None:
            judge_check_stories(assignment.cohort.round)
    else:
        # Where the first two coders differ, the round may ask for a third.
        add_third_coder(assignment.cohort, assignment.article_id)
    return redirect("review:classification")


def _geography_screen(
    request, assignment, article, body, *, remaining, done, extra=None
):
    """Where is this story about? The map in place of the category menu.

    The same story column as the CIN screen, and the same blindness: no
    publisher, URL, date or byline, and never the pipeline's own
    placement (docs/GEOGRAPHY_ICR_DATADESK.md, G-WP2).
    """
    from review.classification import ClassificationSample
    from review.geo_resolve import built_states
    from review.geography_icr import (
        CLASSES,
        PIN_VIEW_KM,
        guide_paragraphs,
        map_start,
        state_choices,
    )

    sample = ClassificationSample.objects.filter(
        cohort=assignment.cohort, article_id=assignment.article_id
    ).first()
    return render(
        request,
        "review/geography_coding.html",
        {
            "assignment": assignment,
            "article": article,
            "body": body,
            "classes": CLASSES,
            "guide": guide_paragraphs(assignment.cohort.codebook.instructions),
            "states": state_choices(),
            "start_state": map_start(getattr(sample, "dataset_id", "")),
            "place_states": built_states(),
            "pin_view_km": PIN_VIEW_KM,
            "tile_key": settings.CARTO_BASEMAPS_KEY,
            "remaining": remaining,
            "done": done,
            **(extra or {}),
        },
    )


@require_POST
@requires(CLASSIFY)
def _submit_geography(request):
    """Record where one coder says a story is, and close their assignment.

    The pins are resolved again here and the server's answer is the one
    kept: the browser's resolution is for the coder to see, not to be
    trusted (review.geo_resolve).
    """
    from django.utils import timezone

    from review.classification import ClassificationAssignment, ClassificationSample
    from review.geography_icr import (
        GeographyDecision,
        add_third_coder,
        clean_answer,
        is_geography,
        map_start,
    )

    assignment = (
        ClassificationAssignment.objects.filter(
            pk=request.POST.get("assignment"),
            assigned_to=request.user,
            completed_at__isnull=True,
        )
        .select_related("cohort", "cohort__round")
        .first()
    )
    if assignment is None or not is_geography(assignment.cohort):
        return redirect("review:geography_labeling")

    try:
        sample = ClassificationSample.objects.filter(
            cohort=assignment.cohort, article_id=assignment.article_id
        ).first()
        answer = clean_answer(
            request.POST.get("answer_class"),
            request.POST.get("pins"),
            request.POST.get("counties"),
            request.POST.get("state"),
            home_state=map_start(getattr(sample, "dataset_id", "")),
        )
    except ValueError as error:
        messages.error(request, str(error))
        return redirect("review:geography_labeling")

    if GeographyDecision.objects.filter(
        article_id=assignment.article_id, decided_by=request.user
    ).exists():
        assignment.completed_at = timezone.now()
        assignment.save(update_fields=["completed_at"])
        return redirect("review:geography_labeling")

    GeographyDecision.objects.create(
        cohort=assignment.cohort,
        article_id=assignment.article_id,
        decided_by=request.user,
        codebook_version=assignment.cohort.codebook,
        is_check=assignment.is_check,
        stratum=getattr(sample, "stratum", ""),
        inclusion_probability=getattr(sample, "inclusion_probability", 1.0),
        dataset_id=getattr(sample, "dataset_id", ""),
        seconds_spent=_seconds_spent(request.POST.get("opened_at")),
        **answer,
    )
    assignment.completed_at = timezone.now()
    assignment.save(update_fields=["completed_at"])
    if not assignment.is_check:
        # Where the first two coders disagree, a pilot asks for a third.
        add_third_coder(assignment.cohort, assignment.article_id)
    return redirect("review:geography_labeling")


@requires(CLASSIFY)
def geography_coding_resolve(request):
    """What a pin resolves to, for the coder to see before saving.

    The server's lookup, the same one the save uses, so what the coder
    is shown under the pin is what will be recorded.
    """
    from review.geo_resolve import resolve

    try:
        lat = float(request.GET.get("lat"))
        lon = float(request.GET.get("lon"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "lat and lon"}, status=400)
    return JsonResponse(resolve(lat, lon).as_dict())


@requires(CLASSIFY)
def geography_coding_find(request):
    """Towns and counties for the coder's add box.

    From the same gazetteer the pipeline resolves against, ranked by the
    state the map opened on -- or by the state the coder wrote after a
    comma ("Fulton, MO", "Fulton, Missouri"), which wins: a Washington
    story about Fulton, Missouri lists eight other Fultons first. A query
    naming "county" asks for counties. Each town carries a point inside
    it, so choosing it by name pins it where a map click would resolve
    the same; each hit carries the box the map fits to.
    """
    from lnic_contracts.geography import state_code

    from review import geography
    from review.geo_resolve import bbox_of, inside_point
    from visuals.geofocus import _counties

    typed = (request.GET.get("q") or "").strip()
    if len(typed) < 2:
        return JsonResponse({"results": []})
    # The map's state arrives as FIPS; the gazetteer ranks by USPS.
    state = (request.GET.get("state") or "").strip()
    if state.isdigit():
        state = next((usps for fips, usps in _counties() if fips[:2] == state), "")
    if "," in typed:
        head, tail = typed.rsplit(",", 1)
        named = state_code(tail.strip()) if tail.strip() else None
        if named and head.strip():
            typed, state = head.strip(), named
    words = typed.split()
    if any(w.lower() == "county" for w in words):
        name = " ".join(w for w in words if w.lower() != "county")
        hits = geography.suggest(name, state or None, kind="county")
    else:
        hits = geography.suggest(typed, state or None)
    # Exact names before near ones, the state's first within each: on a
    # Washington story "Ashland" offered Island County, WA before any
    # Ashland, and Enter takes the first offer.
    hits = sorted(hits, key=lambda h: not h.get("exact"))
    return JsonResponse(
        {
            "results": [
                dict(
                    h,
                    bbox=bbox_of(h["geoid"]),
                    point=inside_point(h["geoid"]) if h["kind"] == "place" else None,
                )
                for h in hits[:10]
            ]
        }
    )


@requires(CLASSIFY)
def geography_coding_address(request):
    """Where a typed address is, for the map's search box: the Census
    geocoder, then OpenStreetMap's (`review.geocode`). Moves the map;
    the coder still drops the pin."""
    from review.geocode import look_up

    typed = (request.GET.get("q") or "").strip()
    if len(typed) < 3:
        return JsonResponse({"results": []})
    return JsonResponse({"results": look_up(typed)})


def _seconds_spent(opened_at):
    """How long the coder had the row open, or None.

    The cheapest defence against somebody clicking through, short of the
    seeded check records, and it costs nothing to record.
    """
    try:
        return max(0, int(float(opened_at)))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- CIN admin
#
# The work ABOUT the classification queue: whether the coders agree,
# who is doing it, and what they are told to do. The queue itself is
# under Review with the other two.
#
# None of it is reachable by a classifier. Agreement is measured
# BETWEEN coders, and a coder who can watch their own agreement has an
# incentive to code toward the others rather than toward the codebook.


@requires(WRITE)
def cin_reporting(request):
    """Agreement between coders, and how far each cohort has got.

    Agreement needs at least two coders on the same record, so this
    reports over records that reached that -- not over every decision
    made. A percentage computed across singly-coded records is not an
    agreement rate, and would read highest exactly when a cohort had
    been worked least.
    """
    from review.classification import CodebookVersion, agreement_report

    # One codebook at a time: answers under different definitions are
    # never pooled into one rate.
    version = CodebookVersion.objects.filter(
        name=request.GET.get("codebook") or ""
    ).first()
    return render(request, "review/cin_reporting.html", agreement_report(version))


@requires_admin
def cin_coders(request):
    """Who can classify, what they are granted, and how much they have done.

    Also where a cohort is opened and its coders are chosen. Those were
    shell operations -- a cohort made by hand, its articles inserted one
    statement at a time, its grants written directly -- so the queue could
    be worked but never started.
    """
    from review.classification import (
        ClassificationCohort,
        assign_cohort,
        coder_report,
        draw_cohort,
        grant_cohort,
        invite_coder,
        revoke_cohort,
    )

    notices = []
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "draw":
            try:
                size = int(request.POST.get("size") or 0)
                target = int(request.POST.get("target_coders") or 3)
            except ValueError:
                size, target = 0, 3
            if size < 1:
                notices.append(("bad", "A cohort needs at least one article."))
            elif target < 1:
                notices.append(("bad", "A record needs at least one coder."))
            else:
                cohort, drawn = draw_cohort(
                    size,
                    target_coders=target,
                    note=(request.POST.get("note") or "").strip(),
                )
                total = sum(drawn.values())
                notices.append(
                    (
                        "good" if total == size else "warn",
                        f"Cohort {cohort.number}: drew {total} of {size} "
                        + ", ".join(f"{n} {s}" for s, n in drawn.items())
                        + ("." if total == size else " — a stratum ran short."),
                    )
                )
        elif action == "invite":
            cohort = ClassificationCohort.objects.filter(
                slug=request.POST.get("cohort")
            ).first()
            if cohort is None:
                notices.append(("bad", "No such cohort."))
            else:
                try:
                    kind, _ = invite_coder(
                        request.POST.get("email"), cohort, invited_by=request.user
                    )
                except ValueError as problem:
                    notices.append(("bad", str(problem).capitalize() + "."))
                else:
                    notices.append(
                        ("good", f"Added to cohort {cohort.number}.")
                        if kind == "granted"
                        else (
                            "good",
                            f"Invited to cohort {cohort.number}. The grant is "
                            "made when they first sign in.",
                        )
                    )
        elif action in {"grant", "revoke", "assign"}:
            cohort = ClassificationCohort.objects.filter(
                slug=request.POST.get("cohort")
            ).first()
            if cohort is None:
                notices.append(("bad", "No such cohort."))
            elif action == "assign":
                made = assign_cohort(cohort)
                notices.append(
                    ("good", f"Cohort {cohort.number}: {made} assignments made.")
                    if made
                    else ("warn", f"Cohort {cohort.number} has no coders granted yet.")
                )
            else:
                from django.contrib.auth import get_user_model

                user = (
                    get_user_model().objects.filter(pk=request.POST.get("user")).first()
                )
                if user is None:
                    notices.append(("bad", "No such user."))
                elif action == "grant":
                    grant_cohort(user, cohort)
                    notices.append(
                        ("good", f"{user} can now work cohort {cohort.number}.")
                    )
                else:
                    withdrawn = revoke_cohort(user, cohort)
                    notices.append(
                        (
                            "good",
                            f"{user} removed from cohort {cohort.number}; "
                            f"{withdrawn} outstanding assignment(s) withdrawn.",
                        )
                    )

    context = coder_report()
    context["notices"] = notices
    return render(request, "review/cin_coders.html", context)


@requires_admin
def cin_codebook(request):
    """The instructions coders are shown, edited here rather than deployed.

    The definitions are known to be imperfect -- 64.6% exact agreement
    across the original cohorts -- so the wording will be rewritten, and
    rewriting it is how agreement gets tested. Requiring a deploy for
    that put a day between a decision and its effect.
    """
    from review.classification import (
        CIN_LABELS,
        DEFAULT_INSTRUCTIONS,
        ClassificationDecision,
        CodebookSettings,
        CodebookVersion,
    )

    row = CodebookSettings.load()
    saved, frozen, error = False, None, ""
    if request.method == "POST":
        # The whole draft is saved on either button, so Freeze freezes
        # what is on the screen and not what was last saved.
        row.instructions = request.POST.get("instructions", "").strip()
        row.guidance = {
            label: [
                (request.POST.get(f"covers-{i}") or "").strip(),
                (request.POST.get(f"could-{i}") or "").strip(),
            ]
            for i, label in enumerate(CIN_LABELS)
            if (request.POST.get(f"covers-{i}") or "").strip()
        }
        row.display_names = {
            label: (request.POST.get(f"shown-{i}") or "").strip()
            for i, label in enumerate(CIN_LABELS)
            if (request.POST.get(f"shown-{i}") or "").strip() not in ("", label)
        }
        offered = set(request.POST.getlist("rejections"))
        row.rejections = [
            value for value, _ in ClassificationDecision.REJECTIONS if value in offered
        ]
        row.updated_by = request.user
        row.save()
        saved = True
        if request.POST.get("action") == "freeze":
            name = (request.POST.get("name") or "").strip()
            if not name:
                error = "A version needs a name, such as V2.0."
            elif CodebookVersion.objects.filter(name=name).exists():
                # Asked rather than caught: an IntegrityError inside the
                # request's transaction poisons every query after it.
                error = f"There is already a version named {name}."
            else:
                frozen = row.freeze(name, request.user)

    guide = row.draft_guidance()
    offered = row.draft_rejections()
    # What coders see is the current frozen version, not this draft. Say
    # where the two differ, so an edit that has not reached the coding
    # page yet is visible as such.
    current = CodebookVersion.current()
    shown_now = {k: v for k, v in row.display_names.items() if v and v != k}

    def changed(label):
        return list(current.guidance.get(label) or []) != guide[label] or (
            current.display_names.get(label, "") != shown_now.get(label, "")
        )

    differences = [current.shown(label) for label in CIN_LABELS if changed(label)]
    if (row.instructions or "") != (current.instructions or ""):
        differences.insert(0, "instructions")
    if list(current.rejections) != list(offered):
        differences.append("rejections offered")
    return render(
        request,
        "review/cin_codebook.html",
        {
            "settings": row,
            "differences": differences,
            "categories": [
                {
                    "index": i,
                    "label": label,
                    "shown": row.display_names.get(label, ""),
                    "covers": guide[label][0],
                    "reader_could": guide[label][1],
                    "changed": changed(label),
                }
                for i, label in enumerate(CIN_LABELS)
            ],
            "rejections": [
                {"value": value, "label": text, "offered": value in offered}
                for value, text in ClassificationDecision.REJECTIONS
            ],
            "versions": [
                {"version": v, "cohorts": v.cohorts.count()}
                for v in CodebookVersion.objects.filter(task="cin")
            ],
            "current": current,
            "saved": saved,
            "frozen": frozen,
            "error": error,
            "default": DEFAULT_INSTRUCTIONS,
        },
    )


@requires_admin
def cin_rounds(request):
    """The rounds, and where a new one is opened.

    A round says what a run of coding is for. Without it practice
    answers, a test of new definitions and training data were one
    undifferentiated pile of cohorts.
    """
    from django.contrib.auth import get_user_model

    from review.classification import (
        ROUND_DEFAULTS,
        CodebookVersion,
        Round,
        round_report,
        start_round,
    )
    from review.geography_icr import CIN, GEOGRAPHY, TASKS, geography_guide

    notices = []
    if request.method == "POST":
        name = (request.POST.get("name") or "").strip()
        kind = request.POST.get("kind") or ""
        task = request.POST.get("task") or CIN
        # Blank means the current codebook, and blank numbers mean the
        # procedure's: starting a round is a name, a kind and the coders.
        # A geography round is coded under the geography guide, whatever
        # the CIN codebook menu says.
        if task == GEOGRAPHY:
            version = geography_guide()
        elif request.POST.get("codebook"):
            version = CodebookVersion.objects.filter(
                pk=request.POST.get("codebook"), task=CIN
            ).first()
        else:
            version = CodebookVersion.current()
        emails = [
            part
            for part in (request.POST.get("coders") or "")
            .replace(",", " ")
            .replace(";", " ")
            .split()
            if part
        ]
        # People already in datadesk, ticked on the form.
        picked = get_user_model().objects.filter(
            pk__in=[pk for pk in request.POST.getlist("coder_users") if pk.isdigit()]
        )
        emails += [user.email for user in picked if user.email]

        def number(field):
            try:
                return max(0, int(request.POST.get(field) or 0))
            except ValueError:
                return 0

        floor, held = number("per_category"), number("holdout")
        if not name:
            notices.append(("bad", "A round needs a name."))
        elif Round.objects.filter(name=name).exists():
            notices.append(("bad", f"There is already a round named {name}."))
        elif kind not in dict(Round.KINDS):
            notices.append(("bad", "Choose what the round is for."))
        elif task not in dict(TASKS):
            notices.append(("bad", "Choose the question the round asks."))
        elif task == GEOGRAPHY and kind == Round.COLLECTION:
            notices.append(
                ("bad", "A geography round is a practice or a pilot, not training.")
            )
        elif version is None:
            notices.append(("bad", "Choose the codebook the round is coded under."))
        else:
            changes = {
                "base_coders": number("base_coders"),
                "stories": number("stories"),
                "question": (request.POST.get("question") or "").strip(),
            }
            if kind == Round.COLLECTION and floor:
                usual = ROUND_DEFAULTS[kind]["finish_rule"]["holdout"]
                changes["finish_rule"] = {
                    "per_category": floor,
                    "holdout": min(held or usual, floor),
                }
            created, made = start_round(
                name,
                kind,
                emails,
                codebook_version=version,
                by=request.user,
                task=task,
                **changes,
            )
            # Shown on the round's page, where the redirect lands.
            request.session["cin_round_notices"] = [list(row) for row in made]
            return redirect("review:cin_round", pk=created.pk)

    return render(
        request,
        "review/cin_rounds.html",
        {
            "rounds": [round_report(row) for row in Round.objects.all()],
            "kinds": Round.KINDS,
            "tasks": TASKS,
            "defaults": ROUND_DEFAULTS,
            "versions": CodebookVersion.objects.filter(task=CIN),
            "current": CodebookVersion.current(),
            "notices": notices,
            "people": get_user_model()
            .objects.filter(is_active=True)
            .exclude(email="")
            .order_by("first_name", "last_name", "email"),
        },
    )


@requires_admin
def cin_round(request, pk):
    """One round: its batches, its coders and their standing, and for a
    practice round the review that ends it."""
    from django.contrib.auth import get_user_model
    from django.shortcuts import get_object_or_404

    from review.classification import (
        CoderStanding,
        Round,
        add_coder_to_round,
        assign_cohort,
        check_figures,
        coder_figures,
        coder_notices,
        gate,
        hold_review,
        open_batch,
        practice_agreement,
        practice_review,
        record_lead_decision,
        round_report,
        set_standing,
    )

    this = get_object_or_404(Round, pk=pk)
    # What starting the round did, carried over the redirect here.
    notices = [tuple(row) for row in request.session.pop("cin_round_notices", [])]
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "batch":
            try:
                size = int(request.POST.get("size") or 0)
            except ValueError:
                size = 0
            if size < 1:
                notices.append(("bad", "A batch needs at least one story."))
            else:
                cohort, level, message = open_batch(
                    this, size, note=(request.POST.get("note") or "").strip()
                )
                notices.append(
                    (level, (f"Batch {cohort.number}: " if cohort else "") + message)
                )
                if cohort is not None:
                    notices += coder_notices(this)
        elif action == "invite":
            # Somebody already in datadesk is picked from the list; an
            # address is for somebody who has never signed in.
            picked = (
                get_user_model()
                .objects.filter(pk=request.POST.get("user") or None)
                .first()
            )
            email = picked.email if picked else request.POST.get("email")
            try:
                kind = add_coder_to_round(this, email, invited_by=request.user)
            except ValueError as problem:
                notices.append(("bad", str(problem).capitalize() + "."))
            else:
                if kind == "waiting":
                    notices.append(
                        (
                            "good",
                            "Added. This round has no stories yet; they are "
                            "given theirs when a batch is opened.",
                        )
                    )
                else:
                    made = sum(
                        assign_cohort(cohort)
                        for cohort in this.cohorts.filter(closed_at__isnull=True)
                    )
                    notices.append(
                        ("good", f"Added to the round; {made} assignments made.")
                    )
                    notices += coder_notices(this)
        elif action == "assign":
            made = sum(
                assign_cohort(cohort)
                for cohort in this.cohorts.filter(closed_at__isnull=True)
            )
            notices.append(("good", f"{made} assignments made."))
        elif action == "evaluate":
            # Written down as it stood: the decision this supports has to
            # be answerable later with the figures it was taken on.
            if this.is_geography:
                from review.geography_icr import geography_gate

                result = geography_gate(this, by=request.user, record=True)
            else:
                result = gate(this, by=request.user, record=True)
            notices.append(
                (
                    "good" if result["outcome"] == "pass" else "warn",
                    "Recorded: " + result["record"].get_outcome_display().lower() + ".",
                )
            )
        elif action == "decide":
            try:
                made = record_lead_decision(
                    this,
                    request.POST.get("choice") or "",
                    request.POST.get("reason") or "",
                    by=request.user,
                )
                notices.append(
                    ("good", f"Decision recorded: {made.get_choice_display().lower()}.")
                )
            except ValueError as error:
                notices.append(("bad", str(error)))
        elif action == "review" and this.is_practice:
            if not round_report(this).get("coded"):
                notices.append(
                    ("bad", "Not every coder has finished the practice stories.")
                )
            else:
                admitted = hold_review(
                    this,
                    by=request.user,
                    notes=(request.POST.get("notes") or "").strip(),
                )
                notices.append(
                    (
                        "good",
                        f"Review recorded. {len(admitted)} coder(s) admitted under "
                        f"{this.codebook_version.name}.",
                    )
                )
        elif action in dict(CoderStanding.STATUSES):
            user = get_user_model().objects.filter(pk=request.POST.get("user")).first()
            if user is None:
                notices.append(("bad", "No such user."))
            else:
                set_standing(
                    user,
                    this.codebook_version,
                    action,
                    by=request.user,
                    note=(request.POST.get("note") or "").strip(),
                )
                # An admitted coder is given their stories at once: an
                # admin who has just pressed "admit" should not also
                # have to know to press "assign".
                made = 0
                if action == CoderStanding.ADMITTED:
                    made = sum(
                        assign_cohort(cohort)
                        for cohort in this.cohorts.filter(closed_at__isnull=True)
                    )
                notices.append(
                    (
                        "good",
                        f"{user}: {action}."
                        + (f" {made} assignments made." if made else ""),
                    )
                )

    context = round_report(this)
    context["notices"] = notices
    context["statuses"] = CoderStanding
    _round_page_extras(this, context)
    context["gates"] = this.gates.select_related("evaluated_by")[:10]
    if this.is_geography:
        return _geography_round(request, this, context)
    context["review"] = practice_review(this) if this.is_practice else None
    # Live, and only here: practice answers count toward nothing stored.
    context["practice_agreement"] = (
        practice_agreement(this) if this.is_practice else None
    )
    # As it stands now, unrecorded; and every evaluation recorded so far.
    context["gate"] = gate(this)
    latest = this.gates.first()
    context["can_decide"] = latest is not None and latest.outcome == "fail"
    # Not "decisions": round_report's count of answers is shown under
    # that name, and this queryset replaced it ("<QuerySet []>").
    context["lead_decisions"] = this.decisions.select_related("decided_by", "gate")
    # Secondary use, with each coder's name in place of their id.
    secondary = context["gate"]["measures"].get("secondary_use")
    if secondary:
        names = {row["user"].id: str(row["user"]) for row in context["coders"]}
        for row in secondary["by_coder"]:
            row["name"] = names.get(row["coder"], f"coder {row['coder']}")
    context["secondary"] = secondary
    figures = coder_figures(this)
    checks = check_figures(this)
    for row in context["coders"]:
        row["figures"] = figures.get(row["user"].id)
        row["checks"] = checks.get(row["user"].id)
    return render(request, "review/cin_round.html", context)


def _round_page_extras(this, context):
    """What the round page needs beside the report: each batch's size,
    and the people already in datadesk who can be added as coders."""
    from django.contrib.auth import get_user_model

    context["batches"] = list(
        this.cohorts.annotate(story_count=Count("samples")).order_by("number")
    )
    on_round = {row["user"].pk for row in context["coders"]}
    waiting = {email.lower() for email in this.waiting_coders}
    context["candidates"] = [
        user
        for user in get_user_model()
        .objects.filter(is_active=True)
        .exclude(email="")
        .order_by("first_name", "last_name", "email")
        if user.pk not in on_round and user.email.lower() not in waiting
    ]


def _preview_answer(cohort, article_id, post):
    """What a coder's Save would record for this answer, in words.
    Raises ValueError with the coder's error where it would be refused."""
    from review.classification import CIN_LABELS
    from review.geography_icr import (
        CLASS_CHOICES,
        clean_answer,
        is_geography,
        map_start,
    )

    if is_geography(cohort):
        sample = cohort.samples.filter(article_id=article_id).first()
        answer = clean_answer(
            post.get("answer_class"),
            post.get("pins"),
            post.get("counties"),
            post.get("state"),
            home_state=map_start(getattr(sample, "dataset_id", "")),
        )
        parts = [
            dict(CLASS_CHOICES).get(answer["answer_class"], ""),
            f"{len(answer['pins'])} place(s)" if answer["pins"] else "",
            f"{len(answer['counties'])} county(ies)" if answer["counties"] else "",
            answer["state"],
        ]
        return ", ".join(part for part in parts if part)
    primary = (post.get("primary") or "").strip()
    secondary = (post.get("secondary") or "").strip()
    reject = (post.get("reject") or "").strip()
    codebook = cohort.codebook
    if not primary and not reject:
        raise ValueError("Choose a category, or say why you cannot.")
    if reject:
        if reject not in codebook.rejections:
            raise ValueError("That is not one of the choices offered.")
        return f"rejected ({reject})"
    if primary not in CIN_LABELS or (secondary and secondary not in CIN_LABELS):
        raise ValueError("That is not one of the choices offered.")
    shown = dict(codebook.label_choices())
    said = shown.get(primary, primary)
    if secondary:
        said += f", secondary {shown.get(secondary, secondary)}"
    return said


@requires_admin
def cin_batch_preview(request, pk):
    """A batch's stories in the coding screen, for an admin.

    The screen a coder is given -- categories or the map, as the round
    asks -- walked story by story in the order drawn. Save checks the
    answer the way a coder's is checked and says what would be recorded;
    nothing is written, no assignment is made or closed, and the
    previewer never appears among the round's coders.
    """
    from review.classification import ClassificationCohort, stories_for
    from review.geography_icr import is_geography

    cohort = get_object_or_404(
        ClassificationCohort.objects.select_related("round"), pk=pk
    )
    article_ids = list(
        cohort.samples.order_by("id").values_list("article_id", flat=True)
    )
    total = len(article_ids)
    here = reverse("review:cin_batch_preview", args=[cohort.pk])

    def at(raw):
        try:
            return min(max(int(raw or 0), 0), max(total - 1, 0))
        except ValueError:
            return 0

    if request.method == "POST":
        n = at(request.POST.get("n"))
        try:
            said = _preview_answer(cohort, article_ids[n], request.POST)
        except ValueError as error:
            messages.error(request, f"Preview, story {n + 1}: {error}")
            return redirect(f"{here}?n={n}")
        messages.success(
            request, f"Preview, story {n + 1}: would record {said}. Not saved."
        )
        return redirect(f"{here}?n={min(n + 1, max(total - 1, 0))}")

    n = at(request.GET.get("n"))
    article = stories_for([article_ids[n]]).get(article_ids[n]) if total else None
    preview = {
        "cohort": cohort,
        "round": cohort.round,
        "number": n + 1,
        "n": n,
        "total": total,
        "previous": f"{here}?n={n - 1}" if n > 0 else "",
        "next": f"{here}?n={n + 1}" if n + 1 < total else "",
        "back": (
            reverse("review:cin_round", args=[cohort.round_id])
            if cohort.round_id
            else reverse("review:cin_coders")
        ),
    }
    # The templates read an assignment; this stands in for one. The form
    # posts back here, and nothing names a real assignment.
    stand_in = (
        SimpleNamespace(pk="", cohort=cohort, article_id=article_ids[n], is_check=False)
        if total
        else None
    )
    body = _story_text(article) if article is not None else ""
    if stand_in is not None and is_geography(cohort):
        return _geography_screen(
            request,
            stand_in,
            article,
            body,
            remaining=total - n - 1,
            done=0,
            extra={"preview": preview},
        )
    codebook = cohort.codebook
    return render(
        request,
        "review/classification.html",
        {
            "assignment": stand_in,
            "article": article,
            "body": body,
            "labels": codebook.label_choices(),
            "guidance": codebook.guidance_rows(),
            "instructions": codebook.paragraphs(),
            "rejections": codebook.rejection_choices(),
            "remaining": total - n - 1,
            "done": 0,
            "geography_only": is_geography(cohort),
            "preview": preview,
        },
    )


def _geography_round(request, this, context):
    """The round page for a geography round: the same batches, coders and
    standing as a CIN round, with the geography gates and figures in
    place of the CIN ones (docs/GEOGRAPHY_ICR_DATADESK.md, G-WP8/9)."""
    from review.geography_icr import (
        GATE_ALPHA,
        GATE_PLACE,
        GATE_REGION,
        coder_figures,
        geography_gate,
        geography_report,
    )

    report = None if this.is_practice else geography_report(this)
    context["gate"] = geography_gate(this, report=report)
    context["figures"] = report
    context["thresholds"] = {
        "alpha": GATE_ALPHA,
        "place": GATE_PLACE,
        "region": GATE_REGION,
    }
    context["review"] = None
    figures = coder_figures(this)
    for row in context["coders"]:
        row["figures"] = figures.get(row["user"].id)
        row["checks"] = None
    return render(request, "review/cin_round.html", context)


@requires_admin
def geography_disagreements(request, pk):
    """Every story a geography round's first two coders split on, with
    each coder's answer and the pipeline's claim on one map. Admin only:
    coders are named, and a definition problem shows up here as a
    pattern before it shows up in alpha."""
    from django.shortcuts import get_object_or_404

    from review.classification import Round
    from review.geo_resolve import built_states
    from review.geography_icr import disagreements

    this = get_object_or_404(Round, pk=pk, task="geography")
    everything = request.GET.get("all") == "1"
    rows = disagreements(this, include_agreed=everything)
    return render(
        request,
        "review/geography_disagreements.html",
        {
            "round": this,
            "rows": rows,
            "everything": everything,
            "place_states": built_states(),
        },
    )


@requires_admin
def cin_export(request):
    """The labels for the retrain, as a CSV.

    One row per story with a label under one codebook version. What is
    left out is left out by `training_rows`, in one place: practice,
    check stories, removed coders, rejections, and stories with no label.
    """
    import csv

    from django.http import HttpResponse
    from django.shortcuts import get_object_or_404

    from review.classification import EXPORT_FIELDS, CodebookVersion, training_rows

    version = get_object_or_404(CodebookVersion, name=request.GET.get("codebook"))
    shown = request.GET.get("names") == "shown"
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="cin-training-{version.name}.csv"'
    )
    writer = csv.DictWriter(response, fieldnames=EXPORT_FIELDS)
    writer.writeheader()
    writer.writerows(training_rows(version, shown_names=shown))
    return response


# --------------------------------------------------------------------
# The geography queue
# --------------------------------------------------------------------


@requires(WRITE)
def geography_suggest(request):
    """Place names for what is being typed, the working state first.

    Served from `lnic_contracts.geography` -- the same table the crawler
    resolves against -- so a name the console offers is a name the write
    path will accept. A console suggesting from its own copy would let a
    reviewer pick something that then failed, with nothing to explain
    why.
    """
    from review import geography

    typed = (request.GET.get("q") or "").strip()
    if len(typed) < 2:
        return JsonResponse({"results": []})
    hits = geography.suggest(typed, request.GET.get("state") or None)
    return JsonResponse({"results": hits[:8]})


@requires(WRITE)
def geography_queue(request):
    """Articles the pipeline could not place, for a person to place.

    The subject is an article with no geography at all and a reason a
    person can act on. A paywall stub is the clearest case: only a
    headline and a subscription prompt were captured, so the link is the
    only way to read it and the reviewer has to open it.
    """
    from explorer.models import Source
    from review import discovery, geography

    if request.method == "POST":
        return _submit_geography_decisions(request)

    from explorer import scope

    # The bar's dataset and dates (explorer/scope.py).
    start, end = discovery.window_for(scope.params(request))
    params = request.GET.copy()
    params.pop("page", None)

    dataset = scope.current(request).dataset
    county = request.GET.get("county", "")
    newsroom = request.GET.get("newsroom", "")
    wanted = request.GET.get("decision", "")

    queue_def = _kernel.get(geography.GEOGRAPHY_QUEUE_KEY)
    rows, counties, newsrooms, total = [], [], [], 0
    connected = True
    try:
        # THE TWO FILTERS THIS QUEUE ADDS, CASCADING.
        #
        # Each is offered from what the one before it leaves: the
        # counties are those the chosen DATASET has, and the newsrooms
        # those the chosen COUNTY has. Offering all of them regardless
        # means picking Osage and then a newsroom in Boone, which returns
        # nothing and reads as a queue that lost rows rather than as two
        # filters that cannot both be true.
        in_dataset = geography.needs_geography(
            dataset=dataset or None, since=start, until=end
        )
        counties = sorted(
            c
            for c in Source.objects.filter(
                id__in=in_dataset.values("candidate_link__source_id")
            )
            .values_list("county", flat=True)
            .distinct()
            if c
        )
        # A selection the new scope cannot offer is DROPPED, not left to
        # filter everything away. Switching from Missouri to Vermont with
        # "Osage" still set would otherwise show an empty queue and a
        # county that is not in the list.
        if county and county not in counties:
            county = ""
            params.pop("county", None)

        in_county = geography.needs_geography(
            dataset=dataset or None, since=start, until=end, county=county or None
        )
        newsrooms = list(
            Source.objects.filter(id__in=in_county.values("candidate_link__source_id"))
            .order_by("canonical_name")
            .values("id", "canonical_name")
        )
        if newsroom and newsroom not in {n["id"] for n in newsrooms}:
            newsroom = ""
            params.pop("newsroom", None)

        # Built LAST, from the selections that survived. Building it
        # first and validating afterwards meant a dropped county still
        # filtered the rows -- the select said "all" and the queue showed
        # one county's worth.
        candidates = geography.needs_geography(
            dataset=dataset or None,
            since=start,
            until=end,
            county=county or None,
            newsroom=newsroom or None,
        ).select_related("candidate_link", "candidate_link__source", "enrichment")
        # Only the publishers this reviewer may write on, as every other
        # queue narrows. This one did not, so a scoped reviewer was shown,
        # and offered decisions on, every dataset's stories.
        from explorer.scoping import narrow

        candidates = narrow(candidates, request.user, WRITE)

        answered = _decided_articles(candidates)
        if wanted == "any":
            rows = list(candidates)
        elif wanted:
            rows = [a for a in candidates if answered.get(str(a.id)) == wanted]
        else:
            rows = [a for a in candidates if str(a.id) not in answered]
        total = len(rows)
    except DatabaseError:
        connected = False

    for article in rows:
        article.offered_verbs = queue_def.offered(article)
        article.why, article.why_detail = geography.why_no_geography(article)
        article.working_state = geography.publisher_state(article)

    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "review/geography.html",
        {
            "crawler_connected": connected,
            "rows": page.object_list,
            "page": page,
            "params": params,
            "remaining": total,
            "counties": counties,
            "newsrooms": newsrooms,
            "decisions": [{"name": v.name, "past": v.past} for v in queue_def.verbs],
            "queue_verbs": queue_def.verbs,
            "receipt": _receipt_counts(request.session.pop("geography_receipt", None)),
        },
    )


def _decided_articles(candidates):
    """What has already been said about these articles."""
    from review.models import ReviewDecision

    return {
        row.subject_id: row.verb
        for row in ReviewDecision.objects.filter(
            queue="geography",
            subject_type="article",
            subject_id__in=[str(a.id) for a in candidates],
        )
    }


def _submit_geography_decisions(request):
    """Apply a session of geography decisions."""
    from explorer.models import Article
    from review import geography
    from review import submit as review_submit

    queue_def = _kernel.get(geography.GEOGRAPHY_QUEUE_KEY)
    decisions = review_submit.posted(request.POST)
    subjects = {
        str(a.id): a
        for a in Article.objects.select_related(
            "candidate_link", "candidate_link__source"
        ).filter(id__in=list(decisions))
    }
    receipt = review_submit.submit(queue_def, decisions, subjects, request.user)
    request.session["geography_receipt"] = dict(receipt, queue=queue_def.key)
    # `QueryDict.urlencode()`, not `django.utils.http.urlencode(qd)`.
    #
    # The latter treats a QueryDict as a plain mapping and writes each
    # value's LIST repr: a reviewer who submitted came back to
    # `?days=%5B%27custom%27%5D&county=%5B%27Osage%27%5D` -- "['custom']",
    # "['Osage']" -- which parse as nothing, so every filter reset and
    # they lost their place in the queue on each submit.
    return redirect(f"{reverse('review:geography')}?{request.GET.urlencode()}")
