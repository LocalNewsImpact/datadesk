"""A group of bars names its series once, in the key.

Side by side, every bar of every group carried its series name on the axis
under it: seven days of "Local articles" and "Newsrooms publishing",
slanted to fit, under a key that already said which colour was which. The
category names sat along the top, with the column's own name drawn through
the middle one.
"""

from pathlib import Path

CHART_JS = (
    Path(__file__).resolve().parent.parent / "static/js/datadesk-chart.js"
).read_text()


def test_upright_groups_draw_no_axis_under_the_bars():
    assert "xScale = { domain, axis: null };" in CHART_JS


def test_a_group_has_no_labels_to_rotate():
    assert "const ticks = grouped ? 0 : bandValues.length;" in CHART_JS


def test_the_categories_sit_under_the_groups_unlabelled_unless_asked():
    facet = CHART_JS[CHART_JS.index("fx: { domain: fxDomain") :][:160]
    assert 'axis: "bottom"' in facet
    assert "label: config.xlabel || null" in facet
