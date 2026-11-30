"""Load the local news landscape study map and, when asked, publish it.

The map is a hand-authored visual (templates/visuals/renderers/
local_news_study_map.html) over a reviewed list of studies kept in the
repository, visuals/data/local_news_study_map.json: which studies examine
one US city, county, group of counties or state, and which places each
covers. The list changes when somebody reviews a new study, so it is data
in a file under review rather than a query.

Running it twice changes nothing: a new snapshot is taken only when the
file differs from the latest one. Publishing is a separate flag because it
moves what an embed serves (SCOPE.md's embed-stability rule), which a load
alone must not do.
"""

import json
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from accounts.access import is_application_admin
from accounts.decorators import APP
from visuals.models import INLINE, Visual
from visuals.services import publish, record_snapshot

SLUG = "local-news-landscape-studies"
TEMPLATE = "local_news_study_map"
DATA = Path(__file__).resolve().parents[2] / "data" / "local_news_study_map.json"
CONFIG = {
    "title": "Where local news landscape studies have been done",
    "subtitle": (
        "Studies collected by the LNIC that examine the news and information "
        "ecosystem of a specific US city, county, group of counties or state. "
        "Each study is counted once in every place it covers."
    ),
    "note": "LNIC review of local news landscape studies",
    "theme": "lnic",
}


class Command(BaseCommand):
    help = "Create or update the local news landscape study map from its data file."

    def add_arguments(self, parser):
        parser.add_argument(
            "--actor",
            required=True,
            help="Email of the admin account the load is recorded against.",
        )
        parser.add_argument(
            "--file", default=str(DATA), help="The study list to load (JSON)."
        )
        parser.add_argument(
            "--publish",
            action="store_true",
            help="Also pin the latest snapshot, which is what embeds serve.",
        )

    def handle(self, *args, **options):
        actor = self._actor(options["actor"])
        data = self._read(options["file"])

        visual, created = Visual.objects.get_or_create(
            slug=SLUG,
            defaults={
                "title": CONFIG["title"],
                "source_kind": INLINE,
                "template": TEMPLATE,
                "config": dict(CONFIG),
                "created_by": actor,
            },
        )
        if not created and visual.config != CONFIG:
            visual.config = dict(CONFIG)
            visual.save(update_fields=["config", "updated_at"])

        latest = visual.snapshots.order_by("-version").first()
        if latest is None or latest.data != data:
            latest = record_snapshot(
                visual, actor, data, note=f"loaded {Path(options['file']).name}"
            )
            self.stdout.write(f"{SLUG}: snapshot v{latest.version}")
        else:
            self.stdout.write(f"{SLUG}: unchanged at v{latest.version}")

        if options["publish"]:
            publish(visual, actor)
            self.stdout.write(f"{SLUG}: published at v{latest.version}")
        self.stdout.write(f"uuid {visual.uuid}")

    def _read(self, name):
        try:
            data = json.loads(Path(name).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CommandError(f"Cannot read {name}: {exc}") from exc
        if not data.get("places") or not data.get("studies"):
            raise CommandError(f"{name} needs both places and studies.")
        known = {s["id"] for s in data["studies"]}
        for place in data["places"]:
            missing = [i for i in place["studies"] if i not in known]
            if missing:
                raise CommandError(
                    f"{place['name']} names studies that are not listed: {missing}"
                )
            if place["count"] != len(place["studies"]):
                raise CommandError(f"{place['name']}: count does not match its studies")
        return data

    def _actor(self, email):
        user = get_user_model().objects.filter(email__iexact=email).first()
        if user is None:
            raise CommandError(f"No account with the email {email}.")
        if not is_application_admin(user, APP):
            raise CommandError(
                f"{email} does not hold the admin role; a snapshot is an "
                "audited action and must be attributable to someone who "
                "could have taken it in the console."
            )
        return user
