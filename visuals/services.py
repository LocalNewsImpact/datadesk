"""Snapshot and publish mechanics (SCOPE.md §2.7 v1)."""

import json
from functools import cached_property

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from audit.models import AuditLogEntry
from visuals.dispatch import notify_published
from visuals.models import (
    CORPUS,
    GCS,
    INLINE,
    REGISTRY,
    STORIES,
    Visual,
    VisualSnapshot,
)


class DataSourceError(Exception):
    """The visual's data source could not be read; message is user-facing."""


class Standing:
    """One person's standing, read once for every visual on a page.

    `visible_to` and `may_act_on` each ask the grants table -- an admin?
    which datasets, readable and owned? -- and the index asked for every
    visual in the list, up to four queries a row. The answers are the
    person's, not the visual's, so a page builds one of these and passes
    it. Each answer is read when first needed and kept, so a single call
    without one costs what it did.
    """

    def __init__(self, user):
        self.user = user

    @cached_property
    def admin(self):
        from accounts.access import is_application_admin
        from accounts.decorators import APP

        return is_application_admin(self.user, APP)

    @cached_property
    def readable(self):
        from accounts.access import permitted_scopes
        from accounts.decorators import APP
        from accounts.privileges import READ

        return permitted_scopes(self.user, APP, READ)

    @cached_property
    def owned(self):
        from accounts.access import permitted_scopes
        from accounts.decorators import APP
        from accounts.privileges import WRITE

        return permitted_scopes(self.user, APP, WRITE)


def may_act_on(user, visual, standing=None):
    """May this person change this visual -- edit, refresh, publish?

    Seeing and acting are separate. A published visual is visible to
    anyone signed in, because it is already public at its embed; that
    does not make it theirs to change. Acting needs one of:

    - they made it
    - they own a dataset it is wired to
    - they are an application admin

    Which is also what happens after a grant is revoked: the author keeps
    seeing their visual, as any viewer would, and can no longer act on it.
    Only an admin can, which is what ROADMAP item 1 decided.
    """
    from accounts.access import ALL_SCOPES

    if not user.is_authenticated:
        return False
    standing = standing or Standing(user)
    if standing.admin:
        return True
    if visual.created_by_id == user.pk:
        return True
    wired = set(visual.datasets or ())
    if not wired:
        return False
    owned = standing.owned
    if owned is ALL_SCOPES:
        return True
    return bool(wired & set(owned))


def visible_to(user, visual, standing=None):
    """May this person see this visual inside Datadesk?

    Visibility in the admin follows dataset access, and does so for a
    plainer reason than permission: the admin never puts somebody in front
    of a dataset they do not hold, so a visual drawn from that dataset is
    not something they would be looking at in the first place.

    Three ways in, any one enough (ROADMAP item 1):

    - they can read a dataset it is wired to
    - they made it
    - they are an application admin

    A union, not an intersection. Requiring access to *every* dataset a
    visual draws on would hide a cross-dataset chart from every one of the
    contributors, which is the opposite of what a shared corpus is for.

    **Published does not widen this.** A published visual is public at its
    embed and in the bucket it is exported to -- that is a different
    surface, reached without signing in at all. The admin stays scoped to
    what somebody works with; publishing does not put another team's
    dataset into their console.

    A dataset's public flag (ROADMAP item 10) is what will widen "can
    read" when it exists, and it widens it here for free -- which is the
    point of putting the rule on dataset access rather than on the
    visual's status.
    """
    from accounts.access import ALL_SCOPES

    if not user.is_authenticated:
        return False
    standing = standing or Standing(user)
    if standing.admin:
        return True
    if visual.created_by_id == user.pk:
        return True
    wired = set(visual.datasets or ())
    if not wired:
        return False
    readable = standing.readable
    if readable is ALL_SCOPES:
        return True
    return bool(wired & set(readable))


def scopes_of(visual):
    """The datasets a visual may draw on.

    Its own frozen set, never the reader's grants. A published embed is
    read by people with no grants at all, and a snapshot taken later must
    answer the same question the visual has always answered -- so what it
    is wired to travels with it rather than being recomputed from whoever
    happens to be asking.
    """
    return frozenset(visual.datasets or ())


#: The one chart kind whose data is a story map rather than a pivot: its
#: two layers come out of the enrichment whole, so it declares no fields
#: and there is nothing for the pivot to group.
STORY_MAP_KIND = "storymap"
#: The outlet registry as a map: the story map's renderer and style rules,
#: its own data and options (docs/OUTLET_MAP.md).
OUTLET_MAP_KIND = "outletmap"
#: Who held each newsroom, year by year, from the registry and its dated
#: events (visuals/ownership.py, docs/OWNERSHIP_OVER_YEARS.md).
OWNERSHIP_KIND = "ownersankey"
#: Newsrooms and coverage with Census layers over them (docs/LAYERED_MAP.md).
LAYER_MAP_KIND = "layermap"
#: A town's civic interest area and its coverage density, drawn here as
#: figures: the area from an uploaded table, the coverage from the corpus
#: (visuals/civic.py, docs/CIVIC_INTEREST_MAPS.md).
CIVIC_AREA_KIND = "civicarea"
COVERAGE_MAP_KIND = "coveragemap"
#: Two of those on one frame, cut by a divider. Its data is theirs.
SWIPE_MAP_KIND = "swipemap"
FIGURE_KINDS = (CIVIC_AREA_KIND, COVERAGE_MAP_KIND)


def refreshable(visual):
    """Whether re-reading the source can give a visual new data.

    An upload cannot: its data is the file, and a new answer is a new file.
    A civic interest area, a coverage map and a swipe are composed from other
    visuals' data whatever their own source, so they can."""
    kind = (visual.config or {}).get("kind")
    return visual.source_kind != INLINE or kind in (
        SWIPE_MAP_KIND,
        CIVIC_AREA_KIND,
        COVERAGE_MAP_KIND,
    )


def _snapshot_of(slug, what):
    """The visual called `slug` and the data its readers see: its pinned
    snapshot, else its latest."""
    slug = (slug or "").strip()
    if not slug:
        raise DataSourceError(f"Choose {what}.")
    visual = Visual.objects.filter(slug=slug).first()
    if visual is None:
        raise DataSourceError(f"No visual called {slug}.")
    snapshot = visual.pinned_snapshot or visual.snapshots.order_by("-version").first()
    return visual, snapshot


def _figure_of(slug, kinds=FIGURE_KINDS):
    """The figure a swipe draws on one side, or a coverage map is framed
    by: that visual's pinned snapshot, else its latest -- the version its
    own readers see, frozen into this visual's snapshot when it is
    refreshed."""
    visual, snapshot = _snapshot_of(slug, "a map for each side of the swipe")
    kind = (visual.config or {}).get("kind")
    if kind not in kinds:
        raise DataSourceError(
            f"{visual.slug} is not a civic interest area"
            + (" or coverage density map." if COVERAGE_MAP_KIND in kinds else " map.")
        )
    if snapshot is None or not isinstance(snapshot.data, dict):
        raise DataSourceError(f"{visual.slug} has no figure yet.")
    return {
        "slug": visual.slug,
        "kind": kind,
        "version": snapshot.version,
        "config": {
            k: v
            for k, v in (visual.config or {}).items()
            if k in ("news_ties", "breadth")
        },
        "figure": snapshot.data,
    }


def compose_area(config):
    """A civic interest area, drawn from the uploaded table it names."""
    from visuals.civic import CivicError, area_figure

    visual, snapshot = _snapshot_of(
        config.get("civic_table"), "the civic interest area table"
    )
    rows = snapshot.data if snapshot else None
    if not isinstance(rows, list) or not rows:
        raise DataSourceError(f"{visual.slug} holds no table rows.")
    try:
        return area_figure(rows, config.get("civic_town"), config.get("civic_area"))
    except CivicError as exc:
        raise DataSourceError(str(exc)) from exc


def _months_label(spec):
    from datetime import date

    try:
        a = date.fromisoformat(str(spec.get("from")))
        b = date.fromisoformat(str(spec.get("to")))
    except (TypeError, ValueError):
        return ""
    if (a.year, a.month) == (b.year, b.month):
        return a.strftime("%B %Y")
    return f"{a.strftime('%B %Y')} to {b.strftime('%B %Y')}"


def compose_coverage(visual, wait=True):
    """The coverage density of a civic interest area, computed from the
    visual's slice of the corpus, on that area's frame."""
    import hashlib

    from visuals.civic import (
        CivicError,
        coverage_figure,
        coverage_values,
        months_in,
        stories_for,
    )
    from visuals.corpus import answer_once

    config, spec = visual.config or {}, visual.spec or {}
    area = _figure_of(config.get("civic_map"), kinds=(CIVIC_AREA_KIND,))["figure"]
    try:
        months = months_in(spec)
        footprint = area.get("footprint") or []
        scopes = scopes_of(visual)
        digest = hashlib.sha1(",".join(sorted(footprint)).encode()).hexdigest()
        values, breadth = answer_once(
            "visuals.civic_coverage",
            [spec, _scope_key(scopes), digest],
            lambda: coverage_values(*stories_for(spec, scopes), footprint, months),
            wait=wait,
        )
        return coverage_figure(area, values, breadth, _months_label(spec))
    except CivicError as exc:
        raise DataSourceError(str(exc)) from exc


def compose_swipe(config):
    """Both sides of a swipe, checked to share one frame.

    The divider only means something if a hexagon on the left sits under the
    same hexagon on the right: the same area, drawn into the same frame."""
    left = _figure_of(config.get("swipe_left"))
    right = _figure_of(config.get("swipe_right"))
    a, b = left["figure"], right["figure"]
    same = all(
        a.get(k) == b.get(k) for k in ("region", "town", "rank", "W", "H", "frame")
    )
    if not same:
        raise DataSourceError(
            "The two maps are not the same area on the same frame; a swipe "
            "between them would line up nothing."
        )
    return {"swipe": 1, "left": left, "right": right}


def _scope_key(scopes):
    """The scopes as part of a cache key: every scope, or the slugs in order.

    Part of the key so one author's answer is never served to somebody who
    may see different datasets."""
    from accounts.access import ALL_SCOPES

    return "all" if scopes == ALL_SCOPES else sorted(scopes or [])


def fetch_source_data(visual, wait=True):
    """Run the visual's data source and return JSON-compatible rows.

    `wait=False` is the feed's: a corpus answer another request is already
    computing raises `corpus.StillComputing` rather than sleeping for it."""
    # A swipe's data is its two maps', whatever source it was made with;
    # a civic interest area's is its table's; a coverage density map's is
    # its slice of the corpus over its area's hexagons.
    kind = (visual.config or {}).get("kind")
    if kind == SWIPE_MAP_KIND:
        return compose_swipe(visual.config or {})
    if kind == CIVIC_AREA_KIND:
        return compose_area(visual.config or {})
    if kind == COVERAGE_MAP_KIND:
        return compose_coverage(visual, wait=wait)
    # An ownership chart draws the registry and its events whole, whatever
    # source the visual was made with: it has no slice to choose.
    if kind == OWNERSHIP_KIND:
        from visuals.ownership import OwnershipError, run_ownership

        try:
            return run_ownership(visual.config or {})
        except OwnershipError as exc:
            raise DataSourceError(str(exc)) from exc
    if visual.source_kind == INLINE:
        raise DataSourceError(
            "Inline visuals refresh by uploading a new file in the builder."
        )
    if visual.source_kind == STORIES:
        from visuals.outlet_stories import rows

        return rows()
    if visual.source_kind == REGISTRY:
        from visuals.outlet_counties import newsrooms, rows

        config = visual.config or {}
        since = bool(config.get("registry_since"))
        try:
            if config.get("registry_rows") == "newsrooms":
                return newsrooms(config.get("as_of"), since)
            return rows(config.get("as_of"), since=since)
        except ValueError as exc:
            raise DataSourceError(str(exc)) from exc
    if visual.source_kind == CORPUS:
        from visuals.corpus import (
            CorpusSpecError,
            answer_once,
            run_story_map,
            run_values,
        )

        spec = visual.spec or {}
        try:
            scopes = scopes_of(visual)
            # What kind of chart this is, which step one of the walk asks
            # and nothing else decides. `spec["shape"]` says the same
            # thing and is written only by the pivot form on the settings
            # page, so a story map built in the walk had a kind and no
            # shape -- it routed to the pivot, which then refused it for
            # having no dimensions to group by. Choosing a story map is
            # the one way to choose one; the older key is still read so
            # that visuals carrying it keep drawing.
            kind = (visual.config or {}).get("kind")
            if kind == OUTLET_MAP_KIND:
                from visuals.outlets import run_outlet_map

                return run_outlet_map(visual.config or {})
            if kind == LAYER_MAP_KIND:
                from visuals.layermap import run_layer_map

                config = visual.config or {}
                # Keyed on what changes the answer: the slice, the layers
                # and the options the base layers read.
                return answer_once(
                    "visuals.layermap",
                    [
                        spec,
                        _scope_key(scopes),
                        {
                            k: config.get(k)
                            for k in (
                                "layer_level",
                                "layers",
                                "base_points",
                                "base_coverage",
                                "as_of",
                                "bands",
                                "roll_up",
                                "frame",
                                "focus",
                                "categories_drawn",
                            )
                        },
                    ],
                    lambda: run_layer_map(spec, scopes, config),
                    wait=wait,
                )
            if kind == STORY_MAP_KIND or spec.get("shape") == "story_map":
                # The config too, because rolling points up to a
                # city is a display choice made on the Look step
                # that only the server can honour -- the
                # block-to-place crosswalk is a table, not
                # something the renderer can derive.
                # Named by the question and the corpus: asked once, kept,
                # and shared by the preview, its redraws and the publish
                # step's capture (corpus.answer_once).
                roll_up = (visual.config or {}).get("roll_up", "")
                return answer_once(
                    "visuals.storymap",
                    [spec, _scope_key(scopes), roll_up],
                    lambda: run_story_map(spec, scopes, visual.config or {}),
                    wait=wait,
                )
            rows = answer_once(
                "visuals.values",
                [spec, _scope_key(scopes)],
                lambda: run_values(spec, scopes)[0],
                wait=wait,
            )
        except CorpusSpecError as exc:
            raise DataSourceError(str(exc)) from exc
        return rows
    if visual.source_kind == GCS:
        from google.cloud import storage

        if not visual.bucket_path.startswith("gs://"):
            raise DataSourceError("bucket_path must look like gs://bucket/path")
        bucket_name, _, blob_name = visual.bucket_path[5:].partition("/")
        try:
            blob = storage.Client().bucket(bucket_name).blob(blob_name)
            return json.loads(blob.download_as_bytes())
        except Exception as exc:
            raise DataSourceError(
                f"Could not read {visual.bucket_path}: {exc}"
            ) from exc
    try:
        from explorer.analytics import query_rows

        return query_rows(visual.query)
    except Exception as exc:
        raise DataSourceError(f"BigQuery query failed: {exc}") from exc


def record_snapshot(visual, actor, data, note=""):
    """Store data as the next snapshot version, audited."""
    with transaction.atomic():
        # The version is chosen under the visual's row lock. Read bare, a
        # keep-current job and a hand-pressed Update can both see the same
        # Max and one dies on the unique (visual, version) index.
        Visual.objects.select_for_update().get(pk=visual.pk)
        latest = visual.snapshots.aggregate(v=Max("version"))["v"] or 0
        snapshot = VisualSnapshot.objects.create(
            visual=visual, version=latest + 1, data=data, created_by=actor
        )
        AuditLogEntry.objects.create(
            actor=actor,
            action="visual:snapshot",
            target_table="visuals",
            target_ids=[visual.slug],
            after={"version": snapshot.version},
            reason=note or f"snapshot v{snapshot.version} of {visual.slug}",
        )
    return snapshot


def refresh_snapshot(visual, actor):
    """Capture a new snapshot version from the data source."""
    return record_snapshot(visual, actor, fetch_source_data(visual))


def _rows_in(data):
    """How many rows a snapshot holds, whatever shape it is.

    A pivot stores a list. A story map stores an object of layers, each a
    list, and it has drawn something if any of them has anything.
    """
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        # A swipe holds two figures, not lists: it has drawn something if
        # either side has.
        if data.get("swipe"):
            return sum(
                _rows_in((data.get(side) or {}).get("figure"))
                for side in ("left", "right")
            )
        return sum(len(v) for v in data.values() if isinstance(v, list))
    return 0


class NotPublishable(ValueError):
    """A visual carrying a field that may not be published.

    The message names the fields, because "cannot publish" without saying
    which field stopped it is a dead end -- the author chose several and
    has no way to tell which one is the problem.
    """


def publish(visual, actor):
    """Publish: pin the latest snapshot (taking one if none exists).

    The pin is the embed stability rule — from here the embed serves
    this exact data until a human re-pins.
    """
    # Here rather than in the view: publishing happens from the builder,
    # the admin action, the step panel and a management command, and a
    # rule enforced in four places is a rule enforced in three.
    #
    # Class D of the field audit -- internal use only. Building, viewing
    # and exporting are all untouched; this is the one door it may not go
    # through, and it is shut for republishing too, so a published visual
    # cannot acquire one by editing.
    from visuals.corpus import internal_fields

    blocked = internal_fields(visual.spec)
    if blocked:
        raise NotPublishable(
            f"{visual.title} cannot be published: "
            f"{', '.join(blocked)} "
            f"{'are' if len(blocked) > 1 else 'is'} for internal use. "
            "Everything else still works — look at it here, or take the CSV."
        )
    # A visual that has never been captured is captured first, outside
    # the lock (the source may be slow) and kept whatever it holds; it is
    # then checked below like any other.
    if not visual.snapshots.exists():
        refresh_snapshot(visual, actor)
    with transaction.atomic():
        # One row, read under the visual's lock, checked, then pinned. It
        # was read twice before, unlocked: the row checked for emptiness and
        # the row pinned could differ when a capture landed between them,
        # and a visual with no snapshot at all skipped the check -- the
        # capture taken for it was pinned whatever it held.
        Visual.objects.select_for_update().get(pk=visual.pk)
        snapshot = visual.snapshots.order_by("-version").first()
        if snapshot is None:
            raise NotPublishable(f"{visual.title} has no snapshot to pin.")
        # A pinned snapshot of nothing is a published page with nothing on
        # it. cin-composition-by-county was published against two empty
        # snapshots while the same spec returned a hundred rows live: the
        # chart looked broken, the data was fine, and nothing anywhere said
        # which.
        #
        # Checked at the pin rather than at the capture. An empty capture
        # is a fact worth keeping -- it is how "there was nothing that day"
        # is recorded -- but it is not a thing to serve to readers.
        if not _rows_in(snapshot.data):
            raise NotPublishable(
                f"{visual.title} has nothing to publish: version "
                f"{snapshot.version} came back empty. Press Update to run "
                "it again, and publish once it draws."
            )
        visual.pinned_snapshot = snapshot
        visual.status = Visual.PUBLISHED
        visual.published_at = timezone.now()
        visual.save(
            update_fields=["pinned_snapshot", "status", "published_at", "updated_at"]
        )
        AuditLogEntry.objects.create(
            actor=actor,
            action="visual:publish",
            target_table="visuals",
            target_ids=[visual.slug],
            after={"pinned_version": snapshot.version},
            reason=f"published {visual.slug} at snapshot v{snapshot.version}",
        )
    # Outside the transaction, and best-effort: the pin is already
    # committed, so a GitHub that cannot be reached must not undo it.
    notify_published(visual.slug)
    return visual


def unpublish(visual, actor):
    with transaction.atomic():
        visual.status = Visual.DRAFT
        visual.save(update_fields=["status", "updated_at"])
        AuditLogEntry.objects.create(
            actor=actor,
            action="visual:unpublish",
            target_table="visuals",
            target_ids=[visual.slug],
            reason=f"unpublished {visual.slug}",
        )
    return visual


def duplicate(visual, actor):
    """A working copy of a visual, so the original can keep serving.

    What is copied is the recipe -- the chart, the slice, the fields, the
    look. What is not is everything that makes the original *the*
    original:

      uuid       a fresh one, because a uuid is a published address. Two
                 visuals sharing one would mean an embed somebody pasted
                 pointing at whichever the database returned first.
      slug       derived, and deduped, for the same reason.
      status     draft. A copy of a published visual that arrived
                 published would put an unreviewed chart on the data host
                 the moment it was made.
      snapshots  none, and so no pin -- for anything with a source to
                 re-run. They are captured runs of it, and the copy has
                 not run it yet; carrying them would date the copy's data
                 to the original's last refresh and say so on the page.

                 Uploaded data is the exception, and it has to be. There
                 is no source behind it: the rows *are* the snapshot, so a
                 copy without one is a visual that can never draw anything
                 and has no way to be given data. That one carries the
                 pinned rows across as its own first snapshot.

    `created_by` is whoever asked for the copy, not whoever wrote the
    original. They are the one who has to answer for it now.
    """
    from django.utils.text import slugify

    base = slugify(f"{visual.slug}-copy")[:40] or "visual-copy"
    slug, n = base, 2
    while Visual.objects.filter(slug=slug).exists():
        slug = f"{base}-{n}"
        n += 1

    copy = Visual.objects.create(
        slug=slug,
        title=f"{visual.title} (copy)",
        status=Visual.DRAFT,
        source_kind=visual.source_kind,
        query=visual.query,
        bucket_path=visual.bucket_path,
        template=visual.template,
        config=dict(visual.config or {}),
        spec=dict(visual.spec or {}),
        datasets=list(visual.datasets or []),
        allow_live=visual.allow_live,
        created_by=actor,
    )
    if visual.source_kind == INLINE:
        source = visual.pinned_snapshot or visual.snapshots.order_by("-version").first()
        if source is not None:
            snapshot = VisualSnapshot.objects.create(
                visual=copy, version=1, data=source.data, created_by=actor
            )
            copy.pinned_snapshot = snapshot
            copy.save(update_fields=["pinned_snapshot"])

    AuditLogEntry.objects.create(
        actor=actor,
        action="visual:duplicate",
        target_table="visuals",
        target_ids=[copy.slug],
        after={"copied_from": visual.slug},
        reason=f"{copy.slug} copied from {visual.slug}",
    )
    return copy
