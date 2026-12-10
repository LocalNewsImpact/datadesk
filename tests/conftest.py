"""Shared test fixtures."""

import os

import pytest


def pytest_report_header(config):
    """Say which database the run is against, at the top of the output.

    A run without one falls back to sqlite, which accepts SQL Postgres
    refuses -- that is how a `?|` on a text column and a DISTINCT over a
    `json` column both shipped green. `make test` and CI configure
    Postgres; a bare `pytest` does not, and should say so rather than
    pass quietly.
    """
    host = os.environ["DATADESK_TEST_DB_HOST"]
    port = os.environ.get("DATADESK_TEST_DB_PORT", "5432")
    return f"database: postgres at {host}:{port}"


NO_DATABASE = (
    "No test database. This suite runs on Postgres, because production "
    "does -- sqlite accepts SQL Postgres refuses, and three defects "
    "reached production through a green sqlite run.\n\n"
    "    make test        starts the database and runs this\n"
    "    make test-db     starts it on its own\n\n"
    "Set DATADESK_TEST_DB_HOST/PORT/USER/PASSWORD to point somewhere else."
)


def pytest_configure(config):
    # Refused rather than warned. Without a database the run falls back to
    # sqlite, where the crawler fixtures fail on DDL sqlite cannot parse --
    # a wall of "near AS: syntax error" that says nothing about the cause.
    if "DATADESK_TEST_DB_HOST" not in os.environ:
        raise pytest.UsageError(NO_DATABASE)


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    """Serve static files without the hashed manifest during tests.

    Production uses WhiteNoise's manifest storage, which refuses to render
    a page referencing a file collectstatic has not processed. That is the
    right behaviour when deployed and useless in a test run, where
    rendering a page would otherwise fail on missing CSS rather than on
    anything real. (Pattern from NewsSourceDirectory tests/conftest.py.)
    """
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        },
    }


@pytest.fixture(autouse=True)
def fresh_cache(settings):
    """A per-process cache, emptied around every test.

    Production shares one cache across instances through a database
    table, because the service scales to zero and a per-process cache is
    empty on most requests. Tests want the opposite: isolation, no
    database round trip, and no dependence on the `django_db` mark just
    to clear a cache between tests.
    """
    settings.CACHES = {
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    }
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


# Just enough of the crawler's real schema (MizzouNewsCrawler
# src/models/__init__.py) for the unmanaged explorer models and the raw
# row-count SQL.
#
# The column types are production's, read from information_schema on the
# live database rather than guessed, because the types are what the
# suite is for. `articles.metadata` is `json`, not text: a `json` column
# has no equality operator, so DISTINCT over a row containing one fails
# on Postgres and passes on sqlite. `evidence` is text, not json, so a
# JSON key operator applied to it fails the same way. Declaring these
# TEXT would let both defects through again.
#
# The crawler alias in tests is an empty Postgres database — CrawlerRouter
# keeps migrations out — so tables exist only where a test asks for them,
# and their absence proves the degraded paths.
_CRAWLER_TABLES = {
    "datasets": (
        "(id VARCHAR PRIMARY KEY, slug VARCHAR, label VARCHAR, name "
        "VARCHAR, description TEXT, metadata JSON, cron_enabled BOOLEAN, "
        "owner_name TEXT, owner_email TEXT)"
    ),
    "sources": (
        "(id VARCHAR PRIMARY KEY, host VARCHAR, host_norm VARCHAR, "
        "canonical_name VARCHAR, city VARCHAR, county VARCHAR, owner "
        "VARCHAR, type VARCHAR, status VARCHAR, paused_at TIMESTAMP, "
        "paused_reason TEXT, metadata JSON, "
        "rss_consecutive_failures INTEGER, rss_transient_failures JSONB, "
        "requires_login BOOLEAN DEFAULT FALSE, auth_type VARCHAR(32), "
        "auth_secret_name VARCHAR(128), auth_config JSON, has_paywall "
        "BOOLEAN DEFAULT FALSE, subscription_cost NUMERIC(10, 2), "
        "subscription_period VARCHAR(16), login_url TEXT, operator VARCHAR)"
    ),
    "gazetteer": (
        "(id VARCHAR PRIMARY KEY, dataset_id VARCHAR, source_id VARCHAR, "
        "category VARCHAR, created_at TIMESTAMP)"
    ),
    # The statewide gazetteer (crawler #596, settlements #782): the place
    # search offers an unincorporated settlement as its county from it.
    "gazetteer_features": (
        "(id VARCHAR PRIMARY KEY, state VARCHAR, osm_type VARCHAR, osm_id "
        "VARCHAR, name VARCHAR, name_norm VARCHAR, category VARCHAR, lat "
        "DOUBLE PRECISION, lon DOUBLE PRECISION, place_geoid VARCHAR, "
        "place_name VARCHAR, county_geoid VARCHAR, geocoded_at TIMESTAMP, "
        "tags JSON, created_at TIMESTAMP)"
    ),
    "dataset_sources": (
        "(id VARCHAR PRIMARY KEY, dataset_id VARCHAR, source_id VARCHAR)"
    ),
    "candidate_links": (
        "(id VARCHAR PRIMARY KEY, url VARCHAR, source VARCHAR, source_id "
        # `error_message` is why a link is paused, and the Blocked page
        # reads it to tell a 403 wall from a link held for some other
        # reason. Absent here, that page's query failed 42703 while
        # production answered it.
        "VARCHAR, dataset_id VARCHAR, status VARCHAR, error_message TEXT, "
        # The discovery queue's cohort is cut on `discovered_at`: a link
        # rejected before extraction has no article and so no publish
        # date to group by. `meta` is `json` in production, like
        # articles.metadata, and declaring it TEXT here would hide the
        # same missing-equality-operator defect.
        "discovered_at TIMESTAMP, discovered_by VARCHAR, meta JSON, "
        # NOT NULL with a false default, as in production (crawler
        # d3e4f5a6b7c9): a row always says whether a person supplied it.
        "is_curated BOOLEAN NOT NULL DEFAULT FALSE)"
    ),
    # One row per verification decision. `verification_confidence` is
    # DOUBLE PRECISION and holds a log-odds margin running to thousands,
    # not a probability in 0..1 -- a NUMERIC(3,2) here would pass every
    # test and truncate production's actual values.
    "url_verifications": (
        "(id VARCHAR PRIMARY KEY, candidate_link_id VARCHAR, "
        "verification_job_id VARCHAR, url VARCHAR, "
        "storysniffer_result BOOLEAN, "
        "verification_confidence DOUBLE PRECISION, "
        "verified_at TIMESTAMP, verification_time_ms DOUBLE PRECISION, "
        "previous_status VARCHAR, new_status VARCHAR, "
        "verification_error VARCHAR, retry_count INTEGER, meta JSON, "
        "article_headline VARCHAR, article_excerpt TEXT, "
        "human_label VARCHAR, human_notes TEXT, reviewed_by VARCHAR, "
        "reviewed_at TIMESTAMP, created_at TIMESTAMP, dataset_id VARCHAR)"
    ),
    # What a run did, and what it did it to. Both gained `dataset_id` in
    # the crawler on 2026-09-07; before that a per-dataset question about
    # either meant joining back to candidate_links on URL text.
    "jobs": (
        "(id VARCHAR PRIMARY KEY, job_type VARCHAR, job_name VARCHAR, "
        "started_at TIMESTAMP, finished_at TIMESTAMP, exit_status VARCHAR, "
        "dataset_id VARCHAR, records_processed INTEGER, "
        "records_created INTEGER, records_updated INTEGER, "
        "errors_count INTEGER)"
    ),
    "extraction_telemetry_v2": (
        "(id SERIAL PRIMARY KEY, operation_id VARCHAR, url VARCHAR, "
        "publisher VARCHAR, host VARCHAR, start_time TIMESTAMP, "
        "end_time TIMESTAMP, total_duration_ms INTEGER, "
        "http_status_code INTEGER, content_length INTEGER, "
        "is_success BOOLEAN, error_message TEXT, error_type VARCHAR, "
        "created_at TIMESTAMP, dataset_id VARCHAR, "
        "candidate_link_id VARCHAR)"
    ),
    "articles": (
        "(id VARCHAR PRIMARY KEY, candidate_link_id VARCHAR, dataset_id "
        "VARCHAR, url VARCHAR, title TEXT, author VARCHAR, publish_date "
        "TIMESTAMP, raw TEXT, "
        "text TEXT, text_excerpt VARCHAR(500), raw_gcs_path VARCHAR, "
        "enrichment_attempts SMALLINT, metadata JSON, status VARCHAR, "
        "wire_check_status VARCHAR, wire JSON, "
        # The credit side of a wire ruling (crawler d2e3f4a5b6c7): which
        # newsroom this copy came from, when a reviewer has said so.
        "syndicated_from_source_id VARCHAR, created_at TIMESTAMP, "
        "primary_label VARCHAR, primary_label_confidence DOUBLE PRECISION, "
        "alternate_label VARCHAR, alternate_label_confidence DOUBLE "
        # The same generated column production has (crawler #539). Generated
        # here too, so a fixture that writes content gets the length the
        # queue will filter and sort on, exactly as production does.
        "PRECISION, extracted_at TIMESTAMP, "
        # Naive in production, and the status page subtracts it from an
        # aware `now` -- so it is naive here too, or the fixture proves
        # nothing about the arithmetic that actually runs.
        "entities_extracted_at TIMESTAMP, "
        # Stamped by a trigger in production (crawler #620). Plain and
        # nullable here: the fixtures set it explicitly when a test is
        # about ordering, and a trigger sqlite cannot parse would put
        # every row at the same instant anyway.
        "last_modified TIMESTAMP, "
        "text_length INTEGER GENERATED ALWAYS AS "
        "(length(coalesce(text, raw, text_excerpt, ''))) STORED)"
    ),
    # Byline review: the queue the crawler computes, and the decisions this
    # console writes back into it. Both are the crawler's tables (crawler
    # #660), unmanaged here like every other row in this map.
    "byline_review_candidates": (
        "(id VARCHAR PRIMARY KEY, dataset_id VARCHAR, raw_byline TEXT, "
        "signal VARCHAR, signal_label TEXT, signals JSON, proposed JSON, "
        "variants JSON, differs_by JSON, articles INTEGER, hosts JSON, "
        # `sources`: the byline strings a name was read out of. `group`: every
        # spelling of it, when there is more than one -- quoted, because GROUP
        # is a reserved word.
        'owners JSON, sources JSON, "group" JSON, mismatches JSON, '
        "computed_at TIMESTAMP)"
    ),
    "byline_normalizations": (
        "(id VARCHAR PRIMARY KEY, dataset_id VARCHAR, raw_byline TEXT, "
        "canonical_names JSON, decision VARCHAR, reason TEXT, decided_by "
        "VARCHAR, decided_at TIMESTAMP, applied_at TIMESTAMP, "
        "articles_updated INTEGER, stale_at TIMESTAMP, stale_reason TEXT)"
    ),
    "article_places_manual": (
        "(id SERIAL PRIMARY KEY, article_id TEXT NOT NULL, full_name TEXT, "
        "city TEXT, county TEXT, state TEXT, geoid TEXT, geoid_level TEXT, "
        "is_point BOOLEAN NOT NULL DEFAULT FALSE, added_by TEXT NOT NULL, "
        "added_at TIMESTAMPTZ NOT NULL DEFAULT now(), note TEXT)"
    ),
    "pipeline_rework": (
        "(id SERIAL PRIMARY KEY, record_type TEXT NOT NULL, record_id TEXT NOT NULL, "
        "stage TEXT NOT NULL, reason TEXT, requested_by TEXT NOT NULL, "
        "requested_at TIMESTAMPTZ NOT NULL DEFAULT now(), done_at TIMESTAMPTZ, "
        # As production has it. A bare `attempts INTEGER` here accepted the
        # explicit NULL the model sent, so no test saw the nightly
        # reconcile fail on production's NOT NULL.
        "outcome TEXT, attempts INTEGER NOT NULL DEFAULT 0)"
    ),
    "article_enrichment": (
        "(article_id TEXT PRIMARY KEY, profile_version INTEGER, skip_reason "
        "TEXT, model TEXT, cost_usd NUMERIC(10, 6), enriched_at TIMESTAMPTZ, "
        "is_news_content BOOLEAN, content_gate_reason TEXT, scope TEXT, "
        "scope_confidence DOUBLE PRECISION, subject TEXT, "
        "subject_confidence DOUBLE PRECISION, topic TEXT, topic_confidence "
        "DOUBLE PRECISION, format TEXT, format_confidence DOUBLE PRECISION, "
        "timeframe TEXT, timeframe_confidence DOUBLE PRECISION, user_need "
        "TEXT, user_need_confidence DOUBLE PRECISION, rationales JSON, "
        "point_place TEXT, point_method TEXT, point_support TEXT, "
        "point_geoid TEXT, "
        "point_geoid_level TEXT, point_lat DOUBLE PRECISION, point_lon "
        "DOUBLE PRECISION, point_zcta VARCHAR(5), geoids TEXT, "
        "geo_skip_reason TEXT)"
    ),
    "article_geoids": (
        "(id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, "
        "article_id TEXT, geoid TEXT, geoid_level TEXT, is_primary BOOLEAN, "
        "source TEXT)"
    ),
    "article_people": (
        "(id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, "
        "article_id TEXT, name TEXT, sort_key TEXT, title TEXT, affiliation "
        "TEXT, person_type TEXT, role_in_story TEXT, nature TEXT, "
        "public_figure BOOLEAN, mention_count INTEGER, quotes JSON)"
    ),
    "article_organizations": (
        "(id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, "
        "article_id TEXT, name TEXT, org_type TEXT, boundary TEXT, "
        "role_in_story TEXT, nature TEXT, mention_count INTEGER)"
    ),
    "article_places": (
        "(id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, "
        "article_id TEXT, full_name TEXT, place_type TEXT, city TEXT, "
        "county TEXT, state TEXT, address TEXT, description TEXT, "
        "mention_text TEXT, is_point BOOLEAN, lat DOUBLE PRECISION, lon "
        "DOUBLE PRECISION, geocoder TEXT, geoid TEXT, geoid_level TEXT)"
    ),
    "content_type_detection_telemetry": (
        "(id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, "
        "article_id VARCHAR, detected_type VARCHAR, detection_method "
        "VARCHAR, confidence_score DOUBLE PRECISION, reason VARCHAR, "
        "evidence TEXT)"
    ),
}


# Rules the crawler's write path enforces that a fixture would otherwise
# have to restate. An article's dataset is its candidate link's: the
# crawler's INSERT derives it by primary key (MizzouNewsCrawler#540), so
# a test that puts a link in a dataset and writes an article on it gets
# the same row production would, and the queue's dataset filter -- one
# indexed column on articles, no join -- sees it.
_CRAWLER_RULES = (
    # The crawler's own index (alembic x9y0z1a2b3c4): one outstanding
    # request per record per stage. Tested against, so it is here.
    """
    CREATE UNIQUE INDEX uq_pipeline_rework_outstanding
    ON pipeline_rework (record_type, record_id, stage) WHERE done_at IS NULL
    """,
    """
    CREATE FUNCTION an_article_takes_its_links_dataset() RETURNS trigger AS $$
    BEGIN
        IF NEW.dataset_id IS NULL THEN
            SELECT dataset_id INTO NEW.dataset_id
              FROM candidate_links WHERE id = NEW.candidate_link_id;
        END IF;
        RETURN NEW;
    END
    $$ LANGUAGE plpgsql
    """,
    """
    CREATE TRIGGER an_article_takes_its_links_dataset
    BEFORE INSERT ON articles FOR EACH ROW
    EXECUTE FUNCTION an_article_takes_its_links_dataset()
    """,
)


@pytest.fixture
def crawler_schema():
    from django.db import connections

    with connections["crawler"].cursor() as c:
        for table, columns in _CRAWLER_TABLES.items():
            c.execute(f"CREATE TABLE {table} {columns}")
        for statement in _CRAWLER_RULES:
            c.execute(statement)
    yield
    with connections["crawler"].cursor() as c:
        for table in reversed(list(_CRAWLER_TABLES)):
            c.execute(f"DROP TABLE {table}")
        c.execute("DROP FUNCTION an_article_takes_its_links_dataset()")


@pytest.fixture(autouse=True)
def _every_date_unless_a_test_says_otherwise(monkeypatch):
    """The page tests' corpus is dated (March 2026), the bar's default is
    the last 30 days, and a test should not pass or fail with the clock.
    Every test starts on "Everything"; the real default is asserted in
    tests/test_one_dataset_and_date_for_every_page.py."""
    from explorer import scope

    monkeypatch.setattr(scope, "DEFAULT_DAYS", scope.ALL)
