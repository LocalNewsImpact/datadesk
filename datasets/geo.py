"""GEOID rollups (SCOPE.md §2.5 geography).

A place GEOID is state(2) + place(5) and carries no county code, but the
Census publishes a place-to-county crosswalk, so the county is a lookup
rather than a slice. `datasets/data/place_to_county.json` is that file
(national_place_by_county2020), mapping each place GEOID to its primary
county and how many counties it touches — 4.1% of places straddle more
than one, and those are assigned to the first county the Census lists.
"""

import csv
import json
import re
from pathlib import Path

_DATA = Path(__file__).resolve().parent / "data" / "place_to_county.json"
_crosswalk = None


def _load():
    global _crosswalk
    if _crosswalk is None:
        with open(_DATA) as fh:
            _crosswalk = json.load(fh)
    return _crosswalk


def county_for_place(place_geoid):
    """(county_fips, county_count) for a place GEOID, or (None, 0)."""
    entry = _load().get((place_geoid or "").strip())
    return (entry[0], entry[1]) if entry else (None, 0)


def codes_in_counties(counties):
    """Every coding that lies in these counties and has a code of its own.

    The counties themselves, and each place whose primary county is one of
    them -- a place GEOID carries no county, so the crosswalk is read
    backwards. Tracts and blocks carry their county as a prefix and are
    matched by it, not listed here. A place straddling two counties counts
    in the one the Census lists first, the same rule every rollup uses.
    """
    wanted = {str(c).strip() for c in counties or () if str(c).strip()}
    places = {p for p, entry in _load().items() if entry[0] in wanted}
    return sorted(wanted | places)


def to_county(geoid, level):
    """County FIPS for any point coding, or None where undecidable.

    county/tract/block GEOIDs begin with state+county; place GEOIDs go
    through the crosswalk; a state coding has no county.
    """
    if not geoid:
        return None
    if level in ("county", "tract", "block"):
        return geoid[:5] if len(geoid) >= 5 else None
    if level == "place":
        return county_for_place(geoid)[0]
    return None


_by_geoid = None


def county_label(fips):
    """ "Jackson, MO" for a county FIPS, or the code where it is unknown.

    A chart labelled 29095 is a chart nobody can read. The state rides
    along because county names repeat across state lines -- there is a
    Jackson in twenty-odd of them -- and a flow diagram gives no other
    clue which one it means.
    """
    global _by_geoid
    if _by_geoid is None:
        _by_geoid = {}
        with open(_COUNTIES, newline="") as fh:
            for row in csv.DictReader(fh):
                _by_geoid[row["GEOID"]] = (
                    _COUNTY_SUFFIX.sub("", row["NAME"]).strip(),
                    row["USPS"],
                )
    found = _by_geoid.get(str(fips or "").strip())
    return f"{found[0]}, {found[1]}" if found else str(fips or "")


def counties_in_state(usps):
    """[(county FIPS, name)] for one state, by name: "Boone", not
    "Boone County"."""
    county_label("")  # loads the table
    usps = (usps or "").strip().upper()
    found = [(fips, name) for fips, (name, st) in _by_geoid.items() if st == usps]
    return sorted(found, key=lambda c: c[1])


def county_of(geoid):
    """County FIPS for a coding of any level, from its length.

    A place set holds whatever the model claimed: "29053" is a county,
    "2907318" is a place, "20121" is a county in another state. Reading
    them all as places sends the county codes through the place
    crosswalk, which does not hold them, and they come back unresolved.

    Length is what says which is which, and the Census codings are fixed
    widths: two digits a state, five a county, seven a place, eleven a
    tract, fifteen a block.
    """
    code = str(geoid or "").strip()
    if len(code) == 7:
        return county_for_place(code)[0]
    if len(code) in (5, 11, 15):
        return code[:5]
    # A state has no county, and anything else is not a coding.
    return None


def to_state(geoid, level=None):
    """State FIPS — the first two digits of any GEOID coding."""
    return geoid[:2] if geoid and len(geoid) >= 2 else None


# --- county names -----------------------------------------------------------
#
# The Census county gazetteer, vendored from the crawler so both systems
# agree on what a county is called. Names carry a type suffix ("Boone
# County", "St. Louis city", "Ste. Genevieve County"); matching strips it
# and folds punctuation, so "St Louis", "St. Louis" and "SAINT LOUIS
# COUNTY" all resolve to the same record.

_COUNTIES = Path(__file__).resolve().parent / "data" / "census_counties.csv"
_counties = None

# "city" is deliberately absent: Missouri's St. Louis city (29510) and
# St. Louis County (29189) are different places, and Virginia has dozens
# of independent cities named for the county beside them. Folding away
# "city" would silently merge them, so a bare "St. Louis" resolves to the
# county and "St. Louis city" to the city.
_COUNTY_SUFFIX = re.compile(
    r"\s+(county|parish|borough|census area|municipality|municipio|"
    r"city and borough|planning region)$",
    re.IGNORECASE,
)


def _fold(name):
    """Fold a county name for matching: no punctuation, no suffix, no case."""
    text = (name or "").strip().lower()
    text = text.replace(".", "").replace(",", " ")
    # "Saint" and "Sainte" are written "St." and "Ste." in the gazetteer.
    text = re.sub(r"\bsainte\b", "ste", text)
    text = re.sub(r"\bsaint\b", "st", text)
    text = re.sub(r"\s+", " ", text).strip()
    return _COUNTY_SUFFIX.sub("", text).strip()


def _load_counties():
    global _counties
    if _counties is None:
        table = {}
        with open(_COUNTIES, newline="") as fh:
            for row in csv.DictReader(fh):
                table[(row["USPS"], _fold(row["NAME"]))] = (
                    row["GEOID"],
                    row["NAME"],
                )
        _counties = table
    return _counties


#: Centroids, by GEOID. The Census gazetteers carry an internal point for
#: every county and every place -- INTPTLAT / INTPTLONG, a point
#: guaranteed to lie inside the shape rather than the arithmetic centre,
#: which for a crescent-shaped county is in the sea.
#:
#: This is what lets a pivot that groups by a place say where that place
#: is. Without it a point map had to be given a latitude and a longitude
#: as two separate measures, and a pivot emits one measure per query, so
#: a point map could not be drawn from the corpus at all.
_centroids = None


def _load_centroids():
    global _centroids
    if _centroids is None:
        table = {}
        for path in (_COUNTIES, _PLACES_CSV):
            with open(path, newline="") as fh:
                for row in csv.DictReader(fh):
                    try:
                        table[row["GEOID"]] = (
                            float(row["INTPTLAT"]),
                            float(row["INTPTLONG"]),
                        )
                    except (TypeError, ValueError):
                        # A row without a usable point is left out rather
                        # than stored as a pair of zeroes, which is a real
                        # place in the Gulf of Guinea.
                        continue
        _centroids = table
    return _centroids


def centroid(geoid):
    """(lat, lon) for a county or place GEOID, or (None, None).

    Keyed by the GEOID alone: county codes are five digits and place
    codes seven, so the two cannot collide. A state has no entry -- the
    gazetteers here are counties and places, and a point at the middle of
    a state is not a place anybody reported from.
    """
    return _load_centroids().get((geoid or "").strip(), (None, None))


def town_centroid(state, city):
    """(lat, lon) of a town named in a state, or (None, None)."""
    from datasets.places import place_geoid

    return centroid(place_geoid(state_code(state), city))


def canonical_county(state, name):
    """(fips, canonical_name) for a county in a state, or (None, None).

    The canonical name is the gazetteer's own spelling with its type
    suffix removed — "St. Louis", "Ste. Genevieve", "DeKalb" — which is
    what a normalization pass should write back.
    """
    entry = _load_counties().get((state_code(state), _fold(name)))
    if entry is None:
        return None, None
    fips, official = entry
    return fips, _COUNTY_SUFFIX.sub("", official).strip()


def suggest_counties(state, name, limit=3):
    """Close gazetteer names for a value that did not match."""
    import difflib

    pool = [k[1] for k in _load_counties() if k[0] == state_code(state)]
    matches = difflib.get_close_matches(_fold(name), pool, n=limit, cutoff=0.72)
    return [
        canonical_county(state, m)[1] for m in matches if canonical_county(state, m)[1]
    ]


# --- state codes ------------------------------------------------------------
#
# Source records carry the state as "MO" or "Missouri" depending on when
# they were loaded, so every lookup normalizes first.

_STATE_BY_NAME = {
    "alabama": "AL",
    "alaska": "AK",
    "arizona": "AZ",
    "arkansas": "AR",
    "california": "CA",
    "colorado": "CO",
    "connecticut": "CT",
    "delaware": "DE",
    "district of columbia": "DC",
    "florida": "FL",
    "georgia": "GA",
    "hawaii": "HI",
    "idaho": "ID",
    "illinois": "IL",
    "indiana": "IN",
    "iowa": "IA",
    "kansas": "KS",
    "kentucky": "KY",
    "louisiana": "LA",
    "maine": "ME",
    "maryland": "MD",
    "massachusetts": "MA",
    "michigan": "MI",
    "minnesota": "MN",
    "mississippi": "MS",
    "missouri": "MO",
    "montana": "MT",
    "nebraska": "NE",
    "nevada": "NV",
    "new hampshire": "NH",
    "new jersey": "NJ",
    "new mexico": "NM",
    "new york": "NY",
    "north carolina": "NC",
    "north dakota": "ND",
    "ohio": "OH",
    "oklahoma": "OK",
    "oregon": "OR",
    "pennsylvania": "PA",
    "puerto rico": "PR",
    "rhode island": "RI",
    "south carolina": "SC",
    "south dakota": "SD",
    "tennessee": "TN",
    "texas": "TX",
    "utah": "UT",
    "vermont": "VT",
    "virginia": "VA",
    "washington": "WA",
    "west virginia": "WV",
    "wisconsin": "WI",
    "wyoming": "WY",
}


def state_code(value):
    """USPS code for a state written either way, or ''."""
    text = (value or "").strip()
    if len(text) == 2 and text.isalpha():
        return text.upper()
    return _STATE_BY_NAME.get(text.lower(), "")


_state_labels = None


def state_label(geoid):
    """ "Missouri" for a state FIPS, or None if it is not one.

    THE ONLY LEVEL THAT HAD NO NAME AT ALL. Of the coded points in
    production on 2026-09-15, every one of the 8,863 at place level
    carried a name and 2,090 at state level carried none -- the enrichment
    records a state coding without a place string, because there is no
    place to name.

    Derived rather than vendored: the county gazetteer already pairs every
    GEOID with its USPS code, and the first two digits of any GEOID are
    the state, so FIPS -> USPS falls out of a file that is already here.
    The name comes back through the same table `state_code` reads, which
    keeps one spelling of each state in the codebase.
    """
    global _state_labels
    if _state_labels is None:
        by_usps = {code: name.title() for name, code in _STATE_BY_NAME.items()}
        _state_labels = {}
        with open(_COUNTIES, newline="") as fh:
            for row in csv.DictReader(fh):
                fips = row["GEOID"][:2]
                label = by_usps.get(row["USPS"])
                if label:
                    _state_labels.setdefault(fips, label)
    return _state_labels.get(str(geoid or "").strip())


def geoid_label(geoid, level=None):
    """The best name a GEOID can be given, walking up until one exists.

    THE NAMED LEVELS ARE STATE, COUNTY AND PLACE. Tract and block group
    have no names -- a block GEOID is digits all the way down:

        290190021003043
        29      state
        019     county
        002100  tract
        3       block group
        043     block

    PLACE IS A LEVEL YOU CAN START FROM, NOT A RUNG YOU CAN CLIMB TO.
    A 7-digit place code is named here, and named first. But nothing
    walks UP to a place, because a finer code does not contain one:
    blocks nest in tracts and tracts in counties, while a city is a
    separate geography whose identity a block's digits never encode.
    Reaching a town from a block would need a crosswalk this repository
    does not carry.

    So: name the code at its own level if that level has names; otherwise
    walk up through the levels that do, which are county and then state.
    A block the enrichment did not name reads "Boone, MO" rather than
    blank -- coarser than the coding, but a dot with no label is worse
    than a coarse one, and the precision column still says which level
    the coding was.
    """
    from datasets.places import place_label

    code = str(geoid or "").strip()
    if not code:
        return None
    if level == "place" or len(code) == 7:
        named = place_label(code)
        if named:
            return named
    if level == "county" or len(code) == 5:
        named = county_label(code)
        if named != code:
            return named
    if level == "state" or len(code) == 2:
        named = state_label(code)
        if named:
            return named
    # Walk up. County first, because it is the finest named parent any
    # code longer than a county FIPS has.
    if len(code) > 5:
        named = county_label(code[:5])
        if named != code[:5]:
            return named
    if len(code) >= 2:
        return state_label(code[:2])
    return None


def states_with_county(name):
    """Every state whose gazetteer has a county by this name."""
    folded = _fold(name)
    return sorted({st for st, key in _load_counties() if key == folded})


def place_county(state, name):
    """(place, county fips, county name) when the value names a place.

    A source whose county field reads "Kansas City" has a city in it;
    naming the county that place sits in turns a dead end into a
    correction.
    """
    from datasets.places import place_geoid

    geoid = place_geoid(state_code(state), name)
    if not geoid:
        return None
    county_fips = county_for_place(geoid)[0]
    if not county_fips:
        return None
    for (_st, _key), (fips, official) in _load_counties().items():
        if fips == county_fips:
            return name, county_fips, _COUNTY_SUFFIX.sub("", official).strip()
    return None


# --- GEOID → name -----------------------------------------------------------
#
# The reverse of the lookups above: given a Census code, what place is
# that? A column of bare codes is unreadable, so wherever the UI shows a
# GEOID it shows the name beside it.
#
# Resolution is by code length, never by prefix. Place GEOIDs do NOT nest
# inside their county — county 29601 is not an ancestor of place 2960176 —
# so a place name may never be derived from a prefix. Only tract (11) and
# block (15) codes carry state+county in their first five digits, and for
# those the county is the containing county, not the place itself.

_geoid_names = None

_STATE_NAME_BY_CODE = {code: name.title() for name, code in _STATE_BY_NAME.items()}

# The LSAD descriptors the place gazetteer appends to a name.
_PLACE_SUFFIX = re.compile(
    r"\s+(city|town|village|borough|municipality|CDP|"
    r"comunidad|zona urbana|urbana|consolidated government|"
    r"metro government|metropolitan government|unified government|"
    r"city and borough)$",
    re.IGNORECASE,
)

_PLACES_CSV = Path(__file__).resolve().parent / "data" / "census_places.csv"


def _load_geoid_names():
    """{geoid: (name, usps)} for states, counties and places."""
    global _geoid_names
    if _geoid_names is not None:
        return _geoid_names
    table = {}
    with open(_COUNTIES, newline="") as fh:
        for row in csv.DictReader(fh):
            geoid, usps = row["GEOID"], row["USPS"]
            table[geoid] = (row["NAME"], usps)
            # A state code is the first two digits of any of its counties.
            table.setdefault(geoid[:2], (_STATE_NAME_BY_CODE.get(usps, usps), usps))
    with open(_PLACES_CSV, newline="") as fh:
        for row in csv.DictReader(fh):
            name = _PLACE_SUFFIX.sub("", row["NAME"]).strip()
            table.setdefault(row["GEOID"], (name, row["USPS"]))
    _geoid_names = table
    return table


# What each code length is.
_LEVEL_BY_LENGTH = {2: "state", 5: "county", 7: "place", 11: "tract", 15: "block"}


def name_for_geoid(geoid, fallback=None):
    """(name, kind) for a Census code.

    kind is "state", "county", "place", "containing" when the name names
    the county a tract or block sits in rather than the feature itself,
    "given" when the caller's fallback supplied it, or "unresolved" when
    no name is available — in which case name is None and the caller
    shows the bare code rather than an empty cell or a guess.
    """
    code = (geoid or "").strip()
    if not code:
        return None, "unresolved"

    level = _LEVEL_BY_LENGTH.get(len(code))
    if level in ("state", "county", "place"):
        entry = _load_geoid_names().get(code)
        if entry:
            name, usps = entry
            return (name if level == "state" else f"{name}, {usps}"), level

    # Tract and block: the gazetteer has no name. A caller-supplied name
    # (the claim's own point_place) is the real answer where there is one.
    if level in ("tract", "block"):
        if fallback:
            return fallback, "given"
        entry = _load_geoid_names().get(code[:5])
        if entry:
            name, usps = entry
            return f"{name}, {usps}", "containing"

    if fallback:
        return fallback, "given"
    return None, "unresolved"


def level_for_geoid(geoid):
    """The Census rung a code's length implies, or None."""
    return _LEVEL_BY_LENGTH.get(len((geoid or "").strip()))


def state_name(value):
    """The full name for a state, for showing to somebody. "" if unknown.

    Records store the postal code: it is what the gazetteer joins on and
    what nearly all of them already hold. This is the reading end -- MO
    becomes Missouri wherever a person sees it, so the column stays uniform
    without anybody having to read an abbreviation.
    """
    code = state_code(value)
    return _STATE_NAME_BY_CODE.get(code, "") if code else ""
