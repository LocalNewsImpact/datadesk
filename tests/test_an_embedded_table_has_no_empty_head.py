"""A data table with nothing to put above it draws no head.

The panel head carries a takeaway on the left and a way back on the right.
An embedded table has neither, and the empty head still drew its padding,
margin and rule: in the report preview a blank band and a stray line sat
between the figure title the page prints and the table (2026-12-26, Table 9
"March Bylines").
"""

from tests.chart_runtime import run

#: Enough DOM for panelHead: elements that record their class and children.
DOM = """
const made = (kind) => ({
  kind, className: "", children: [], appendChild(c) { this.children.push(c); },
});
document.createElement = (tag) => made(tag);
document.createDocumentFragment = () => made("fragment");
"""
SHOW = (
    "console.log(JSON.stringify("
    "{kind: h.kind, className: h.className, children: h.children.length}));"
)


def head(takeaway, back):
    return run(DOM + f"const h = T.panelHead({takeaway}, {back});" + SHOW)


def test_with_nothing_to_show_there_is_no_head():
    assert head("null", "null") == {"kind": "fragment", "className": "", "children": 0}


def test_a_takeaway_or_a_way_back_still_gets_one():
    assert head('made("p")', "null")["className"] == "dd-panel-head"
    with_back = head("null", 'made("button")')
    assert with_back == {"kind": "div", "className": "dd-panel-head", "children": 2}
