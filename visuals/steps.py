"""The builder's steps, and what each one is for.

Eight in all -- type, look, data, newsrooms, places, layers, fields,
publish -- of which `steps_for()` walks the subset a visual's kind and
source have: an outlet map has three, a layered map every one but fields,
an upload none of the corpus steps. The prototype (ROADMAP item 20)
settled the order: a chart type, a colour theme, the slice of the corpus,
the newsrooms, the places, then the fields. Every step
writes its own keys and none clears another's, so going back changes one
choice and keeps the rest -- which is the difference between a tool people
explore with and a form they fill in once.

The panel a step renders is a template; what it decides is a small set of
keys on `Visual.config` or `Visual.spec`. Nothing here holds state of its
own, so a half-finished visual is just a visual with some keys unset and
survives a closed tab without a draft table.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    slug: str
    label: str
    #: The question it answers, in the words the page uses.
    heading: str
    note: str
    #: Keys this step owns, each named by the store it lives in --
    #: "config:kind", "spec:datasets". Listed so that a step can be
    #: re-entered and its own choices cleared without touching another's.
    #:
    #: Qualified, because the two stores have keys of the same name that
    #: mean different things: `spec:from` is the first date and
    #: `config:from` is the column a chord draws its left-hand side from.
    #: Read as one namespace they collide, and one of them would have to
    #: be renamed to a worse name to keep the other.
    owns: tuple


STEPS = (
    Step(
        "type",
        "Chart",
        "What kind of chart?",
        "",  # the panel says what it is checking against, or that it cannot
        ("config:kind",),
    ),
    Step(
        "theme",
        "Look",
        "How should it read?",
        "A title, and enough distinct colours for the categories in play.",
        (
            "config:title",
            "config:subtitle",
            "config:theme",
            "config:theme_mode",
            "config:taxonomy",
            "config:credit",
            "config:source_text",
            "config:source_url",
            "config:series_scale",
        ),
    ),
    Step(
        "data",
        "Data",
        "Which articles?",
        "The slice of the corpus. Which fields to draw comes later.",
        ("spec:dataset", "spec:datasets", "spec:from", "spec:to"),
    ),
    Step(
        "newsrooms",
        "Newsrooms",
        "Which newsrooms?",
        "All of them unless you narrow it. Spans every dataset chosen.",
        # The newsroom choice frames the map too: choosing whose coverage
        # this is answers where it is about, and asking again in another
        # step was a second way to say the same thing that could disagree
        # with the first.
        (
            "spec:publishers",
            "spec:publisher_county",
            "spec:publisher_city",
            "config:focus",
            "config:focus_name",
            "config:focus_level",
            "config:extent",
            "config:frame",
        ),
    ),
    Step(
        "places",
        "Places",
        "Which places is it about?",
        "Stories set in or naming these counties, from every newsroom -- not "
        "only the newsrooms located there. Empty means anywhere.",
        # The map frame follows the counties chosen here, as it follows the
        # newsrooms on the step before; whichever was saved last frames it.
        ("spec:about_counties", "spec:about_match", "spec:about_publishers"),
    ),
    Step(
        "layers",
        "Layers",
        "What does it shade by?",
        "Up to eight Census measures the reader can switch between, over the "
        "newsrooms and the coverage. County or tract; percent or count.",
        (
            "config:layer_level",
            "config:layers",
            "config:base_points",
            "config:base_coverage",
        ),
    ),
    Step(
        "fields",
        "Fields",
        "Which fields?",
        "",  # the panel says it, and says it about this chart
        # The spec's `roles` name variables; the renderer draws columns,
        # and the pivot's columns are named by their display labels. Both
        # are written here, from the same choice, or the chart has fields
        # chosen and no idea which columns they are.
        (
            "spec:dimensions",
            "spec:measure",
            "spec:roles",
            "spec:only",
            "spec:top",
            "config:x",
            "config:y",
            "config:series",
            "config:size",
            "config:label",
            "config:from",
            "config:to",
            "config:value",
            "config:geo_join",
            "config:geo_value",
            "config:place",
            "config:lat",
            "config:lon",
        ),
    ),
    Step(
        "publish",
        "Publish",
        "Ready to publish?",
        "Publishing pins the current data. The embed serves that until "
        "you publish again.",
        ("visual:status",),
    ),
)

BY_SLUG = {s.slug: s for s in STEPS}

#: Steps that ask a question only the corpus has. An uploaded file has no
#: newsrooms to choose between: whoever made the file decided that, and
#: offering the choice would be offering to filter by a column the file
#: may not even have.
_CORPUS_ONLY = ("newsrooms", "places")
#: A step only a layered map has (docs/LAYERED_MAP.md).
_LAYERMAP_ONLY = ("layers",)


def steps_for(visual):
    """The walk this visual actually has.

    The rail is what somebody navigates by, so a step that cannot apply
    does not belong in it. Showing it disabled would be a numbered stop
    on the way whose only content is that it is not for you.
    """
    from visuals.models import CORPUS
    from visuals.services import (
        CIVIC_AREA_KIND,
        COVERAGE_MAP_KIND,
        LAYER_MAP_KIND,
        OUTLET_MAP_KIND,
        OWNERSHIP_KIND,
        SWIPE_MAP_KIND,
    )

    # AN OUTLET MAP DRAWS THE REGISTRY WHOLE. It has no slice of the corpus
    # to choose, no newsrooms to narrow to and no fields to fill: what an
    # author decides about it is on the Look step, with every other chart's
    # title, palette and source.
    kind = (visual.config or {}).get("kind")
    # A civic interest area draws its uploaded table, and a swipe its two
    # maps: what is chosen about either is on the Look step.
    # An ownership chart draws the registry's events whole: its owner and its
    # first year are on the Look step too.
    if kind in (OUTLET_MAP_KIND, SWIPE_MAP_KIND, CIVIC_AREA_KIND, OWNERSHIP_KIND):
        return tuple(s for s in STEPS if s.slug in ("type", "theme", "publish"))
    # A coverage density map counts a slice of the corpus -- its months and
    # datasets, on the Data step -- over the hexagons of the area it names.
    if kind == COVERAGE_MAP_KIND:
        return tuple(s for s in STEPS if s.slug in ("type", "theme", "data", "publish"))
    # A LAYERED MAP HAS NO FIELDS TO PICK: its shape is its layers, chosen
    # on a step of its own after the coverage slice is settled.
    if kind == LAYER_MAP_KIND:
        return tuple(s for s in STEPS if s.slug != "fields")
    if visual.source_kind == CORPUS:
        return tuple(s for s in STEPS if s.slug not in _LAYERMAP_ONLY)
    return tuple(s for s in STEPS if s.slug not in _CORPUS_ONLY + _LAYERMAP_ONLY)


def reached(visual):
    """How far this visual has got, as a set of step slugs.

    A step counts as done when it has decided something, not when somebody
    has looked at it: opening the colour panel and choosing nothing leaves
    the default, which is a decision nobody made.
    """
    from visuals.models import CORPUS

    config, spec = visual.config or {}, visual.spec or {}
    done = set()
    if config.get("kind"):
        done.add("type")
    if config.get("theme"):
        done.add("theme")
    if spec.get("dataset") or spec.get("datasets") or spec.get("from"):
        done.add("data")
    if spec.get("publishers"):
        done.add("newsrooms")
    if spec.get("about_counties"):
        done.add("places")
    if config.get("layers"):
        done.add("layers")
    # An upload's data step is the file, and the file is there: a visual
    # that has rows has answered the only question that step asks.
    #
    # Guarded on the key, because an unsaved visual has no rows to ask
    # about and asking raises rather than answering "none".
    if visual.pk and visual.source_kind != CORPUS and visual.snapshots.exists():
        done.add("data")
    if spec.get("dimensions"):
        done.add("fields")
    return done


def next_after(slug, visual=None):
    """The step to land on after finishing this one.

    Follows the walk this visual has, so "Next" from the data step of an
    upload does not land on a newsroom question it was never shown.
    """
    order = [s.slug for s in (steps_for(visual) if visual else STEPS)]
    if slug not in order:
        return None
    i = order.index(slug)
    return order[i + 1] if i + 1 < len(order) else None
