"""The visuals surface (SCOPE.md §2.7 v1, §3).

The only unauthenticated routes in Datadesk: /embed/<slug>/ and
/visuals/<slug>/data.json, for published visuals. The full page keeps
the sign-in wall. Drafts are visible only to signed-in users with a
role, so a visual can be previewed before it is published.

The feed serves the pinned snapshot — the embed stability rule — and
?live=1 runs the data source only where the visual explicitly allows it.
"""

import re
from urllib.parse import urlencode

from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.text import slugify
from django.views.decorators.clickjacking import xframe_options_exempt

from accounts.access import ALL_SCOPES, has_any_grant
from accounts.decorators import APP, requires
from accounts.privileges import DESIGN, READ
from audit.models import AuditLogEntry
from visuals.builder import (
    CHART_KINDS,
    BuilderError,
    config_from_form,
    libs_for,
    parse_upload,
)
from visuals.corpus import StillComputing
from visuals.embed import snippet as embed_snippet
from visuals.models import BIGQUERY, CORPUS, GCS, INLINE, REGISTRY, STORIES, Visual
from visuals.services import (
    DataSourceError,
    NotPublishable,
    Standing,
    fetch_source_data,
    may_act_on,
    publish,
    record_snapshot,
    refresh_snapshot,
    scopes_of,
    unpublish,
    visible_to,
)


def _get_visual(request, slug=None, uuid=None):
    """One visual, found by whichever name the caller was given.

    The console routes by slug because a person reads it. The public host
    routes by uuid because a person pasted it and can never take it back.
    Both reach the same row and the same draft rule.
    """
    if uuid is not None:
        visual = Visual.objects.filter(uuid=uuid).first()
    else:
        visual = Visual.objects.filter(slug=slug).first()
    if visual is None:
        raise Http404("No such visual")
    # Drafts: preview for signed-in users with a role, absent otherwise.
    if visual.status != Visual.PUBLISHED and not (
        request.user.is_authenticated and has_any_grant(request.user, APP)
    ):
        raise Http404("No such visual")
    return visual


def _wired_datasets(user, spec):
    """The dataset slugs a corpus visual draws on, frozen at save.

    A spec naming a dataset wires the visual to that one — and only if
    the author may read it, so a slug typed into a form cannot reach past
    their grants. A spec naming none wires it to every dataset the author
    can read, because that is what the aggregate will cover.

    Application-wide access is expanded to actual slugs here rather than
    stored as "everything". A visual is a claim about particular data:
    "all datasets" recorded today would quietly come to mean a dataset
    added next month, which the author never saw.
    """
    from explorer.models import Dataset
    from explorer.scoping import scopes_for

    readable = scopes_for(user, READ)
    if readable is ALL_SCOPES:
        readable = set(Dataset.objects.values_list("slug", flat=True))

    # The plural is what the data step writes and what the newsroom tree
    # is built from. Reading only the singular left a visual wired to
    # every dataset its author could read, so the tree offered newsrooms
    # from four states to somebody who had chosen one.
    named = (spec or {}).get("datasets") or []
    if isinstance(named, str):
        named = [named]
    if not named and (one := (spec or {}).get("dataset")):
        named = [one]
    if named:
        return sorted(set(named) & set(readable))
    return sorted(readable)


#: The fixed boundary files, by geo level. The per-state ones are chosen
#: from the data itself and cannot be known before it arrives.
_GEO_FILES = {
    "nation": "nation-10m.json",
    "states": "states-10m.json",
    "counties": "counties-10m.json",
}


def _geo_preload(visual):
    """The boundary file a map will want, so the browser can start it now.

    Without this it is the last thing requested and the slowest: the page
    loads, four scripts load, the runtime asks for data.json, and only
    once that resolves does it discover it needs 822KB of county
    outlines. Four round trips deep, on a page inside somebody else's
    article.

    Only the fixed levels. A tract or place map picks its files from the
    GEOIDs in the data, so there is nothing to name until the data lands.
    """
    from django.templatetags.static import static

    name = _GEO_FILES.get((visual.config or {}).get("geo_level"))
    return static(f"geo/{name}") if name else None


def _kind_label(visual):
    """The chosen chart type's own name, for saying what is being drawn."""
    from visuals.types import CHART_TYPES

    kind = (visual.config or {}).get("kind")
    chart = next((c for c in CHART_TYPES if c.id == kind), None)
    return chart.label.lower() if chart else None


def _unmapped_roles(visual):
    """What the preview is still waiting for, or None when it has it all.

    `is_complete` answers the whole sentence; this answers only the part
    the preview can do something about -- and it is the same question the
    publish step asks, so both read it from one place.
    """
    from visuals.panels import unmapped_fields

    return unmapped_fields(visual)


def _attribution(visual):
    """Who to credit and who to ask, for the datasets this visual draws on.

    Read from the datasets themselves rather than from the visual, because
    the dataset is what the claim is about -- and rather than from the
    grants in `accounts`, which say who may *read* a dataset. Publishing
    those as attribution would put staff account addresses into a feed
    anybody can fetch.

    Datasets with nobody recorded are left out entirely, so a page shows
    real attribution or none, never a row with an empty name in it.
    """
    slugs = visual.datasets or []
    if not slugs:
        return []
    from explorer.models import Dataset

    rows = Dataset.objects.filter(slug__in=slugs).order_by("label")
    out = []
    for dataset in rows:
        if not (dataset.owner_name or dataset.owner_email):
            continue
        out.append(
            {
                "dataset": dataset.label or dataset.slug,
                "owner": dataset.owner_name or "",
                "contact": dataset.owner_email or "",
            }
        )
    return out


def _question_stamp(visual, live):
    """A name for the question this preview asks, or "" for no name.

    Only a live preview has one. Everything else draws a snapshot, which
    is already one immutable answer at a URL that says which.

    Empty where the answer cannot be named -- a source outside the corpus
    can change without anything here changing -- and an unnameable
    question is asked every time rather than answered from a copy.
    """
    from visuals.models import CORPUS

    if not live or visual.source_kind != CORPUS:
        return ""
    from django.db import DatabaseError

    from visuals.corpus import question_stamp
    from visuals.services import scopes_of

    try:
        return question_stamp(visual.spec or {}, scopes_of(visual))
    except DatabaseError:
        # The stamp is an optimisation. Failing to name the question
        # means asking it, which is what happened before there was a
        # name for it.
        return ""


def _credit_line(visual, attribution=None):
    """Whose name sits on the chart, and where it links: (name, href).

    The consortium publishes what is built here, so that is the default
    and needs no configuration -- (None, None). `credit: "dataset"` names
    the dataset instead, for a chart built on somebody else's data, and
    links to the contact that dataset publishes. A line written in the Look
    step wins over both, linked if a link was given.
    """
    config = visual.config or {}
    if config.get("source_text"):
        return config["source_text"], config.get("source_url") or None
    if config.get("credit") != "dataset":
        return None, None
    rows = attribution if attribution is not None else _attribution(visual)
    if not rows:
        return None, None
    first = rows[0]
    contact = first["contact"]
    return first["owner"] or first["dataset"], f"mailto:{contact}" if contact else None


def _feed_url(visual, by_uuid, version=None, live=False, stamp=""):
    """Where this page's renderer fetches its rows.

    Built here rather than reversed in the template, because the two
    front ends name the same route differently -- the console by slug,
    the public host by uuid -- and the template cannot tell which it is
    rendering under. Guessing is worse than it sounds: a UUID is a valid
    slug, so reversing one against the slug route succeeds and returns a
    URL that 404s.

    The version rides along, or an embed pinned to v3 would frame v3 and
    then fetch whatever is current into it.

    So does the question's name, for a live preview. A URL that means
    "current" is one URL for every question the builder asks, so anything
    holding a copy of it -- a browser, a proxy -- answers the next
    question with the last one's rows. The chart then draws the current
    config against those columns, and choosing a different category puts
    every row into one nameless band. Naming the question in the URL
    means a held copy can only ever be returned for the question it
    answers.
    """
    url = reverse("visuals:data", args=[visual.uuid if by_uuid else visual.slug])
    params = {}
    if live:
        params["live"] = "1"
    if stamp:
        params["q"] = stamp
    if version is None and not live and visual.pinned_snapshot_id:
        # The plain page asks for the pinned rows by their version too. Page
        # and feed are each cached for an hour; with an unversioned feed URL
        # a browser that had the last pin kept its rows under the new page --
        # the newspaper history sankey re-pinned to v4 drew v3's rows, which
        # carried no paths, so selecting a block selected nothing. A pin now
        # changes the URL, and a held copy can only answer for its version.
        version = visual.pinned_snapshot.version
    if version is not None:
        params["v"] = version
    return f"{url}?{urlencode(params)}" if params else url


#: What an embed may pin its colours to. Absent means follow the reader,
#: which is right for a page of our own and wrong for an embed: the person
#: pasting it knows what their article looks like and the reader's laptop
#: does not.
_THEME_STAMPS = ("light", "dark")


def _theme_for(request, visual):
    """Which colours this embed holds still at, in order of who decided.

    The URL wins, because whoever pasted the embed knows what their page
    looks like. Failing that, the visual's own setting, because somebody
    built it light or dark on purpose. Failing that, the reader's device.

    That middle term is the one that was missing. A palette carries both
    a light and a dark variant and its name picks neither, so a visual
    built light had no way to say so and every embed asked the reader --
    which is why one authored light rendered dark.
    """
    asked = request.GET.get("theme", "").strip().lower()
    if asked in _THEME_STAMPS:
        return asked
    chosen = (visual.config or {}).get("theme_mode", "")
    return chosen if chosen in _THEME_STAMPS else None


def _without_headline(request):
    """Whether this embed leaves its headline and source line to the page.

    `?headline=off`. A report that carries the same visual under its own
    figure title printed every headline twice, and the source and version
    under each of them. The default keeps both: an embed on a page that says
    neither has to say what it is and whose it is.
    """
    return request.GET.get("headline", "").strip().lower() == "off"


def _without_caption(request):
    """Whether this embed leaves its subtitle to the page.

    `?caption=off`. A report whose figures carry an editable caption under
    their title printed the caption twice: once in its own text and once in
    the embed. Apart from `?headline=off`, because a page that prints only a
    title still wants the embed to say how to read the chart.
    """
    return request.GET.get("caption", "").strip().lower() == "off"


def _asked_for_version(request):
    """The `?v=` a reader pinned, or None for whatever is current.

    Anything that is not a positive integer is None rather than an error.
    A URL pasted into an article gets mangled -- truncated, appended to,
    passed through a tracker -- and answering with the current version is
    the useful reading of a request nobody meant to malform.
    """
    raw = request.GET.get("v")
    if raw is None:
        return None
    try:
        asked = int(raw)
    except (TypeError, ValueError):
        return None
    return asked if asked > 0 else None


def _feed_payload(request, visual):
    """The rows to serve, whether the URL names a version, and whether
    the rows were run live.

    The second value is the whole point of `?v=`. A version names one
    immutable snapshot, so that response may be cached for a year. A URL
    without one means "current", and caching *that* hard is why a
    republished visual never reached anybody who had already loaded it.

    The third says the rows came from the source just now rather than
    from a snapshot, which is a different question from the visual's
    status and the one `_cache_for` was missing.
    """
    # `allow_live` is a promise to readers -- it says an embed may bypass
    # the pin -- and it was also, accidentally, the gate on the author's
    # own preview. So a visual that had never been published could not be
    # previewed at all, which is exactly the state a fresh copy is in:
    # no snapshot to fall back to, and no permission to run the source.
    #
    # Somebody who may change the visual may see what it currently draws.
    # A reader still needs the visual to allow it.
    live = request.GET.get("live") == "1" and (
        visual.allow_live or may_act_on(request.user, visual)
    )
    if live and visual.source_kind == INLINE:
        # There is nothing more current than the file. An upload's rows
        # *are* its snapshot, so "live" and "the latest version" are the
        # same answer -- and running the source instead raises, which is
        # what left an uploaded visual with no preview at all.
        latest = visual.snapshots.order_by("-version").first()
        if latest is None:
            raise Http404("Nothing uploaded yet")
        return (
            {
                "slug": visual.slug,
                "version": latest.version,
                "taken": latest.created_at.date().isoformat(),
                "attribution": _attribution(visual),
                "data": latest.data,
            },
            False,
            True,
        )
    if live:

        def fetch():
            # Not waiting in this thread for an answer another request is
            # computing: `StillComputing` becomes a 202 (data_json).
            return fetch_source_data(visual, wait=False)

        # No cache here at all. An output is cached by publishing it: the
        # snapshot is the cached copy, it carries a version, and `?v=`
        # serves that version for as long as anybody asks for it.
        #
        # A second copy kept under the visual's slug is a cache with no
        # version on it. Nothing names which question it answers, so for
        # five minutes after any change it answered the previous one --
        # pressing Update redrew the same picture, which is
        # indistinguishable from a step that failed to save.
        #
        # Repeat reads are limited by the response's own Cache-Control,
        # set below, which is visible to whoever is reading it.
        #
        # EXCEPT FOR A READER. An author previewing sees the source now;
        # a reader of a published visual that allows live gets the same
        # answer everybody else got in the last few minutes, because a
        # corpus source shares its answer (`answer_once`) and the others
        # -- the outlet map, the stories table, a bucket, BigQuery -- ran
        # for every anonymous hit, which is a cost anybody on the internet
        # could run up (2026-09-30). Keyed on the visual's last change, so
        # an edit is a new key.
        if visual.source_kind == CORPUS or may_act_on(request.user, visual):
            data = fetch()
        else:
            key = f"visuals.live.{visual.pk}.{visual.updated_at.timestamp():.0f}"
            data = cache.get_or_set(key, fetch, LIVE_READER_SECONDS)
        # Credited like a published one. The table view reads its owner
        # and contact off the payload, so without this the preview of a
        # dataset's own attribution was the one place it could not be
        # checked before publishing it.
        return (
            {
                "slug": visual.slug,
                "version": None,
                "attribution": _attribution(visual),
                "data": data,
            },
            False,
            True,
        )

    asked = _asked_for_version(request)
    if asked is not None:
        snapshot = visual.snapshots.filter(version=asked).first()
        if snapshot is None:
            # Named a version that does not exist. Not the pinned one
            # instead: a reader asked for v3 and silently getting v7 is
            # the failure `?v=` exists to prevent.
            raise Http404(f"No version {asked} of this visual")
    else:
        snapshot = visual.pinned_snapshot
        if snapshot is None:
            # A draft with no pin yet previews from the latest snapshot.
            snapshot = visual.snapshots.order_by("-version").first()
        if snapshot is None:
            raise Http404("No data snapshot yet")

    payload = {
        "slug": visual.slug,
        "version": snapshot.version,
        # When these rows were taken. A version on its own says which
        # answer this is; the date says what it is an answer about, which
        # is the part a reader needs to judge it.
        "taken": snapshot.created_at.date().isoformat(),
        # Travels with the rows. Somebody who takes the JSON and republishes
        # it has everything they need to credit it without coming back here.
        "attribution": _attribution(visual),
        "data": snapshot.data,
    }
    return payload, asked is not None, False


#: How long a reader's live answer from a non-corpus source is shared.
LIVE_READER_SECONDS = 300
#: A year, for a URL that names one immutable snapshot.
_PINNED = "public, max-age=31536000, immutable"
#: For one that means "current": kept, but checked with the server on every
#: load. An hour of `max-age` here held a republished visual's old page in
#: every browser that had opened it, so a shared link showed the previous
#: version until the hour ran out and only a `?v=` link showed the new one.
#: ConditionalGetMiddleware's ETag makes the check a 304 when nothing changed.
_CURRENT = "public, no-cache"


def _cache_for(response, visual, versioned, live=False):
    """How long this URL may be believed.

    Only a published visual is cached at all: a draft is a preview, and
    the person previewing it is the one editing it.

    `?live=1` is never cached, whatever the visual's status. It means "run
    the source and tell me what it draws now", which is what the builder's
    preview asks on every step -- so an hour of `max-age` on a published
    visual served the author the rows from before their last change. The
    chart then drew the new config against the old columns: pick a
    different category and every row falls into one nameless band, which
    reads as a chart that has stopped working rather than a stale body.
    It was `public` as well, so a shared cache could hold a published
    visual's unpublished working rows.
    """
    if live or visual.status != Visual.PUBLISHED:
        response["Cache-Control"] = "no-store"
    else:
        response["Cache-Control"] = _PINNED if versioned else _CURRENT
    return response


def _computing(exc):
    """202: the answer is being computed by another request; ask again."""
    response = JsonResponse(
        {"computing": True, "retry_after": exc.retry_after}, status=202
    )
    response["Retry-After"] = str(exc.retry_after)
    response["Cache-Control"] = "no-store"
    return response


def data_json(request, slug=None, uuid=None):
    visual = _get_visual(request, slug=slug, uuid=uuid)
    try:
        payload, versioned, live = _feed_payload(request, visual)
    except DataSourceError as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    except StillComputing as exc:
        return _computing(exc)
    return _cache_for(JsonResponse(payload), visual, versioned, live)


def tables_in(data):
    """The named row-lists inside a payload, as (name, rows).

    A feed is not always a list of rows: the map kinds carry
    {meta, areas, points}, named lists beside a metadata object. This
    mirrors `tablesIn` in static/js/datadesk-chart.js deliberately -- the
    table view and the download have to agree about what the data is, or
    a reader sees two tables on the page and gets one of them in the file.
    """
    if isinstance(data, list):
        return [("", data)] if data else []
    if not isinstance(data, dict):
        return []
    # A FIGURE IS A DRAWING, NOT DATA. A civic interest area or coverage
    # density map -- and a swipe of two -- carries shapes already projected
    # into its frame; its lists are paths and labels, and the values on its
    # hexagons are derived from licensed travel data that is not offered for
    # download (docs/CIVIC_INTEREST_MAPS.md). Nothing to tabulate.
    if data.get("figure") or data.get("swipe"):
        return []
    return [(k, v) for k, v in data.items() if isinstance(v, list) and v]


def _as_csv(rows):
    """One list of rows as CSV text, columns from the first mapping."""
    import csv as csv_module
    import io

    first = next((r for r in rows if isinstance(r, dict)), None)
    buffer = io.StringIO()
    if first is None:
        # A list of bare values still has a column; it just has no name.
        writer = csv_module.writer(buffer)
        writer.writerow(["value"])
        writer.writerows([[r] for r in rows])
        return buffer.getvalue()
    columns = list(first.keys())
    writer = csv_module.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row if isinstance(row, dict) else {columns[0]: row})
    return buffer.getvalue()


def data_csv(request, slug=None, uuid=None):
    """The same rows as the JSON feed, as a spreadsheet.

    `?table=` names one of the lists for a payload that has several. A
    payload with one list ignores it, and a name that is not there is a
    404 rather than the wrong file -- somebody who asked for the point
    layer and silently received county totals has no way to tell.
    """
    visual = _get_visual(request, slug=slug, uuid=uuid)
    try:
        payload, versioned, live = _feed_payload(request, visual)
    except DataSourceError as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    except StillComputing as exc:
        return _computing(exc)

    groups = tables_in(payload["data"])
    if not groups:
        raise Http404("This visual has no tabular data")

    wanted = request.GET.get("table")
    if wanted:
        groups = [g for g in groups if g[0] == wanted]
        if not groups:
            raise Http404(f"No table called {wanted!r} in this visual")
    name, rows = groups[0]

    stem = f"{visual.slug}-{name}" if name else visual.slug
    version = payload.get("version")
    if version:
        stem = f"{stem}-v{version}"
    response = HttpResponse(_as_csv(rows), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{stem}.csv"'
    return _cache_for(response, visual, versioned, live)


def _embed_choices(visual, shown):
    """The snippet in both promises, or None where there is nothing to
    paste yet.

    Two of them rather than a control that rewrites one: the difference
    is a `v=` in the URL, and seeing both is what makes the choice mean
    something to somebody who has not read the docs.
    """
    from visuals.embed import snippet

    if shown is None:
        return None
    return {
        "current": snippet(visual),
        "pinned": snippet(visual, version=shown.version),
        "version": shown.version,
    }


def _downloads(visual, by_uuid, snapshot=None):
    """Every file a reader can take away: the whole payload as JSON, and
    each row-list as CSV.

    One CSV per list rather than one for the visual. A map carries county
    totals and a point layer, and somebody who wants the totals in a
    spreadsheet should not have to take the points to get them -- the same
    split the table view makes on the page.
    """
    ident = visual.uuid if by_uuid else visual.slug
    base = {"v": snapshot.version} if snapshot is not None else {}

    def url(route, **extra):
        params = {**base, **extra}
        path = reverse(route, args=[ident])
        return f"{path}?{urlencode(params)}" if params else path

    # `suffix` is what the saved file is called. Without it a browser
    # names it from a URL ending "data.csv?table=areas".
    files = [
        {
            "label": "JSON",
            "note": "the whole payload",
            "url": url("visuals:data"),
            "suffix": ".json",
        }
    ]
    for name, rows in tables_in(snapshot.data if snapshot else None):
        files.append(
            {
                "label": f"CSV — {name}" if name else "CSV",
                "note": f"{len(rows):,} rows",
                "url": url("visuals:data_csv", **({"table": name} if name else {})),
                "suffix": f"-{name}.csv" if name else ".csv",
            }
        )
    return files


def page(request, slug):
    """The full page — inside the sign-in wall (SCOPE.md §3)."""
    if not (request.user.is_authenticated and has_any_grant(request.user, APP)):
        raise Http404("No such visual")
    visual = _get_visual(request, slug)
    acting = may_act_on(request.user, visual)
    credit = _credit_line(visual)
    from visuals.embed import public_url

    # A visual with its own renderer opens here, not in the builder, so the
    # Publish step that hands out the address and the snippet never shows
    # it: three published visuals had a public page nobody in the console
    # could find. Only once published -- a draft's address is a 404.
    published = visual.status == Visual.PUBLISHED
    return render(
        request,
        "visuals/page.html",
        {
            "visual": visual,
            "public_url": public_url(visual) if published else None,
            "snippets": (
                _embed_choices(visual, visual.pinned_snapshot) if published else None
            ),
            "renderer": f"visuals/renderers/{visual.template}.html",
            # A draft has no pinned snapshot, so this page asked for one
            # and got a 404 -- on the only page that shows a draft at all.
            # Whoever may change the visual may see what it currently
            # draws, which is the rule the builder's preview already uses.
            "feed": _feed_url(visual, by_uuid=False, live=acting),
            "stamp": _question_stamp(visual, acting),
            "libs": libs_for(visual.render_config.get("kind")),
            "credit_name": credit[0],
            "credit_href": credit[1],
        },
    )


def public_page(request, slug=None, uuid=None):
    """Where an embed's fallback link lands (ROADMAP item 24).

    `page` above cannot serve this. It keeps the sign-in wall and renders
    inside the console's chrome, and the reader arriving here came from
    somebody else's article with no account and no session -- the data
    front end has no sign-in to offer them.

    Every published snippet points at this URL, and until now it was a 404
    on the host the snippet names. The snippet is shown on the page too:
    a newsroom that finds a visual this way is exactly who needs it.
    """
    visual = _get_visual(request, slug=slug, uuid=uuid)
    asked = _asked_for_version(request)
    shown = visual.snapshots.filter(version=asked).first() if asked else None
    if asked is not None and shown is None:
        raise Http404(f"No version {asked} of this visual")
    # `?live=1` reaches the feed and did not reach the page that draws
    # it, so the page asked for the pinned snapshot and the parameter did
    # nothing -- on the one host where `allow_live` is the only thing
    # that can grant it. A setting whose documented switch is silently
    # ignored is worse than not having the setting.
    #
    # The same rule the feed applies, so the two cannot disagree: the
    # visual permits it, or the person may act on the visual.
    live = request.GET.get("live") == "1" and (
        visual.allow_live or may_act_on(request.user, visual)
    )
    # Each of these once: the attribution feeds the credit line, and the
    # snapshot shown is the one the downloads describe.
    showing = shown or visual.pinned_snapshot
    attribution = _attribution(visual)
    credit = _credit_line(visual, attribution)
    response = render(
        request,
        "visuals/public.html",
        {
            "visual": visual,
            "renderer": f"visuals/renderers/{visual.template}.html",
            # Which colours this page holds still at. The same rule the
            # embed applies, because it is the same question: a visual
            # built light was drawn dark here for every reader whose
            # laptop was dark, and the setting that says otherwise was
            # read in one view and not the other. Somebody who chose
            # light in the builder chose it for the page a reader lands
            # on, not only for the copy pasted into an article.
            "theme_stamp": _theme_for(request, visual),
            "feed": _feed_url(
                visual, by_uuid=uuid is not None, version=asked, live=live
            ),
            # A snapshot is one answer at a URL that says which, so there
            # is no live question to name -- unless the reader asked for
            # live, which is a question about now and has no version.
            "stamp": "",
            # The version being shown, not the one the URL asked for.
            # Those differ on the plain URL -- the page draws the pinned
            # snapshot and `asked` is None -- so the page said "snapshot
            # v4" above links that followed whatever gets published
            # next. Somebody downloading the numbers behind the chart
            # they just read would have got different ones.
            "downloads": _downloads(visual, by_uuid=uuid is not None, snapshot=showing),
            "attribution": attribution,
            "libs": libs_for(visual.render_config.get("kind")),
            "credit_name": credit[0],
            "credit_href": credit[1],
            # What the reader is looking at, whether they pinned it or
            # took the current one.
            "shown": showing,
            # The one thing here a version choice changes. A link takes
            # the numbers behind the chart on this page and always
            # should; an embed is a chart on somebody else's page, and
            # whether that moves when this is republished is a real
            # decision with two right answers.
            "snippets": _embed_choices(visual, showing),
            "pinned_by_url": shown is not None,
        },
    )
    # `live` as well as the version: a live page must not be cached for
    # an hour, or the first reader's copy freezes it for everyone after
    # them -- which is the failure this was asked to fix.
    return _cache_for(response, visual, shown is not None, live=live)


@xframe_options_exempt
def embed(request, slug=None, uuid=None):
    """The iframe-safe embed, frameable by any site.

    A published visual is public: its whole purpose is to sit in somebody
    else's page. There used to be a per-visual allowlist here, and every
    time one was narrowed by hand the embed came back as a browser
    security refusal on the next site that tried to use it. Nothing is
    protected by narrowing it -- the data front end carries no session,
    no sign-in and no write at all (urls_data.py) -- so the header is a
    constant.
    """
    visual = _get_visual(request, slug=slug, uuid=uuid)
    asked = _asked_for_version(request)
    if asked is not None and not visual.snapshots.filter(version=asked).exists():
        raise Http404(f"No version {asked} of this visual")
    credit = _credit_line(visual)
    response = render(
        request,
        "visuals/embed.html",
        {
            "visual": visual,
            "renderer": f"visuals/renderers/{visual.template}.html",
            "feed": _feed_url(visual, by_uuid=uuid is not None, version=asked),
            "stamp": "",
            "theme_stamp": _theme_for(request, visual),
            "without_headline": _without_headline(request),
            "without_caption": _without_caption(request),
            "geo_preload": _geo_preload(visual),
            "libs": libs_for(visual.render_config.get("kind")),
            "credit_name": credit[0],
            "credit_href": credit[1],
        },
    )
    response["Content-Security-Policy"] = "frame-ancestors *"
    return _cache_for(response, visual, asked is not None)


@requires(READ)
def index(request):
    """Visuals this person may see: theirs, ones wired to a dataset they
    own, and everything if they are an admin.

    Filtered in Python rather than in the query. The rule is a union of
    three conditions, one of which crosses to the crawler's database --
    dataset ownership is a grant here, dataset membership is a slug
    there -- so a single queryset cannot express it. The list is small
    (visuals are authored by hand, not generated) and the alternative is
    a query that looks clever and is wrong at the join.
    """
    visuals = []
    # The person's grants, read once for the whole list (services.Standing).
    standing = Standing(request.user)
    for v in Visual.objects.all():
        if not visible_to(request.user, v, standing):
            continue
        # The edit link follows the visual, not the privilege: a viewer
        # sees every published visual and may act on none of them.
        v.actionable = may_act_on(request.user, v, standing)
        visuals.append(v)

    from visuals.models import Folder

    folders = list(Folder.objects.all())
    filed = {f.id: [] for f in folders}
    unfiled = []
    for v in visuals:
        # `.get` with a default, so a visual whose folder was deleted
        # between the two queries lands in unfiled rather than raising.
        filed.get(v.folder_id, unfiled).append(v)

    return render(
        request,
        "visuals/index.html",
        {
            "visuals": visuals,
            # Named projects first, then whatever nobody has filed. An
            # empty folder still shows: it is somewhere to drag to, and a
            # folder that vanished when its last visual moved out would be
            # a folder you could not put anything back into.
            "groups": [{"folder": f, "visuals": filed[f.id]} for f in folders],
            "unfiled": unfiled,
            "folders": folders,
            "themes": _themes(),
            # The way back from a palette change, offered on the folder
            # that changed rather than as a message somebody has to read
            # and then act on from memory.
            "undo_folder": _int_or_none(request.GET.get("undo")),
            "undo_was": (request.GET.get("was") or "").strip(),
        },
    )


def _themes():
    """The palettes a folder may be set to, as (id, label, swatch)."""
    from visuals.panels import THEMES

    return THEMES


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _untitled_folder_name():
    """A name for a folder somebody made without naming.

    Numbered rather than a uuid: it is a heading a person reads on a page
    of their own work, and "Untitled folder 3" says which one it is where
    a uuid says only that nobody has named it. Renaming is what it is for.
    """
    from visuals.models import Folder

    taken = set(Folder.objects.values_list("name", flat=True))
    if "Untitled folder" not in taken:
        return "Untitled folder"
    n = 2
    while f"Untitled folder {n}" in taken:
        n += 1
    return f"Untitled folder {n}"


@requires(DESIGN)
def folder_rename(request, pk):
    """Rename a folder.

    Separate from creating one because that is the point of letting an
    unnamed folder exist: the naming happens later, when there is
    something in it to name.
    """
    from django.contrib import messages

    from visuals.models import Folder

    if request.method != "POST":
        raise Http404("Use the form")
    folder = Folder.objects.filter(pk=pk).first()
    if folder is None:
        raise Http404("No such folder")

    name = (request.POST.get("name") or "").strip()
    if not name:
        messages.error(request, "A folder needs a name to be renamed to.")
    elif Folder.objects.filter(name__iexact=name).exclude(pk=folder.pk).exists():
        messages.error(request, f"There is already a folder called \u201c{name}\u201d.")
    else:
        was, folder.name = folder.name, name[:120]
        folder.save(update_fields=["name"])
        messages.success(
            request, f"\u201c{was}\u201d is now \u201c{folder.name}\u201d."
        )
    return redirect("visuals:index")


# Where a folder's cleared per-visual palettes wait for an undo. On the
# session rather than a column: it is one step of history for one person,
# it expires with the login, and an undo nobody takes should leave nothing
# behind in the database.
_THEME_UNDO = "visuals:folder-theme-undo:"


@requires(DESIGN)
def folder_set_theme(request, pk):
    """Set the palette every visual in a folder inherits.

    A folder is a project and its charts are read together, so the palette
    belongs to the folder. Changing it restyles every visual inside --
    which is a lot of charts moving at once, and why the control asks
    before it does it.

    IT HAS TO CLEAR THE PER-VISUAL THEME TO DO THAT. Inheritance only
    applies where a visual has no theme of its own, and until this week
    the Look step wrote one on EVERY visit: a visual that had merely been
    opened carried an explicit palette. So on the existing corpus setting
    a folder's palette restyled nothing at all and the success message
    said "0 visuals restyled" -- the control existed, and the only way to
    get a folder into one palette was still to open each visual and set
    it by hand, which was the thing it was built to replace.

    Clearing is what makes the folder the answer rather than a default
    nobody reaches. A visual can still refuse it afterwards, in the Look
    step, and that choice survives until the folder's palette is set
    again -- deliberately, behind the same confirm.

    UNDOING IT IS THE POINT, and now it has more to put back than the
    folder's own value. What each visual carried is stashed on the session
    under the folder's key, so undo restores the overrides it cleared
    rather than leaving them flattened. The previous value rides back on
    the redirect, so the folder's row offers the way back rather than
    asking somebody to remember what it was.
    """
    from django.contrib import messages

    from visuals.models import Folder
    from visuals.panels import THEME_IDS

    if request.method != "POST":
        raise Http404("Use the form")
    folder = Folder.objects.filter(pk=pk).first()
    if folder is None:
        raise Http404("No such folder")

    theme = (request.POST.get("theme") or "").strip()
    if theme and theme not in THEME_IDS:
        messages.error(request, f"No such theme: {theme}.")
        return redirect("visuals:index")

    # UNDO COMES BACK THROUGH THIS VIEW, and it has to put back more than
    # the folder's own value -- setting a palette clears the per-visual
    # overrides standing in the way of it, and an undo that restored only
    # the folder would leave those flattened for good.
    if request.POST.get("restore"):
        folder.theme = theme
        folder.save(update_fields=["theme"])
        overrides = request.session.pop(f"{_THEME_UNDO}{folder.pk}", {}) or {}
        for visual in folder.visuals.filter(pk__in=overrides):
            config = dict(visual.config or {})
            config["theme"] = overrides[str(visual.pk)]
            visual.config = config
            visual.save(update_fields=["config"])
        messages.success(
            request,
            f"{folder.name} is back on {theme or 'the house default'}"
            + (
                f", and {len(overrides)} visual"
                f"{'' if len(overrides) == 1 else 's'} kept what "
                f"{'it' if len(overrides) == 1 else 'they'} had chosen."
                if overrides
                else "."
            ),
        )
        return redirect("visuals:index")

    was = folder.theme
    if was == theme:
        return redirect("visuals:index")
    folder.theme = theme
    folder.save(update_fields=["theme"])

    # The overrides that were standing in the way, kept so undo can put
    # them back, then cleared so the folder's palette is what the project
    # looks like.
    overrides = {}
    for visual in folder.visuals.all():
        config = dict(visual.config or {})
        if not config.get("theme"):
            continue
        overrides[str(visual.pk)] = config.pop("theme")
        visual.config = config
        visual.save(update_fields=["config"])
    request.session[f"{_THEME_UNDO}{folder.pk}"] = overrides

    # Every visual in the folder moved, because none of them can refuse
    # any more. Counting only the ones that were already inheriting is
    # what reported "0 visuals restyled" on a folder of eight.
    moved = folder.visuals.count()
    messages.success(
        request,
        f"{folder.name}: {theme or 'the house default'} now, "
        f"{moved} visual{'' if moved == 1 else 's'} restyled.",
    )
    return redirect(f"{reverse('visuals:index')}?undo={folder.pk}&was={was}")


def folder_preview(request, pk):
    """Every visual in one folder, small, on one page.

    A LIST OF TITLES DOES NOT SAY WHAT A PROJECT LOOKS LIKE. The index
    answers "what is in here" and cannot answer "do these read as one
    set" -- which is the question a folder palette exists to serve, and
    the only way to answer it is to see them together.

    Each one is its own embed in an iframe rather than a screenshot: the
    embed already exists, already serves the pinned snapshot, and is the
    same thing a reader will see. A thumbnail would be a second rendering
    path to keep true, and the first time it drifted this page would be
    quietly lying about the work.

    Readable by anyone who can read the index. It shows what the index
    shows, in a different arrangement.
    """
    from visuals.models import Folder

    folder = Folder.objects.filter(pk=pk).first()
    if folder is None:
        raise Http404("No such folder")
    return render(
        request,
        "visuals/folder_preview.html",
        {
            "folder": folder,
            # Ordered as the index orders them, so the page is the same
            # set in the same sequence rather than a second opinion.
            "visuals": folder.visuals.all(),
        },
    )


@requires(DESIGN)
def folder_create(request):
    """Make a project folder, and say so either way.

    The first version did the work and reported nothing: an empty name and
    a name already taken both redirected to a page that looked exactly as
    it had before. Somebody pressing the button and seeing no folder has
    no way to tell whether it failed, whether it worked and is hidden, or
    whether the button does anything at all -- and pressing it again is
    the reasonable next move, which also does nothing.
    """
    from django.contrib import messages

    from visuals.models import Folder

    if request.method != "POST":
        raise Http404("Use the form")

    name = (request.POST.get("name") or "").strip()
    if not name:
        # Make it anyway. Refusing without a name asks somebody to know,
        # before they have a folder, what the folder is going to be for --
        # and the button that refused said nothing, so the answer looked
        # like "this does not work". A folder that exists can be renamed;
        # one that was never made cannot.
        name = _untitled_folder_name()
    if (existing := Folder.objects.filter(name__iexact=name).first()) is not None:
        # Not an error: the folder they asked for is there. Saying so
        # beats refusing silently, and beats a second folder with the
        # same name in a different case.
        messages.info(request, f"“{existing.name}” already exists.")
    else:
        folder = Folder.objects.create(name=name[:120], created_by=request.user)
        messages.success(request, f"Added “{folder.name}”.")
    return redirect("visuals:index")


@requires(DESIGN)
def visual_move(request, slug):
    """File a visual into a folder, or out of every folder.

    The check is the same one that guards editing it: filing is a change
    to the record, and somebody who may not change a visual may not decide
    where it lives either.
    """
    from visuals.models import Folder

    if request.method != "POST":
        raise Http404("Use the control")
    visual = _get_visual(request, slug)
    if not may_act_on(request.user, visual):
        raise PermissionDenied("This visual is not yours to move.")

    wanted = (request.POST.get("folder") or "").strip()
    visual.folder = Folder.objects.filter(pk=wanted).first() if wanted else None
    visual.save(update_fields=["folder", "updated_at"])
    if request.headers.get("X-Requested-With") == "fetch":
        return JsonResponse({"folder": visual.folder_id, "slug": visual.slug})
    return redirect("visuals:index")


# --- the form-driven builder (SCOPE.md §2.7 v2) -----------------------------


@requires(DESIGN)
def builder_new(request):
    """Pick a data source, get a draft visual with a first snapshot."""
    error = None
    if request.method == "POST":
        title = request.POST.get("title", "").strip()
        kind = request.POST.get("source_kind", "")
        if not title:
            error = "A title is required."
        elif kind not in (CORPUS, INLINE, BIGQUERY, GCS, STORIES, REGISTRY):
            error = "Pick a data source."
        else:
            slug = base = slugify(title)[:40] or "visual"
            n = 2
            while Visual.objects.filter(slug=slug).exists():
                slug = f"{base}-{n}"
                n += 1
            visual = Visual(
                slug=slug,
                title=title,
                source_kind=kind,
                query=request.POST.get("query", "").strip(),
                bucket_path=request.POST.get("bucket_path", "").strip(),
                template="builder",
                # No kind: step one asks. Seeding "table" answered its
                # question before anybody was asked it, and the gallery
                # then opened with a choice nobody had made.
                config={},
                created_by=request.user,
            )
            try:
                visual.full_clean()
                visual.save()
                if kind == INLINE:
                    upload = request.FILES.get("file")
                    if upload is None:
                        raise BuilderError("Upload a CSV.")
                    rows = parse_upload(upload)
                    record_snapshot(
                        visual,
                        request.user,
                        rows,
                        note=f"uploaded {upload.name}",
                    )
                elif kind != CORPUS:
                    refresh_snapshot(visual, request.user)
                # A corpus visual has nothing to snapshot yet: what it draws
                # is decided by the steps, and asking now would fail on a
                # spec nobody has written.
            except (BuilderError, DataSourceError) as exc:
                if visual.pk:
                    visual.delete()
                error = str(exc)
            except ValidationError as exc:
                error = "; ".join(
                    f"{field}: {' '.join(messages)}"
                    for field, messages in exc.message_dict.items()
                )
            else:
                # Into the builder, at its first step. The old form still
                # exists for what the steps do not cover yet, and is linked
                # from every one of them -- but it is not where somebody
                # who has just made a visual should land.
                return redirect("visuals:builder_step", visual.slug, "type")
    return render(request, "visuals/builder_new.html", {"error": error})


@requires(DESIGN)
def builder_edit(request, slug):
    visual = Visual.objects.filter(slug=slug, template="builder").first()
    if visual is None:
        raise Http404("No such builder visual")
    if not may_act_on(request.user, visual):
        # Holding `design` says they build visuals; it does not say they
        # build *this* one. A published visual is visible to anyone signed
        # in, so the edit page has to check the visual and not only the
        # privilege -- otherwise seeing it would be enough to change it.
        raise PermissionDenied("Not yours to edit")
    error = None

    if request.method == "POST":
        form = request.POST.get("form")
        try:
            if form == "config":
                from visuals.geofocus import state_of

                config = config_from_form(request.POST, state_of(visual.datasets))
                visual.config = config
                visual.save(update_fields=["config", "updated_at"])
                AuditLogEntry.objects.create(
                    actor=request.user,
                    action="visual:config",
                    target_table="visuals",
                    target_ids=[visual.slug],
                    after=config,
                    reason=f"builder config for {visual.slug}",
                )
            elif form == "pivot":
                spec = {
                    "shape": request.POST.get("shape") or "",
                    "dimensions": [d for d in request.POST.getlist("dimensions") if d],
                    "measure": request.POST.get("measure") or "articles",
                    "dataset": request.POST.get("f_dataset") or "",
                    "scope": request.POST.get("f_scope") or "",
                    "cin": request.POST.get("f_cin") or "",
                    "publisher_county": request.POST.get("f_publisher_county") or "",
                    "publisher_city": request.POST.get("f_publisher_city") or "",
                    "from": request.POST.get("f_from") or "",
                    "to": request.POST.get("f_to") or "",
                    "min_articles": request.POST.get("min_articles") or "",
                    "min_publishers": request.POST.get("min_publishers") or "",
                    "enriched_only": bool(request.POST.get("enriched_only")),
                    "news_only": bool(request.POST.get("news_only")),
                    "labeled_only": bool(request.POST.get("labeled_only")),
                }
                visual.spec = {k: v for k, v in spec.items() if v not in ("", [], None)}
                visual.source_kind = CORPUS
                # Freeze what this visual is wired to, now, from what its
                # author may read (ROADMAP item 1). A named dataset wires
                # it to that one; no name wires it to everything the
                # author could see, which is what the query will actually
                # aggregate. Recomputed on every pivot save, because
                # changing the spec changes the wiring.
                visual.datasets = _wired_datasets(request.user, visual.spec)
                visual.save(
                    update_fields=["spec", "source_kind", "datasets", "updated_at"]
                )
                refresh_snapshot(visual, request.user)
            elif form == "source":
                # The query and the bucket path are a visual's plumbing,
                # and this page says it is where plumbing is changed --
                # but the field was never here, so a BigQuery visual's
                # SELECT could be written once at creation and never read
                # or corrected. The only way to see it was the database.
                #
                # Validated through the model, so the rule that a
                # BigQuery visual needs a query is enforced in one place
                # rather than restated here.
                before = {"query": visual.query, "bucket_path": visual.bucket_path}
                visual.query = request.POST.get("query", "").strip()
                visual.bucket_path = request.POST.get("bucket_path", "").strip()
                visual.full_clean(exclude=["datasets"])
                visual.save(update_fields=["query", "bucket_path", "updated_at"])
                AuditLogEntry.objects.create(
                    actor=request.user,
                    action="visual:source",
                    target_table="visuals",
                    target_ids=[visual.slug],
                    before=before,
                    after={
                        "query": visual.query,
                        "bucket_path": visual.bucket_path,
                    },
                    reason=f"source edited for {visual.slug}",
                )
                # Not refreshed here. Changing the query and running it
                # are separate acts: a reviewer correcting a SELECT
                # should be able to read it back before it replaces the
                # snapshot everyone is looking at.
            elif form == "refresh":
                refresh_snapshot(visual, request.user)
            elif form == "upload":
                upload = request.FILES.get("file")
                if upload is None:
                    raise BuilderError("Upload a CSV.")
                rows = parse_upload(upload)
                record_snapshot(
                    visual, request.user, rows, note=f"uploaded {upload.name}"
                )
            elif form == "publish":
                # Capture, then pin -- the same two steps the Publish
                # STEP does (panels.py). They differed, and publishing
                # from this page pinned whatever snapshot happened to
                # exist while the preview above it ran live.
                #
                # Seen on 2026-09-11: a story map whose preview drew 23
                # counties stayed published at 9, taken that morning
                # before the articles were re-enriched and by code since
                # replaced. Pressing publish again changed nothing,
                # because the thing it pinned had not moved -- and the
                # CSV export carried the stale numbers with it, since a
                # published visual's downloads come from its snapshot.
                #
                # Not for an upload, where the rows are the snapshot and
                # there is no source to run.
                if visual.source_kind != INLINE:
                    refresh_snapshot(visual, request.user)
                publish(visual, request.user)
            elif form == "unpublish":
                unpublish(visual, request.user)
        except (BuilderError, DataSourceError, NotPublishable) as exc:
            error = str(exc)
        except ValidationError as exc:
            # The model's own rules, shown rather than raised. A BigQuery
            # visual with its query emptied is the case that matters: the
            # rule already exists in Visual.clean(), and without this it
            # reached the reader as a 500.
            error = "; ".join(
                f"{field}: {' '.join(problems)}"
                for field, problems in exc.message_dict.items()
            )
            visual.refresh_from_db()
        else:
            return redirect("visuals:builder_edit", visual.slug)

    snapshot = visual.snapshots.order_by("-version").first()
    data = snapshot.data if snapshot else []
    # A story-map payload is layers, not rows; the grid shows its points.
    rows = data.get("points", []) if isinstance(data, dict) else data
    columns = list(rows[0].keys()) if rows else []

    from visuals.corpus import DIMENSIONS, MEASURES

    return render(
        request,
        "visuals/builder_edit.html",
        {
            "visual": visual,
            "snapshot": snapshot,
            "columns": columns,
            "chart_kinds": CHART_KINDS,
            # OBJECTS, NOT PRE-ENCODED JSON. `{{ config_json }}` in a
            # <script> is autoescaped -- every `"` becomes `&quot;` -- so
            # `JSON.parse` threw on the first line of the page's script and
            # took everything after it with it: the form was never
            # hydrated, `updateVisibility` never ran, the preview never
            # drew. A locator map showed "table" and an empty title, and
            # saving that page wrote them over a correct config.
            #
            # `json_script` escapes for exactly this context. `columns`
            # already used it, which is why the column pickers were the one
            # part of the page that worked.
            "config_json": visual.config or {},
            "embed_snippet": embed_snippet(visual),
            "spec_json": visual.spec or {},
            "preview_json": rows[:5000],
            "dimensions": [
                {"key": k, "label": v["label"], "note": v.get("note", "")}
                for k, v in DIMENSIONS.items()
            ],
            "measures": [{"key": k, "label": v["label"]} for k, v in MEASURES.items()],
            "datasets": _dataset_choices(),
            "error": error,
        },
    )


def _readable_datasets(user):
    """The datasets this person may draw on, as the picker's options.

    Offering one they cannot read invites a refusal on the next screen;
    `datasets_for` is the same helper every other scoped picker uses.
    """
    from django.db import DatabaseError

    from explorer.scoping import datasets_for

    try:
        return list(datasets_for(user, READ).order_by("label").values("slug", "label"))
    except DatabaseError:
        return []


def _dataset_choices():
    from django.db import DatabaseError

    from explorer.models import Dataset

    try:
        return list(Dataset.objects.order_by("label").values("slug", "label"))
    except DatabaseError:
        return []


@requires(DESIGN)
def builder_type(request, slug):
    """Step one: pick a visualization type.

    The gallery, grouped by the question each family answers, with types
    that cannot be built from the data on hand greyed and carrying the
    reason. A type is never hidden — knowing a dot map exists and needs
    coordinates is worth more than not knowing it exists.
    """
    from visuals.types import BY_ID, FAMILIES, column_types, gallery

    visual = _get_visual(request, slug)
    if not may_act_on(request.user, visual):
        raise PermissionDenied("This visual is not yours to change.")

    snapshot = visual.snapshots.order_by("-version").first()
    data = snapshot.data if snapshot else []
    rows = data.get("points", []) if isinstance(data, dict) else data
    available = column_types(rows)

    if request.method == "POST":
        chosen = request.POST.get("kind", "")
        if chosen not in BY_ID:
            raise Http404("No such chart type")
        # Keep everything else. Changing the type is the only step that can
        # invalidate an earlier choice, and the rule is to keep the choice
        # and mark it unusable rather than empty the form (ROADMAP item 20).
        config = dict(visual.config or {})
        config["kind"] = chosen
        visual.config = config
        visual.save(update_fields=["config", "updated_at"])
        AuditLogEntry.objects.create(
            actor=request.user,
            action="visual:type",
            target_table="visuals",
            target_ids=[visual.slug],
            after={"kind": chosen},
            reason=f"chart type for {visual.slug}",
        )
        return redirect("visuals:builder_edit", visual.slug)

    entries = gallery(available, len(rows))
    chosen = (visual.config or {}).get("kind", "")
    grouped = [
        {
            "family": family,
            "types": [e for e in entries if e["family"] == family],
        }
        for family in FAMILIES
    ]
    return render(
        request,
        "visuals/builder_type.html",
        {
            "visual": visual,
            "groups": [g for g in grouped if g["types"]],
            "empty_families": [g["family"] for g in grouped if not g["types"]],
            "chosen": chosen,
            "available": sorted(available.items()),
            "has_data": bool(rows),
            "row_count": len(rows),
        },
    )


# --- the builder, one step at a time -----------------------------------------


#: Stands in for a state or county a publisher record does not carry. One
#: sentinel so the grouping has a key; the label says which field is
#: missing, because "Not recorded" under "Not recorded" tells a reader that
#: something is absent without saying what.
UNRECORDED = "\u0000unrecorded"


def newsroom_counts_for(scopes):
    """Articles per newsroom for a set of dataset scopes.

    Its own function rather than the body of the view, so `warm_caches`
    can fill the same entries the step will read. A warmer that recomputes
    something adjacent warms nothing.
    """
    from django.db.models import Count

    from explorer.models import Article
    from visuals.corpus import (
        CORPUS_CACHE_SECONDS,
        _cache_key,
        scope_key,
        scoped_members,
    )

    key = _cache_key("visuals.newsroom_counts", scope_key(scopes))
    counts = cache.get(key)
    if counts is not None:
        return counts
    members = scoped_members(scopes)
    ids = set(members.values_list("source_id", flat=True))
    counts = {
        str(k): v
        for k, v in Article.objects.filter(candidate_link__source_id__in=ids)
        .values_list("candidate_link__source_id")
        .annotate(n=Count("id"))
        .values_list("candidate_link__source_id", "n")
    }
    cache.set(key, counts, CORPUS_CACHE_SECONDS)
    return counts


@requires(DESIGN)
def newsroom_counts(request, slug):
    """Articles per newsroom, fetched after the step has drawn.

    This is the expensive half of the newsroom step and none of its
    structure: an aggregate over every article in every dataset the visual
    is wired to, where listing the newsrooms themselves is a few hundred
    rows. Counting it inline took the step to 24 seconds and drew nothing
    until it finished.
    """

    visual = _get_visual(request, slug=slug)
    return JsonResponse({"counts": newsroom_counts_for(scopes_of(visual))})


@requires(DESIGN)
def dimension_values(request, slug, dim):
    """Every value of a dimension nobody put on an axis.

    A facet-only dimension -- which model ran, why a story was skipped --
    narrows a chart without being one, so there is no role to look it up
    by. Same answer, same shape; only the way in differs.
    """
    visual = _get_visual(request, slug=slug)
    if not may_act_on(request.user, visual):
        raise PermissionDenied
    return _values_response(request, visual, dim)


@requires(DESIGN)
def role_values(request, slug, role):
    """Every value of the variable in a role, counted, on demand.

    One aggregate over the corpus per call. It used to run once per role
    while the step rendered -- three for a chord, before anything drew --
    to fill a disclosure that starts closed. Now it runs when somebody
    opens one.
    """
    visual = _get_visual(request, slug=slug)
    if not may_act_on(request.user, visual):
        raise PermissionDenied
    chosen = ((visual.spec or {}).get("roles") or {}).get(role, "")
    return _values_response(request, visual, chosen)


def _values_response(request, visual, chosen):
    """The value list for one dimension, however it was reached."""
    from visuals.corpus import CorpusSpecError, values_of

    if not chosen:
        return JsonResponse({"values": []})
    kept = set(((visual.spec or {}).get("only") or {}).get(chosen) or [])
    scopes = scopes_of(visual)
    if not scopes:
        from accounts.privileges import READ
        from explorer.scoping import scopes_for

        scopes = scopes_for(request.user, READ)
    # A publisher or a place is already arranged, and the newsroom step
    # arranges it: county inside state, newsrooms inside county, counted.
    # A flat list of 179 publishers or 109 cities is the same information
    # with the arrangement thrown away -- and it costs an aggregate over
    # the articles to produce, where the tree is the source table and one
    # counts map the warmer has already filled.
    if chosen in _CASCADES:
        return JsonResponse(_cascade(visual, chosen, kept, scopes))

    try:
        rows = values_of(chosen, visual.spec or {}, scopes)
    except (CorpusSpecError, DataSourceError) as exc:
        # A facet that cannot be counted leaves the picker working rather
        # than taking the step down with it.
        return JsonResponse({"values": [], "error": str(exc)})
    return JsonResponse(
        {
            "values": [
                {"value": value, "n": n, "kept": not kept or value in kept}
                for value, n in rows
            ]
        }
    )


#: Which dimensions are arranged rather than listed, and how deep. A
#: publisher belongs to a county and a city belongs to a county in a
#: state; the levels are the ones the newsroom step already shows.
_CASCADES = {
    "publisher": ("county",),
    "publisher_name": ("county",),
    "publisher_city": ("state", "county"),
    "publisher_county": ("state",),
}


def _cascade(visual, chosen, kept, scopes):
    """The facet as the newsroom step draws it: a tree, and counted.

    Nested rather than flattened, because the newsroom step's tree is
    what somebody already knows how to work: a state opens into counties
    and a county into newsrooms, each level with a box that takes all of
    it. A flat list of groups is the same information with two of the
    three levels thrown away.

    Built from the same tree and the same counts, so the two screens
    cannot disagree about which newsrooms exist or how much each
    published -- and so opening a facet costs a cached lookup rather than
    a fresh aggregate.
    """
    from datasets.geo import state_name
    from visuals.panels import NA_COUNTY, NA_STATE

    tree = _newsroom_tree(visual)
    counts = newsroom_counts_for(scopes)

    def label_of(state):
        return NA_STATE if state == UNRECORDED else (state_name(state) or state)

    def county_label(county):
        return NA_COUNTY if county == UNRECORDED else county

    def rows_for(sources):
        """The leaves under one county, for the dimension being narrowed."""
        if chosen == "publisher_city":
            cities = {}
            for source in sources:
                city = (source.get("city") or "").strip() or UNRECORDED
                cities[city] = (cities.get(city) or 0) + (
                    counts.get(str(source["id"]), 0) or 0
                )
            return [
                _row(city, county_label(city), n, kept)
                for city, n in sorted(cities.items())
            ]
        out = []
        for source in sources:
            value = source["host"] if chosen == "publisher" else source["name"]
            if not value:
                continue
            out.append(
                _row(value, source["name"], counts.get(str(source["id"]), 0) or 0, kept)
            )
        return out

    states = []
    for state in sorted(tree, key=lambda s: (s == UNRECORDED, s)):
        counties = tree[state]
        groups = []
        for county in sorted(counties, key=lambda c: (c == UNRECORDED, c)):
            sources = counties[county]
            total = sum(counts.get(str(s["id"]), 0) or 0 for s in sources)
            if chosen == "publisher_county":
                # The county *is* the leaf here, so a state opens straight
                # onto its counties rather than onto a level of one.
                groups.append(_row(county, county_label(county), total, kept))
                continue
            leaves = rows_for(sources)
            if leaves:
                groups.append(
                    {"label": county_label(county), "n": total, "values": leaves}
                )
        if not groups:
            continue
        states.append(
            {
                "label": label_of(state),
                "n": sum(g["n"] or 0 for g in groups),
                # A county facet has its values here; the others have
                # another level of groups first.
                "values" if chosen == "publisher_county" else "groups": groups,
            }
        )

    flat = []
    for state in states:
        for item in state.get("values") or state.get("groups") or ():
            flat.extend(item.get("values") or [item])

    return {
        "cascade": True,
        "levels": 2 if chosen == "publisher_county" else 3,
        "tree": states,
        # Flat too, so anything reading the older shape keeps working.
        "values": flat,
    }


def _row(value, name, n, kept):
    return {
        "value": value,
        "name": name,
        "n": n,
        "kept": not kept or value in kept,
    }


def _newsroom_tree(visual):
    """State -> county -> newsrooms, for the datasets this visual draws on.

    Built from the sources themselves rather than a stored shape, so a
    publisher added yesterday appears without anything being rebuilt --
    but held for ten minutes once built, because building it counts every
    article in every dataset the visual is wired to, and walking back and
    forth through the builder should not pay that each time.
    """

    return newsroom_tree_for(scopes_of(visual))


#: " County", " Parish" and " Borough" -- the three things a US county
#: is called, and all three are suffixes the bare name drops.
_COUNTY_SUFFIX = re.compile(r"\s+(County|Parish|Borough|City and Borough)$", re.I)

#: Periods are punctuation, not identity: no two counties differ only by
#: one. Removing them from the KEY lets "St Louis" and "St. Louis" meet
#: without touching case, which would break DeKalb and McDonald.
_PERIOD = re.compile(r"\.")


def _county_key(value):
    """One key per county, whatever the record spells it.

    `sources.county` is free text: nothing validates it on the way in, so
    a county arrives as "Callaway" from one publisher and "Callaway
    County" from the next and the tree grows two branches for one place.

    It does NOT try to decide whether the value is a county at all. A
    publisher whose county column held "Nexstar Media Inc" -- the owner,
    written into the wrong field -- appeared in the builder as a county,
    and no amount of string tidying turns that into Jackson. That is a
    data repair, made 2026-09-14, and the guard against a repeat belongs
    where the value is written rather than where it is read.

    IT DOES NOT TOUCH CASE EITHER, deliberately. Title-casing would be
    the obvious next step and it breaks two real counties: `DeKalb` and
    `McDonald` become "Dekalb" and "Mcdonald". Nothing in the data needs
    it -- no county is spelled two ways once the suffix is gone -- so
    folding case here would be machinery for a problem that does not
    exist, bought at the price of two names it would get wrong.

    `St. Louis City` survives for the same kind of reason: it is an
    independent city, not St. Louis County, and only "City and Borough"
    is stripped rather than a bare trailing "City".
    """
    bare = _COUNTY_SUFFIX.sub("", (value or "").strip()).strip()
    # PERIODS DO NOT DISTINGUISH TWO COUNTIES. "St Louis" and "St. Louis"
    # are one place, and both were in the data: 18 sources wrote the
    # period and 3 did not, so the tree grew two St Louis branches the
    # same way it grew two Callaway ones. Same for St Charles.
    return _PERIOD.sub("", bare) or UNRECORDED


def newsroom_tree_for(scopes):
    """The same tree, by scope rather than by visual.

    Its own function so `warm_caches` can fill the entry the step will
    read, the way it already does for the counts. Warming something
    adjacent warms nothing -- and the facet cascade reads this too now,
    so an unwarmed tree is a facet that waits on it.
    """
    from explorer.models import Source
    from visuals.corpus import (
        CORPUS_CACHE_SECONDS,
        _cache_key,
        scope_key,
        scoped_members,
    )

    # 13 to 24 seconds without this: a count of articles per source across
    # every dataset the visual is wired to, rebuilt on every visit to the
    # step. Keyed on the scopes, because those decide which sources are in
    # it and a key without them would show one author another's newsrooms.
    key = _cache_key("visuals.newsroom_tree", scope_key(scopes))
    hit = cache.get(key)
    if hit is not None:
        return hit

    members = scoped_members(scopes)
    ids = set(members.values_list("source_id", flat=True))
    tree = {}
    for source in Source.objects.filter(id__in=ids):
        # A publisher record needs a state and a county. One missing is not
        # a place called "?" -- it is a record the scan already flags, and
        # saying so is more use than a punctuation mark nobody can act on.
        state = ((source.meta or {}).get("state") or "").strip() or UNRECORDED
        # NORMALISED, because `sources.county` is free text and two
        # spellings of one county split it into two branches. The Missouri
        # tree carried "Callaway" and "Callaway County" side by side, each
        # holding one newsroom, which reads as two counties with one paper
        # apiece rather than one county with two.
        #
        # 252 of the 253 recorded counties use the bare name, so the bare
        # name is the convention and the suffix is what gets dropped.
        county = _county_key(source.county)
        tree.setdefault(state, {}).setdefault(county, []).append(
            {
                "id": source.id,
                "name": source.canonical_name or source.host,
                # Read by the facet cascade, which groups the same
                # sources a different way. Carried here rather than
                # fetched again: this is the query that already has them.
                "host": source.host_norm or source.host,
                "city": (source.city or "").strip(),
                # Filled in after the page paints, by newsroom_counts
                # below. None rather than 0, so the template can tell
                # "not counted yet" from "counted, and none".
                "count": None,
            }
        )
    for state in tree:
        for county in tree[state]:
            tree[state][county].sort(key=lambda r: r["name"].lower())
    cache.set(key, tree, CORPUS_CACHE_SECONDS)
    return tree


@requires(DESIGN)
def builder_duplicate(request, slug):
    """Copy a visual and open the copy.

    POST only: it creates a record, and a link that creates records is one
    a crawler or a prefetch can trip.
    """
    if request.method != "POST":
        raise Http404("Use the button")
    visual = _get_visual(request, slug)
    if not may_act_on(request.user, visual):
        raise PermissionDenied("This visual is not yours to copy.")
    from visuals.services import duplicate

    copy = duplicate(visual, request.user)
    return redirect("visuals:builder_step", copy.slug, "type")


@requires(DESIGN)
def builder_delete(request, slug):
    """Delete a visual, and say so in the audit log.

    POST only, for the reason `builder_duplicate` is: a link that changes
    records is one a crawler or a link prefetch can trip, and this one
    cannot be undone by clicking again.

    A PUBLISHED visual is refused. Something may be embedding it, and an
    embed that 404s is a hole in somebody else's page -- unpublish first,
    which is reversible, then delete. Deleting a draft takes its snapshots
    with it (the FK cascades), and that is the whole of it.
    """
    from django.contrib import messages

    if request.method != "POST":
        raise Http404("Use the button")
    visual = _get_visual(request, slug)
    if not may_act_on(request.user, visual):
        raise PermissionDenied("This visual is not yours to delete.")
    if visual.status == Visual.PUBLISHED:
        messages.error(
            request,
            f"{visual.title} is published. Unpublish it first — something "
            "may be embedding it.",
        )
        return redirect("visuals:builder_edit", visual.slug)

    title, slug_deleted = visual.title, visual.slug
    AuditLogEntry.objects.create(
        actor=request.user,
        action="visual:delete",
        target_table="visuals",
        target_ids=[slug_deleted],
        before={
            "title": title,
            "status": visual.status,
            "kind": (visual.config or {}).get("kind", ""),
        },
        reason=f"deleted {slug_deleted}",
    )
    visual.delete()
    messages.success(request, f"Deleted {title}.")
    return redirect("visuals:index")


@requires(DESIGN)
def builder_step(request, slug, step):
    """One step of the builder.

    Every step renders the same shell -- the sentence, the rail, the
    preview -- and swaps the panel. A step writes only the keys it owns, so
    coming back to an earlier one changes that choice and leaves the rest
    (ROADMAP item 20).
    """
    from visuals import panels
    from visuals.sentence import article, is_complete, parts_for
    from visuals.steps import BY_SLUG, next_after, reached, steps_for

    if step not in BY_SLUG:
        raise Http404("No such step")
    visual = _get_visual(request, slug)
    if not may_act_on(request.user, visual):
        raise PermissionDenied("This visual is not yours to change.")

    walk = steps_for(visual)
    if step not in {s.slug for s in walk}:
        # Not a step this visual has. Refused rather than rendered,
        # because a newsroom filter saved against an upload would be a
        # filter nothing shows and nothing can undo.
        raise Http404("This visual has no such step")

    here = BY_SLUG[step]
    extra = {}
    if step == "data":
        # Only where there are datasets to choose between. An upload's
        # data step is its file, and listing the corpus for it asks the
        # crawler a question about a visual that does not read from it.
        if visual.source_kind == CORPUS:
            extra["choices"] = _readable_datasets(request.user)
        # An upload's data step *is* a file, and a file arrives in
        # FILES rather than POST. Replacing one records a version, so it
        # is signed like every other version.
        extra["files"] = request.FILES
        extra["actor"] = request.user
    elif step == "newsrooms":
        extra["tree"] = _newsroom_tree(visual)
    elif step == "publish":
        extra["actor"] = request.user
    elif step == "fields":
        # Until the data step saves, the visual is wired to nothing and a
        # facet would count over an empty queryset. The author's own scopes
        # stand in while they are still building it.
        extra["user"] = request.user

    panel = getattr(panels, "field_panel" if step == "fields" else f"{step}_panel")
    error = ""

    if request.method == "POST":
        try:
            written = panel(visual, request.POST, **extra)
        except ValueError as exc:
            error = str(exc)
        else:
            fields = []
            for holder, values in written.items():
                current = dict(getattr(visual, holder) or {})
                current.update(values)
                setattr(visual, holder, current)
                fields.append(holder)
            # One title. The Look step writes the chart's, and the record
            # carried its own -- set once when the visual was created and
            # never again -- so renaming a chart left the listing, the
            # browser tab and the preview's own heading showing whatever
            # it had been called on the day it was made.
            if "title" in written.get("config", {}):
                visual.title = written["config"]["title"] or visual.title
                fields.append("title")
            # A spec is not proof of a corpus. Every kind of visual has
            # one -- an upload's fields step writes roles and dimensions
            # like any other -- so stamping CORPUS here pointed an
            # uploaded visual at the corpus on its first save, at which
            # point its own columns were gone and its rows unreachable.
            #
            # Which datasets it is wired to is a corpus question too: an
            # upload reads none, and asking costs a query to the crawler
            # about a visual that does not read from it.
            if "spec" in written and visual.source_kind == CORPUS:
                visual.datasets = _wired_datasets(request.user, visual.spec)
                fields.append("datasets")
            visual.save(update_fields=[*fields, "updated_at"])
            AuditLogEntry.objects.create(
                actor=request.user,
                action=f"visual:{step}",
                target_table="visuals",
                target_ids=[visual.slug],
                # Flattened across holders. Every step wrote one of spec
                # or config until the data step began writing both -- the
                # slice on the spec and, for a map, where it is centred on
                # the config -- and `dict(*values)` is a TypeError the
                # moment there are two.
                after={k: v for part in written.values() for k, v in part.items()},
                reason=f"{here.label.lower()} for {visual.slug}",
            )
            if request.POST.get("stay"):
                return redirect("visuals:builder_step", visual.slug, step)
            onward = next_after(step, visual)
            return redirect("visuals:builder_step", visual.slug, onward or step)

    context = panel(visual, **extra)
    done = reached(visual)
    # Named once and used twice: the preview holds its answer under this
    # name for the tab, and the URL it fetched carries it too, so nothing
    # between here and the corpus can return one question's rows for
    # another's.
    stamp = _question_stamp(visual, True)
    credit = _credit_line(visual)
    context.update(
        {
            "visual": visual,
            "step": here,
            "steps": [
                {
                    "slug": s.slug,
                    "label": s.label,
                    "on": s.slug == step,
                    "done": s.slug in done,
                    # Nothing after the type can be decided until there is
                    # one, so those are shown and refused rather than hidden.
                    "ready": s.slug == "type" or "type" in done,
                }
                for s in walk
            ],
            "sentence": parts_for(visual, step),
            "article": article(parts_for(visual, step)),
            "complete": is_complete(visual),
            "renderer": f"visuals/renderers/{visual.template}.html",
            # The preview is a renderer like any other and needs what one
            # needs. Without `feed` the template rendered an empty string,
            # so `fetch("")` re-fetched the builder page itself and the
            # runtime tried to parse HTML: "unexpected character at line 1
            # column 1". Without `libs` no library loaded at all, because
            # an undefined name resolves to "" and "d3" in "" is false.
            "feed": _feed_url(visual, by_uuid=False, live=True, stamp=stamp),
            # Named, so walking between panels does not ask the corpus
            # the same question once per panel.
            "stamp": stamp,
            "libs": libs_for(visual.render_config.get("kind")),
            "credit_name": credit[0],
            "credit_href": credit[1],
            # What the preview is still waiting for, so it can say so
            # rather than drawing an empty chart that looks like a
            # finished one.
            "missing": _unmapped_roles(visual),
            "kind_label": _kind_label(visual),
            "live": True,
            "error": error,
        }
    )
    return render(request, f"visuals/steps/{step}.html", context)
