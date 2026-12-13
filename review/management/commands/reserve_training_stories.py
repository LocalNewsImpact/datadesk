"""Hold hand-picked stories back from real coding, with their tidied text.

    manage.py reserve_training_stories <stories.json> [--dry-run]

The file is a JSON list of `{"id", "title", "text"}`: a crawler article
id and the headline and cleaned text coders are to be shown. The stories
go into the one batch of the practice round "Training examples", so no
pilot or training draw takes them, and the text is kept here; the
crawler's own text is not changed. Nothing is assigned to anybody.

Idempotent: running it again adds what is new and refreshes the text.
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from review.classification import reserve_stories


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument(
            "--dry-run", action="store_true", help="Read and report; write nothing."
        )

    def handle(self, *args, path, dry_run=False, **options):
        try:
            stories = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise CommandError(f"Cannot read {path}: {error}") from error
        if not isinstance(stories, list) or not stories:
            raise CommandError("The file must be a non-empty JSON list of stories.")
        for story in stories:
            if not isinstance(story, dict) or not story.get("id"):
                raise CommandError("Every story needs an id.")
            if not (story.get("text") or "").strip():
                raise CommandError(f"Story {story['id']} has no text.")
        if len({str(story["id"]) for story in stories}) != len(stories):
            raise CommandError("A story is listed twice.")
        self.stdout.write(f"{len(stories)} stories read")
        if dry_run:
            self.stdout.write("dry run: nothing written")
            return
        try:
            cohort, added, refreshed, elsewhere = reserve_stories(stories)
        except ValueError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(
            f"batch {cohort.number} of {cohort.round.name}: {added} added, "
            f"{refreshed} refreshed"
        )
        if elsewhere:
            self.stdout.write(
                f"{len(elsewhere)} already held by another batch and left as "
                "they are: " + ", ".join(elsewhere)
            )
