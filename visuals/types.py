"""What each chart type needs, declared once.

The builder offered 25 chart-config controls on one page (ROADMAP item 20's
baseline; the step builder replaced that page). No type read more than
eleven of them and the median was three: a donut reads three, a story map
reads one, a table reads none. Every author saw all 25 and had to work out
which applied, which was most of why the page was unusable.

The fix is not fewer controls. It is that a control belongs to a chart type
rather than to the page, so the panel starts empty and grows as choices are
made. That means each type declares two things:

  roles    the data it needs -- what an author picks in the last step, as a
           checkbox list filtered to the dimensions whose type fits
  options  how it may be drawn -- shown only when the role each depends on
           has been filled

The shape follows RAWGraphs' chart interface, which solves the same problem:
`accepts` is its `validTypes`, `needs` its `required`, and `when` its
`requiredDimensions`.

This module is a description, not a renderer. `static/js/datadesk-chart.js`
still draws; `tests/test_chart_types.py` holds the two to each other, so a
control added to one and not the other is a failing test rather than a
setting that silently does nothing.
"""

from dataclasses import dataclass, field

#: What a dimension holds, for deciding which fields fit a role.
NUMBER, TEXT, DATE, GEO = "number", "text", "date", "geo"

# How accurately a quantity can be read off the page, from Cleveland and
# McGill's ranking of elementary perceptual tasks (1984) -- the experimental
# basis for the advice Cairo and every other teacher of this gives. Position
# on a common scale is read most accurately; shading and saturation least.
# Their headline result: readers judge a bar chart more accurately than a pie
# of the same numbers.
#
# It is a lower number for a better reading, so two types that can draw the
# same fields can be ordered by it. That is the difference between a picker
# that says what is possible and one that says what is better -- and the
# reason to keep the worse option available rather than hiding it: a donut
# is sometimes the right call, and being told the trade-off is not the same
# as being refused.
POSITION = 1  # bar, line, scatter -- a common axis
POSITION_APART = 2  # small multiples, non-aligned scales
LENGTH = 3  # a stacked segment, a chord ribbon
ANGLE = 5  # donut, pie
AREA = 6  # a sized dot
SHADING = 8  # a choropleth
NOT_QUANTITATIVE = 99  # a table states the number rather than drawing it


@dataclass(frozen=True)
class Role:
    """A slot in a chart that a data field fills."""

    id: str
    label: str
    accepts: tuple = (NUMBER, TEXT, DATE)
    needs: bool = True  # the chart cannot draw without it
    many: bool = False


@dataclass(frozen=True)
class Option:
    """A setting, and the role whose presence brings it into view."""

    id: str
    label: str
    kind: str = "choice"  # choice | toggle | text
    when: str = ""  # a role id, or "" for always
    note: str = ""
    #: (value, label) for a choice. Empty string is the default, so the
    #: first entry is what a visual does when nothing has been set. A
    #: choice without these has nothing to offer, which is one reason none
    #: of this reached the page.
    values: tuple = ()
    #: Offer the chart's own columns as the values -- a table's layout is
    #: chosen from what the table has, which only its data knows.
    from_columns: bool = False


#: What an outlet map's dot can be, in legend order (visuals.outlets).
OUTLET_CATEGORIES = ("collected", "not collected", "print", "replica", "social")

#: A colour option's values: the palette's own slots, so a chosen colour
#: follows the theme -- slot 3 is the third colour of whichever palette the
#: visual uses, light or dark -- rather than a hex that fits one of them.
OUTLET_COLOUR_SLOTS = (("", "Automatic"),) + tuple(
    (str(i), f"Colour {i}") for i in range(1, 7)
)


@dataclass(frozen=True)
class ChartType:
    """A chart type, and what it needs to be drawn.

    `pairs` names two roles that must draw from the same vocabulary. A
    chord compares a set with itself -- primary and alternate CIN are the
    same ten needs -- and the renderer folds both columns into one list of
    names. Pairing publishers against needs is a heatmap, not a chord, and
    the picker should say so rather than drawing a diagram whose two halves
    mean different things.
    """

    id: str
    label: str
    #: The question it answers, which is how the gallery groups. Superset's
    #: SIP-67: somebody arrives with a question, not with a column count.
    family: str
    blurb: str
    roles: tuple = ()
    options: tuple = ()
    #: Names people search for that are not the label.
    also: tuple = field(default_factory=tuple)
    #: Roles that must come from one vocabulary. See the note above.
    pairs: tuple = ()
    #: How its main quantity is read. See the ranking above.
    encoding: int = POSITION
    #: Other questions this answers. The Data Viz Catalogue organises by
    #: function rather than by one family, and a chart serves several: a
    #: stacked bar is a comparison and a part-to-whole at once. `family` is
    #: where the gallery files it; these are the other ways to find it.
    functions: tuple = ()
    #: The row counts it reads well at, from the Berkeley chart picker's
    #: small/large split and the volume advice in their library guide: too
    #: many lines is unreadable, a scatter overplots, similarly-sized pie
    #: wedges mean pick something else. None either side means no limit.
    rows_from: int = 1
    rows_to: int = 0  # 0 = no upper limit
    #: Whether the value axis must start at zero. A bar's length *is* the
    #: quantity, so a truncated axis misstates it -- most of what Cairo's
    #: How Charts Lie is about. A line shows change, and forcing zero can
    #: flatten the thing being shown.
    zero_baseline: bool = False


# The Financial Times' Visual Vocabulary, which is the standard grouping for
# this audience: nine categories by *what is being said*, not by the shape of
# the data. Journalists already read it, so the gallery should not invent a
# tenth vocabulary for them to learn. Deviation, Distribution and Magnitude
# have no type yet and are declared anyway -- the gaps are the argument for
# what to build next, and a family with nothing in it is a visible gap
# rather than a silent one.
DEVIATION = "Deviation"
CORRELATION = "Correlation"
RANKING = "Ranking"
DISTRIBUTION = "Distribution"
CHANGE_OVER_TIME = "Change over time"
MAGNITUDE = "Magnitude"
PART_TO_WHOLE = "Part-to-whole"
SPATIAL = "Spatial"
FLOW = "Flow"
TABLES = "Tables"

FAMILIES = (
    DEVIATION,
    CORRELATION,
    RANKING,
    DISTRIBUTION,
    CHANGE_OVER_TIME,
    MAGNITUDE,
    PART_TO_WHOLE,
    SPATIAL,
    FLOW,
    TABLES,
)

# Shared by everything the generic renderer draws.
_CATEGORY = Role("x", "Category", accepts=(TEXT, DATE))
_VALUE = Role("y", "Value", accepts=(NUMBER,))
# One role, four results. The label is the only place a reader learns
# which they are about to get, so each chart names it after what it does.
_STACK_BY = Role("series", "Stack by", accepts=(TEXT,), needs=False)
_LINE_PER = Role("series", "One line per", accepts=(TEXT,), needs=False)
_COLOUR_BY = Role("series", "Colour by", accepts=(TEXT,), needs=False)
_AXIS_LABELS = (
    Option("xlabel", "Label the horizontal axis", "text"),
    Option("ylabel", "Label the vertical axis", "text"),
)
#: The entities a chart is ABOUT, comma-separated. A chord folds
#: everything past the eighth group into "Other" by order of APPEARANCE,
#: which is arbitrary relative to the author's subject: a study of
#: Audrain, Boone and Osage lost Audrain because its largest flow sorted
#: ninth. Named here, the subject is kept and drawn in the accent hues
#: while everything else mutes.
_HIGHLIGHT = Option(
    "highlight",
    "Which of these is this chart about?",
    # Ticked from the values the chart draws. Typed, it was a spelling
    # test nobody could pass reliably -- "St. Louis" against "St Louis"
    # highlights nothing and reports nothing.
    "checks",
)

#: Where to frame a map that is not a choropleth. The `newsrooms` step
#: carries this control for corpus visuals and is corpus-only, so an
#: uploaded-data flow map had no way to reach it: the map fitted itself
#: to the counties in the file, which is a blob with no state around it.
#: Named `frame_on` rather than `focus`: `focus` is in UNDRAWN, because
#: the corpus path owns that control on the newsrooms step, and two
#: controls writing one key means the second clears the first.
_FOCUS = Option(
    "frame_on",
    "Frame the map on",
    # Chosen from the states the rows are actually in. Typed, it accepted
    # anything and reported nothing when it matched nothing.
    "choice",
    values=(("", "Fit the counties in the data"),),
)

#: How many flows one county may carry.
#:
#: The floor on an arc is a share of a county's own traffic, so it means
#: the same thing for a small county as a large one -- but it says
#: nothing about how many arcs end up in one place. A hub county can
#: clear it twenty times over, and past a certain count no amount of
#: routing saves the picture: the arcs have nowhere left to go, the
#: placement search runs out of legal arrangements and falls back, and
#: bases start landing in counties the flow has nothing to do with.
#: Measured on the mid-Missouri commuting table with no ceiling, 29 arcs
#: give 2 of those, 48 give 7 and 81 give 16.
#:
#: Six is the default because it costs almost nothing there: the
#: three-county map loses one pair and every one of its fifteen
#: overlapping points, for 0.2% of the commuters shown. A denser map
#: wants fewer. No limit stays on the list rather than being refused --
#: a map with room for everything should be allowed to show everything,
#: and being told the trade-off is not the same as being stopped.
_ARROWS = Option(
    "max_arrows",
    "Most flows at any one place",
    "choice",
    values=(
        ("", "Six"),
        ("3", "Three"),
        ("4", "Four"),
        ("5", "Five"),
        ("8", "Eight"),
        ("10", "Ten"),
        ("99", "No limit"),
    ),
    note="The largest are kept. Crowding is what makes a flow map unreadable.",
)

_SORT = Option(
    "sort",
    "Order by",
    "choice",
    values=(("y", "The value, largest first"), ("", "The category's own order")),
)
# Colour by a fixed taxonomy rather than by first appearance -- only
# meaningful once something is split into series.
_TAXONOMY = Option(
    "taxonomy",
    "Category colours",
    "choice",
    when="series",
    values=(("", "By first appearance"), ("cin", "The CIN categories")),
    note="A fixed taxonomy keeps a category the same colour across charts.",
)


CHART_TYPES = (
    ChartType(
        "bar",
        "Bar chart",
        RANKING,
        "Compare a value across categories.",
        roles=(_CATEGORY, _VALUE, _STACK_BY),
        options=(
            _SORT,
            _TAXONOMY,
            Option("horizontal", "Lay the bars sideways", "toggle"),
            Option(
                "shares",
                "Show each bar as its share of the total",
                "toggle",
                note=(
                    "For a chart with no series: the bars add up to 100%. "
                    "A stack has its own setting, below."
                ),
            ),
            Option(
                "axis_max",
                "End the value axis at",
                "text",
                note=(
                    "A number, as the axis reads: 40 for 40%. Charts meant to "
                    "be compared need the same axis."
                ),
            ),
            Option(
                "stacked",
                "Stack the series",
                "toggle",
                when="series",
                note="Off puts them side by side.",
            ),
            Option(
                "stack",
                "Stack as",
                "choice",
                when="series",
                values=(("", "Counts"), ("percent", "Shares of each column")),
                note="Shares make every column the same height: a composition.",
            ),
            *_AXIS_LABELS,
        ),
        also=("column", "ranking"),
        encoding=POSITION,
        functions=("Comparisons", "Ranking"),
        rows_to=30,
        zero_baseline=True,
    ),
    ChartType(
        "line",
        "Line chart",
        CHANGE_OVER_TIME,
        "Follow a value over time.",
        roles=(Role("x", "Time", accepts=(DATE, TEXT)), _VALUE, _LINE_PER),
        options=(_SORT, _TAXONOMY, *_AXIS_LABELS),
        also=("trend", "time series"),
        encoding=POSITION,
        functions=("Data over time", "Patterns"),
        rows_from=3,
        zero_baseline=False,
    ),
    ChartType(
        "area",
        "Area chart",
        CHANGE_OVER_TIME,
        "Follow a value over time, filled to the baseline.",
        roles=(Role("x", "Time", accepts=(DATE, TEXT)), _VALUE, _STACK_BY),
        options=(_SORT, _TAXONOMY, *_AXIS_LABELS),
        encoding=POSITION,
        functions=("Data over time", "Part-to-a-whole"),
        rows_from=3,
        zero_baseline=True,
    ),
    ChartType(
        "scatter",
        "Scatter plot",
        CORRELATION,
        "Two measures against each other, one dot per row.",
        roles=(
            Role("x", "Horizontal", accepts=(NUMBER,)),
            Role("y", "Vertical", accepts=(NUMBER,)),
            _COLOUR_BY,
            Role("size", "Dot size", accepts=(NUMBER,), needs=False),
        ),
        options=(_SORT, _TAXONOMY, *_AXIS_LABELS),
        encoding=POSITION,
        functions=("Relationships", "Distribution"),
        rows_from=8,
        rows_to=5000,
    ),
    ChartType(
        "donut",
        "Donut chart",
        PART_TO_WHOLE,
        "Shares of a single total.",
        roles=(_CATEGORY, _VALUE),
        options=(Option("ylabel", "Label the value", "text"),),
        also=("pie",),
        encoding=ANGLE,
        functions=("Proportions", "Part-to-a-whole"),
        rows_to=6,
        zero_baseline=True,
    ),
    ChartType(
        "chord",
        "Chord diagram",
        FLOW,
        "How much moves between every pair.",
        roles=(
            Role("from", "From", accepts=(TEXT,)),
            Role("to", "To", accepts=(TEXT,)),
            Role("value", "Amount", accepts=(NUMBER,)),
        ),
        options=(_HIGHLIGHT,),
        pairs=("from", "to"),
        also=("network", "relationship"),
        encoding=LENGTH,
        functions=("Relationships", "Movement or flow"),
        rows_to=400,
    ),
    ChartType(
        "flowmap",
        "Flow map",
        FLOW,
        "How much moves between places, drawn where the places are.",
        roles=(
            Role("from", "From", accepts=(TEXT,)),
            Role("to", "To", accepts=(TEXT,)),
            Role("value", "Amount", accepts=(NUMBER,)),
            # Names cannot land an arc on a shape: eight states have a
            # Boone County, and a flow map has to know which one.
            #
            # `needs=False` because the columns can be named `from_fips`
            # and `to_fips` and be found without being pointed at -- which
            # is what the commuting export writes. A required role the
            # form marks optional is a walk nobody can complete.
            Role("from_geo", "From county (FIPS)", accepts=(TEXT,), needs=False),
            Role("to_geo", "To county (FIPS)", accepts=(TEXT,), needs=False),
        ),
        options=(_HIGHLIGHT, _FOCUS, _ARROWS),
        pairs=("from", "to"),
        also=("commuting", "migration", "trade"),
        encoding=LENGTH,
        functions=("Movement or flow", "Geography"),
        rows_to=400,
    ),
    ChartType(
        "sankey",
        "Sankey diagram",
        FLOW,
        "How much flows from each of one thing to each of another.",
        # No `pairs`. A chord folds a vocabulary against itself -- primary
        # need against alternate need, the same ten either side -- and a
        # sankey is the other case: two vocabularies, owners on the left
        # and the newsrooms they own on the right. Constraining them to
        # match is what made "who owns what" unaskable with the flow
        # types already here.
        roles=(
            Role("from", "From", accepts=(TEXT, GEO)),
            Role("to", "To", accepts=(TEXT, GEO)),
            Role("value", "Amount", accepts=(NUMBER,)),
        ),
        also=("flow diagram", "alluvial"),
        encoding=LENGTH,
        functions=("Relationships", "Movement or flow", "Part-to-whole"),
        rows_to=400,
    ),
    ChartType(
        "ownersankey",
        "Ownership over the years",
        FLOW,
        "Who held each newsroom, year by year: a band per owner as thick as "
        "the newsrooms it held, and one owner in colour.",
        # No roles: it draws the outlet registry and its dated events whole
        # (visuals.ownership, docs/OWNERSHIP_OVER_YEARS.md). What an author
        # says about it is which owner it is about and where it starts.
        roles=(),
        options=(
            Option(
                "focus_owner",
                "Owner the chart is about",
                "text",
                note=(
                    "As the registry names it: CherryRoad Media. Its band is "
                    "the one in colour; every owner it bought from is grey."
                ),
            ),
            Option(
                "first_year",
                "First year",
                "text",
                note=(
                    "The first labelled column, such as 2019. Empty starts "
                    "the year before the owner's first dated purchase. The "
                    "last column is this year."
                ),
            ),
            Option(
                "unit_noun",
                "Each one is a",
                "text",
                note='The word the labels count in. Empty is "newsroom".',
            ),
            Option(
                "focus_colour",
                "Colour: the owner",
                "colour",
                values=OUTLET_COLOUR_SLOTS,
            ),
        ),
        also=("dated sankey", "alluvial", "ownership timeline"),
        encoding=LENGTH,
        functions=("Movement or flow", "Change over time"),
    ),
    ChartType(
        "arc",
        "Arc diagram",
        FLOW,
        "Connections along a single line.",
        roles=(
            Role("from", "From", accepts=(TEXT,)),
            Role("to", "To", accepts=(TEXT,)),
            Role("value", "Amount", accepts=(NUMBER,), needs=False),
        ),
        pairs=("from", "to"),
        encoding=LENGTH,
        functions=("Relationships", "Movement or flow"),
        rows_to=400,
    ),
    ChartType(
        "choropleth",
        "Shaded map",
        SPATIAL,
        "Areas shaded by a value.",
        roles=(
            Role("geo_join", "Area code", accepts=(GEO, TEXT)),
            Role("geo_value", "Value", accepts=(NUMBER,)),
        ),
        options=(
            Option("geo_level", "Geography", "choice"),
            Option(
                "geo_palette",
                "Palette",
                "choice",
                when="geo_value",
                values=(
                    ("", "One hue, light to dark"),
                    ("diverging", "Two hues from a midpoint"),
                ),
            ),
            Option("geo_fit", "Zoom to the data", "toggle"),
        ),
        also=("heat map", "shaded", "county map"),
        encoding=SHADING,
        functions=("Location", "Comparisons"),
    ),
    ChartType(
        "points",
        "Dot map",
        SPATIAL,
        "A dot per place, sized by a count.",
        # A place, not a pair of numbers. Latitude and longitude as two
        # separate measures could never be filled from the corpus: a
        # pivot emits one measure per query, so the second slot always
        # named a column the rows did not have and a dot map could not be
        # built at all.
        #
        # Every county and place GEOID has a centroid in the Census
        # gazetteer, so a row grouped by a place carries its own
        # coordinates -- see `corpus.LAT_LABEL`. Choosing where the dots
        # are is choosing which places they are.
        roles=(
            Role("place", "Places", accepts=(GEO,)),
            Role("size", "Dot size", accepts=(NUMBER,), needs=False),
            Role("label", "Label", accepts=(TEXT,), needs=False),
        ),
        options=(
            Option("geo_level", "Geography", "choice"),
            Option("geo_fit", "Zoom to the data", "toggle"),
        ),
        also=("bubble map", "point map"),
        encoding=AREA,
        functions=("Location", "Distribution"),
        rows_to=5000,
    ),
    ChartType(
        "storymap",
        "Story map",
        SPATIAL,
        "Where stories are set, and which counties they cover.",
        roles=(),  # the pivot's story_map shape supplies both layers whole
        options=(
            Option("focus", "Centre on", "text"),
            Option("focus_level", "Which is a", "choice"),
            Option("extent", "Show", "choice"),
            Option("extent_custom", "Also show", "text", when="extent"),
            # WHAT A DOT MEANS, when the corpus codes stories at four
            # different precisions. Left alone, every point is drawn where
            # it was coded: a story placed to a block sits at the block,
            # one placed to a city at the city. That is the truest reading
            # and the noisiest -- one town can carry several dots.
            #
            # Rolled up, every point that belongs to a city is counted
            # under that city, which is the reading a map OF CITIES wants.
            # A story coded only to a county or a state belongs to no city
            # and is left where it is rather than invented into one.
            Option(
                "roll_up",
                "Place precision",
                "choice",
                note=(
                    "Stories are coded to a city, a block or a county. "
                    "Rolled up, block-coded stories are counted under the "
                    "city they sit in; county-coded ones have no city and "
                    "stay where they are."
                ),
                values=(
                    ("", "Show every point where it was coded"),
                    ("city", "Roll up to city"),
                ),
            ),
            Option(
                "bands",
                "Shading steps",
                "choice",
                note=(
                    "Equal-count bands: each holds about the same number "
                    "of counties. Ten separates a heavy tail that four "
                    "flattens into one colour."
                ),
                # IT HAD NONE, which is why it did nothing. A choice with
                # no values renders an empty control, so the option was
                # declared, documented as unreachable, and left that way.
                values=(
                    ("", "10 — deciles"),
                    ("5", "5"),
                    ("6", "6"),
                    ("7", "7"),
                    ("8", "8"),
                    ("12", "12 — the most the ramp can carry"),
                    ("fixed", "Fixed: 1–2 / 3–5 / 6–9 / 10+"),
                ),
            ),
            # WHAT A SHADE MEANS, which is a different question from how
            # many shades there are.
            Option(
                "band_scale",
                "Compare shading with other maps",
                "choice",
                note=(
                    "On its own, a map should use the whole ramp: six "
                    "small counties are not six shades of pale. Beside "
                    "another map, that misleads — both top out at the "
                    "same dark blue whether the county holds fifteen "
                    "stories or two hundred. Absolute shading fixes a "
                    "shade to a count so two maps can be read together."
                ),
                values=(
                    ("", "Relative — this map's own range"),
                    ("absolute", "Absolute — the same shade means the same count"),
                ),
            ),
        ),
        also=("coverage map",),
        encoding=SHADING,
        functions=("Location", "Distribution"),
    ),
    ChartType(
        "outletmap",
        "Outlet map",
        SPATIAL,
        "Every news outlet in the registry: a dot for each, coloured by "
        "whether we collect from it, each county shaded by how many.",
        # Drawn by the story map's renderer and styled by the same rules;
        # what differs is what a dot is (an outlet, not a story) and what
        # an author needs to say about it -- which kinds to draw, in which
        # colours, and what the shading counts. docs/OUTLET_MAP.md.
        roles=(),
        options=(
            Option(
                "categories_drawn",
                "Draw",
                "checks",
                note="Every kind is drawn unless some are ticked.",
                values=tuple((c, c) for c in OUTLET_CATEGORIES),
            ),
            *(
                Option(
                    f"colour_{c.replace(' ', '_')}",
                    f"Colour: {c}",
                    "colour",
                    values=OUTLET_COLOUR_SLOTS,
                )
                for c in OUTLET_CATEGORIES
            ),
            Option(
                "outline",
                "Outlines",
                "choice",
                note=(
                    "Hue alone does not separate collected from not at dot "
                    "size; an ink ring on everything we do not collect does, "
                    "and holds for a reader who cannot tell the hues apart."
                ),
                values=(
                    ("", "Ring everything we do not collect in ink"),
                    ("thin", "A thin dark ring around every dot"),
                    ("none", "No rings"),
                ),
            ),
            Option(
                "colour_by",
                "Colour dots by",
                "choice",
                note=(
                    "By owner: the owners of the most outlets each take a "
                    "colour and a line in the key with their count; every "
                    "other outlet is a small grey dot."
                ),
                values=(
                    ("", "What each outlet is (collected, print, replica…)"),
                    ("owner", "Who owns it — the largest owners"),
                ),
            ),
            Option(
                "owner_groups",
                "Owners coloured",
                "choice",
                note="Read only when dots are coloured by owner.",
                values=(("", "5"), ("3", "3"), ("4", "4"), ("6", "6")),
            ),
            Option(
                "shade_by",
                "Shade counties by",
                "choice",
                values=(
                    ("", "How many of the drawn outlets are located there"),
                    ("collected", "How many we collect from"),
                    ("none", "No shading"),
                ),
            ),
            Option(
                "bands",
                "Shading steps",
                "choice",
                values=(
                    ("", "10 — deciles"),
                    ("5", "5"),
                    ("fixed", "Fixed: 1–2 / 3–5 / 6–9 / 10+"),
                ),
            ),
            Option(
                "as_of",
                "As of",
                "text",
                note=(
                    "A month, 2026-03, or a day. The outlets operating then, "
                    "from the dates recorded as outlet events, and collected "
                    "or not by that month's articles. Empty: the registry now."
                ),
            ),
        ),
        also=("newsroom map", "registry map", "news desert map"),
        encoding=SHADING,
        functions=("Location", "Distribution"),
    ),
    ChartType(
        "layermap",
        "Layered map",
        SPATIAL,
        "Coverage and newsrooms as the base, with Census measures the reader "
        "can switch between laid over the same counties or tracts.",
        # The story map's renderer under a switch (docs/LAYERED_MAP.md).
        # Which layers, at which geography, is the Layers step's; what is
        # here is how the shading and the dots read.
        roles=(),
        options=(
            Option(
                "bands",
                "Shading steps",
                "choice",
                values=(
                    ("", "10 — deciles"),
                    ("5", "5"),
                    ("fixed", "Fixed: 1–2 / 3–5 / 6–9 / 10+"),
                ),
            ),
            Option(
                "outline",
                "Outlines",
                "choice",
                values=(
                    ("", "Ring everything we do not collect in ink"),
                    ("thin", "A thin dark ring around every dot"),
                    ("none", "No rings"),
                ),
            ),
            Option(
                "as_of",
                "As of",
                "text",
                note="A month, 2026-03, or a day: the newsrooms operating then.",
            ),
        ),
        also=("census map", "demographic map", "coverage and population"),
        encoding=SHADING,
        functions=("Location", "Distribution"),
    ),
    # CIVIC INTEREST AREAS (docs/CIVIC_INTEREST_MAPS.md). A town's civic
    # interest area -- the places its residents share through their travel,
    # strengthened by news ties -- and the coverage density inside it, as 3 km
    # hexagons. The travel model lives with the Advan data and hands over a
    # table, uploaded as its own visual; the area map is drawn from that
    # table, and the coverage map counts the corpus over the area's
    # hexagons on the area's own frame -- which is why the two line up
    # exactly under a swipe (visuals/civic.py).
    ChartType(
        "civicarea",
        "Civic interest area",
        SPATIAL,
        "The places a town's residents share through their travel, "
        "strengthened by news ties, as 3 km hexagons; home = 100.",
        roles=(),
        options=(
            Option(
                "civic_table",
                "Table",
                "text",
                note="The slug of the uploaded civic interest area table.",
            ),
            Option("civic_town", "Town", "text", note="As the table names it."),
            Option(
                "civic_area",
                "Area",
                "choice",
                values=(("", "I"), ("2", "II"), ("3", "III")),
            ),
            Option(
                "news_ties",
                "News ties",
                "choice",
                values=(
                    ("", "Mark where news ties add 10% or more"),
                    ("hide", "Travel shading only"),
                ),
            ),
        ),
        also=("activity space", "local market", "travel area"),
        encoding=SHADING,
        functions=("Location", "Distribution"),
    ),
    ChartType(
        "coveragemap",
        "Coverage density",
        SPATIAL,
        "The local news reaching each part of a civic interest area: colour "
        "for stories a month, hexagon size for how many kinds of civic "
        "information they cover.",
        roles=(),
        options=(
            Option(
                "civic_map",
                "Area map",
                "text",
                note=(
                    "The slug of the civic interest area map whose hexagons "
                    "and frame this counts coverage over."
                ),
            ),
            Option(
                "breadth",
                "Breadth",
                "choice",
                values=(
                    ("", "Size hexagons by breadth (8+ of 10 kinds = full size)"),
                    ("hide", "Stories a month only"),
                ),
            ),
        ),
        also=("news coverage map", "news desert map", "coverage gaps"),
        encoding=SHADING,
        functions=("Location", "Distribution"),
    ),
    ChartType(
        "swipemap",
        "Swipe compare",
        SPATIAL,
        "Two maps of one place on one frame, with a divider the reader "
        "drags across them.",
        # It draws two other visuals, frozen at the versions captured when
        # this one is refreshed: the left over the right, cut at the divider.
        roles=(),
        options=(
            Option(
                "swipe_left",
                "Left map",
                "text",
                note="The slug of a civic interest area or coverage density map.",
            ),
            Option(
                "swipe_right",
                "Right map",
                "text",
                note=(
                    "The slug of the other map. Both must be the same area, "
                    "on the same frame."
                ),
            ),
        ),
        also=("before and after", "compare maps", "slider map"),
        encoding=SHADING,
        functions=("Location",),
    ),
    ChartType(
        "locator",
        "Locator map",
        SPATIAL,
        "A basemap with chosen areas highlighted.",
        # NO VALUE, AND THAT IS THE POINT.
        #
        # Every other map here shades by a number, and the question this
        # one answers has no number in it: which counties are in this
        # market, which states a project covers, where these towns are.
        # Asked of a choropleth that question has to be faked -- a column
        # of 1s, a legend reading 0.143 to 1.0 -- and the reader is shown a
        # scale that means nothing.
        #
        # So: one column of area codes, and they are either in the list or
        # they are not.
        #
        # A SECOND COLUMN MAY NAME THE GROUP an area belongs to -- the market
        # a county is in, the project a state is part of. It is not a value:
        # nothing is shaded by amount. Each group takes one categorical
        # colour, so two neighbouring markets do not read as one.
        roles=(Role("area", "Areas to highlight", accepts=(GEO, TEXT)), _COLOUR_BY),
        options=(
            Option(
                "locator_frame",
                "Frame on",
                "choice",
                values=(
                    ("", "The states the areas are in"),
                    ("areas", "Just the highlighted areas"),
                    ("nation", "The whole country"),
                ),
            ),
            Option("locator_labels", "Name the highlighted areas", "toggle"),
        ),
        # THE LEVEL IS NOT A SETTING. A GEOID says what it is by how long
        # it is -- 2 a state, 5 a county, 7 a place, 11 a tract -- and
        # `GEO_LEVELS` already records those lengths for the loader. Making
        # it a choice as the choropleth does adds a control that is right
        # by luck: its default is `states`, so a county map drawn from
        # 5-digit codes joins nothing and renders blank, with no error and
        # nothing on the page to suggest the cause.
        also=("basemap", "reference map", "highlight map", "inset"),
        encoding=SHADING,
        functions=("Location",),
        rows_to=3200,
    ),
    ChartType(
        "table",
        "Table",
        TABLES,
        "The rows themselves.",
        options=(
            # THE DATE OF RECORD, for a table of the outlet registry only: an
            # upload's date is its file's. Shown through a pseudo-role that
            # panels._chart_options adds for a registry visual.
            Option(
                "as_of",
                "As of",
                "text",
                when="registry",
                note=(
                    "A month or a day, 2026-03 or 2026-03-01: the newsrooms "
                    "operating that month, from the dates recorded as outlet "
                    "events, and collected or not by that month's articles. "
                    "Empty: the registry now."
                ),
            ),
            # WHAT A ROW IS, for a table of the outlet registry only. A county
            # by default, as the county table has always been drawn.
            Option(
                "registry_rows",
                "Rows",
                when="registry",
                values=(("", "One per county"), ("newsrooms", "One per newsroom")),
                note=(
                    "One per newsroom: publisher, owner, URL, address, county "
                    "and medium, the medium read from the crawler's source "
                    "record."
                ),
            ),
            # AND SINCE, for a registry table with a date of record: those
            # active that month plus every newsroom on the registry now.
            Option(
                "registry_since",
                "And every newsroom since",
                "toggle",
                when="registry",
                note=(
                    "With As of: the newsrooms active that month, and every "
                    "newsroom active since -- launched after it -- each once."
                ),
            ),
            # OFF BY DEFAULT. A table saved before this existed is flat, and
            # one of them has twelve rows; nesting it on deploy would have
            # redrawn somebody's published table under them. Unticked writes
            # nothing, so the default has to be the flat one.
            Option(
                "group_rows",
                "Group rows",
                "toggle",
                note=(
                    "Each row nests inside the one above it: Owner, then "
                    "Newsroom, lists every newsroom under its owner and names "
                    "the owner once. Sorting keeps a group together."
                ),
            ),
            # A RECORD ON TWO LINES. A list of stories is a date, a headline
            # and who it names -- read across -- and a paragraph, read down.
            # As one more column the paragraph was squeezed to three words a
            # line or pushed the others off the page. A detail column is
            # drawn under its row, across every column above it.
            Option(
                "detail_columns",
                "Detail line",
                "checks",
                from_columns=True,
                note=(
                    "Drawn under each row, spanning the columns above it, "
                    "and searched by the filter. Not a heading."
                ),
            ),
            Option(
                "filter_column",
                "Filter chips",
                "choice",
                from_columns=True,
                note="A column shown as chips above the table instead of in it.",
            ),
            Option(
                "hidden_columns",
                "Hide",
                "checks",
                from_columns=True,
                note="Kept in the data and the CSV download; not shown.",
            ),
            Option(
                "list_limit",
                "Lists: show the first",
                "choice",
                note=(
                    "For a column of names separated by semicolons. The rest "
                    "sit behind '+N more'; the filter always searches them all."
                ),
                values=(("", "All of them"), ("3", "3"), ("5", "5"), ("10", "10")),
            ),
            # THE PAGE IS 100 ROWS UNLESS SAID OTHERWISE. A table embedded in
            # a report is one figure among paragraphs; a hundred rows of it
            # is several screens to scroll past before the next sentence.
            # Unset writes nothing, so every table saved before this draws
            # as it did.
            Option(
                "page_rows",
                "Rows per page",
                "choice",
                note="The rest are a page away, and the filter searches them all.",
                values=(("", "100"), ("10", "10"), ("25", "25"), ("50", "50")),
            ),
        ),
        encoding=NOT_QUANTITATIVE,
        functions=("Reference tool",),
    ),
    # A REPORT IS NOT A LIST OF ROWS. The byline report is one row per byline
    # and several publications under it, and the publications belong to owners
    # -- six Rust Communications titles are one owner, not six. Flattened into
    # a plain table that is six rows repeating the byline, or one row with two
    # chip clouds that never say which owner ran which title.
    #
    # So the query returns LONG FORM -- one row per subject, item, group and
    # value -- and the type nests it. The filters read the same roles: the
    # dropdown is the distinct groups, the number filter is the value, the
    # count band is items per subject. Nothing here needs a second
    # configuration to keep in step with the SQL.
    ChartType(
        "roster",
        "Grouped table",
        TABLES,
        "Rows that repeat under a subject, grouped by who owns them.",
        roles=(
            Role("subject", "One row per", accepts=(TEXT,)),
            Role("item", "Repeating under it", accepts=(TEXT,)),
            Role("item_group", "Which the items group under", accepts=(TEXT,)),
            Role("item_value", "A number per item", accepts=(NUMBER,)),
        ),
        options=(
            Option(
                "roster_no_total",
                "Do not total the numbers",
                "toggle",
                note=(
                    "Tick it for a count of distinct things. Articles add "
                    "up; unique bylines do not -- a reporter filing for two "
                    "papers is one at each and one person overall, so a "
                    "total across an owner's papers counts them twice."
                ),
            ),
            Option(
                "roster_no_search",
                "Hide the search box",
                "toggle",
                note=(
                    "Searches the subject, the items and the groups at once. "
                    "A reader looking for a reporter and a reader looking for "
                    "a newsroom both start by typing."
                ),
            ),
            Option(
                "roster_draw",
                "Rows to draw",
                "choice",
                values=(
                    ("", "400 — the rest stay in the filter and the export"),
                    ("100", "100"),
                    ("1000", "1000"),
                    ("0", "Every matching row"),
                ),
                note=(
                    "A cap on what is DRAWN, not on what is filtered or "
                    "exported. Two thousand rows of chips is a slow first "
                    "paint and nobody reads past a few hundred."
                ),
            ),
        ),
        also=("report", "grouped table", "roster"),
        encoding=NOT_QUANTITATIVE,
        functions=("Reference tool",),
    ),
)

BY_ID = {c.id: c for c in CHART_TYPES}


def fits(role, dimension_type):
    """Whether a dimension may fill a role -- the checkbox-list filter."""
    return dimension_type in role.accepts


#: Options the renderer does not read. Declared here, drawn by nothing, and
#: so not offered: a control that changes no pixel is worse than a missing
#: one, because somebody sets it and believes they have.
#:
#: They stay declared rather than deleted -- each is a real thing a chart
#: could do, and the work is in the renderer, not here.
UNDRAWN = frozenset(
    {"horizontal", "geo_level", "extent", "extent_custom", "focus", "focus_level"}
)


def options_for(chart_id, filled):
    """The options to show, given the roles filled so far.

    This is what keeps the panel empty at the start: an option whose role
    is unfilled is not a disabled control, it is not on screen.
    """
    chart = BY_ID[chart_id]
    have = set(filled or ())
    return tuple(
        o
        for o in chart.options
        if o.id not in UNDRAWN and (not o.when or o.when in have)
    )


def can_draw(chart_id, filled):
    """Whether the preview has enough to render anything yet."""
    chart = BY_ID[chart_id]
    have = set(filled or ())
    return all(r.id in have for r in chart.roles if r.needs)


# --- why a type is unavailable -----------------------------------------------
#
# Tableau's Show Me greys out the views that cannot be built from the fields
# currently chosen, and hovering one says what it would need -- "1 or more
# dimensions and 1 or more measures". Greying alone is a dead end; greying
# plus the requirement is a next step.
#
# We can say more than Tableau can, because the corpus declares what its
# dimensions mean. Tableau knows a field is a string; we know it is a county.

#: How each accepted type reads in a sentence.
_PLAIN = {
    NUMBER: "a number",
    TEXT: "a category",
    DATE: "a date",
    GEO: "a geography",
}


def _phrase(role):
    """ "a category" / "a number or a date", for one role."""
    parts = [_PLAIN.get(a, a) for a in role.accepts]
    if len(parts) == 1:
        return parts[0]
    return " or ".join([", ".join(parts[:-1]), parts[-1]])


def requirement_of(chart_id):
    """What a type needs, in a sentence. Shown on a greyed entry."""
    chart = BY_ID[chart_id]
    required = [r for r in chart.roles if r.needs]
    if not required:
        return "Needs nothing in particular."
    wants = ", ".join(f"{_phrase(r)} for {r.label.lower()}" for r in required)
    sentence = f"Needs {wants}."
    if chart.pairs:
        first, second = chart.pairs
        sentence += (
            f" {first.title()} and {second} must come from the same set of "
            "values — it compares a vocabulary with itself."
        )
    return sentence


def unavailable(chart_id, available):
    """Why this type cannot be built from `available`, or "" if it can.

    `available` is a mapping of field name to its type, which is what the
    pivot's output offers. The returned sentence is the hover text on a
    greyed gallery entry: what is missing, not merely that something is.

    Nothing is greyed when there is no data. A visual that has not run its
    query yet has no fields, and every type would fail -- a picker telling
    somebody to choose and then refusing all eleven is worse than one that
    checks nothing. The fields a type needs are what the later steps ask
    for; that is the answer, not a wall of refusals.
    """
    chart = BY_ID[chart_id]
    if not available:
        return ""
    kinds = list((available or {}).values())
    for role in chart.roles:
        if not role.needs:
            continue
        if not any(k in role.accepts for k in kinds):
            return (
                f"No field here is {_phrase(role)}, which {role.label.lower()} needs."
            )
    # A role cannot be filled twice, so two roles wanting the same single
    # field is a shortage rather than a match.
    for accepts in {r.accepts for r in chart.roles if r.needs}:
        wanted = sum(1 for r in chart.roles if r.needs and r.accepts == accepts)
        have = sum(1 for k in kinds if k in accepts)
        if have < wanted:
            plain = _PLAIN.get(accepts[0], accepts[0])
            verb = "is" if have == 1 else "are"
            return f"Needs {wanted} fields that are {plain}; there {verb} {have}."
    return ""


def read_more_accurately_than(chart_id, available):
    """Types that draw the same fields and are read more accurately.

    The suggestion half of the picker. Greying says what is impossible;
    this says what is available and better, which is the advice every
    teacher of this gives and no builder acts on. Cleveland and McGill
    measured it: readers judge a bar more accurately than a pie of the
    same numbers.

    A suggestion, never a substitution. A donut is sometimes the right
    call, and being told the trade-off is not the same as being refused.
    """
    here = BY_ID[chart_id]
    if here.encoding == NOT_QUANTITATIVE:
        return ()
    # Not within a family: the canonical advice crosses one. A pie is
    # Part-to-whole and a bar is Ranking, and the whole point is that the
    # bar reads better for the same numbers.
    #
    # But a map and a flow diagram are not chosen for their accuracy at
    # reading a quantity -- they are chosen because the question is where,
    # or between what. Offering a bar instead answers a different question
    # more precisely, which is not an improvement.
    if here.family in (SPATIAL, FLOW):
        return ()
    needed = tuple(sorted(r.accepts for r in here.roles if r.needs))
    # Labels, not ids: this is read by somebody choosing, and "bar" is what
    # the code calls it rather than what the gallery does.
    return tuple(
        c.label
        for c in CHART_TYPES
        if c.id != chart_id
        and c.encoding < here.encoding
        and c.family not in (SPATIAL, FLOW)
        and tuple(sorted(r.accepts for r in c.roles if r.needs)) == needed
        and not unavailable(c.id, available)
    )


def joins_loosely(chart_id, available):
    """A caution about how a map will find its places, or "".

    A choropleth's join takes geography *or* text, because county names
    join to boundaries as well as FIPS codes do -- so a file with no
    coded column is not refused. But a name has to match the gazetteer's
    spelling exactly and a code cannot be spelt wrong, and the difference
    between the two is a map that comes out blank.

    A caution rather than a refusal, for the same reason as the volume
    one: the author can see what is in their file and decide.
    """
    chart = BY_ID[chart_id]
    if not available:
        return ""
    if not any(GEO in role.accepts for role in chart.roles if role.needs):
        return ""
    kinds = set(available.values())
    if GEO in kinds:
        return ""
    if TEXT not in kinds:
        return ""
    return (
        "No FIPS or GEOID column here, so this joins on names — which have "
        "to match the boundary spelling exactly. A column of codes named "
        "FIPS or GEOID cannot be spelt wrong."
    )


def strains_at(chart_id, row_count):
    """A caution about volume, or "".

    Distinct from `unavailable`, and the distinction matters: this type can
    be built, and will read badly. The Berkeley chart picker splits small
    from large data sets as a first question; their library guide says why
    -- too many lines is unreadable, a scatter overplots, and a pie whose
    wedges are all much the same is a pie that should have been a bar.

    A caution and not a refusal. The author can see the count and decide.
    """
    chart = BY_ID[chart_id]
    if not row_count:
        return ""
    name = chart.label.lower()
    article = "an" if name[0] in "aeiou" else "a"
    if row_count < chart.rows_from:
        return (
            f"{row_count} rows is thin for {article} {name}; "
            f"it reads from about {chart.rows_from}."
        )
    if chart.rows_to and row_count > chart.rows_to:
        return (
            f"{row_count} rows is a lot for {article} {name}; "
            f"past about {chart.rows_to} it stops being readable."
        )
    return ""


#: Config keys the colour step sets for every chart type, so no type
#: declares them and every renderer may read them. `theme` is resolved
#: before a renderer runs and arrives as an argument; `taxonomy` is read
#: from the config directly, because whether a fixed vocabulary applies is
#: a question only the renderer can answer for its own marks.
SHARED_OPTIONS = ("theme", "taxonomy")


def gallery(available, row_count=0):
    """Every type, with the reason it cannot be used where that applies.

    The whole picker in one call: what is offered, grouped by the question
    it answers, and for each greyed entry the thing that would ungrey it.
    """
    return tuple(
        {
            "id": c.id,
            "label": c.label,
            "family": c.family,
            "blurb": c.blurb,
            "also": c.also,
            "requires": requirement_of(c.id),
            "why_not": unavailable(c.id, available),
            "read_better": read_more_accurately_than(c.id, available),
            "caution": strains_at(c.id, row_count) or joins_loosely(c.id, available),
            "zero_baseline": c.zero_baseline,
            "functions": c.functions,
        }
        for c in CHART_TYPES
    )


# --- what the data on hand actually holds ------------------------------------


def column_types(rows, sample=200):
    """{column: NUMBER|TEXT|DATE|GEO} from the rows themselves.

    Inferred rather than declared, because a visual's data can come from a
    pivot, a bucket object, a BigQuery result or an uploaded CSV, and only
    the first of those has a schema we control.

    A column is a number only if every non-empty value in the sample is
    one: a single "n/a" makes it text, because a chart that silently drops
    the rows it cannot parse is worse than one that is not offered.
    """
    import datetime
    import re

    geoid = re.compile(r"^\d{2}$|^\d{5}$|^\d{7}$|^\d{11}$|^\d{15}$")
    found = {}
    for name in (rows[0].keys() if rows else ()):
        values = [r.get(name) for r in rows[:sample] if r.get(name) not in (None, "")]
        if not values:
            found[name] = TEXT
            continue
        coded = all(geoid.match(str(v).strip()) for v in values)
        if coded and _named_as_geography(name):
            # A code is not a quantity even when it survives as one.
            # "29019" keeps its leading digit and parses as an integer,
            # so shape alone cannot separate Boone County from a column
            # of household counts -- but a census table says which it is
            # in the header, and both halves have to agree.
            found[name] = GEO
        elif all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in values
        ):
            found[name] = NUMBER
        elif all(isinstance(v, (datetime.date, datetime.datetime)) for v in values):
            found[name] = DATE
        elif all(isinstance(v, str) and _ISO_DATE.match(v.strip()) for v in values):
            # A pivot hands back real dates; a CSV hands back "2026-03".
            # Read as text it still draws -- every slot taking a date
            # takes a category too -- but the data step then tells
            # somebody their date column is text, which is the sort of
            # wrong that gets believed.
            found[name] = DATE
        elif coded and all(isinstance(v, str) for v in values):
            # Census codes arrive as strings and are identifiers, not
            # quantities: a chart must not average a county's FIPS. A
            # leading zero is what keeps them strings, and `parse_upload`
            # preserves it for exactly this reason.
            found[name] = GEO
        else:
            found[name] = TEXT
    return found


#: A date as a CSV writes one: a year and a month, and a day if it has
#: one. Not a bare year, which is a number somebody may well want to
#: plot as one.
_ISO_DATE = __import__("re").compile(r"^\d{4}-\d{2}(-\d{2})?$")

#: What a column of geography is called. Read with the values, never
#: instead of them: a column called FIPS holding something else is not
#: geography, and five-digit populations are not either.
GEO_NAMES = frozenset(
    ("fips", "geoid", "geo_id", "county_fips", "state_fips", "place_fips")
)


def _named_as_geography(name):
    return str(name).strip().lower().replace(" ", "_") in GEO_NAMES
