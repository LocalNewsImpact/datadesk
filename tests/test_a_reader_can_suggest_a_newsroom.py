"""A reader's suggestion to a dataset's source list, through a public link.

It lands in the review queue as proposals and writes nothing to `sources`;
it is taken only from the page the link was made for, after a page view,
past Turnstile and under the day's caps (docs/PUBLIC_SUGGESTIONS.md).
"""

# ruff: noqa: F401, F811 -- fixtures are imported from the module that owns them.

import pytest
from django.test import Client, override_settings

from explorer.models import Dataset, DatasetSource, Source
from review import suggestions
from review.proposals import ChangeProposal
from review.suggestions import SuggestionForm, SuggestionReceipt
from tests.test_outlet_events import editor

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

PAGE = "https://report.example.org/missouri/"
KEYS = {"TURNSTILE_SITE_KEY": "site", "TURNSTILE_SECRET_KEY": "secret"}
#: The real check, kept before the fixture stands in for Cloudflare.
REAL_TURNSTILE = suggestions.turnstile_passed


@pytest.fixture
def form(crawler_schema, editor, monkeypatch):
    mo = Dataset.objects.using("crawler").create(
        id="d-mo", slug="missouri", label="Missouri"
    )
    vt = Dataset.objects.using("crawler").create(
        id="d-vt", slug="vermont", label="Vermont"
    )
    for sid, host, ds in (
        ("s-cedar", "cedarrepublican.com", mo),
        ("s-vt", "vtdigger.org", vt),
    ):
        Source.objects.using("crawler").create(
            id=sid, host=host, host_norm=host, canonical_name=sid, city="Stockton"
        )
        DatasetSource.objects.using("crawler").create(
            id=f"m-{sid}", dataset=ds, source_id=sid
        )
    monkeypatch.setattr(suggestions, "MIN_SECONDS", 0)
    monkeypatch.setattr(suggestions, "turnstile_passed", lambda r, a: r == "ok")
    return SuggestionForm.objects.create(
        dataset="missouri", referrer_url=PAGE, created_by=editor
    )


def _url(form):
    return f"/suggest/{form.uuid}/"


def _open(client, form, referer=PAGE):
    return client.get(_url(form), HTTP_REFERER=referer)


def _send(form, **fields):
    client = Client()
    page = _open(client, form)
    ticket = page.context["ticket"]
    data = {
        "ticket": ticket,
        "host": "https://www.stonecounty.news/about",
        "canonical_name": "StoneCounty.news",
        "submitter_name": "A Reader",
        "submitter_email": "reader@example.org",
        "citation": "https://stonecounty.news/about",
        "cf-turnstile-response": "ok",
        **fields,
    }
    return client.post(_url(form), data, REMOTE_ADDR="10.0.0.1")


@override_settings(**KEYS)
def test_the_form_opens_only_from_its_page(form):
    client = Client()
    assert client.get(_url(form)).status_code == 403
    assert _open(client, form, "https://elsewhere.example.com/").status_code == 403
    assert _open(client, form, "https://report.example.org/other/").status_code == 403
    # Another site is sent only the origin by default; that is enough.
    assert _open(client, form, "https://report.example.org/").status_code == 200
    page = _open(client, form)
    assert page.status_code == 200
    assert page["Content-Security-Policy"] == f"frame-ancestors {PAGE}"
    assert "X-Frame-Options" not in page


@override_settings(**KEYS)
def test_a_new_newsroom_is_a_proposal_not_a_source(form):
    r = _send(form, city="Galena", type="digital native")
    assert r.status_code == 200 and r.context["sent"]
    rows = ChangeProposal.objects.filter(origin="public")
    assert {p.field for p in rows} == {"host", "canonical_name", "city", "type"}
    p = rows.get(field="host")
    assert (p.record_id, p.proposed_value, p.dataset) == (
        "",
        "www.stonecounty.news",
        "missouri",
    )
    assert (p.submitter_name, p.submitter_email) == ("A Reader", "reader@example.org")
    assert len({p.submission for p in rows}) == 1
    assert not Source.objects.using("crawler").filter(host_norm__contains="stonecounty")
    assert SuggestionReceipt.objects.count() == 1


@override_settings(**KEYS)
def test_a_listed_newsroom_is_a_correction_of_what_differs(form):
    _send(
        form,
        host="cedarrepublican.com",
        canonical_name="s-cedar",
        city="El Dorado Springs",
    )
    rows = ChangeProposal.objects.filter(origin="public")
    assert [
        (p.record_id, p.field, p.current_value, p.proposed_value) for p in rows
    ] == [("s-cedar", "city", "Stockton", "El Dorado Springs")]


@override_settings(**KEYS)
def test_a_correction_that_changes_nothing_must_say_what(form):
    r = _send(form, host="cedarrepublican.com", canonical_name="")
    assert r.status_code == 400 and "Say what should change." in r.context["errors"]
    _send(
        form, host="cedarrepublican.com", canonical_name="", detail="It closed in May."
    )
    p = ChangeProposal.objects.get(origin="public")
    assert (p.record_id, p.field, p.detail) == ("s-cedar", "", "It closed in May.")


@override_settings(**KEYS)
def test_a_reader_gives_an_address_and_how_often_it_publishes(form):
    r = _send(form, address="101 Main St.", frequency="weekly")
    assert r.status_code == 200 and r.context["sent"]
    rows = {p.field: p.proposed_value for p in ChangeProposal.objects.all()}
    assert rows["meta.address1"] == "101 Main St."
    assert rows["meta.frequency"] == "weekly"


@override_settings(**KEYS)
def test_an_address_and_a_frequency_correct_a_listed_newsroom(form):
    Source.objects.using("crawler").filter(id="s-cedar").update(
        meta={"address1": "1 Old Rd.", "frequency": "weekly"}
    )
    _send(
        form,
        host="cedarrepublican.com",
        canonical_name="",
        address="26 Public Square",
        frequency="weekly",
    )
    rows = ChangeProposal.objects.filter(origin="public")
    assert [(p.field, p.current_value, p.proposed_value) for p in rows] == [
        ("meta.address1", "1 Old Rd.", "26 Public Square")
    ]


@override_settings(**KEYS)
def test_an_address_or_a_frequency_the_schema_refuses_is_refused(form):
    r = _send(form, address="Main Street", frequency="now and then")
    assert r.status_code == 400
    assert "Give the street address as a number and a street." in r.context["errors"]
    assert "Choose how often it publishes from the list." in r.context["errors"]
    # What was typed is shown again, under the names the form posts.
    assert r.context["values"]["address"] == "Main Street"
    assert not ChangeProposal.objects.exists()


@override_settings(**KEYS)
def test_an_ownership_event_reaches_the_reviewer_with_its_year(form):
    _send(
        form,
        host="cedarrepublican.com",
        canonical_name="",
        event="sold",
        event_year="2024",
        detail="To Carpenter Media Group.",
    )
    p = ChangeProposal.objects.get(origin="public")
    assert (p.record_id, p.field) == ("s-cedar", "")
    assert p.detail == "Ownership event: Sold, 2024. To Carpenter Media Group."


@override_settings(**KEYS)
def test_an_event_alone_is_something_said_about_a_listed_newsroom(form):
    r = _send(form, host="cedarrepublican.com", canonical_name="", event="closed")
    assert r.status_code == 200 and r.context["sent"]
    assert ChangeProposal.objects.get().detail == "Ownership event: Closed."


@override_settings(**KEYS)
def test_an_events_year_is_a_year_and_has_an_event(form):
    r = _send(form, event_year="2024")
    assert "Say which ownership event the year is for." in r.context["errors"]
    r = _send(form, event="sold", event_year="24")
    assert "Give the year of the event as four digits." in r.context["errors"]
    assert r.context["values"]["event"] == "sold"
    r = _send(form, event="dissolved", event_year="2024")
    assert "Choose the ownership event from the list." in r.context["errors"]
    assert not ChangeProposal.objects.exists()


@override_settings(**KEYS)
def test_another_datasets_source_is_reported_not_created(form):
    _send(form, host="vtdigger.org")
    p = ChangeProposal.objects.get(origin="public")
    assert p.record_id == "s-vt" and p.field == "" and "missouri" in p.detail


@override_settings(**KEYS)
def test_the_hidden_field_is_thanked_and_dropped(form):
    r = _send(form, homepage="http://spam.example")
    assert r.status_code == 200 and r.context["sent"]
    assert not ChangeProposal.objects.exists()


@override_settings(**KEYS)
def test_a_post_with_no_page_view_is_refused(form):
    r = Client().post(_url(form), {"host": "x.com", "ticket": "forged"})
    assert r.status_code == 400 and not ChangeProposal.objects.exists()


@override_settings(**KEYS)
def test_a_post_too_soon_after_the_page_is_refused(form, monkeypatch):
    monkeypatch.setattr(suggestions, "MIN_SECONDS", 60)
    assert _send(form).status_code == 400
    assert not ChangeProposal.objects.exists()


@override_settings(**KEYS)
def test_turnstile_must_pass(form):
    r = _send(form, **{"cf-turnstile-response": "bad"})
    assert r.status_code == 400 and not ChangeProposal.objects.exists()


@override_settings(TURNSTILE_SITE_KEY="", TURNSTILE_SECRET_KEY="")
def test_with_no_turnstile_key_the_form_takes_nothing(form, monkeypatch):
    monkeypatch.setattr(suggestions, "turnstile_passed", REAL_TURNSTILE)
    r = _send(form)
    assert not ChangeProposal.objects.exists()
    assert r.context["configured"] is False


@override_settings(**KEYS)
def test_one_address_is_capped_for_the_day(form):
    form.per_address_daily_limit = 2
    form.save()
    for _ in range(2):
        assert _send(form).status_code == 200
    r = _send(form)
    assert r.status_code == 400
    assert SuggestionReceipt.objects.count() == 2


@override_settings(**KEYS)
def test_a_switched_off_link_is_gone(form):
    form.active = False
    form.save()
    assert _open(Client(), form).status_code == 404


@override_settings(**KEYS)
def test_the_queue_names_the_reader(form, editor):
    _send(form)
    client = Client()
    client.force_login(editor)
    page = client.get("/review/proposals/?dataset=missouri")
    assert "A Reader &lt;reader@example.org&gt;, on the public suggestion form" in (
        page.content.decode()
    )


def test_an_editor_makes_a_link(crawler_schema, editor):
    Dataset.objects.using("crawler").create(
        id="d-mo", slug="missouri", label="Missouri"
    )
    client = Client()
    client.force_login(editor)
    r = client.post(
        "/review/suggestion-forms/",
        {"action": "create", "dataset": "missouri", "referrer_url": PAGE},
    )
    assert r.status_code == 302
    made = SuggestionForm.objects.get()
    assert (made.dataset, made.referrer_url, made.daily_limit) == ("missouri", PAGE, 50)
    page = client.get("/review/suggestion-forms/")
    assert f"/suggest/{made.uuid}/" in page.content.decode()
    r = client.post(
        "/review/suggestion-forms/",
        {"action": "create", "dataset": "missouri", "referrer_url": "http://x.org/"},
    )
    assert r.status_code == 400


HEADLINE = "Suggest an update or addition to the State of Missouri News Report"


@override_settings(**KEYS)
def test_a_link_shows_its_own_wording(form):
    form.headline = HEADLINE
    form.intro = "Tell us what the report missed."
    form.thanks = "Received: the report team will read it."
    form.save()
    page = _open(Client(), form).content.decode()
    assert f"<h1>{HEADLINE}</h1>" in page and "what the report missed" in page
    r = _send(form)
    assert "the report team will read it" in r.content.decode()


@override_settings(**KEYS)
def test_with_no_wording_the_defaults_name_the_dataset(form):
    page = _open(Client(), form).content.decode()
    assert "<h1>Suggest a newsroom for Missouri</h1>" in page
    assert suggestions.DEFAULT_INTRO.split(";")[0] in page


@override_settings(**KEYS)
def test_opened_from_elsewhere_it_shows_the_form_and_where_to_send_it(form):
    r = Client().get(_url(form))
    page = r.content.decode()
    assert r.status_code == 403
    assert 'name="host"' in page and "<fieldset disabled" in page
    assert f'href="{PAGE}"' in page
    assert "cf-turnstile" not in page


def test_an_editor_sets_a_links_wording(crawler_schema, editor):
    from audit.models import AuditLogEntry

    made = SuggestionForm.objects.create(
        dataset="missouri", referrer_url=PAGE, created_by=editor
    )
    Dataset.objects.using("crawler").create(
        id="d-mo", slug="missouri", label="Missouri"
    )
    client = Client()
    client.force_login(editor)
    r = client.post(
        "/review/suggestion-forms/",
        {"action": "wording", "uuid": str(made.uuid), "headline": HEADLINE},
    )
    assert r.status_code == 302
    made.refresh_from_db()
    assert (made.headline, made.intro) == (HEADLINE, "")
    entry = AuditLogEntry.objects.get(action="suggestion_form:wording")
    assert entry.after["headline"] == HEADLINE and entry.before["headline"] == ""


@override_settings(**KEYS)
def test_a_link_that_opens_directly_needs_no_referring_page(form):
    """A PDF link or a QR code sends no Referer; the other checks still hold."""
    form.direct_visits = True
    form.save()
    client = Client()
    page = client.get(_url(form))
    assert page.status_code == 200
    assert "<fieldset disabled" not in page.content.decode()
    assert page["Content-Security-Policy"] == f"frame-ancestors {PAGE}"
    data = {
        "ticket": page.context["ticket"],
        "host": "stonecounty.news",
        "canonical_name": "StoneCounty.news",
        "submitter_name": "A Reader",
        "submitter_email": "reader@example.org",
        "citation": "https://stonecounty.news/about",
    }
    refused = client.post(_url(form), data, REMOTE_ADDR="10.0.0.1")
    assert "did not pass" in refused.content.decode()
    sent = client.post(
        _url(form), {**data, "cf-turnstile-response": "ok"}, REMOTE_ADDR="10.0.0.1"
    )
    assert sent.context["sent"]
    assert client.post(_url(form), {**data, "ticket": ""}).status_code == 400


def test_an_editor_lets_a_link_open_directly(crawler_schema, editor):
    from audit.models import AuditLogEntry

    Dataset.objects.using("crawler").create(
        id="d-mo", slug="missouri", label="Missouri"
    )
    client = Client()
    client.force_login(editor)
    client.post(
        "/review/suggestion-forms/",
        {
            "action": "create",
            "dataset": "missouri",
            "referrer_url": PAGE,
            "direct_visits": "1",
        },
    )
    made = SuggestionForm.objects.get()
    assert made.direct_visits
    for action, expected in (("direct_off", False), ("direct_on", True)):
        r = client.post(
            "/review/suggestion-forms/", {"action": action, "uuid": str(made.uuid)}
        )
        assert r.status_code == 302
        made.refresh_from_db()
        assert made.direct_visits is expected
    entries = AuditLogEntry.objects.filter(action="suggestion_form:direct_visits")
    assert sorted(e.after["direct_visits"] for e in entries) == [False, True]
