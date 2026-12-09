"""A queue decision is recorded at the stage the page shows (plan item L7).

The page asked `stage_of` with the row's enrichment fact and showed
"enrichment"; applying the decision asked it with nothing and recorded
"extraction". So a Restore of something enrichment had held rewound to
`cleaned` instead of `labeled`, and the answer was filed under a question
the crawler's enrichment hold never reads (src/enrichment/hold.py reads
only its own stage) -- the hold was raised and asked again.
"""

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone

from accounts.models import DATADESK, Grant
from explorer.models import (
    Article,
    ArticleEnrichment,
    CandidateLink,
    Dataset,
    DatasetSource,
    Source,
)
from review import dispositions

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


@pytest.fixture
def reviewer(client):
    user = User.objects.create_user("rev", email="rev@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="", role="reviewer")
    client.force_login(user)
    return user


@pytest.fixture
def stub(crawler_schema):
    """One story the enrichment gate called a paywall stub."""
    dataset = Dataset.objects.create(id="d1", slug="mo", label="Missouri")
    source = Source.objects.create(id="s1", host="b.example", host_norm="b.example")
    DatasetSource.objects.create(id="ds1", dataset_id=dataset.id, source_id=source.id)
    link = CandidateLink.objects.create(
        id="c1", source_id=source.id, url="https://b.example/story"
    )
    article = Article.objects.create(
        id="a1",
        candidate_link=link,
        title="Council votes on the budget",
        status="enrichment_skipped",
        wire_check_status="complete",
        raw="A full story about the council and the budget. " * 20,
        text="A full story about the council and the budget. " * 20,
        publish_date=timezone.now(),
        created_at=timezone.now(),
        enrichment_attempts=0,
    )
    ArticleEnrichment.objects.create(article_id=article.id, skip_reason="paywall_stub")
    return article


def _decided(article_id):
    article = Article.objects.get(pk=article_id)
    meta = dispositions._metadata_of(article)
    return article.status, list(meta.get("review_decided", {}).values())


def test_the_page_and_the_decision_agree_on_the_stage(stub, client, reviewer):
    from review.queue import base_queryset

    row = base_queryset(reviewer).get(pk="a1")

    assert dispositions.stage_of_row(row) == dispositions.ENRICHMENT


def test_a_restore_of_an_enrichment_call_is_recorded_at_enrichment(
    stub, client, reviewer
):
    client.post(
        reverse("review:queue") + "?days=all",
        {f"d-{stub.id}": dispositions.RESTORE},
    )

    status, decisions = _decided("a1")
    assert status == "labeled", "enrichment's own mistake rewinds one step later"
    assert len(decisions) == 1
    assert decisions[0]["stage"] == dispositions.ENRICHMENT
    assert decisions[0]["decision"] == dispositions.RESTORE
