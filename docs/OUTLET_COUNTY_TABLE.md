# Newsrooms by county

A table visual whose source is the outlet registry (`source_kind`
`registry`, "the outlet registry, by county" on the new-visual form). One row
per Missouri county, read from `outlet_registry` each time the visual is
refreshed (`visuals/outlet_counties.py`).

| Column | Holds |
|---|---|
| County | The county's name; St. Louis city is its own row |
| Local newsrooms | Outlets the outlet map draws there (`on_map`): active local publishers, whatever they publish in -- collected, not collected, print, replica, social |
| Collected in March 2026 | Of those, the ones with articles in the corpus that month (`category` collected). A reviewer's print, replica or social status stands over articles found on the site, as on the map |
| Not collected in March 2026 | Local newsrooms minus collected |
| Newsrooms | Their names |
| Collected | The names of those collected |

Every county is a row, so a county with no newsroom reads 0. An outlet in
another state -- a Kansas station covering Kansas City -- is in no row.

The table is datadesk's table visual: sortable by any column, with a filter
box. Hide the name columns, or make them detail columns, on the Look step.

## Staying current

- An outlet event recorded on an outlet's page, or an outlet added on "Add an
  outlet", re-reads and re-pins every published county table.
- A registry import does not (it has no person to record the refresh against).
  The Publish visuals job refreshes snapshots daily and after each deploy; a
  table marked "keep updated" is re-pinned by it.
- A draft re-reads the registry on its Data step.
