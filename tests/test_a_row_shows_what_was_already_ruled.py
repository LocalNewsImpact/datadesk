"""A review row shows every ruling a person already made on the story.

A decision is recorded against a question -- the claim and the stage -- so
that a new claim about an old story can still be asked. The row looked up
only the answer to the question it was asking now. A story ruled `wire` in
September and later carried to `not_article` came back in December asking
"is this a story?", with no decision on its row and "No earlier attempts"
under it. The reviewer said it was a story; the restore sent it through
classification as if new; 93 Missouri stories a person had ruled wire were
counted as local reporting again.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from django.contrib.auth.models import User

from explorer.models import Article, CandidateLink, Source
from review.dispositions import decisions_for, rulings_for
from review.models import ReviewDecision

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

ROOT = Path(__file__).resolve().parent.parent
ROWS = (ROOT / "templates/review/_queue_results.html").read_text()
VIEWS = (ROOT / "review/views.py").read_text()


def _story(pk):
    source, _ = Source.objects.get_or_create(
        id="s-kolr",
        defaults={"host": "www.ozarksfirst.com", "host_norm": "ozarksfirst.com"},
    )
    link = CandidateLink.objects.create(
        id=f"c-{pk}",
        source_id=source.id,
        url=f"https://www.ozarksfirst.com/{pk}",
        status="extracted",
        discovered_at=datetime(2026, 3, 10, 12, tzinfo=UTC),
    )
    return Article.objects.create(
        id=pk, candidate_link=link, status="not_article", raw="", text=""
    )


def _ruling(user, article, **fields):
    return ReviewDecision.objects.create(
        queue="extraction",
        subject_type="article",
        subject_id=str(article.id),
        stage="extraction",
        decided_by=user,
        **fields,
    )


def test_a_wire_ruling_shows_on_a_row_asking_a_different_question(crawler_schema):
    user = User.objects.create_user("dk")
    article = _story("a-wire")
    _ruling(
        user,
        article,
        claim="enriched",
        question="enriched:extraction",
        verb="reject",
        before="enriched",
        after="wire",
        reason="in-state syndication",
    )

    # The row's own lookup still finds nothing: the story now asks whether
    # it is a story at all, and nobody has answered that.
    asked_now = (str(article.id), "not_article:extraction")
    assert asked_now not in decisions_for([article.id])

    ruled = rulings_for([article.id])[str(article.id)]
    assert [r["what"] for r in ruled] == ["ruled wire"]
    assert ruled[0]["why"] == "in-state syndication"
    assert ruled[0]["by"] == "dk"
    assert ruled[0]["excluded"] is True


def test_rulings_come_oldest_first_and_a_restore_excludes_nothing(crawler_schema):
    user = User.objects.create_user("dk")
    article = _story("a-both")
    _ruling(user, article, claim="enriched", question="enriched:extraction",
            verb="reject", before="enriched", after="wire")  # fmt: skip
    _ruling(user, article, claim="not_article", question="not_article:extraction",
            verb="restore", before="not_article", after="cleaned")  # fmt: skip

    ruled = rulings_for([article.id])[str(article.id)]
    assert [r["what"] for r in ruled] == ["ruled wire", "sent back as a story"]
    assert [r["excluded"] for r in ruled] == [True, False]


def test_a_rejection_that_keeps_the_story_exported_excluded_nothing(crawler_schema):
    user = User.objects.create_user("dk")
    article = _story("a-kept")
    _ruling(user, article, claim="not_article", question="not_article:extraction",
            verb="reject", before="not_article",
            after="enrichment_skipped")  # fmt: skip
    assert rulings_for([article.id])[str(article.id)][0]["excluded"] is False


def test_a_story_nobody_ruled_on_has_no_rulings(crawler_schema):
    article = _story("a-new")
    assert rulings_for([article.id]) == {str(article.id): []}


def test_the_row_prints_the_rulings_and_warns_where_one_excluded_the_story():
    assert "rulings = dispositions.rulings_for([a.id for a in page])" in VIEWS
    assert "article.ruled_out_before" in VIEWS
    assert "{% for r in article.rulings %}" in ROWS
    assert "Already ruled out of local reporting." in ROWS
    # "No earlier attempts" is not said over a story a person ruled on.
    assert "{% elif not article.rulings %}" in ROWS
