"""The extraction queue opens ordered by publisher and can be re-ordered.

2026-12-06. The queue opened longest-first. A reviewer rules on a publisher's
recurring problem -- a widget credit read as a byline, a syndication line, a
paywall -- and length scattered those rows across every page. The order is now
publisher by default, with date, headline, byline and length on request.
"""

import datetime as dt

import pytest
from django.contrib.auth.models import User

from accounts.models import DATADESK, Grant
from explorer.models import Article, CandidateLink, Dataset, DatasetSource, Source
from review import queue as q

UTC = dt.UTC


@pytest.fixture
def reviewer(db):
    user = User.objects.create_user("ed", email="ed@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="", role="editor")
    return user


@pytest.fixture
def rows(crawler_schema):
    dataset = Dataset.objects.create(id="d1", slug="missouri", label="Missouri")
    made = {}
    for sid, name in (("s1", "Tribune"), ("s2", "Advertiser"), ("s3", "Herald")):
        source = Source.objects.create(
            id=sid,
            host=f"{name.lower()}.example",
            host_norm=f"{name.lower()}.example",
            canonical_name=name,
        )
        DatasetSource.objects.create(id=f"ds-{sid}", dataset=dataset, source=source)
        made[name] = source

    def story(key, source, title, author, day, length):
        link = CandidateLink.objects.create(
            id=f"cl-{key}",
            url=f"https://x.example/{key}",
            source=made[source],
            dataset_id=dataset.id,
        )
        return Article.objects.create(
            id=key,
            candidate_link=link,
            status="not_article",
            wire_check_status="complete",
            title=title,
            author=author,
            publish_date=dt.datetime(2026, 3, day, tzinfo=UTC) if day else None,
            created_at=dt.datetime(2026, 3, 28, tzinfo=UTC),
            text="y" * length,
        )

    story("t-old", "Tribune", "Zoning vote delayed", "Ann Lee", 2, 2600)
    story("t-new", "Tribune", "Bridge reopens", "Cal Ruiz", 20, 2100)
    story("a-one", "Advertiser", "Council names clerk", None, 10, 3000)
    story("h-one", "Herald", "Aldermen meet", "Bo Diaz", None, 2400)
    return dataset


def _ids(params, user):
    return [a.id for a in q.queued({"all": "1", "days": "all", **params}, user)]


@pytest.mark.django_db(databases=["default", "crawler"])
def test_it_opens_by_publisher_newest_first_within_each(rows, reviewer):
    assert _ids({}, reviewer) == ["a-one", "h-one", "t-new", "t-old"]


@pytest.mark.django_db(databases=["default", "crawler"])
@pytest.mark.parametrize(
    "sort,expected",
    [
        ("publisher", ["a-one", "h-one", "t-new", "t-old"]),
        ("date", ["t-new", "a-one", "t-old", "h-one"]),
        ("date_asc", ["t-old", "a-one", "t-new", "h-one"]),
        ("headline", ["h-one", "t-new", "a-one", "t-old"]),
        ("byline", ["t-old", "h-one", "t-new", "a-one"]),
        ("length", ["a-one", "t-old", "h-one", "t-new"]),
    ],
)
def test_each_order_that_can_be_asked_for(rows, reviewer, sort, expected):
    """An undated story and a story with no byline come last, whichever way
    the column runs."""
    assert _ids({"sort": sort}, reviewer) == expected


@pytest.mark.django_db(databases=["default", "crawler"])
def test_an_order_nobody_declared_is_the_default(rows, reviewer):
    assert _ids({"sort": "text; drop table"}, reviewer) == _ids({}, reviewer)
    assert q.sort_of({"sort": "nonsense"}) == q.DEFAULT_SORT == "publisher"


def test_the_four_orders_asked_for_are_offered():
    offered = {key for key, _label, _fields in q.SORTS}
    assert {"publisher", "date", "headline", "byline"} <= offered


def test_every_order_ends_on_the_id_so_pages_do_not_shuffle():
    for _key, _label, fields in q.SORTS:
        assert fields[-1] == "id"


def test_choosing_an_order_is_not_asking_for_a_particular_set():
    """`sort` must not switch off the default narrowing: it is on every
    request once chosen."""
    assert "sort" not in q._EXPLICIT


@pytest.mark.django_db(databases=["default", "crawler"])
def test_the_page_offers_the_choice_and_keeps_it(client, reviewer, rows):
    client.force_login(reviewer)
    asked = {"all": "1", "days": "all", "sort": "headline"}
    response = client.get("/review/queue/", asked)
    html = response.content.decode()
    assert '<select name="sort">' in html
    assert '<option value="headline" selected>' in html
    assert html.index("Aldermen meet") < html.index("Bridge reopens")
