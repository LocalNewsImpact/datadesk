"""A geography decision can be taken back (user, 2026-12-07).

Grandview was set as the centre of a Greenview coffee-shop story by a
misclick, and nothing in the console could undo it: Revert on the place's
creation was refused ("the write boundary has no DELETE there"), Revert on the
session withdrew nothing, and the row was deleted in the database by hand.
"""

from __future__ import annotations

import pytest


def _decide(article_id, value, username):
    from django.contrib.auth.models import User

    from explorer.models import Article
    from review.geography import GEOGRAPHY_QUEUE, SET_THE_PLACE
    from review.submit import submit

    user = User.objects.create_user(username, email=f"{username}@example.org")
    article = Article.objects.create(
        id=article_id, status="enrichment_skipped", title="Coffee"
    )
    submit(
        GEOGRAPHY_QUEUE,
        {article_id: (SET_THE_PLACE, value)},
        {article_id: article},
        user,
    )
    return user


def _entries(article_id):
    from audit.models import AuditLogEntry

    creation = AuditLogEntry.objects.get(
        target_table="article_places_manual", reason__contains=article_id
    )
    session = AuditLogEntry.objects.get(
        action="review.geography.decide", target_ids__contains=[article_id]
    )
    return creation, session


def test_a_manual_place_is_deletable_only_through_the_audited_path():
    from explorer.models import ArticlePlaceManual
    from review.services import DELETABLE

    assert ArticlePlaceManual in DELETABLE


@pytest.mark.django_db(databases=["default", "crawler"])
def test_reverting_the_creation_removes_the_place_and_asks_again(crawler_schema):
    from explorer.models import ArticlePlaceManual
    from review.models import ReviewDecision
    from review.services import revert

    user = _decide("g1", "Linn, MO", "g1")
    creation, _ = _entries("g1")
    assert ArticlePlaceManual.objects.filter(article_id="g1").exists()

    undone = revert(user, creation)

    assert not ArticlePlaceManual.objects.filter(article_id="g1").exists()
    assert not ReviewDecision.objects.filter(subject_id="g1").exists()
    assert undone.after is None and undone.reverts_id == creation.pk
    # The removed row's values stay in the audit log.
    assert list(undone.before.values())[0]["full_name"] == "Linn"
    assert "1 decision withdrawn" in undone.reason


@pytest.mark.django_db(databases=["default", "crawler"])
def test_reverting_the_session_removes_the_places_it_wrote(crawler_schema):
    from explorer.models import ArticlePlaceManual
    from review.models import ReviewDecision
    from review.services import revert

    user = _decide("g2", "Linn, MO", "g2")
    creation, session = _entries("g2")

    undone = revert(user, session)

    assert not ArticlePlaceManual.objects.filter(article_id="g2").exists()
    assert not ReviewDecision.objects.filter(subject_id="g2").exists()
    assert undone.reverts_id == session.pk
    assert creation.reverted_by.exists()


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_session_whose_places_are_already_gone_still_withdraws(crawler_schema):
    from explorer.models import ArticlePlaceManual
    from review.models import ReviewDecision
    from review.services import revert

    user = _decide("g3", "Linn, MO", "g3")
    _, session = _entries("g3")
    ArticlePlaceManual.objects.filter(article_id="g3").delete()

    revert(user, session)

    assert not ReviewDecision.objects.filter(subject_id="g3").exists()


@pytest.mark.django_db(databases=["default", "crawler"])
def test_the_audit_page_offers_the_revert(crawler_schema):
    from review import audit_entries, audit_shapes
    from review.services import _BY_TABLE

    _decide("g4", "Linn, MO", "g4")
    creation, _ = _entries("g4")
    ok, why, _ = audit_entries._revertability(
        creation, audit_shapes.shape_of(creation), _BY_TABLE[creation.target_table]
    )
    assert ok, why
