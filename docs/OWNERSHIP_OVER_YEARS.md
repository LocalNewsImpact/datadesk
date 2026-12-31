# Ownership over the years

A chart type (`ownersankey`, "Ownership over the years" in the Flow family):
who held each newsroom at the end of each year. A column per year, a band per
holder as thick as the newsrooms it held, and one holder -- the focus -- in
colour. Drawn from the outlet registry (`outlet_registry`) and its dated
events (`outlet_event`, docs/OUTLET_EVENTS.md); Missouri outlets only.

| Part | Where |
|---|---|
| Rules and feed | `visuals/ownership.py` (`run_ownership`) |
| Owner grouping | `visuals/data/owner_groups.csv` |
| Renderer | `renderOwnerSankey` in `static/js/datadesk-chart.js` |
| Declaration and options | `visuals/types.py`, `ChartType("ownersankey")` |
| Tests | `tests/test_ownership_over_years.py` |

It is not the two-sided `sankey` kind and does not load d3-sankey. That
layout moves a node to shorten its links; here a holder keeps one row for the
whole chart.

## Making one

New visual, any source ("the research corpus" is the one the outlet map
uses; the source is not read). Its walk is type, Look, Publish.

| Step | Field | Value |
|---|---|---|
| Type | Chart type | Ownership over the years |
| Look | Owner the chart is about | The focus, in any spelling the groups file knows: `CherryRoad Media` |
| Look | First year | The first labelled column: `2019`. Empty starts the year before the focus's first dated purchase |
| Look | Each one is a | The noun the labels count in. Empty is `newsroom`; the plural adds an s |
| Look | Colour: the owner | Automatic (the palette's first colour) or a palette slot, so it follows the theme in light and dark |

The preview reads the registry live. Publishing pins the feed like any other
visual; a sale recorded afterwards is in the next publish.

## What is drawn

- **Columns.** The end of each year, from the year before the first year to
  the current year. The first column is where things stood before the first
  year and has no label.
- **Bands.** One row per holder; thickness is the newsrooms it held at the
  end of that year. Every holder but the focus is one warm grey.
- **Branches.** Newsrooms with the same holder in every column are one
  ribbon. A ribbon is edged only in its own fill and the ribbons of one band
  touch, so a band reads as solid. A dividing line in the page's colour is drawn between two
  touching ribbons only near a branch: it fades in over the year before the
  two part and fades out over the year after they come together
  (`ownerSankeyDividers`). Nothing fades toward the first or last column,
  and a gap a departed branch left is not divided. A ribbon takes the
  buyer's colour from the bend, and a dot marks each change of holder.
- **Newsrooms included.** Every newsroom the focus held at the end of any
  year shown, and every newsroom held today by a holder that appears in one
  of those histories.
- **Exits.** A newsroom that leaves the focus is a one-year stub ending at
  "Sold to *buyer*", "Closed" or "Merged into another paper". It is not
  followed further.
- **Labels.** A holder present in the first column is named at the left, on
  its band; one that still holds newsrooms in the last column is bold and
  its band ends at "Still owns *n* newsrooms". A holder that first appears
  later is named above the start of its band. The focus is named at the
  right end, its count before its name. Bold names and the focus are one
  point larger.
- **Hover.** A ribbon isolates its branch and lists its newsrooms and each
  change of holder with its year. A band at a year, or a holder's name,
  isolates what that holder held and gives its count.

## Who held a newsroom on a day

`holder_at`, asked for December 31 of each year:

1. A dated `closed` or `merged` event on or before the day ends the newsroom,
   unless a `relaunched` event follows it by then. A merger recorded on the
   paper merged into is not that paper's end.
2. Before a dated `launched` event the newsroom does not exist.
3. Ownership events are `sold`, `owner_changed` and `launched` events with a
   date that are not retracted. If one falls after the day and names its
   seller, the seller held the newsroom.
4. Otherwise the buyer of the latest ownership event on or before the day.
5. With no ownership event, or none after the latest one and no buyer named
   on it, the registry's owner.
6. Otherwise "Owner not on record".

An event with no date places nothing. Every edit of `sources.owner` records
an undated `owner_changed` event; it is not read here.

### Left out

A newsroom the events leave with the focus in the last column is drawn only
if the registry agrees: on the map, and under the focus or no owner. One the
registry has closed, merged or under another owner left on a day no event
records. It is not drawn; it is named in `meta.left_out` and in a note under
the chart. Recording the dated sale or closure brings it back.

A seller's newsroom is counted in "Still owns" only if the registry draws it
on the map.

## One holder, several spellings

`visuals/data/owner_groups.csv` is the only place owners are grouped.

```
holder,match,text
CherryRoad Media,contains,cherryroad
NEMOnews Media Group,is,Mike and Sue Scott
GateHouse Media / Gannett,contains,gatehouse
GateHouse Media / Gannett,contains,gannett
```

A name is read without anything from its first parenthesis on, then held
against the rules top to bottom; the first that fits names the holder.
`contains` fits any name with the text in it, in any case. `is` fits a name
spelled that way, ignoring case and punctuation. A name no rule fits is its
own holder, without its company suffix (`, Inc.`, `LLC`, `Co.`).

To merge two bands, add a line. The file is re-read when it changes; a
published visual changes at its next publish.

## Order of the rows

`order_holders`, top to bottom:

1. The sellers of the focus's first purchase, if the focus held nothing
   before it. Largest first.
2. One row per kind of exit, in the order they happen.
3. The focus.
4. Every other seller, the earliest to sell nearest the focus, then by name.
5. A holder that never sold to the focus directly sits just beyond the
   holder it passed most newsrooms to.

A buyer shares the row of the seller it replaced whole: every newsroom it
held came from that seller, and the seller held nothing by the time the
buyer appears.

Inside a band, what leaves upward is stacked on top and what leaves downward
at the foot; what stays is between, oldest purchase first.

A branch keeps one height for as long as one holder has it
(`ownerSankeyLayout`). The band is not restacked each year: a branch that
leaves leaves its space empty, what stays is a straight bar, and a row is as
tall as the most its band ever reaches. Names and counts sit on the middle of
what the holder has in that year.

## The feed

`{newsrooms, holders, meta}`.

| Key | Holds |
|---|---|
| `newsrooms` | One row per newsroom: `Newsroom`, `City`, and a cell per period naming its holder, its exit label, or empty |
| `holders` | The bands top to bottom: `holder`, `kind` (`holder`, `exit` or `focus`), `row` |
| `meta.periods` | The column keys, the years as text |
| `meta.labels` | What each column is labelled; the first is empty |
| `meta.focus`, `meta.noun` | The focus holder and the counted noun |
| `meta.left_out` | Names not drawn (above) |

The table view and the CSV download list `newsrooms` and `holders`.
