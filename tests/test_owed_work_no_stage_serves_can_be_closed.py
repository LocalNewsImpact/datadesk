"""Owed work no stage will serve is listed, and a person can close it.

A rework row on a link whose source is paused, retired, or needs a login
nobody stored is never handed out by the crawler's work queue, so it stays
open for ever (crawler `rework.unservable`; 42 on 2026-12-09). Only the
crawler could close one. The console is the crawler's control plane
(decided 2026-12-09), so the Owed page lists them and closes one with a
reason, in the audit log; the row is closed, never deleted.
"""

import pytest
from django.contrib.auth.models import User

from accounts.models import DATADESK, Grant
from audit.models import AuditLogEntry
from explorer import blocked, owed
from explorer.models import (
    CandidateLink,
    Dataset,
    DatasetSource,
    PipelineRework,
    Source,
)

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


@pytest.fixture
def world(crawler_schema):
    Dataset.objects.create(id="d1", slug="missouri", label="Missouri", meta={})
    Dataset.objects.create(id="d2", slug="LNI-Illinois", label="Illinois", meta={})
    sources = {
        "paused": Source.objects.create(
            id="s-p", host="p.example", host_norm="p.example", status="paused"
        ),
        "login": Source.objects.create(
            id="s-l",
            host="l.example",
            host_norm="l.example",
            status="active",
            requires_login=True,
        ),
        "open": Source.objects.create(
            id="s-o", host="o.example", host_norm="o.example", status="active"
        ),
        "elsewhere": Source.objects.create(
            id="s-e", host="e.example", host_norm="e.example", status="paused"
        ),
    }
    for n, (key, dataset) in enumerate(
        (("paused", "d1"), ("login", "d1"), ("open", "d1"), ("elsewhere", "d2"))
    ):
        DatasetSource.objects.create(
            id=f"m{n}", dataset_id=dataset, source=sources[key]
        )
        CandidateLink.objects.create(
            id=f"l-{key}",
            url=f"https://{key}.example/a",
            source=sources[key],
            status="article",
        )
        PipelineRework.objects.create(
            record_type="candidate_link",
            record_id=f"l-{key}",
            stage="extract",
            reason="review sent it back",
            requested_by="reviewer",
        )
    CandidateLink.objects.create(
        id="l-rewound",
        url="https://o.example/r",
        source=sources["open"],
        status="refetch",
    )
    return sources


@pytest.fixture
def editor(client):
    user = User.objects.create_user("ed", email="ed@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="missouri", role="editor")
    client.force_login(user)
    return user


def _row(link_id):
    return PipelineRework.objects.get(record_id=link_id)


def test_only_unserved_rows_on_the_editors_sources_are_listed(world, editor):
    from explorer.views import PROCESSING_PRIVILEGE

    rows = {r.record_id: r for r in owed.owed(editor, PROCESSING_PRIVILEGE)}

    assert set(rows) == {"l-paused", "l-login"}
    assert rows["l-paused"].why == "source paused"
    assert rows["l-login"].why == "needs a login and has no credentials"


def test_the_page_lists_them_with_a_close_form(client, world, editor):
    page = client.get("/explorer/blocked/owed/")

    assert page.status_code == 200
    body = page.content.decode()
    assert "p.example" in body and "l.example" in body
    assert "o.example/a" not in body, "a served row is not owed here"
    assert "e.example" not in body, "not another dataset's"


def test_closing_needs_a_reason(client, world, editor):
    client.post("/explorer/blocked/owed/", {"row": _row("l-paused").id, "reason": " "})

    assert _row("l-paused").done_at is None


def test_closing_records_who_and_why_and_keeps_the_row(client, world, editor):
    answer = client.post(
        "/explorer/blocked/owed/",
        {"row": _row("l-paused").id, "reason": "publisher closed for good"},
    )

    assert answer.status_code == 302
    row = _row("l-paused")
    assert row.done_at is not None
    assert row.outcome == "closed in datadesk: publisher closed for good"
    entry = AuditLogEntry.objects.get(action="rework:close")
    assert entry.actor == editor
    assert entry.before[str(row.id)]["done_at"] is None


def test_a_served_row_cannot_be_closed_here(client, world, editor):
    answer = client.post(
        "/explorer/blocked/owed/", {"row": _row("l-open").id, "reason": "x"}
    )

    assert answer.status_code == 404
    assert _row("l-open").done_at is None


def test_another_datasets_row_cannot_be_closed(client, world, editor):
    answer = client.post(
        "/explorer/blocked/owed/", {"row": _row("l-elsewhere").id, "reason": "x"}
    )

    assert answer.status_code == 404
    assert _row("l-elsewhere").done_at is None


def test_the_blocked_report_counts_the_new_checks(world):
    rows = {r["label"]: r for r in blocked.inventory()}

    assert rows["Owed, on a source no stage will serve"]["count"] == 3
    assert rows["Marked for refetch, nothing asks for it"]["count"] == 1
    assert rows["Ended by an enrichment refusal"]["count"] == 0
    assert rows["Link disagrees with its story"]["count"] == 0
