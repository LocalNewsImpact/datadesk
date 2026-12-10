"""Switching a dataset's collection on opens its row in Nightly
reconciliation, and needs the day collection ends.

Datadesk is the control plane: collection is switched on and off here, by
a person, and never by a pull request (decided 2026-12-10). The row is how
the nightly run knows which stories it is then responsible for.
"""

import datetime as dt
from io import StringIO

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from accounts.models import DATADESK, Grant
from audit.models import AuditLogEntry
from explorer.models import Dataset
from review.models import NightlyReconciliation as Row

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])

URL = "/manage/datasets/missouri/"
ACTOR = "datadesk-run@lnic-datadesk.iam.gserviceaccount.com"


@pytest.fixture
def admin(client):
    user = User.objects.create_user("boss", email="boss@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="", role="admin")
    client.force_login(user)
    return user


@pytest.fixture
def dataset(crawler_schema):
    return Dataset.objects.create(
        id="d1", slug="missouri", label="Missouri", meta={}, cron_enabled=False
    )


def today():
    return timezone.localdate()


def switch(client, on, until=None):
    form = {"form": "fields", "name": "Missouri"}
    if on:
        form["cron_enabled"] = "1"
    if until is not None:
        form["collect_until"] = str(until)
    return client.post(URL, form)


def is_on():
    return Dataset.objects.get(slug="missouri").cron_enabled


# --- golden path --------------------------------------------------------------


def test_switching_on_opens_one_row_from_seven_days_back(client, admin, dataset):
    """Discovery looks back seven days, so the stories of a collection
    switched on today start seven days ago."""
    until = today() + dt.timedelta(days=7)
    switch(client, True, until)

    assert is_on()
    row = Row.objects.get()
    assert row.dataset_slug == "missouri"
    assert row.stories_from == today() - dt.timedelta(days=7)
    assert row.stories_until == row.collecting_until == until
    assert (row.state, row.opened_by) == (Row.ACTIVE, Row.SWITCH)
    assert AuditLogEntry.objects.filter(action="reconciliation:open").count() == 1


def test_switching_off_ends_the_row_today(client, admin, dataset):
    switch(client, True, today() + dt.timedelta(days=30))
    switch(client, False)

    assert not is_on()
    row = Row.objects.get()
    assert row.collecting_until == row.stories_until == today()
    assert row.state == Row.ACTIVE
    assert AuditLogEntry.objects.filter(action="reconciliation:close").count() == 1


def test_the_page_lists_the_rows(client, admin, dataset):
    switch(client, True, today() + dt.timedelta(days=7))
    page = client.get("/review/nightly-reconciliation/")
    assert page.status_code == 200
    assert b"missouri" in page.content and b"collecting" in page.content


def test_a_person_freezes_a_row_and_makes_it_active_again(client, admin, dataset):
    switch(client, True, today() + dt.timedelta(days=7))
    row = Row.objects.get()
    client.post("/review/nightly-reconciliation/", {"row": row.pk, "state": Row.FROZEN})
    row.refresh_from_db()
    assert row.state == Row.FROZEN
    client.post("/review/nightly-reconciliation/", {"row": row.pk, "state": Row.ACTIVE})
    row.refresh_from_db()
    assert row.state == Row.ACTIVE
    assert AuditLogEntry.objects.filter(action="reconciliation:state").count() == 2


def test_a_past_collection_gets_its_row_by_command(admin, dataset):
    args = [
        "add_reconciliation_window",
        "--dataset=missouri",
        "--since=2026-03-01",
        "--until=2026-03-31",
        f"--actor={admin.email}",
    ]
    call_command(*args, stdout=StringIO())
    call_command(*args, stdout=StringIO())

    row = Row.objects.get()
    assert (row.stories_from, row.stories_until) == (
        dt.date(2026, 3, 1),
        dt.date(2026, 3, 31),
    )
    assert row.opened_by == Row.BY_HAND
    assert row.collecting_until == dt.date(2026, 3, 31)
    assert not is_on()


# --- error paths --------------------------------------------------------------


def test_switching_on_without_an_end_date_is_refused(client, admin, dataset):
    """Nothing is left running with no end."""
    switch(client, True)
    assert not is_on()
    assert not Row.objects.exists()
    assert b"needs an end date" in client.get(URL).content


def test_an_end_date_already_passed_is_refused(client, admin, dataset):
    switch(client, True, today() - dt.timedelta(days=1))
    assert not is_on()
    assert not Row.objects.exists()


def test_the_form_posted_twice_opens_one_row(client, admin, dataset):
    until = today() + dt.timedelta(days=7)
    switch(client, True, until)
    switch(client, True, until)
    assert Row.objects.count() == 1


def test_switching_off_with_no_open_row_is_not_an_error(client, admin, dataset):
    Dataset.objects.filter(slug="missouri").update(cron_enabled=True)
    assert switch(client, False).status_code == 302
    assert not is_on()
    assert not Row.objects.exists()


def test_a_dataset_write_that_fails_leaves_no_row(client, admin, dataset, monkeypatch):
    """Both or neither: a row with collection still off would have the
    nightly run watching for stories that will never arrive."""
    from datasets import views

    def refused(*args, **kwargs):
        raise RuntimeError("the crawler database refused the write")

    monkeypatch.setattr(views, "audited_update", refused)
    with pytest.raises(RuntimeError):
        switch(client, True, today() + dt.timedelta(days=7))
    assert not is_on()
    assert not Row.objects.exists()
    assert not AuditLogEntry.objects.filter(action="reconciliation:open").exists()


def test_a_reviewer_cannot_switch_collection_on(client, dataset):
    user = User.objects.create_user("rev", email="rev@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="missouri", role="reviewer")
    client.force_login(user)
    response = switch(client, True, today() + dt.timedelta(days=7))
    assert response.status_code in (403, 404)
    assert not is_on()
    assert not Row.objects.exists()


def test_only_an_admin_reaches_the_page(client, dataset):
    user = User.objects.create_user("ed", email="ed@localnewsimpact.org")
    Grant.objects.create(user=user, app=DATADESK, scope="missouri", role="editor")
    client.force_login(user)
    assert client.get("/review/nightly-reconciliation/").status_code == 403


def test_a_switch_left_on_past_its_end_is_switched_off_that_night(
    client, admin, dataset
):
    User.objects.get_or_create(
        email=ACTOR, defaults={"username": "nightly-reconciliation"}
    )
    switch(client, True, today() + dt.timedelta(days=7))
    Row.objects.update(
        collecting_until=today() - dt.timedelta(days=1),
        stories_until=today() - dt.timedelta(days=1),
    )
    out = StringIO()
    call_command("reconcile_queues", "--apply", "--actor", ACTOR, stdout=out)
    assert not is_on()
    assert "planned end passed" in out.getvalue()


def test_a_switch_on_before_the_table_existed_is_left_alone(client, admin, dataset):
    """No row says when it was to end, so the run does not end it."""
    User.objects.get_or_create(
        email=ACTOR, defaults={"username": "nightly-reconciliation"}
    )
    Dataset.objects.filter(slug="missouri").update(cron_enabled=True)
    call_command("reconcile_queues", "--apply", "--actor", ACTOR, stdout=StringIO())
    assert is_on()


def test_the_command_refuses_a_dataset_that_does_not_exist(admin, dataset):
    with pytest.raises(CommandError, match="No dataset"):
        call_command(
            "add_reconciliation_window",
            "--dataset=nowhere",
            "--since=2026-03-01",
            "--until=2026-03-31",
            f"--actor={admin.email}",
            stdout=StringIO(),
        )
