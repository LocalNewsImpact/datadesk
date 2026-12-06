"""An obituary the publisher filed under /obituaries/ is not sent to review.

2026-12-06. The "Obituaries that read as stories" case surfaces an obituary
whose headline is a sentence. "Death notices for Jan. 10, 2026" (Columbia
Missourian) and "St. Louis obituaries for February 11" (Post-Dispatch) are
sentences, and both pages are at /obituaries/. 217 of the 498 Missouri
obituaries the case surfaced sat under such a path.
"""

import pytest

from review import queue as q

SENTENCE = "Death notices for Jan. 10, 2026"


def _obit(key, url, title=SENTENCE):
    from explorer.models import Article, CandidateLink

    link = CandidateLink.objects.create(id=f"cl-{key}", url=url)
    return Article.objects.create(
        id=f"a-{key}",
        candidate_link=link,
        url=url,
        status="obituary",
        wire_check_status="complete",
        title=title,
    )


def _surfaced():
    return set(
        q.base_queryset_unscoped()
        .filter(q._case_q(q.DOUBTED_CONTENT_TYPE))
        .values_list("id", flat=True)
    )


@pytest.mark.django_db(databases=["default", "crawler"])
@pytest.mark.parametrize(
    "url",
    [
        "https://www.columbiamissourian.com/obituaries/death-notices-for-jan-10-2026/article_58e8.html",
        "https://www.stltoday.com/news/local/obituaries/collection_eaeb1d40.html",
        "https://thesalemnewsonline.com/obituaries/article_7f749c78.html",
        "https://example.com/obituary/john-doe/",
        "https://example.com/obits/2026/03/john-doe",
        "https://example.com/Death-Notices/march-3/",
        "https://example.com/obituaries-news/john-doe/",
    ],
)
def test_the_publishers_own_obituary_section_settles_it(crawler_schema, url):
    _obit("in-section", url)
    assert _surfaced() == set(), url


@pytest.mark.django_db(databases=["default", "crawler"])
@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/news/local/former-fire-captain-funeral-set/",
        "https://example.com/news/paper-changes-its-obituary-policy/",
        "https://example.com/news/obituaries.html",
    ],
)
def test_a_sentence_headline_anywhere_else_is_still_reviewed(crawler_schema, url):
    """The slug mentioning obituaries is not the section."""
    article = _obit("elsewhere", url, title="Funeral set for former fire captain")
    assert _surfaced() == {article.id}, url


@pytest.mark.django_db(databases=["default", "crawler"])
def test_a_name_headline_was_never_reviewed_and_still_is_not(crawler_schema):
    _obit("name", "https://example.com/news/alice-kline/", title="Alice Theresa Kline")
    assert _surfaced() == set()
