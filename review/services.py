"""The audited write path (SCOPE.md §2.2, boundary §6.5).

Every mutation of crawler data flows through here: the boundary is
checked (mirroring the datadesk_rw column grants — Postgres enforces it
anyway, this makes the refusal a clean error instead of a database
exception), the before/after values are captured, and an append-only
audit entry records actor, targets, and reason. Reverts apply the
`before` values back through the same path as a compensating action —
history is never edited.
"""

import json

import ftfy
from django.core.serializers.json import DjangoJSONEncoder
from django.db import router, transaction

from audit.models import AuditLogEntry
from datasets.schema import FIELDS as SCHEMA_FIELDS
from explorer.models import (
    Article,
    ArticleEnrichment,
    ArticlePlaceManual,
    BylineNormalization,
    BylineReviewCandidate,
    CandidateLink,
    Dataset,
    DatasetSource,
    PipelineRework,
    Source,
)
from review import audit_shapes


class BoundaryViolation(Exception):
    """A write outside the SCOPE.md §6.5 column boundary."""


# The app-side mirror of infra/sql/create_crawler_write_role.sql.
#: What the schema says a publisher record holds, minus the one field
#: that is its identity rather than a value on it -- and the paywall
#: panel, which is not schema fields: a checkbox, an amount and the
#: period it covers are three shapes the schema's rules do not have.
#:
#: `auth_secret_name` is here so the paywall page can record where a
#: credential was stored, and it is never typed: it is derived from the
#: host by `review.credentials.secret_name_for` after Secret Manager has
#: accepted the write. The two paths where somebody could name one are
#: closed separately -- the source form writes only the keys it builds
#: itself, and `importable_fields` takes it back out, so no spreadsheet
#: can point a publisher at another publisher's credentials.
#:
#: Not `auth_config`: those are the extractor's parameters, written by
#: whoever automates a publisher's sign-in.
WRITABLE_SOURCE_FIELDS = tuple(
    field.key for field in SCHEMA_FIELDS if field.key != "host"
) + (
    "has_paywall",
    "subscription_cost",
    "subscription_period",
    "login_url",
    "auth_secret_name",
)

#: A source's operational state. The console is the crawler's control plane
#: (decided 2026-12-09): a person pauses a publisher, or resumes one the
#: crawler paused because the site refused it, and nothing else does that
#: but hand-written SQL. Kept apart from `WRITABLE_SOURCE_FIELDS`, which is
#: editorial metadata: these are written only by `review.paused_sources`,
#: never by the source form, and never by a spreadsheet
#: (`review.imports._NOT_IMPORTABLE`).
SOURCE_STATE_FIELDS = ("status", "paused_at", "paused_reason")

WRITABLE = {
    # enrichment_attempts: set to 0 by a rewind (dispositions, reconcile), never
    # to anything else -- see the grant's note in create_crawler_write_role.sql.
    Article: (
        "author",
        "title",
        "raw",
        "text",
        "status",
        "wire_check_status",
        "enrichment_attempts",
    ),
    # The discovery queue's only write to the crawler's link table, and
    # it is two columns. `status` returns a URL to the pipeline by
    # setting it back to 'discovered'; `meta` carries what the reviewer
    # decided it is, under `review_verdict`, which is what stops the
    # pipeline re-classifying it with the model that misjudged it.
    # Nothing here deletes or creates a link.
    # See docs/DISCOVERY_REVIEW_QUEUE.md section 9.
    CandidateLink: ("status", "meta"),
    ArticleEnrichment: (
        "skip_reason",
        "geo_skip_reason",
        # A reviewer can correct a scope the model got wrong. Use
        # set_scope() rather than writing these directly, so the
        # confidence is cleared with the value.
        "scope",
        "scope_confidence",
    ),
    # From the schema, which is the one place that says what a publisher
    # record is. This list was maintained by hand beside four others and
    # they disagreed: `meta.state` could not be written at all for a
    # while, and `meta.frequency` was raised as a defect by a queue that
    # then refused to apply the fix.
    #
    # Keys inside `meta` are named one at a time rather than opening the
    # column, which is what keeps the boundary a boundary: everything in
    # that blob the schema does not declare stays unwritable.
    #
    # The host is not here. It is the record's identity -- changing it
    # makes a different publisher -- so it is written when a record is
    # created and never edited afterwards.
    Source: WRITABLE_SOURCE_FIELDS + SOURCE_STATE_FIELDS,
    Dataset: (
        "name",
        "description",
        "meta",
        "cron_enabled",
        "owner_name",
        "owner_email",
    ),
    # THE ONE CREATABLE ROW THAT IS ALSO REVISABLE, and the reason is the
    # unique constraint: there is one decision per (dataset, byline string),
    # so re-deciding a string has to be the same row. Every other creatable
    # table takes a second row instead and keeps the first as history.
    #
    # `applied_at` is in here because clearing it is how a re-decision asks
    # the crawler to write the new names over the old ones; leaving it set
    # would record a decision the corpus never received.
    # CLOSED BY A PERSON (decided 2026-12-09: the console is the crawler's
    # control plane). A rework row no stage will serve stays open for ever;
    # explorer/owed.py closes one with `done_at` and an outcome naming the
    # console and the reason. Nothing else about a row is revised here.
    PipelineRework: ("done_at", "outcome"),
    BylineNormalization: (
        "canonical_names",
        "decision",
        "reason",
        "decided_by",
        "decided_at",
        "applied_at",
        "articles_updated",
    ),
}

# Phase 4 (SCOPE.md §2.5): what may be created, and the one thing that
# may be deleted — membership rows, because they are a mapping, not a
# record. Mirrors the INSERT/DELETE grants in
# infra/sql/create_crawler_write_role.sql.
# `ArticlePlaceManual` is the first row the console creates that is not
# dataset maintenance. It is narrow on purpose: one table, insert only,
# and every row carries who added it and when. The crawler rebuilds the
# geoid set from it rather than the console writing geoids directly --
# datadesk never writes `article_geoids`, which stays the pipeline's.
# A byline decision is a record like a manual place: who said what a byline
# string means, in a table the crawler reads and applies. The queue row beside
# it is NOT a record -- the crawler recomputes `byline_review_candidates`
# wholesale every night, so a worked row being removed is a cache being kept
# current, which is why it is deletable and a decision is not.
CREATABLE = (
    Source,
    Dataset,
    DatasetSource,
    ArticlePlaceManual,
    PipelineRework,
    BylineNormalization,
)
# A MANUAL PLACE CAN BE TAKEN BACK (user, 2026-12-07). It was insert-only, as
# "a record of what a person said" -- so a misclick (Grandview set on a
# Greenview story) could be undone nowhere: Revert on its creation was refused,
# Revert on the session withdrew nothing, and the row had to be deleted in the
# database by hand. The record is the audit log, which keeps every removed
# row's values; reverting the creation deletes the row through it.
DELETABLE = (DatasetSource, BylineReviewCandidate, ArticlePlaceManual)

# Every model the audited path can touch, for resolving revert targets.
_BY_TABLE = {
    model._meta.db_table: model for model in {*WRITABLE, *CREATABLE, *DELETABLE}
}

#: The queues record what they asked about, not the table it lives in:
#: `article`, where the audited write path records `articles`. Both name
#: the same rows, and a revert of a session of decisions has to resolve
#: the one to the other.
SUBJECT_MODELS = {"article": Article}


def _read(obj, field):
    """A field, or a key inside a JSON column when the name is dotted."""
    column, _, key = field.partition(".")
    value = getattr(obj, column, None)
    return (value or {}).get(key) if key else value


def _write(obj, field, value):
    """The setter for the same. A dotted write replaces the key and leaves
    the rest of the blob alone -- writing the whole column would silently
    drop whatever else the record kept there."""
    column, _, key = field.partition(".")
    if not key:
        setattr(obj, column, value)
        return
    blob = dict(getattr(obj, column, None) or {})
    blob[key] = value
    setattr(obj, column, blob)


def _as_json(values):
    """`values` as the audit log can store them.

    A date has no JSON form, so a change that writes one -- a source's
    `paused_at` -- failed the audit entry and with it the whole write. Kept as
    ISO-8601 text, which is also what a revert writes back: a date field
    parses it.
    """
    return json.loads(json.dumps(values, cls=DjangoJSONEncoder))


def audited_update(actor, instances, changes, action, reason="", events=True):
    """Apply `changes` to each instance and record one audit entry.

    An owner written to a source is also an outlet event
    (visuals.outlet_events.record_owner_edits), so no page can overwrite an
    owner without leaving its history. `events=False` is for the one caller
    that is itself recording an event and writing it through.

    `instances` are rows of one crawler model; `changes` maps field →
    new value, all within the write boundary. Returns the audit entry.

    Ordering: the row updates are held open in a transaction on the
    write alias while the audit entry commits, then the rows commit. A
    failed row write therefore rolls everything back; the narrow failure
    window (audit committed, row commit fails) errs toward an audit
    entry for an unapplied change — recorded intent — never the reverse.
    """
    instances = list(instances)
    if not instances:
        raise ValueError("Nothing to update")
    model = type(instances[0])
    allowed = WRITABLE.get(model)
    if allowed is None:
        raise BoundaryViolation(f"{model.__name__} is not writable")
    outside = set(changes) - set(allowed)
    if outside:
        raise BoundaryViolation(
            f"{model.__name__} fields outside the write boundary: {sorted(outside)}"
        )

    before = {
        str(obj.pk): {field: _read(obj, field) for field in changes}
        for obj in instances
    }

    write_alias = router.db_for_write(model)
    columns = sorted({field.partition(".")[0] for field in changes})
    with transaction.atomic(using=write_alias):
        for obj in instances:
            for field, value in changes.items():
                _write(obj, field, value)
            obj.save(using=write_alias, update_fields=columns)
        entry = AuditLogEntry.objects.create(
            actor=actor,
            action=action,
            target_table=model._meta.db_table,
            target_ids=list(before),
            before=_as_json(before),
            after=_as_json(dict(changes)),
            reason=reason,
        )
    if events and model is Source:
        from visuals.outlet_events import record_owner_edits

        record_owner_edits(actor, before, changes, entry)
    return entry


def _locked(model, write_alias, by_pk):
    """The rows named by `by_pk`, locked on the write connection.

    One query, `FOR UPDATE`, inside the caller's transaction. Read a row
    at a time and unlocked, an edit made between the read and the save
    was lost, and the audit entry's `before` said the value the editor
    never saw. Keyed by the pk as a string: audit entries carry pks as
    JSON keys, and the crawler's are strings already.
    """
    return {
        str(obj.pk): obj
        for obj in model.objects.using(write_alias)
        .select_for_update()
        .filter(pk__in=list(by_pk))
    }


def revert(actor, entry, reason=""):
    """Apply an audit entry's `before` values back, as a new audited action.

    Rows that no longer exist are skipped and named in the compensating
    entry's reason rather than failing the rest.
    """
    if audit_shapes.shape_of(entry) == audit_shapes.SESSION:
        return _revert_session(actor, entry, reason)
    model = _BY_TABLE.get(entry.target_table)
    if model is None:
        raise BoundaryViolation(f"{entry.target_table} is not writable")
    if entry.before is None:
        return _revert_creation(actor, entry, model, reason)
    if entry.after is None:
        return _revert_deletion(actor, entry, model, reason)

    write_alias = router.db_for_write(model)
    missing = []
    reverted_ids = []
    before = {}

    with transaction.atomic(using=write_alias):
        found = _locked(model, write_alias, entry.before or {})
        for pk, values in (entry.before or {}).items():
            obj = found.get(str(pk))
            if obj is None:
                missing.append(pk)
                continue
            before[pk] = {field: _read(obj, field) for field in values}
            for field, value in values.items():
                _write(obj, field, value)
            obj.save(
                using=write_alias,
                update_fields=sorted({f.partition(".")[0] for f in values}),
            )
            reverted_ids.append(pk)

        note = reason or f"revert of audit entry {entry.pk}"
        if missing:
            note += f" (rows no longer present: {', '.join(missing)})"
        applied = {pk: (entry.before or {})[pk] for pk in reverted_ids}
        compensating = AuditLogEntry.objects.create(
            actor=actor,
            action=f"revert:{entry.action}",
            target_table=entry.target_table,
            target_ids=reverted_ids,
            before=before,
            after=applied,
            reason=note,
            reverts=entry,
        )
    if model is Source and any("owner" in v for v in applied.values()):
        from visuals.outlet_events import record_owner_edits

        for pk, values in applied.items():
            if "owner" in values:
                record_owner_edits(
                    actor, {pk: before[pk]}, {"owner": values["owner"]}, compensating
                )
    return compensating


# Repair encoding, don't editorialize: ftfy's default also uncurls smart
# quotes and similar typography, which would rewrite text that was never
# broken. This config fixes mojibake and nothing else.
_FTFY_CONFIG = ftfy.TextFixerConfig(uncurl_quotes=False)


def repair_text(value):
    return ftfy.fix_text(value, config=_FTFY_CONFIG)


def audited_update_rows(actor, model, rows, action, reason="", reverts=None):
    """Like audited_update, but each row carries its own values — the
    import apply path (SCOPE.md §2.4). `rows` maps pk → {field: value}.
    Fields must sit inside the write boundary; missing rows fail the
    whole batch (the diff ran moments earlier — a vanished row means
    the corpus moved under us, and half-applied batches are worse than
    a retry). Returns the audit entry, whose before/after are per-id
    maps, the shape revert() expects.
    """
    allowed = WRITABLE.get(model)
    if allowed is None:
        raise BoundaryViolation(f"{model.__name__} is not writable")
    fields = {field for values in rows.values() for field in values}
    outside = fields - set(allowed)
    if outside:
        raise BoundaryViolation(
            f"{model.__name__} fields outside the write boundary: {sorted(outside)}"
        )
    if not rows:
        raise ValueError("Nothing to update")

    write_alias = router.db_for_write(model)
    before = {}
    with transaction.atomic(using=write_alias):
        found = _locked(model, write_alias, rows)
        for pk, values in rows.items():
            obj = found.get(str(pk))
            if obj is None:
                raise ValueError(f"Row {pk} no longer exists")
            before[pk] = {field: _read(obj, field) for field in values}
            for field, value in values.items():
                _write(obj, field, value)
            obj.save(
                using=write_alias,
                update_fields=sorted({f.partition(".")[0] for f in values}),
            )
        entry = AuditLogEntry.objects.create(
            actor=actor,
            action=action,
            target_table=model._meta.db_table,
            target_ids=list(rows),
            before=before,
            after=dict(rows),
            reason=reason,
            reverts=reverts,
        )
    return entry


def _row_values(obj):
    """Every concrete field, JSON-safe, for creation/deletion audit records.

    The docstring said JSON-safe and the code returned the raw attribute,
    which is the same thing right up until a creatable model has a
    datetime on it. `ArticlePlaceManual.added_at` is `auto_now_add`, so
    the value exists only AFTER the insert -- the row was written, the
    audit entry then raised `TypeError: Object of type datetime is not
    JSON serializable`, and the transaction took the row back out. A
    reviewer saw a 500 and no decision recorded.

    Coerced here rather than at the one call site, because the promise is
    made here and every future creatable model inherits it.
    """
    import datetime as _dt
    import decimal
    import uuid

    values = {}
    for field in type(obj)._meta.concrete_fields:
        value = getattr(obj, field.attname)
        if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
            value = value.isoformat()
        elif isinstance(value, decimal.Decimal):
            # str, not float: a float loses cents on a subscription cost.
            value = str(value)
        elif isinstance(value, uuid.UUID):
            value = str(value)
        values[field.attname] = value
    return values


def audited_create(actor, instances, action, reason="", reverts=None):
    """Create rows with a full-values audit record (before=None)."""
    instances = list(instances)
    if not instances:
        raise ValueError("Nothing to create")
    model = type(instances[0])
    if model not in CREATABLE:
        raise BoundaryViolation(f"{model.__name__} is not creatable")

    write_alias = router.db_for_write(model)
    with transaction.atomic(using=write_alias):
        for obj in instances:
            obj.save(using=write_alias, force_insert=True)
        after = {str(o.pk): _row_values(o) for o in instances}
        entry = AuditLogEntry.objects.create(
            actor=actor,
            action=action,
            target_table=model._meta.db_table,
            target_ids=list(after),
            before=None,
            after=after,
            reason=reason,
            reverts=reverts,
        )
    return entry


def audited_delete(actor, instances, action, reason="", reverts=None):
    """Delete rows with a full-values audit record (after=None), so a
    revert can recreate them."""
    instances = list(instances)
    if not instances:
        raise ValueError("Nothing to delete")
    model = type(instances[0])
    if model not in DELETABLE:
        raise BoundaryViolation(f"{model.__name__} is not deletable")

    write_alias = router.db_for_write(model)
    before = {str(o.pk): _row_values(o) for o in instances}
    with transaction.atomic(using=write_alias):
        for obj in instances:
            obj.delete(using=write_alias)
        entry = AuditLogEntry.objects.create(
            actor=actor,
            action=action,
            target_table=model._meta.db_table,
            target_ids=list(before),
            before=before,
            after=None,
            reason=reason,
            reverts=reverts,
        )
    return entry


def _revert_session(actor, entry, reason=""):
    """Undo a session of queue decisions.

    A queue decision is two writes, and only one of them is on the
    article. The status went back to the crawler; the answer went to
    `ReviewDecision`, which is what stops the queue asking again
    (review/queue.py `_without_answered`). Putting the status back and
    leaving the answer standing would rewind the article out of sight:
    no longer disposed, and never asked about again.

    So both come back. The statuses are written through the audited path,
    and the decisions they answered are withdrawn, which returns the
    articles to the queue for somebody to decide again.
    """
    from review.models import ReviewDecision

    model = SUBJECT_MODELS.get(entry.target_table)
    if model is None:
        raise BoundaryViolation(f"{entry.target_table} is not a subject with rows")

    from review.geography import GEOGRAPHY_QUEUE_KEY

    if entry.action == f"review.{GEOGRAPHY_QUEUE_KEY}.decide":
        return _revert_geography_session(actor, entry, reason)

    recorded = audit_shapes.by_id(entry.before)
    wanted = {
        row_id: {"status": values["status"]}
        for row_id, values in recorded.items()
        if values.get("status")
    }
    present = {
        str(pk)
        for pk in model.objects.filter(pk__in=list(wanted)).values_list("pk", flat=True)
    }
    rows = {row_id: values for row_id, values in wanted.items() if row_id in present}
    if not rows:
        raise BoundaryViolation(
            "None of the articles this session decided are still there to write."
        )

    missing = sorted(set(wanted) - present)
    # Counted before the write, so the note says what the revert did even
    # though the decisions live in the other database and cannot join the
    # same transaction.
    answered = ReviewDecision.objects.filter(
        subject_type=entry.target_table, subject_id__in=list(rows)
    )
    withdrawn = answered.count()

    note = reason or f"revert of audit entry {entry.pk}"
    if missing:
        note += f" (rows no longer present: {', '.join(missing)})"
    note += (
        f"; {withdrawn} decision{'' if withdrawn == 1 else 's'} withdrawn, "
        "so the queue asks again"
    )

    compensating = audited_update_rows(
        actor,
        model,
        rows,
        action=f"revert:{entry.action}",
        reason=note,
        reverts=entry,
    )
    answered.delete()
    return compensating


def _revert_geography_session(actor, entry, reason=""):
    """Undo a session of geography decisions.

    A geography decision changes no status: it writes places
    (`ArticlePlaceManual`, under its own creation entry) and the answer
    (`ReviewDecision`). So the session's revert is the revert of each
    creation its decisions recorded -- the places removed and the
    decisions withdrawn -- and one entry here marking the session undone.
    A decision that wrote no places ("No place in it") is withdrawn alone.
    """
    from review.geography import GEOGRAPHY_QUEUE_KEY
    from review.models import ReviewDecision

    decisions = ReviewDecision.objects.filter(
        queue=GEOGRAPHY_QUEUE_KEY,
        subject_type=entry.target_table,
        subject_id__in=[str(i) for i in entry.target_ids],
    )
    creations = sorted(
        {d.wrote.get("audit") for d in decisions if isinstance(d.wrote, dict)} - {None}
    )
    undone = []
    for pk in creations:
        created = AuditLogEntry.objects.filter(pk=pk).first()
        if created is None or created.reverted_by.exists():
            continue
        try:
            _revert_creation(actor, created, ArticlePlaceManual, "")
        except BoundaryViolation:
            continue  # its places are already gone; the decision still goes
        undone.append(pk)
    leftover = decisions.count()
    decisions.delete()
    note = reason or f"revert of audit entry {entry.pk}"
    note += (
        f"; places of {len(undone)} decision{'' if len(undone) == 1 else 's'} "
        f"removed (entries {', '.join(map(str, undone)) or 'none'})"
    )
    if leftover:
        note += f"; {leftover} more withdrawn"
    return AuditLogEntry.objects.create(
        actor=actor,
        action=f"revert:{entry.action}",
        target_table=entry.target_table,
        target_ids=list(entry.target_ids),
        before=entry.after,
        after=None,
        reason=note,
        reverts=entry,
    )


def _revert_creation(actor, entry, model, reason):
    """Reverting a creation is a deletion — possible only where the
    boundary allows deletes at all."""
    if model not in DELETABLE:
        raise BoundaryViolation(
            f"Cannot revert a {model.__name__} creation: the write boundary "
            "has no DELETE there. Correct the row instead."
        )
    instances = list(model.objects.filter(pk__in=entry.target_ids))
    if not instances:
        raise BoundaryViolation(
            "None of the rows this entry created are still there to remove."
        )
    note = reason or f"revert of audit entry {entry.pk}"
    withdrawn = _decisions_that_wrote(entry) if model is ArticlePlaceManual else None
    if withdrawn is not None:
        count = withdrawn.count()
        note += (
            f"; {count} decision{'' if count == 1 else 's'} withdrawn, "
            "so the queue asks again"
        )
    compensating = audited_delete(
        actor,
        instances,
        action=f"revert:{entry.action}",
        reason=note,
        reverts=entry,
    )
    # The places came from a geography decision, and the decision is what
    # stops the queue asking. Removing the places and leaving the answer
    # would leave the story answered with nothing.
    if withdrawn is not None:
        withdrawn.delete()
    return compensating


def _decisions_that_wrote(entry):
    """The geography decisions whose places this creation entry wrote
    (`apply_geography` records the entry's pk in `wrote["audit"]`)."""
    from review.geography import GEOGRAPHY_QUEUE_KEY
    from review.models import ReviewDecision

    return ReviewDecision.objects.filter(
        queue=GEOGRAPHY_QUEUE_KEY, wrote__audit=entry.pk
    )


def _revert_deletion(actor, entry, model, reason):
    """Reverting a deletion recreates the recorded rows."""
    instances = [model(**values) for values in (entry.before or {}).values()]
    return audited_create(
        actor,
        instances,
        action=f"revert:{entry.action}",
        reason=reason or f"revert of audit entry {entry.pk}",
        reverts=entry,
    )


def set_scope(actor, enrichment_rows, scope, reason=""):
    """Record a human's scope decision on enrichment records.

    The confidence is cleared, not set high. `scope_confidence` is the
    model's estimate of its own answer; a person's answer has no such
    number, and writing 1.0 would make every human correction look like
    the model's most certain prediction wherever confidence is filtered
    or charted.
    """
    return audited_update(
        actor,
        enrichment_rows,
        {"scope": scope, "scope_confidence": None},
        action="review:set_scope",
        reason=reason,
    )
