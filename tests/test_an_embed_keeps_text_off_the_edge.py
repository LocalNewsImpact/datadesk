"""A framed visual keeps its text off the edge of the frame.

The embed page carried `main { padding: 0 }`, so the title, the legend, the
source line and "View data" all touched the edge of the frame. A host that
draws a border round the frame, a pinned ground, or a screenshot of the
frame showed the text against the edge.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EMBED = (ROOT / "templates/visuals/embed.html").read_text()
CHART_JS = (ROOT / "static/js/datadesk-chart.js").read_text()


def test_the_embed_page_pads_its_content():
    rule = re.search(r"^\s*main\s*\{\s*padding:\s*([^;]+);", EMBED, re.M)
    assert rule, "the embed page sets no padding on main"
    value = rule.group(1).strip()
    assert value not in {"0", "0px"}, "the embed page pads its content by nothing"
    assert value.startswith("var(--s-"), "the padding is a spacing token"


def test_the_chart_is_sized_to_the_room_inside_the_padding():
    # The padding is only safe because the chart subtracts it: sized to the
    # frame's full width it would run under the right-hand edge.
    room = CHART_JS[CHART_JS.index("function roomFor(el)") :][:900]
    assert "paddingLeft" in room and "paddingRight" in room
