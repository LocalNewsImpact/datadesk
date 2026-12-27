"""Newsroom type groups stories the way the report's Table 6 does.

The State of Local News in Missouri compares daily print, less-than-daily
print, television, radio and digital-only newsrooms. The corpus offered the
directory's type and frequency as two separate fields, so no visual could
draw one bar per kind: a CIN composition by newsroom type needed the five as
one grouping.
"""

import datetime as dt

import pytest

from accounts.access import ALL_SCOPES
from explorer.models import Article, CandidateLink, Dataset, DatasetSource, Source

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

ROOMS = [
    # (key, type as the directory spells it, frequency, stories)
    ("daily", "print_native", "Daily", 3),
    ("weekly", "print native", "weekly", 2),
    ("nofreq", "newspaper", None, 1),
    ("tv", "video_broadcast", None, 4),
    ("radio", "audio broadcast", None, 1),
    ("web", "digital native", "continuous", 2),
    ("vague", "broadcast", None, 1),
]


@pytest.fixture
def corpus(crawler_schema):
    dataset = Dataset.objects.create(id="d1", slug="mizzou", label="Missouri")
    n = 0
    for i, (key, kind, frequency, stories) in enumerate(ROOMS):
        source = Source.objects.create(
            id=f"s{i}",
            host=f"{key}.example",
            host_norm=f"{key}.example",
            canonical_name=key,
            type=kind,
            meta={"frequency": frequency} if frequency else {},
        )
        DatasetSource.objects.create(id=f"ds{i}", dataset=dataset, source=source)
        for _ in range(stories):
            link = CandidateLink.objects.create(
                id=f"cl{n}",
                url=f"https://{key}.example/{n}",
                source=source,
                dataset_id="d1",
            )
            Article.objects.create(
                id=f"a{n}",
                candidate_link=link,
                dataset_id="d1",
                url=link.url,
                status="enriched",
                publish_date=dt.datetime(2026, 3, 10, tzinfo=dt.UTC),
                created_at=dt.datetime(2026, 3, 10, tzinfo=dt.UTC),
            )
            n += 1
    return dataset


def _counts():
    from visuals.corpus import run_spec

    rows, _meta = run_spec(
        {"dimensions": ["newsroom_type"], "measure": "articles"}, ALL_SCOPES
    )
    return {r["Newsroom type"]: r["Articles"] for r in rows}


def test_the_five_kinds_and_their_stories(corpus):
    counts = _counts()
    assert counts["Print (daily)"] == 3
    assert counts["Television"] == 4
    assert counts["Radio"] == 1
    assert counts["Digital only"] == 2


def test_print_without_a_daily_frequency_is_less_than_daily(corpus):
    """Weekly, and a newspaper with no frequency recorded, as Table 6 counts them."""
    assert _counts()["Print (less than daily)"] == 3


def test_broadcast_not_said_which_is_in_no_kind(corpus):
    """The one "broadcast" story is not guessed into Television or Radio."""
    counts = _counts()
    assert set(counts) == {
        "Print (daily)",
        "Print (less than daily)",
        "Television",
        "Radio",
        "Digital only",
    }
    assert sum(counts.values()) == sum(r[3] for r in ROOMS) - 1
