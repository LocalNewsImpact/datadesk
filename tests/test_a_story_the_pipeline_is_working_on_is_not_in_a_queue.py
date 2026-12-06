"""A story the pipeline has been asked to work on again is in no review queue.

2026-12-06. 724 Missouri paywall stubs whose re-fetch was already queued were
listed in the extraction review queue, and 713 of the same stories in the
geography queue -- most of each. There was nothing to decide about any of them.

The rule is read from the crawler's own records: a link at `refetch`, or an
open `pipeline_rework` row naming the story or its link.
"""

import pytest

from explorer.models import (
    Article,
    ArticleEnrichment,
    CandidateLink,
    PipelineRework,
)
from review import geography
from review import queue as q


def _stub(key, link_status="extracted"):
    link = CandidateLink.objects.create(
        id=f"cl-{key}", url=f"https://paper.example/{key}", status=link_status
    )
    article = Article.objects.create(
        id=f"a-{key}",
        candidate_link=link,
        status="enrichment_skipped",
        wire_check_status="complete",
        title=f"Subscribers only: story {key}",
        text="x" * 260,
    )
    ArticleEnrichment.objects.create(article=article, skip_reason="paywall_stub")
    return article


def _extraction_queue():
    return set(q.base_queryset_unscoped().values_list("id", flat=True))


def _geography_queue():
    return set(geography.needs_geography().values_list("id", flat=True))


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_flagged_stub_nobody_is_working_on_is_in_both_queues(crawler_schema):
    article = _stub("waiting")
    assert _extraction_queue() == {article.id}
    assert _geography_queue() == {article.id}


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_link_rewound_for_a_refetch_takes_it_out_of_both(crawler_schema):
    _stub("rewound", link_status="refetch")
    assert _extraction_queue() == set()
    assert _geography_queue() == set()


@pytest.mark.django_db(databases=["default", "crawler"])
@pytest.mark.parametrize(
    "record_type,record_id,stage",
    [
        ("candidate_link", "cl-owed", "extract"),
        ("article", "a-owed", "classify"),
        ("article", "a-owed", "enrich"),
    ],
)
def test_an_open_request_on_the_story_or_its_link_takes_it_out(
    crawler_schema, record_type, record_id, stage
):
    _stub("owed")
    PipelineRework.objects.create(
        record_type=record_type, record_id=record_id, stage=stage, requested_by="t"
    )
    assert _extraction_queue() == set()
    assert _geography_queue() == set()


@pytest.mark.django_db(databases=["default", "crawler"])
def test_it_comes_back_when_the_request_is_closed_and_it_is_still_flagged(
    crawler_schema,
):
    from django.utils import timezone

    article = _stub("back")
    row = PipelineRework.objects.create(
        record_type="article", record_id=article.id, stage="enrich", requested_by="t"
    )
    assert _extraction_queue() == set()
    PipelineRework.objects.filter(pk=row.pk).update(
        done_at=timezone.now(), outcome="enrichment_skipped"
    )
    assert _extraction_queue() == {article.id}
    assert _geography_queue() == {article.id}


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_request_on_another_story_changes_nothing_here(crawler_schema):
    article = _stub("mine")
    PipelineRework.objects.create(
        record_type="article",
        record_id="a-someone-else",
        stage="enrich",
        requested_by="t",
    )
    assert _extraction_queue() == {article.id}


def test_both_queues_use_the_one_rule():
    import inspect

    assert "with_the_pipeline()" in inspect.getsource(q.base_queryset)
    assert "with_the_pipeline()" in inspect.getsource(q.base_queryset_unscoped)
    assert "with_the_pipeline()" in inspect.getsource(geography.needs_geography)
