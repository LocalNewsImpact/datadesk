"""The outlet registry as a table: one row per county, with its newsrooms.

A table visual's source (`Visual.source_kind == "registry"`), read from the
registry table each time it is refreshed, so it says what the registry says
now: an outlet added, closed or corrected on the Outlets pages is in the next
snapshot (docs/OUTLET_COUNTY_TABLE.md).

A local newsroom is an outlet the outlet map draws (`on_map`): an active local
publisher, whatever it publishes in -- collected, not collected, print,
replica or social. Collected in March 2026 is one with articles in the corpus
that month (`category == "collected"`), the map's own rule: a reviewer's
print, replica or social stands over articles found on its site.
"""

from datasets.geo import counties_in_state
from visuals.models import REGISTRY, Outlet, Visual

#: The table's columns, in order.
COUNTY = "County"
NEWSROOMS = "Local newsrooms"
COLLECTED = "Collected in March 2026"
NOT_COLLECTED = "Not collected in March 2026"
NAMES = "Newsrooms"
NAMES_COLLECTED = "Collected"


def rows(state="MO"):
    """One row per county of `state`, in name order, a county with no
    newsroom included: a news desert is a row with a 0, not a missing row.

    An outlet in another state -- a Kansas station that covers Kansas City --
    is in no row: the table is the state's counties."""
    by_county = {}
    for o in Outlet.objects.filter(on_map=True).order_by("name"):
        by_county.setdefault(o.county_fips, []).append(o)
    out = []
    for fips, name in counties_in_state(state):
        here = by_county.get(fips, [])
        collected = [o for o in here if o.category == "collected"]
        out.append(
            {
                COUNTY: name,
                NEWSROOMS: len(here),
                COLLECTED: len(collected),
                NOT_COLLECTED: len(here) - len(collected),
                NAMES: [o.name for o in here] or None,
                NAMES_COLLECTED: [o.name for o in collected] or None,
            }
        )
    return out


def refresh_published(actor):
    """Every published county table, re-read and re-pinned.

    Called when the registry changes on the Outlets pages, so a table already
    embedded in a report shows the outlet just added or closed. A draft is
    left alone: it refreshes when it is opened."""
    from visuals.services import publish, refresh_snapshot

    for visual in Visual.objects.filter(source_kind=REGISTRY, status=Visual.PUBLISHED):
        refresh_snapshot(visual, actor)
        publish(visual, actor)
