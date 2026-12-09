"""A paywalled-stub ruling fetches the page again, except where it cannot help.

    publisher                          the ruling does
    no paywall, no login               fetch again, anonymously
    a login the crawler holds          fetch again, logged in
    walls its stories, no login        stays a stub: exported, not enriched

A site with no paywall is free to read, so a stub from it is the capture's
fault. A site the crawler signs in to is read as a subscriber. Only a walled
site with no login has nothing more to give.
"""

import pytest
from django.contrib.auth.models import User

from explorer.models import Article, CandidateLink, PipelineRework, Source
from review.dispositions import EXTRACTION, record, stub_is_final


@pytest.fixture
def reviewer(db):
    return User.objects.create_user("ed", email="ed@localnewsimpact.org")


def _stub(pk, *, has_paywall=False, requires_login=False):
    source = Source.objects.create(
        id=f"s-{pk}",
        host=f"{pk}.example",
        host_norm=f"{pk}.example",
        has_paywall=has_paywall,
        requires_login=requires_login,
        # A login the crawler can use is the flag AND a stored secret.
        auth_secret_name=f"publisher-auth-{pk}" if requires_login else None,
    )
    link = CandidateLink.objects.create(
        id=f"c-{pk}",
        source_id=source.id,
        url=f"https://{pk}.example/story",
        status="extracted",
    )
    return Article.objects.create(
        id=pk,
        candidate_link=link,
        status="enrichment_skipped",
        wire_check_status="complete",
        raw="Subscribe to read.",
        text="Subscribe to read.",
        enrichment_attempts=0,
    )


def _rule_it_a_stub(article, reviewer):
    record(
        article,
        decision="accept",
        stage=EXTRACTION,
        user=reviewer,
        content_type="paywall",
    )
    article.refresh_from_db()
    article.candidate_link.refresh_from_db()
    return article


def _owed(article):
    return PipelineRework.objects.filter(
        record_type="candidate_link",
        record_id=str(article.candidate_link_id),
        stage="extract",
        done_at__isnull=True,
    ).count()


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_stub_on_a_free_site_is_fetched_again_anonymously(reviewer, crawler_schema):
    article = _rule_it_a_stub(_stub("free"), reviewer)
    assert article.candidate_link.status == "refetch"
    assert _owed(article) == 1
    assert article.metadata["refetch"]["logged_in"] is False
    # The status stays; extraction writes the one the new capture earns.
    assert article.status == "enrichment_skipped"


@pytest.mark.django_db(databases=["default", "crawler"])
@pytest.mark.parametrize("has_paywall", (True, False))
def test_a_stub_on_a_site_with_a_login_is_fetched_again_logged_in(
    has_paywall, reviewer, crawler_schema
):
    article = _rule_it_a_stub(
        _stub(f"login-{has_paywall}", has_paywall=has_paywall, requires_login=True),
        reviewer,
    )
    assert article.candidate_link.status == "refetch"
    assert _owed(article) == 1
    assert article.metadata["refetch"]["logged_in"] is True


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_stub_on_a_walled_site_with_no_login_stays_a_stub(reviewer, crawler_schema):
    article = _rule_it_a_stub(_stub("walled", has_paywall=True), reviewer)
    assert article.status == "enrichment_skipped"
    assert article.candidate_link.status == "extracted"
    assert _owed(article) == 0
    assert "refetch" not in article.metadata


@pytest.mark.django_db(databases=["default", "crawler"])
def test_only_a_walled_site_with_no_login_makes_a_stub_final(crawler_schema):
    assert stub_is_final(_stub("a", has_paywall=True)) is True
    assert stub_is_final(_stub("b")) is False
    assert stub_is_final(_stub("c", has_paywall=True, requires_login=True)) is False
    assert stub_is_final(_stub("d", requires_login=True)) is False
    # Flagged as needing a login, with none stored: nothing to sign in with.
    flagged = _stub("e", has_paywall=True, requires_login=True)
    flagged.candidate_link.source.auth_secret_name = None
    assert stub_is_final(flagged) is True
