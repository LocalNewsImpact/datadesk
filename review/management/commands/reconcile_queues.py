"""Make the records agree with what reviewers said about them.

Reports by default. `--apply` is required to write anything, because the
first run of this retracts 159 articles that are currently published as
local news, and a command that does that when somebody meant to look at
it is a command that gets run once and then distrusted.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from review import nightly, reconcile


class Command(BaseCommand):
    help = "Reconcile review dispositions with pipeline state"

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Carry out the plan. Without it, nothing is written.",
        )
        parser.add_argument(
            "--actor",
            help=(
                "Email of the user the audit entries are recorded against. "
                "Required with --apply: an audited write path with no actor "
                "records a change nobody made."
            ),
        )

        parser.add_argument(
            "--release",
            metavar="DATASET",
            help=(
                "Also release records parked before 2026-12-10 -- stories a "
                "person ruled a story that the gate held, and garbage bodies "
                "owed a fetch -- for this dataset (slug) only. Needs --since "
                "and --until. Never part of the nightly run."
            ),
        )
        parser.add_argument("--since", help="First publish date, YYYY-MM-DD.")
        parser.add_argument("--until", help="Last publish date, YYYY-MM-DD, included.")

    def _window(self, options):
        import datetime as dt

        from django.utils import timezone

        from explorer.models import Dataset

        slug = options.get("release")
        if not slug:
            return None
        if not (options.get("since") and options.get("until")):
            raise CommandError("--release needs --since and --until.")
        dataset = Dataset.objects.filter(slug=slug).first()
        if dataset is None:
            raise CommandError(f"No dataset {slug!r}.")
        try:
            since = dt.date.fromisoformat(options["since"])
            until = dt.date.fromisoformat(options["until"])
        except ValueError as e:
            raise CommandError(f"Dates are YYYY-MM-DD: {e}") from e
        start = timezone.make_aware(dt.datetime.combine(since, dt.time()))
        end = timezone.make_aware(
            dt.datetime.combine(until + dt.timedelta(days=1), dt.time())
        )
        return reconcile.Window(dataset.id, start, end)

    def handle(self, *args, **options):
        # BEFORE the plan, not after. A run with nothing to do used to
        # return early and never reach this check, so a schedule whose
        # actor was wrong looked healthy on every quiet night and failed
        # only once there was work -- which is the night you would rather
        # it did not.
        actor = None
        if options["apply"]:
            actor = self._actor(options.get("actor"))

        # The rows this run is responsible for (Admin, Nightly
        # reconciliation). A failure anywhere below is written on each of
        # them, so a row never shows last night's clean result for a run
        # that did not finish.
        rows = nightly.active_rows()
        try:
            self._run(options, actor, rows)
        except DatabaseError as e:
            if actor is not None:
                nightly.record_failure(rows, f"the run failed: {e}")
            raise CommandError(f"The run failed and wrote nothing further: {e}") from e

    def _run(self, options, actor, rows):
        if actor is not None:
            for slug in nightly.switch_off_where_the_end_passed(actor):
                self.stdout.write(f"{slug}: planned end passed, collection off")
            for row in nightly.reopen_on_a_new_ruling(actor):
                self.stdout.write(f"reopened: {row}")
            rows = nightly.active_rows()

        windows = {row.pk: nightly.window_of(row) for row in rows}
        plan = reconcile.build_plan(
            release=self._window(options),
            windows=[w for w in windows.values() if w is not None],
        )
        self._reconcile(options, actor, plan)
        self._check_the_rows(options, actor, rows, windows, plan)

    def _check_the_rows(self, options, actor, rows, windows, plan):
        """The dead-end check, for each Active row and nothing else."""
        if not rows:
            return
        spoken_for = frozenset(
            c.pk for c in [*plan.changes, *plan.repairs] if c.model == "article"
        )
        results = []
        self.stdout.write("")
        self.stdout.write("Nightly reconciliation:")
        for row in rows:
            window = windows[row.pk]
            if window is None:
                self.stdout.write(f"  {row}: its dataset no longer exists; skipped")
                if actor is not None:
                    nightly.record_failure([row], "its dataset no longer exists")
                continue
            found = nightly.check(window, spoken_for)
            results.append((row, found))
            self.stdout.write(
                f"  {row}: {found.open} open, {found.dead_ends} with nobody"
                + (f" ({nightly.note_of(found)})" if nightly.note_of(found) else "")
            )
            for article_id, status, why in found.reported[:20]:
                self.stdout.write(f"      {article_id}  {status}: {why}")
            if len(found.reported) > 20:
                self.stdout.write(f"      ... and {len(found.reported) - 20} more")
        if actor is None:
            return
        asked = nightly.apply([found for _, found in results], actor)
        for row, found in results:
            nightly.record(row, found, actor, note=nightly.note_of(found))
        if asked:
            self.stdout.write(self.style.SUCCESS(f"{asked} work items written"))

    def _reconcile(self, options, actor, plan):

        # A plan of rework rows alone is work (plan item V3): a disposition
        # that owes a stage and moves nothing is a repair, and returning here
        # wrote none of them.
        if not plan.changes and not plan.skipped and not plan.rework:
            self.stdout.write("Nothing to reconcile.")
            return

        self.stdout.write(f"{len(plan.changes)} changes:")
        for rule, count in plan.by_rule().items():
            self.stdout.write(f"  {count:5d}  {rule}")

        retracted = plan.retracted()
        if retracted:
            # Said separately and loudly. Everything else here is
            # ordinary processing; this is a story ceasing to be
            # published as local news.
            self.stdout.write("")
            self.stdout.write(
                self.style.WARNING(
                    f"{len(retracted)} articles leave BigQuery "
                    "(they stop being published as local news)"
                )
            )

        if plan.rework:
            # What housekeeping will pick up tonight. Said here because
            # the number is the answer to "did the run schedule
            # anything": a change with no rework row moves a status that
            # no stage is coming for.
            self.stdout.write("")
            by_stage = {}
            for row in plan.rework:
                by_stage[row.stage] = by_stage.get(row.stage, 0) + 1
            self.stdout.write(f"{len(plan.rework)} records owe a crawler stage:")
            for stage, count in sorted(by_stage.items()):
                self.stdout.write(f"  {count:5d}  {stage}")

        if plan.skipped:
            self.stdout.write("")
            self.stdout.write(f"{len(plan.skipped)} skipped:")
            for pk, why in plan.skipped[:10]:
                self.stdout.write(f"  {pk}  {why}")
            if len(plan.skipped) > 10:
                self.stdout.write(f"  ... and {len(plan.skipped) - 10} more")

        if not options["apply"]:
            self.stdout.write("")
            self.stdout.write("Nothing written. Pass --apply to carry this out.")
            return

        written = reconcile.apply_plan(plan, actor)
        self.stdout.write("")
        for rule, model, after, count, entry in written:
            self.stdout.write(
                f"  {count:5d}  {model} -> {after}  ({rule})  audit {entry}"
            )
        self.stdout.write(
            self.style.SUCCESS(f"{sum(w[3] for w in written)} rows reconciled")
        )

    def _actor(self, email):
        """The user every change is recorded against.

        An audited write with no writer records a change nobody made. On
        a schedule there is no person, so the job names its own service
        account and `review/migrations/0020` creates that account --
        inactive, so it is a name in an audit trail rather than a login.
        """
        from django.contrib.auth.models import User

        if not email:
            raise CommandError("--apply needs --actor: an audited write needs a writer")
        actor = User.objects.filter(email=email).first()
        if actor is None:
            raise CommandError(
                f"no user with email {email}. A scheduled run names its "
                "service account, which review/migrations/0020 creates."
            )
        return actor
