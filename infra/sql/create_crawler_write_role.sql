-- The audited write role for review/cleanup (SCOPE.md §2.2, boundary §6.5).
--
-- Column-level grants: Postgres enforces the boundary, so an app bug
-- cannot touch a column the pipeline owns. The app gates who may use the
-- role (editor/admin) and records every write in the append-only audit
-- log with actor, before/after, and reason.
--
-- Articles are corrected, never created or destroyed: no INSERT or
-- DELETE there. Phase 4 (dataset management) adds creation of sources
-- and datasets and membership changes — the only DELETE anywhere is
-- dataset_sources rows, because membership is a mapping, not a record.
--
-- SELECT comes with it: an UPDATE without SELECT cannot read the row it
-- is changing (RETURNING, WHERE on current values), and the ORM reads
-- before it writes.
--
-- Run as mizzou_user against mizzou, like the read role. Created through
-- psql, not the Cloud SQL API, so the role never joins cloudsqlsuperuser.
-- The password is passed as :pw (apply.sh reads crawler-rw-password).
--
--   ./infra/sql/apply.sh create_crawler_write_role.sql

\set ON_ERROR_STOP on

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'datadesk_rw') THEN
    CREATE ROLE datadesk_rw LOGIN;
  END IF;
END
$$;
ALTER ROLE datadesk_rw PASSWORD :'pw';

GRANT CONNECT ON DATABASE mizzou TO datadesk_rw;
GRANT USAGE ON SCHEMA public TO datadesk_rw;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO datadesk_rw;
ALTER DEFAULT PRIVILEGES FOR ROLE mizzou_user IN SCHEMA public
  GRANT SELECT ON TABLES TO datadesk_rw;

-- The boundary. Everything not listed here stays impossible.
--
-- `metadata` is here so a decision reaches the pipeline. The crawler
-- raises a hold from the article's own fields, so a claim a reviewer
-- has answered is raised again by the next run that reads those fields:
-- held, released from the console, held again, with the reviewer's
-- decision undone by a stage that never knew it was made. The console
-- writes the answer onto the article, under `review_decided`, because
-- the two databases do not join and that is the only place both can
-- see it.
--
-- The crawler writes this column too -- the hold note lives beside the
-- decisions -- so both sides read and merge rather than replace. The
-- console never writes a bare object over it.
--
-- enrichment_attempts is written by a rewind, which sets it to 0. A
-- rewind that leaves the count alone is not a rewind: enrichment selects
-- `status = 'labeled' AND enrichment_attempts < max_attempts`, so an
-- article that failed three times before anybody looked at it would sit
-- at `labeled` where no stage selects it again. The column was added to
-- the write set without this grant, and every submit that rewound a row
-- answered 500.
---
--- syndicated_from_source_id is the credit side of a wire ruling: which
--- newsroom a copy came FROM, written when a reviewer marks one newsroom
--- HOME on the byline page. IT HAPPENED AGAIN, exactly as described just
--- above -- the column shipped in the write set with no grant, and the
--- first byline page submitted after the deploy answered 500 with
--- `permission denied for table articles`. A column-level grant is not
--- implied by adding a column, by a migration, or by SELECT already being
--- held on it; the UPDATE list here is the only thing that confers it.
GRANT UPDATE (author, title, raw, text, status, wire_check_status,
              metadata, enrichment_attempts, syndicated_from_source_id)
  ON articles TO datadesk_rw;
-- scope and scope_confidence are here so a reviewer can correct a
-- mislabelled scope from the review queue. When a person sets the
-- scope, scope_confidence is written as NULL: confidence is the model's
-- estimate of its own answer, and a human answer does not have one.
-- Writing 1.0 instead would make human decisions look like the model's
-- most certain predictions in every confidence filter and chart.
GRANT UPDATE (skip_reason, geo_skip_reason, scope, scope_confidence)
  ON article_enrichment TO datadesk_rw;
-- `metadata` carries the state, which is a required field of a publisher
-- record. Postgres grants a column, not a key inside one, so this is wider
-- than the application allows -- review/services.py permits `meta.state`
-- and nothing else in that blob. The narrower list is the one a reviewer
-- can act through; this only has to stop being the thing that refuses.
--
-- The paywall panel is on this list too: whether a publication has one,
-- what a subscription costs and where a person signs in are edited on the
-- record. Not `auth_secret_name` and not `auth_config` -- those are the
-- crawler's login automation, and the secret they name is the one thing
-- here that must not be settable through the console.
-- `auth_secret_name` is on it so the paywall page can record where a
-- credential was stored. The name is derived from the host and never
-- typed; the secret itself is in Secret Manager, in the crawler's
-- project, and nothing in this database holds a password.
--
-- `status`, `paused_at` and `paused_reason`: the console is the crawler's
-- control plane (decided 2026-12-09). The crawler pauses a source a site
-- refuses (crawler #790) and only a person can say the refusal is over, so
-- without these the pause was a dead end that only hand-written SQL could
-- lift. Written by `review.paused_sources` with an audit entry and a reason;
-- never by an import.
GRANT UPDATE (canonical_name, city, county, owner, type, metadata,
              has_paywall, subscription_cost, subscription_period, login_url,
              auth_secret_name, status, paused_at, paused_reason)
  ON sources TO datadesk_rw;

-- The discovery review queue's one verb that writes
-- (docs/DISCOVERY_REVIEW_QUEUE.md §9). A URL rejected before extraction
-- leaves no article row, no status and no telemetry -- nothing
-- downstream can see that it was lost -- so restoring one is the only
-- repair for a type II error, and it has to happen here or not at all.
--
-- `status` alone, and no INSERT or DELETE: the console does not create
-- candidate links and does not destroy them. Setting it to `discovered`
-- puts the URL back where the pipeline picks it up on the next run.
--
-- `meta` carries the verdict itself, under `review_verdict`
-- (lnic_contracts.discovery_verdict). The status says "fetch this
-- again"; the verdict says what the reviewer decided it is, which is
-- what stops the pipeline re-classifying it with the model that
-- misjudged it in the first place. Restoring a URL without it is half an
-- answer -- a reviewer who said "opinion" got the article enriched.
--
-- Narrow on purpose. This is the console's only write to a table the
-- crawler fills, and every other column on it -- the URL, the source,
-- when it was found -- is the crawler's record of what it saw, which a
-- reviewer has no business editing.
GRANT UPDATE (status, meta) ON candidate_links TO datadesk_rw;

-- Phase 4: dataset management (SCOPE.md §2.4). Creation columns include
-- the NOT-NULL-without-server-default pair on sources; everything else
-- falls to the table defaults.
GRANT INSERT (id, host, host_norm, canonical_name, city, county, owner,
              type, status, metadata,
              rss_consecutive_failures, rss_transient_failures)
  ON sources TO datadesk_rw;
GRANT INSERT (id, slug, label, name, description, metadata, cron_enabled,
              owner_name, owner_email)
  ON datasets TO datadesk_rw;
GRANT UPDATE (name, description, metadata, cron_enabled,
              owner_name, owner_email)
  ON datasets TO datadesk_rw;
GRANT INSERT (id, dataset_id, source_id, legacy_host_id, legacy_meta)
  ON dataset_sources TO datadesk_rw;
GRANT DELETE ON dataset_sources TO datadesk_rw;

-- Whole-table INSERT on the two tables the console CREATES rows in.
--
-- Both are crawler-owned tables that exist for the console to write: a
-- human's geography, and the record that a review decision rewound
-- something. Whole-table rather than column-level because every column
-- is the console's to fill -- there is no pipeline-owned column on
-- either -- and because both take their id from a sequence, which needs
-- its own grant. An INSERT that cannot reach the sequence fails with
-- "permission denied for sequence", which reads like a different
-- problem entirely.
--
-- SELECT is already held (GRANT SELECT ON ALL TABLES above) and is
-- needed: the console reads outstanding rework rows before writing, so
-- asking twice is the same ask.
--
-- No DELETE on a rework row (a manual place may be taken back: below). A
-- manual place is a record of what a person said; a rework row is closed,
-- never removed, and closed is the record of what happened.
--
-- A rework row IS closed here, by a person, when no stage will serve it
-- (decided 2026-12-09: the console is the crawler's control plane). Only
-- `done_at` and `outcome`; explorer/owed.py writes the outcome as
-- "closed in datadesk: <reason>" with an audit entry.
--
-- Both grants existed only in production, applied by hand, and were
-- written down nowhere: rebuilding this role from this file would have
-- left manual geography unable to save. `pipeline_rework` was missed
-- entirely -- the nightly reconciliation moved two articles and then
-- failed on "permission denied for table pipeline_rework", which is how
-- this was found.
GRANT INSERT ON article_places_manual TO datadesk_rw;
-- DELETE (user, 2026-12-07): a manual place set by mistake (Grandview on a
-- Greenview story) could be undone nowhere -- Revert was refused for want of
-- this grant. The console deletes one only by reverting the entry that
-- created it (review/services.py `_revert_creation`), and the audit log keeps
-- the removed row's values. Still no UPDATE: a place is corrected by taking
-- it back and saying the right one.
GRANT DELETE ON article_places_manual TO datadesk_rw;
GRANT USAGE ON SEQUENCE article_places_manual_id_seq TO datadesk_rw;
GRANT INSERT ON pipeline_rework TO datadesk_rw;
GRANT USAGE ON SEQUENCE pipeline_rework_id_seq TO datadesk_rw;
GRANT UPDATE (done_at, outcome) ON pipeline_rework TO datadesk_rw;

-- Byline review (crawler #660, #661). Two tables, and they are not the same
-- kind of thing.
--
-- `byline_normalizations` is the record: one row per (dataset, byline string)
-- saying which people it names, which the crawler applies to `articles.author`
-- every night. INSERT and UPDATE, and UPDATE is the exception to the rule
-- above -- the unique constraint means there is one row per string, so
-- re-deciding a string is the same row rather than a second one. No DELETE: a
-- decision made is not the console's to erase.
--
-- `byline_review_candidates` is a cache. The crawler DELETEs and rewrites a
-- dataset's rows wholesale every night, so the console removing a row it has
-- just worked is keeping that cache current, not revising a record. DELETE
-- only -- the console never computes a candidate, it answers one.
--
-- Neither takes an id from a sequence, so neither needs a sequence grant: the
-- ids are uuids the application supplies.
--
-- This was missed when the page shipped, and submitting any decision failed as
-- "permission denied for table byline_normalizations" -- in production only,
-- because the suite creates its own database and owns every table in it.
GRANT INSERT, UPDATE ON byline_normalizations TO datadesk_rw;
GRANT DELETE ON byline_review_candidates TO datadesk_rw;

\echo ''
\echo 'whole-table grants held by datadesk_rw (expect the two INSERTs):'
SELECT table_name, privilege_type
FROM information_schema.role_table_grants
WHERE grantee = 'datadesk_rw' AND privilege_type <> 'SELECT'
ORDER BY table_name, privilege_type;

\echo ''
\echo 'column grants held by datadesk_rw (expect only the boundary):'
SELECT table_name, column_name, privilege_type
FROM information_schema.column_privileges
WHERE grantee = 'datadesk_rw'
ORDER BY table_name, column_name;
