"""A paused publisher is shown in the review queue and resumed from it.

Since crawler #790 a publisher that refuses the crawler pauses its source,
and only a person can say the refusal is over. Until now that took
hand-written SQL: the console could not write `sources.status`. The console
is the crawler's control plane (decided 2026-12-09), so it shows every paused
publisher a reviewer can act on and resumes one -- or pauses one -- with a
reason, in the audit log.
"""

from datetime import UTC, datetime

import pytest
from django.contrib.auth.models import User

from accounts.models import DATADESK, Grant
from audit.models import AuditLogEntry
from explorer.models import (
    CandidateLink,
    Dataset,
    DatasetSource,
    PipelineRework,
    Source,
)
from review import paused_sources
from review.imports import importable_fields

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


@pytest.fixture
def world(crawler_schema):
    Dataset.objects.create(id="d1", slug="missouri", label="Missouri", meta={})
    Dataset.objects.create(id="d2", slug="LNI-Illinois", label="Illinois", meta={})
    held = Source.objects.create(
        id="s-held",
        host="held.example",
        host_norm="held.example",
        canonical_name="Held Gazette",
        status="paused",
        paused_at=datetime(2026, 12, 9, 12, tzinfo=UTC),
        paused_reason="Challenge page from held.example: Just a moment...",
    )
    elsewhere = Source.objects.create(
        id="s-il",
        host="il.example",
        host_norm="il.example",
        canonical_name="Illinois Paper",
        status="paused",
        paused_reason="HTTP 403",
    )
    active = Source.objects.create(
        id="s-open", host="open.example", host_norm="open.example", status="active"
    )
    DatasetSource.objects.create(id="m1", dataset_id="d1", source=held)
    DatasetSource.objects.create(id="m2", dataset_id="d2", source=elsewhere)
    DatasetSource.objects.create(id="m3", dataset_id="d1", source=active)
    for n, status in enumerate(("article", "article", "discovered", "extracted")):
        CandidateLink.objects.create(
            id=f"l{n}", url=f"https://held.example/{n}", source=held, status=status
        )
    PipelineRework.objects.create(
        record_type="candidate_link",
        record_id="l0",
        stage="extract",
        reason="t",
        requested_by="t",
    )
    return {"held": held, "elsewhere": elsewhere, "active": active}


@pytest.fixture
def reviewer(client):
    user = User.objects.create_user("rev", email="rev@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="missouri", role="reviewer")
    client.force_login(user)
    return user


def test_the_queue_lists_the_paused_publishers_a_reviewer_may_act_on(world, reviewer):
    listed = {s.id: s for s in paused_sources.paused(reviewer)}

    assert set(listed) == {"s-held"}, "not another dataset's, not an active one"
    held = listed["s-held"]
    assert held.held_rows == 1
    assert held.waiting_links == 3


def test_the_queue_page_shows_why_and_offers_resume(client, world, reviewer):
    page = client.get("/review/queue/")

    assert page.status_code == 200
    body = page.content.decode()
    assert "Paused publishers" in body
    assert "Held Gazette" in body
    assert "Just a moment" in body
    assert "Illinois Paper" not in body
    assert "/review/queue/sources/s-held/" in body


def test_resume_needs_a_reason(client, world, reviewer):
    client.post("/review/queue/sources/s-held/", {"verb": "resume", "reason": ""})

    assert Source.objects.get(pk="s-held").status == "paused"
    assert not AuditLogEntry.objects.filter(action="source:resume").exists()


def test_resume_puts_the_source_back_to_work_and_keeps_the_pause_in_the_log(
    client, world, reviewer
):
    answer = client.post(
        "/review/queue/sources/s-held/",
        {"verb": "resume", "reason": "site loads in a browser again"},
    )

    assert answer.status_code == 302
    source = Source.objects.get(pk="s-held")
    assert (source.status, source.paused_at, source.paused_reason) == (
        "active",
        None,
        None,
    )
    entry = AuditLogEntry.objects.get(action="source:resume")
    assert entry.actor == reviewer
    assert entry.reason == "site loads in a browser again"
    before = entry.before["s-held"]
    assert before["status"] == "paused"
    assert before["paused_reason"].startswith("Challenge page")


def test_a_source_outside_the_reviewers_datasets_is_not_found(client, world, reviewer):
    answer = client.post(
        "/review/queue/sources/s-il/", {"verb": "resume", "reason": "x"}
    )

    assert answer.status_code == 404
    assert Source.objects.get(pk="s-il").status == "paused"


def test_a_person_pauses_an_active_source_with_a_reason(client, world, reviewer):
    client.post(
        "/review/queue/sources/s-open/",
        {"verb": "pause", "reason": "owner asked us to stop", "return_to": "source"},
    )

    source = Source.objects.get(pk="s-open")
    assert source.status == "paused"
    assert source.paused_at is not None
    assert source.paused_reason == "owner asked us to stop"
    assert AuditLogEntry.objects.filter(action="source:pause").exists()


def test_a_retired_source_is_neither_paused_nor_resumed(client, world, reviewer):
    Source.objects.filter(pk="s-open").update(status="retired")

    client.post("/review/queue/sources/s-open/", {"verb": "pause", "reason": "x"})
    client.post("/review/queue/sources/s-open/", {"verb": "resume", "reason": "x"})

    assert Source.objects.get(pk="s-open").status == "retired"


def test_a_viewer_cannot_resume(client, world):
    user = User.objects.create_user("view", email="view@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="missouri", role="viewer")
    client.force_login(user)

    answer = client.post(
        "/review/queue/sources/s-held/", {"verb": "resume", "reason": "x"}
    )

    assert answer.status_code in (302, 403, 404)
    assert Source.objects.get(pk="s-held").status == "paused"


def test_a_spreadsheet_cannot_set_a_sources_state():
    for field in ("status", "paused_at", "paused_reason"):
        assert field not in importable_fields("sources")
