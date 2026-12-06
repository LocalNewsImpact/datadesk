"""An obituary the pipeline matched by its URL is not sent to review.

2026-12-06. The "Obituaries that read as stories" case surfaces an obituary
whose headline is a sentence. "Death notices for Jan. 10, 2026" (Columbia
Missourian) and "St. Louis obituaries for February 11" (Post-Dispatch) are
sentences, and both pages are at /obituaries/ -- which the crawler's detector
had already recorded as `url` evidence. 228 of the 498 Missouri obituaries the
case surfaced carried that record.

The queue reads the pipeline's finding. It does not judge the path itself.
"""

import json

import pytest

from review import queue as q

SENTENCE = "Death notices for Jan. 10, 2026"


def _obit(key, evidence=None, title=SENTENCE):
    from explorer.models import Article, CandidateLink, ContentTypeDetection

    url = f"https://example.com/obituaries/{key}/"
    link = CandidateLink.objects.create(id=f"cl-{key}", url=url)
    article = Article.objects.create(
        id=f"a-{key}",
        candidate_link=link,
        url=url,
        status="obituary",
        wire_check_status="complete",
        title=title,
    )
    if evidence is not None:
        ContentTypeDetection.objects.create(
            article=article,
            detected_type="obituary",
            confidence_score=0.32,
            evidence=json.dumps(evidence),
        )
    return article


def _surfaced():
    return set(
        q.base_queryset_unscoped()
        .filter(q._case_q(q.DOUBTED_CONTENT_TYPE))
        .values_list("id", flat=True)
    )


@pytest.mark.django_db(databases=["default", "crawler"])
@pytest.mark.parametrize(
    "evidence",
    [
        {"url": ["obituaries"]},
        {"url": ["obituaries"], "content": ["passed away"]},
        {"title_patterns": ["1931-2025"], "url": ["obituary"]},
    ],
)
def test_the_pipelines_url_match_settles_it(crawler_schema, evidence):
    _obit("matched", evidence)
    assert _surfaced() == set()


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_call_made_on_a_body_phrase_alone_is_still_reviewed(crawler_schema):
    article = _obit("phrase", {"content": ["passed away"]})
    assert _surfaced() == {article.id}


@pytest.mark.django_db(databases=["default", "crawler"])
def test_the_queue_does_not_judge_the_path_itself(crawler_schema):
    """Same /obituaries/ address, no pipeline record: still reviewed. The
    remedy for a missing record is the pipeline checking it, not a second
    rule here."""
    article = _obit("unrecorded", evidence=None)
    assert _surfaced() == {article.id}


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_name_headline_was_never_reviewed_and_still_is_not(crawler_schema):
    _obit("name", {"content": ["passed away"]}, title="Alice Theresa Kline")
    assert _surfaced() == set()


def test_the_queue_holds_no_path_rule_of_its_own():
    import inspect

    assert "obituar" not in inspect.getsource(q._case_q).lower().split("return (")[-1]
