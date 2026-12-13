"""The data explorer: grid views over the crawler corpus (SCOPE.md §2.2).

Read-only throughout — Phase 1 has no write path, and the connection
role couldn't write anyway. Filters are the ones that mattered in the
March reconciliation: dataset, status, wire state, publisher, date
range, label confidence.

Filter vocabularies (statuses, wire states, labels, scopes, geographic
skip reasons) are read from the data, cached briefly — the grid never
invents statuses the pipeline doesn't know (SCOPE.md §2.2).
"""

from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import DatabaseError
from django.db.models import F
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.functional import cached_property

from accounts.access import ALL_SCOPES, is_application_admin
from accounts.decorators import APP, requires
from accounts.privileges import COST_PRIVILEGE, READ
from datasets.geo import level_for_geoid, name_for_geoid
from explorer.costs import billed_costs, gcp_costs, recorded_costs
from explorer.dberrors import absent_or_raise
from explorer.models import (
    Article,
    ArticleEnrichment,
    ArticleGeoid,
    ArticleOrganization,
    ArticlePerson,
    ArticlePlace,
    DatasetSource,
)
from explorer.scoping import narrow, scopes_for

PAGE_SIZE = 50
_VOCAB_CACHE_KEY = "explorer.article_filter_vocab"
_ENRICHMENT_VOCAB_CACHE_KEY = "explorer.enrichment_filter_vocab"
_VOCAB_CACHE_SECONDS = 300


def _distinct(model, field):
    """The values a column actually holds, nulls excluded, sorted."""
    return sorted(
        model.objects.filter(**{f"{field}__isnull": False})
        .values_list(field, flat=True)
        .distinct()
    )


def _filter_vocab(user=None):
    """Distinct filter values as the data defines them, or None offline.

    Cached corpus-wide, because the distinct statuses and labels are the
    same for everybody and computing them is the expensive part. The
    dataset list is the one entry that differs per reader, so it is
    narrowed after the cache rather than inside it -- caching it per user
    would multiply the entry by the number of people.
    """

    def fetch():
        return {
            "statuses": sorted(
                Article.objects.values_list("status", flat=True).distinct()
            ),
            "wire_statuses": sorted(
                Article.objects.values_list("wire_check_status", flat=True).distinct()
            ),
            "labels": _distinct(Article, "primary_label"),
            "scopes": _distinct(ArticleEnrichment, "scope"),
            "geo_skip_reasons": _distinct(ArticleEnrichment, "geo_skip_reason"),
        }

    try:
        vocab = cache.get_or_set(_VOCAB_CACHE_KEY, fetch, _VOCAB_CACHE_SECONDS)
    except DatabaseError as exc:
        absent_or_raise(exc, "explorer.views.article_vocab")
        return None

    # No dataset list here: the dataset is chosen in the bar every page
    # shares (explorer/scope.py), from the datasets this person may read.
    return vocab


# Sortable columns, with the direction each opens in. A publisher list
# reads alphabetically; a corpus reads newest first.
SORTS = {
    "date": ("Published", "publish_date", "desc"),
    "publication": ("Publisher", "candidate_link__source__canonical_name", "asc"),
    # "Last modified" answers a different question from "Published": what has
    # this pipeline touched, rather than when did the newsroom run it. A
    # spot-check after a backfill and a review of what a run changed both need
    # this one, and no other timestamp moves for a status or metadata write.
    "modified": ("Last modified", "last_modified", "desc"),
}


def _sort_state(params):
    """The requested sort, defaulted and bounded to the sortable columns."""
    key = params.get("sort", "date")
    if key not in SORTS:
        key = "date"
    direction = params.get("dir")
    if direction not in ("asc", "desc"):
        direction = SORTS[key][2]
    return key, direction


def _ordering(key, direction):
    field = F(SORTS[key][1])
    primary = (
        field.desc(nulls_last=True)
        if direction == "desc"
        else field.asc(nulls_last=True)
    )
    # created_at breaks ties so paging is stable across requests.
    return [primary, "-created_at"]


def sort_headers(key, direction):
    """Header descriptors: which column is active, and where a click goes."""
    headers = {}
    for name, (label, _field, default) in SORTS.items():
        active = name == key
        headers[name] = {
            "label": label,
            "active": active,
            # Clicking the active column reverses it; clicking another
            # opens it in its natural direction.
            "next_dir": (
                ("asc" if direction == "desc" else "desc") if active else default
            ),
            "indicator": ("▾" if direction == "desc" else "▴") if active else "",
        }
    return headers


def _many(params, key):
    """Every value given for `key`, whatever shape the caller's params are.

    The grid passes a QueryDict, where a facet chosen three times is three
    values. A saved export definition passes a plain dict, where the same
    filter arrives as a list or as one comma-joined string. All three mean
    the same thing and the filter should not care which it was handed.
    """
    getter = getattr(params, "getlist", None)
    if getter is not None:
        raw = getter(key)
    else:
        value = params.get(key)
        raw = value if isinstance(value, (list, tuple)) else [value]
    out = []
    for value in raw:
        if not value:
            continue
        out.extend(part for part in str(value).split(",") if part.strip())
    return out


class GridPaginator(Paginator):
    """A paginator that counts without the display annotations.

    Django's `Paginator` calls `.count()` on the queryset it is given.
    `.count()` drops `select_related`, but an `annotate(F("enrichment__x"))`
    survives into the count as a subquery -- and that join turns a parallel
    index-only scan into a sequential scan of a 1.5 GB table.

    MEASURED against production on 2026-09-15, 165,459 articles:

        count as the grid built it      3,703 ms cold / 359 ms warm
        count without the enrichment    ~200-360 ms
        count with no joins at all        192 ms  (index-only scan)
        the 50-row page itself             99 ms

    So the count cost up to 37x the query it was counting, on every page
    load, and held one of eight gunicorn threads while it ran.

    The annotations exist to RENDER rows, not to select them: article to
    enrichment is one-to-one, so joining it cannot change how many rows
    there are. Filters that genuinely narrow through `enrichment__` are
    left alone -- they are part of the question and must stay in the count.
    """

    def __init__(self, object_list, per_page, *, count_queryset=None, **kwargs):
        super().__init__(object_list, per_page, **kwargs)
        self._count_queryset = count_queryset

    @cached_property
    def count(self):
        qs = self._count_queryset
        return super().count if qs is None else qs.count()


def _filtered_articles(params, user, annotated=True):
    """Apply the grid filters from the query string to the corpus.

    Narrowed to the datasets `user` may read before any filter runs, so a
    reader cannot reach another dataset's stories by leaving `?dataset=`
    off or by naming one they were not granted.

    Scope, the central-FIPS claim and the geographic skip reason live on
    article_enrichment; they join through the reverse one-to-one, and are
    annotated onto the row so the grid can show them without a query per
    article.
    """
    qs = Article.objects.select_related("candidate_link__source")
    if annotated:
        qs = qs.annotate(
            enr_scope=F("enrichment__scope"),
            enr_point_place=F("enrichment__point_place"),
            enr_point_geoid=F("enrichment__point_geoid"),
            enr_point_level=F("enrichment__point_geoid_level"),
        )
    # THE GRID SHOWS NO BODY TEXT. `text` and `raw` hold the same
    # article (2,044 bytes apiece on average; the crawler keeps `text` for
    # compatibility) and `text_excerpt` another 466, so every page dragged
    # roughly 200 KB of prose nobody rendered. Row width in the query plan
    # falls from 2,227 bytes to 242. Deferred rather than whitelisted with
    # only(), so adding a column to the template cannot silently start
    # issuing one query per row.
    qs = qs.defer("text", "raw", "text_excerpt")

    qs = narrow(qs, user, READ)

    if slug := params.get("dataset"):
        # The canonical membership path (the crawler's own enrichment
        # queries): article → candidate_link.source_id → dataset_sources.
        member_sources = DatasetSource.objects.filter(dataset__slug=slug).values(
            "source_id"
        )
        qs = qs.filter(candidate_link__source_id__in=member_sources)
    if status := params.get("status"):
        qs = qs.filter(status=status)
    if wire := params.get("wire"):
        qs = qs.filter(wire_check_status=wire)
    # Chosen from the facet tree: state, then county, then the newsrooms
    # themselves, the same ladder the visual builder offers. Ids rather
    # than names, because the tree already knows which record it drew.
    if sources := _many(params, "source"):
        qs = qs.filter(candidate_link__source_id__in=sources)
    # The search box the tree replaced. Kept because saved export
    # definitions hold it, and a definition that silently stopped
    # narrowing would export more than it was asked for.
    if publisher := params.get("publisher"):
        # Text search over host and canonical name; hundreds of sources
        # make a dropdown unwieldy and a search box is how March worked.
        # Publishers are searched by name: a hostname is not an
        # identifier and must not be matched on (it changes, and
        # the same one can front two records).
        qs = qs.filter(candidate_link__source__canonical_name__icontains=publisher)
    if label := params.get("label"):
        qs = qs.filter(primary_label=label)
    # A timestamp range, not a date cast, so the index on publish_date
    # serves it (visuals.corpus.day_range).
    from visuals.corpus import day_range

    start, end = day_range(params.get("from"), params.get("to"))
    if start:
        qs = qs.filter(publish_date__gte=start)
    if end:
        qs = qs.filter(publish_date__lt=end)
    # The bar's window (explorer/scope.py), when the page passes it: the
    # publish date, or when the story was captured where it has none. A
    # saved export definition carries `from`/`to` instead and is read as
    # it was written.
    if params.get("days"):
        from review.queue import _within_the_window

        qs = _within_the_window(qs, params)
    if conf_min := params.get("conf_min"):
        qs = qs.filter(primary_label_confidence__gte=conf_min)
    if conf_max := params.get("conf_max"):
        qs = qs.filter(primary_label_confidence__lte=conf_max)
    if q := params.get("q"):
        qs = qs.filter(title__icontains=q)
    if scope := params.get("scope"):
        qs = qs.filter(enrichment__scope=scope)
    if geo_skip := params.get("geo_skip"):
        qs = qs.filter(enrichment__geo_skip_reason=geo_skip)
    # The central-geography claim, present or absent. "no" includes both
    # an enrichment record without a claim and no enrichment record at
    # all — from the grid's seat those read the same.
    if (fips := params.get("fips")) == "yes":
        qs = qs.filter(enrichment__point_geoid__isnull=False)
    elif fips == "no":
        qs = qs.filter(enrichment__point_geoid__isnull=True)

    return qs.order_by(*_ordering(*_sort_state(params)))


def publisher_facet(params, user, chosen):
    """The publisher facet, as the ladder the data already sits on.

    State, then county, then the newsrooms themselves -- the same tree the
    visual builder offers, from the same builder and the same cache, so a
    reader meets one way of choosing a newsroom rather than two.

    Scoped to the datasets `user` may read, and narrowed further when the
    grid is already filtered to one: offering every publisher in Vermont
    beside a grid showing only Missouri is offering a choice that returns
    nothing.
    """
    from visuals.views import newsroom_tree_for

    scopes = scopes_for(user, READ)
    wanted = None if scopes is ALL_SCOPES else sorted(scopes)
    if slug := params.get("dataset"):
        wanted = [slug] if wanted is None or slug in wanted else wanted

    tree = newsroom_tree_for(wanted or [])
    picked = {str(value) for value in chosen}

    states = []
    for state in sorted(tree):
        counties = []
        for county in sorted(tree[state]):
            rooms = [
                {"id": r["id"], "name": r["name"], "on": str(r["id"]) in picked}
                for r in tree[state][county]
            ]
            counties.append({"name": county, "rooms": rooms})
        states.append({"label": state, "counties": counties})
    return states


@requires(READ)
def articles(request):
    from explorer import scope

    # The page's own filters, with the bar's dataset and dates over them.
    scoped = scope.params(request)
    vocab = _filter_vocab(request.user)
    params = request.GET.copy()
    params.pop("page", None)
    sort_params = params.copy()
    sort_params.pop("sort", None)
    sort_params.pop("dir", None)
    sort, direction = _sort_state(request.GET)
    context = {
        "crawler_connected": vocab is not None,
        "vocab": vocab,
        "params": params,
        "sort_params": sort_params,
        "sort": sort,
        "dir": direction,
        "headers": sort_headers(sort, direction),
    }
    if vocab is not None:
        chosen = _many(request.GET, "source")
        context["publisher_states"] = publisher_facet(scoped, request.user, chosen)
        # Named on the summary, so a folded facet still says it is narrowing
        # the grid. A filter you cannot see is one you forget you set.
        context["chosen_publishers"] = len(chosen)
        try:
            page_number = int(request.GET.get("page", "1"))
        except ValueError:
            page_number = 1
        paginator = GridPaginator(
            _filtered_articles(scoped, request.user),
            PAGE_SIZE,
            # Same filters, no display annotations. Building the queryset
            # twice costs nothing -- neither touches the database until
            # it is evaluated.
            count_queryset=_filtered_articles(scoped, request.user, annotated=False),
        )
        context["page"] = paginator.get_page(page_number)

    # htmx swaps just the results region; a plain GET renders the page.
    template = (
        "explorer/_articles_results.html"
        if request.headers.get("HX-Request")
        else "explorer/articles.html"
    )
    return render(request, template, context)


# The enrichment record's category dimensions, in the order the detail
# view walks them. The pipeline's vocabulary, not ours.
DIMENSIONS = ("scope", "subject", "topic", "format", "timeframe", "user_need")


def _rows(queryset):
    """Materialize a related-entity queryset, tolerating an absent table.

    The entity tables arrived with the enrichment backfield; a crawler
    database that predates it (or a test fixture that does not create
    them) yields an empty section rather than a 500.
    """
    try:
        return list(queryset)
    except DatabaseError as exc:
        absent_or_raise(exc, "explorer.views.rows_or_empty")
        return []


def geography_rows(article_id, enrichment):
    """The story's geography of record, as one table.

    article_geoids is the source: it holds the complete set and the
    is_primary flag that separates the central claim from a mention.
    Names come from the Census gazetteer, so a code never appears without
    the place it stands for. article_places is extraction detail and
    rides along on the row it matches rather than forming a second table.
    """
    geoid_rows = _rows(
        ArticleGeoid.objects.filter(article_id=article_id).order_by("geoid")
    )
    places = _rows(ArticlePlace.objects.filter(article_id=article_id))

    detail_by_geoid = {}
    for place in places:
        if place.geoid:
            detail_by_geoid.setdefault(place.geoid, place)

    claim = enrichment.point_geoid if enrichment else None
    entries = {
        row.geoid: {
            "geoid": row.geoid,
            "level": row.geoid_level,
            "is_primary": bool(row.is_primary),
            "source": row.source,
        }
        for row in geoid_rows
    }

    # Older records predate article_geoids. Rebuild the same shape from
    # the claim and the mention list rather than showing nothing.
    if not entries and enrichment:
        if claim:
            entries[claim] = {
                "geoid": claim,
                "level": enrichment.point_geoid_level,
                "is_primary": True,
                "source": enrichment.point_method,
            }
        for geoid in enrichment.mentioned_geoids():
            entries.setdefault(
                geoid,
                {
                    "geoid": geoid,
                    "level": level_for_geoid(geoid),
                    "is_primary": False,
                    "source": "mention",
                },
            )

    # Still nothing, but extraction did code some places: use those
    # rather than showing an empty table. article_geoids stays
    # authoritative wherever it has rows, so this never adds noise to a
    # record the pipeline curated.
    if not entries:
        for place in places:
            if place.geoid:
                entries.setdefault(
                    place.geoid,
                    {
                        "geoid": place.geoid,
                        "level": place.geoid_level or level_for_geoid(place.geoid),
                        "is_primary": False,
                        "source": "place_extraction",
                    },
                )

    rows = []
    for entry in entries.values():
        # A tract or block has no gazetteer name; for the claim the
        # model's own point_place is the real answer.
        fallback = (
            enrichment.point_place if enrichment and entry["is_primary"] else None
        )
        name, kind = name_for_geoid(entry["geoid"], fallback=fallback)
        rows.append(
            {
                **entry,
                "name": name,
                "name_kind": kind,
                "detail": detail_by_geoid.get(entry["geoid"]),
            }
        )

    # The claim leads; mentions follow alphabetically.
    rows.sort(key=lambda row: (not row["is_primary"], row["name"] or "", row["geoid"]))

    # Places extraction found but could not code have no row to ride on.
    # They are named in a trailing note, not a second table.
    uncoded = sorted(
        {
            str(place)
            for place in places
            if not place.geoid and (place.full_name or place.mention_text)
        }
    )
    return rows, uncoded


@requires(READ)
def article_detail(request, article_id):
    """The side-by-side view (SCOPE.md §2.2): stored text next to the whole
    enrichment record — every category with its confidence and rationale,
    the central-geography claim with its basis and ZIP, the mention FIPS,
    the extracted people, organizations and places, and cost.

    This is the screen an operator uses to judge whether enrichment is
    right, so the claim and the mentions are shown as what they are: two
    separate assertions. `article_enrichment.geoids` lists mentions only —
    the central claim is never repeated there — and `article_geoids` holds
    the superset with an is_primary flag.
    """
    try:
        # Narrowed before the id filter, so a story in a dataset this
        # reader does not hold is not found rather than forbidden: a 403
        # would confirm the article exists, which is itself a disclosure.
        article = (
            narrow(
                Article.objects.select_related("candidate_link__source"),
                request.user,
                READ,
            )
            .filter(id=article_id)
            .first()
        )
    except DatabaseError as exc:
        # No crawler connection: nothing at this URL, honestly. A query
        # this repository got wrong is a different thing and is raised.
        absent_or_raise(exc, "explorer.views.article_detail")
        raise Http404("Crawler database not connected") from exc
    if article is None:
        raise Http404("No such article")

    try:
        enrichment = ArticleEnrichment.objects.filter(article_id=article_id).first()
    except DatabaseError as exc:
        absent_or_raise(exc, "explorer.views.article_detail enrichment")
        enrichment = None

    # `?bare=1` is the same page with the console taken off, for a dialog
    # to hold (templates/datasets/_bare.html). The extraction queue opens
    # a story this way to read its text without losing the decisions
    # marked on the page behind it.
    bare = bool(request.GET.get("bare"))

    dimensions = (
        [
            (
                name,
                getattr(enrichment, name),
                getattr(enrichment, f"{name}_confidence"),
                (
                    (enrichment.rationales or {}).get(name)
                    if isinstance(enrichment.rationales, dict)
                    else None
                ),
            )
            for name in DIMENSIONS
        ]
        if enrichment
        else []
    )

    # Rationales the pipeline recorded under keys that are not dimension
    # names still belong on screen; the dimension table has already shown
    # the rest.
    extra_rationales = (
        {
            key: value
            for key, value in enrichment.rationales.items()
            if key not in DIMENSIONS
        }
        if enrichment and isinstance(enrichment.rationales, dict)
        else {}
    )

    geography, uncoded = geography_rows(article_id, enrichment)

    return render(
        request,
        "explorer/article_detail.html",
        {
            "bare": bare,
            "article": article,
            "enrichment": enrichment,
            "dimensions": dimensions,
            "extra_rationales": extra_rationales,
            "geography": geography,
            "uncoded_places": uncoded,
            "people": _rows(
                ArticlePerson.objects.filter(article_id=article_id).order_by(
                    "-mention_count", "name"
                )
            ),
            "organizations": _rows(
                ArticleOrganization.objects.filter(article_id=article_id).order_by(
                    "-mention_count", "name"
                )
            ),
            # The cleaned body only. The capture is not shown; a compare view is
            # the place for it, if one is ever built.
            "stored_text": article.text or article.text_excerpt,
        },
    )


def _enrichment_vocab(user=None):
    """Distinct enrichment filter values, or None offline."""

    def fetch():
        def distinct(field):
            return sorted(
                ArticleEnrichment.objects.filter(**{f"{field}__isnull": False})
                .values_list(field, flat=True)
                .distinct()
            )

        return {
            "scopes": distinct("scope"),
            "skip_reasons": distinct("skip_reason"),
            "geo_skip_reasons": distinct("geo_skip_reason"),
            "geoid_levels": distinct("point_geoid_level"),
        }

    try:
        vocab = cache.get_or_set(
            _ENRICHMENT_VOCAB_CACHE_KEY, fetch, _VOCAB_CACHE_SECONDS
        )
    except DatabaseError as exc:
        absent_or_raise(exc, "explorer.views.enrichment_vocab")
        return None

    # Cached corpus-wide; only the dataset list differs per reader.
    # No dataset list here: the dataset is chosen in the bar every page
    # shares (explorer/scope.py), from the datasets this person may read.
    return vocab


def _filtered_enrichment(params, user):
    """The enrichment grid's filters (SCOPE.md §2.2): dataset, geography
    (scope, FIPS, skip reason), confidence band.

    Narrowed to the datasets `user` may read first: an enrichment record
    belongs to a dataset through the article it enriches.
    """
    qs = ArticleEnrichment.objects.select_related("article__candidate_link__source")
    # The grid shows the article's title and link. Its body came along with
    # the join -- `text`, `raw` and `text_excerpt`, about 200 KB a page that
    # nothing rendered. Deferred as the article grid's are (`articles`).
    qs = qs.defer("article__text", "article__raw", "article__text_excerpt")
    qs = narrow(qs, user, READ, source_path="article__candidate_link__source_id")

    if slug := params.get("dataset"):
        member_sources = DatasetSource.objects.filter(dataset__slug=slug).values(
            "source_id"
        )
        qs = qs.filter(article__candidate_link__source_id__in=member_sources)
    # The bar's window (explorer/scope.py), on the enriched story's publish
    # date or its capture date where it has none. This page had no dates.
    if params.get("days"):
        from review.queue import _within_the_window

        dated = _within_the_window(Article.objects.all(), params)
        qs = qs.filter(article_id__in=dated.values("id"))
    if scope := params.get("scope"):
        qs = qs.filter(scope=scope)
    if fips := params.get("fips"):
        # Prefix match: a state FIPS finds every place within it.
        qs = qs.filter(point_geoid__startswith=fips)
    if level := params.get("level"):
        qs = qs.filter(point_geoid_level=level)
    if skip := params.get("skip"):
        qs = qs.filter(skip_reason=skip)
    if geo_skip := params.get("geo_skip"):
        qs = qs.filter(geo_skip_reason=geo_skip)
    if params.get("no_point"):
        qs = qs.filter(point_geoid__isnull=True)
    if conf_min := params.get("conf_min"):
        qs = qs.filter(scope_confidence__gte=conf_min)
    if conf_max := params.get("conf_max"):
        qs = qs.filter(scope_confidence__lte=conf_max)

    return qs.order_by(F("enriched_at").desc(nulls_last=True))


@requires(READ)
def enrichment(request):
    from explorer import scope as selection

    scoped = selection.params(request)
    vocab = _enrichment_vocab(request.user)
    params = request.GET.copy()
    params.pop("page", None)
    context = {
        "crawler_connected": vocab is not None,
        "vocab": vocab,
        "params": params,
    }
    if vocab is not None:
        try:
            page_number = int(request.GET.get("page", "1"))
        except ValueError:
            page_number = 1
        paginator = Paginator(_filtered_enrichment(scoped, request.user), PAGE_SIZE)
        context["page"] = paginator.get_page(page_number)

    template = (
        "explorer/_enrichment_results.html"
        if request.headers.get("HX-Request")
        else "explorer/enrichment.html"
    )
    return render(request, template, context)


@requires(COST_PRIVILEGE)
def costs(request):
    """The cost dashboard (SCOPE.md §2.6): recorded vs billed by day,
    recorded by dataset and model, the cache discount as the headline."""
    from django.conf import settings as django_settings

    recorded = recorded_costs()
    billed = billed_costs()
    # A failure comes back carrying its reason rather than as None, so the
    # page can say why the billed side is missing instead of quietly
    # showing the recorded side under a heading that promises both.
    billed_error = ""
    if billed and "unavailable" in billed:
        billed_error, billed = billed["unavailable"], None

    # What Google charged, in two buckets kept apart on the page: the jobs
    # that name a dataset, and the infrastructure that belongs to none of
    # them. A load balancer split four ways produces four figures that are
    # each wrong and together look like an answer.
    gcp = gcp_costs()
    gcp_error, gcp_waiting = "", False
    if gcp and "unavailable" in gcp:
        gcp_error, gcp_waiting, gcp = (
            gcp["unavailable"],
            bool(gcp.get("waiting")),
            None,
        )

    # Item 1 put spend on `write`, so an editor sees the cost of the
    # datasets they write. Two different shapes of answer:
    #
    # The recorded side is per dataset and narrows cleanly -- drop the
    # rows for datasets this person does not hold, and restate the totals
    # from what is left rather than leaving a corpus-wide figure above a
    # partial table.
    #
    # The billed side does not decompose *yet*. It is OpenRouter's own
    # record by day and model, and a trace does not currently say which
    # dataset it served -- so there is no honest way to show a share of
    # it, and it is shown only to an application admin, for whom "the
    # whole corpus" is the right answer anyway.
    #
    # This is a gap rather than a law: the crawler can send a label with
    # each call, and openrouter_traces would then group by dataset like
    # the recorded side. See ROADMAP item 4.
    scopes = scopes_for(request.user, COST_PRIVILEGE)
    if scopes is not ALL_SCOPES and recorded:
        kept = [row for row in recorded["by_dataset"] if row["slug"] in scopes]
        recorded = dict(recorded)
        recorded["by_dataset"] = kept
        recorded["totals"] = {
            "total": sum(row["cost"] or 0 for row in kept),
            "articles": sum(row["articles"] or 0 for row in kept),
        }
    if not is_application_admin(request.user, APP):
        billed, billed_error = None, ""
        gcp, gcp_error, gcp_waiting = None, "", False

    # Join the two sides by day for the comparison table.
    by_day = {}
    if recorded:
        for row in recorded["by_day"]:
            by_day[row["day"]] = {
                "day": row["day"],
                "recorded": row["cost"],
                "articles": row["articles"],
            }
    if billed:
        for row in billed["by_day"]:
            entry = by_day.setdefault(row["day"], {"day": row["day"]})
            entry["billed"] = row["billed"]
            entry["cache_discount"] = row["cache_discount"]
    days = sorted(by_day.values(), key=lambda r: str(r["day"]), reverse=True)

    return render(
        request,
        "explorer/costs.html",
        {
            "recorded": recorded,
            "billed": billed,
            "billed_error": billed_error,
            "gcp": gcp,
            "gcp_error": gcp_error,
            "gcp_waiting": gcp_waiting,
            "gcp_projects": django_settings.GCP_COST_PROJECTS,
            "days": days,
        },
    )


@requires(READ)
def sources(request):
    """The publisher records in the datasets this person may read.

    The dataset admin is where sources are managed, and that is an
    administration surface. This is the other half: somebody with a viewer
    grant can find a record and say what they know is wrong with it, which
    is the only action open to them here.
    """
    from explorer.models import DatasetSource, Source
    from explorer.scoping import datasets_for, narrow

    query = (request.GET.get("q") or "").strip()
    qs = narrow(Source.objects.all(), request.user, READ, source_path="id")
    if query:
        qs = qs.filter(canonical_name__icontains=query)

    # One directory at a time. The list is capped at two hundred records
    # and the corpus holds 1,149 across four states, so a name somebody
    # half remembers was findable only by typing enough of it -- and
    # "every publisher in Vermont" could not be asked for at all.
    #
    # Offered from the datasets this person may read, so the picker cannot
    # name one the guard would then refuse them for choosing -- `requires`
    # already refuses a dataset in the query string that the reader has no
    # grant on, which is why this only has to check that the slug exists.
    choices = datasets_for(request.user, READ)
    from explorer import scope

    # The bar's dataset (explorer/scope.py). Sources have no date.
    dataset = scope.current(request).dataset
    if dataset and choices.filter(slug=dataset).exists():
        qs = qs.filter(
            id__in=DatasetSource.objects.filter(dataset__slug=dataset).values_list(
                "source_id", flat=True
            )
        )
    else:
        dataset = ""
    shown = qs.order_by("canonical_name", "host")[:200]
    return render(
        request,
        "explorer/sources.html",
        {
            "scope_dates_apply": False,
            "sources": shown,
            "q": query,
            "dataset": dataset,
            "datasets": choices,
            # What the cap is hiding, so a reader knows the list is a
            # window rather than the answer.
            "total": qs.count(),
        },
    )


#: The privilege the processing view asks for. Item 19 put production
#: state on the same footing as cost: a management fact, not an
#: administrative one, so an editor sees it for the datasets they write.
#: Written as its own name so the reason survives a later edit.
PROCESSING_PRIVILEGE = COST_PRIVILEGE


@requires(PROCESSING_PRIVILEGE)
def blocked(request):
    """What is standing between a discovered URL and a finished article.

    A report, not a queue: nothing here is a judgement to accept or
    reject, so it carries no verbs. The queues answer "was this call
    right"; this answers "why has nothing happened".
    """
    from explorer import blocked as blockages
    from explorer.models import BlockedInventory

    # Read, never counted. The twenty-one questions behind this report
    # cost about 97 seconds against production -- a batch job, not a
    # page, and Cloud Run cuts a request at 300 -- so
    # `refresh_blocked_inventory` counts them on a schedule and this
    # renders the newest row.
    snapshot = BlockedInventory.objects.order_by("-computed_at").first()
    rows = snapshot.rows if snapshot else None

    # The bar's dataset and dates (explorer/scope.py). The snapshot holds
    # every count by dataset and day, so narrowing is adding up cells,
    # not counting again.
    from explorer import scope
    from explorer.models import Dataset

    selected = scope.current(request)
    dataset_id = None
    if selected.dataset:
        dataset_id = (
            Dataset.objects.filter(slug=selected.dataset)
            .values_list("id", flat=True)
            .first()
        )
    start, end = selected.bounds()
    rows, narrowable = blockages.for_selection(
        rows,
        dataset=dataset_id,
        since=start.date().isoformat() if start else None,
        until=end.date().isoformat() if end else None,
    )
    groups = blockages.grouped(rows) if rows is not None else []
    return render(
        request,
        "explorer/blocked.html",
        {
            # A page with no snapshot yet is not a page with nothing
            # blocked, and must not read as one.
            "have_snapshot": snapshot is not None,
            "computed_at": snapshot.computed_at if snapshot else None,
            "took_ms": snapshot.took_ms if snapshot else 0,
            "groups": groups or [],
            "blocked_total": blockages.blocked_total(rows) if rows else None,
            # False for a snapshot counted before it carried datasets and
            # days: the page then shows everything, and says so.
            "narrowable": narrowable,
        },
    )


@requires(PROCESSING_PRIVILEGE)
def owed(request):
    """Work a person asked for that no stage will serve, and closing it.

    Live, unlike the report above it: the rows are few (an open rework row
    on a source the work queue will not serve), and a person acting on one
    needs the row as it is now. See explorer/owed.py.
    """
    from django.contrib import messages
    from django.http import Http404

    from explorer import owed as owed_work

    if request.method == "POST":
        row = owed_work.reachable(
            request.user, PROCESSING_PRIVILEGE, request.POST.get("row", "")
        )
        if row is None:
            raise Http404("No such open row")
        try:
            owed_work.close(request.user, row, request.POST.get("reason"))
            messages.success(request, f"Closed rework row {row.id}.")
        except owed_work.Refused as refused:
            messages.error(request, str(refused))
        return redirect("explorer:owed")
    return render(
        request,
        "explorer/owed.html",
        {"rows": owed_work.owed(request.user, PROCESSING_PRIVILEGE)},
    )


@requires(PROCESSING_PRIVILEGE)
def processing(request):
    """Live view of what the pipeline is doing (ROADMAP item 19).

    Scoped to the datasets the caller may write, and offering a filter
    when they hold more than one -- a picker listing a single dataset is
    a control that cannot change anything.

    Refreshes itself every 15 seconds by re-requesting only the stream
    partial, so a poll costs the panel queries and not the page.
    """
    from explorer import processing as pipeline
    from explorer.scoping import datasets_for

    available = list(datasets_for(request.user, PROCESSING_PRIVILEGE))
    # A dataset the caller cannot see never reaches here: @requires refuses
    # the request outright rather than emptying it, so that a reader who
    # picks one is told, instead of being shown a page that looks like the
    # dataset has nothing in it. Not re-checked here -- two guards that can
    # disagree are worse than one.
    from explorer import scope

    # The bar's dataset and dates (explorer/scope.py). The dates narrow the
    # backlog, which is a count of the corpus; the panels under it are the
    # live last six hours whatever the bar says, and the page says so.
    selected_scope = scope.current(request)
    chosen = selected_scope.dataset
    since, until = selected_scope.bounds()

    selected = [d for d in available if d.slug == chosen] if chosen else available
    dataset_ids = [d.id for d in selected]

    context = {
        "datasets": available,
        "dataset": chosen,
        "backlog_dates": selected_scope.describe(),
        # One dataset is not a choice. The filter appears only where it
        # has something to filter between.
        "show_filter": len(available) > 1,
        "window_hours": int(pipeline.WINDOW.total_seconds() // 3600),
    }

    try:
        context.update(
            {
                "summary": pipeline.summarise(dataset_ids),
                "jobs": pipeline.jobs_for(dataset_ids),
                "domains": pipeline.by_domain(dataset_ids),
                "milestones": pipeline.extraction_milestones(dataset_ids),
                "errors": pipeline.recent_errors(dataset_ids),
                "stages": pipeline.stage_counts(dataset_ids, since, until),
                # What the review queues asked for and what has been
                # carried. Every other panel reads the pipeline's own
                # tables, which cannot tell a rewound record from the
                # backlog it sits in.
                "rework": pipeline.rework(dataset_ids),
                "crawler_absent": False,
            }
        )
    except DatabaseError as exc:
        absent_or_raise(exc, "explorer.views.processing")
        context["crawler_absent"] = True

    template = (
        "explorer/_processing_stream.html"
        if request.headers.get("HX-Request")
        else "explorer/processing.html"
    )
    return render(request, template, context)
