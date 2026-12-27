"""Freezing a codebook that renames a category moves the cache stamp.

A CIN label is stored as the model's class name and printed as the latest
frozen codebook names it. On 2026-12-27 "Civic Life" -> "Community Life"
reached the visuals, and every re-pinned CIN chart still said "Civic Life":
the answers were counted before the deploy and none of the stamp's seven
parts moved, so the keys held for the full seven days.
"""

import pytest

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


def _version():
    from django.core.cache import cache

    from visuals.corpus import corpus_version

    cache.delete("corpus.version")
    return corpus_version()


def test_a_renamed_category_changes_the_stamp(crawler_schema):
    from review.classification import CodebookSettings

    before = _version()
    draft = CodebookSettings.load()
    draft.display_names = {"Civic Life": "Community Life"}
    draft.save()
    draft.freeze("V2.0")
    assert _version() != before


def test_the_stamp_holds_while_the_names_do(crawler_schema):
    assert _version() == _version()
