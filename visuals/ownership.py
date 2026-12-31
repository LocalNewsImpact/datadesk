"""Who held each newsroom, year by year: the feed of an ownership chart.

A chart type of its own (`ownersankey`, docs/OWNERSHIP_OVER_YEARS.md): a
column per year, a band per holder as thick as the newsrooms it held at the
end of that year, and one holder -- the focus -- in colour. It reads the
registry (`Outlet`) for what a newsroom is now and the outlet events
(`OutletEvent`, docs/OUTLET_EVENTS.md) for what happened to it and when.

The feed is {newsrooms, holders, meta}. A newsroom row carries a cell per
period naming its holder; `holders` lists the bands top to bottom with the
row each is drawn in; the renderer (`renderOwnerSankey`) groups newsrooms
with the same holder in every period into one ribbon and lays them out at
the width it is given.
"""

from __future__ import annotations

import csv
import datetime as dt
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from datasets.owners import fold

#: The events that say who holds a newsroom. A `launched` event is one
#: because nothing held the newsroom before it.
OWNERSHIP = ("sold", "owner_changed", "launched")

#: The band of a newsroom whose events name no holder for a period.
NOT_ON_RECORD = "Owner not on record"

#: Where the names of one holder are grouped: `holder,match,text`, a rule
#: per line, read top to bottom, the first that fits winning. `is` fits a
#: name spelled that way; `contains` fits any name with the text in it.
#: A person maintains it; nothing else groups owners.
GROUPS_FILE = Path(__file__).resolve().parent / "data" / "owner_groups.csv"

#: What an exit from the focus holder is called when no buyer is named.
CLOSED, MERGED = "Closed", "Merged into another paper"

#: How many years one chart may span. Past this a column is a hairline.
MAX_YEARS = 40


class End(NamedTuple):
    """A newsroom that has stopped publishing by the cut date."""

    label: str


class OwnershipError(ValueError):
    """A problem an author can fix on the Look step."""


@lru_cache(maxsize=4)
def _groups_at(path, _modified):
    rules = []
    with open(path, encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            holder = (row.get("holder") or "").strip()
            text = (row.get("text") or "").strip()
            if not holder or not text:
                continue
            kind = (row.get("match") or "is").strip().lower()
            if kind not in ("is", "contains"):
                raise OwnershipError(
                    f"{Path(path).name}: match is `is` or `contains`, not {kind!r}."
                )
            rules.append(
                (kind, text.lower() if kind == "contains" else fold(text), holder)
            )
    return tuple(rules)


def groups(path=GROUPS_FILE):
    """((match, text, holder), ...) from the groups file, re-read when it changes."""
    path = Path(path)
    return _groups_at(str(path), path.stat().st_mtime_ns)


def holder_name(owner, rules=None):
    """The holder an owner's name belongs to, or "" for no name.

    A name is read without what follows a parenthesis ("Salem Publishing
    Company (Donald and Felicia Dodd)"), then held against the groups file,
    where GateHouse Media and Gannett are one holder. A name no rule fits is
    its own holder, without its company suffix ("Lakeway Publishers, Inc.").
    """
    from visuals.outlets import _COMPANY_TAIL

    name = re.sub(r"\s+", " ", owner or "").strip()
    name = re.sub(r"\s*\(.*$", "", name).strip()
    if not name or name.lower() == "unknown":
        return ""
    lowered, folded = name.lower(), fold(name)
    for kind, text, holder in groups() if rules is None else rules:
        if folded == fold(holder) or (
            text in lowered if kind == "contains" else text == folded
        ):
            return holder
    while True:
        shorter = _COMPANY_TAIL.sub("", name).strip().rstrip(",")
        if shorter == name or not shorter:
            return name
        name = shorter


def holder_at(events, cut, registry_owner="", rules=None):
    """Who held a newsroom on `cut`: a holder's name, None or an `End`.

    `events` are one newsroom's dated, unretracted events.

    - A dated `closed` or `merged` event on or before the cut ends it,
      unless a `relaunched` event follows it by then.
    - Before a `launched` event the newsroom does not exist: None.
    - If an ownership event falls after the cut and names its seller, the
      seller held it: a sale says who owned the paper until then.
    - Otherwise the buyer of the latest ownership event on or before it.
    - With no ownership event at all, or none after the latest one that
      names no buyer, the registry's owner.
    - Otherwise nobody is on record.
    """
    from visuals.outlets import ENDS

    def day(e):
        return (e.effective_date, getattr(e, "pk", 0) or 0)

    ended = None
    for e in sorted((e for e in events if e.effective_date), key=day):
        if e.effective_date > cut:
            break
        if e.event in ENDS and ended is None:
            ended = e
        elif e.event == "relaunched":
            ended = None
    if ended is not None:
        return End(CLOSED if ended.event == "closed" else MERGED)
    owned = sorted(
        (e for e in events if e.event in OWNERSHIP and e.effective_date), key=day
    )
    past = [e for e in owned if e.effective_date <= cut]
    future = [e for e in owned if e.effective_date > cut]
    if any(e.event == "launched" for e in future):
        return None
    if future:
        seller = holder_name(future[0].from_owner, rules)
        if seller:
            return seller
    if past:
        buyer = holder_name(past[-1].to_owner, rules)
        if buyer:
            return buyer
    if not future:
        return holder_name(registry_owner, rules) or NOT_ON_RECORD
    return NOT_ON_RECORD


def exits_of(states, focus):
    """A newsroom's holders with its exit from the focus made a stub.

    The period after the focus last held it becomes "Sold to <buyer>",
    "Closed" or "Merged into another paper", and nothing follows: the chart
    is about the focus, and a newsroom it let go is not followed further.
    A newsroom that ends in another holder's hands simply stops.
    """
    out, gone = [], False
    for state in states:
        if gone:
            out.append(None)
            continue
        before = next((s for s in reversed(out) if s), None)
        if isinstance(state, End):
            out.append(state if before == focus else None)
            gone = True
        elif state and state != focus and before == focus:
            out.append(End(f"Sold to {state}"))
            gone = True
        else:
            out.append(state)
    return out


def _events_by_outlet():
    """{outlet_id: [dated, unretracted ownership, ending and relaunch events]}."""
    from visuals.models import OutletEvent
    from visuals.outlets import ENDS

    retracted = set(
        OutletEvent.objects.filter(retracts__isnull=False).values_list(
            "retracts_id", flat=True
        )
    )
    out = {}
    for e in OutletEvent.objects.filter(
        event__in=(*OWNERSHIP, *ENDS, "relaunched"), effective_date__isnull=False
    ).exclude(outlet_id=""):
        if e.pk not in retracted:
            out.setdefault(e.outlet_id, []).append(e)
    return out


def first_year_of(value, today=None):
    """The first labelled year an author typed, or None for none typed.

    Raises OwnershipError for anything that is not a year this chart can
    start in."""
    today = today or dt.date.today()
    text = str(value or "").strip()
    if not text:
        return None
    if not re.fullmatch(r"\d{4}", text):
        raise OwnershipError(f"First year is a year, such as 2019, not {text!r}.")
    year = int(text)
    if year > today.year:
        raise OwnershipError(f"First year {year} has not started.")
    if year < today.year - MAX_YEARS + 1:
        raise OwnershipError(
            f"First year can be no earlier than {today.year - MAX_YEARS + 1}: "
            f"a chart spans at most {MAX_YEARS} years."
        )
    return year


def _first_gain(outlets, events, focus, rules):
    """The year the focus first took a newsroom over, or None."""
    years = [
        e.effective_date.year
        for o in outlets
        for e in events.get(o.outlet_id, [])
        if e.event in ("sold", "owner_changed")
        and holder_name(e.to_owner, rules) == focus
    ]
    return min(years) if years else None


def sequences(outlets, events, focus, cuts, rules=None):
    """([(outlet, [holder, End or None per cut])], [names left out]).

    Every newsroom the focus ever held on a cut, then every newsroom held on
    the last cut by a holder that appears in one of those histories.

    Left out, and named: a newsroom the events leave with the focus that
    the registry does not -- closed, merged or under another owner there,
    with no dated event to say when. It left on a day nobody recorded, and a
    chart of dated columns has no column to put that in.
    """
    from visuals.outlets import _merged_into_itself

    held, rest, left_out = [], [], []
    for o in outlets:
        mine = [e for e in events.get(o.outlet_id, []) if not _merged_into_itself(e, o)]
        states = [holder_at(mine, cut, o.owner, rules) for cut in cuts]
        seq = exits_of(states, focus)
        if focus in seq:
            still = o.on_map and holder_name(o.owner, rules) in (focus, "")
            if seq[-1] == focus and not still:
                left_out.append(o.name)
                continue
            held.append((o, seq))
        else:
            rest.append((o, seq))
    sellers = {
        s for _o, seq in held for s in seq if isinstance(s, str) and s != focus
    } - {NOT_ON_RECORD}
    # A seller's other newsrooms: the ones it holds on the last cut and the
    # registry still draws. One closed with no date is not one it holds.
    kept = [(o, seq) for o, seq in rest if seq[-1] in sellers and o.on_map]
    return held + kept, sorted(left_out)


def _passes(seqs):
    """Counter of (from holder, to holder, column arrived at), by newsrooms."""
    out = Counter()
    for seq in seqs:
        for k in range(len(seq) - 1):
            a, b = seq[k], seq[k + 1]
            if isinstance(a, str) and isinstance(b, str) and a != b:
                out[(a, b, k + 1)] += 1
    return out


def order_holders(seqs, focus):
    """[{holder, kind, row}] top to bottom: where each band is drawn.

    Flows cross least when a seller's ribbon reaches the focus band at the
    edge it arrives from, and the focus band stacks its purchases oldest on
    top. So:

    - Above the focus: the sellers of its first purchase, when it held
      nothing before -- their ribbons land on an empty band. Largest first.
    - Then a row per kind of exit from the focus ("Sold to ...", "Closed"),
      in the order they happen, directly above the focus.
    - The focus.
    - Below it: every other seller, the earliest to sell nearest the focus,
      so a later ribbon rises through rows that have mostly emptied.
    - A holder that never sold to the focus directly sits just beyond the
      holder it passed most newsrooms to, on that holder's side.

    A buyer shares the row of the seller it replaced whole: every newsroom
    it ever held came from that seller, and the seller held nothing by the
    time the buyer appears. One row then reads as one paper changing hands.
    """
    columns = len(seqs[0]) if seqs else 0
    count = {}
    for seq in seqs:
        for k, s in enumerate(seq):
            if s:
                count.setdefault(s, [0] * columns)[k] += 1
    holders = [h for h in count if isinstance(h, str)]
    exits = [h for h in count if isinstance(h, End)]
    passes = _passes(seqs)

    def first_at(h):
        return next(k for k, n in enumerate(count[h]) if n)

    def last_at(h):
        return max(k for k, n in enumerate(count[h]) if n)

    first_sale = {}
    for (a, b, k), _n in passes.items():
        if b == focus:
            first_sale[a] = min(k, first_sale.get(a, k))
    opening = min(first_sale.values()) if first_sale else None
    empty_before = (
        focus in count and opening is not None and not any(count[focus][:opening])
    )
    above = sorted(
        (h for h, k in first_sale.items() if empty_before and k == opening),
        key=lambda h: (-max(count[h]), h.lower()),
    )
    below = sorted(
        (h for h in first_sale if h not in above),
        key=lambda h: (first_sale[h], h.lower()),
    )
    side = dict.fromkeys(above, -1) | dict.fromkeys(below, 1)
    # Holders that never sold to the focus directly, nearest their buyer.
    waiting = sorted(
        (h for h in holders if h != focus and h not in side),
        key=lambda h: (first_at(h), h.lower()),
    )
    while waiting:
        placed = False
        for h in list(waiting):
            to = Counter()
            for (a, b, _k), n in passes.items():
                if a == h and b in side:
                    to[b] += n
            if not to:
                continue
            target = min(to, key=lambda b: (-to[b], b.lower()))
            line = above if side[target] < 0 else below
            at = line.index(target)
            line.insert(at if side[target] < 0 else at + 1, h)
            side[h] = side[target]
            waiting.remove(h)
            placed = True
        if not placed:
            # Passed nothing to anything drawn: at the foot, by name.
            below.extend(waiting)
            break
    exits.sort(key=lambda x: (first_at(x), x.label.lower()))
    line = [*above, *exits, *([focus] if focus in count else []), *below]

    # Row sharing: a buyer that replaced its seller whole.
    ever = {}
    for i, seq in enumerate(seqs):
        for s in set(seq):
            if isinstance(s, str):
                ever.setdefault(s, set()).add(i)
    host = {}
    for h in sorted(holders, key=lambda h: (first_at(h), h.lower())):
        if h == focus:
            continue
        for other in line:
            if (
                not isinstance(other, str)
                or other in (h, focus)
                or other in host
                or ever[h] - ever[other]
                or last_at(other) >= first_at(h)
            ):
                continue
            # Nobody already in that row may overlap the newcomer either.
            guests = [g for g, at in host.items() if at == other]
            if all(
                last_at(g) < first_at(h) or last_at(h) < first_at(g) for g in guests
            ):
                host[h] = other
                break
    out, row_of, row = [], {}, -1
    for h in line:
        if h in host:
            continue
        row += 1
        row_of[h] = row
        kind = "exit" if isinstance(h, End) else ("focus" if h == focus else "holder")
        out.append({"holder": _cell(h), "kind": kind, "row": row})
        for guest in sorted(
            (g for g, at in host.items() if at == h),
            key=lambda g: (first_at(g), g.lower()),
        ):
            out.append({"holder": guest, "kind": "holder", "row": row})
    return out


def _cell(state):
    """A period's cell as the feed spells it."""
    if isinstance(state, End):
        return state.label
    return state or ""


def run_ownership(config=None, today=None):
    """{newsrooms, holders, meta} for an ownership chart.

    `focus_owner` names the holder the chart is about, in any spelling the
    groups file knows. `first_year` is the first labelled column; the column
    before it is the end of the year before and carries no label. Empty, it
    is the year before the focus first took a newsroom over. Missouri only.
    """
    from visuals.models import Outlet
    from visuals.outlets import ENDS

    config = config or {}
    today = today or dt.date.today()
    rules = groups()
    focus = holder_name(config.get("focus_owner"), rules)
    if not focus:
        raise OwnershipError("Name the owner this chart is about, on the Look step.")
    noun = re.sub(r"\s+", " ", str(config.get("unit_noun") or "")).strip() or "newsroom"
    # A newsroom today, or one that was and has closed or merged: the
    # candidates a dated outlet map draws from (visuals.outlets.outlets_on).
    outlets = [
        o
        for o in Outlet.objects.filter(state="MO").order_by("name", "outlet_id")
        if o.on_map or o.status in ENDS
    ]
    events = _events_by_outlet()
    first = first_year_of(config.get("first_year"), today)
    if first is None:
        gained = _first_gain(outlets, events, focus, rules)
        first = max(
            (gained - 1) if gained else today.year - 5, today.year - MAX_YEARS + 1
        )
    years = list(range(first - 1, today.year + 1))
    cuts = [dt.date(y, 12, 31) for y in years]
    drawn, left_out = sequences(outlets, events, focus, cuts, rules)
    if not any(focus in seq for _o, seq in drawn):
        raise OwnershipError(
            f"No Missouri newsroom is on record as held by {focus} since {first - 1}."
        )
    periods = [str(y) for y in years]
    seqs = [seq for _o, seq in drawn]
    newsrooms = [
        {
            "Newsroom": o.name,
            "City": o.city,
            **{p: _cell(s) for p, s in zip(periods, seq, strict=True)},
        }
        for o, seq in drawn
    ]
    return {
        "newsrooms": newsrooms,
        "holders": order_holders(seqs, focus),
        "meta": {
            "focus": focus,
            "noun": noun,
            "periods": periods,
            # The first column is where things stood before the first year
            # shown, so it has no year of its own to be labelled with.
            "labels": ["", *periods[1:]],
            "newsrooms": len(newsrooms),
            "left_out": left_out,
        },
    }
