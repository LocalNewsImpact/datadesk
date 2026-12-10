"""Add a Nightly Reconciliation row for a collection already made.

Switching a dataset's collection on opens its row. A collection made
before that switch wrote rows -- Mizzou, March 2026 -- has no such event,
and this adds its row by hand:

    manage.py add_reconciliation_window --dataset mizzou \\
        --since 2026-03-01 --until 2026-03-31 --actor someone@example.org
"""

import datetime as dt

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from review import nightly


class Command(BaseCommand):
    help = "Add a Nightly Reconciliation row for a past collection"

    def add_arguments(self, parser):
        parser.add_argument("--dataset", required=True, help="Dataset slug.")
        parser.add_argument("--since", required=True, help="First story date.")
        parser.add_argument("--until", required=True, help="Last story date.")
        parser.add_argument(
            "--collecting-until",
            help="The last day collection ran. Defaults to --until.",
        )
        parser.add_argument("--actor", required=True, help="Email of who adds it.")

    def handle(self, *args, **options):
        actor = User.objects.filter(email=options["actor"]).first()
        if actor is None:
            raise CommandError(f"no user with email {options['actor']}")
        try:
            since = dt.date.fromisoformat(options["since"])
            until = dt.date.fromisoformat(options["until"])
            collecting = options.get("collecting_until")
            collecting = dt.date.fromisoformat(collecting) if collecting else None
        except ValueError as e:
            raise CommandError(f"Dates are YYYY-MM-DD: {e}") from e
        try:
            row, made = nightly.add_by_hand(
                options["dataset"], since, until, actor, collecting
            )
        except nightly.Refused as e:
            raise CommandError(str(e)) from e
        self.stdout.write(f"{'Added' if made else 'Already there'}: {row}")
