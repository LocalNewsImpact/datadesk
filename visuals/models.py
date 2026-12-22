"""The visuals registry (SCOPE.md §2.7 v1).

A Visual is authored as code — a renderer template in the repo plus a
data source (a named BigQuery query or a bucket object) — and registered
and published through the admin. Publishing pins a data snapshot; embeds
serve the pinned version by default with an explicit opt-in to live data
(the embed stability rule: a published report must not change under its
readers).
"""

import functools
import json
import uuid as uuid_lib

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.template.loader import TemplateDoesNotExist, get_template

# psycopg3 (requirements.txt pins psycopg[binary]>=3.2). Django's own
# adapter wraps every JSONField value as Jsonb; this one does not.
from psycopg.types.json import Json

BIGQUERY = "bigquery"
GCS = "gcs"
INLINE = "inline"
CORPUS = "corpus"
#: The outlet stories list kept on the Outlets pages (visuals.outlet_stories).
STORIES = "stories"
#: The outlet registry, one row per county (visuals.outlet_counties).
REGISTRY = "registry"


def _validate_renderer(name):
    try:
        get_template(f"visuals/renderers/{name}.html")
    except TemplateDoesNotExist as exc:
        raise ValidationError(
            f"No renderer template at visuals/renderers/{name}.html — "
            "visuals are authored as code; add the template first."
        ) from exc


class OrderedJSONField(models.JSONField):
    """A JSON column that keeps the author's column order.

    Django's JSONField is `jsonb` on Postgres, and jsonb does not store a
    document -- it stores a parsed value with the keys reordered. A
    snapshot's rows are dicts built in the upload's own column order
    (builder.parse_upload walks reader.fieldnames deliberately), and
    jsonb threw that order away: a CSV uploaded as `geoid,name`
    downloaded again as `name,geoid`. `json` stores the document as
    written, which is what a snapshot is.

    Nothing filters into this column, so none of jsonb's operators or
    indexes are given up. psycopg3 hands a `json` column back already
    parsed, so from_db_value has to tolerate that -- the same
    accommodation explorer.models.DecodedJSONField makes for the
    crawler's `json` columns.
    """

    def db_type(self, connection):
        if connection.vendor == "postgresql":
            return "json"
        return super().db_type(connection)

    def from_db_value(self, value, expression, connection):
        if isinstance(value, (dict, list)):
            return value
        return super().from_db_value(value, expression, connection)

    def get_db_prep_value(self, value, connection, prepared=False):
        # Declaring the column `json` is not enough. Django adapts every
        # JSONField parameter as jsonb, and Postgres casting jsonb to json
        # on the way in reorders the keys exactly as storing jsonb would --
        # the column type changes and nothing else does. Send json.
        if connection.vendor != "postgresql":
            return super().get_db_prep_value(value, connection, prepared)
        if not prepared:
            value = self.get_prep_value(value)
        if value is None or hasattr(value, "as_sql"):
            return value
        return Json(value, dumps=functools.partial(json.dumps, cls=self.encoder))


class Visual(models.Model):
    DRAFT = "draft"
    PUBLISHED = "published"
    STATUSES = [(s, s) for s in (DRAFT, PUBLISHED)]
    SOURCE_KINDS = [
        (BIGQUERY, "BigQuery query"),
        (GCS, "bucket object"),
        (INLINE, "uploaded data"),
        (CORPUS, "the research corpus"),
        (STORIES, "the outlet stories list"),
        (REGISTRY, "the outlet registry, by county"),
    ]

    # What a published URL is built from, and the only identifier that can
    # carry that promise. An embed URL is pasted into somebody else's
    # article and can never be moved afterwards, so the thing naming it
    # must be unable to change -- and `slug` can: it is unique, editable,
    # and generated from the title, so a rename in the admin silently
    # breaks every embed already in the wild and tells nobody.
    #
    # The slug stays, for reading and for the URLs already handed out. It
    # is now a label rather than an address.
    uuid = models.UUIDField(default=uuid_lib.uuid4, unique=True, editable=False)

    slug = models.SlugField(unique=True)
    title = models.CharField(max_length=200)
    status = models.CharField(max_length=20, choices=STATUSES, default=DRAFT)

    source_kind = models.CharField(max_length=20, choices=SOURCE_KINDS)
    # BigQuery: the SELECT the feed runs. GCS: gs://bucket/path to a JSON
    # object. Exactly one applies, enforced in clean().
    query = models.TextField(blank=True, default="")
    bucket_path = models.CharField(max_length=500, blank=True, default="")

    # The renderer template's name under templates/visuals/renderers/.
    # Builder visuals use "builder"; hand-authored visuals name their own.
    template = models.CharField(max_length=100, validators=[_validate_renderer])

    # The form-driven builder's chart definition (SCOPE.md §2.7 v2): kind,
    # column mappings, and options, read by the builder renderer runtime.
    # Empty for hand-authored visuals.
    config = models.JSONField(default=dict, blank=True)

    # The datasets this visual is wired to, frozen when it is saved
    # (ROADMAP item 1). Slugs rather than keys: datasets live in the
    # crawler's database and Django has no cross-database foreign keys,
    # which is the same reason `Grant.scope` is a slug.
    #
    # Frozen, not recomputed. A visual is a claim about particular data at
    # a particular time; recomputing on read would let a revoked grant
    # silently change what the visual covers, and a published embed would
    # start answering a different question without anybody editing it.
    #
    # Empty means the corpus was not the source -- a bucket object or an
    # upload. It never means "everything": a corpus visual always records
    # what it drew on, even when that is every dataset its author could
    # read.
    datasets = models.JSONField(default=list, blank=True)

    # For CORPUS visuals: the pivot spec (dimensions, measure, filters)
    # that visuals.corpus runs in Postgres. Refreshing re-runs it, so a
    # corpus visual follows the data without re-uploading anything.
    spec = models.JSONField(default=dict, blank=True)

    @property
    def render_config(self):
        """The config a renderer should draw from, with `kind` resolved.

        Two keys say a visual is a story map and only one of them is
        always written. `spec["shape"]` is set by the pivot form on the
        settings page; `config["kind"]` is set by step one of the walk.
        `services.fetch_source_data` already reads both, so a visual
        carrying only the spec key still produces story map DATA -- two
        layers of areas and points, not a row array.

        The renderer did not read both. It dumped `config` verbatim, so
        such a visual reached the browser declaring `kind: "table"` over
        a payload with no `.length`, and `datadesk-chart` printed
        "No data." over a perfectly good feed. Published, static, and
        blank: boone-county-coverage on 2026-08-29.

        Resolved here rather than in each of the four views that mount a
        renderer, and read rather than written, so a visual saved before
        the walk existed draws correctly without a migration.

        THE FOLDER'S PALETTE is resolved the same way and for the same
        reason. A folder is a project, and a project's charts are read
        together -- side by side in a report, one after another in a deck.
        Theme was a per-visual choice against one house default, so a story
        map on `mizzou` shading gold sat in a folder beside a locator on
        `datadesk` shading blue and nothing noticed.

        A visual's own theme still wins where it has one: the folder sets
        what the project looks like, it does not overrule somebody who
        chose. Read rather than written, so moving a visual into a folder
        restyles it and moving it out gives it back -- no migration, and no
        copy of the folder's choice to go stale inside each visual.
        """
        from visuals.services import STORY_MAP_KIND

        config = dict(self.config or {})
        if (self.spec or {}).get("shape") == "story_map":
            config["kind"] = STORY_MAP_KIND
        # WHICH COLUMNS ARE ROWS. A table's feed is Rows then Values, keyed
        # by label, and nothing in a row says where one ends. Guessing from
        # the values fails on the first numeric row -- a year -- so the
        # renderer is told, by the same labels the pivot writes.
        if config.get("kind") == "table" and self.source_kind == "corpus":
            from visuals.corpus import DIMENSIONS

            config["rows"] = [
                DIMENSIONS[k]["label"]
                for k in (self.spec or {}).get("dimensions") or []
                if k in DIMENSIONS
            ]
        if not config.get("theme") and self.folder_id and self.folder.theme:
            config["theme"] = self.folder.theme
        return config

    # The embed stability rule: the pinned snapshot is what embeds serve.
    pinned_snapshot = models.ForeignKey(
        "VisualSnapshot",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    # Explicit opt-in for an embed to read live data instead of the pin.
    allow_live = models.BooleanField(
        default=False,
        help_text="Permit ?live=1 on the feed — the embed default stays pinned.",
    )

    # The other way to stay current, and the cheaper one.
    #
    # `allow_live` trades the cache for freshness: nothing is stored, so
    # every view runs the source and no response can be cached. That is
    # right for "what does it say this second" and wrong for a figure
    # that changes once a day, which is most of them -- the queries here
    # follow a nightly BigQuery sync.
    #
    # This keeps the snapshot, the version history and the full hour of
    # caching, and moves the pin on the scheduled refresh instead. One
    # query a day, and a reader is never more than a day behind.
    #
    # It is per visual and off by default because it is an exception to
    # the embed-stability rule (SCOPE.md): a published report must not
    # change under its readers, and this says that for THIS report,
    # changing is the point. A dashboard wants it; a chart cited in an
    # article does not.
    keep_updated = models.BooleanField(
        default=False,
        help_text=(
            "Let the daily refresh publish new data, when it differs from "
            "what is pinned. Off means the pin moves only when you publish."
        ),
    )

    # The project this belongs to, or none. SET_NULL rather than CASCADE:
    # deleting a folder is filing, not destruction, and taking the charts
    # with it would be the worst possible reading of "remove folder".
    folder = models.ForeignKey(
        "Folder",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="visuals",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["slug"]

    def __str__(self):
        return f"{self.title} ({self.slug})"

    def clean(self):
        if self.source_kind == BIGQUERY and not self.query.strip():
            raise ValidationError({"query": "A BigQuery visual needs its query."})
        if self.source_kind == GCS and not self.bucket_path.strip():
            raise ValidationError(
                {"bucket_path": "A bucket visual needs its object path."}
            )
        # Inline visuals carry their data as snapshots; nothing to configure.


class Folder(models.Model):
    """A project somebody is working on, named by them.

    Shared rather than personal: a project is a shared thing, and the
    point of naming one is that a colleague can find the work in it. The
    cost is that a folder can hold visuals a given person may not see --
    visibility is per-person and already a union of three rules -- so the
    list shows what each viewer may see and says nothing about the rest.
    An empty-looking folder is the honest rendering of "nothing here for
    you", and a count of hidden things would leak what they are.

    Not derived from the datasets a visual draws on. That grouping is
    free and always correct and answers a different question: what the
    data *is*, rather than what somebody is doing with it. "Drafts for
    the board" is not a dataset.
    """

    name = models.CharField(max_length=120, unique=True)
    #: The palette every visual in here uses unless it says otherwise.
    #:
    #: A folder is a project, and a project's charts are read together --
    #: side by side in a report, one after another in a deck. Theme was a
    #: per-visual choice with a single house default, so two charts of the
    #: same counties came out in different palettes and nothing noticed: a
    #: story map on `mizzou` shading gold beside a locator on `datadesk`
    #: shading blue, in one folder.
    #:
    #: Blank means the house default, which is what every folder starts as
    #: -- setting one is a decision, not a migration.
    theme = models.CharField(max_length=32, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class VisualSnapshot(models.Model):
    """One captured run of a visual's data source. Immutable once taken;
    versions count up per visual."""

    visual = models.ForeignKey(
        Visual, on_delete=models.CASCADE, related_name="snapshots"
    )
    version = models.PositiveIntegerField()
    data = OrderedJSONField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["visual", "version"], name="uq_visual_version"
            )
        ]

    def __str__(self):
        return f"{self.visual.slug} v{self.version}"


class Outlet(models.Model):
    """One news outlet in the registry: where it is, what it is, and whether
    we collect from it.

    The registry is built in the crawler repo (scripts/build_mo_outlet_registry.py)
    from our sources and the state's directories -- MPA, the Blue Book, LNI --
    with a reviewer's statuses, and imported here by `import_outlet_registry`.
    It is a directory of newsrooms, not crawl data, which is why it lives in
    datadesk's own database: a review page that replaces the spreadsheet round
    trip edits this table.

    `outlet_id` is the registry's UUID: an outlet we crawl carries its
    `sources.id`, one we do not a UUID of its own.
    """

    outlet_id = models.CharField(max_length=36, primary_key=True)
    source_id = models.CharField(max_length=36, blank=True, default="")
    name = models.CharField(max_length=300)
    state = models.CharField(max_length=2, default="MO")
    city = models.CharField(max_length=120, blank=True, default="")
    county = models.CharField(max_length=120, blank=True, default="")
    county_fips = models.CharField(max_length=5, blank=True, default="", db_index=True)
    address = models.TextField(blank=True, default="")
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    location_basis = models.CharField(max_length=40, blank=True, default="")
    host = models.CharField(max_length=300, blank=True, default="")
    owner = models.CharField(max_length=300, blank=True, default="")
    status = models.CharField(max_length=40, blank=True, default="")
    status_basis = models.TextField(blank=True, default="")
    merged_into = models.CharField(max_length=300, blank=True, default="")
    aka = models.TextField(blank=True, default="")
    #: One point per surviving outlet; merged, closed, legal and the like
    #: are not drawn.
    on_map = models.BooleanField(default=False)
    #: collected, not collected, print, replica, social -- or, off the map,
    #: the reason (legal, shopper, business, magazine).
    category = models.CharField(max_length=40, blank=True, default="")
    march_articles = models.PositiveIntegerField(default=0)
    #: Every column of the registry row as imported, so nothing it carries
    #: is lost to the columns above.
    row = models.JSONField(default=dict)
    imported_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "outlet_registry"
        ordering = ["state", "county", "name"]

    def __str__(self):
        return f"{self.name} ({self.city})"

    @property
    def crawled(self):
        """Whether this is an outlet we crawl, whose record is `sources`.

        Not `bool(source_id)`: a nameplate that shares another's website
        carries that source's id and has no row of its own there.
        """
        return bool(self.source_id) and self.source_id == self.outlet_id


class OutletEvent(models.Model):
    """One thing that happened to an outlet: a sale, a merger, a closure.

    The registry says what an outlet is now and overwrites itself to say it;
    this is the history it does not keep (docs/OUTLET_EVENTS.md). Written
    once: a wrong event is withdrawn by a `retraction` naming it, never
    edited or deleted, because what we believed and when is part of the
    record.
    """

    SOLD = "sold"
    MERGED = "merged"
    CLOSED = "closed"
    LAUNCHED = "launched"
    RELAUNCHED = "relaunched"
    RENAMED = "renamed"
    OWNER_CHANGED = "owner_changed"
    CORRECTION = "correction"
    STATUS = "status"
    RETRACTION = "retraction"
    EVENTS = [
        (SOLD, "Sold"),
        (MERGED, "Merged"),
        (CLOSED, "Closed"),
        (LAUNCHED, "Launched"),
        (RELAUNCHED, "Relaunched"),
        (RENAMED, "Renamed"),
        (OWNER_CHANGED, "Owner changed"),
        (CORRECTION, "Correction"),
        (STATUS, "Status reviewed"),
        (RETRACTION, "Retraction"),
    ]

    #: What a reviewer may say an outlet is -- the registry's own statuses.
    #: `merged` and `closed` have events of their own, which carry a date.
    STATUSES = [
        ("active", "Active: a live website"),
        ("replica", "Replica or e-edition only"),
        ("print", "Print only"),
        ("social", "Social media only"),
        ("duplicate", "Duplicate of another outlet"),
        ("merged", "Merged into another outlet"),
        ("closed", "Closed"),
        ("legal", "Legal-notice publication"),
        ("business", "Business publication"),
        ("shopper", "Shopper"),
        ("magazine", "Magazine"),
    ]

    DAY, MONTH, YEAR, BY = "day", "month", "year", "by"
    PRECISIONS = [
        (DAY, "on this day"),
        (MONTH, "in this month"),
        (YEAR, "in this year"),
        (BY, "on or before"),
    ]

    #: The registry id; blank for an outlet the registry does not hold.
    outlet_id = models.CharField(max_length=36, blank=True, default="", db_index=True)
    #: The outlet as it was named when this was recorded.
    outlet_name = models.CharField(max_length=300)
    event = models.CharField(max_length=20, choices=EVENTS)
    #: When it happened in the world, not when it was typed in.
    effective_date = models.DateField(null=True, blank=True)
    date_precision = models.CharField(
        max_length=5, choices=PRECISIONS, blank=True, default=""
    )
    from_owner = models.CharField(max_length=300, blank=True, default="")
    to_owner = models.CharField(max_length=300, blank=True, default="")
    merged_into = models.CharField(max_length=300, blank=True, default="")
    new_name = models.CharField(max_length=300, blank=True, default="")
    #: The status a `status` event gives the outlet.
    new_status = models.CharField(max_length=40, blank=True, default="")
    #: What a `correction` says the outlet's record should read, for an outlet
    #: we do not crawl (one we do is corrected in `sources`). Blank leaves a
    #: field alone; `none` clears an address or a website that is wrong with
    #: nothing to replace it.
    new_address = models.TextField(blank=True, default="")
    new_host = models.CharField(max_length=300, blank=True, default="")
    new_city = models.CharField(max_length=120, blank=True, default="")
    new_county = models.CharField(max_length=120, blank=True, default="")
    #: Where the corrected address is. Blank draws the outlet at its town.
    new_lat = models.FloatField(null=True, blank=True)
    new_lon = models.FloatField(null=True, blank=True)
    evidence_url = models.URLField(max_length=500, blank=True, default="")
    note = models.TextField(blank=True, default="")
    #: Whether this also describes the outlet as it is now, and so is laid
    #: over the registry row (visuals.outlet_events.apply_current).
    sets_current = models.BooleanField(default=False)
    retracts = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="retracted_by",
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    recorded_at = models.DateTimeField(auto_now_add=True, db_index=True)
    #: How it was entered: "form", "source edit", "backfill".
    origin = models.CharField(max_length=40, blank=True, default="")

    class Meta:
        db_table = "outlet_event"
        ordering = ["effective_date", "recorded_at", "id"]

    def __str__(self):
        when = self.effective_date or "date unknown"
        return f"{self.outlet_name}: {self.get_event_display()} ({when})"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError(
                "An outlet event is not edited. Record a retraction and a new event."
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            "An outlet event is not deleted. Record a retraction that names it."
        )


class OutletStory(models.Model):
    """A news story about an outlet: a sale, a closure, a change in how it
    is run -- or a mention worth keeping.

    Kept by hand on the Outlets pages, one form per story, and drawn by any
    visual whose source is the stories list. The MPA stories scanned in
    September 2026 are the first of them; LNI's and anybody else's are
    added the same way.
    """

    OWNERSHIP = "Ownership or closure"
    HISTORICAL = "Historical"
    MENTION = "Mention only"
    TYPES = [(t, t) for t in (OWNERSHIP, HISTORICAL, MENTION)]

    published = models.DateField()
    source = models.CharField(max_length=120)
    headline = models.CharField(max_length=400)
    url = models.URLField(max_length=500)
    type = models.CharField(max_length=40, choices=TYPES, default=OWNERSHIP)
    #: Outlets and owners the story names, separated by "; " -- how the
    #: table draws and filters a list.
    publications = models.TextField(blank=True, default="")
    owners = models.TextField(blank=True, default="")
    #: The paragraph (or paragraphs) that make the story relevant.
    text = models.TextField(blank=True, default="")
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    added_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "outlet_story"
        ordering = ["-published", "headline"]

    def __str__(self):
        return f"{self.published}: {self.headline}"


class HistoryEventCandidate(models.Model):
    """An event the press reported about a paper, read from its pages by a
    model and waiting for a person (docs/OUTLET_EVENTS.md).

    The first are from Missouri Press News, the Missouri Press Association's
    magazine, whose scans the State Historical Society of Missouri hosts. A
    candidate is not history: accepting one records an `outlet_event` with
    the page as its evidence, and only that event is read by anything else.
    A rejected candidate stays, with why, so the same reading is not
    proposed again.
    """

    PENDING, ACCEPTED, REJECTED = "pending", "accepted", "rejected"
    STATES = [(s, s) for s in (PENDING, ACCEPTED, REJECTED)]

    #: The reading's identity: its first page and its quote, so an import of
    #: the same file adds nothing.
    key = models.CharField(max_length=40, unique=True)
    publication = models.CharField(max_length=120)
    #: The issue that first reported it ("1957-06"), and its page.
    issue = models.CharField(max_length=7)
    page = models.CharField(max_length=60, blank=True, default="")
    link = models.URLField(max_length=500)
    #: Every page that reported it, first to last, separated by spaces.
    all_links = models.TextField(blank=True, default="")
    mentions = models.PositiveIntegerField(default=1)
    last_reported = models.CharField(max_length=7, blank=True, default="")

    #: The paper as the press named it, and its town. Blank when the page
    #: names only a town ("the paper there").
    paper = models.CharField(max_length=300, blank=True, default="")
    town = models.CharField(max_length=120, blank=True, default="")
    county = models.CharField(max_length=120, blank=True, default="")
    #: Every name the press gave it, separated by "; ".
    names_in_press = models.TextField(blank=True, default="")
    #: The title it was matched to, as that list spells it.
    known_title = models.CharField(max_length=300, blank=True, default="")
    known_town = models.CharField(max_length=120, blank=True, default="")
    #: What it was matched to -- "shsmo" (the Society's title catalogue),
    #: "registry", or blank -- and how ("exact", "close", "title", "placed").
    matched_to = models.CharField(max_length=20, blank=True, default="")
    match = models.CharField(max_length=40, blank=True, default="")
    #: The registry outlet, when the match is to the registry.
    outlet_id = models.CharField(max_length=36, blank=True, default="")

    #: The reading's own vocabulary: ownership_change, lease, merger,
    #: founded, closed, moved, renamed.
    event_type = models.CharField(max_length=20)
    year = models.PositiveSmallIntegerField(null=True, blank=True)
    #: "stated" -- the page gives the year; "first report" -- the year of the
    #: issue that first reported it, so the event is in or before it.
    year_basis = models.CharField(max_length=20, blank=True, default="")
    #: The date the page gives, read against its issue ("Oct. 9" in the
    #: December 2002 issue is 2002-10-09; "125 years ago" in 2002 is 1877),
    #: to the day, the month or the year; blank when it gives none.
    date = models.DateField(null=True, blank=True)
    date_precision = models.CharField(max_length=5, blank=True, default="")
    #: The page's own words for it ("Oct. 9", "last month").
    date_stated = models.CharField(max_length=120, blank=True, default="")
    from_owner = models.CharField(max_length=300, blank=True, default="")
    to_owner = models.CharField(max_length=300, blank=True, default="")
    quote = models.TextField()
    #: The passage the model read -- the paragraph and the one either side --
    #: so a reviewer weighs the quote in its context.
    passage = models.TextField(blank=True, default="")
    #: What the reading could not settle, separated by "; ".
    flags = models.TextField(blank=True, default="")

    status = models.CharField(max_length=10, choices=STATES, default=PENDING)
    reason = models.TextField(blank=True, default="")
    outlet_event = models.ForeignKey(
        OutletEvent,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="candidates",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "history_event_candidate"
        ordering = ["county", "town", "paper", "year", "id"]

    def __str__(self):
        return f"{self.paper}: {self.event_type} ({self.year or 'year unknown'})"


class HistoryCorrection(models.Model):
    """One reviewer's correction to the catalogues the newspaper history is
    built from: the State Historical Society's county directories, the
    Library of Congress links, and how their titles meet the outlet registry.

    The catalogues are other people's records, read as they are; what a
    reviewer knows better -- a title filed under the wrong county, a renaming
    the catalogue does not link, a paper that moved -- is a row here, with its
    evidence, and the history's build reads these rows
    (`export_newspaper_history_inputs`). Written once, like an outlet event:
    a wrong correction is withdrawn by a `retraction` naming it.
    """

    SET = "set"
    DROP = "drop"
    REELS = "reels_belong_to"
    MOVED = "moved"
    LINK = "link"
    UNLINK = "unlink"
    ALIAS = "registry_alias"
    NOT_A_NEWSROOM = "not_a_newsroom"
    NOT_THE_TOWNS_PAPER = "not_the_towns_paper"
    PRINT_ENDED = "print_ended"
    RETRACTION = "retraction"
    KINDS = [
        (SET, "A catalogue field is wrong"),
        (DROP, "An entry is the same film as another"),
        (REELS, "An entry's reels are another paper's"),
        (MOVED, "One paper filmed under several towns"),
        (LINK, "One title carried on as another"),
        (UNLINK, "A catalogue link that did not happen"),
        (ALIAS, "The registry's name for a catalogue title"),
        (NOT_A_NEWSROOM, "A registry outlet that is not a local newsroom"),
        (NOT_THE_TOWNS_PAPER, "A registry outlet that is not its town's paper"),
        (PRINT_ENDED, "A registry outlet's print run ended"),
        (RETRACTION, "Retraction"),
    ]

    kind = models.CharField(max_length=24, choices=KINDS)
    #: The catalogue entry (or, for the registry kinds, the registry outlet).
    title = models.CharField(max_length=300, blank=True, default="")
    county = models.CharField(max_length=120, blank=True, default="")
    town = models.CharField(max_length=120, blank=True, default="")
    #: What changes: the field and its value for `set`, how and the year for
    #: `print_ended`, the towns in film order for `moved`.
    field = models.CharField(max_length=40, blank=True, default="")
    value = models.CharField(max_length=500, blank=True, default="")
    #: The other entry: a link's later title, an alias's registry name.
    other_title = models.CharField(max_length=300, blank=True, default="")
    other_county = models.CharField(max_length=120, blank=True, default="")
    other_town = models.CharField(max_length=120, blank=True, default="")
    evidence = models.TextField()
    evidence_url = models.URLField(max_length=500, blank=True, default="")
    retracts = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="retracted_by",
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    recorded_at = models.DateTimeField(auto_now_add=True, db_index=True)
    #: How it was entered: "admin", "backfill: <file>".
    origin = models.CharField(max_length=60, blank=True, default="")

    class Meta:
        db_table = "newspaper_history_correction"
        ordering = ["recorded_at", "id"]

    def __str__(self):
        other = f" -> {self.other_title}" if self.other_title else ""
        return f"{self.get_kind_display()}: {self.title or self.town}{other}"

    def clean(self):
        from visuals.history_corrections import problems

        errors = problems(self)
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError(
                "A correction is not edited. Record a retraction and a new correction."
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            "A correction is not deleted. Record a retraction that names it."
        )


class BroadcastStation(models.Model):
    """One licensed broadcast station whose news we collect, as the newspaper
    history draws it: a station starts on its first air date and keeps its
    identity through every change of call letters.

    The FCC facility id is the station -- call letters move between stations
    (KMOX-TV was today's KMOV, and before that the permit that became KPLR),
    so the history follows the facility, never the call sign. Several stations
    can publish their news through one registry outlet (Northwest Mo Media:
    KAAN, KAAN-FM, KKWK, KMRN); each starts on its own date. See
    docs/NEWSPAPER_HISTORY.md.
    """

    AM, FM, TV = "AM", "FM", "TV"
    SERVICES = [(AM, "AM radio"), (FM, "FM radio"), (TV, "Television")]
    DAY, MONTH, YEAR = "day", "month", "year"
    PRECISIONS = [
        (DAY, "on this day"),
        (MONTH, "in this month"),
        (YEAR, "in this year"),
    ]

    facility_id = models.CharField(max_length=12, unique=True)
    service = models.CharField(max_length=2, choices=SERVICES)
    #: The FCC's community of license.
    city = models.CharField(max_length=120)
    state = models.CharField(max_length=2, default="MO")
    #: The registry outlet whose site carries this station's news.
    outlet_id = models.CharField(max_length=36, db_index=True)
    #: The first day on the air; blank when no source gives one.
    first_air_date = models.DateField(null=True, blank=True)
    date_precision = models.CharField(
        max_length=5, choices=PRECISIONS, blank=True, default=""
    )
    evidence = models.TextField()
    evidence_url = models.URLField(max_length=500, blank=True, default="")
    note = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "broadcast_station"
        ordering = ["state", "city", "facility_id"]

    def __str__(self):
        return f"{self.call_sign} ({self.city})"

    @property
    def call_sign(self):
        """The call letters now: the one with no end year."""
        now = [c for c in self.call_signs.all() if c.end_year is None]
        return now[0].call_sign if now else f"facility {self.facility_id}"


class CallSign(models.Model):
    """A station's call letters over a span of years."""

    station = models.ForeignKey(
        BroadcastStation, on_delete=models.CASCADE, related_name="call_signs"
    )
    call_sign = models.CharField(max_length=20)
    start_year = models.PositiveSmallIntegerField(null=True, blank=True)
    #: Blank for the call letters the station carries now.
    end_year = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        db_table = "broadcast_call_sign"
        ordering = ["station", "start_year", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["station"],
                condition=models.Q(end_year__isnull=True),
                name="one_current_call_sign",
            )
        ]

    def __str__(self):
        span = f"{self.start_year or '?'}-{self.end_year or ''}"
        return f"{self.call_sign} ({span})"


class CensusValue(models.Model):
    """One ACS measure for one county or tract, as a map layer reads it.

    Fetched from the Census API by `fetch_census_layers` for the variables
    in `visuals.census.VARIABLES` (docs/LAYERED_MAP.md), and kept here so a
    published map is built from stored numbers, not from a call to the
    Census at publish time. ACS 5-year estimates carry a 90% margin of
    error; the margin is kept beside the estimate so a map can hatch what
    the survey cannot really say (`visuals.census.unreliable`).

    `variable` is our own key ("median_household_income"), not the table
    code, so the code can move between vintages without the layer moving.
    """

    year = models.PositiveSmallIntegerField()
    #: county or tract
    level = models.CharField(max_length=10)
    #: 5 digits for a county, 11 for a tract
    geoid = models.CharField(max_length=11)
    variable = models.CharField(max_length=60)
    estimate = models.FloatField(null=True, blank=True)
    moe = models.FloatField(null=True, blank=True)
    #: The Census's own percent and its margin, where the measure is a share.
    percent = models.FloatField(null=True, blank=True)
    percent_moe = models.FloatField(null=True, blank=True)
    fetched_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "census_layer_value"
        constraints = [
            models.UniqueConstraint(
                fields=["year", "level", "geoid", "variable"],
                name="census_value_one_per_place",
            )
        ]
        indexes = [models.Index(fields=["year", "level", "variable"])]

    def __str__(self):
        return f"{self.variable} {self.geoid} ({self.year})"
