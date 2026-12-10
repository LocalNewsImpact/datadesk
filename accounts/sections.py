"""The console's sections, as one list the sidebar and the tests share.

Navigation is data, not markup, for a reason: the same list that decides
what a user sees also decides what test_admin_access.py walks. A section
added here without its guard fails the suite.

Each group names the role it requires, rather than that role being
implied by which of two lists a section sits in, and a section may
raise that bar for itself. The guard belongs beside the link: a
section's effective role and the decorator on its view are checked
against each other, so moving a link between groups cannot quietly
widen or narrow who reaches it.

A group appears when the role reaches at least one of its sections, and
shows only the sections it reaches — an editor working publisher
records sees the Sources group without the admin-only tools in it.

A section may point at another LNIC service instead of a Datadesk view.
Those carry `site` (an absolute URL) rather than `url`, and the console
cannot enforce a role on them — the destination does its own sign-in.
They are listed here anyway so the nav is one list: a reader should not
have to know which console a tool happens to live in.
"""

from accounts.access import has_privilege_anywhere, is_application_admin
from accounts.privileges import CLASSIFY, CREATE, READ, WRITE

# What a group requires, as a privilege rather than a role name. Roles are
# per dataset now, and one person holds several -- so "is this an editor"
# has no answer, while "does this person hold `write` on anything" does.
#
# ANY is `read`: the everyday surface, open to anyone with a dataset to
# look at. The actions inside it carry their own guards.
ANY = READ
EDITOR = WRITE

#: A section a classifier reaches. This IS the "flag a queue as
#: classification task support" the plan asks for: a section requiring
#: `classify` is one, and one requiring `write` is not.
#:
#: Expressed as the privilege rather than a second field on the queue,
#: because the two would have to be kept in step and this cannot drift
#: from what the access check actually asks.
CLASSIFIER = CLASSIFY

# Not a privilege. User administration and the audit log are not per
# dataset, so this asks for an application-wide admin grant instead.
ADMIN = "administration"

# Bringing new data in, as opposed to correcting what is there. An
# ordinary privilege -- this name exists so the section reads as what the
# page is called.
IMPORT = CREATE

SECTION_GROUPS = (
    {
        "label": "Data",
        "requires": ANY,
        "sections": (
            {
                "url": "explorer:articles",
                "label": "Articles",
                "note": (
                    "The corpus, filtered by dataset, status, label, "
                    "scope and geography."
                ),
            },
            {
                "url": "explorer:sources",
                # Not "Sources": that is the editor group's own name, and a
                # viewer seeing a section with the group's label would read
                # as the group leaking into a sidebar that hides it.
                "label": "Publishers",
                "note": (
                    "Publisher records in the datasets you can see, and the "
                    "form for reporting one that is out of date."
                ),
            },
            {
                "url": "explorer:enrichment",
                "label": "Enrichment",
                "note": "Enrichment records by scope, FIPS claim and skip reason.",
            },
            {
                "url": "visuals:index",
                "label": "Visuals",
                "note": "Published charts and maps, their embeds and pinned snapshots.",
            },
            {
                # Every Missouri outlet, collected or not, and what happened
                # to each: the registry is what an outlet is now, the events
                # are how it got there (docs/OUTLET_EVENTS.md).
                "url": "visuals:outlets",
                "label": "Outlets",
                "note": (
                    "Every outlet in the registry and its history of sales, "
                    "mergers, closures and launches."
                ),
            },
        ),
    },
    {
        # Reviewing is one activity, so its queues are one group. They
        # were three "Review queue" links under three different headers,
        # which read as three unrelated pages and gave the sidebar the
        # same label three times -- the reader had to know which header
        # meant which stage before they could tell them apart.
        #
        # Named for the stage each one reviews, in pipeline order:
        # publishers are decided before a URL is discovered, and a URL
        # before its article is extracted.
        "label": "Review",
        "requires": EDITOR,
        "sections": (
            {
                "url": "review:proposals",
                "counted": True,
                "label": "Sources",
                "note": "Publisher records the scan flagged, awaiting a decision.",
            },
            {
                "url": "review:discovery",
                "counted": True,
                "label": "Discovery",
                "note": (
                    "URLs judged before any body was fetched, awaiting a " "decision."
                ),
            },
            {
                "url": "review:queue",
                "counted": True,
                "label": "Extraction",
                "note": "Articles automated triage could not use, awaiting a decision.",
            },
            {
                # Last in the group because it is last in the pipeline:
                # an article is extracted and enriched before anybody can
                # tell that the enrichment placed it nowhere.
                "url": "review:geography",
                "counted": True,
                "label": "Geography",
                "note": (
                    "Articles enrichment could not place, awaiting a "
                    "location from a person."
                ),
            },
            {
                # After Geography because it is the last thing that can be
                # judged: a byline is only worth reviewing once the article
                # carrying it has been kept as local news, and the reports
                # this feeds count people per newsroom.
                "url": "review:bylines",
                "counted": True,
                "label": "Bylines",
                "note": (
                    "Byline strings that look like a misspelling, a title "
                    "or not a person, awaiting a decision."
                ),
            },
            {
                # Last: not a judgement but what the judgements did. Every
                # Fetch again, Restore or Reject sends a story back to a
                # step, and this is the list of them and where each is now.
                "url": "review:sent_back",
                "counted": True,
                "label": "Sent back",
                "note": (
                    "Stories a decision sent back into the pipeline, and "
                    "whether each has run yet."
                ),
            },
        ),
    },
    {
        # The labeling queues: coders answering a question about stories
        # assigned to them, as distinct from reviewing the pipeline's
        # output. One header for both questions -- the CIN category and
        # where the story is (docs/GEOGRAPHY_ICR_DATADESK.md) -- because
        # it is one activity, done by the same coders, in the same rounds.
        #
        # The only sections a classifier reaches. `requires` is the flag:
        # a section wanting `classify` is labeling work, one wanting
        # `write` is not.
        "label": "Labeling",
        "requires": CLASSIFIER,
        "sections": (
            {
                "url": "review:classification",
                "label": "CIN categories",
                "note": (
                    "Say which information need an assigned story serves, "
                    "for the training set."
                ),
            },
            {
                "url": "review:geography_labeling",
                "label": "Story geography",
                "note": (
                    "Say where an assigned story is about, on a map, to "
                    "check the pipeline's placement."
                ),
            },
        ),
    },
    {
        # The work ABOUT the labeling queues, as distinct from the queues
        # themselves, which are under Labeling.
        #
        # Editors and admins only. A classifier reaches exactly one
        # section in this console and it is not in here: they must not
        # see how their own agreement scores, because a coder who can
        # watch their agreement with the others has an incentive to code
        # toward the others rather than toward the codebook, and the
        # measurement stops meaning anything.
        "label": "CIN",
        "requires": EDITOR,
        "sections": (
            {
                "url": "review:cin_reporting",
                "label": "Reporting",
                "note": (
                    "Agreement between coders overall, by dataset and by "
                    "category, and how far each cohort has got."
                ),
            },
            {
                "url": "review:cin_rounds",
                "label": "Rounds",
                "requires": ADMIN,
                "note": (
                    "Practice, pilot and training rounds: what each is for, "
                    "who is admitted to it, and how far it is from finished."
                ),
            },
            {
                "url": "review:cin_codebook",
                "label": "Codebook",
                "requires": ADMIN,
                "note": (
                    "The instructions coders are shown, and the category "
                    "definitions behind them."
                ),
            },
        ),
    },
    {
        # "Proposed changes" does not say what it covers. Under this
        # header it does: these are publisher records.
        "label": "Sources",
        "requires": EDITOR,
        "sections": (
            {
                # Beside the queue rather than under Admin: which
                # publishers are behind a paywall, what a subscription
                # costs and where to sign in are the same kind of
                # judgement, about the same datasets.
                "url": "review:paywalls",
                "label": "Paywalls",
                "note": (
                    "Publishers the pipeline cannot read, and the sign-in "
                    "that would let it."
                ),
            },
            {
                "url": "review:import_batches",
                "requires": IMPORT,
                "label": "Import",
                "note": "Upload a spreadsheet, map its columns, review the diff.",
            },
            {
                # An editor adds publishers to the datasets they hold (user,
                # 2026-12-08); the view asks for create and offers only those.
                "url": "datasets:source_create",
                "label": "Add a publisher",
                "requires": IMPORT,
                "note": "Create a source record and attach it to a dataset.",
            },
            {
                "site": "https://sources.localnewsimpact.org/",
                "label": "Source directory",
                "note": (
                    "The registry of local news outlets: the record of "
                    "record, its public widget and versioned exports."
                ),
            },
        ),
    },
    {
        "label": "Extraction",
        "requires": EDITOR,
        "sections": (
            {
                "url": "review:extraction_problems",
                "label": "Extraction problems",
                "note": (
                    "Publishers whose parser is producing unusable bodies, "
                    "reported from the queue."
                ),
            },
        ),
    },
    {
        # ROADMAP item 19. The operator's view: is anything running, is it
        # failing, how far has it got. Item 8's per-dataset page answers
        # "how is this dataset doing" and shares these queries.
        "label": "Processing",
        "requires": EDITOR,
        "sections": (
            {
                "url": "explorer:processing",
                "label": "Live Logs",
                "note": (
                    "What the pipeline is doing now: runs, domains being "
                    "worked, and the errors it reported."
                ),
            },
            {
                "url": "explorer:blocked",
                "label": "Blocked",
                "note": (
                    "Everything standing between a discovered URL and a "
                    "finished article, and which publishers account for it."
                ),
            },
        ),
    },
    {
        "label": "Admin",
        "requires": ADMIN,
        "sections": (
            {
                # Its own `requires`, not the group's. ROADMAP item 1 put
                # spend on `write`: a management fact, not an
                # administrative one, so an editor sees it for the
                # datasets they write. Inheriting ADMIN here would take a
                # page away from the people it was opened to.
                #
                # It lived in a group of its own for that reason. One
                # section is not a group, and a header that exists to
                # host a single link is a header a reader has to read
                # before they can skip it. Item 19's Production group is
                # where this belongs once that exists.
                "url": "explorer:costs",
                "requires": EDITOR,
                "label": "Cost",
                "note": (
                    "Recorded against billed, the cache discount, "
                    "per dataset and model."
                ),
            },
            {
                # An editor manages the datasets they hold, so the page is
                # theirs too (the view asks for create; this must agree).
                "url": "datasets:list",
                "requires": IMPORT,
                "label": "Datasets",
                "note": (
                    "Dataset and source records, enrichment profiles, "
                    "gazetteer status."
                ),
            },
            {
                "url": "accounts:users",
                "label": "Users",
                "note": "Who can sign in, their role, and when they last did.",
            },
            {
                "url": "accounts:roles",
                "label": "Roles",
                "note": "Role assignment: viewer, editor, admin.",
            },
            {
                "url": "review:schema",
                "label": "Record schema",
                "note": (
                    "What a publisher record is: which fields are needed, "
                    "and the words each accepts."
                ),
            },
            {
                "url": "review:nightly_reconciliation",
                "label": "Nightly reconciliation",
                "note": (
                    "Which datasets and story dates the nightly run checks, "
                    "and what is still open in each."
                ),
            },
            {
                "url": "review:audit_log",
                "label": "Audit log",
                "note": "Every mutating action, append-only, before and after.",
            },
        ),
    },
)


def _reaches(user, app, requirement):
    """Does this person reach a section with this requirement?

    There is no precedence to apply. The three global groups needed one --
    an editor implied a viewer -- but a privilege answers for itself, and
    a person holding `write` on one dataset and `read` on another reaches
    both kinds of section without any role being ranked above another.
    """
    if requirement == ADMIN:
        return is_application_admin(user, app)
    return has_privilege_anywhere(user, app, requirement)


def requires_for(group, section):
    """The role a section actually needs: its own, or its group's."""
    return section.get("requires", group["requires"])


def _rendered(section):
    """A section with its link resolved, for a template to render.

    `href` is the one thing markup needs; `url` survives so the active
    marker can still compare route names, and is absent on sections that
    point at another service.
    """
    from django.urls import reverse

    site = section.get("site")
    return {
        "label": section["label"],
        "note": section["note"],
        "href": site or reverse(section["url"]),
        "url": None if site else section["url"],
        "external": bool(site),
        # Whether the nav shows how much is waiting (review/nav_counts.py).
        "counted": bool(section.get("counted")),
    }


def groups_for(user, app=None):
    """The navigation groups this person sees, in order, each carrying
    only the sections they reach. A group with nothing left is absent
    rather than empty.

    Takes a user rather than a role, because a person now holds several
    roles across datasets and no single one of them describes what they
    can see.
    """
    from accounts.decorators import APP

    app = app or APP
    if user is None:
        return ()
    groups = []
    for group in SECTION_GROUPS:
        visible = tuple(
            _rendered(section)
            for section in group["sections"]
            if _reaches(user, app, requires_for(group, section))
        )
        if visible:
            groups.append({"label": group["label"], "sections": visible})
    return tuple(groups)


def internal_sections():
    """Sections backed by a Datadesk view, paired with the role they
    require. Sections pointing at another service are excluded: there is
    no local view to guard."""
    return tuple(
        (section, requires)
        for section, requires in all_sections()
        if not section.get("site")
    )


def external_sections():
    """Sections pointing at another LNIC service."""
    return tuple(section for section, _ in all_sections() if section.get("site"))


def all_sections():
    """Every section, flat, paired with the role it effectively requires."""
    return tuple(
        (section, requires_for(group, section))
        for group in SECTION_GROUPS
        for section in group["sections"]
    )
