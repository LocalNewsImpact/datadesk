"""Everything standing between a discovered URL and a finished article.

The queues review judgements: this reports failures. Nothing here is a
verdict somebody should accept or reject -- a 404 is not an opinion --
and the useful answer is a retry, a fetch strategy, or a source that
should be retired. So it is a report, not a queue, and it carries no
verbs.

The unit is the publisher wherever a publisher explains it. 6,467 West
Plains Daily Quill links did not each fail on their own: the site
returns 403 and the crawler stopped asking. A list of 6,467 rows asks a
reviewer to read the same fact 6,467 times; one row saying which site,
how many, and why is the same information in the form somebody can act
on.

WHAT COUNTS AS BLOCKED
----------------------
An article is blocked when a stage will not pick it up and no later
stage will either. That is deliberately wider than "errored": a link
held at `paused`, a source switched off, a body that arrived as
ciphertext and a run waiting on a suspended cron all end the same way,
with nothing in the export and nothing saying so.

A backlog is not a failure, and the difference is worth keeping visible:
`waiting` counts what is queued and will move when the pipeline runs,
`blocked` counts what will not move until somebody changes something.
"""

from django.db import connections

#: Held before anything was fetched.
NEVER_FETCHED = "never fetched"
#: Fetched, and nothing usable came back.
FETCH_FAILED = "fetch failed"
#: Extracted, then stopped before the next stage.
STALLED = "stalled"
#: Captured, but the body cannot be used.
BODY_UNUSABLE = "body unusable"
#: Queued and moving when the pipeline next runs. Not a failure.
WAITING = "waiting"
#: Two rows that disagree about the same record. Nothing is stopped, but
#: one of them is wrong and any count drawn from the wrong one is too.
INCONSISTENT = "inconsistent"

#: How each kind of record is reached, dated and given a dataset.
#:
#: BY DATASET AND DAY, so the page can answer for the bar's selection
#: (explorer/scope.py) without counting again: every check is stored as
#: cells of (dataset, day, count), and the page adds up the cells it is
#: asked about. A record's dataset is its own where it has one and its
#: link's otherwise -- the crawler leaves `dataset_id` empty on most
#: telemetry. Its day is the one every page uses: a story's publish date,
#: or when it was created where it has none; a link's discovery date for
#: everything that is about a link (a link never fetched has no other).
KINDS = {
    "link": {
        "from": "candidate_links cl LEFT JOIN sources so ON so.id = cl.source_id",
        "dataset": "cl.dataset_id",
        "day": "cl.discovered_at::date",
        "publisher": "coalesce(so.canonical_name, so.host, cl.source)",
    },
    "article": {
        "from": (
            "articles a LEFT JOIN candidate_links cl ON cl.id = a.candidate_link_id "
            "LEFT JOIN sources so ON so.id = cl.source_id"
        ),
        "dataset": "coalesce(a.dataset_id, cl.dataset_id)",
        "day": "coalesce(a.publish_date, a.created_at)::date",
        "publisher": "coalesce(so.canonical_name, so.host)",
    },
    "telemetry": {
        "from": (
            "extraction_telemetry_v2 t "
            "LEFT JOIN candidate_links cl ON cl.id = t.candidate_link_id "
            "LEFT JOIN sources so ON so.id = cl.source_id"
        ),
        "dataset": "coalesce(t.dataset_id, cl.dataset_id)",
        "day": "coalesce(cl.discovered_at, t.created_at)::date",
        "publisher": "coalesce(so.canonical_name, so.host, t.publisher)",
    },
    "rework": {
        "from": (
            "pipeline_rework r JOIN candidate_links cl ON cl.id = r.record_id "
            "LEFT JOIN sources so ON so.id = cl.source_id"
        ),
        "dataset": "cl.dataset_id",
        "day": "cl.discovered_at::date",
        "publisher": "coalesce(so.canonical_name, so.host, cl.source)",
    },
}

#: (group, label, why it matters, kind, WHERE, what is counted, joins) --
#: one row of the report each.
#:
#: Written as SQL rather than through the unmanaged models because most
#: of these are candidate-link facts and telemetry, which the explorer's
#: models reach only through joins that would obscure what is being
#: counted. The report's whole value is that a reader can see the
#: question.
CHECKS = (
    (
        NEVER_FETCHED,
        "Paused after repeated 403s",
        "The site refused often enough that the crawler stopped asking, "
        "and nothing was ever fetched.",
        "link",
        "cl.status = 'paused' AND cl.error_message LIKE '%%403%%' "
        "AND NOT EXISTS (SELECT 1 FROM articles x WHERE x.candidate_link_id = cl.id)",
        "count(*)",
        "",
    ),
    (
        NEVER_FETCHED,
        "Paused with no reason recorded",
        "Held with nothing fetched, and the row does not say what stopped it.",
        "link",
        "cl.status = 'paused' AND cl.error_message IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM articles x WHERE x.candidate_link_id = cl.id)",
        "count(*)",
        "",
    ),
    (
        NEVER_FETCHED,
        "Verified, never extracted",
        "Ready for extraction and still waiting for a run to claim it.",
        "link",
        "cl.status = 'article' "
        "AND NOT EXISTS (SELECT 1 FROM articles x WHERE x.candidate_link_id = cl.id)",
        "count(*)",
        "",
    ),
    (
        NEVER_FETCHED,
        "Link on a switched-off source",
        "Both extraction selectors require an active source, so these are "
        "skipped silently -- a restore here does nothing and says nothing.",
        "link",
        "cl.status = 'article' AND so.status IN ('paused', 'retired')",
        "count(*)",
        "",
    ),
    (
        FETCH_FAILED,
        "404 not found",
        "The URL is gone. Discovery found it; the page no longer exists.",
        "telemetry",
        "t.http_status_code = 404",
        "count(DISTINCT t.url)",
        "",
    ),
    (
        FETCH_FAILED,
        "403 refused",
        "Reached the site and was turned away.",
        "telemetry",
        "t.http_status_code = 403",
        "count(DISTINCT t.url)",
        "",
    ),
    (
        FETCH_FAILED,
        "429 or server error",
        "Asked too fast, or the site broke.",
        "telemetry",
        "(t.http_status_code = 429 OR t.http_status_code >= 500)",
        "count(DISTINCT t.url)",
        "",
    ),
    (
        FETCH_FAILED,
        "Proxy challenge",
        "A bot wall answered instead of the page. Counted apart from a 403 "
        "because the remedy is the fetch method, not the schedule.",
        "telemetry",
        "t.error_type = 'proxy_challenge'",
        "count(DISTINCT t.url)",
        "",
    ),
    (
        FETCH_FAILED,
        "Proxy blocked",
        "The proxy itself refused the request.",
        "telemetry",
        "t.error_type = 'proxy_blocked'",
        "count(DISTINCT t.url)",
        "",
    ),
    (
        STALLED,
        "Stuck at 'cleaned' over 24h",
        "Extracted and never labelled. Labelling promotes 'cleaned'; anything "
        "sitting here means that stage is not running.",
        "article",
        "a.status = 'cleaned' AND a.extracted_at < NOW() - INTERVAL '24 hours'",
        "count(*)",
        "",
    ),
    (
        STALLED,
        "Enrichment attempts exhausted",
        "Tried the limit of times and failed each time.",
        "article",
        "a.enrichment_attempts >= 3 AND a.status = 'labeled'",
        "count(*)",
        "",
    ),
    (
        STALLED,
        "Held for review",
        "Stopped on purpose, waiting on a person. Selected by no stage, so it "
        "moves only when somebody decides it.",
        "article",
        "a.status = 'in_review'",
        "count(*)",
        "",
    ),
    (
        STALLED,
        "Article paused",
        "Taken out of the pipeline by a reviewer reporting a bad body.",
        "article",
        "a.status = 'paused'",
        "count(*)",
        "",
    ),
    (
        BODY_UNUSABLE,
        "Body is still ROT47 ciphertext",
        "TownNews serves paywalled prose rotated. The decoder ran and the "
        "result did not pass its own check, so ciphertext was stored as text.",
        "article",
        "a.raw LIKE '%%k^Am%%'",
        "count(*)",
        "",
    ),
    (
        BODY_UNUSABLE,
        "No body at all",
        "An article row with nothing in text, raw or excerpt.",
        "article",
        "a.text_length = 0",
        "count(*)",
        "",
    ),
    (
        STALLED,
        "Owed, on a source no stage will serve",
        "A person asked for this work (an open rework row), and the work queue "
        "will not hand it out: the source is paused or retired, or it needs a "
        "login nobody stored. Resume the source, store the login, or close the "
        "row on the Owed page.",
        "rework",
        "r.record_type = 'candidate_link' AND r.done_at IS NULL "
        "AND (so.id IS NULL OR so.status IS NULL OR so.status <> 'active' "
        "OR (so.requires_login IS TRUE "
        "AND (so.auth_type IS NULL OR so.auth_secret_name IS NULL)))",
        "count(*)",
        "",
    ),
    (
        STALLED,
        "Marked for refetch, nothing asks for it",
        "Rewound for another fetch before a rewind carried its rework row "
        "(crawler #789). With the pipeline suspended nothing fetches it.",
        "link",
        "cl.status = 'refetch' AND NOT EXISTS (SELECT 1 FROM pipeline_rework r "
        "WHERE r.record_type = 'candidate_link' AND r.record_id = cl.id "
        "AND r.done_at IS NULL)",
        "count(*)",
        "",
    ),
    (
        STALLED,
        "Ended by an enrichment refusal",
        "Enrichment refused the story for good and wrote the status the refusal "
        "means (crawler #787); the reason is on the story. Final unless a person "
        "restores it.",
        "article",
        "(a.metadata::jsonb) ? 'enrichment_refused'",
        "count(*)",
        "",
    ),
    (
        INCONSISTENT,
        "Link disagrees with its story",
        "The story says finished or carries a verdict and its link says something "
        "else. The crawler's nightly repair-link-status sets the link from the "
        "story (crawler #791), so a count that stays up means that step is not "
        "running. Nothing is blocked; the link is wrong.",
        "article",
        "cl.status IN ('paused', 'article', 'extracted', 'wire', 'obituary', "
        "'opinion', 'weather', 'not_article', 'paywall') "
        "AND ((a.status IN ('enriched', 'labeled', 'enrichment_skipped', "
        "'cleaned', 'extracted') AND cl.status <> 'extracted') "
        "OR (a.status IN ('wire', 'obituary', 'opinion', 'weather', "
        "'not_article', 'paywall') AND cl.status <> a.status))",
        "count(*)",
        "",
    ),
    (
        WAITING,
        "Labelled, waiting on enrichment",
        "Queued and correct. This moves on its own when the enrichment cron "
        "runs, and stays here while the crons are suspended.",
        "article",
        "a.status = 'labeled' AND e.article_id IS NULL",
        "count(*)",
        "LEFT JOIN article_enrichment e ON e.article_id = a.id",
    ),
)

#: Checks whose publishers the page lists: the ones where one site
#: explains most of the count.
BY_PUBLISHER = frozenset(
    {
        "Paused after repeated 403s",
        "Proxy challenge",
        "404 not found",
        "Owed, on a source no stage will serve",
        "Marked for refetch, nothing asks for it",
        "Body is still ROT47 ciphertext",
    }
)

#: How many publishers the page names per check.
TOP_PUBLISHERS = 8


def questions():
    """(group, label, why, SQL) for every check: the SQL each is counted
    with, in full, for anybody reading what the report asks."""
    return [
        (group, label, why, cell_sql(kind, where, counted, joins))
        for group, label, why, kind, where, counted, joins in CHECKS
    ]


def _one_cell_per_url(kind, where, joins):
    """Telemetry rows, one per URL, each with the dataset, day and
    publisher it counts under.

    A URL is counted once however many attempts it had, as the report
    always counted it (`count(DISTINCT url)`). Grouping the attempts by
    day instead put a URL tried on five days in five cells: 2,400 404s
    where there are 782. So each URL is settled first, by its attempt
    that has a link where any has one (the link's dataset and discovery
    date), else by its first attempt.
    """
    k = KINDS[kind]
    return (
        f"SELECT DISTINCT ON (t.url) {k['dataset']} AS d, {k['day']} AS day, "
        f"{k['publisher']} AS publisher "
        f"FROM {k['from']} {joins} WHERE {where} "
        "ORDER BY t.url, (cl.id IS NULL), t.created_at"
    )


def cell_sql(kind, where, counted, joins=""):
    """The check counted by (dataset, day)."""
    if kind == "telemetry":
        return (
            f"SELECT d, day, count(*) FROM ({_one_cell_per_url(kind, where, joins)}) u "
            "GROUP BY 1, 2"
        )
    k = KINDS[kind]
    return (
        f"SELECT {k['dataset']}, {k['day']}, {counted} "
        f"FROM {k['from']} {joins} WHERE {where} GROUP BY 1, 2"
    )


def publisher_sql(kind, where, counted, joins=""):
    """The check counted by (dataset, day, publisher)."""
    if kind == "telemetry":
        return (
            f"SELECT d, day, publisher, count(*) "
            f"FROM ({_one_cell_per_url(kind, where, joins)}) u GROUP BY 1, 2, 3"
        )
    k = KINDS[kind]
    return (
        f"SELECT {k['dataset']}, {k['day']}, {k['publisher']}, {counted} "
        f"FROM {k['from']} {joins} WHERE {where} GROUP BY 1, 2, 3"
    )


def _day(value):
    return value.isoformat() if value is not None else None


def _totals(row, dataset=None, since=None, until=None):
    """A row's count and top publishers, over the cells that fall in the
    selection: one dataset (or all), and days from `since` up to but not
    including `until` (ISO dates, or None for unbounded). A cell with no
    day counts only where no date bound is set."""

    def wanted(d, day):
        if dataset and d != dataset:
            return False
        if since or until:
            if day is None:
                return False
            if since and day < since:
                return False
            if until and day >= until:
                return False
        return True

    count = sum(n for d, day, n in row.get("cells", []) if wanted(d, day))
    publishers = {}
    for d, day, name, n in row.get("by_publisher", []):
        if wanted(d, day):
            publishers[name] = publishers.get(name, 0) + n
    top = sorted(publishers.items(), key=lambda item: -item[1])[:TOP_PUBLISHERS]
    return {
        "count": count,
        "publishers": [{"publisher": name, "count": n} for name, n in top],
    }


def for_selection(rows, dataset=None, since=None, until=None):
    """The snapshot's rows narrowed to the bar's selection.

    A snapshot written before the counts carried datasets and days has no
    cells to narrow: it is returned as it was, and `narrowable` says so.
    """
    if rows is None:
        return None, False
    if not all("cells" in r for r in rows):
        return rows, False
    return [r | _totals(r, dataset, since, until) for r in rows], True


def inventory():
    """Every blockage, counted, or None where the crawler is unreachable.

    One connection and one pass. A page that opens fifteen connections to
    say fifteen numbers is a page nobody leaves open.
    """
    from django.db import DatabaseError

    from explorer.dberrors import absent_or_raise

    try:
        with connections["crawler"].cursor() as cursor:
            found = []
            for group, label, why, kind, where, counted, joins in CHECKS:
                cursor.execute(cell_sql(kind, where, counted, joins))
                cells = [[d, _day(day), n] for d, day, n in cursor.fetchall()]
                by_publisher = []
                if cells and label in BY_PUBLISHER:
                    cursor.execute(publisher_sql(kind, where, counted, joins))
                    by_publisher = [
                        [d, _day(day), name or "unattributed", n]
                        for d, day, name, n in cursor.fetchall()
                    ]
                row = {
                    "group": group,
                    "label": label,
                    "why": why,
                    "cells": cells,
                    "by_publisher": by_publisher,
                }
                found.append(row | _totals(row))
            return found
    except DatabaseError as exc:
        absent_or_raise(exc, "explorer.blocked.inventory")
        return None


#: Distinguishes "no rows were passed" from "the crawler was unreachable
#: and inventory() returned None", which are different and both legal.
_NOT_GIVEN = object()


def grouped(rows=_NOT_GIVEN):
    """The inventory as the page shows it: by group, worst first inside.

    `waiting` is kept last and apart. It is the largest number on the
    page and it is not a fault, so putting it in rank order with the
    failures would make the page read as though the pipeline were broken
    when it is merely switched off.

    Takes the rows so the page can count them once. Calling this and
    `blocked_total()` ran the whole inventory twice -- 21 queries at 97
    seconds, then 21 queries again -- and the second pass is what put the
    page over Cloud Run's 300-second ceiling.
    """
    if rows is _NOT_GIVEN:
        rows = inventory()
    if rows is None:
        return None
    order = (
        NEVER_FETCHED,
        FETCH_FAILED,
        STALLED,
        BODY_UNUSABLE,
        INCONSISTENT,
        WAITING,
    )
    out = []
    for group in order:
        in_group = [r for r in rows if r["group"] == group and r["count"]]
        if in_group:
            out.append(
                {
                    "group": group,
                    "total": sum(r["count"] for r in in_group),
                    "rows": sorted(in_group, key=lambda r: -r["count"]),
                }
            )
    return out


def blocked_total(rows=_NOT_GIVEN):
    """Everything that will not move until somebody changes something."""
    if rows is _NOT_GIVEN:
        rows = inventory()
    if rows is None:
        return None
    # Neither the backlog nor the bookkeeping: one is queued and the
    # other is already through. Counting either as blocked was how
    # this page first read 26,918 never-fetched when the true
    # figure was 8,407.
    return sum(r["count"] for r in rows if r["group"] not in (WAITING, INCONSISTENT))
