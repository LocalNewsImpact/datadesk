"""The outlet registry as a table: one row per county, with its newsrooms.

A table visual's source (`Visual.source_kind == "registry"`), read from the
registry table each time it is refreshed, so it says what the registry says
now: an outlet added, closed or corrected on the Outlets pages is in the next
snapshot (docs/OUTLET_COUNTY_TABLE.md).

Its date of record is the visual's `as_of`, as on the outlet map: empty is
the registry now; a month or a day (2026-03, 2026-03-01) is that month, by
the dated map's rule (visuals.outlets.outlets_on) -- a newsroom that published
that month and closed since is counted, one launched since is not. That is
how the report counts March 2026. A local newsroom is an outlet the map
draws: an active local publisher, whatever it publishes in -- print, replica,
the web or only social media. Collected is one
with articles in the corpus that month -- for the registry now, the March 2026
count the registry carries -- whatever a reviewer ruled it publishes in: the
Dixon Pilot is a replica edition with 27 March articles, and the report counts
it collected.
"""

from datasets.geo import counties_in_state
from visuals.models import REGISTRY, Outlet, Visual
from visuals.outlets import as_of_period, outlets_on

#: The month the registry's own collected count is for (`march_articles`).
REGISTRY_MONTH = "March 2026"
COUNTY = "County"
NEWSROOMS = "Local newsrooms"
NAMES = "Newsrooms"
NAMES_COLLECTED = "Collected"
#: The row for newsrooms located in another state that serve this one -- a
#: Kansas station covering Kansas City. Counted, as the report counts them,
#: and in no county of the state.
OTHER_STATE = "Other state"


def columns(when):
    """(collected, not collected) column names for a month's label."""
    return f"Collected in {when}", f"Not collected in {when}"


def rows(as_of=None, state="MO"):
    """One row per county of `state`, in name order, then "Other state" if any
    newsroom is located outside it, on the date of record `as_of` (empty: now).
    A county with no newsroom is a row with a 0: a news desert is a row, not a
    missing one. Raises ValueError for a date that is not one."""
    period = as_of_period(as_of)
    if period:
        first, last, when = period
        drawn = outlets_on(first, last)
    else:
        when = REGISTRY_MONTH
        drawn = [
            (o, o.category, o.march_articles)
            for o in Outlet.objects.filter(on_map=True)
        ]
    collected_col, not_collected_col = columns(when)
    counties = counties_in_state(state)
    ours = {fips for fips, _ in counties}
    by_county = {}
    for o, _, articles in sorted(drawn, key=lambda d: d[0].name):
        key = o.county_fips if o.county_fips in ours else OTHER_STATE
        by_county.setdefault(key, []).append((o, articles))

    def row(name, here):
        collected = [o.name for o, articles in here if articles]
        return {
            COUNTY: name,
            NEWSROOMS: len(here),
            collected_col: len(collected),
            not_collected_col: len(here) - len(collected),
            NAMES: [o.name for o, _ in here] or None,
            NAMES_COLLECTED: collected or None,
        }

    out = [row(name, by_county.get(fips, [])) for fips, name in counties]
    if by_county.get(OTHER_STATE):
        out.append(row(OTHER_STATE, by_county[OTHER_STATE]))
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
