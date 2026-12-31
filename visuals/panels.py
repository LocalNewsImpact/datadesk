"""What each builder step reads and writes.

One function per step. Each takes the visual and the POST, writes only the
keys its `Step` declares, and returns the context its panel renders with.
Nothing here renders; nothing here touches another step's keys. That second
rule is what makes going back cost nothing, and `tests/test_chart_types.py`
asserts no two steps claim the same key.

The sentence across the top is assembled from the same state, so what a
panel writes and what the page says can never drift.
"""

import re

from datasets.geo import state_name
from visuals.types import BY_ID, FAMILIES, column_types, gallery

# The runtime's own themes (static/js/datadesk-chart.js). Named here so the
# panel offers what exists rather than a list that goes stale beside it; a
# test holds the two together.
#: The runtime's own themes and the first colours each one uses, so the
#: panel shows the palette rather than its name. Somebody choosing colours
#: is choosing colours; "Mizzou" tells them nothing until they have picked
#: it and looked at the chart.
#:
#: Copied from `static/js/datadesk-chart.js` because Python cannot read it,
#: and held to it by `tests/test_chart_types.py` -- a palette changed there
#: and not here would show the wrong swatch, which is worse than no swatch.
THEMES = (
    (
        "datadesk",
        "Datadesk",
        ("#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300"),
    ),
    (
        "lnic",
        "LNIC",
        ("#00618f", "#eb6834", "#59bbeb", "#eda100", "#e87ba4", "#008300"),
    ),
    (
        "mizzou",
        "Mizzou",
        ("#d9a018", "#a31414", "#2a78d6", "#1baf7a", "#e87ba4", "#008300"),
    ),
    (
        "rji",
        "RJI",
        ("#1c5e90", "#d9a018", "#1baf7a", "#eb6834", "#2a78d6", "#e87ba4"),
    ),
)

THEME_IDS = {t[0] for t in THEMES}


def _rows(visual):
    snapshot = visual.snapshots.order_by("-version").first()
    data = snapshot.data if snapshot else []
    return data.get("points", []) if isinstance(data, dict) else data


# --- step 1: the chart type --------------------------------------------------


def type_panel(visual, post=None):
    rows = _rows(visual)
    available = column_types(rows)
    if post is not None:
        chosen = post.get("kind", "")
        if chosen not in BY_ID:
            raise ValueError("No such chart type")
        # Changing the type is the only step that can invalidate an earlier
        # choice. The rule is to keep the choice and mark it unusable, never
        # to empty the form (ROADMAP item 20).
        return {"config": {"kind": chosen}}
    entries = gallery(available, len(rows))
    grouped = [
        {"family": f, "types": [e for e in entries if e["family"] == f]}
        for f in FAMILIES
    ]
    return {
        "groups": [g for g in grouped if g["types"]],
        "empty_families": [
            f for f in FAMILIES if not any(e["family"] == f for e in entries)
        ],
        "chosen": (visual.config or {}).get("kind", ""),
        "available": sorted(available.items()),
        "row_count": len(rows),
    }


# --- step 2: the colours -----------------------------------------------------


def _chosen(config, key):
    """The values already ticked, from the stored comma-separated string."""
    return {v.strip() for v in str(config.get(key) or "").split(",") if v.strip()}


def flow_places(visual):
    """Every place named at either end of a flow, once, sorted.

    What a chord or a flow map is ABOUT is chosen from the things it
    draws, not typed. Typed, it is a spelling test: "St. Louis" against
    "St Louis" silently highlights nothing, and the author is left
    looking at a map that ignored them.

    Read from the visual's own rows -- the uploaded snapshot for inline
    data, which is where a commuting file lives. Failures are swallowed:
    a picker that cannot be filled should fall back to a text box, not
    take the step down.
    """
    config = visual.config or {}
    a, b = config.get("from"), config.get("to")
    if not a or not b:
        return []
    try:
        snapshot = visual.snapshots.order_by("-version").first()
        rows = (snapshot.data or []) if snapshot else []
    except Exception:
        return []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in (a, b):
            value = str(row.get(key) or "").strip()
            if value:
                seen.add(value)
    return sorted(seen)


def flow_frames(visual):
    """Where this map can be framed, from the states its own rows touch.

    Typed, this was a free-text box that accepted anything and reported
    nothing when it matched nothing -- and the states a map can usefully
    frame on are exactly the ones its data is in, which the rows already
    say.
    """
    # FIPS -> name, which neither module holds directly: the gazetteer
    # keys counties by FIPS and carries the USPS code, and the name table
    # is keyed by USPS. Joined here rather than adding a third table that
    # can disagree with the two that exist.
    from datasets.geo import _STATE_NAME_BY_CODE
    from visuals.geofocus import _counties

    usps_of = {fips[:2]: usps for fips, usps in _counties()}

    config = visual.config or {}
    a = config.get("from_geo") or "from_fips"
    b = config.get("to_geo") or "to_fips"
    try:
        snapshot = visual.snapshots.order_by("-version").first()
        rows = (snapshot.data or []) if snapshot else []
    except Exception:
        return []
    states = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in (a, b):
            code = str(row.get(key) or "").strip()[:2]
            if len(code) == 2 and code.isdigit():
                states.add(code)
    # Blank first: fitting the counties in the data is what the map did
    # before this control existed, and it stays the default.
    return [("", "Fit the counties in the data")] + [
        (code, _STATE_NAME_BY_CODE.get(usps_of.get(code, ""), code))
        for code in sorted(states)
    ]


def _chart_options(visual):
    """The options this chart offers, given the roles filled so far."""
    from visuals.models import REGISTRY
    from visuals.types import options_for

    spec = visual.spec or {}
    filled = [role for role, value in (spec.get("roles") or {}).items() if value]
    if getattr(visual, "source_kind", None) == REGISTRY:
        # Not a role: what brings a registry table's date of record on screen.
        filled.append("registry")
    try:
        offered = options_for((visual.config or {}).get("kind", ""), filled)
    except KeyError:
        # No chart type chosen yet, so there is nothing to offer.
        return ()
    # Taxonomy is left out because this step already has its own control
    # for it below. Two controls on one key means the second write clears
    # the first, whichever way the reader set it.
    return tuple(o for o in offered if o.id != "taxonomy")


def _palette_of(visual):
    """The colours this visual draws in, in slot order."""
    chosen = (visual.config or {}).get("theme") or (
        visual.folder.theme if visual.folder_id and visual.folder else ""
    )
    by_id = {i: colours for i, _label, colours in THEMES}
    return list(by_id.get(chosen) or by_id["datadesk"])


def _registry_state():
    """The state most of the outlet registry is in: where an outlet map is
    about unless somebody says otherwise."""
    from django.db.models import Count

    from visuals.models import Outlet

    top = (
        Outlet.objects.exclude(state="")
        .values("state")
        .annotate(n=Count("outlet_id"))
        .order_by("-n")
        .first()
    )
    return top["state"] if top else "MO"


def _column_values(visual):
    """A table's columns as choice values, "None" first: the columns the
    latest capture carries, which is what the table draws."""
    # A visual not yet saved -- or a stand-in a panel is driven with -- has
    # no captures, so no columns to offer.
    if not getattr(visual, "pk", None):
        return [("", "None")]
    latest = visual.snapshots.order_by("-version").first()
    rows = latest.data if latest else None
    first = rows[0] if isinstance(rows, list) and rows else None
    columns = list(first) if isinstance(first, dict) else []
    return [("", "None")] + [(c, c) for c in columns]


def theme_panel(visual, post=None):
    if post is not None:
        # BLANK MEANS THE FOLDER'S, and it has to be expressible or the
        # folder's palette can never apply: this step wrote a theme on
        # every visit, so a visual that had merely been looked at carried
        # an explicit choice and inherited nothing.
        name = post.get("theme", "")
        if name and name not in THEME_IDS:
            raise ValueError("No such theme")
        config = {"theme": name}
        # The chart's own words. Separate from `visual.title`, which names
        # the record in the console: one is how a reader is introduced to
        # the picture, the other is how an author finds it again. Blank
        # stores blank, so a chart can carry no title at all.
        config["title"] = post.get("title", "").strip()
        config["subtitle"] = post.get("subtitle", "").strip()
        # Light or dark, or neither. A palette has both variants and the
        # name picks neither of them, so until now "I made it light" was
        # not recorded anywhere and the embed asked the reader's laptop.
        mode = post.get("theme_mode", "")
        config["theme_mode"] = mode if mode in ("light", "dark") else ""
        # A fixed taxonomy is what keeps one CIN need the same colour in
        # every chart. It belongs to this step because it is a colour
        # decision, not a data one.
        config["taxonomy"] = "cin" if post.get("taxonomy") else ""
        # The chart's own options -- stacking, shares, order, axis labels.
        # Read against what the chart offers, so a value cannot be posted
        # for an option this chart does not have, and a choice cannot take
        # a value outside the ones it names.
        for option in _chart_options(visual):
            posted = post.get(f"opt-{option.id}", "")
            if option.kind == "toggle":
                # Absent means off, which is what an unticked box sends.
                config[option.id] = bool(posted)
            elif option.kind == "checks":
                # Stored as the comma-separated string the renderers
                # already read, so the picker is a UI change and not a
                # config migration.
                # `getlist` on a QueryDict, a plain value from a dict:
                # panels are called with both, and a checkbox list that
                # only works through a real request is a control that
                # breaks the moment anything else drives it.
                getlist = getattr(post, "getlist", None)
                ticked = (
                    getlist(f"opt-{option.id}")
                    if getlist
                    else [v for v in str(posted or "").split(",") if v.strip()]
                )
                config[option.id] = ", ".join(v.strip() for v in ticked if v.strip())
            elif option.kind in ("choice", "colour"):
                # The offered values, which for a framing choice are the
                # states the rows are in rather than anything declared.
                # Validating against the static tuple alone rejected
                # every state the picker had just shown.
                offered = (
                    flow_frames(visual)
                    if option.id == "frame_on"
                    else (
                        _column_values(visual) if option.from_columns else option.values
                    )
                )
                allowed = {value for value, _ in offered}
                config[option.id] = posted if posted in allowed else ""
            else:
                config[option.id] = posted.strip()
        if config.get("as_of"):
            # Refused here, where it was typed, rather than drawn as a map of
            # today labelled with a date nobody could read.
            from visuals.outlets import as_of_period

            as_of_period(config["as_of"])
        if config.get("first_year"):
            # The same, for an ownership chart's first column.
            from visuals.ownership import first_year_of

            first_year_of(config["first_year"])
        # A framing option is typed as a place and read as a code. The
        # renderer frames on FIPS because that is what the boundary file
        # is keyed by, and nobody knows Missouri is 29 -- the same
        # resolution `builder.build_config` does for the older form,
        # which an uploaded-data visual never passes through.
        # ONLY WHERE THIS CHART FRAMES FROM HERE. `frame_on` is a flow
        # map's control; a story map is framed from the newsrooms step,
        # which owns `focus`, `focus_name`, `focus_level`, `extent` and
        # `frame`.
        #
        # This branch used to be `if config.get("frame_on")`, read off
        # this panel's OWN freshly-built dict -- so for any chart that
        # does not declare the option the key was never there, the else
        # ran, and every save of this step wrote `focus: ""` and
        # `frame: []` over the newsroom step's choice. Renaming a story
        # map reset it from a state to every marker on the map, and the
        # only step that did not do it was the one that set the frame.
        #
        # `steps.py` states the contract this broke: "Every step writes
        # its own keys and none clears another's."
        # AN OUTLET MAP FRAMES HERE. It has no newsrooms step, which is where
        # a story map is framed, so the same controls sit on this one. Left
        # empty it frames the registry's own state, whole -- not the
        # renderer's guess, which drew every county of every neighbouring
        # state that holds a single outlet.
        from visuals.services import OUTLET_MAP_KIND

        if (visual.config or {}).get("kind") == OUTLET_MAP_KIND:
            home = _registry_state()
            typed = (post.get("focus") or "").strip()
            config.update(
                _focus_from(post, [], default_state=home)
                if typed
                else _focus_from(
                    {"focus": home, "focus_level": "state", "extent": "state"},
                    [],
                    default_state=home,
                )
            )
            if not typed:
                # Named as a reader says it: "Missouri", not "MO".
                from datasets.geo import state_label

                config["focus_name"] = state_label(config["focus"]) or home
        frames_here = any(option.id == "frame_on" for option in _chart_options(visual))
        if frames_here and config.get("frame_on"):
            from visuals.geofocus import AUTO, FocusError, frame, resolve

            try:
                # Already a code where the picker supplied it; still
                # resolved, so a config written by hand or carried over
                # from the text box keeps working.
                geoid, level = resolve(config["frame_on"])
                config["focus"] = geoid
                config["frame"] = frame(geoid, level, AUTO, "", "")
            except FocusError:
                # The map falls back to fitting the data, which is what it
                # did before this control existed.
                config["focus"] = ""
                config["frame"] = []
        elif frames_here:
            # CLEARED, by writing the blank rather than removing the key.
            #
            # This dict is a step's own, built fresh on every save, and
            # the caller merges it into the visual's config with
            # `update`. `update` can add a key or overwrite one; it
            # cannot take one away. So popping here removed a key that
            # was never in this dict and left the stored one untouched:
            # once `focus` was set, no later save could unset it, and
            # choosing "fit the counties in the data" cleared `frame_on`
            # while the map went on framing on the state.
            #
            # Seen on commuting-map-flow, whose stored config read
            # `frame_on: ""` beside `focus: "29"` and drew all 115
            # counties in Missouri around three under study.
            config["focus"] = ""
            config["frame"] = []
        # Whose name sits on the chart. The consortium publishes what is
        # built here, so that is the default; a chart built on somebody
        # else's data credits them instead, because crediting ourselves
        # for it would be taking their work. The name then links to the
        # contact that dataset publishes.
        #
        # A line somebody writes wins over both: "LNIC analysis of Mizzou
        # newsroom stories", linked if there is a link. Its own keys, not
        # the old free-text `source` -- "LNIC research corpus", a database
        # name -- which would otherwise come back on charts nobody touched.
        config["credit"] = "dataset" if post.get("credit") == "dataset" else ""
        text = post.get("source_text", "").strip()
        url = post.get("source_url", "").strip()
        if url and not re.match(r"^https?://", url, re.I):
            raise ValueError("A source link starts with http:// or https://")
        config["source_text"] = text[:300]
        config["source_url"] = url[:500]
        # An ordered series is not a set of unrelated things. "None, Very
        # little, Some, Quite a bit, A lot" drawn in five unrelated hues
        # says those are five categories; one hue light to dark says it
        # is a scale, which is what it is. It belongs here for the same
        # reason the taxonomy does: it is a colour decision.
        config["series_scale"] = (
            "sequential" if post.get("series_scale") == "sequential" else ""
        )
        return {"config": config}
    config = visual.config or {}
    return {
        # `on` is a real comparison now, not one against a default: a
        # visual with no theme of its own selects none of these, and the
        # "From <folder>" option above them takes the mark instead.
        "themes": [
            {
                "id": i,
                "label": label,
                "colours": colours,
                "on": config.get("theme", "") == i,
            }
            for i, label, colours in THEMES
        ],
        "theme_chosen": bool(config.get("theme")),
        # The folder's palette, shown on the inherit option so the choice
        # is made against colours rather than against a folder's name.
        "folder_swatch": next(
            (
                colours
                for i, _label, colours in THEMES
                if visual.folder and i == visual.folder.theme
            ),
            next(colours for i, _l, colours in THEMES if i == "datadesk"),
        ),
        # And its name, because the option was labelled with the FOLDER'S
        # name -- "From March Project" -- which reads as a sixth palette
        # made for that project rather than as one of the five.
        "folder_theme_label": next(
            (
                label
                for i, label, _c in THEMES
                if visual.folder and i == visual.folder.theme
            ),
            "the house default",
        ),
        "taxonomy": config.get("taxonomy") == "cin",
        # What this chart can be told to do, and what it has been told.
        # Only the options whose role is filled: an option for a series
        # that nobody chose is a control with nothing to act on.
        "options": [
            {
                "id": o.id,
                "label": o.label,
                "kind": o.kind,
                "note": o.note,
                "value": config.get(o.id, ""),
                "on": bool(config.get(o.id, True if o.id == "stacked" else "")),
                "values": (
                    # A "checks" option is chosen from the data rather
                    # than declared, so its values come from the rows.
                    [
                        {"value": v, "label": v, "on": v in _chosen(config, o.id)}
                        # Declared by the chart where it knows its own
                        # values -- an outlet map's kinds of outlet; a
                        # table's layout from its own columns; otherwise
                        # the places in the rows.
                        for v in (
                            [v for v, _ in _column_values(visual)[1:]]
                            if o.from_columns
                            else [v for v, _ in o.values] or flow_places(visual)
                        )
                    ]
                    if o.kind == "checks"
                    # A framing choice is the states the rows are in,
                    # which only the data knows.
                    else (
                        [
                            {
                                "value": code,
                                "label": name,
                                "on": config.get(o.id, "") == code,
                            }
                            for code, name in flow_frames(visual)
                        ]
                        if o.id == "frame_on"
                        else (
                            [
                                {
                                    "value": v,
                                    "label": lab,
                                    "on": config.get(o.id, "") == v,
                                }
                                for v, lab in _column_values(visual)
                            ]
                            if o.from_columns
                            else [
                                {
                                    "value": v,
                                    "label": lab,
                                    "on": config.get(o.id, "") == v,
                                    # A colour option shows the colour, not
                                    # "Colour 3": the slot in this palette.
                                    "swatch": (
                                        _palette_of(visual)[int(v) - 1]
                                        if o.kind == "colour" and v.isdigit()
                                        else ""
                                    ),
                                }
                                for v, lab in o.values
                            ]
                        )
                    )
                ),
            }
            for o in _chart_options(visual)
        ],
        # The palette a colour option chooses from: the visual's own theme,
        # else its folder's, else the house default -- what it will draw in.
        "palette": _palette_of(visual),
        # An outlet map's frame, set on this step (see the save above).
        "frames_on_look": config.get("kind") == "outletmap",
        "focus": config.get("focus_name") or "",
        "focus_level": config.get("focus_level", ""),
        "extent": config.get("extent", "") or "state",
        "theme_mode": config.get("theme_mode", ""),
        # Falls back to the record's name, so a new visual arrives with a
        # sensible title in the box rather than an empty one.
        "title": config.get("title", "") or visual.title,
        "subtitle": config.get("subtitle", ""),
        "credit": config.get("credit", ""),
        "source_text": config.get("source_text", ""),
        "source_url": config.get("source_url", ""),
        "series_scale": config.get("series_scale", ""),
        # Only where there is a series to colour. Offering "these are a
        # scale" for a chart that draws one colour is offering a decision
        # about nothing.
        "has_series": bool((visual.spec or {}).get("roles", {}).get("series"))
        or bool(config.get("series")),
        # Who the alternative actually is, rather than the word "dataset".
        # Offering "credit the dataset owner" without saying who that is
        # asks somebody to choose a name they cannot see.
        "owners": _owner_names(visual),
    }


def _owner_names(visual):
    """The owners of the datasets this visual draws on, as names.

    Empty where nobody is recorded, in which case there is nobody to
    credit and the choice is not offered -- a chart crediting a blank is
    worse than one crediting the consortium.
    """
    from django.db import DatabaseError

    try:
        from visuals.views import _attribution

        return [
            row["owner"] or row["dataset"]
            for row in _attribution(visual)
            if row.get("owner") or row.get("dataset")
        ]
    except DatabaseError:
        return []


# --- step 3: the slice -------------------------------------------------------


def _SUBSETS():
    from visuals.corpus import SUBSETS

    return SUBSETS


def _subset_of(spec):
    from visuals.corpus import COMPLETE

    return spec.get("subset") or COMPLETE


#: The kinds that are drawn on a map and so have somewhere to be centred.
_MAP_KINDS = ("storymap", "choropleth", "points", "layermap")


def _focus_from(post, datasets, default_state=None):
    """The place a map is centred on, resolved from what somebody typed.

    "Boone" is a name; the renderer needs 29019, because that is what the
    boundary file is keyed by. The gazetteer does that here rather than
    asking an author to look up a FIPS code.

    The name is kept beside the code. Without it the box came back showing
    "29019" to somebody who typed "Boone", which reads as the field having
    been misunderstood.
    """
    from visuals.geofocus import AUTO, FocusError, frame, resolve, state_of

    typed = (post.get("focus") or "").strip()
    if not typed:
        # Cleared on purpose: an uncentred map frames itself on its data.
        # Cleared on purpose: back to following the newsrooms.
        return {
            "focus": "",
            "focus_name": "",
            "focus_level": "",
            "extent": AUTO,
            "frame": [],
        }

    if default_state is None:
        default_state = state_of(datasets)
    try:
        geoid, level = resolve(typed, post.get("focus_level", ""), default_state)
        extent = post.get("extent", AUTO) or AUTO
        counties = frame(
            geoid, level, extent, post.get("extent_custom", ""), default_state
        )
    except FocusError as exc:
        raise ValueError(str(exc)) from exc

    return {
        "focus": geoid,
        "focus_name": typed,
        "focus_level": level,
        "extent": extent,
        "frame": counties,
    }


def data_panel(visual, post=None, choices=(), files=None, actor=None):
    """Datasets and a date range. Which fields to draw comes later.

    Or, for an upload, the file: what is in it, and how to replace it.
    An upload's slice was decided by whoever made the file, so there is
    nothing here to narrow -- what this step answers is "which data",
    and for a file that is the file.
    """
    from visuals.models import CORPUS

    if visual.source_kind != CORPUS:
        return _uploaded_data_panel(visual, post, files, actor)
    if post is not None:
        picked = [s for s in post.getlist("datasets") if s]
        allowed = {d["slug"] for d in choices}
        outside = set(picked) - allowed
        if outside:
            # A slug typed into a form must not reach past the author's
            # grants, the same rule the spec's single-dataset field follows.
            raise ValueError(f"Not yours to draw on: {sorted(outside)}")
        from visuals.corpus import COMPLETE, SUBSETS, as_iso

        subset = post.get("subset", COMPLETE)
        if subset not in SUBSETS:
            raise ValueError("No such subset")
        written = {
            "spec": {
                "datasets": picked,
                # The singular key is older and `_base_queryset` still
                # filters on it, so leaving it unwritten leaves a filter
                # nothing in the flow shows -- the same shape as
                # `publisher_county`, which ANDed a county nobody could
                # see with a newsroom choice and matched nothing. It
                # follows the plural: one dataset names itself, several
                # name none.
                "dataset": picked[0] if len(picked) == 1 else "",
                "subset": subset,
                # Normalised here, where what somebody meant is still
                # known. The field is a text box -- the native date input
                # is swapped out so the browser's own picker does not
                # appear beside ours -- so a date can be typed in any
                # shape, and one typed as 03/01/2026 was stored as it
                # was, reaching the query as a string Django refuses.
                "from": as_iso(post.get("from", ""), "start"),
                "to": as_iso(post.get("to", ""), "end"),
            }
        }
        return written
    spec = visual.spec or {}
    picked = spec.get("datasets") or ([spec["dataset"]] if spec.get("dataset") else [])
    return {
        "datasets": [
            {"slug": d["slug"], "label": d["label"], "on": d["slug"] in picked}
            for d in choices
        ],
        "chosen_count": len(picked),
        # The dataset says which newsrooms; the subset says how much of
        # what they published. Two questions, two controls.
        "subsets": [
            {"id": i, "label": label, "note": note, "on": _subset_of(spec) == i}
            for i, (label, note) in _SUBSETS().items()
        ],
        "date_from": spec.get("from", ""),
        "date_to": spec.get("to", ""),
    }


# --- step 4: the newsrooms ---------------------------------------------------


#: What a missing value is called at each rung. Named per level -- "NA
#: State" over "NA County" says which field the record is short of, where
#: one word repeated says only that something is.
UNRECORDED = "\u0000unrecorded"
NA_STATE = "NA State"
NA_COUNTY = "NA County"


def _frame_from_newsrooms(publishers, visual):
    """The counties a map should paint, taken from the newsrooms chosen.

    Their own counties, not the places their stories mention: the question
    the newsroom step asks is whose coverage this is, and the answer to
    "where is this map about" is where those newsrooms are. Stories
    reaching further still plot as points on top.

    Empty selection means every newsroom in the datasets, which is a
    frame nobody drew deliberately -- so it frames itself on its data
    instead, which is what an empty focus already means.
    """
    from django.db import DatabaseError

    from explorer.models import Source
    from visuals.geofocus import COUNTY, FocusError, resolve, state_of

    if not publishers:
        return {"focus": "", "focus_name": "", "focus_level": "", "frame": []}

    state = state_of(visual.datasets or [])
    try:
        names = Source.objects.filter(id__in=publishers).values_list(
            "county", flat=True
        )
        counties = set()
        for name in names:
            if not (name or "").strip():
                continue
            try:
                geoid, _ = resolve(name, COUNTY, state)
            except FocusError:
                # A county the gazetteer does not know is left out of the
                # frame rather than taking the frame down with it.
                continue
            if geoid:
                counties.add(geoid)
        counties = sorted(counties)
    except DatabaseError:
        # A frame that cannot be worked out is not a reason to lose the
        # newsroom selection, which is what the author actually asked for.
        return {}

    return {
        "focus": "",
        "focus_name": "",
        "focus_level": "",
        "extent": "selected" if counties else "auto",
        "frame": counties,
    }


#: What the frame can be set to from the places step. Choosing counties does
#: not move the frame: which stories are drawn and how much of the state is
#: painted are two decisions, and the author makes each.
KEEP_FRAME, FRAME_AUTO, FRAME_CHOSEN, FRAME_STATE, FRAME_LISTED = (
    "keep",
    "auto",
    "chosen",
    "state",
    "listed",
)
FRAMES = (
    (KEEP_FRAME, "as it is now"),
    (FRAME_AUTO, "wherever the stories are"),
    (FRAME_CHOSEN, "the counties chosen above"),
    (FRAME_STATE, "the whole state"),
    (FRAME_LISTED, "these counties:"),
)


def _frame_for_places(post, picked, visual):
    """The map frame the places step asks for, or None to leave it alone."""
    from visuals.geofocus import (
        COUNTY,
        FocusError,
        counties_in_state,
        resolve,
        state_fips,
        state_of,
    )

    choice = post.get("frame_to") or KEEP_FRAME
    if choice == KEEP_FRAME:
        return None
    blank = {"focus": "", "focus_name": "", "focus_level": ""}
    if choice == FRAME_AUTO:
        return {**blank, "extent": "auto", "frame": []}
    if choice == FRAME_CHOSEN:
        if not picked:
            raise ValueError("Choose a county to frame the map on it.")
        return {**blank, "extent": "selected", "frame": picked}
    state = state_of(visual.datasets or []) or ""
    if choice == FRAME_STATE:
        fips = state_fips(state) if state else (picked[0][:2] if picked else "")
        if not fips:
            raise ValueError("Which state? The datasets span more than one.")
        return {**blank, "extent": "selected", "frame": sorted(counties_in_state(fips))}
    if choice == FRAME_LISTED:
        # Semicolons and new lines between counties: a comma belongs to a
        # name ("Callaway, MO").
        import re

        wanted = set()
        for piece in re.split(r"[;\n]+", post.get("frame_counties") or ""):
            piece = piece.strip()
            if not piece:
                continue
            try:
                geoid, _ = resolve(piece, COUNTY, state)
            except FocusError as exc:
                raise ValueError(str(exc)) from exc
            if not geoid:
                raise ValueError(f"{piece!r} is not a county.")
            wanted.add(geoid[:5])
        if not wanted:
            raise ValueError("Name the counties to frame, separated by semicolons.")
        return {**blank, "extent": "selected", "frame": sorted(wanted)}
    raise ValueError(f"No such frame: {choice!r}")


def places_panel(visual, post=None):
    """The counties a visual's stories are about, whoever published them.

    The newsroom step asks whose coverage this is; this asks where it is.
    A story counts when it is set in a chosen county or names one, so a
    Boone County map holds the Kansas City station's story about Columbia
    as well as the Columbia paper's. Stored as county FIPS, which is what
    the place set and the boundary file are both keyed by.
    """
    from datasets.geo import counties_in_state, county_label
    from visuals.corpus import CENTRAL_ONLY
    from visuals.geofocus import state_of

    spec, config = visual.spec or {}, visual.config or {}
    if post is not None:
        picked = sorted(
            {c.strip() for c in post.getlist("about_counties") if c.strip()}
        )
        unknown = [c for c in picked if county_label(c) == c]
        if unknown:
            raise ValueError(f"No such county: {', '.join(unknown)}")
        written = {
            "spec": {
                "about_counties": picked,
                "about_match": (
                    CENTRAL_ONLY if post.get("about_match") == CENTRAL_ONLY else ""
                ),
                "about_publishers": bool(post.get("about_publishers")) and bool(picked),
            }
        }
        if config.get("kind") in _MAP_KINDS:
            framed = _frame_for_places(post, picked, visual)
            if framed is not None:
                written["config"] = framed
        return written

    kept = set(spec.get("about_counties") or ())
    state = state_of(visual.datasets or []) or ""
    if not state and kept:
        state = county_label(sorted(kept)[0]).rsplit(",", 1)[-1].strip()
    state = state or "MO"
    return {
        "state": state,
        "frames": FRAMES,
        "counties": [
            {"fips": fips, "name": name, "on": fips in kept}
            for fips, name in counties_in_state(state)
        ],
        "kept": len(kept),
        "central_only": spec.get("about_match") == CENTRAL_ONLY,
        "with_publishers": bool(spec.get("about_publishers")),
        "is_map": config.get("kind") in _MAP_KINDS,
    }


def _newsroom_count(tree):
    """How many newsrooms the picker is offering."""
    return sum(len(rooms) for state in tree.values() for rooms in state.values())


def newsrooms_panel(visual, post=None, tree=None):
    """State, then county, then newsroom.

    An empty list means every one of them. Storing exclusions instead would
    make "all" a list that goes stale the moment a publisher is added.
    """
    if post is not None:
        spec_now = visual.spec or {}
        picked = [p for p in post.getlist("publishers") if p]
        # Everything ticked is not a filter. Storing all of them made the
        # selection a snapshot that goes stale the moment a newsroom is
        # added -- and one such spec holds 942 publishers across four
        # states, which is every newsroom that existed on the day the box
        # was ticked and no statement about what the visual is for.
        if tree is not None and len(picked) >= _newsroom_count(tree):
            picked = []
        # What kind of newsroom, and how often it publishes. Kept as the
        # kinds themselves rather than as the spellings they cover, so a
        # record written tomorrow with a spelling nobody has used yet is
        # inside a filter that asks for every radio station -- and so the
        # inconsistent spelling stays visible as something to fix rather
        # than being frozen into every spec that filtered around it.
        kinds = [k for k in post.getlist("kind") if k]
        frequencies = [f for f in post.getlist("frequency") if f]
        written = {
            "spec": {
                "publishers": picked,
                "publisher_kinds": kinds,
                "publisher_frequencies": frequencies,
                # Two older keys naming the same thing, from before this
                # step existed. Nothing in the flow shows them, so nobody
                # could see that a map filtered to Jackson's newsrooms
                # also carried `publisher_county: Boone` -- and the two
                # AND together to nothing. Choosing newsrooms is the one
                # way to choose newsrooms.
                "publisher_county": "",
                "publisher_city": "",
            }
        }
        # Choosing newsrooms is choosing where the map is about. Asking
        # again, in a different step, was a second way to say the same
        # thing -- and the two could disagree, which is how a copy of the
        # Boone map retargeted at Jackson ended up framed on Adair and
        # drawing nothing.
        #
        # Skipped where somebody has typed a place on purpose: an override
        # that the next newsroom change silently undid would be worse than
        # no override.
        config = visual.config or {}
        if config.get("kind") in _MAP_KINDS:
            # The frame follows whichever of the two the author just
            # changed. Both are on this page and either may decide it, so
            # what settles it is which one was touched -- not which is
            # non-empty, because the focus box is rendered holding the
            # focus already stored and therefore posts one back on every
            # save. Reading that as somebody typing meant a map that had
            # ever been focused could never be re-framed by choosing
            # different newsrooms again: a copy of the Boone map, pointed
            # at St. Louis, kept `focus_name: jackson` from the county
            # before that -- and the box responsible sits inside a fold
            # that is only open when it is already set.
            #
            # Typing is saying something the box did not already say,
            # which is how the fields step tells a facet somebody opened
            # from one they never touched.
            #
            # Keeping a typed place across a newsroom change is still
            # sayable, and takes saying: the change clears it, and typing
            # it again then differs from what is stored.
            typed = (post.get("focus") or "").strip()
            before = (config.get("focus_name") or config.get("focus") or "").strip()
            moved = sorted(picked) != sorted(spec_now.get("publishers") or [])
            if typed == before and moved:
                typed = ""
            written["config"] = (
                # `visual.datasets` -- the frozen list -- not
                # `spec["datasets"]`. The two are different: the spec's is
                # what the data step last wrote, and this one is what the
                # visual is actually wired to. Reading the wrong one left
                # the state empty, so "Jackson" could not be resolved and
                # the step refused a save it should have made.
                _focus_from(post, visual.datasets or [])
                if typed
                else _frame_from_newsrooms(picked, visual)
            )
        return written
    spec = visual.spec or {}
    kept = set(spec.get("publishers") or ())
    states = []
    # The sentinel sorts before every real name; a row for what is
    # missing belongs after the places that are not.
    for code in sorted(tree or {}, key=lambda c: (c == UNRECORDED, c)):
        counties = []
        for county in sorted(tree[code], key=lambda c: (c == UNRECORDED, c)):
            county_label = NA_COUNTY if county == UNRECORDED else county
            rooms = tree[code][county]
            counties.append(
                {
                    "name": county_label,
                    # No counts. Article totals per newsroom are an
                    # aggregate over the corpus and arrive after the step
                    # has drawn, filled in by the page and rolled up into
                    # the county there -- so nothing here adds them, and
                    # nothing here waits for them.
                    "rooms": [
                        {
                            "id": r["id"],
                            "name": r["name"],
                            "on": not kept or r["id"] in kept,
                        }
                        for r in rooms
                    ],
                }
            )
        states.append(
            {
                "code": code,
                # MO is stored; Missouri is read. A record carrying no state
                # says which field it is short of, rather than one word that
                # says only that something is absent.
                "label": (
                    NA_STATE if code == UNRECORDED else (state_name(code) or code)
                ),
                "unrecorded": code == UNRECORDED,
                "counties": counties,
                "rooms": sum(len(c["rooms"]) for c in counties),
            }
        )
    total = sum(s["rooms"] for s in states)
    config = visual.config or {}
    # Counted over the same sources the tree is built from, so what the
    # filter offers is what this visual can actually reach. A kind nobody
    # in scope is recorded as is not offered at all.
    from visuals.corpus import publisher_facet
    from visuals.services import scopes_of

    scopes = scopes_of(visual)
    return {
        "states": states,
        "kept": len(kept) or total,
        "total": total,
        "kinds": publisher_facet(
            "publisher_type", scopes, spec.get("publisher_kinds") or ()
        ),
        "frequencies": publisher_facet(
            "publisher_frequency", scopes, spec.get("publisher_frequencies") or ()
        ),
        # The override, shown only where there is a map to frame.
        "is_map": config.get("kind") in _MAP_KINDS,
        "focus": config.get("focus_name") or config.get("focus", ""),
        "focus_level": config.get("focus_level", ""),
        "extent": config.get("extent", "auto"),
    }


# --- step 5: the fields ------------------------------------------------------
#
# This is where the pivot is decided, which the first prototype assumed had
# already happened. A role offers the variables whose type fits it, and once
# one is chosen its values can be narrowed.


#: Every slot any chart kind names a column with. The fields step writes
#: all of them on every save, because a slot left alone is one the last
#: chart type filled in and this one does not draw.
_EVERY_SLOT = tuple(
    sorted(
        {role.id for chart in BY_ID.values() for role in chart.roles}
        # Not roles any more, but still columns the renderer reads: a dot
        # map takes a place and is given its coordinates, and a
        # choropleth may carry a dot layer on top.
        | {"lat", "lon"}
    )
)


def unmapped_fields(visual):
    """What a chart still needs before it can draw, as a phrase, or None.

    Required roles only. An optional role reported as missing says the
    preview is waiting for something it is not waiting for -- a bar draws
    perfectly well without a series -- and once publishing asks this
    question too, saying so would refuse a chart that is finished.

    A table has no roles and needs columns instead, which the sentence at
    the top of the page never mentions: it says what a visual is *of*,
    and columns are not one of those things. Nothing else would notice an
    empty one, so an embed of it would render a table of nothing.
    """
    config, spec = visual.config or {}, visual.spec or {}
    chart = BY_ID.get(config.get("kind", ""))
    if chart is None:
        return None
    if _picks_columns(chart):
        return None if (spec.get("dimensions") or []) else "columns to show"
    picked = spec.get("roles") or {}
    wanted = [r.label.lower() for r in chart.roles if r.needs and not picked.get(r.id)]
    if not wanted:
        return None
    if len(wanted) == 1:
        return f"a {wanted[0]} field"
    return ", ".join(wanted[:-1]) + f" and {wanted[-1]} fields"


def _uploaded_data_panel(visual, post=None, files=None, actor=None):
    """The file behind an uploaded visual, and the shape of it.

    Replacing it is a new version rather than an edit: the rows are the
    snapshot, so a corrected file is the next answer to the same question
    and `?v=` keeps serving the one somebody has already cited.
    """
    from visuals.builder import BuilderError, parse_upload
    from visuals.models import REGISTRY, STORIES
    from visuals.services import record_snapshot, refresh_snapshot

    if visual.source_kind in (STORIES, REGISTRY):
        # The list is edited on its own pages; here it is only re-read,
        # so a story added since the last visit is in the table.
        if post is not None:
            refresh_snapshot(visual, actor)
            return {}
        latest = visual.snapshots.order_by("-version").first()
        return {
            "stories": visual.source_kind == STORIES,
            "registry": visual.source_kind == REGISTRY,
            "rows": len(latest.data) if latest and isinstance(latest.data, list) else 0,
            "taken": latest.created_at if latest else None,
            "columns": variables(visual),
        }

    if post is not None:
        upload = (files or {}).get("file")
        if upload is None:
            # Saving without choosing a file is not an error: somebody
            # pressed Update to redraw, and the file they have is fine.
            return {}
        try:
            rows = parse_upload(upload)
        except BuilderError as exc:
            raise ValueError(str(exc)) from exc
        record_snapshot(visual, actor, rows, note=f"uploaded {upload.name}")
        return {}

    latest = visual.snapshots.order_by("-version").first()
    rows = latest.data if latest else []
    columns = variables(visual)
    return {
        "uploaded": True,
        "rows": len(rows) if isinstance(rows, list) else 0,
        "taken": latest.created_at if latest else None,
        "version": latest.version if latest else None,
        # Named and typed, because the type is what decides which charts
        # this file can draw and somebody should be able to see that it
        # read the column the way they meant.
        "columns": columns,
    }


#: How many of the left-hand thing to draw. A share as well as a count,
#: because "the top 10%" stays a tenth as the corpus grows where a fixed
#: twenty slowly becomes a smaller slice of a longer list.
TOP_CHOICES = (
    ("0", "All of them"),
    ("10", "Top 10"),
    ("20", "Top 20"),
    ("50", "Top 50"),
    ("10%", "Top 10%"),
    ("25%", "Top 25%"),
)


def _limited_by(chart, spec):
    """The role whose values the limit counts, and what to call them.

    The number names one column and nothing else. A sankey shows a
    relationship between two things, and "the top ten" is a statement
    about one of them -- the publishers, not the pairings and not the
    counties -- so the control says which, in the name of the field
    somebody chose.

    The first slot, because that is the left-hand column: `from` on a
    flow chart, `x` on a bar. The other end is not limited; where it has
    too many to draw, the chart gathers the tail and says so.
    """
    from visuals.corpus import DIMENSIONS

    roles = spec.get("roles") or {}
    for role in chart.roles:
        if not role.needs:
            continue
        chosen = roles.get(role.id)
        if not chosen or chosen not in DIMENSIONS:
            continue
        return role, DIMENSIONS[chosen]["label"]
    return None, ""


def _column_order(spec):
    """A table's columns in the order shown: saved, or Rows then Values."""
    if spec.get("columns"):
        return list(spec["columns"])
    measures = spec.get("measures") or [spec.get("measure") or "articles"]
    return list(spec.get("dimensions") or []) + list(measures)


def _ordered_slots(chosen, options, only=None):
    """One select per chosen item, in its order, plus one blank to add more.

    Each carries the whole option list grouped as the other selects group
    it, with its own choice marked, so a slot can be changed to anything
    and the blank one can become a new row or value.
    """
    slots = []
    numbers = {v["id"] for v in options if v.get("measure")}
    for position, picked in enumerate(list(chosen) + [""], start=1):
        marked = [dict(v, on=v["id"] == picked) for v in options]
        slots.append(
            {
                "position": position,
                "chosen": picked,
                "groups": in_groups(marked),
                # A Row can be narrowed to some of its values -- one Source
                # and everybody who republished it. A count cannot.
                "filters": bool(picked) and picked not in numbers,
                "kept": (only or {}).get(picked) or [],
            }
        )
    return slots


def _picks_columns(chart):
    """Whether this kind groups by whatever is ticked.

    A chart with roles fills them; a story map has neither because its
    two layers come out of the enrichment whole. What is left is a table,
    which is the rows themselves and so groups by anything -- and had no
    way to say so at all, which meant the pivot refused it for having no
    dimensions and a table could not be built.
    """
    from visuals.services import (
        FIGURE_KINDS,
        OUTLET_MAP_KIND,
        OWNERSHIP_KIND,
        STORY_MAP_KIND,
        SWIPE_MAP_KIND,
    )

    return not chart.roles and chart.id not in (
        STORY_MAP_KIND,
        OUTLET_MAP_KIND,
        OWNERSHIP_KIND,
        "layermap",
        SWIPE_MAP_KIND,
        *FIGURE_KINDS,
    )


def _variables():
    """Every dimension and measure a pivot can use, with what it holds."""
    from visuals.corpus import DIMENSIONS, GROUP_OF, MEASURES

    kinds = {
        "month": "date",
        "year": "date",
        "geo_state": "geo",
        "geo_county": "geo",
        "geo_place": "geo",
    }
    # Facet-only dimensions are left out: they narrow a chart, they are not
    # a chart. "Which model ran" is a question about a slice of the corpus,
    # not a story about local news, and a reader who came for the
    # journalism should not be shown a bar chart of our pipeline.
    out = [
        {
            "id": k,
            "label": v["label"],
            "kind": kinds.get(k, "text"),
            "measure": False,
            "internal": bool(v.get("internal")),
            "row_level": bool(v.get("row_level")),
            "group": GROUP_OF.get(k, "other"),
        }
        for k, v in DIMENSIONS.items()
        if not v.get("facet_only")
    ]
    out += [
        {
            "id": k,
            "label": v["label"],
            "kind": "number",
            "measure": True,
            "internal": bool(v.get("internal")),
            "group": "counts",
        }
        for k, v in MEASURES.items()
    ]
    return out


VARIABLES = None


def _uploaded_columns(visual):
    """The columns of an uploaded file, typed from what is in them.

    An upload has no dimensions and measures because it has no pivot:
    what a chart draws from it are the file's own columns, so those are
    the variables. Id and label are both the header, because the rows are
    keyed by it and a reader of the file already calls it that.

    Typed by `column_types`, which is what the chart picker reads. Two
    inferences would be two answers to "what is this column", and the
    picker would grey out a chart the fields step could fill -- which is
    exactly what a census table hit: its FIPS column parses as an
    integer, so one of them called it a number and the other geography.
    """
    from visuals.types import NUMBER, column_types

    latest = visual.snapshots.order_by("-version").first()
    rows = latest.data if latest else None
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return []
    return [
        {
            "id": name,
            "label": name,
            "kind": kind,
            # A code is not a quantity. Averaging FIPS codes is
            # arithmetic on names, and offering that as a measure
            # invites it.
            "measure": kind == NUMBER,
        }
        for name, kind in column_types(rows).items()
    ]


def variables(visual=None):
    """What this visual's chart can be built from.

    A corpus visual draws through a pivot, so its variables are the
    pivot's dimensions and measures -- the same list for every such
    visual, which is why it is worked out once. An upload has no pivot:
    what it draws are the columns of the file, which are its own.
    """
    from visuals.models import INLINE, REGISTRY, STORIES

    if visual is not None and visual.source_kind in (INLINE, STORIES, REGISTRY):
        return _uploaded_columns(visual)
    global VARIABLES
    if VARIABLES is None:
        VARIABLES = _variables()
    # Internal fields belong in a table and nowhere else. A table is how
    # data is taken out -- read as rows, exported as a CSV -- where a chart
    # is a claim made to a reader, and "cost, by need" drawn as bars is a
    # claim about our spending dressed as one about local news.
    #
    # Left out of the picker rather than offered and refused later: a
    # choice that cannot be used is worse than one that was never there.
    if _draws_a_table(visual):
        return VARIABLES
    # A bar chart of headlines is one bar per story, and a chart of body
    # text is not a thing. Same reasoning as the internal fields above:
    # left out of the picker rather than offered and refused later.
    return [v for v in VARIABLES if not v.get("internal") and not v.get("row_level")]


def _draws_a_table(visual):
    """Whether this visual is a table rather than a chart."""
    return bool(visual is not None and (visual.config or {}).get("kind") == "table")


def in_groups(options):
    """Options arranged into the families they answer within.

    A reader choosing between "where a story is set" and "everywhere it
    mentions" cannot tell them apart from a list; side by side under one
    heading, the choice is the difference between them.
    """
    from visuals.corpus import GROUPS

    order = [g[0] for g in GROUPS] + ["counts", "other"]
    names = dict(GROUPS) | {"counts": "Counts", "other": "Other"}
    held = {}
    for option in options:
        held.setdefault(option.get("group") or "other", []).append(option)
    return [
        {"id": key, "label": names.get(key, key), "options": held[key]}
        for key in order
        if held.get(key)
    ]


def _plainly(role):
    """What a slot takes, in the words the gallery uses."""
    from visuals.types import _PLAIN

    words = [_PLAIN.get(a, a) for a in role.accepts]
    if len(words) == 1:
        return words[0]
    return " or ".join([", ".join(words[:-1]), words[-1]])


def _values_for(visual, dim_key, kept, user=None):
    """[(value, count, kept)] for a chosen dimension, or [].

    Narrowed by the spec already built, so what is offered is present in
    the author's slice: offering a county with no articles invites a filter
    that empties the chart. Failures are swallowed -- a facet that cannot
    be counted should leave the picker working, not take the page down.

    A visual is wired to its datasets when the data step saves, and until
    then `scopes_of` is empty, which narrows to nothing. An author part way
    through building sees the values they may read rather than none at all;
    what the visual is finally wired to still decides what it draws.
    """
    if not dim_key or any(
        v["id"] == dim_key and v["measure"] for v in variables(visual)
    ):
        return []
    from django.db import DatabaseError

    from visuals.corpus import CorpusSpecError, values_of
    from visuals.services import scopes_of

    scopes = scopes_of(visual)
    if not scopes and user is not None:
        from accounts.privileges import READ
        from explorer.scoping import scopes_for

        scopes = scopes_for(user, READ)

    try:
        rows = values_of(dim_key, visual.spec or {}, scopes)
    except (CorpusSpecError, DatabaseError):
        return []
    return [
        {"value": value, "count": count, "on": not kept or value in kept}
        for value, count in rows
    ]


def field_panel(visual, post=None, user=None):
    config, spec = visual.config or {}, visual.spec or {}
    chart = BY_ID.get(config.get("kind", ""))
    if post is not None:
        if chart is None:
            raise ValueError("Pick a chart type first")
        known = {v["id"] for v in variables(visual)}
        roles, dimensions, measure, measures, order = {}, [], "", [], []
        if _picks_columns(chart):
            # A table is the rows themselves, so it groups by whatever
            # somebody ticks rather than by filling slots with meanings a
            # table does not have. The pivot takes a list of dimensions,
            # which is what this is.
            columns = {v["id"] for v in variables(visual) if not v["measure"]}
            numbers = {v["id"] for v in variables(visual) if v["measure"]}
            # ROWS IN THE ORDER CHOSEN. The first row is the outermost group
            # and each after it nests inside the one before, so the order is
            # the meaning. Checkboxes post in the order they sit on the page,
            # which is why Owner could never come before Newsroom; positional
            # selects post in the order somebody set them. `columns` is still
            # read, so a form or a caller from before this keeps working.
            #
            # ONE LIST, IN COLUMN ORDER. A value is a column like any other and
            # sits where it is put -- Owner, Unique bylines, Newsroom, Articles
            # -- so the numbered selects offer both kinds. The Rows among them
            # still nest in the order they appear; the Values go where they
            # were placed. A form from before this posts `row` and `value`
            # separately, and reads as Rows then Values, which is what it drew.
            if post.getlist("column"):
                asked = [c.strip() for c in post.getlist("column") if c.strip()]
                for c in asked:
                    if c not in columns and c not in numbers:
                        raise ValueError(f"No such column: {c}")
            else:
                rows_asked = post.getlist("row") or post.getlist("columns")
                wanted = post.getlist("value") or [post.get("measure", "")]
                wanted = [m.strip() for m in wanted if m and m.strip()]
                for m in wanted:
                    if m not in numbers:
                        raise ValueError(f"No such value: {m}")
                asked = [c for c in rows_asked if c and c in columns] + wanted
            asked = list(dict.fromkeys(asked))
            dimensions = [c for c in asked if c in columns]
            if not dimensions:
                raise ValueError("Pick at least one row")
            measures = [c for c in asked if c in numbers]
            measure = measures[0] if measures else ""
            order = asked if measures else asked + ["articles"]
        for role in chart.roles:
            picked = post.get(f"role-{role.id}", "").strip()
            if not picked:
                continue
            if picked not in known:
                raise ValueError(f"No such variable: {picked}")
            roles[role.id] = picked
            if any(v["id"] == picked and v["measure"] for v in variables(visual)):
                measure = picked
            elif picked not in dimensions:
                dimensions.append(picked)
        only = {}
        for key, values in post.lists():
            if not key.startswith("only-"):
                continue
            kept = [v for v in values if v]
            dim = key[5:]
            # Every value ticked is not a filter. Storing them all would go
            # stale the moment one is added, which is why the newsroom step
            # stores nothing for "all" either.
            #
            # Counting how many there are is the expensive part, so it runs
            # only when the answer can differ from what is already stored.
            # A save that never opened this facet posts the stored set back
            # verbatim, and re-deciding it would mean re-counting the
            # corpus to reach the same conclusion.
            # `or` short-circuits, so an unchanged set never reaches the
            # count.
            stored = (spec.get("only") or {}).get(dim) or []
            if kept and (
                sorted(kept) == sorted(stored)
                or len(kept) < len(_values_for(visual, dim, [], user))
            ):
                only[dim] = kept
        # What the renderer draws. `roles` name variables by id; the
        # pivot emits its columns under their display labels, and the
        # renderer is given column names. Writing only the roles left
        # every chart built here with its fields chosen and no idea which
        # columns they were, so nothing drew -- and the charts that do
        # draw in production got these keys from the settings page,
        # before the walk existed.
        #
        # A role left empty clears its column, or removing a series would
        # leave the renderer drawing one that is no longer in the rows.
        by_id = {v["id"]: v for v in variables(visual)}
        # Every column any kind can name, not just this one's: changing
        # from a chord to a bar has to leave no `from` behind, or the
        # renderer draws a column the rows no longer carry.
        columns = dict.fromkeys(_EVERY_SLOT, "")
        for role in chart.roles:
            columns[role.id] = by_id.get(roles.get(role.id), {}).get("label", "")
        # A place brings its coordinates with it. The pivot writes the
        # centroid of a geo dimension beside it, so a chart plotting
        # places is told where they are without anybody choosing a
        # latitude -- which was never choosable anyway, a pivot having
        # one measure to give and a dot needing two numbers.
        from visuals.corpus import LAT_LABEL, LON_LABEL

        placed = any(
            by_id.get(chosen, {}).get("kind") == "geo"
            for slot, chosen in roles.items()
            if slot == "place"
        )
        columns["lat"] = LAT_LABEL if placed else ""
        columns["lon"] = LON_LABEL if placed else ""
        # How many relationships to draw, ranked by the amount that
        # makes them. One number for the chart rather than one per
        # field: narrowing each end separately intersects in a way
        # nobody can predict, and neither end is what a flow chart is
        # about.
        #
        # A different question from the ticked values beside it: "the ten
        # biggest" stays true as the corpus grows, where a list of ten
        # names is a decision about the ten that were biggest the day
        # somebody ticked them.
        asked = str(post.get("top") or "").strip()
        if asked.endswith("%") and asked[:-1].isdigit() and int(asked[:-1]) > 0:
            top = asked
        elif asked.isdigit() and int(asked) > 0:
            top = int(asked)
        else:
            top = 0
        return {
            "spec": {
                "roles": roles,
                "dimensions": dimensions,
                "measure": measure or "articles",
                # Every value, in order; `measure` is the first, kept because
                # every other path reads that one key.
                "measures": measures or [measure or "articles"],
                # The table's columns, Rows and Values together, in the order
                # they are shown. Absent for a chart, whose roles place things.
                "columns": order,
                "only": only,
                "top": top,
            },
            "config": columns,
        }

    if chart is None:
        return {"chart": None, "roles": [], "columns": []}
    if _picks_columns(chart):
        chosen = spec.get("dimensions") or []
        return {
            "chart": chart,
            "roles": [],
            # Every dimension, with what is ticked already ticked. No
            # counts beside them: that is one aggregate over the corpus
            # per row, for a list somebody is reading rather than
            # narrowing, and it is what took this step to 65 seconds.
            "columns": [
                dict(v, on=v["id"] in chosen)
                for v in variables(visual)
                if not v["measure"]
            ],
            "column_groups": in_groups(
                [
                    dict(v, on=v["id"] in chosen)
                    for v in variables(visual)
                    if not v["measure"]
                ]
            ),
            "measures": [
                dict(v, on=v["id"] == (spec.get("measure") or "articles"))
                for v in variables(visual)
                if v["measure"]
            ],
            # One select per row, in order, and one blank more to add
            # another. A select holds its place on the page, so the order
            # they are set is the order they post.
            "slots": _ordered_slots(
                _column_order(spec), variables(visual), spec.get("only")
            ),
        }
    picked = spec.get("roles") or {}
    only = spec.get("only") or {}
    slots = []
    for role in chart.roles:
        fits = [v for v in variables(visual) if v["kind"] in role.accepts]
        chosen = picked.get(role.id, "")
        kept = only.get(chosen, [])
        slots.append(
            {
                "id": role.id,
                "label": role.label,
                # "a category or a date", not "text, date". The gallery
                # already says it this way; the panel said it the other.
                "accepts": _plainly(role),
                "optional": not role.needs,
                "options": [dict(v, on=v["id"] == chosen) for v in fits],
                "groups": in_groups([dict(v, on=v["id"] == chosen) for v in fits]),
                "chosen": chosen,
                "kept": kept,
                # Not fetched here. Listing every value of a dimension with
                # its count is an aggregate over the whole corpus, one per
                # role, and it took this step to 65 seconds -- to fill a
                # disclosure that starts closed. The step draws with what
                # the spec already knows, and the list arrives when
                # somebody opens it.
                #
                # `kept` is what survives without it: those are stored on
                # the visual, so a save that never opened the facet posts
                # them back unchanged.
                "values": [],
            }
        )
    # Named, not lettered: "From and To" is what the slots above are
    # called, where "from and to" reads as a fragment of the code.
    pair_note = ""
    if chart.pairs:
        first, second = (
            next(r.label for r in chart.roles if r.id == p) for p in chart.pairs
        )
        pair_note = (
            f"{first} and {second} must come from the same set of values \u2014 "
            f"a {chart.label.lower()} compares a vocabulary with itself."
        )
    from visuals.corpus import DIMENSIONS, measure_label_for

    # Dimensions that narrow a chart without being one. They have no role,
    # so they are listed on their own rather than beside a slot -- and they
    # are offered whatever the chart type is, since narrowing by which model
    # ran means the same thing on every one of them.
    narrows = [
        {
            "id": key,
            "label": value["label"],
            "kept": only.get(key, []),
            "note": value.get("note", ""),
        }
        for key, value in DIMENSIONS.items()
        if value.get("facet_only")
    ]

    return {
        "chart": chart,
        "roles": slots,
        "narrows": narrows,
        "columns": [],
        "column_groups": [],
        "pairs": chart.pairs,
        "pair_note": pair_note,
        # As stored: a number, or a share ending in "%".
        "top": str(spec.get("top") or 0),
        "tops": TOP_CHOICES,
        # What the number counts, named as the field somebody chose.
        # "Top ten pairings" was a number about neither column; this is a
        # number about the left one.
        "top_of": _limited_by(chart, spec)[1],
        "measure_label": measure_label_for(spec.get("measure") or "articles"),
    }


# --- step 6: publishing, and the code somebody pastes ------------------------


def publish_panel(visual, post=None, actor=None):
    """Publish or withdraw, and hand over the embed.

    The snippet lived on the advanced-settings page, which is not where
    anybody looks for it: that page is where a visual's plumbing is
    changed, and this is where its work is finished.
    """
    from visuals.embed import snippet
    from visuals.models import Visual
    from visuals.sentence import is_complete

    if post is not None:
        from visuals.services import publish, unpublish

        wanted = post.get("do", "")
        if wanted == "publish":
            # Snapshot what the visual says now, then pin that. A version
            # is a snapshot of the decisions taken up to the moment of
            # publishing, and `publish` on its own pins whatever snapshot
            # already existed -- so the second publish re-pinned the
            # first one and every change made after a visual went live
            # stayed invisible to everybody reading it.
            #
            # Not for an upload, where the rows are the snapshot and
            # there is no source to run.
            from visuals.models import INLINE
            from visuals.services import refresh_snapshot

            if visual.source_kind != INLINE:
                refresh_snapshot(visual, actor)
            publish(visual, actor)
        elif wanted == "unpublish":
            unpublish(visual, actor)
        elif wanted == "freshness":
            # Reachable only from the Django admin until now, which is
            # the same as unreachable: the person who builds a visual
            # does not go to /admin/ to finish it, and the two settings
            # that decide whether a reader sees current numbers were the
            # two they could not see.
            #
            # Checkboxes rather than buttons: these are states the visual
            # is in, and the page says underneath what each one means.
            from audit.models import AuditLogEntry

            before = {
                "keep_updated": visual.keep_updated,
                "allow_live": visual.allow_live,
            }
            visual.keep_updated = bool(post.get("keep_updated"))
            visual.allow_live = bool(post.get("allow_live"))
            after = {
                "keep_updated": visual.keep_updated,
                "allow_live": visual.allow_live,
            }
            if after != before:
                visual.save(update_fields=["keep_updated", "allow_live", "updated_at"])
                # Audited like publishing, because it is the same kind of
                # fact: it changes what a public URL will serve, and when.
                AuditLogEntry.objects.create(
                    actor=actor,
                    action="visual:freshness",
                    target_table="visuals",
                    target_ids=[visual.slug],
                    before=before,
                    after=after,
                    reason=f"freshness settings for {visual.slug}",
                )
        else:
            raise ValueError("Publish, unpublish, or set freshness")
        # `publish` writes the visual itself, so nothing is returned for
        # the step machinery to write on top of it.
        return {}

    snapshot = visual.snapshots.order_by("-version").first()
    pinned_version = (
        visual.pinned_snapshot.version if visual.pinned_snapshot_id else None
    )
    # Said before the button is pressed, not after. "Cannot publish" as the
    # answer to a click is a worse version of the same sentence: by then the
    # author has decided they are finished.
    from visuals.corpus import internal_fields

    blocked = internal_fields(visual.spec)

    return {
        "published": visual.status == Visual.PUBLISHED,
        "blocked": blocked,
        "snippet": snippet(visual),
        # One per choice, so picking a theme is not a round trip. The
        # embed follows the reader unless it is told not to, and inside
        # somebody else's article it usually should be told: a light page
        # on a reader's dark laptop got a dark chart in the middle of it.
        # Which version an embed asks for, and therefore whether it
        # moves. Without `?v=` it serves whatever is published, so
        # publishing again changes the chart in somebody else's article.
        # With one it serves that snapshot for good. Both are wanted --
        # a live dashboard and a chart cited in a piece are different
        # promises -- and only the first was reachable, because nothing
        # offered to write the version into the snippet.
        "pinned_version": pinned_version,
        "snippets": {
            # "match" carries no theme and lets the snippet inherit what
            # the visual was built as. It was missing, so all three
            # choices here OVERRODE the chart -- "auto" included, which
            # passes an empty theme to force following the reader. There
            # was no way to paste a snippet that simply obeyed the
            # setting on the Look step, and since that step's setting did
            # not reach the public page either, the chart's own answer
            # was unreachable from both directions.
            #
            # Each once more with "|off", for a page that prints its own
            # figure title and source.
            f"{name}|{promise}{suffix}": snippet(
                visual, theme=theme, version=version, headline=headline
            )
            for name, theme in (
                ("match", None),
                ("auto", ""),
                ("light", "light"),
                ("dark", "dark"),
            )
            for promise, version in (("latest", None), ("pinned", pinned_version))
            for suffix, headline in (("", True), ("|off", False))
        },
        # What this SNIPPET does, which starts at inheriting. Not the
        # visual's own setting: that one belongs to the Look step, and
        # showing it here as though this control set it is what made two
        # controls read as one.
        "theme_mode": "match",
        "pinned": visual.pinned_snapshot,
        "latest": snapshot,
        # The two settings that decide whether a reader sees current
        # numbers. Rendered here rather than only in the Django admin:
        # they decide what a public URL serves, and the person deciding
        # that is the one on this page.
        "keep_updated": visual.keep_updated,
        "allow_live": visual.allow_live,
        # Publishing an empty visual produces an embed that renders
        # nothing, which is worse on somebody's page than not existing.
        # But having no snapshot is not that: it is what everything is
        # until the first publish, and `publish` takes one when there is
        # none. Reading it as empty meant this step could only publish
        # what had been published already, and the visuals that got past
        # it did so through the refresh on the settings page, from before
        # publishing lived here.
        #
        # What is being asked is whether the visual can draw, which is
        # the same question the sentence at the top of the page answers
        # and the preview beside it has already acted on.
        "ready": snapshot is not None
        or (is_complete(visual) and not unmapped_fields(visual)),
    }


def layers_panel(visual, post=None):
    """The Census layers a layered map carries, and its base layers.

    Up to `MAX_LAYERS` measures from the registry, at county or tract level;
    a share may be shown as a percent or a count. At tract level only the
    measures that hold there are offered (docs/LAYERED_MAP.md).
    """
    from visuals import census
    from visuals.layermap import DERIVED, MAX_LAYERS, layers_of, level_of, shows

    config = visual.config or {}
    if post is not None:
        level = post.get("layer_level") or "county"
        if level not in census.LEVELS:
            raise ValueError("Geography is county or tract")
        picked = [k for k in post.getlist("layer") if k]
        unknown = [k for k in picked if k not in census.BY_KEY and k not in DERIVED]
        if unknown:
            raise ValueError(f"No such measure: {', '.join(unknown)}")
        if len(picked) > MAX_LAYERS:
            raise ValueError(
                f"At most {MAX_LAYERS} layers on one map; {len(picked)} chosen"
            )
        county_only = [
            (census.BY_KEY.get(k) or DERIVED[k])["label"]
            for k in picked
            if level == "tract" and not (census.BY_KEY.get(k) or DERIVED[k])["tract"]
        ]
        if county_only:
            raise ValueError("Offered by county only: " + ", ".join(county_only))
        return {
            "config": {
                "layer_level": level,
                "layers": [
                    {
                        "variable": k,
                        "as": "value" if post.get(f"as_{k}") == "value" else "",
                    }
                    for k in picked
                ],
                "base_points": bool(post.get("base_points")),
                "base_coverage": bool(post.get("base_coverage")),
            }
        }

    chosen = {layer["variable"]: layer for layer in layers_of(config)}
    groups = []
    for v in [*census.VARIABLES, *DERIVED.values()]:
        group = next((g for g in groups if g["name"] == v["group"]), None)
        if group is None:
            group = {"name": v["group"], "variables": []}
            groups.append(group)
        group["variables"].append(
            {
                "key": v["key"],
                "label": v["label"],
                "share": v["kind"] == "share",
                "tract": v["tract"],
                "on": v["key"] in chosen,
                "as_value": chosen.get(v["key"], {}).get("as") == "value",
                "note": v.get("note", ""),
            }
        )
    return {
        "level": level_of(config),
        "groups": groups,
        "picked": len(chosen),
        "max": MAX_LAYERS,
        "base_points": shows(config, "points"),
        "base_coverage": shows(config, "coverage"),
        "year": census.YEAR,
    }
