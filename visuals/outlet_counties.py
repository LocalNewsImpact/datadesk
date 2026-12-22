"""The outlet registry as a table: one row per county, with its newsrooms.

A table visual's source (`Visual.source_kind == "registry"`), read from the
registry table each time it is refreshed, so it says what the registry says
now: an outlet added, closed or corrected on the Outlets pages is in the next
snapshot (docs/OUTLET_COUNTY_TABLE.md).

It counts the registry on a month, March 2026 unless the visual's `as_of`
says otherwise -- the dated outlet map's rule (visuals.outlets.outlets_on), and
the report's: a newsroom that published that month and closed since is
counted, one launched since is not. A local newsroom is an outlet that map
draws: an active local publisher, whatever it publishes in. Collected is one
with articles in the corpus that month; a reviewer's print, replica or social
stands over articles found on its site.
"""

from datasets.geo import counties_in_state
from visuals.models import REGISTRY, Visual
from visuals.outlets import as_of_period, outlets_on

#: The month counted when the visual names none: the report's.
MONTH = "2026-03"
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
    newsroom is located outside it. A county with no newsroom is a row with a
    0: a news desert is a row, not a missing one."""
    first, last, when = as_of_period(as_of or MONTH)
    collected_col, not_collected_col = columns(when)
    counties = counties_in_state(state)
    ours = {fips for fips, _ in counties}
    by_county = {}
    for o, category, _ in sorted(outlets_on(first, last), key=lambda d: d[0].name):
        key = o.county_fips if o.county_fips in ours else OTHER_STATE
        by_county.setdefault(key, []).append((o, category))

    def row(name, here):
        collected = [o.name for o, category in here if category == "collected"]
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
