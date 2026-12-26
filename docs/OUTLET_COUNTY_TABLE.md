# Newsrooms by county

A table visual whose source is the outlet registry (`source_kind`
`registry`, "the outlet registry, by county" on the new-visual form). One row
per Missouri county, read from `outlet_registry` each time the visual is
refreshed (`visuals/outlet_counties.py`).

Its date of record is "As of" on the Look step, as on the outlet map:

- **Empty: the registry now.** The newsrooms operating today, and collected
  by the March 2026 count the registry carries.
- **A month or a day** (2026-03, 2026-03-01): the newsrooms operating that
  month, by the dated map's rule (docs/OUTLET_MAP.md) -- one that published
  that month and has closed since is counted, one launched since is not --
  and collected by that month's articles. A day stands for its month. On
  2026-12-21, 2026-03 gave 236 newsrooms and 180 collected: the report's
  figures.

  Since 2026-12-22 the month is counted as the report counts it: 2026-03
  gives the report's 236 newsrooms, outlet for outlet, and 182 collected (65
  counties with one, two with none). A social-only newsroom is counted in its
  county. Collected is having articles that month, whatever
  a reviewer ruled the outlet publishes in. A launch dated only "by" a day
  counts from that day; an outlet off the map now comes back for a month only
  with articles that month or with every dated end on or after its first day;
  a merger recorded on the paper merged into is not that paper's end.

| Column | Holds |
|---|---|
| County | The county's name; St. Louis city is its own row |
| Local newsrooms | Outlets a map dated to the month draws there: active local publishers, whatever they publish in -- print, replica, the web, social -- collected or not |
| Collected in *month* | Of those, the ones with articles in the corpus that month, whatever a reviewer ruled they publish in |
| Not collected in *month* | Local newsrooms minus collected |
| Newsrooms | Their names |
| Collected | The names of those collected |

Every county is a row, so a county with no newsroom reads 0. A newsroom
located in another state that serves this one -- a Kansas station covering
Kansas City -- is counted in a last row, "Other state", as the report counts
it.

The table is datadesk's table visual: sortable by any column, with a filter
box. Hide the name columns, or make them detail columns, on the Look step.

## One row per newsroom

Set **Rows** to "One per newsroom" on the Look step and the same source gives
one row per newsroom on the date of record instead:

| Column | What it is |
| --- | --- |
| Publisher | The outlet's name |
| Owner | Its owner; independent newsrooms (no owner) sort last |
| URL | Its host |
| Address | Its street address |
| County | Its county |
| Medium | Its crawler `sources` record's type, in the corpus's spelling (`print_native` reads print native); for an outlet we do not crawl, print native when the registry draws it as print or replica, else blank |

Medium is read from `sources` each refresh, so a type corrected there is in
the next snapshot. Rows sort by owner, then publisher.

## Staying current

- An outlet event recorded on an outlet's page, or an outlet added on "Add an
  outlet", re-reads and re-pins every published county table.
- A registry import does not (it has no person to record the refresh against).
  The Publish visuals job refreshes snapshots daily and after each deploy; a
  table marked "keep updated" is re-pinned by it.
- A draft re-reads the registry on its Data step.
- A type corrected on a crawler `sources` record is not an outlet event: a
  per-newsroom table shows it at the next Publish visuals run, or a re-pin.
