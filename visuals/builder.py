"""The form-driven builder's server side (SCOPE.md §2.7 v2).

The builder produces a config dict the chart runtime reads; the server
whitelists its keys and validates the kind, and everything downstream —
snapshots, publishing, the pinned embed — is the v1 machinery unchanged.
"""

import csv
import io

CHART_KINDS = (
    "table",
    "roster",
    "bar",
    "line",
    "area",
    "scatter",
    "donut",
    "chord",
    "arc",
    "sankey",
    "ownersankey",
    "choropleth",
    "points",
    "locator",
    "storymap",
    "outletmap",
    "layermap",
    "civicarea",
    "coveragemap",
    "swipemap",
    "flowmap",
)

_STRING_KEYS = (
    "x",
    "y",
    "series",
    "size",
    "theme",
    "theme_mode",
    "taxonomy",
    "title",
    "from",
    "to",
    "value",
    # A flow map needs the county each end IS, not only what it is
    # called: two counties share a name in eight states, and an arc has
    # to land on a shape.
    "from_geo",
    "to_geo",
    # The entities the chart is ABOUT, comma-separated. A chord folds
    # everything past the eighth group into "Other", by order of
    # appearance -- which is arbitrary relative to the author's subject.
    # A study of Audrain, Boone and Osage lost Audrain to "Other" because
    # its largest flow sorted ninth.
    "highlight",
    # Where a flow map frames. See visuals.types._FOCUS.
    "frame_on",
    # How many flows one county may carry. See visuals.types._ARROWS.
    "max_arrows",
    "label",
    "sort",
    "stack",
    "axis_max",
    "xlabel",
    "ylabel",
    "subtitle",
    "source",
    "credit",
    "geo_level",
    "geo_join",
    "geo_value",
    "geo_palette",
    # The locator map: the column of area codes, and how to frame them.
    # It has no value column and no scale -- see types.ChartType("locator").
    "area",
    "locator_frame",
    "focus",
    "focus_name",
    "bands",
    # Whether a shade means this map's own rank or a fixed count. Read
    # alone a map should use its whole ramp; read beside another it must
    # not, or both top out at the same dark blue on different numbers.
    "band_scale",
    # The outlet map's own options (types.ChartType("outletmap")).
    "categories_drawn",
    "outline",
    "shade_by",
    "colour_by",
    "owner_groups",
    "colour_collected",
    "colour_not_collected",
    "colour_print",
    "colour_replica",
    "colour_social",
    "as_of",
    # The ownership chart's own options (types.ChartType("ownersankey")).
    "focus_owner",
    "first_year",
    "unit_noun",
    "focus_colour",
    # The civic interest area, coverage density and swipe maps
    # (types.ChartType("civicarea"), "coveragemap", "swipemap").
    "news_ties",
    "breadth",
    "swipe_left",
    "swipe_right",
    "civic_table",
    "civic_town",
    "civic_area",
    "civic_map",
    # A table's layout (types.ChartType("table")).
    "detail_columns",
    "filter_column",
    "hidden_columns",
    "list_limit",
    # What a row of a registry table is (visuals.outlet_counties).
    "registry_rows",
    "registry_since",
    "page_rows",
    # The grouped table reads long-form rows and nests them: one row per
    # subject, the items repeating under it, the group the items belong to,
    # and a number per item. The filters derive from these, so there is no
    # second configuration to fall out of step with the query.
    "subject",
    "item",
    "item_group",
    "item_value",
    "roster_draw",
    # Whether a story map draws each point where it was coded or counts
    # every point that belongs to a city under that city. A display
    # choice the SERVER has to honour, because the block-to-place
    # crosswalk is a table rather than something the renderer can derive.
    "roll_up",
    "lat",
    "lon",
    "place",
)
_BOOL_KEYS = (
    "horizontal",
    "shares",
    "stacked",
    "geo_fit",
    "locator_labels",
    "group_rows",
    "roster_no_search",
    "roster_no_total",
)
# "stack" is a string ("percent") rather than a flag.

MAX_ROWS = 20_000


class BuilderError(ValueError):
    """User-facing builder problem."""


def config_from_form(post, default_state=""):
    """Assemble and validate a chart config from form fields."""
    kind = post.get("kind", "")
    if kind not in CHART_KINDS:
        raise BuilderError(f"Unknown chart kind: {kind or '(none)'}")
    config = {"kind": kind}
    for key in _STRING_KEYS:
        value = post.get(key, "").strip()
        if value:
            config[key] = value
    for key in _BOOL_KEYS:
        if post.get(key) == "1":
            config[key] = True
    # The renderer frames on a FIPS code because that is what the boundary
    # file is keyed by. Nobody knows Boone County is 29019, so the
    # gazetteer resolves the name here rather than the author looking it
    # up. Codes pass through unchanged.
    if config.get("focus"):
        from visuals.geofocus import AUTO, FocusError, frame, resolve

        try:
            geoid, level = resolve(
                config["focus"], post.get("focus_level", ""), default_state
            )
            config["focus"] = geoid
            config["focus_level"] = level
            extent = post.get("extent", AUTO) or AUTO
            config["extent"] = extent
            counties = frame(
                geoid, level, extent, post.get("extent_custom", ""), default_state
            )
        except FocusError as exc:
            raise BuilderError(str(exc)) from exc
        # The counties to paint, resolved now. The renderer is handed a list
        # rather than a rule, so what a published map shows can be read off
        # its config instead of re-derived from a gazetteer that moves.
        if counties:
            config["frame"] = counties
        if custom := post.get("extent_custom", "").strip():
            config["extent_custom"] = custom
    return config


def parse_upload(uploaded_file):
    """Parse an uploaded CSV into typed rows for an inline snapshot.

    Columns whose every non-empty value parses as a number become
    numbers, so the runtime and BigQuery/GCS sources agree on types.
    """
    try:
        text = uploaded_file.read().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BuilderError("Not UTF-8. Save the file as UTF-8 CSV.") from exc
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise BuilderError("No header row found.")
    rows = list(reader)
    if not rows:
        raise BuilderError("No data rows found.")
    if len(rows) > MAX_ROWS:
        raise BuilderError(f"{len(rows)} rows; the limit is {MAX_ROWS}.")

    numeric = set(reader.fieldnames)
    for row in rows:
        for column in list(numeric):
            value = (row.get(column) or "").strip()
            if not value:
                continue
            # A leading zero is not arithmetic. "01001" is Autauga County,
            # Alabama, and as a number it is 1001 -- a county in Illinois
            # that does not exist. Any column carrying one stays text,
            # which is what an identifier is.
            if len(value) > 1 and value[0] == "0" and value[1] != ".":
                numeric.discard(column)
                continue
            try:
                float(value)
            except ValueError:
                numeric.discard(column)
    typed = []
    for row in rows:
        out = {}
        for column in reader.fieldnames:
            value = (row.get(column) or "").strip()
            if column in numeric and value:
                number = float(value)
                out[column] = int(number) if number.is_integer() else number
            else:
                out[column] = value or None
        typed.append(out)
    return typed


# Which of the runtime's three libraries each kind actually uses, so an
# embed downloads what it draws with and nothing else.
#
# Plot reads globalThis.d3 in its UMD factory rather than bundling it, so
# d3 is a dependency of Plot and not an alternative to it. The kinds that
# draw their own SVG -- donut, chord, arc, storymap -- use d3 alone and
# were paying for Plot regardless; a table draws in plain DOM and was
# paying for all of it.
#
# Anything not named here loads everything. A kind added without a line in
# this table should render slowly, not fail to render.
CHART_LIBS = {
    "table": (),
    "roster": (),
    "donut": ("d3",),
    "chord": ("d3",),
    "arc": ("d3",),
    # d3 ships the layout as its own module rather than in the bundle,
    # the same way it ships hexbin and the extra projections. It is 6KB
    # and only a sankey needs it.
    "sankey": ("d3", "sankey"),
    # Its own layout, in the renderer: columns are years and a band keeps
    # its row, which is not the layout d3-sankey computes.
    "ownersankey": ("d3",),
    "storymap": ("d3", "topojson"),
    # The story map's renderer, so the story map's libraries.
    "outletmap": ("d3", "topojson"),
    "layermap": ("d3", "topojson"),
    "bar": ("d3", "plot"),
    "line": ("d3", "plot"),
    "area": ("d3", "plot"),
    "scatter": ("d3", "plot"),
    "choropleth": ("d3", "plot", "topojson"),
    "points": ("d3", "plot", "topojson"),
    # Same three as a choropleth: boundaries from topojson, the marks from
    # Plot, and d3 only for the centroid a label sits on.
    "locator": ("d3", "plot", "topojson"),
    # Counties from topojson and its own arcs and arrowheads in d3. Plot
    # draws none of it, so a flow map does not pay for Plot.
    "flowmap": ("d3", "topojson"),
    # The server projects the figure, county borders included: d3 to draw
    # it, no boundary files.
    "civicarea": ("d3",),
    "coveragemap": ("d3",),
    "swipemap": ("d3",),
}

#: Every library, for a kind this table does not know about. In load
#: order: the sankey layout reads the d3 global and must follow it.
ALL_LIBS = ("d3", "plot", "topojson", "sankey")


def libs_for(kind):
    """The runtime libraries a kind needs, in load order."""
    wanted = set(CHART_LIBS.get(kind, ALL_LIBS))
    return tuple(lib for lib in ALL_LIBS if lib in wanted)
