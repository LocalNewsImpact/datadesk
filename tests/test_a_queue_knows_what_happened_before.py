"""A queue row says what has already happened to the story, and offers the
decision that fits it.

- A story the pipeline already fetched is not sent back to be fetched
  again by the discovery queue: 345 of the 400 links in March's random
  sample had been fetched, and "It is a story" re-queued every one.
- The extraction queue says what each story has been through before --
  every re-fetch and what came of it -- so a story back after a failed
  re-fetch is not taken for a first visit.
- "Fetch again, logged in" only where a login is stored, and a warning
  where the site walls its stories and none is.
"""

from datetime import UTC, datetime

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from accounts.models import DATADESK, Grant
from explorer.models import (
    Article,
    CandidateLink,
    PipelineRework,
    Source,
    UrlVerification,
)
from review import discovery, kernel
from review.dispositions import (
    EXTRACTION,
    FETCH_AGAIN,
    FETCH_LOGGED_IN,
    history_for,
    verbs_for,
)
from review.models import ReviewDecision

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


@pytest.fixture
def reviewer(db):
    user = User.objects.create_user("dr", email="dr@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="", role="editor")
    return user


def _source(host, **fields):
    source, _ = Source.objects.get_or_create(
        id=f"s-{host}", defaults={"host": host, "host_norm": host, **fields}
    )
    return source


def _article(pk, source, link_status="not_article"):
    link = CandidateLink.objects.create(
        id=f"c-{pk}",
        source_id=source.id,
        url=f"https://{source.host}/{pk}",
        status=link_status,
        discovered_at=datetime(2026, 3, 10, 12, tzinfo=UTC),
    )
    return Article.objects.create(
        id=pk,
        candidate_link=link,
        status="not_article",
        wire_check_status="complete",
        raw="",
        text="",
    )


# ----------------------------------------------------------- the login


def test_the_flag_without_a_stored_login_is_not_a_login(crawler_schema):
    flagged_only = _source("flag.example", requires_login=True)
    verbs = verbs_for(_article("f1", flagged_only), EXTRACTION)
    assert FETCH_AGAIN in verbs and FETCH_LOGGED_IN not in verbs


def test_a_stored_login_is_offered(crawler_schema):
    logs_in = _source(
        "login.example", requires_login=True, auth_secret_name="publisher-auth-login"
    )
    verbs = verbs_for(_article("l1", logs_in), EXTRACTION)
    assert FETCH_LOGGED_IN in verbs and FETCH_AGAIN not in verbs


def test_a_walled_site_without_a_login_is_warned_about(crawler_schema):
    walled = _source("walled.example", has_paywall=True)
    open_site = _source("open.example")
    fetch = kernel.get("extraction").verb(FETCH_AGAIN)
    assert "No login is stored" in fetch.sublabel_for(_article("w1", walled))
    assert "No login" not in fetch.sublabel_for(_article("o1", open_site))


# --------------------------------------------------------- the history


def test_a_story_says_what_it_has_been_through(crawler_schema):
    article = _article("h1", _source("h.example"))
    PipelineRework.objects.create(
        record_type="candidate_link",
        record_id=article.candidate_link_id,
        stage="extract",
        reason="refetch: refetch: March stub re-collection",
        requested_by="damon@example.org",
        done_at=datetime(2026, 12, 8, tzinfo=UTC),
        outcome="404",
    )
    PipelineRework.objects.create(
        record_type="article",
        record_id=article.id,
        stage="classify",
        reason="review: restore, waiting for classify",
        requested_by="nightly-reconciliation",
    )
    other = _article("h2", _source("h.example"))
    history = history_for([article, other])
    assert [(h["what"], h["by"], h["came_to"]) for h in history["h1"]] == [
        ("Fetched again: March stub re-collection", "damon", "page gone (404)"),
        ("Restored: waiting for classify", "nightly-reconciliation", "not done yet"),
    ]
    assert history["h2"] == []


# ---------------------------------------------------- already fetched


def _verified(link):
    return UrlVerification.objects.using("crawler").create(
        id=f"v-{link.id}",
        candidate_link=link,
        url=link.url,
        storysniffer_result=True,
        verification_confidence=5.0,
        new_status="article",
        meta={"decided_by": "default"},
    )


def test_a_story_already_fetched_is_only_recorded(client, reviewer, crawler_schema):
    article = _article("k1", _source("k.example"), link_status="extracted")
    link = article.candidate_link
    verification = _verified(link)
    story = discovery.DISCOVERY_QUEUE.verb(discovery.IT_IS_A_STORY)
    assert story.sublabel_for(verification).startswith("Already fetched")

    client.force_login(reviewer)
    client.post(
        reverse("review:discovery"),
        {
            f"d-{link.id}": discovery.IT_IS_A_STORY,
            f"v-{link.id}-{discovery.IT_IS_A_STORY}": "",
            f"stratum-{link.id}": discovery.SAMPLE,
            f"probability-{link.id}": "0.01",
        },
    )
    link.refresh_from_db()
    assert link.status == "extracted"  # not sent back to be fetched
    assert not (link.meta or {}).get("review_verdict")
    decision = ReviewDecision.objects.get(subject_type="candidate_link")
    assert decision.wrote["already_fetched"] is True


def test_a_story_never_fetched_still_goes_back_to_be_fetched(crawler_schema):
    article = _article("n1", _source("n.example"), link_status="not_article")
    story = discovery.DISCOVERY_QUEUE.verb(discovery.IT_IS_A_STORY)
    assert story.sublabel_for(_verified(article.candidate_link)).startswith(
        "Back to the pipeline"
    )
