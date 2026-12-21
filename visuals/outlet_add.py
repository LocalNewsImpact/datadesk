"""Adding an outlet the registry does not hold.

The registry's rows come from `sources` and the state's directories. An outlet
on none of them -- a new paper, one that never joined the press association --
was added in a CSV in the crawler's repo. It is added here, and this table is
its record: the import neither rewrites nor removes an outlet we do not crawl
(visuals/outlets.py).
"""

import re
import uuid

from django.db import transaction

from audit.models import AuditLogEntry
from datasets.geo import canonical_county, town_centroid
from visuals.models import Outlet, OutletEvent
from visuals.outlet_events import EventError, _placed, _placed_at, record

#: What an outlet publishes in, as the registry names it.
TYPES = (
    ("print native", "Print"),
    ("digital native", "Digital only"),
    ("video broadcast", "Television"),
    ("audio broadcast", "Radio"),
)
#: What a new outlet can be. One merged into another, or a second row for
#: one already here, is not a new outlet.
STATUSES = tuple(s for s in OutletEvent.STATUSES if s[0] not in ("merged", "duplicate"))
FIELDS = (
    "name",
    "type",
    "status",
    "owner",
    "city",
    "county",
    "address",
    "host",
    "launched",
    "date_precision",
    "evidence_url",
    "note",
)
#: What `lists` says of an outlet that is on no directory, as the builder
#: writes it.
ADDED = "added"


def _site(host):
    bare = re.sub(r"^([a-z]+://)?(www\.)?", "", (host or "").strip().lower())
    return bare.rstrip("/")


def _name(name):
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"^the\s+", "", (name or "").lower()))


def already_here(name, city, host):
    """The outlets this one may already be: its name in its town, or its site."""
    return [
        o
        for o in Outlet.objects.order_by("name")
        if (_name(o.name) == _name(name) and _name(o.city) == _name(city))
        or (host and _site(o.host) == _site(host))
    ]


def add(actor, data):
    """Add one outlet. Returns it, or raises EventError with every reason."""
    text = {k: str(data.get(k) or "").strip() for k in FIELDS}
    errors = [
        f"Give the outlet's {label}."
        for field, label in (("name", "name"), ("city", "town"), ("county", "county"))
        if not text[field]
    ]
    if text["type"] not in dict(TYPES):
        errors.append("Say what it publishes in.")
    if text["status"] not in dict(STATUSES):
        errors.append("Say what the outlet is.")
    if not (text["evidence_url"] or text["note"]):
        errors.append("Say where this came from: a link or a note.")
    fips, county = canonical_county("MO", text["county"])
    if text["county"] and not fips:
        errors.append(f"MO has no county named {text['county']}.")
    if text["name"] and not data.get("different"):
        errors += [
            f"{o.name} ({o.city}) is already here. If this is a different outlet, "
            "tick the box and add it again."
            for o in already_here(text["name"], text["city"], text["host"])
        ]
    errors += [
        f"The {label} is too long."
        for field, column, label in (
            ("name", "name", "name"),
            ("city", "city", "town"),
            ("host", "host", "website"),
            ("owner", "owner", "owner"),
        )
        if len(text[field]) > Outlet._meta.get_field(column).max_length
    ]
    if errors:
        raise EventError(errors)

    lat, lon, basis = _where(text)
    outlet = Outlet(
        outlet_id=str(uuid.uuid4()),
        name=text["name"],
        state="MO",
        city=text["city"],
        county=county,
        county_fips=fips,
        address=text["address"],
        lat=lat,
        lon=lon,
        location_basis=basis,
        host=text["host"],
        owner=text["owner"],
        status=text["status"],
        status_basis=text["note"] or text["evidence_url"],
    )
    outlet.category, outlet.on_map = _placed(outlet, outlet.status)
    # The row as a file would have brought it: what a retracted event gives
    # back, and the columns the table has no field for.
    outlet.row = {
        "outlet_id": outlet.outlet_id,
        "source_id": "",
        "outlet": outlet.name,
        "state": outlet.state,
        "city": outlet.city,
        "county": outlet.county,
        "county_fips": outlet.county_fips,
        "address": outlet.address,
        "lat": lat,
        "lon": lon,
        "location_basis": basis,
        "host": outlet.host,
        "owner": outlet.owner,
        "status": outlet.status,
        "status_basis": outlet.status_basis,
        "map": "yes" if outlet.on_map else "no",
        "map_category": outlet.category,
        "type": text["type"],
        "in_sources": "no",
        "lists": ADDED,
    }
    with transaction.atomic():
        outlet.save(force_insert=True)
        AuditLogEntry.objects.create(
            actor=actor,
            action="outlet:add",
            target_table=Outlet._meta.db_table,
            target_ids=[outlet.outlet_id],
            before=None,
            after={k: str(v) for k, v in outlet.row.items()},
            reason=text["note"] or text["evidence_url"],
        )
        if text["launched"]:
            record(
                actor,
                {
                    "event": OutletEvent.LAUNCHED,
                    "outlet_id": outlet.outlet_id,
                    "outlet_name": outlet.name,
                    "effective_date": text["launched"],
                    "date_precision": text["date_precision"],
                    "evidence_url": text["evidence_url"],
                    "note": text["note"],
                },
            )
    return outlet


def _where(text):
    """(lat, lon, basis): its address by the Census geocoder, else its town."""
    at = {"new_address": text["address"], "new_lat": None, "new_lon": None}
    _placed_at(at)
    if at["new_lat"] is not None:
        return at["new_lat"], at["new_lon"], "address"
    lat, lon = town_centroid("MO", text["city"])
    return lat, lon, "missing" if lat is None else "town centroid"
