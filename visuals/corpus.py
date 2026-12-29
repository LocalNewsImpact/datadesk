"""The corpus as a visual data source (SCOPE.md §2.7 v2).

Charts of the research corpus need aggregation, not raw rows: "stories
per county" over 15–20k articles is a GROUP BY, and the published
snapshot should hold the few hundred aggregated rows rather than every
story — otherwise each embed downloads megabytes to draw one map.

So the pivot runs here, in Postgres, through the read-only role. A spec
names one or two dimensions, one measure, and filters; the result is a
small table the chart runtime can draw directly.

Geography is exposed only where the rollup is truthful. A place GEOID is
state(2) + place(5) and contains no county code, so place-coded rows
cannot roll up to a county — the county dimension therefore restricts
itself to county/tract/block codings and says how many rows that drops.
"""

import functools
import logging
import operator
import re
import time
from datetime import UTC

from django.db.models import (
    Avg,
    Case,
    CharField,
    Count,
    F,
    Func,
    Min,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import (
    Lower,
    Replace,
    Substr,
    Trim,
    TruncMonth,
    TruncYear,
)

from accounts.access import ALL_SCOPES
from datasets.blockplace import ladder, places_for_blocks
from datasets.geo import centroid, county_label, geoid_label
from datasets.publishers import (  # noqa: F401  (re-exported)
    GROUPED_VALUES,
    PUBLISHER_FREQUENCIES,
    PUBLISHER_KINDS,
    fold_value,
    group_of,
)
from explorer.models import (
    Article,
    ArticleGeoid,
    ArticlePlaceManual,
    DatasetSource,
    Source,
)

LOG = logging.getLogger(__name__)

# --- dimensions -------------------------------------------------------------
#
# expr: an ORM expression grouped on. requires: an optional filter that
# keeps only rows where the grouping is meaningful. note: shown in the UI.

#: A byline with something in it. `author` is NULL on some rows and '' or
#: whitespace on others, depending on which extractor wrote it.
HAS_BYLINE = Q(author__regex=r"\S")

#: What separates two people in one `author` string: the byline review's own
#: `_SEPARATORS`, so the pivot and the review agree on who a string names.
BYLINE_SEPARATORS = r"\s*(?:,|;|&|\s+and\s+)\s*"

#: One row per NAME. "Nick Gladney, Chris Regnier" is two reporters, and
#: grouped as one string it was one byline in a table whose rows are bylines
#: -- 402 of March's 12,119 bylined Mizzou stories name more than one. A set
#: returning function in the select list: Postgres groups on it, and each
#: story is counted once under each of its names.
BYLINE_NAMES = Func(
    Func(F("author"), function="btrim"),
    Value(BYLINE_SEPARATORS),
    Value("i"),
    function="regexp_split_to_table",
    output_field=CharField(),
)


class ShownCinLabel(Case):
    """A CIN label column, as the current codebook names it.

    Built when the query is, from `review.classification.shown_cin_names`,
    so a name changed in the codebook reaches every chart without a
    deploy. Grouping, filtering and the rows all see the shown name.
    """

    def __init__(self, column):
        self.column = column
        super().__init__(default=F(column), output_field=CharField())

    def resolve_expression(self, *args, **kwargs):
        from review.classification import shown_cin_names

        whens = [
            When(**{self.column: stored}, then=Value(shown))
            for stored, shown in shown_cin_names().items()
            if shown and shown != stored
        ]
        if not whens:
            return F(self.column).resolve_expression(*args, **kwargs)
        return Case(
            *whens, default=F(self.column), output_field=CharField()
        ).resolve_expression(*args, **kwargs)


def shown_cin_label(label):
    """One stored CIN label as the codebook shows it."""
    from review.classification import shown_cin_names

    return shown_cin_names().get(label) or label


def stored_cin_labels(name):
    """Every stored label a name can mean: itself, and whatever the
    codebook shows under it."""
    from review.classification import shown_cin_names

    return [name] + [s for s, shown in shown_cin_names().items() if shown == name]


def _newsroom_type():
    """The report's five newsroom kinds as one expression."""
    from django.db.models.lookups import Exact, In

    spelt = {key: list(spellings) for key, _label, _canon, spellings in PUBLISHER_KINDS}
    text = CharField()
    kind = Lower(
        Trim(
            Replace(
                F("candidate_link__source__type"),
                Value("_", output_field=text),
                Value(" ", output_field=text),
                output_field=text,
            ),
            output_field=text,
        ),
        output_field=text,
    )
    frequency = Lower(
        Trim(
            KeyTextTransform("frequency", "candidate_link__source__meta"),
            output_field=text,
        ),
        output_field=text,
    )
    print_kind = Case(
        When(Exact(frequency, "daily"), then=Value("Print (daily)")),
        default=Value("Print (less than daily)"),
        output_field=CharField(),
    )
    return Case(
        When(In(kind, spelt["print"]), then=print_kind),
        When(In(kind, spelt["tv"]), then=Value("Television")),
        When(In(kind, spelt["radio"]), then=Value("Radio")),
        When(In(kind, spelt["digital"]), then=Value("Digital only")),
        default=Value(None),
        output_field=CharField(),
    )


NEWSROOM_TYPE = _newsroom_type()


DIMENSIONS = {
    "dataset": {
        "label": "Dataset",
        "expr": F("candidate_link__source__memberships__dataset__label"),
        "note": "A source in two datasets counts once per dataset.",
    },
    "publisher": {
        "label": "Publisher",
        "expr": F("candidate_link__source__host_norm"),
    },
    "publisher_name": {
        "label": "Publisher name",
        # The name a reader would use, where `publisher` is the host it
        # publishes from. A flow from an owner to "komu.com" is a flow to
        # a domain; "KOMU 8" is the newsroom.
        "expr": F("candidate_link__source__canonical_name"),
    },
    # REPUBLISHING, as the byline review records it: a copy of the Missouri
    # Independent's reporting in the Sedalia Democrat has the Independent as
    # its Source and the Democrat as its Republisher. Together they are the
    # republishing table -- each source, who carried its work, and how often
    # -- and with a filter on Source, one newsroom and everybody who ran it.
    #
    # Both cover republished copies only. The Republisher is the same
    # newsroom Publisher name gives, restricted to copies with a Source, so
    # the table cannot be read as ordinary publishing.
    "syndication_source": {
        "label": "Source",
        # A text column holding a source id, not a foreign key, so the
        # name is looked up.
        "expr": Subquery(
            Source.objects.filter(id=OuterRef("syndicated_from_source_id")).values(
                "canonical_name"
            )[:1]
        ),
        "requires": Q(syndicated_from_source_id__isnull=False),
        "note": (
            "The newsroom whose reporting a republished copy is, as set in the "
            "byline review. Only republished copies have one."
        ),
    },
    "republisher": {
        "label": "Republisher",
        "expr": F("candidate_link__source__canonical_name"),
        "requires": Q(syndicated_from_source_id__isnull=False),
        "note": "The newsroom that ran a republished copy.",
    },
    "owner": {
        "label": "Owner",
        # Who owns the newsroom, which the directory records and the
        # corpus never offered -- so "who owns what" could not be asked
        # here at all. Recorded for a quarter of the sources; the rest
        # group as blank, which is the honest answer and not a zero.
        "expr": F("candidate_link__source__owner"),
    },
    "publisher_city": {
        "label": "Publisher city",
        "expr": F("candidate_link__source__city"),
    },
    "publisher_county": {
        "label": "Publisher county",
        "expr": F("candidate_link__source__county"),
    },
    "publisher_state": {
        "label": "Publisher state",
        # In `meta`, where the directory keeps it, rather than a column
        # of its own. Every view organised by geography needed it and
        # nothing offered it.
        #
        # Extracted as text rather than as JSON. `meta` is a `json`
        # column, not `jsonb`, and Postgres has no equality operator for
        # `json` -- so grouping by it fails outright with "could not
        # identify an equality operator for type json". `->>` gives the
        # string the group needs.
        "expr": KeyTextTransform("state", "candidate_link__source__meta"),
    },
    "publisher_type": {
        "label": "Publisher type",
        "expr": F("candidate_link__source__type"),
        "note": (
            "Digital native, print native, newspaper, audio and video "
            "broadcast. The directory's own vocabulary, which is not "
            "spelt consistently -- 'digital native' beside "
            "'audio_broadcast' -- so two spellings of one kind count as "
            "two."
        ),
    },
    "publisher_frequency": {
        "label": "How often it publishes",
        # In `meta` beside the state, and read as text for the same
        # reason: `meta` is `json` rather than `jsonb`, and Postgres has
        # no equality operator for `json`, so grouping on it fails
        # outright.
        "expr": KeyTextTransform("frequency", "candidate_link__source__meta"),
        "note": (
            "Daily, weekly, bi-weekly, monthly, or continuous. Recorded "
            "for 236 of the 1,149 publishers and blank on the rest, so a "
            "filter on it is a filter on the ones that carry it."
        ),
    },
    "newsroom_type": {
        "label": "Newsroom type",
        # The report's five kinds (Table 6 of the State of Local News in
        # Missouri): print split into daily and less than daily by its
        # recorded frequency, then television, radio and digital only.
        # Built from the same two directory fields as Publisher type and
        # How often it publishes, and from the spellings those groups
        # already fold (datasets.publishers), so one kind spelt two ways
        # is still one kind. A source whose type says neither print nor
        # broadcast nor digital -- or only "broadcast" -- is left blank
        # rather than guessed.
        "expr": NEWSROOM_TYPE,
        "note": (
            "Print (daily), Print (less than daily), Television, Radio, "
            "Digital only. Print is daily when its recorded frequency is "
            "daily, and less than daily otherwise, including where no "
            "frequency is recorded."
        ),
    },
    "author": {
        "label": "Byline",
        "expr": BYLINE_NAMES,
        "splits": True,
        # Several per story, so counted distinctly: a story with two
        # reporters is one story under each, not two stories.
        "multi": True,
        # A filter cannot name a split value in WHERE, so a ticked byline
        # narrows to the stories whose string carries it, and run_spec drops
        # the co-authors that come back beside it.
        "only": lambda names: Q(
            author__iregex=(
                r"(^|"
                + BYLINE_SEPARATORS
                + r")("
                + "|".join(re.escape(n) for n in names)
                + r")("
                + BYLINE_SEPARATORS
                + r"|$)"
            )
        ),
        # A story with no byline has no row in a table of bylines. Blank is
        # not a byline, and a row of nothing -- the stories nobody signed,
        # summed -- sat among them as if it were the most prolific reporter.
        # Only where this is a Row: a chart of stories by county still
        # counts the unsigned ones.
        "requires": HAS_BYLINE,
        "note": (
            "As published, so 'By Jane Doe' and 'Jane Doe' are two "
            "bylines. Thousands of values: narrow it to the largest few."
        ),
    },
    # Built with, viewed and exported freely; never published. Where a
    # story sits in our pipeline is a fact about us, and a reader meeting
    # it on a public page reads it as a fact about the journalism.
    # --- the article itself ----------------------------------------------
    #
    # A table of articles wants the article: its headline, when it ran, a
    # link, the text. None of these group into anything -- a headline is
    # unique to its story -- so choosing one turns the pivot into a
    # listing, which is what a table of them is. See run_spec.
    #
    # Not offered to a chart. A bar chart of headlines is one bar per
    # story, and a chart of body text is not a thing.
    "title": {
        "label": "Headline",
        "expr": F("title"),
        "row_level": True,
    },
    "url": {
        "label": "Link",
        "expr": F("url"),
        "row_level": True,
    },
    "published": {
        "label": "Published",
        "expr": F("publish_date"),
        "row_level": True,
        "note": "The date itself, where Month and Year group by it.",
    },
    "excerpt": {
        "label": "Body text (excerpt)",
        "expr": F("text_excerpt"),
        "row_level": True,
    },
    "body": {
        "label": "Body text (full)",
        "expr": F("text"),
        "row_level": True,
        "note": (
            "The whole article. Long in a table on screen; the reason to "
            "pick it is the CSV."
        ),
    },
    "status": {
        "label": "Article status",
        "expr": F("status"),
        "internal": True,
    },
    "wire": {"label": "Wire state", "expr": F("wire_check_status")},
    # The CIN taxonomy, as the classifier records it on the article:
    # a primary need and its runner-up. Their cross-tab is the chord.
    # The name the codebook shows, not the stored class name: V2 shows
    # Civic Life as Community Life. The stored label is unchanged.
    "cin_primary": {"label": "CIN (primary)", "expr": ShownCinLabel("primary_label")},
    "cin_alternate": {
        "label": "CIN (alternate)",
        "expr": ShownCinLabel("alternate_label"),
    },
    "month": {"label": "Month published", "expr": TruncMonth("publish_date")},
    "year": {"label": "Year published", "expr": TruncYear("publish_date")},
    # Enrichment dimensions — the CIN taxonomy.
    "scope": {"label": "Scope", "expr": F("enrichment__scope")},
    "subject": {"label": "Subject", "expr": F("enrichment__subject")},
    "topic": {"label": "Topic", "expr": F("enrichment__topic")},
    "format": {"label": "Format", "expr": F("enrichment__format")},
    "timeframe": {"label": "Timeframe", "expr": F("enrichment__timeframe")},
    "user_need": {
        "label": "User need (CIN)",
        "expr": F("enrichment__user_need"),
    },
    # Filterable, never an axis: which model ran is a question about a
    # slice of the corpus, not a story about local news. A chart of it says
    # something about our pipeline to a reader who came for the journalism.
    "model": {
        "label": "Enrichment model",
        "expr": F("enrichment__model"),
        "facet_only": True,
    },
    "skip_reason": {
        "label": "Skip reason",
        "expr": F("enrichment__skip_reason"),
        "facet_only": True,
    },
    "geo_skip_reason": {
        "label": "Geo skip reason",
        "expr": F("enrichment__geo_skip_reason"),
        "facet_only": True,
    },
    # Geography. Only rollups the codings support.
    "geo_state": {
        "label": "Central state",
        "expr": Substr("enrichment__point_geoid", 1, 2),
        "requires": Q(enrichment__point_geoid__isnull=False),
        "geo_level": "states",
        "note": "First two digits of the point GEOID — valid at every coding.",
    },
    "geo_county": {
        "label": "Central county",
        # Grouped in SQL by the raw point coding, then folded to counties
        # in Python: place GEOIDs carry no county code and resolve through
        # the Census place-to-county crosswalk.
        "expr": F("enrichment__point_geoid"),
        "with": ("enrichment__point_geoid_level",),
        "rollup": "county",
        "requires": Q(enrichment__point_geoid__isnull=False),
        "geo_level": "counties",
        "note": (
            "County/tract/block codings carry a county directly; place codings "
            "resolve through the Census place-to-county crosswalk (4.1% of "
            "places straddle two counties and take the first the Census "
            "lists). State-only codings have no county and are dropped."
        ),
    },
    "geo_place": {
        "label": "Central place (code)",
        "expr": F("enrichment__point_geoid"),
        "requires": Q(enrichment__point_geoid_level="place"),
        "geo_level": "places",
        "note": "Place-coded rows only — the corpus's most common coding.",
    },
    "point_place": {
        "label": "Central place",
        "expr": F("enrichment__point_place"),
        "note": (
            "The one place a story is set in, by name. Every story has at "
            "most one, and it is named for 8,701 of the 10,723 that have a "
            "location -- the rest are placed only to a county or a state, "
            "which have no place name to give."
        ),
    },
    # Two questions about the same geography, kept apart because they are
    # not the same question and a reader choosing between them cannot see
    # the difference from a column name.
    #
    # "County covered" was one name for both, over a text column that could
    # tell them apart in neither direction. article_geoids carries the
    # editorial distinction -- exactly one row per story is flagged primary
    # -- and covers 13,128 articles where the text column covers 7,153, a
    # strict superset with nothing of its own.
    "geo_covered": {
        "label": "Counties mentioned",
        # The place set: every county a story is about, not the one point
        # it was pinned to. A regional story has no point by design -- the
        # pipeline records `regional_uses_place_set` -- so the point
        # dimensions above cannot see its geography at all.
        #
        # Several counties per article, which is what "covered" means and
        # what makes this the one dimension the pivot cannot group in
        # SQL. It is exploded in Python, the way the story map's shaded
        # layer already is.
        "explode_join": "geoid_rows__geoid",
        "geo_level": "counties",
        "note": (
            "Every county a story names, the one it is set in and the ones "
            "it mentions in passing alike. A story naming three counties "
            "counts in all three, so these add up to more than the number "
            "of stories. Ask this to see reach; ask what a story is set in "
            "to see focus."
        ),
    },
    "point_precision": {
        "label": "Location precision",
        # The coding level the model claimed: a block is a street, a
        # state is the whole state. A map drawn without knowing which is
        # a map that reads a state-level guess as an address.
        "expr": F("enrichment__point_geoid_level"),
        "note": "Block, place, county or state — how precise the location is.",
    },
    "point_method": {
        "label": "How the location was decided",
        "expr": F("enrichment__point_method"),
        "note": (
            "The model, the publication's own city, or an assumption "
            "from where it publishes. An assumed location is not a "
            "reported one."
        ),
    },
    "point_zcta": {
        "label": "Central ZIP code area",
        "expr": F("enrichment__point_zcta"),
        "geo_level": "zcta",
        "note": "Census ZCTA, where the coding was precise enough to have one.",
    },
    # --- who is in the news ---------------------------------------------
    #
    # A story names several people and several organisations, so these join
    # one-to-many and a row multiplies across the join. That is what makes
    # them answerable at all -- a story about three officials counts in
    # every type it names -- and it is also why they can only be counted by
    # something distinct. `multi` says so, and run_spec refuses the rest.
    #
    # `role_in_story` from either table is not here: it is free text, 39,997
    # distinct values across 55,856 rows, one per row in all but name. An
    # axis of it would draw a chart of forty thousand categories. `nature`
    # is the vocabulary that field looks like it should be.
    "person_type": {
        "label": "Person type",
        "expr": F("people__person_type"),
        "multi": True,
        "requires": Q(people__person_type__isnull=False),
        "note": (
            "Who is named: an elected official, an athlete, a community "
            "member. A story counts in every type it names."
        ),
    },
    "person_nature": {
        "label": "How a person figures",
        "expr": F("people__nature"),
        "multi": True,
        "requires": Q(people__nature__isnull=False),
        "note": (
            "Source, subject, official, witness, victim -- what the person "
            "is to the story rather than who they are."
        ),
    },
    "person_public": {
        "label": "Public figure",
        "expr": F("people__public_figure"),
        "multi": True,
        "requires": Q(people__public_figure__isnull=False),
        "note": "Whether the person named holds a public role.",
    },
    "person_name": {
        "label": "Person named",
        "expr": F("people__name"),
        "multi": True,
        "requires": Q(people__name__isnull=False),
        "note": (
            "Tens of thousands of names. Usable with a limit on the "
            "left-hand side, unreadable without one."
        ),
    },
    "person_affiliation": {
        "label": "Person's affiliation",
        "expr": F("people__affiliation"),
        "multi": True,
        "requires": Q(people__affiliation__isnull=False),
        "note": "The organisation behind the name, as the story gives it.",
    },
    "org_type": {
        "label": "Organisation type",
        "expr": F("organizations__org_type"),
        "multi": True,
        "requires": Q(organizations__org_type__isnull=False),
        "note": (
            "Government, company, school, sports team. A story counts in "
            "every type it names."
        ),
    },
    "org_nature": {
        "label": "How an organisation figures",
        "expr": F("organizations__nature"),
        "multi": True,
        "requires": Q(organizations__nature__isnull=False),
        "note": "Actor, subject, source, regulator, affected.",
    },
    "org_name": {
        "label": "Organisation named",
        "expr": F("organizations__name"),
        "multi": True,
        "requires": Q(organizations__name__isnull=False),
        "note": "Thousands of names; wants a limit on the left-hand side.",
    },
    "is_news_content": {
        "label": "Is news content",
        "expr": F("enrichment__is_news_content"),
        "note": (
            "What the content gate decided. Blank where it never ran, "
            "which is not the same as 'no'."
        ),
    },
    "content_gate_reason": {
        "label": "Why the gate excluded it",
        "expr": F("enrichment__content_gate_reason"),
        "internal": True,
    },
}

# --- measures ---------------------------------------------------------------

MEASURES = {
    "articles": {
        "label": "Articles",
        "agg": lambda: Count("id", distinct=True),
        "combine": "sum",
    },
    "cost_sum": {
        "internal": True,
        "label": "Cost (sum, USD)",
        "agg": lambda: Sum("enrichment__cost_usd"),
        "combine": "sum",
    },
    "cost_avg": {
        "internal": True,
        "label": "Cost (average, USD)",
        "agg": lambda: Avg("enrichment__cost_usd"),
        "combine": "mean",
        "weight": lambda: Count("enrichment__cost_usd"),
    },
    "confidence_avg": {
        "internal": True,
        "label": "Scope confidence (average)",
        "agg": lambda: Avg("enrichment__scope_confidence"),
        "combine": "mean",
        "weight": lambda: Count("enrichment__scope_confidence"),
    },
    "cin_confidence_avg": {
        "internal": True,
        "label": "CIN confidence (average)",
        "agg": lambda: Avg("primary_label_confidence"),
        "combine": "mean",
        "weight": lambda: Count("primary_label_confidence"),
    },
    "publishers": {
        "label": "Distinct publishers",
        "agg": lambda: Count("candidate_link__source_id", distinct=True),
        # A distinct count cannot be recombined from group totals without
        # double-counting, so it is refused alongside a rollup dimension.
        "combine": None,
    },
    # How many different bylines a group carries. The counterpart of
    # `publishers`, and the number the byline report's newsroom view is
    # about: a publication with forty stories by two reporters and one with
    # forty by forty are not the same newsroom.
    #
    # Counted AS PUBLISHED, the way the `author` dimension reads them, so
    # "Rudi Keller" and "Rudi Keller - MISSOURI INDEPENDENT" are two. That
    # is the string the corpus holds; the byline review is where two
    # spellings become one person, and this does not pretend otherwise.
    "bylines": {
        # "Unique", not "Distinct" as `publishers` has it: this is the byline
        # report's own column header, and a visual rebuilding that report
        # should say what the report says.
        "label": "Unique bylines",
        # Distinct NAMES, not distinct strings: "Nick Gladney, Chris Regnier"
        # is two bylines. An aggregate cannot hold the set-returning split, so
        # run_spec counts it from a pivot by Byline -- see _run_bylines. This
        # is the fallback shape only, never reached through run_spec.
        "agg": lambda: Count("author", distinct=True, filter=HAS_BYLINE),
        "by_name": True,
        # Not additive either: a reporter filing for two papers is one
        # byline at each and still one person, so group totals double-count.
        "combine": None,
    },
}

# --- filters ----------------------------------------------------------------

#: Prefix for a dimension's annotation alias. A dimension key is a name we
#: chose and a model field is a name the crawler chose; nothing stops them
#: colliding, and Django raises rather than guessing which was meant.
DIM_PREFIX = "dim_"

# --- which articles a visual may draw ----------------------------------------
#
# An article's `status` says both how far the pipeline took it and why it
# stopped. Everything below is terminal except `paused`, which is still in
# flight: a visual drawn from it would change under the reader, so nothing
# may draw it, ever, whatever else is asked for.
#
# Beyond that there are two useful sets, and they differ by what survived
# the filters rather than by how finished they are. Obituaries, weather,
# opinion, paywall stubs and wire copy are all finished; they were diverted
# before enrichment.
IN_FLIGHT = ("paused",)

#: Reached enrichment. `enrichment_skipped` belongs here because the skip is
#: a recorded decision at that stage rather than a diversion before it.
#: These are the rows the crawler exports to BigQuery -- 15,552 in each, as
#: of 2026-08-24, which is what makes this a definition and not a guess.
ENRICHED_STATUSES = ("enriched", "enrichment_skipped")

COMPLETE = "complete"
ENRICHED = "enriched"
SUBSETS = {
    COMPLETE: (
        "Complete",
        "Everything the pipeline finished with, including obituaries, "
        "weather, opinion, paywall stubs and wire copy.",
    ),
    ENRICHED: (
        "Enriched",
        "What reached enrichment, which is what is exported to BigQuery.",
    ),
}

#: What a block in no Census place is called. It is a description of
#: the land, not a placeholder: the BAF assigns every incorporated
#: place AND every CDP, so a blank means rural ground between towns
#: rather than a name nobody looked up.
UNINCORPORATED = "Unincorporated"

MAX_GROUPS = 5000
# A rolled-up dimension groups on the raw coding first, which yields more
# rows than the folded result; allow headroom before folding.
MAX_RAW_GROUPS = 50_000


def measure_label_for(key):
    """What to call the measure, whoever chose it.

    MEASURES is the CORPUS vocabulary -- articles, publishers, cost. A
    visual built on uploaded data has no corpus measure: its measure is a
    column in the author's own file, and the right label for that is the
    column name they gave it.

    This raised KeyError on anything else, so building a chord from an
    uploaded CSV whose value column was called `value` 500ed on the
    fields step -- the author was shown a stack trace for naming their
    own column.

    Returning the key is not a guess. For a corpus visual the key is
    always in the table, and for any other the key IS the label.
    """
    known = MEASURES.get(key)
    return known["label"] if known else str(key)


#: The columns a geo dimension brings with it, named as the pivot names
#: everything else: by what a reader would call them.
LAT_LABEL = "Latitude"
LON_LABEL = "Longitude"

#: Levels the gazetteers here can place. A state has no centroid worth
#: plotting -- the middle of Missouri is not a place anybody reported
#: from -- so a state-grouped pivot carries no coordinates.
_CENTRED = ("counties", "places")


def _fold(rows, dim_keys, extra, rollups, measure_key, measures):
    """Fold raw-coding groups into their rollup buckets.

    Sums add; means recombine weighted by the count that produced them,
    so a county's average is the average over its articles rather than
    the average of its places' averages.
    """
    from datasets.geo import to_county, to_state

    mappers = {"county": to_county, "state": to_state}
    combine = measures[measure_key].get("combine")
    folded = {}
    for row in rows:
        key_parts = []
        dropped = False
        for key in dim_keys:
            value = row[key]
            if rollups.get(key):
                # `extra` columns keep the alias in their own name, and
                # the rename above rewrites only the dimensions.
                level = row.get(f"{key}__with0", row.get(f"{DIM_PREFIX}{key}__with0"))
                value = mappers[rollups[key]](value, level)
                if value is None:
                    dropped = True
                    break
            key_parts.append(value)
        if dropped:
            continue
        bucket = folded.setdefault(
            tuple(key_parts),
            dict(zip(dim_keys, key_parts, strict=True)) | {measure_key: 0, "_w": 0},
        )
        value = row[measure_key] or 0
        weight = row.get("_w", 1) or 0
        if combine == "mean":
            bucket[measure_key] += value * weight
            bucket["_w"] += weight
        else:
            bucket[measure_key] += value
    out = []
    for bucket in folded.values():
        if combine == "mean":
            bucket[measure_key] = (
                bucket[measure_key] / bucket["_w"] if bucket["_w"] else None
            )
        bucket.pop("_w", None)
        out.append(bucket)
    return out


def _present(qs, dim_key, alias):
    """`qs` without the rows that have no value for the dimension.

    A dimension that splits a column into several values cannot be tested
    in WHERE -- Postgres refuses a set-returning function there -- so it is
    narrowed by the column it splits, through its own `requires`.
    """
    dimension = DIMENSIONS[dim_key]
    if dimension.get("splits"):
        return qs.filter(dimension["requires"])
    return qs.exclude(**{f"{alias}__isnull": True})


def qualifying_values(spec, dim_key, scopes):
    """Values of a dimension that clear the spec's group thresholds.

    "Counties with at least two publishers and 100 articles" is a HAVING
    on the group, not a filter on the rows: the threshold decides which
    groups appear at all, and the composition inside them is untouched.
    Returns None when no threshold is set.
    """
    min_articles = int(spec.get("min_articles") or 0)
    min_publishers = int(spec.get("min_publishers") or 0)
    if not (min_articles or min_publishers):
        return None
    dimension = DIMENSIONS[dim_key]
    if dimension.get("rollup"):
        raise CorpusSpecError(
            "Group thresholds do not apply to a rolled-up dimension yet — "
            "the publisher and article counts cannot be recombined safely."
        )
    qs = (
        _present(
            _base_queryset(spec, scopes).annotate(_dim=dimension["expr"]),
            dim_key,
            "_dim",
        )
        .values("_dim")
        .annotate(
            _articles=Count("id", distinct=True),
            _publishers=Count("candidate_link__source_id", distinct=True),
        )
    )
    if min_articles:
        qs = qs.filter(_articles__gte=min_articles)
    if min_publishers:
        qs = qs.filter(_publishers__gte=min_publishers)
    return {row["_dim"] for row in qs}


#: Annotation prefix for a facet filter. Distinct from DIM_PREFIX, whose
#: aliases are the pivot's grouping columns -- colliding with one would
#: quietly replace a grouping with a filter.
ONLY_PREFIX = "_only_"


#: What a typed date is read as when it is not already ISO. The calendar
#: writes `yyyy-mm-dd` and the field says so, but it is a text box -- the
#: native date input was swapped out to stop the browser's own picker
#: appearing beside ours -- so anything can be typed into it. These are
#: US order, month first, which is the order every newsroom in this
#: corpus writes dates in.
_TYPED_DATE = ("%m/%d/%Y", "%m-%d-%Y", "%m/%d/%y")


def day_range(date_from, date_to):
    """Aware timestamps for typed days: [start of `from`, start of the day
    after `to`).

    `publish_date__date__gte` compiled to `(publish_date AT TIME ZONE
    'UTC')::date`, a cast no index on `publish_date` can serve, so every
    dated chart scanned the table. A range on the raw timestamp is the same
    question and can use one. The corpus stores UTC (settings.TIME_ZONE).
    """
    from datetime import date, datetime, time, timedelta

    start = end = None
    if date_from:
        day = date.fromisoformat(as_iso(date_from, "from"))
        start = datetime.combine(day, time.min, tzinfo=UTC)
    if date_to:
        day = date.fromisoformat(as_iso(date_to, "to"))
        end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=UTC)
    return start, end


def as_iso(value, what="date"):
    """One typed date as `yyyy-mm-dd`, or a refusal naming it.

    An unparseable date used to reach the query as-is, where Django
    raised ValidationError -- not a CorpusSpecError, so it was not the
    502 the feed answers a bad spec with but an unhandled 500, and the
    builder said "500 from the feed" about a date somebody typed.
    """
    from datetime import datetime

    text = str(value or "").strip()
    if not text:
        return text
    for fmt in ("%Y-%m-%d", *_TYPED_DATE):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise CorpusSpecError(
        f"{text!r} is not a date this understands. Write the {what} date "
        "as yyyy-mm-dd, or pick it from the calendar."
    )


#: `about_match`: a story set in one of the counties, and not one that only
#: names it in passing.
CENTRAL_ONLY = "central"
FINE_LEVELS = ("tract", "block")


def about_counties(counties, central_only=False, with_publishers=False):
    """Stories about these counties, from whichever newsroom wrote them.

    Where a newsroom is says whose coverage it is; this asks where the
    coverage is. A story counts when its central location lies in one of
    the counties or -- unless `central_only` -- when it names one: the
    place set in `article_geoids`, and a place a reviewer added by hand.
    `with_publishers` also takes every story from a newsroom located
    there, whatever it is about.
    """
    from datasets.geo import codes_in_counties, county_label

    counties = [str(c).strip() for c in counties if str(c).strip()]
    codes = codes_in_counties(counties)

    def within(field, level_field):
        q = Q(**{f"{field}__in": codes})
        for county in counties:
            q |= Q(
                **{f"{field}__startswith": county, f"{level_field}__in": FINE_LEVELS}
            )
        return q

    about = within("enrichment__point_geoid", "enrichment__point_geoid_level")
    if not central_only:
        named = ArticleGeoid.objects.filter(within("geoid", "geoid_level"))
        about |= Q(id__in=named.values("article_id"))
        by_hand = ArticlePlaceManual.objects.filter(geoid__in=codes)
        about |= Q(id__in=by_hand.values("article_id"))
    if with_publishers:
        for county in counties:
            name = county_label(county).rsplit(",", 1)[0].strip()
            if name and name != county:
                about |= Q(candidate_link__source__county__iexact=name)
    return about


def _base_queryset(spec, scopes):
    """Articles narrowed to `scopes`, then by the spec's filters.

    `scopes` is the set of dataset slugs this visual may draw on, or
    `ALL_SCOPES`. It is applied *before* the spec, so a spec that names no
    dataset aggregates over what the visual is wired to rather than over
    the whole corpus — which is what it did until this argument existed,
    and which let somebody holding one dataset build a chart of every
    dataset.
    """
    qs = Article.objects.all()
    # Never in flight. A visual drawn from an article the pipeline has not
    # finished with would change under the reader, so this is not a filter
    # somebody chooses -- it is a floor under every one of them.
    qs = qs.exclude(status__in=IN_FLIGHT)
    if spec.get("subset") == ENRICHED:
        # A PERSON ENRICHES IT TOO.
        #
        # A story behind a paywall arrives as a headline and a
        # subscription prompt. The pipeline cannot place it and stops,
        # correctly, and its status stays whatever extraction left --
        # often `cleaned`. When a reviewer then reads the link and says
        # where it is, the article IS enriched: not completely, but to
        # the extent an article under that constraint can be. That is
        # what `source = 'human'` records.
        #
        # Measured on the first 12 articles a reviewer placed: 7 were
        # `cleaned`, so the work was done and no visual could draw it --
        # the queue offers articles the corpus then refuses.
        #
        # By CONTRIBUTION, not by rewriting `articles.status`. The status
        # is the pipeline's account of what it did and is read by the
        # export, the queue and BigQuery; editing it to satisfy a chart
        # would make every one of them describe something that did not
        # happen. The floor above still applies: an article in flight is
        # excluded however much geography it has.
        qs = qs.filter(
            Q(status__in=ENRICHED_STATUSES)
            | Q(id__in=ArticlePlaceManual.objects.values("article_id"))
        )
    if scopes is not ALL_SCOPES:
        if not scopes:
            qs = qs.none()
        else:
            permitted = DatasetSource.objects.filter(dataset__slug__in=scopes).values(
                "source_id"
            )
            qs = qs.filter(candidate_link__source_id__in=permitted)
    if slug := spec.get("dataset"):
        members = DatasetSource.objects.filter(dataset__slug=slug).values("source_id")
        qs = qs.filter(candidate_link__source_id__in=members)
    # Where the publisher is, as opposed to where the story is about. The
    # two are different questions and a map wants both: the dots are the
    # second, and this is how you ask for the first.
    #
    # County and city, never host. A host is an identity and identity is a
    # source UUID; matching outlets on their address is what the proposal
    # queue exists to keep humans in charge of.
    # The newsrooms step writes this and, until now, nothing read it. A
    # chart built after narrowing to one county was a chart of every
    # newsroom in the dataset, and it looked right -- the step said "934
    # of 1143 kept" and the picture did not change, because the picture
    # never depended on it.
    #
    # Empty means all, which is what the step stores rather than listing
    # every publisher: a stored list of "everything" goes stale the moment
    # a newsroom is added.
    if publishers := spec.get("publishers"):
        qs = qs.filter(candidate_link__source_id__in=publishers)
    if county := spec.get("publisher_county"):
        qs = qs.filter(candidate_link__source__county__iexact=county)
    if city := spec.get("publisher_city"):
        qs = qs.filter(candidate_link__source__city__iexact=city)
    if about := [c for c in (spec.get("about_counties") or []) if c]:
        qs = qs.filter(
            about_counties(
                about,
                central_only=spec.get("about_match") == CENTRAL_ONLY,
                with_publishers=bool(spec.get("about_publishers")),
            )
        )
    if status := spec.get("status"):
        qs = qs.filter(status=status)
    if wire := spec.get("wire"):
        qs = qs.filter(wire_check_status=wire)
    if scope := spec.get("scope"):
        qs = qs.filter(enrichment__scope=scope)
    if cin := spec.get("cin"):
        # Asked for by either name: a spec saved before the rename says
        # "Civic Life", one saved after says "Community Life".
        qs = qs.filter(primary_label__in=stored_cin_labels(cin))
    start, end = day_range(spec.get("from"), spec.get("to"))
    if start:
        qs = qs.filter(publish_date__gte=start)
    if end:
        qs = qs.filter(publish_date__lt=end)
    if spec.get("enriched_only"):
        qs = qs.filter(enrichment__isnull=False)
    if spec.get("news_only"):
        qs = qs.filter(enrichment__is_news_content=True)
    if spec.get("labeled_only"):
        # "articles evaluated" — those the classifier actually labelled,
        # so a group threshold counts the same articles the chart plots.
        qs = qs.filter(primary_label__isnull=False)

    # The values the author ticked in the facet. The fields step has written
    # these since the facet existed and nothing read them, so ticking three
    # of eleven labels produced a chart of all eleven -- the step said it
    # was narrowing, the picture disagreed, and neither said so. The same
    # failure the publishers filter above had, for the same reason.
    #
    # Generic, by the dimension's own expression, so a dimension does not
    # have to be named here to be filterable. A dimension that holds several
    # values per article cannot be reached this way; `_run_exploded` narrows
    # those after it has taken them apart.
    for key, values in (spec.get("only") or {}).items():
        if key not in DIMENSIONS or not values:
            continue
        dimension = DIMENSIONS[key]
        if explodes(key):
            continue
        if dimension.get("only"):
            qs = qs.filter(dimension["only"](list(values)))
            continue
        qs = qs.annotate(**{f"{ONLY_PREFIX}{key}": dimension["expr"]}).filter(
            **{f"{ONLY_PREFIX}{key}__in": list(values)}
        )
    # What kind of newsroom, and how often it publishes. Stored as the
    # kind rather than as the spellings it covers: a stored list of
    # spellings is a snapshot, and the first record written with a new one
    # would drop out of a filter that says it wants every radio station --
    # the same staleness that made ticking every newsroom stop meaning
    # "all of them".
    for key, wanted in (
        ("publisher_type", spec.get("publisher_kinds")),
        ("publisher_frequency", spec.get("publisher_frequencies")),
    ):
        if not wanted:
            continue
        asked = set(wanted)
        spellings = [
            value
            for value in _recorded_values(key, scopes)
            if group_of(key, value) in asked
        ]
        # A kind nobody's records spell yet matches nothing, which is what
        # it should: the alternative is a filter that quietly matches
        # everything the moment its values go missing.
        qs = qs.annotate(**{f"{ONLY_PREFIX}{key}": DIMENSIONS[key]["expr"]}).filter(
            **{f"{ONLY_PREFIX}{key}__in": spellings}
        )
    return qs


# --- what a newsroom is, and how often it publishes -------------------------
#
# The vocabulary itself lives in `datasets/publishers.py`, beside the one
# for owners, because the sources review queue reads it too: the builder
# folds a spelling so one kind is one filter, and the queue raises that
# same spelling as a record to fix. Two readers of one vocabulary, which
# have to agree about what a value means.


def scope_key(scopes):
    """Scopes as part of a cache key.

    `ALL_SCOPES` is the string "__all__"; sorted, it is a list of its
    characters, which named a key well enough and filtered a query badly
    (see `scoped_members`)."""
    return "all" if scopes is ALL_SCOPES else sorted(scopes or [])


def scoped_members(scopes):
    """The dataset memberships a set of scopes may read.

    `ALL_SCOPES` means every dataset, not a dataset named "__all__": as a
    string it is iterable, so `dataset__slug__in=scopes` compared slugs to
    its characters and matched nothing. A superuser opening a visual with
    no datasets saw empty newsroom counts and a publisher filter that
    listed nobody (2026-09-30).
    """
    from explorer.models import DatasetSource

    members = DatasetSource.objects.all()
    # Empty means unfiltered here, as these helpers have always read it:
    # a visual wired to no dataset yet offers every newsroom to choose.
    if scopes is ALL_SCOPES or not scopes:
        return members
    return members.filter(dataset__slug__in=scopes)


def _publisher_rows(scopes):
    """(type, frequency) for every source the given scopes can see.

    One query, held as long as the newsroom tree is: both answer the same
    question about the same records, and the filter is drawn beside the
    tree.
    """
    from django.core.cache import cache

    from explorer.models import Source

    key = _cache_key("visuals.publisher_rows", scope_key(scopes))
    hit = cache.get(key)
    if hit is not None:
        return hit

    members = scoped_members(scopes)
    ids = set(members.values_list("source_id", flat=True))
    rows = [
        (
            (kind or "").strip(),
            ((meta or {}).get("frequency") or "").strip(),
        )
        for kind, meta in Source.objects.filter(id__in=ids).values_list("type", "meta")
    ]
    cache.set(key, rows, CORPUS_CACHE_SECONDS)
    return rows


#: Which of the pair each dimension reads.
_PUBLISHER_COLUMN = {"publisher_type": 0, "publisher_frequency": 1}


def _recorded_values(key, scopes):
    """Every spelling of one publisher attribute the sources in scope carry."""
    at = _PUBLISHER_COLUMN[key]
    return sorted({row[at] for row in _publisher_rows(scopes) if row[at]})


def publisher_facet(key, scopes, kept=()):
    """The filter for one publisher attribute: what to offer, and how many.

    Grouped values first, in the order they are declared, then anything
    recorded that no group covers -- under the name it was recorded with,
    because a value this does not recognise is a record to fix rather than
    a record to hide.
    """
    at = _PUBLISHER_COLUMN[key]
    counts, loose = {}, {}
    for row in _publisher_rows(scopes):
        value = row[at]
        if not value:
            continue
        group = group_of(key, value)
        if group:
            counts[group] = counts.get(group, 0) + 1
        else:
            loose[value] = loose.get(value, 0) + 1
    kept = set(kept or ())
    offered = [
        {"value": group, "label": label, "count": counts[group], "on": group in kept}
        for group, label, _spelling, _covered in GROUPED_VALUES[key]
        if counts.get(group)
    ]
    offered += [
        {
            "value": value,
            # Named as it was recorded, and said to be: a reader choosing
            # it should know they are choosing one spelling.
            "label": f"{value} — as recorded",
            "count": count,
            "on": value in kept,
        }
        for value, count in sorted(loose.items())
    ]
    return offered


class CorpusSpecError(ValueError):
    """A pivot spec that cannot run; the message is user-facing."""


def _top_wanted(spec, choices):
    """How many of the first dimension to keep, or 0 for all of them.

    A number is a number. A string ending in "%" is a share of however
    many there turn out to be -- "the top 10%" of a hundred and eleven
    cities is eleven of them, and stays a tenth as the corpus grows,
    where a fixed twenty slowly becomes a smaller slice of a longer list.

    Older shapes are read for what they meant rather than ignored: a
    mapping asked this per dimension and its largest value is taken, so a
    saved visual keeps showing about as much as it did.
    """
    top = spec.get("top")
    if isinstance(top, dict):
        numbers = [int(v or 0) for v in top.values()]
        top = max(numbers) if numbers else 0
    if isinstance(top, str) and top.strip().endswith("%"):
        try:
            share = float(top.strip()[:-1])
        except ValueError:
            return 0
        if share <= 0:
            return 0
        # At least one: a tenth of four is not none of them.
        return max(1, round(choices * share / 100))
    try:
        return max(0, int(top or 0))
    except (TypeError, ValueError):
        return 0


def _narrow_to_the_first(rows, dim_keys, measure_key, spec):
    """Keep the largest few values of the *first* dimension, whole.

    The number names the left-hand column and nothing else. A sankey
    shows a relationship between two things, and "the top ten" is a
    statement about one of them -- the publishers, not the pairings and
    not the counties. Limiting both ends, or limiting the pairs, gives a
    number nobody can say out loud: ten of what.

    Every flow belonging to a kept value is kept with it, so a publisher
    that is shown is shown whole rather than truncated to its largest
    county. Whether the right-hand column needs gathering is the
    renderer's question, and it answers it with "Everything else".
    """
    first = dim_keys[0]
    weight = {}
    for row in rows:
        weight[row[first]] = (weight.get(row[first]) or 0) + (row[measure_key] or 0)
    wanted = _top_wanted(spec, len(weight))
    if not wanted or len(weight) <= wanted:
        return rows, 0
    ranked = sorted(weight.items(), key=lambda kv: -(kv[1] or 0))
    keep = {value for value, _ in ranked[:wanted]}
    return [row for row in rows if row[first] in keep], len(weight) - len(keep)


#: What an exploded dimension can be counted by. A sum or a mean over a
#: multi-valued dimension counts the same article once per county it
#: mentions, which is a different number wearing the same name.
EXPLODED_MEASURES = ("articles", "publishers")


#: Which family a dimension belongs to, for the picker. Ordered: the list
#: is rendered in this order and a dimension with no entry falls to the end
#: under "Other", which is a prompt to place it rather than a resting spot.
#:
#: Story geography holds both coverage questions -- where a story is set and
#: everywhere it mentions -- because they are the same analysis asked two
#: ways, and a reader choosing between them should see them side by side.
#: Where the publisher sits is a different question and lives with the
#: publisher.
GROUPS = (
    ("publisher", "Publisher"),
    ("article", "The article"),
    ("story", "The story"),
    ("time", "When"),
    ("people", "People named"),
    ("organisations", "Organisations named"),
    ("geography", "Story geography"),
    ("pipeline", "Pipeline"),
)

GROUP_OF = {
    "body": "article",
    "excerpt": "article",
    "published": "article",
    "url": "article",
    "title": "article",
    "dataset": "publisher",
    "publisher": "publisher",
    "publisher_name": "publisher",
    "syndication_source": "publisher",
    "republisher": "publisher",
    "owner": "publisher",
    "publisher_city": "publisher",
    "publisher_county": "publisher",
    "publisher_state": "publisher",
    "publisher_type": "publisher",
    "publisher_frequency": "publisher",
    "newsroom_type": "publisher",
    "author": "story",
    "status": "pipeline",
    "wire": "story",
    "cin_primary": "story",
    "cin_alternate": "story",
    "month": "time",
    "year": "time",
    "scope": "story",
    "subject": "story",
    "topic": "story",
    "format": "story",
    "timeframe": "story",
    "user_need": "story",
    "model": "pipeline",
    "skip_reason": "pipeline",
    "geo_skip_reason": "pipeline",
    "person_type": "people",
    "person_nature": "people",
    "person_public": "people",
    "person_name": "people",
    "person_affiliation": "people",
    "org_type": "organisations",
    "org_nature": "organisations",
    "org_name": "organisations",
    "geo_covered": "geography",
    "geo_state": "geography",
    "geo_county": "geography",
    "geo_place": "geography",
    "point_place": "geography",
    "point_precision": "geography",
    "point_method": "geography",
    "point_zcta": "geography",
    "is_news_content": "pipeline",
    "content_gate_reason": "pipeline",
}


def explodes(key):
    """The path a multi-valued dimension's values come from, or None.

    Two sources, one question: `explode` is a text column holding a list,
    `explode_join` is the rows of a joined table. Asked here so that adding
    a source cannot leave some caller still testing for the other one --
    which is exactly what happened, and turned two geography dimensions
    into a KeyError on 'expr'.
    """
    dimension = DIMENSIONS.get(key) or {}
    return dimension.get("explode") or dimension.get("explode_join")


def _run_exploded(spec, scopes, dim_keys, measure_key, exploded):
    """The pivot, where one dimension holds several values per article.

    Grouped in Python because it has to be: the place set is a text
    column holding JSON, and no GROUP BY can reach inside it. This is the
    same explosion the story map does for its shaded layer, generalised
    to sit beside other dimensions.

    Counted as distinct things rather than summed, so an article
    mentioning a county twice is one story about it.
    """
    import json as _json

    from datasets.geo import county_of

    if measure_key not in EXPLODED_MEASURES:
        raise CorpusSpecError(
            f"{DIMENSIONS[exploded]['label']} holds several values per story, "
            f"so it can be counted by "
            f"{' or '.join(MEASURES[m]['label'].lower() for m in EXPLODED_MEASURES)}"
            f" but not by {MEASURES[measure_key]['label'].lower()}."
        )

    others = [key for key in dim_keys if key != exploded]
    alias = {key: f"{DIM_PREFIX}{key}" for key in others}
    # Two sources for the same shape of answer. `explode` reads a text
    # column holding a list; `explode_join` reads the rows of
    # article_geoids, which is where the same geography lives with the
    # editorial distinction attached -- and where far more of it lives: the
    # text column is populated for 7,153 articles and the table for 13,128,
    # a strict superset with nothing of its own.
    joined = DIMENSIONS[exploded].get("explode_join")
    path = explodes(exploded)
    qs = _base_queryset(spec, scopes).exclude(**{f"{path}__isnull": True})
    keep = DIMENSIONS[exploded].get("explode_where")
    if keep is not None:
        qs = qs.filter(keep)
    if others:
        qs = qs.annotate(**{alias[key]: DIMENSIONS[key]["expr"] for key in others})

    columns = ["id", "candidate_link__source_id", path]
    columns += [alias[key] for key in others]

    # One bucket per group, holding the ids it has seen: the measure is a
    # count of distinct things and a story reaching a county twice is one
    # story about that county.
    seen, unresolved = {}, set()
    counted = "id" if measure_key == "articles" else "candidate_link__source_id"
    # The facet, for the dimension that holds several values per article.
    # `_base_queryset` cannot narrow this one -- the values are inside a
    # text column -- so it is applied here, once they have been taken
    # apart. Narrowing the article would be the wrong answer anyway: a
    # story covering three counties still belongs in the one that was
    # ticked, and dropping the story would lose the other two as well.
    only_values = (spec.get("only") or {}).get(exploded) or []
    # Compared as the chart shows it. The facet offers "Boone, MO" because
    # "29019" is not a value anybody can tick; the code stays underneath,
    # where the centroid is looked up by it.
    wanted = {str(v) for v in only_values} or None
    shown = (
        county_label
        if DIMENSIONS[exploded].get("geo_level") == "counties"
        else (lambda v: v)
    )
    # Fetched in one go rather than streamed. A server-side cursor over
    # this join took fifty seconds against production where one fetch of
    # the same fifteen thousand rows takes five: the rows are small, and
    # the round trips are the cost.
    for row in qs.values_list(*columns):
        article, source, raw = row[0], row[1], row[2]
        rest = row[3:]
        if joined:
            # One row per geoid already; the join did the exploding.
            places = [raw] if raw else []
        else:
            try:
                places = _json.loads(raw) if raw else []
            except (TypeError, ValueError):
                continue
        counties = set()
        for place in places or ():
            county = county_of(place)
            if county is None:
                unresolved.add(str(place))
                continue
            counties.add(county)
        if wanted is not None:
            counties = {c for c in counties if shown(c) in wanted}
        for county in counties:
            key = (*rest, county)
            seen.setdefault(key, set()).add(article if counted == "id" else source)

    rows = []
    for key, ids in seen.items():
        row = dict(zip(others, key[:-1], strict=True))
        row[exploded] = key[-1]
        row[measure_key] = len(ids)
        rows.append(row)
    rows.sort(key=lambda r: -r[measure_key])
    return rows, len(unresolved)


def _run_rows(spec, scopes, dim_keys):
    """The articles themselves, one row each, not grouped.

    A headline is unique to its story, so grouping by one makes every
    story its own group -- a listing, arrived at by hashing every headline
    and every body text on the way. This asks for the rows instead.

    Newest first, because a table of stories is read from the top and the
    top is the recent end. Bounded by the same ceiling as a pivot, and it
    says when it hit it.
    """
    alias = {key: f"{DIM_PREFIX}{key}" for key in dim_keys}
    qs = _base_queryset(spec, scopes).annotate(
        **{alias[key]: DIMENSIONS[key]["expr"] for key in dim_keys}
    )
    for key in dim_keys:
        requires = DIMENSIONS[key].get("requires")
        if requires is not None:
            qs = qs.filter(requires)

    columns = [alias[key] for key in dim_keys]
    # Nulls last. Postgres puts them first on a descending sort, so a table
    # of stories would open on the ones with no date -- which reads as a
    # table of nothing.
    fetched = list(
        qs.order_by(F("publish_date").desc(nulls_last=True)).values(*columns)[
            : MAX_GROUPS + 1
        ]
    )
    truncated = len(fetched) > MAX_GROUPS
    fetched = fetched[:MAX_GROUPS]

    rows = [
        {DIMENSIONS[key]["label"]: row[alias[key]] for key in dim_keys}
        for row in fetched
    ]
    return rows, {
        "qualifying_groups": None,
        "thresholds": {"min_articles": 0, "min_publishers": 0},
        "dimensions": [
            {
                "key": k,
                "label": DIMENSIONS[k]["label"],
                "geo_level": None,
                "note": DIMENSIONS[k].get("note"),
            }
            for k in dim_keys
        ],
        "measure": None,
        "groups": len(rows),
        "truncated": truncated,
        "rows_considered": None,
        "rows_used": None,
    }


def measures_of(spec):
    """The values a spec asks for, in the order they were chosen.

    `measures` is the list; `measure` is its first entry, kept because
    every other path in this module reads that one key. A spec saved before
    a table could carry several values has only `measure`, and is a list of
    one.
    """
    listed = [m for m in (spec.get("measures") or []) if m]
    if listed:
        return list(dict.fromkeys(listed))
    return [spec.get("measure") or "articles"]


def run_values(spec, scopes):
    """Run a pivot for SEVERAL values over the same rows, joined into one table.

    A pivot emits one measure per query, and the byline report's newsroom
    view needs two -- unique bylines and articles beside each newsroom. So
    the pivot runs once per value with the same dimensions and filters, and
    the results are joined on the dimension values they share.

    THE FIRST VALUE LEADS. A top-N or a minimum count narrows each run
    separately, so "top ten newsrooms by articles" and "top ten by bylines"
    can be two different tens. The first value's rows are the table; the
    others are looked up for those rows, and a row a later value did not
    return carries None rather than a number nobody computed. With no
    narrowing every run groups the same rows and nothing is missing.

    One value is exactly `run_spec`, so nothing that asks for one changes.
    """
    rows, meta = _run_values(spec, scopes)
    return in_column_order(rows, spec), meta


def in_column_order(rows, spec):
    """Rows with their fields in the order the table's columns were set.

    A pivot writes its dimensions and then its measure, which put every
    value after every row: "Owner, Unique bylines, Newsroom, Articles" came
    out with both numbers at the end. Ordered here, in the rows themselves,
    so the table, the CSV and the snapshot all read the same way. A field
    the order does not name -- a centroid on a place row -- keeps its place
    after the rest.
    """
    order = spec.get("columns") or []
    if not order or not rows:
        return rows
    labels = [
        DIMENSIONS[c]["label"] if c in DIMENSIONS else measure_label_for(c)
        for c in order
        if c in DIMENSIONS or c in MEASURES
    ]
    return [
        {
            **{k: row[k] for k in labels if k in row},
            **{k: v for k, v in row.items() if k not in labels},
        }
        for row in rows
    ]


def _run_values(spec, scopes):
    """The rows for every value, joined; see run_values."""
    wanted = measures_of(spec)
    rows, meta = run_spec({**spec, "measure": wanted[0]}, scopes)
    if len(wanted) == 1:
        return rows, meta

    keys = [d["label"] for d in meta.get("dimensions") or []]
    labels = [meta["measure"]["label"]]
    for extra in wanted[1:]:
        more, more_meta = run_spec({**spec, "measure": extra}, scopes)
        label = more_meta["measure"]["label"]
        by_key = {tuple(r.get(k) for k in keys): r for r in more}
        for row in rows:
            found = by_key.get(tuple(row.get(k) for k in keys)) or {}
            row[label] = found.get(label)
            # A group's unique bylines travel with the value that counted them.
            if GROUP_BYLINES in found:
                row[GROUP_BYLINES] = found[GROUP_BYLINES]
        labels.append(label)

    # About the rows, not a column of them, so after every column.
    for row in rows:
        if GROUP_BYLINES in row:
            row[GROUP_BYLINES] = row.pop(GROUP_BYLINES)
    meta = {
        **meta,
        "measures": [
            {"key": key, "label": label}
            for key, label in zip(wanted, labels, strict=True)
        ],
    }
    return rows, meta


def run_spec(spec, scopes):
    """Run a pivot spec and return (rows, meta).

    Bylines are counted and listed by name. Unique bylines is counted from a
    pivot by Byline; a Byline column drops the blank pieces a split leaves
    ("A, " is "A" and nothing) and, under a filter, the co-authors of the
    names that were ticked.
    """
    dim_keys = [k for k in (spec.get("dimensions") or []) if k]
    measure_key = spec.get("measure", "articles")
    if MEASURES.get(measure_key, {}).get("by_name") and not any(
        DIMENSIONS.get(k, {}).get("row_level") for k in dim_keys
    ):
        return _run_bylines(spec, scopes)
    rows, meta = _run_spec(spec, scopes)
    if "author" in dim_keys:
        label = DIMENSIONS["author"]["label"]
        ticked = set((spec.get("only") or {}).get("author") or [])
        rows = [
            r
            for r in rows
            if str(r.get(label) or "").strip()
            and (not ticked or r.get(label) in ticked)
        ]
        meta = {**meta, "groups": len(rows)}
    return rows, meta


#: A field on each row of a unique-bylines pivot grouped by more than one
#: dimension: for each outer dimension, the distinct names across the whole
#: group -- {"Owner": 42}. A group's rows cannot be summed for it: a reporter
#: filing for three Gray stations is one byline in Gray, not three. The
#: renderer names the group with it and draws no column for it; "__" marks a
#: field that is about the rows rather than a column of them.
GROUP_BYLINES = "__group_bylines"


def _run_bylines(spec, scopes):
    """Unique bylines: distinct names per group, from a pivot by Byline.

    The top-N applies to the groups counted, not to the names underneath
    them, so it is lifted off the inner pivot and applied here.
    """
    dim_keys = list(dict.fromkeys(k for k in (spec.get("dimensions") or []) if k))
    inner = dim_keys if "author" in dim_keys else dim_keys + ["author"]
    rows, meta = run_spec(
        {**spec, "dimensions": inner, "measure": "articles", "top": 0}, scopes
    )
    labels = [DIMENSIONS[k]["label"] for k in dim_keys]
    byline = DIMENSIONS["author"]["label"]
    names: dict[tuple, set] = {}
    for row in rows:
        names.setdefault(tuple(row.get(k) for k in labels), set()).add(row[byline])
    measure_label = measure_label_for("bylines")
    out = [
        {**dict(zip(labels, key, strict=True)), measure_label: len(found)}
        for key, found in names.items()
    ]
    out.sort(key=lambda r: -r[measure_label])
    wanted = _top_wanted(spec, len({r[labels[0]] for r in out}))
    if wanted:
        keep = []
        for row in out:
            if row[labels[0]] not in keep:
                keep.append(row[labels[0]])
        keep = set(keep[:wanted])
        out = [r for r in out if r[labels[0]] in keep]
    # Each group's own count, over the rows kept -- the same dates, filters
    # and newsrooms the table shows, and nothing the top-N dropped.
    if len(labels) > 1:
        kept = [tuple(r.get(k) for k in labels) for r in out]
        for row, key in zip(out, kept, strict=True):
            row[GROUP_BYLINES] = {
                labels[depth]: len(
                    set().union(
                        *(names[k] for k in kept if k[: depth + 1] == key[: depth + 1])
                    )
                )
                for depth in range(len(labels) - 1)
            }
    return out, {
        **meta,
        "dimensions": [d for d in meta.get("dimensions") or [] if d["key"] in dim_keys],
        "measure": {"key": "bylines", "label": measure_label},
        "groups": len(out),
    }


def _run_spec(spec, scopes):
    """Run a pivot spec and return (rows, meta).

    One dimension gives a category table (bar, donut, map); two give the
    cross-tab that chord and arc diagrams read as from/to/value; a table
    takes as many columns as somebody ticks.
    """
    # Deduplicated, in the order they were ticked. A column ticked twice is
    # one column, and grouping by it twice would be a second identical
    # column beside the first.
    #
    # No cap on how many. Two was the cap for everything, which is a
    # chart's number -- one dimension is a category chart, two are the
    # cross-tab a chord or a sankey reads -- and a table exists to have
    # columns. A chart cannot exceed two anyway: it has only that many
    # roles to fill. The real maximum is how many dimensions there are, and
    # MAX_GROUPS bounds what comes back however many are used.
    dim_keys = list(dict.fromkeys(k for k in (spec.get("dimensions") or []) if k))
    if not dim_keys:
        raise CorpusSpecError("Pick at least one dimension to group by.")
    for key in dim_keys:
        if key not in DIMENSIONS:
            raise CorpusSpecError(f"Unknown dimension: {key}")

    # A headline, a link, a date, the text: unique to one story each, so
    # grouping by them makes every story its own group. That is a listing,
    # reached by hashing every body text on the way. Ask for the rows.
    if any(DIMENSIONS[k].get("row_level") for k in dim_keys):
        grouped = [k for k in dim_keys if not DIMENSIONS[k].get("row_level")]
        if any(explodes(k) or DIMENSIONS[k].get("multi") for k in grouped):
            raise CorpusSpecError(
                "A column that names several per story cannot sit beside the "
                "story's own headline or text. Choose one or the other."
            )
        return _run_rows(spec, scopes, dim_keys)
    for key in dim_keys:
        if key not in DIMENSIONS:
            raise CorpusSpecError(f"Unknown dimension: {key}")
    measure_key = spec.get("measure", "articles")
    if measure_key not in MEASURES:
        raise CorpusSpecError(f"Unknown measure: {measure_key}")

    # A dimension holding several values per story cannot be grouped in
    # SQL -- the place set is a text column holding JSON -- so it takes
    # its own path, and only one of them can be in a pivot: two would
    # multiply each other and count a story once per pair of counties it
    # touches.
    # A dimension that joins one-to-many multiplies the rows it groups, so
    # anything but a distinct count is counted once per person or
    # organisation named. Cost summed that way is not a bigger number, it
    # is a wrong one, and nothing about the chart would say so.
    joined = [k for k in dim_keys if DIMENSIONS[k].get("multi")]
    if joined and measure_key not in EXPLODED_MEASURES:
        raise CorpusSpecError(
            f"{DIMENSIONS[joined[0]]['label']} names several per story, so it "
            f"can be counted by "
            f"{' or '.join(MEASURES[m]['label'].lower() for m in EXPLODED_MEASURES)}"
            f" but not by {MEASURES[measure_key]['label'].lower()}."
        )

    exploding = [k for k in dim_keys if explodes(k)]
    if len(exploding) > 1:
        raise CorpusSpecError(
            "Only one dimension holding several values per story at a time."
        )
    if exploding:
        rows, unresolved = _run_exploded(
            spec, scopes, dim_keys, measure_key, exploding[0]
        )
        rows, narrowed = _narrow_to_the_first(rows, dim_keys, measure_key, spec)
        out = []
        for row in rows:
            item = {}
            for k in dim_keys:
                value = row[k]
                # A county reads as its name. "29095" is a chart nobody
                # can read, and the code is still what the centroid is
                # looked up by.
                if DIMENSIONS[k].get("geo_level") == "counties" and k == exploding[0]:
                    value = county_label(value)
                item[DIMENSIONS[k]["label"]] = value
            item[measure_label_for(measure_key)] = row[measure_key]
            lat, lon = centroid(str(row[exploding[0]] or ""))
            if lat is not None:
                item[LAT_LABEL], item[LON_LABEL] = lat, lon
            out.append(item)
        return out, {
            "qualifying_groups": None,
            "thresholds": {"min_articles": 0, "min_publishers": 0},
            "dimensions": [
                {
                    "key": k,
                    "label": DIMENSIONS[k]["label"],
                    "geo_level": DIMENSIONS[k].get("geo_level"),
                    "note": DIMENSIONS[k].get("note"),
                }
                for k in dim_keys
            ],
            "measure": {"key": measure_key, "label": measure_label_for(measure_key)},
            "groups": len(out),
            "truncated": False,
            "narrowed_away": narrowed,
            "rows_considered": None,
            "rows_used": None,
            "unresolved_places": unresolved,
        }

    base = _base_queryset(spec, scopes)
    needed = [
        DIMENSIONS[key]["requires"]
        for key in dim_keys
        if DIMENSIONS[key].get("requires") is not None
    ]
    qs = base
    for requires in needed:
        qs = qs.filter(requires)
    # What the requirement cost, for the meta: the stories considered and
    # the stories with a row. One aggregate rather than two full counts,
    # and distinct, because a requirement that reaches a many-row
    # relation (`people__…`) joins it, and a plain count of the join
    # counted a story once per person named in it.
    counts = None
    if needed:
        every = functools.reduce(operator.and_, needed)
        counts = base.aggregate(
            considered=Count("id", distinct=True),
            used=Count("id", filter=every, distinct=True),
        )

    rollups = {k: DIMENSIONS[k].get("rollup") for k in dim_keys}
    has_rollup = any(rollups.values())
    if has_rollup and MEASURES[measure_key].get("combine") is None:
        raise CorpusSpecError(
            f"{measure_label_for(measure_key)} cannot be combined across a "
            "rolled-up dimension without double counting. Group by the raw "
            "coding, or pick a different measure."
        )

    qualifying = qualifying_values(spec, dim_keys[0], scopes)

    # Prefixed, because a dimension key is free to be the name of a field.
    # `wire` was: Article.wire is a real column, so annotating an alias of
    # that name raised "conflicts with a field on the model" and the whole
    # dimension was unusable. A prefix nothing else uses cannot collide.
    alias = {key: f"{DIM_PREFIX}{key}" for key in dim_keys}
    annotations = {alias[key]: DIMENSIONS[key]["expr"] for key in dim_keys}
    # A rollup needs its companion columns (the coding level) in the group.
    extra = []
    for key in dim_keys:
        for i, path in enumerate(DIMENSIONS[key].get("with", ())):
            name = f"{alias[key]}__with{i}"
            annotations[name] = F(path)
            extra.append(name)
    qs = qs.annotate(**annotations)
    if qualifying is not None:
        qs = qs.filter(**{f"{alias[dim_keys[0]]}__in": qualifying})
    # Exclude rows with no value for a grouping dimension: an unlabeled
    # bucket in a chart reads as a category, which it is not.
    if not spec.get("keep_null"):
        for key in dim_keys:
            qs = _present(qs, key, alias[key])

    measure_label = MEASURES[measure_key]["label"]
    aggregates = {measure_key: MEASURES[measure_key]["agg"]()}
    weight_fn = MEASURES[measure_key].get("weight")
    if has_rollup and weight_fn:
        aggregates["_w"] = weight_fn()
    limit = MAX_RAW_GROUPS if has_rollup else MAX_GROUPS
    rows = list(
        qs.values(*[alias[k] for k in dim_keys], *extra)
        .annotate(**aggregates)
        .order_by(f"-{measure_key}")[: limit + 1]
    )
    truncated = len(rows) > limit
    rows = rows[:limit]

    # Back to the plain dimension names. The alias exists only so an
    # annotation cannot collide with a real column -- `wire` is both a
    # dimension and a field on Article -- and everything downstream, the
    # fold and the output, is written in terms of the dimension. Without
    # this the rows arrive keyed `dim_cin_primary` and the first read of
    # `cin_primary` raises KeyError, which is every pivot that has a
    # dimension and no rollup.
    back = {v: k for k, v in alias.items()}
    rows = [{back.get(k, k): v for k, v in row.items()} for row in rows]

    if has_rollup:
        rows = _fold(rows, dim_keys, extra, rollups, measure_key, MEASURES)
        rows.sort(key=lambda r: (r[measure_key] is None, -(r[measure_key] or 0)))
        truncated = truncated or len(rows) > MAX_GROUPS
        rows = rows[:MAX_GROUPS]

    # Keep the largest few *relationships*, where the spec asks.
    #
    # The unit is the row, not either end of it. "The top ten publisher
    # names" and "the top ten cities" are two different narrowings that
    # intersect in a way nobody can predict, and neither of them is the
    # question a flow chart asks -- which is "which pairings are the
    # biggest". A row is one pairing, ranked by the amount that pairs
    # them.
    #
    # After the fold, because a rolled-up dimension does not exist in SQL:
    # geo_county is folded from place codings in Python, so a SQL LIMIT
    # could not rank the one that most needs ranking.
    rows, narrowed = _narrow_to_the_first(rows, dim_keys, measure_key, spec)

    # Rename to display headers and normalise types for JSON.
    out = []
    for row in rows:
        item = {}
        for key in dim_keys:
            value = row[key]
            item[DIMENSIONS[key]["label"]] = (
                value.date().isoformat()
                if hasattr(value, "date") and not isinstance(value, str)
                else value
            )
            # A place says where it is. The Census gazetteer carries an
            # internal point for every county and place, so a row grouped
            # by one can carry its own coordinates -- which is what lets a
            # point map take a place rather than a latitude and a
            # longitude as two separate measures. A pivot emits one
            # measure per query, so as two measures it could not be drawn
            # at all.
            #
            # The first geo dimension wins: a second pair of coordinates
            # in one row would be two answers to "where is this".
            if DIMENSIONS[key].get("geo_level") in _CENTRED and LAT_LABEL not in item:
                lat, lon = centroid(str(value or ""))
                if lat is not None:
                    item[LAT_LABEL], item[LON_LABEL] = lat, lon
        value = row[measure_key]
        item[measure_label] = float(value) if isinstance(value, float) else value
        out.append(item)

    meta = {
        "qualifying_groups": None if qualifying is None else len(qualifying),
        # How many values of the first dimension a "top ten" left out --
        # publishers, not pairings. A chart that narrowed silently is one
        # a reader takes for the whole picture.
        "narrowed_away": narrowed,
        "thresholds": {
            "min_articles": int(spec.get("min_articles") or 0),
            "min_publishers": int(spec.get("min_publishers") or 0),
        },
        "dimensions": [
            {
                "key": k,
                "label": DIMENSIONS[k]["label"],
                "geo_level": DIMENSIONS[k].get("geo_level"),
                "note": DIMENSIONS[k].get("note"),
            }
            for k in dim_keys
        ],
        "measure": {"key": measure_key, "label": measure_label},
        "groups": len(out),
        "truncated": truncated,
        "rows_considered": counts["considered"] if counts else None,
        "rows_used": counts["used"] if counts else None,
    }
    return out, meta


# --- the story map (the March Story Geography shape) ------------------------
#
# Two layers over one payload, because they answer different questions
# about the same stories:
#
#   points — each story's single claimed central location, at the
#            precision the model claimed it (place / block / county),
#            sized by how many stories share it.
#   areas  — counties shaded by how many *regional* stories mention a
#            place inside them. Regional stories deliberately have no
#            point (the pipeline records geo_skip_reason
#            "regional_uses_place_set"); their geography is the place
#            set in `geoids`, which is exactly what this layer draws.
#
# The place set is exploded in Python rather than SQL: it is a text
# column holding JSON, the corpus yields ~12k pairs, and doing it here
# keeps the sqlite test path identical to production.

STORY_MAP_LEVELS = ("place", "block", "county", "state", "tract")


def run_story_map(spec, scopes, config=None):
    """Return {'points': [...], 'areas': [...]} plus meta for a story map."""
    import json as _json

    from datasets.geo import to_county

    base = _base_queryset(spec, scopes)

    # WHAT A PERSON PUT IN, ON BOTH LAYERS.
    #
    # The requirement is that a human contribution is used in the app in
    # exactly the same way as the pipeline's own, and this is where that
    # is either true or it is not. `article_places_manual` is read here
    # because THIS is what a story map reads: `enrichment.point_*` for
    # the dots and `enrichment.geoids` for the shading. Writing the
    # contribution to `article_geoids` and stopping -- which is what the
    # first cut did -- put it in a table this function never opens, so a
    # reviewer's work changed nothing on screen and nothing said why.
    manual = list(
        ArticlePlaceManual.objects.filter(article_id__in=base.values("id")).values_list(
            "article_id", "geoid", "geoid_level", "is_point", "city", "county"
        )
    )

    points = list(
        base.filter(enrichment__point_lat__isnull=False)
        # GROUPED BY THE CODE, NOT BY THE MODEL'S WORDS FOR IT. `place`
        # was a grouping key, so one town arrived as two dots whenever the
        # model named a venue instead of the locality -- and the counts
        # were split with it. Taken as an aggregate instead, it is a
        # fallback name for a point that has no code, and the distinct
        # counts are computed across the whole place rather than per
        # phrasing.
        .values(
            geoid=F("enrichment__point_geoid"),
            level=F("enrichment__point_geoid_level"),
            lat=F("enrichment__point_lat"),
            lon=F("enrichment__point_lon"),
        )
        .annotate(
            stories=Count("id", distinct=True),
            publishers=Count("candidate_link__source_id", distinct=True),
            place=Min("enrichment__point_place"),
        )
        .order_by("-stories")[:MAX_GROUPS]
    )
    # A PLACE IS NAMED BY ITS CODE, NOT BY WHOEVER SUPPLIED THE CODE.
    #
    # `point_place` is the enrichment model's own words for where a story
    # is centred, and `point_geoid` beside it is what the FIPS ladder
    # resolved. When the model answers with a VENUE instead of a locality
    # the code is still right and the string is not -- and this layer
    # GROUPS by the string, so one town arrives as two dots:
    #
    #     2932572  Holden (11 stories)  /  "high school football
    #              field/track" (1 story, 1 publisher)
    #     2959096  Poplar Bluff (49)    /  "Three Rivers College" (1)
    #     2951644  Nevada (64)          /  "Ella Maxwell Fine Arts
    #              Center" (1)
    #     2919792  Doniphan (38)        /  "Pilgrim's Rest Church" (1),
    #              "near Highway C" (1)
    #
    # Eight such rows in production on 2026-09-15 across 832 coded
    # places. The label is the visible part; the undercount is the harm,
    # because Holden read as 11 stories when it had 12.
    #
    # The areas layer below already names itself from the geoid. This
    # does the same, and keeps the model's string only where there is no
    # code to name it by.
    for row in points:
        row["lat"] = float(row["lat"]) if row["lat"] is not None else None
        row["lon"] = float(row["lon"]) if row["lon"] is not None else None
        # Every block on this page, looked up once. A story coded to a block
    # is countable under its city only through this table -- the code
    # itself carries state, county, tract and block group and never the
    # place.
    block_cities = places_for_blocks(
        row["geoid"] for row in points if row["level"] == "block"
    )
    for row in points:
        pass
        # WHICH LEVELS THE CENSUS CAN NAME, AND WHICH IT CANNOT.
        #
        #   state   name         Missouri
        #   county  name         Johnson County
        #   place   name         Holden city
        #   tract   number only
        #   block   number only  290190021003043 is state 29, county 019,
        #                        tract 0021.00, block group 3, block 043
        #
        # WHERE THE CENSUS HAS A NAME, IT WINS. A venue at place level is
        # standing in for a town that has a name of its own, which is how
        # "high school football field/track" came to be a place.
        #
        # WHERE IT HAS NONE, THE ENTITY IS THE ONLY NAME THERE IS, and it
        # is kept. "Ella Maxwell Fine Arts Center" against a block geoid
        # says something the digits cannot, and that is the level where
        # naming a venue is worth doing.
        #
        # An unnamed code falls back up the ladder -- county, then state,
        # since tract and block group have no names and a block's digits
        # do not encode its city. Coarser than the coding, but a dot with
        # no label is worse than a coarse one, and the precision column
        # still says which level the coding was.
        level = row["level"]
        if level in ("place", "county", "state"):
            named = geoid_label(row["geoid"], level)
        else:
            # THE ENTITY IS THE LABEL; THE CITY IS THE AGGREGATION KEY.
            # Two different jobs, and the crosswalk must not do the first.
            # "Ella Maxwell Fine Arts Center" tells a reader where in
            # Nevada the story happened; replacing it with "Nevada, MO"
            # would throw away the only thing the block coding bought.
            #
            # So the city fills a GAP rather than overwriting a name: a
            # block the model did not name reads "Columbia, MO" instead of
            # falling all the way back to "Boone, MO". `city_geoid` is
            # what a map groups by, and it is computed beside this rather
            # than instead of it.
            city = block_cities.get(row["geoid"]) if level == "block" else None
            named = row.get("place") or geoid_label(city, "place")
            if not named and level == "block":
                # UNINCORPORATED IS A NAME, NOT A MISSING ONE. A block in
                # no Census place -- 53% of Missouri -- is rural land
                # between towns, and that is what it IS rather than a
                # lookup that failed. Labelling it with its county instead
                # would put a dot called "Adair, MO" next to a dot called
                # "Adair, MO" that really is the county coding, and the
                # two mean different things.
                #
                # The county still travels, on the county rung, so the
                # point is aggregable and a reader can see where it is.
                # The coordinates are the enrichment's own: all 60
                # block-coded rows carry one, 54 distinct points for 54
                # distinct blocks, so the dot lands where the story was
                # rather than on a centroid.
                named = UNINCORPORATED
            named = named or geoid_label(row["geoid"], level)
        # EVERY RUNG THE CODING CAN REACH, not just the one it is
        # labelled with. A row carrying only its own label can be shown
        # but not aggregated -- a block-coded story could not be counted
        # by county, a place-coded one not by state -- even though both
        # are derivable. Filled once here so a map can group by whichever
        # rung it wants, and named as well as coded so the grouping has
        # something to print. None at a rung means the coding genuinely
        # cannot reach it, never that nobody looked.
        row.update(ladder(row["geoid"], row["level"], blocks=block_cities))
        if named:
            row["place"] = named
    # A HUMAN CENTRE IS A DOT WHERE THE PIPELINE FOUND NONE.
    #
    # The same rule the crawler's own merge uses (`is_point and geoid is
    # None`): where both exist both are RECORDED, because neither is
    # evidence the other is wrong, but only one can be the dot for one
    # story or the map double-counts it.
    #
    # Coordinates come from the Census internal point for the geoid --
    # the reviewer typed a name, never a position, and INTPTLAT is a
    # point guaranteed to lie inside the shape.
    # NARROWED TO THE ROWS THESE ANSWER ABOUT. Both are consulted only
    # inside the loop below, and only for an article a reviewer placed by
    # hand -- of which there are a few dozen. Asked of the whole queryset
    # they scanned the entire corpus to look up that handful: 66s for the
    # placed ids and 31s for the sources, measured over four datasets
    # against a database with nothing else running.
    #
    # An empty `manual` asks nothing at all, which is the common case: a
    # map where nobody has placed a story by hand paid 97 seconds for two
    # answers it never read.
    manual_ids = {article_id for article_id, *_rest in manual}
    already_placed = (
        set(
            base.filter(
                id__in=manual_ids, enrichment__point_lat__isnull=False
            ).values_list("id", flat=True)
        )
        if manual_ids
        else set()
    )
    source_of = (
        dict(
            base.filter(id__in=manual_ids).values_list(
                "id", "candidate_link__source_id"
            )
        )
        if manual_ids
        else {}
    )
    by_geoid = {}
    for article_id, geoid, level, is_point, city, county in manual:
        if not is_point or not geoid or article_id in already_placed:
            continue
        lat, lon = centroid(geoid)
        if lat is None:
            # No internal point means nothing to draw. The row still
            # shades its county below -- a contribution is not lost for
            # want of a coordinate.
            continue
        entry = by_geoid.setdefault(
            geoid,
            {
                "geoid": geoid,
                "level": level,
                "place": city or county or county_label(geoid),
                "lat": lat,
                "lon": lon,
                "_articles": set(),
                "_publishers": set(),
            },
        )
        entry["_articles"].add(article_id)
        if source_of.get(article_id):
            entry["_publishers"].add(source_of[article_id])

    # MERGED INTO THE DOT ALREADY THERE, not appended beside it.
    #
    # Appending gave Linn two dots at the same coordinates -- one of 21
    # stories and one of 1 -- stacked so the second was invisible and the
    # tooltip showed whichever drew last. Two dots for one place is not a
    # second place.
    existing = {row["geoid"]: row for row in points}
    if by_geoid:
        # The publishers behind the dots this collides with, so the
        # merged count is a union and not a sum: one newsroom with both
        # a pipeline-placed and a hand-placed story is one publisher.
        for geoid, source_id in base.filter(
            enrichment__point_geoid__in=list(by_geoid)
        ).values_list("enrichment__point_geoid", "candidate_link__source_id"):
            if geoid in by_geoid and source_id:
                by_geoid[geoid]["_publishers"].add(source_id)

    for geoid, entry in by_geoid.items():
        stories = len(entry.pop("_articles"))
        publishers = len(entry.pop("_publishers"))
        hit = existing.get(geoid)
        if hit is not None:
            # Story counts add: a human centre is only recorded where the
            # pipeline placed nothing, so the two sets cannot overlap.
            hit["stories"] += stories
            hit["publishers"] = max(hit["publishers"], publishers)
            continue
        entry["stories"] = stories
        entry["publishers"] = publishers
        points.append(entry)
    # AFTER THE HUMAN CENTRES, NOT BEFORE THEM. A reviewer's own dot is
    # appended above, so filling the ladder or rolling up any earlier
    # reached only the pipeline's own points: seven manually placed rows
    # arrived with no state, no county and no city, and a roll-up left
    # them sitting beside the city they belong to instead of in it.
    for row in points:
        if "state_geoid" not in row:
            row.update(ladder(row["geoid"], row["level"], blocks=block_cities))

    # ROLL UP TO CITY, where the visual asks for it.
    #
    # The corpus codes stories at four precisions, so one town can carry
    # several dots: a story placed to a block sits at the block, one
    # placed to the city at the city. True, and noisy. A map OF CITIES
    # wants them counted together.
    #
    # Stories add, because each article has one point and the groups are
    # disjoint. PUBLISHERS DO NOT -- two dots in a town may share one --
    # so the union of the ids is counted rather than the counts summed.
    # The coordinates become the city's, since the merged dot is the city
    # and not any of the points that went into it.
    #
    # A story coded only to a county or a state belongs to no city. It is
    # left exactly where it was rather than invented into one.
    if (config or {}).get("roll_up") == "city":
        # WHO WROTE AT EACH DOT, FETCHED ONLY FOR THE DOTS THAT MERGE.
        #
        # Publishers are a distinct count, so merging two dots cannot add
        # them: the same newsroom may have written at both, and 2 + 2 is
        # not necessarily 4. The union of the ids is the only honest
        # answer.
        #
        # Asking for those ids as an aggregate on the main query -- an
        # ArrayAgg beside the counts -- cost 20.5s -> 63.3s against the
        # live corpus, and charged it to EVERY story map whether or not
        # anyone had asked to roll one up. Almost every point is already
        # its own city and merges with nothing; only the handful coded to
        # a block move. So the ids are fetched here, for those geoids
        # alone, and the default path is left as it was.
        moving = sorted(
            {
                row["geoid"]
                for row in points
                if row.get("city_geoid") and row["city_geoid"] != row["geoid"]
            }
        )
        merging_into = {
            row["city_geoid"]
            for row in points
            if row.get("city_geoid") and row["city_geoid"] != row["geoid"]
        }
        wanted = moving + sorted(
            {
                row["geoid"]
                for row in points
                if row.get("city_geoid") and row["geoid"] in merging_into
            }
        )
        ids_by_geoid = {}
        if wanted:
            for geoid, source in (
                base.filter(enrichment__point_geoid__in=wanted)
                .values_list("enrichment__point_geoid", "candidate_link__source_id")
                .distinct()
            ):
                if source:
                    ids_by_geoid.setdefault(geoid, set()).add(source)

        merged, kept = {}, []
        for row in points:
            city = row.get("city_geoid")
            if not city:
                kept.append(row)
                continue
            into = merged.get(city)
            ids = ids_by_geoid.get(row["geoid"], set())
            if into is None:
                lat, lon = centroid(city)
                merged[city] = {
                    **row,
                    "geoid": city,
                    "level": "place",
                    "place": row.get("city") or row.get("place"),
                    "lat": lat if lat is not None else row["lat"],
                    "lon": lon if lon is not None else row["lon"],
                    "_ids": set(ids),
                    "_counted": row["publishers"],
                }
                continue
            into["stories"] += row["stories"]
            into["_ids"] |= ids
        for row in merged.values():
            # The ids where we have them; otherwise the count the query
            # already gave, because a dot that merged with nothing needs
            # no correction.
            row["publishers"] = len(row["_ids"]) or row["_counted"]
            del row["_ids"], row["_counted"]
        points = sorted([*merged.values(), *kept], key=lambda r: -r["stories"])[
            :MAX_GROUPS
        ]

    points.sort(key=lambda r: -r["stories"])

    # A map about chosen counties draws the stories centred in them. A story
    # centred in Kansas City that names Columbia is about Boone and shades
    # it, but its dot belongs in Jackson, and on a map of Boone it was a
    # central location outside every county asked for.
    about = {c for c in (spec.get("about_counties") or []) if c}
    elsewhere = 0
    if about:
        inside = [p for p in points if to_county(str(p["geoid"]), p["level"]) in about]
        elsewhere = sum(p["stories"] for p in points) - sum(
            p["stories"] for p in inside
        )
        points = inside

    del points[MAX_GROUPS:]

    # The shaded layer is every mention, from every story.
    #
    # The two layers already divide cleanly: `point_geoid` is the story's
    # central location and `enrichment.geoids` carries ONLY the mentions,
    # never repeating the point. So the dots carry the centrals and the
    # shading carries the geography the dots do not claim, which is the
    # split this map is for.
    #
    # It used to filter that shading to `scope='regional'` as well, which
    # is a different and much narrower question. Measured on "Where Osage
    # County reports": 27 of 82 stories carry mentions and the shading
    # was drawn from 6. The 21 discarded were stories with a central
    # point AND mentions -- a piece centred on Linn that also names
    # Jefferson City and Columbia had all three recorded, drew the dot,
    # and shaded neither county.
    #
    # There was no control for it, so no author could see the map was
    # answering a narrower question than its title.
    area_qs = base.exclude(enrichment__geoids__isnull=True)
    by_county = {}
    considered = 0
    unresolved = set()
    areas_truncated = False
    # In id order, so past the limit the same stories shade the map on
    # every run rather than whichever rows Postgres returned first; the
    # one row beyond the limit is how the cut is known and reported.
    for n, (article_id, raw) in enumerate(
        area_qs.order_by("id").values_list("id", "enrichment__geoids")[
            : MAX_RAW_GROUPS + 1
        ]
    ):
        if n == MAX_RAW_GROUPS:
            areas_truncated = True
            break
        try:
            places = _json.loads(raw) if raw else []
        except (TypeError, ValueError):
            continue
        if not places:
            continue
        considered += 1
        for place in places:
            county = to_county(str(place), "place")
            if county is None:
                unresolved.add(str(place))
                continue
            # A story touching three places in one county counts once.
            by_county.setdefault(county, set()).add(article_id)
    # A column headed `county` holding `29151` is the thing a reader
    # complains about, and adding a second column beside it called `name`
    # made the table read as though the county were the code and the name
    # were something else.
    #
    # So the code is `geoid`, which is what it is and what the points
    # layer beside it already calls the same thing, and `county name`
    # holds the name. The code stays in the payload because the map
    # matches boundary shapes on it -- dropping it stops the shading.
    # EVERY manual row shades, point or mention -- the same as the
    # pipeline, whose point rolls up to its county too. `to_county`
    # takes the rung: a county geoid is already the answer, a place
    # geoid has to be looked up, and passing "place" for a county code
    # returns nothing at all.
    for article_id, geoid, level, _is_point, _city, _county in manual:
        if not geoid:
            continue
        county = to_county(str(geoid), level or "place")
        if county is None:
            unresolved.add(str(geoid))
            continue
        by_county.setdefault(county, set()).add(article_id)

    # A map about chosen counties shades those counties and no others. The
    # stories about them name their neighbours too, and a whole-state frame
    # shaded every county one of them happened to mention -- a map of where
    # Boone's coverage reaches, when it was asked for Boone.
    areas = [
        {
            "geoid": county,
            "county name": county_label(county),
            "stories": len(ids),
        }
        for county, ids in sorted(by_county.items(), key=lambda kv: -len(kv[1]))
        if not about or county in about
    ]

    meta = {
        "points": len(points),
        "point_stories": sum(p["stories"] for p in points),
        "areas": len(areas),
        "area_stories": considered,
        "unresolved_places": len(unresolved),
    }
    if areas_truncated:
        meta["areas_truncated"] = MAX_RAW_GROUPS
    if about:
        meta["centred_elsewhere"] = elsewhere
    if not points and not areas:
        meta["empty_because"] = _why_nothing_mapped(spec, scopes)
    return {"points": points, "areas": areas, "meta": meta}


def _why_nothing_mapped(spec, scopes):
    """Which filter empties the map, with the numbers behind it.

    "No mapped stories" is true and useless, and so is a guess dressed as
    a diagnosis -- "the newsrooms published nothing" is not something a
    reader should have to take on trust when they know the county has
    newspapers. So each filter is relaxed in turn and the counts are
    reported: whichever one takes the total from something to nothing is
    the one to change.
    """
    narrowed = _base_queryset(spec, scopes).count()
    if narrowed:
        return (
            f"{narrowed:,} articles match, and none carry a location the map "
            "can place. They may not be enriched yet."
        )

    # Same slice, without the newsroom filter.
    without_publishers = dict(spec)
    without_publishers.pop("publishers", None)
    ignoring_newsrooms = _base_queryset(without_publishers, scopes).count()
    chosen = len(spec.get("publishers") or ())
    if chosen and ignoring_newsrooms:
        return (
            f"None of the {chosen:,} newsrooms chosen published between "
            f"{spec.get('from') or 'the start'} and {spec.get('to') or 'now'}, "
            f"though {ignoring_newsrooms:,} articles in this data did. "
            "Check the newsrooms, or widen the dates."
        )

    # Same slice, without the dates either.
    undated = {k: v for k, v in without_publishers.items() if k not in ("from", "to")}
    ignoring_dates = _base_queryset(undated, scopes).count()
    if ignoring_dates:
        return (
            f"Nothing published between {spec.get('from') or 'the start'} and "
            f"{spec.get('to') or 'now'}. {ignoring_dates:,} articles sit "
            "outside that range."
        )
    return "No articles in the datasets this visual is wired to."


def _cache_key(prefix, *parts):
    """A short, total key for a corpus answer.

    Everything that changes the answer goes in, and `scopes` above all:
    it is what a person is allowed to read, so a key without it would
    serve one author's counts to somebody with no grant on that dataset.
    Hashed because a spec with a publisher list is longer than a cache
    key may be.
    """
    import hashlib
    import json

    blob = json.dumps(parts, sort_keys=True, default=str)
    return (
        f"{prefix}.{corpus_version()}."
        f"{hashlib.sha1(blob.encode()).hexdigest()[:24]}"
    )


#: How long a counted answer is kept. Long, because the key carries the
#: version below: a stale entry is not possible, only an unused one. These
#: numbers change when the pipeline syncs -- at most every six hours, and
#: sometimes not for months -- so counting them once and keeping them is
#: the shape of the problem, not a ten-minute guess at it.
CORPUS_CACHE_SECONDS = 7 * 24 * 3600

#: How long a computation may hold the right to answer before another
#: request stops waiting and asks for itself. Longer than the slowest story
#: map measured (34s alone, 207s under four copies of itself).
ANSWER_LOCK_SECONDS = 300


class StillComputing(Exception):
    """Another request holds the claim on this answer and it is not in yet.

    Raised only when a caller asked not to wait. The feed turns it into a
    202 so the page polls, instead of a thread sleeping for the answer."""

    def __init__(self, key, retry_after=3):
        super().__init__(f"computing {key}")
        self.key = key
        self.retry_after = retry_after


#: How long a request that will not wait in the thread is told to come
#: back in. Short: the answer lands whenever the one computing finishes.
RETRY_AFTER_SECONDS = 3


def answer_once(prefix, parts, compute, wait=True):
    """`compute()`, kept under the corpus version and asked once at a time.

    A story map of a month of Missouri stories takes about half a minute of
    queries. The builder asked for it four times at once -- preview, a
    redraw, the publish step's capture -- and each request ran the queries
    again, so four copies competed and each took two to three and a half
    minutes (2026-09-27). The answer depends only on the question and the
    corpus, so it is named by both (`_cache_key`, which carries
    `corpus_version()`) and kept: nothing can go stale, because a moved
    corpus is a different key.

    Only one request computes. The others wait for its answer rather than
    starting the same queries beside it. If the one computing dies, its
    claim expires and the next request computes.

    WAITING HELD A THREAD. A waiter slept in the request for up to five
    minutes, one of the eight gunicorn threads each, so four previews of a
    slow map held half the pool for everybody (2026-09-30). A request that
    passes `wait=False` raises `StillComputing` instead and the feed
    answers 202; the page asks again in a few seconds. Jobs and publishing
    still wait: nobody is holding a page open for them.
    """
    from django.core.cache import cache

    key = _cache_key(prefix, parts)
    hit = cache.get(key)
    if hit is not None:
        return hit
    claim = f"{key}.running"
    if not cache.add(claim, 1, ANSWER_LOCK_SECONDS):
        if not wait:
            raise StillComputing(key, RETRY_AFTER_SECONDS)
        deadline = time.monotonic() + ANSWER_LOCK_SECONDS
        while time.monotonic() < deadline:
            time.sleep(1)
            hit = cache.get(key)
            if hit is not None:
                return hit
            if cache.get(claim) is None:
                break
    try:
        answer = compute()
        cache.set(key, answer, CORPUS_CACHE_SECONDS)
        return answer
    finally:
        cache.delete(claim)


#: How often the *version* is re-derived. This is the only query that runs
#: on a schedule rather than on a change, so it is the one that has to be
#: cheap: a max over an unindexed column and a count of a small table.
#: Five minutes is the longest a sync can go unnoticed.
VERSION_CACHE_SECONDS = 300
#: How long one request may hold the rebuild. Seven queries, well under it.
VERSION_LOCK_SECONDS = 30
#: How long the last stamp is kept beside the current one, to serve while a
#: rebuild runs. Long, because it costs nothing to keep and is only read
#: during a rebuild.
PREVIOUS_VERSION_SECONDS = VERSION_CACHE_SECONDS * 12


def _publisher_fingerprint():
    """A stamp over the publisher fields the newsroom tree draws from.

    `sources` carries no general `updated_at`, so an edit leaves nothing
    to take a max over. A checksum of what is displayed is the next
    honest thing: it moves when a county, a name or the set of publishers
    moves, and not otherwise.

    Deliberately narrow. Fingerprinting every column would move the stamp
    on `bot_sensitivity_updated_at` and throw away every cached count in
    the console for a change no reader can see.

    Failure is not fatal: a version that cannot be derived should degrade
    to "recompute", never to a 500 on every cached page.

    EVERY FIELD THE BUILDER SHOWS, not the two the first incident needed.
    County and name were covered; the state, city, owner and operator were
    not. On 2026-09-26 sixteen Mizzou sources were given the state they
    lacked and the newsroom picker went on grouping them under "NA State"
    -- fifteen counties of it -- because nothing in the stamp moved, and
    with extraction paused nothing else would move it for the full seven
    days. The owner corrections of the day before were invisible to every
    owner-grouped visual the same way.

    AND THE TWO FIELDS A NEWSROOM'S KIND IS READ FROM (`NEWSROOM_TYPE`): the
    source's type and its frequency. On 2026-12-29 The Maryville Daily Forum
    was corrected from weekly to daily, and a refresh of the chart of CIN
    categories by newsroom type answered "same data": the stamp had not
    moved, so the counts taken before the correction were served, with the
    paper's 98 March stories still under "Print (less than daily)".
    """
    from django.db import connections

    try:
        with connections["crawler"].cursor() as cur:
            cur.execute("""
                SELECT md5(string_agg(
                    id || ':' || coalesce(county, '')
                       || ':' || coalesce(canonical_name, '')
                       || ':' || coalesce(city, '')
                       || ':' || coalesce(owner, '')
                       || ':' || coalesce(operator, '')
                       || ':' || coalesce(metadata::jsonb ->> 'state', '')
                       || ':' || coalesce(type, '')
                       || ':' || coalesce(metadata::jsonb ->> 'frequency', ''),
                    '|' ORDER BY id))
                FROM sources
                """)
            row = cur.fetchone()
        return (row[0] if row else None) or "none"
    except Exception:  # noqa: BLE001 - a stamp is not worth a 500
        LOG.warning("could not fingerprint publishers", exc_info=True)
        return f"unavailable:{time.time() // VERSION_CACHE_SECONDS}"


def corpus_version():
    """A stamp that changes when the corpus does, and not otherwise.

    Used in every cache key here, which is what lets the answers be kept
    for a week: an entry cannot go stale, because data that has moved
    lands under a different key. The alternative -- a short expiry -- pays
    for a recount every few minutes whether or not anything changed, and
    these recounts take tens of seconds.

    Three parts. The newest article covers a sync; the number of dataset
    memberships covers a newsroom joining or leaving a dataset, which
    changes the counts without adding an article; and the newest
    enrichment covers a story being re-read.

    The third was missing, and "the corpus" is not the articles table.
    Enrichment is where a story's scope, its CIN label and its geography
    come from, and a story map draws almost entirely from it. Re-enriching
    changes every one of those without creating an article or moving a
    membership -- so the stamp did not move, the keys did not move, and
    answers computed before the run were served for as long as they were
    kept.

    Seen on 2026-09-11: 174 articles re-enriched and a map rebuilt to
    shade 23 counties instead of 9, with the preview still drawing the
    old numbers. The docstring's promise -- "an entry cannot go stale,
    because data that has moved lands under a different key" -- was true
    only for data this stamp could see.
    """
    from django.core.cache import cache

    from explorer.models import (
        Article,
        ArticleEnrichment,
        ArticleGeoid,
        ArticlePlaceManual,
        DatasetSource,
    )

    hit = cache.get("corpus.version")
    if hit is not None:
        return hit
    # ONE REQUEST REBUILDS IT. Every cached answer is keyed on this stamp,
    # so when it expired every request in flight ran the seven queries at
    # once and all of them waited on the slowest; the rest now take the
    # last stamp, which is at most one rebuild behind, and a request with
    # nothing to take waits for the one rebuilding (2026-09-30).
    if not cache.add("corpus.version.lock", 1, VERSION_LOCK_SECONDS):
        previous = cache.get("corpus.version.previous")
        if previous is not None:
            return previous
        deadline = time.monotonic() + VERSION_LOCK_SECONDS
        while time.monotonic() < deadline:
            time.sleep(0.2)
            hit = cache.get("corpus.version")
            if hit is not None:
                return hit
            if cache.get("corpus.version.lock") is None:
                break
    try:
        return _stamp_now(
            Article, ArticleEnrichment, ArticleGeoid, ArticlePlaceManual, DatasetSource
        )
    finally:
        cache.delete("corpus.version.lock")


def _stamp_now(
    Article, ArticleEnrichment, ArticleGeoid, ArticlePlaceManual, DatasetSource
):
    """The eight queries, and the stamp they make. Handed its models by
    `corpus_version`, which is the function that says what the stamp sees."""
    import hashlib

    from django.core.cache import cache
    from django.db.models import Max

    # ONE aggregate over `articles`, not two. Both maxima come from the
    # same table, and asking separately costs a second scan for nothing.
    articles = Article.objects.aggregate(
        newest=Max("created_at"), extracted=Max("entities_extracted_at")
    )
    newest = articles["newest"]
    enriched = ArticleEnrichment.objects.aggregate(m=Max("enriched_at"))["m"]
    # A FOURTH PART: geography a person put in.
    #
    # It moves none of the other three. A reviewer placing a story
    # creates no article, moves no membership and does not re-enrich
    # anything, so without this the stamp does not change, the keys do
    # not move, and the map goes on drawing the numbers it had before
    # the queue was worked -- which is the same failure the third part
    # was added for, one source later.
    placed = ArticlePlaceManual.objects.aggregate(m=Max("added_at"))["m"]
    # A FIFTH PART: the publisher records themselves.
    #
    # Same failure, one source further out. A source's county was
    # corrected in the crawler -- "Nexstar Media Inc" to Jackson, and
    # "Callaway County" to Callaway -- and none of the four parts above
    # moved: no article was created, no membership changed, nothing was
    # re-enriched and nobody placed a story. So the keys held, and the
    # visual builder went on offering "Nexstar County" as a place to pick
    # newsrooms from, for what would have been the full seven days.
    #
    # `sources` has no `updated_at` to take a max over, so this is a
    # fingerprint of the fields the newsroom tree actually shows. 54ms
    # over 1,148 rows, re-derived every five minutes like the rest.
    # A SIXTH PART: entities re-extracted.
    #
    # Same failure as the third, fourth and fifth, one stage further in.
    # Re-extraction rewrites `article_entities` and rematch turns the new
    # spans into place matches, and neither creates an article, changes a
    # membership, re-enriches anything or places a story. On 2026-09-16 a
    # full re-extraction of the enriched corpus moved none of the five
    # parts above, so the keys would have held and the map would have gone
    # on drawing pre-re-extraction geography for the full seven days.
    extracted = articles["extracted"]
    # A SEVENTH PART: how much geography there IS.
    #
    # A max over a timestamp cannot see a DELETE. `enrich reground` removes
    # the geoids an article's own text does not support and gives nothing a
    # new timestamp -- not `enriched_at`, not `entities_extracted_at` -- so
    # a corpus that just had thousands of unsupported places removed is
    # indistinguishable from one that did not, to every part above. A count
    # moves when rows go away, which is the whole point.
    geoids = ArticleGeoid.objects.count()
    # AN EIGHTH PART: the names the codebook shows.
    #
    # Not the corpus, but it changes the answer. A CIN label is stored as
    # the model's class name and printed as the latest frozen codebook
    # names it ("Civic Life" reads "Community Life" under V2). On
    # 2026-12-27 that mapping reached the visuals, and every re-pinned CIN
    # chart still said "Civic Life": the answers had been counted before
    # the deploy, none of the seven parts moved, so the keys held. Freezing
    # a codebook that renames a category now moves the stamp.
    from review.classification import shown_cin_names

    names = sorted(shown_cin_names().items())
    stamp = (
        f"{newest.isoformat() if newest else 'empty'}"
        f":{DatasetSource.objects.count()}"
        f":{enriched.isoformat() if enriched else 'none'}"
        f":{placed.isoformat() if placed else 'none'}"
        f":{_publisher_fingerprint()}"
        f":{extracted.isoformat() if extracted else 'none'}"
        f":{geoids}"
        f":{hashlib.sha1(repr(names).encode()).hexdigest()[:12]}"
    )
    cache.set("corpus.version", stamp, VERSION_CACHE_SECONDS)
    cache.set("corpus.version.previous", stamp, PREVIOUS_VERSION_SECONDS)
    return stamp


def question_stamp(spec, scopes):
    """A name for the question a preview is asking.

    Everything the rows depend on goes in: the spec, the datasets the
    asker may read, and the version of the corpus underneath. Change any
    of them and the stamp changes; change nothing and it does not.

    This is what lets a preview stop re-asking between panels. Walking
    Chart -> Look -> Data -> Newsrooms asked the corpus the identical
    question four times, and the four ran at once inside one container
    until each was waiting on the other three. It is not a cache of an
    output: nothing is kept here, and what the browser holds under this
    name can only ever be the answer to the question being asked.
    """
    return _cache_key("question", spec, sorted(scopes or ()))


def _exploded_values(dim_key, spec, scopes, limit):
    """[(value, articles)] for a dimension whose column holds a list.

    The same explosion the pivot runs, counted per value and named the way
    the chart names it -- a facet must offer what a reader will see, or
    ticking one filters nothing.
    """
    import json as _json

    from datasets.geo import county_of

    counts = {}
    column = explodes(dim_key)
    keep = DIMENSIONS[dim_key].get("explode_where")
    joined = bool(DIMENSIONS[dim_key].get("explode_join"))
    counties = DIMENSIONS[dim_key].get("geo_level") == "counties"
    rows = _base_queryset(spec, scopes).exclude(**{f"{column}__isnull": True})
    if keep is not None:
        rows = rows.filter(keep)
    rows = rows.values_list("id", column)
    for article, raw in rows:
        if joined:
            places = [raw] if raw else []
        else:
            try:
                places = _json.loads(raw) if raw else []
            except (TypeError, ValueError):
                continue
        seen = set()
        for place in places or ():
            value = county_of(place) if counties else place
            if value is None:
                continue
            seen.add(county_label(value) if counties else str(value))
        for value in seen:
            counts.setdefault(value, set()).add(article)
    ranked = sorted(counts.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    return [(value, len(ids)) for value, ids in ranked[:limit]]


def internal_fields(spec):
    """The fields in `spec` that a published visual may not carry.

    Class D of the field audit: internal use only. Everything inside the
    console works on them -- build a report, look at it, take the CSV --
    and none of it may be published, because what they say is a fact about
    our pipeline that a reader meets as a fact about the journalism.

    Returns labels rather than keys: whoever is told they cannot publish
    needs the name they chose, not the column behind it.

    Narrowing counts. Filtering to the stories a gate excluded, and then
    publishing the chart, publishes the gate's opinion even though the
    reason never appears on an axis.

    Nothing is exempt, table included. A table is where these are offered
    -- it is how data is taken out, read as rows and taken as a CSV -- and
    taking data out is not publishing it. The export stays open; the
    publish button does not.
    """
    spec = spec or {}
    keys = set(spec.get("dimensions") or [])
    keys |= {value for value in (spec.get("roles") or {}).values() if value}
    keys |= set((spec.get("only") or {}).keys())

    out = []
    for key in sorted(keys):
        dimension = DIMENSIONS.get(key)
        if dimension and dimension.get("internal"):
            out.append(dimension["label"])
    for key in sorted({spec.get("measure") or ""} | keys):
        measure = MEASURES.get(key)
        if measure and measure.get("internal"):
            out.append(measure["label"])
    return out


def values_of(dim_key, spec, scopes, limit=200):
    """[(value, articles)] for a dimension, most common first.

    What the fields step offers once a variable is chosen. Counted rather
    than listed: a facet without counts is a wall of checkboxes, and the
    count is what tells somebody whether narrowing to a value leaves them
    anything to draw.

    Narrowed by the spec the author has already built, so the values on
    offer are the ones actually present in their slice -- offering a county
    with no articles in it invites a filter that empties the chart.
    """
    if dim_key not in DIMENSIONS:
        raise CorpusSpecError(f"Unknown dimension: {dim_key}")

    # NOT NARROWED BY ITS OWN FILTER. Every other filter in the spec says
    # which values are present in the author's slice; this dimension's own
    # says which of them were ticked, and applying it offered back only the
    # ticked ones. Keep one Source and the others were gone from the list,
    # with no way to choose a different one -- and the save, which compares
    # what is ticked against how many there are, then counted one of one
    # and read a new single choice as "every value", storing no filter.
    only = (spec or {}).get("only") or {}
    if dim_key in only:
        spec = {**spec, "only": {k: v for k, v in only.items() if k != dim_key}}

    # Counting these took the fields step to 65 seconds: one aggregate over
    # the whole article corpus per role a chart declares, three for a chord,
    # each joined through candidate_links to sources. The columns are
    # indexed; the cost is 164,000 rows grouped and counted, three times,
    # every time somebody arrives at the step.
    from django.core.cache import cache

    key = _cache_key(
        "corpus.values",
        dim_key,
        spec,
        sorted(scopes) if scopes is not ALL_SCOPES else "*",
        limit,
    )
    hit = cache.get(key)
    if hit is not None:
        return hit

    # A dimension holding several values per story has no expression to
    # group by -- the values are inside a text column. Counting them means
    # taking them apart, which is what the pivot already does; without this
    # the facet raised KeyError on "expr" and the panel showed nothing at
    # all for the one dimension whose values a reader most wants to narrow.
    if explodes(dim_key):
        out = _exploded_values(dim_key, spec, scopes, limit)
        cache.set(key, out, CORPUS_CACHE_SECONDS)
        return out

    alias = f"{DIM_PREFIX}{dim_key}"
    qs = _base_queryset(spec, scopes).annotate(**{alias: DIMENSIONS[dim_key]["expr"]})
    rows = (
        _present(qs, dim_key, alias)
        .values(alias)
        .annotate(n=Count("id"))
        .order_by("-n")[:limit]
    )
    out = [(str(r[alias]), r["n"]) for r in rows if str(r[alias] or "").strip()]
    cache.set(key, out, CORPUS_CACHE_SECONDS)
    return out
