"""A bar chart with no series, read as shares of its total.

Five charts of the ten CIN needs, one per region, were wanted for the
state report: the regions run from 188 to 2,623 stories, so counts cannot
be set side by side. Percentages existed only for a stack ("Shares of each
column"); a plain bar chart drew counts, listed its bars in whatever order
the rows arrived, and ended its axis at its own largest bar. Three things
a set of comparable charts cannot have.
"""

from tests.chart_runtime import value
from visuals.builder import config_from_form
from visuals.types import BY_ID

ROWS = (
    '[{"need": "Sports", "n": 30}, {"need": "Health", "n": 10},'
    ' {"need": "Civic Life", "n": 60}]'
)


class TestTheShares:
    def test_the_bars_add_up_to_the_whole(self):
        got = value(f'T.sharesOfTotal({ROWS}, "n").map((r) => r.Share)')
        assert got == [0.3, 0.1, 0.6]

    def test_the_count_stays_on_the_row(self):
        """The hover names the count a share was worked out from."""
        got = value(f'T.sharesOfTotal({ROWS}, "n").map((r) => r.n)')
        assert got == [30, 10, 60]

    def test_nothing_counted_is_nothing_shared(self):
        got = value('T.sharesOfTotal([{"need": "Sports", "n": 0}], "n")[0].Share')
        assert got == 0


class TestTheOrder:
    def test_the_bars_follow_the_taxonomy(self):
        got = value(
            'T.taxonomyOrder(["Sports", "Health", "Community Life"],'
            ' T.taxonomy("cin", T.theme("mizzou")))'
        )
        assert got == ["Health", "Community Life", "Sports"]

    def test_a_value_outside_the_taxonomy_keeps_a_place_at_the_end(self):
        got = value(
            'T.taxonomyOrder(["Weather", "Sports", "Health"],'
            ' T.taxonomy("cin", T.theme("mizzou")))'
        )
        assert got == ["Health", "Sports", "Weather"]

    def test_no_taxonomy_leaves_the_order_alone(self):
        got = value('T.taxonomyOrder(["Sports", "Health"], null)')
        assert got == ["Sports", "Health"]


class TestTheOptions:
    def test_bar_alone_offers_shares_and_an_axis_end(self):
        assert {"shares", "axis_max"} <= {o.id for o in BY_ID["bar"].options}
        for other in ("line", "area", "scatter"):
            assert not {"shares", "axis_max"} & {
                o.id for o in BY_ID[other].options
            }, other

    def test_the_form_keeps_both(self):
        config = config_from_form(
            {"kind": "bar", "x": "need", "y": "n", "shares": "1", "axis_max": "40"}
        )
        assert config["shares"] is True
        assert config["axis_max"] == "40"

    def test_shares_are_off_unless_asked_for(self):
        assert "shares" not in config_from_form({"kind": "bar", "x": "need", "y": "n"})


class TestTheCategoryAxis:
    def test_sideways_the_categories_are_not_titled_with_the_column(self):
        """Laid sideways the vertical axis lists the categories, which name
        themselves. Plot titled it with the column: "CIN (primary)" up the
        side of the ten needs. A label somebody wrote still shows."""
        from tests.chart_runtime import CHART

        assert (
            "y: { label: config.ylabel || (horizontal ? null : undefined),"
            in CHART.read_text()
        )

    def test_sideways_shares_name_their_axis_under_its_middle(self):
        """Plot set the name at the right-hand end of the axis, under the
        last tick. Five charts read side by side want it centred."""
        from tests.chart_runtime import CHART

        assert (
            '...(shares && horizontal ? { labelAnchor: "center" } : {}),'
            in CHART.read_text()
        )
