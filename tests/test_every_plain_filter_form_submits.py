"""A queue whose filter bar is a plain GET form loads the script that submits it.

The bar's only button is inside <noscript>, so with JavaScript on, nothing
submits the form unless `static/js/queue-filters.js` is loaded. The proposals
queue never loaded it: on 2026-12-07 a reviewer picked "LNI Illinois" and the
page did not move, although `?dataset=LNI-Illinois` filters correctly.

The extraction queue drives the same controls with htmx and needs no script.
"""

from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
USERS = sorted(
    p
    for p in TEMPLATES.rglob("*.html")
    if "_queue_filters.html" in p.read_text() and p.name != "_queue_filters.html"
)


def test_the_queues_are_found():
    names = {p.name for p in USERS}
    assert names >= {"proposals.html", "discovery.html", "geography.html"}


@pytest.mark.parametrize("template", USERS, ids=lambda p: p.name)
def test_a_plain_filter_form_loads_the_script_that_submits_it(template):
    text = template.read_text()
    if "hx-trigger" in text:
        return
    assert "js/queue-filters.js" in text, template.name
