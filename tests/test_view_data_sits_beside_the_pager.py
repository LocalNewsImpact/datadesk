"""A paged table keeps "View data" on its pager's row.

A table drawn as the visual has its pager under the rows, and the figure's
"View data" sat in the footer under that, alone on a second row of
controls (report preview, 2026-12-26, the Missouri publishers table).
While the table has more than one page the link is at the end of the
pager row; with one page it stays in the footer beside the source line.
"""

from tests.chart_runtime import run

#: Enough DOM for besidePager: nodes that know their parent, a figure
#: found by closest(), and class lookups over the tree.
DOM = """
const node = (className) => ({
  className, children: [], parent: null, hidden: false,
  appendChild(c) {
    if (c.parent) c.parent.children = c.parent.children.filter((x) => x !== c);
    c.parent = this; this.children.push(c); return c;
  },
  querySelectorAll(sel) {
    const want = sel.slice(1), out = [];
    const walk = (n) => n.children.forEach((c) => {
      if (c.className === want) out.push(c); walk(c);
    });
    walk(this); return out;
  },
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
});
const figure = node("dd-figure");
const el = figure.appendChild(node("dd-chart"));
el.closest = () => figure;
const footer = figure.appendChild(node("dd-footer"));
const toggle = footer.appendChild(node("dd-toggle"));
const draw = (pages) => {
  el.children = [];
  const pager = el.appendChild(node("wrap")).appendChild(node("dd-pager"));
  pager.hidden = pages === 1;
  return pager;
};
const at = () => toggle.parent.className;
"""


SHOW = "console.log(JSON.stringify(at()));"


def where(script):
    return run(DOM + script)


def test_with_pages_the_link_joins_the_pager():
    assert where("draw(10); T.besidePager(el);" + SHOW) == "dd-pager"


def test_with_one_page_it_stays_in_the_footer():
    assert where("draw(1); T.besidePager(el);" + SHOW) == "dd-footer"


def test_a_redraw_finds_it_in_the_pager_it_replaced():
    # The redraw drops the old pager, link and all; the footer is empty.
    script = (
        "draw(10); T.besidePager(el); const before = at();"
        "const next = draw(10); T.besidePager(el);"
        "console.log(JSON.stringify([before, toggle.parent === next]));"
    )
    assert where(script) == ["dd-pager", True]


def test_a_filter_down_to_one_page_sends_it_back():
    script = (
        "const pager = draw(10); T.besidePager(el);"
        "pager.hidden = true; pager.onPages();"
        "console.log(JSON.stringify(at()));"
    )
    assert where(script) == "dd-footer"
