"""The Processing and Blocked pages answer for the dataset and dates chosen
in the bar (explorer/scope.py).

- Processing: the crawler leaves `dataset_id` empty on most telemetry (990
  of 1,020 rows in the week to 2026-12-09) but records the link, so a row
  belongs to its link's dataset when it has none of its own.
- Blocked: the snapshot counts every check by dataset and day, and the
  page adds up the cells in the selection instead of counting again.
"""

from datetime import UTC, datetime

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone

from accounts.models import DATADESK, Grant
from explorer import blocked, processing
from explorer.models import (
    BlockedInventory,
    CandidateLink,
    Dataset,
    ExtractionTelemetry,
    Source,
)

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


@pytest.fixture
def viewer(db):
    user = User.objects.create_user("bar", email="bar@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="", role="editor")
    return user


@pytest.fixture
def two_datasets(crawler_schema):
    Dataset.objects.create(id="d1", slug="first", label="First")
    Dataset.objects.create(id="d2", slug="second", label="Second")
    source = Source.objects.create(id="s1", host="a.example", host_norm="a.example")
    return source


def _link(source, pk, dataset, discovered, **fields):
    return CandidateLink.objects.create(
        id=pk,
        source_id=source.id,
        url=f"https://a.example/{pk}",
        dataset_id=dataset,
        discovered_at=datetime.fromisoformat(discovered).replace(tzinfo=UTC),
        **fields,
    )


# ----------------------------------------------------------- processing


def test_telemetry_without_a_dataset_belongs_to_its_links(two_datasets):
    link = _link(two_datasets, "l1", "d1", "2026-12-01T12:00:00", status="extracted")
    now = timezone.now()
    ExtractionTelemetry.objects.create(
        host="a.example",
        candidate_link_id=link.id,
        dataset_id=None,
        is_success=False,
        error_message="connection reset",
        created_at=now,
    )
    ExtractionTelemetry.objects.create(
        host="b.example",
        dataset_id="d2",
        is_success=False,
        error_message="timed out",
        created_at=now,
    )

    assert [e["host"] for e in processing.recent_errors(["d1"])] == ["a.example"]
    assert [e["host"] for e in processing.recent_errors(["d2"])] == ["b.example"]
    assert len(processing.recent_errors(None)) == 2
    assert [d["host"] for d in processing.by_domain(["d1"])] == ["a.example"]
    assert len(processing.extraction_milestones(["d1"])) == 1


# -------------------------------------------------------------- blocked


def test_every_check_is_counted_by_dataset_and_day(two_datasets):
    for pk, dataset, day in (
        ("p1", "d1", "2026-03-05T12:00:00"),
        ("p2", "d2", "2026-11-20T12:00:00"),
        ("p3", "d2", "2026-11-21T12:00:00"),
    ):
        _link(
            two_datasets,
            pk,
            dataset,
            day,
            status="paused",
            error_message="403 Forbidden",
        )

    rows = {r["label"]: r for r in blocked.inventory()}
    paused = rows["Paused after repeated 403s"]
    assert paused["count"] == 3
    assert sorted(paused["cells"]) == [
        ["d1", "2026-03-05", 1],
        ["d2", "2026-11-20", 1],
        ["d2", "2026-11-21", 1],
    ]

    narrowed, ok = blocked.for_selection(list(rows.values()), dataset="d2")
    assert ok and {r["label"]: r for r in narrowed}[paused["label"]]["count"] == 2
    since_november, _ = blocked.for_selection(
        list(rows.values()), since="2026-11-01", until="2026-11-21"
    )
    november = {r["label"]: r for r in since_november}[paused["label"]]
    assert november["count"] == 1  # the 20th; the 21st is past `until`
    assert november["publishers"] == [{"publisher": "a.example", "count": 1}]


def _snapshot(rows):
    return BlockedInventory.objects.create(rows=rows, took_ms=10)


ROW = {
    "group": blocked.FETCH_FAILED,
    "label": "404 not found",
    "why": "gone",
    "cells": [["d1", "2026-12-01", 4], ["d2", "2026-12-02", 7]],
    "by_publisher": [["d1", "2026-12-01", "First Paper", 4]],
    "count": 11,
    "publishers": [],
}


def test_the_page_shows_the_dataset_chosen_above(client, viewer, two_datasets):
    _snapshot([ROW])
    client.force_login(viewer)
    everything = client.get(reverse("explorer:blocked"), {"days": "all"})
    assert "<strong>11</strong>" in everything.content.decode()
    first = client.get(reverse("explorer:blocked"), {"dataset": "first", "days": "all"})
    body = first.content.decode()
    assert "<strong>4</strong>" in body and "First Paper" in body
    assert "For the dataset and dates chosen above" in body


def test_an_old_snapshot_says_it_cannot_follow_the_selection(
    client, viewer, two_datasets
):
    old = {k: v for k, v in ROW.items() if k not in ("cells", "by_publisher")}
    _snapshot([old])
    client.force_login(viewer)
    body = client.get(
        reverse("explorer:blocked"), {"dataset": "first", "days": "all"}
    ).content.decode()
    assert "<strong>11</strong>" in body
    assert "taken before it was broken down by dataset and date" in body
