"""The outlet registry: importing it, and drawing it on a story map.

A story map of newsrooms answers a different question from a story map of
stories. Its dots are outlets, coloured by what each one is -- collected,
not collected, print, replica, social -- and its counties are shaded by how
many outlets are located there. Same shape of payload as `run_story_map`
({points, areas, meta}), so the same renderer draws it; `meta.unit` tells
the renderer what its numbers count.
"""

from __future__ import annotations

import calendar
import csv
import datetime as dt
import io
import re
from pathlib import Path

from django.db import transaction
from django.utils import timezone

#: The points' colours, in the order the legend lists them.
CATEGORIES = ("collected", "not collected", "print", "replica", "social")

#: Where the crawler's builder publishes each rebuild of the registry. A
#: bucket, not the repo: a rebuild is data, and waiting on a pull request to
#: show a newly tagged link or a renamed source is the round trip this
#: replaces. A reviewer's word is an outlet event here, laid over every import.
DEFAULT_URL = "gs://mizzou-news-maps-data/registry/mo_outlet_registry.csv"


def _float(value):
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def _int(value):
    try:
        return int(float(value)) if value not in (None, "") else 0
    except ValueError:
        return 0


def read_registry(where=DEFAULT_URL):
    """The registry's rows, from a bucket, a URL or a local path."""
    if str(where).startswith("gs://"):
        from google.cloud import storage

        bucket, _, blob = str(where)[5:].partition("/")
        data = storage.Client().bucket(bucket).blob(blob).download_as_bytes()
        text = data.decode("utf-8-sig")
    elif str(where).startswith(("http://", "https://")):
        import urllib.request

        with urllib.request.urlopen(str(where), timeout=60) as resp:
            text = resp.read().decode("utf-8")
    else:
        text = Path(where).read_text(encoding="utf-8")
    return list(csv.DictReader(io.StringIO(text)))


def import_registry(where=DEFAULT_URL):
    """Replace the table with the registry. Returns counts.

    For an outlet we crawl the file is what `sources` says, so its row is
    written as the file has it, and one the file no longer holds is removed.

    An outlet we do not crawl has no other table: this one is its record, and
    a reviewer corrects it here (an outlet event). The file adds one the table
    does not hold, and after that neither rewrites nor removes it. Until
    2026-12 it did both, and the corrections had to live in a file on one
    laptop to survive.
    """
    from visuals.models import Outlet

    rows = read_registry(where)
    if not rows or "outlet_id" not in rows[0]:
        raise ValueError(f"{where} is not an outlet registry")
    seen = set()
    created = updated = kept = 0
    with transaction.atomic():
        # Three queries for the table -- which ids exist, one insert, one
        # update -- rather than an update_or_create per outlet. Fine at
        # 300 rows; another state's registry is thousands.
        existing = Outlet.objects.in_bulk([r["outlet_id"].strip() for r in rows])
        stamp = timezone.now()
        fresh, changed = [], []
        for r in rows:
            oid = r["outlet_id"].strip()
            if not oid or oid in seen:
                raise ValueError(f"missing or repeated outlet_id: {oid!r}")
            seen.add(oid)
            outlet = existing.get(oid)
            if outlet and not outlet.source_id and not r.get("source_id"):
                kept += 1
                continue
            fields = {
                "source_id": r.get("source_id", ""),
                "name": r.get("outlet", ""),
                "state": (r.get("state") or "MO")[:2],
                "city": r.get("city", ""),
                "county": r.get("county", ""),
                "county_fips": r.get("county_fips", ""),
                "address": r.get("address", ""),
                "lat": _float(r.get("lat")),
                "lon": _float(r.get("lon")),
                "location_basis": r.get("location_basis", ""),
                "host": r.get("host", ""),
                "owner": r.get("owner", ""),
                "status": r.get("status", ""),
                "status_basis": r.get("status_basis", ""),
                "merged_into": r.get("merged_into", ""),
                "aka": r.get("aka", ""),
                "on_map": r.get("map") == "yes",
                "category": r.get("map_category", ""),
                "march_articles": _int(r.get("march_articles")),
                "row": r,
                "imported_at": stamp,
            }
            if outlet is None:
                fresh.append(Outlet(outlet_id=oid, **fields))
            else:
                for field, value in fields.items():
                    setattr(outlet, field, value)
                changed.append(outlet)
        Outlet.objects.bulk_create(fresh, batch_size=500)
        if changed:
            Outlet.objects.bulk_update(changed, list(fields), batch_size=500)
        created, updated = len(fresh), len(changed)
        gone = Outlet.objects.exclude(outlet_id__in=seen)
        kept += gone.filter(source_id="").count()
        removed, _ = gone.exclude(source_id="").delete()
        # The file says what the crawler knew when it was built; an event
        # recorded here since says what happened after. Laid on top, or
        # every import would undo the sales entered between rebuilds.
        from visuals.outlet_events import apply_current

        current = apply_current()
    return {
        "rows": len(rows),
        "created": created,
        "updated": updated,
        "removed": removed,
        "kept": kept,
        "events_applied": current,
    }


#: The registry file's column for each of the table's own.
_COLUMNS = {
    "outlet_id": "outlet_id",
    "source_id": "source_id",
    "outlet": "name",
    "state": "state",
    "city": "city",
    "county": "county",
    "county_fips": "county_fips",
    "address": "address",
    "lat": "lat",
    "lon": "lon",
    "location_basis": "location_basis",
    "host": "host",
    "owner": "owner",
    "status": "status",
    "status_basis": "status_basis",
    "merged_into": "merged_into",
    "aka": "aka",
    "march_articles": "march_articles",
    "map_category": "category",
}


def registry_rows():
    """(columns, rows): the registry as it stands here, in the file's columns.

    Each row is the one last imported with the table's values over it, so a
    recorded sale, status or correction is in it. The published file is what
    the builder computed, and has none of them.
    """
    from visuals.models import Outlet

    columns, rows = dict.fromkeys([*_COLUMNS, "map"]), []
    for o in Outlet.objects.order_by("state", "county", "name", "outlet_id"):
        row = dict(o.row or {})
        for column, field in _COLUMNS.items():
            value = getattr(o, field)
            row[column] = "" if value is None else value
        row["map"] = "yes" if o.on_map else "no"
        columns.update(dict.fromkeys(row))
        rows.append(row)
    return list(columns), rows


def built_rows():
    """(columns, rows): each outlet's row as it was last imported, with no
    event over it, and an outlet added here as it was added.

    What the crawler's builder reads for ids. It matches an outlet by the name
    and town it computes itself, so a name a reviewer corrected here would not
    find its row; and a status an event set, carried into a build, would
    outlive the event's retraction. An outlet added here, which no build holds,
    is in it, so a directory that lists it later is matched to it rather than
    given a second id.
    """
    from visuals.models import Outlet

    columns, rows = dict.fromkeys(["outlet_id", "source_id", "outlet", "city"]), []
    for o in Outlet.objects.order_by("state", "county", "name", "outlet_id"):
        row = {**(o.row or {}), "outlet_id": o.outlet_id}
        row.setdefault("source_id", o.source_id)
        columns.update(dict.fromkeys(row))
        rows.append(row)
    return list(columns), rows


# --- the registry on a date ----------------------------------------------------
#
# The registry says what each outlet is now. A map dated March 2026 has to
# draw what was there in March: the Barry County Advertiser, collected that
# month and closed in June, belongs on it; StoneCounty.news, launched in
# August, does not. The outlet events are that history, so a dated map is the
# registry with the events replayed to the date.
#
# The events are sparse, and are meant to fill in as dates are found. So the
# rule leans towards drawing an outlet: a closure or a merger counts only
# once its date has certainly passed ("June 2026" counts from June 30), and a
# launch counts from the earliest day it could have happened. An outlet whose
# dates allow that it was operating is drawn.

#: Events that end an outlet, and events that start (or restart) one.
ENDS = ("closed", "merged")
STARTS = ("launched", "relaunched")


def as_of_period(value):
    """(first day, last day, label) for "2026-03" or "2026-03-15", else None.

    A day stands for its month: whether an outlet was collected is counted
    over the month's articles, and a map is dated by the month it shows.
    Raises ValueError for anything that is neither.
    """
    text = str(value or "").strip()
    if not text:
        return None
    m = re.fullmatch(r"(\d{4})-(\d{2})(?:-(\d{2}))?", text)
    if not m:
        raise ValueError(
            f"As of is a month or a day: 2026-03 or 2026-03-15, not {text!r}."
        )
    year, month = int(m.group(1)), int(m.group(2))
    if not 1 <= month <= 12:
        raise ValueError(f"No month {month} in {text!r}.")
    if m.group(3):
        dt.date(year, month, int(m.group(3)))  # a real day, or ValueError
    first = dt.date(year, month, 1)
    last = dt.date(year, month, calendar.monthrange(year, month)[1])
    return first, last, first.strftime("%B %Y")


def _span(event):
    """(earliest, latest) day an event can have happened on."""
    day = event.effective_date
    precision = event.date_precision or "day"
    if precision == "month":
        return day.replace(day=1), day.replace(
            day=calendar.monthrange(day.year, day.month)[1]
        )
    if precision == "year":
        return day.replace(month=1, day=1), day.replace(month=12, day=31)
    if precision == "by":
        return dt.date.min, day
    return day, day


def operating(events, on):
    """Whether an outlet may have been operating on a day, from its events.

    `events` are its dated, unretracted closures, mergers and launches. An
    outlet with a launch among them did not exist before it; one without --
    a relaunch included, which says it existed before -- existed from the
    start of the record.

    A start dated only "by" a day counts from that day. Its earliest possible
    day is the start of the record, which put StoneCounty.news (launched by
    Aug. 5, 2026) on a March map, and sorted the relaunches of the Howell
    County News and the Clinton County Leader before the closures they
    followed, so both read as closed.
    """
    timeline = []
    for e in events:
        earliest, latest = _span(e)
        if e.event in ENDS:
            timeline.append((latest, False))
        elif e.event in STARTS:
            by = (e.date_precision or "day") == "by"
            timeline.append((e.effective_date if by else earliest, True))
    alive = not any(e.event == "launched" for e in events)
    for when, state in sorted(timeline, key=lambda t: t[0]):
        if when > on:
            break
        alive = state
    return alive


def _dated_events():
    """{outlet_id: [closure, merger and launch events with a date]}."""
    from visuals.models import OutletEvent

    retracted = set(
        OutletEvent.objects.filter(retracts__isnull=False).values_list(
            "retracts_id", flat=True
        )
    )
    out = {}
    for e in OutletEvent.objects.filter(
        event__in=ENDS + STARTS, effective_date__isnull=False
    ).exclude(outlet_id=""):
        if e.pk not in retracted:
            out.setdefault(e.outlet_id, []).append(e)
    return out


def _articles_in(source_ids, first, last):
    """{source id: articles published between two days}, from the corpus."""
    from django.db.models import Count

    from explorer.models import Article

    if not source_ids:
        return {}
    from visuals.corpus import day_range

    start, end = day_range(first, last)
    rows = (
        Article.objects.filter(
            candidate_link__source_id__in=list(source_ids),
            publish_date__gte=start,
            publish_date__lt=end,
        )
        .values("candidate_link__source_id")
        .annotate(n=Count("id"))
    )
    return {r["candidate_link__source_id"]: r["n"] for r in rows}


#: A reviewer's word on what an outlet is, which articles do not overrule:
#: The Dixon Pilot's web side had stories, and it is a replica edition.
REVIEWED_KINDS = ("print", "replica", "social")


def _merged_into_itself(event, outlet):
    """A merger recorded on the outlet another paper merged into.

    Monroe-Ralls carries the Ralls County Herald-Enterprise's 2021 merger
    into Monroe-Ralls: the end of the Herald-Enterprise, not of Monroe-Ralls.
    Matched by name, and only on an event recorded under another paper's
    name: a host says nothing here, since a paper merged into another often
    carries the other's host (Lee's Summit Missouri Journal News, merged into
    The Kansas City Star, is on kansascity.com).
    """
    if event.event != "merged" or not outlet.name:
        return False
    if (getattr(event, "outlet_name", "") or "") == outlet.name:
        return False
    into = (getattr(event, "merged_into", "") or "").lower()
    return outlet.name.lower() in into


def outlets_on(first, last):
    """[(outlet, category, articles)] for a map dated to a month."""
    from visuals.models import Outlet

    events = _dated_events()
    # Drawn today, plus what has closed or merged since: the only outlets
    # that were newsrooms then and are off the map now.
    candidates = [
        o for o in Outlet.objects.order_by("name") if o.on_map or o.status in ENDS
    ]
    counts = _articles_in({o.source_id for o in candidates if o.source_id}, first, last)
    drawn = []
    for o in candidates:
        mine = [e for e in events.get(o.outlet_id, []) if not _merged_into_itself(e, o)]
        n = counts.get(o.source_id, 0) if o.source_id else 0
        was_there = operating(mine, first) or operating(mine, last)
        if not o.on_map:
            # Closed or merged since. Back on the map only where something
            # says it was still going: articles published that month, or
            # every dated end known to fall on or after the month's first
            # day. One end after it is not enough: Lee's Summit Missouri
            # Journal News merged in 2023 and carries a closure dated
            # March 1, 2026. An end dated only "by" a day may have come at
            # any time before it -- Farmington Press, merged by Oct. 10,
            # 2026, no March articles -- so it does not bring an outlet back.
            ended = [_span(e)[0] for e in mine if e.event in ENDS]
            if not (n or (ended and min(ended) >= first)):
                continue
        elif not was_there:
            continue
        if o.category in REVIEWED_KINDS:
            category = o.category
        else:
            category = "collected" if n else "not collected"
        drawn.append((o, category, n))
    return drawn


#: What a company's name ends in that a map's key need not repeat.
_COMPANY_TAIL = re.compile(r",?\s+(?:LLC|L\.L\.C|Inc|Co|Corp|Ltd)\.?$", re.IGNORECASE)

#: The key's line for every newsroom outside the largest owners.
OTHER_OWNERS = "All other newsrooms"


def largest_owners(drawn, count=5):
    """{owner: its line in the key} for the owners of the most drawn outlets.

    Ranked by how many of the drawn outlets each owns, then by name, so two
    owners of seven each keep one order from one build to the next. The line
    is the owner's name without its company suffix, and its count: a key that
    reads "CherryRoad Media (21)" needs no second table.
    """
    owned = {}
    for o, _category, _articles in drawn:
        owner = (o.owner or "").strip()
        if owner:
            owned[owner] = owned.get(owner, 0) + 1
    ranked = sorted(owned.items(), key=lambda kv: (-kv[1], kv[0].lower()))[:count]
    return {
        owner: f"{_COMPANY_TAIL.sub('', owner).strip()} ({n})" for owner, n in ranked
    }


def run_outlet_map(config=None):
    """{points, areas, meta} for an outlet map (docs/OUTLET_MAP.md).

    A point per outlet on the map, coloured by `category`. A county is shaded
    by how many of the drawn outlets are located in it -- every kind drawn,
    collected or not, since the question is where newsrooms are -- or, when
    the author asks, by how many we collect from, or not at all.

    The author's options are applied here rather than in the browser: an
    outlet with no coordinates is counted in its county but has no dot, so
    the browser cannot recount the shading from the dots it has.
    """
    from visuals.models import Outlet

    config = config or {}
    wanted = {
        c.strip() for c in str(config.get("categories_drawn") or "").split(",")
    } & set(CATEGORIES)
    shade_by = config.get("shade_by") or ""
    period = as_of_period(config.get("as_of"))
    if period:
        first, last, when = period
        drawn = outlets_on(first, last)
        articles_label = f"articles in {when}"
    else:
        drawn = [
            (o, o.category, o.march_articles)
            for o in Outlet.objects.filter(on_map=True).order_by("name")
        ]
        when, articles_label = "", "articles in March 2026"
    if wanted:
        drawn = [d for d in drawn if d[1] in wanted]
    # Coloured by who owns it, not by what it is: the owners of the most
    # outlets each take a colour, and every other outlet is one small grey
    # dot, so the groups read against the whole state.
    by_owner = (config.get("colour_by") or "") == "owner"
    wanted_owners = _int(config.get("owner_groups")) or 5
    groups = largest_owners(drawn, wanted_owners) if by_owner else {}
    others = sum(1 for o, _c, _a in drawn if (o.owner or "").strip() not in groups)
    other_line = f"{OTHER_OWNERS} ({others})"
    points, by_county, located = [], {}, {}
    for o, category, articles in drawn:
        counted = shade_by == "" or (
            shade_by == "collected" and category == "collected"
        )
        if o.county_fips and counted:
            by_county[o.county_fips] = by_county.get(o.county_fips, 0) + 1
        if o.county_fips:
            located[o.county_fips] = located.get(o.county_fips, 0) + 1
        if o.lat is None or o.lon is None:
            continue
        status = category
        if by_owner:
            category = groups.get((o.owner or "").strip(), other_line)
        points.append(
            {
                "name": o.name,
                "category": category,
                "status": status,
                "place": f"{o.city}, {o.state}" if o.city else o.state,
                "county": o.county,
                "geoid": o.county_fips,
                "lat": o.lat,
                "lon": o.lon,
                "owner": o.owner,
                "website": o.host,
                articles_label: articles,
            }
        )
    from visuals.corpus import county_label

    areas = [
        {"geoid": fips, "county name": county_label(fips), "newsrooms": n}
        for fips, n in sorted(by_county.items(), key=lambda kv: -kv[1])
    ]
    meta = {
        "unit": "outlets we collect from" if shade_by == "collected" else "newsrooms",
        "categories": [
            c
            for c in ([*groups.values(), other_line] if by_owner else CATEGORIES)
            if any(p["category"] == c for p in points)
        ],
        "points": len(points),
        "areas": len(areas),
        "newsrooms": sum(by_county.values()),
    }
    if shade_by == "none":
        # An unshaded map sends no areas, and a county pointed at read
        # "newsrooms located here: 0" everywhere. The count it should say
        # travels here instead, so nothing is shaded by it.
        meta["located"] = located
    if by_owner:
        meta["colour_by"] = "owner"
        meta["minor"] = other_line
    if when:
        meta["as_of"] = when
    return {"points": points, "areas": areas, "meta": meta}
