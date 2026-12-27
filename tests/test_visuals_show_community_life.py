"""Visuals name CIN categories as the codebook shows them.

Codebook V2 renamed category 8 from Civic Life to Community Life. The stored
label is the model's class name and stays "Civic Life"; the codebook's
display names carry the mapping. Coders saw the new name, while every chart,
table and CSV built from the corpus still printed the old one.
"""

import datetime as dt
import json

import pytest

from accounts.access import ALL_SCOPES
from explorer.models import Article, CandidateLink, Dataset, DatasetSource, Source
from tests.chart_runtime import value

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


@pytest.fixture
def corpus(crawler_schema):
    dataset = Dataset.objects.create(id="d1", slug="mizzou", label="Missouri")
    source = Source.objects.create(id="s1", host="a.example", host_norm="a.example")
    DatasetSource.objects.create(id="ds1", dataset=dataset, source=source)
    for i, label in enumerate(["Civic Life", "Civic Life", "Sports"]):
        link = CandidateLink.objects.create(
            id=f"cl{i}", url=f"https://a.example/{i}", source=source, dataset_id="d1"
        )
        Article.objects.create(
            id=f"a{i}",
            candidate_link=link,
            dataset_id="d1",
            url=link.url,
            status="enriched",
            primary_label=label,
            alternate_label="Civic Life" if label == "Sports" else None,
            publish_date=dt.datetime(2026, 3, 10, tzinfo=dt.UTC),
            created_at=dt.datetime(2026, 3, 10, tzinfo=dt.UTC),
        )
    return dataset


@pytest.fixture
def v2():
    from review.classification import CodebookSettings

    draft = CodebookSettings.load()
    draft.display_names = {"Civic Life": "Community Life"}
    draft.save()
    return draft.freeze("V2.0")


def _counts(dimension, **extra):
    from visuals.corpus import DIMENSIONS, run_spec

    spec = {"dimensions": [dimension], "measure": "articles", **extra}
    rows, _meta = run_spec(spec, ALL_SCOPES)
    label = DIMENSIONS[dimension]["label"]
    return {r[label]: r["Articles"] for r in rows}


def test_a_chart_shows_community_life(corpus, v2):
    assert _counts("cin_primary") == {"Community Life": 2, "Sports": 1}


def test_the_alternate_label_is_shown_the_same_way(corpus, v2):
    assert _counts("cin_alternate") == {"Community Life": 1}


def test_a_filter_by_either_name_finds_the_same_stories(corpus, v2):
    """A spec saved before the rename asks for Civic Life."""
    assert _counts("cin_primary", cin="Civic Life") == {"Community Life": 2}
    assert _counts("cin_primary", cin="Community Life") == {"Community Life": 2}


def test_without_a_renaming_codebook_the_stored_name_stands(corpus):
    assert _counts("cin_primary") == {"Civic Life": 2, "Sports": 1}


def test_the_stored_label_is_untouched(corpus, v2):
    _counts("cin_primary")
    assert Article.objects.filter(primary_label="Civic Life").count() == 2


def test_an_old_snapshot_reads_as_community_life_in_a_chart():
    rows = [{"need": "Civic Life", "n": 3}, {"need": "Sports", "n": 1}]
    out = value(
        f"T.renamedRows({json.dumps(rows)}, ['need'], "
        "T.taxonomy('cin', T.theme('datadesk')))",
        libs=(),
    )
    assert [r["need"] for r in out] == ["Community Life", "Sports"]


def test_the_cin_colours_list_community_life():
    order = value("T.taxonomy('cin', T.theme('datadesk')).order", libs=())
    assert "Community Life" in order and "Civic Life" not in order


def test_console_tables_print_the_codebook_name(v2):
    from explorer.templatetags.datadesk import cin_name

    assert cin_name("Civic Life") == "Community Life"
    assert cin_name("Sports") == "Sports"
    assert cin_name(None) is None


def test_the_label_menu_shows_the_new_name_and_filters_by_the_stored_one():
    from pathlib import Path

    menu = Path("templates/explorer/articles.html").read_text()
    assert '<option value="{{ s }}"' in menu
    assert "{{ s|cin_name }}</option>" in menu
