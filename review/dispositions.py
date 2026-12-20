"""Acting on a classification the pipeline made (SCOPE.md 2.3).

Automated triage removes an article from processing by writing a status.
Each status is a claim, and a person can accept it, reject it, or say the
fields themselves are missing.

WHY REJECT IS A STATUS REWIND AND NOT A RE-EXTRACTION
-----------------------------------------------------
The pipeline advances by status. Labeling promotes an article only
`if article.status in ("cleaned", "local")` (models/database.py); enrichment
selects `status = 'labeled'` and nothing else (enrichment/repository.py).

So an article removed at some stage is returned by putting its status back
to the stage before the one that erred. It has already been extracted --
every field the page offered is on the row -- and fetching the URL again
would produce the same result from the same page. Re-extraction was never
the remedy for a wrong verdict.

The exception is a body that is not there to rewind: extraction drops
`text` when it judges a body to be furniture, and on 788 rows it dropped
`content` too. Those need the archived HTML re-parsed, which is a
different thing from a decision about a verdict, and is offered only while
the 30-day archive still holds the page.
"""

from django.utils import timezone

#: Which stage made the claim, from what it left behind. Measured over the
#: corpus this separates 1,051 extraction rows from 207 enrichment rows
#: with no overlap on any column.
EXTRACTION = "extraction"
LABELING = "labeling"
ENRICHMENT = "enrichment"

#: Where REJECT puts the status back to. Labeling promotes from `cleaned`,
#: so anything decided at or before labeling rewinds there; enrichment
#: reads `labeled`, so its own mistakes rewind one step later.
REWIND_TO = {
    EXTRACTION: "cleaned",
    LABELING: "cleaned",
    ENRICHMENT: "labeled",
}

#: The statuses that mean "the pipeline should pick this up again",
#: derived from REWIND_TO rather than written out, so a new stage cannot
#: add a rewind target this does not know about.
PIPELINE_REWINDS = frozenset(REWIND_TO.values())

#: Where re-extraction puts the article.
#:
#: NOT `extracted`. That status asserts extraction succeeded -- the
#: extractor writes it only on success (utils/extraction_telemetry.py) --
#: and `pipeline_status` counts it as eligible for classification, so a
#: body-less row set to `extracted` would be queued for labelling with
#: nothing to label. Worse, housekeeping hunts exactly that shape:
#:
#:     UPDATE articles SET status = 'paused',
#:            metadata = jsonb_set(..., '{pause_reason}', '"null_text"')
#:      WHERE status = 'extracted' AND text IS NULL
#:
#: so the decision would be reverted by the next housekeeping run.
#:
#: `paused` is where such a row belongs and where housekeeping already
#: puts it. The article is out of the pipeline, `raw_gcs_path` says the
#: capture is there to rebuild it from, and the reason distinguishes a
#: body somebody asked to have rebuilt from one that merely arrived
#: empty.
REEXTRACT_TO = "paused"

#: The note's shape is not defined here. The crawler writes it and this
#: reads it, and each repository having its own copy of the key names is
#: what let a rename strand every held article -- two tests, neither able
#: to see the other. lnic_contracts is the one definition both import.
from lnic_contracts import discovery_verdict as _verdict  # noqa: E402
from lnic_contracts import review_note as _contract  # noqa: E402

from review import kernel  # noqa: E402

#: Where a record waits while somebody is deciding about it.
#:
#: A flagged record keeps a status the pipeline reads. Everything the queue
#: surfaces today is already held -- not_article, obituary and the rest are
#: selected by no stage -- but every field-level defect sits on `labeled`
#: articles, 85,246 of them, which enrichment picks up. Flag one of those
#: and it is enriched and exported before anybody looks.
#:
#: No stage selects `in_review`, so a record parked here is out of the
#: pipeline. `status_before` on the decision is how it gets back: ACCEPT
#: means the classification stands, which is not the same as leaving the
#: article wherever review put it.
IN_REVIEW = _contract.IN_REVIEW


def hold_for_review(article, stage, user=None):
    """Park a flagged article out of the pipeline until somebody decides.

    A flagged record otherwise keeps a status the pipeline reads. Every
    field-level defect sits on a `labeled` article -- 85,246 of them --
    which enrichment picks up, so a flag raised there is enriched and
    exported before anybody looks at it.

    Nothing releases a held record but a decision. There is no timeout,
    deliberately: what is a risk to the export is not knowable in advance,
    so the safe default is to stop and ask. Reviews piling up is not a
    failure of the queue, it is the pipeline telling you how often it is
    wrong.

    Returns the status the article was holding, which is what ACCEPT puts
    back.
    """
    from review.models import ReviewDecision

    was = getattr(article, "status", "")
    if was == IN_REVIEW:
        # Already held. Return what it was holding, from the note rather
        # than from the status, which now says in_review.
        return status_before_review(article) or was

    # Already answered? Then it is not a question any more, and holding it
    # would park a record on a decision somebody already made.
    if ReviewDecision.objects.filter(
        subject_type="article",
        subject_id=str(article.pk),
        question=question_for(was, stage),
    ).exists():
        return was

    meta = article.metadata or {}
    if isinstance(meta, str):
        import json

        try:
            meta = json.loads(meta)
        except ValueError:
            meta = {}
    # Built by the contract, which refuses a status_before of `in_review`
    # -- what a caller gets by reading `status` after applying the hold,
    # and the defect that once made this a one-way door.
    article.metadata = _contract.into_metadata(
        meta,
        _contract.build(claim=was, status_before=was, stage=stage),
    )
    article.status = IN_REVIEW
    article.save(update_fields=["status", "metadata"])
    return was


def answered_questions(article_ids):
    """Which (article, question) pairs already have a decision.

    The queue asks this so a settled question is not asked twice, and so a
    NEW question about the same article still is.
    """
    from review.models import ReviewDecision

    return set(
        ReviewDecision.objects.filter(
            subject_type="article", subject_id__in=list(article_ids)
        ).values_list("subject_id", "question")
    )


#: What a finished re-work came to, in a reviewer's words. An outcome not
#: here is shown as written.
REWORK_OUTCOMES = {
    "extracted": "fetched and extracted",
    "article": "fetched and extracted",
    "404": "page gone (404)",
    "paywall": "still a paywall stub",
    "not_article": "not an article",
    "no_story_text": "no story text",
    "failed_max_attempts": "the fetch failed every retry",
    "refetch_cleared": "the re-fetch was cancelled",
    "enriched": "enriched",
    "in_review": "held for review",
    "enrichment_skipped": "enrichment skipped",
}


#: How a rework's recorded reason begins, and what that was in words.
_ASKED = (
    ("refetch:", "Fetched again"),
    ("review: restore", "Restored"),
    ("review: accept", "Accepted"),
    ("extraction: reject", "Rejected"),
    ("discovery:", "Discovery"),
)


def _what_was_asked(reason: str) -> str:
    """The rework's reason, as what somebody asked for."""
    reason = (reason or "").strip()
    for prefix, said in _ASKED:
        if reason.lower().startswith(prefix):
            rest = reason[len(prefix) :].strip(" :,")
            while rest.lower().startswith("refetch:"):  # "refetch: refetch: ..."
                rest = rest[len("refetch:") :].strip()
            return f"{said}: {rest}" if rest else said
    return reason or "Worked on again"


def history_for(articles):
    """What each of these articles has been through before: every time the
    pipeline was asked to work on it again, and what came of it.

    {article id: [{"at", "by", "what", "came_to", "done"}]}, oldest first.
    From the crawler's own `pipeline_rework` rows, on the article or on its
    link -- one query for the page. A story that comes back to the queue
    after a re-fetch looked like a first visit; this says it is not.
    """
    from django.db.models import Q

    from explorer.models import PipelineRework

    ids = {str(a.id) for a in articles}
    by_link = {
        str(a.candidate_link_id): str(a.id)
        for a in articles
        if getattr(a, "candidate_link_id", None)
    }
    history = {i: [] for i in ids}
    rows = PipelineRework.objects.filter(
        Q(record_type="article", record_id__in=list(ids))
        | Q(record_type="candidate_link", record_id__in=list(by_link))
    ).order_by("requested_at")
    for row in rows:
        if row.record_type == "article":
            article_id = row.record_id
        else:
            article_id = by_link.get(row.record_id)
        if article_id not in history:
            continue
        who = (row.requested_by or "").split("@")[0]
        history[article_id].append(
            {
                "at": row.requested_at,
                "by": who,
                "what": _what_was_asked(row.reason),
                "came_to": (
                    REWORK_OUTCOMES.get(row.outcome, row.outcome or "")
                    if row.done_at
                    else "not done yet"
                ),
                "done": row.done_at is not None,
            }
        )
    return history


#: A ruling, in a reviewer's words, by the verb that made it. A verb not
#: here is shown as written.
_RULED = {
    "restore": "sent back as a story",
    "accept": "left as it was",
    "reextract": "sent to be extracted again",
    "fetch_again": "asked for a new fetch",
    "fetch_logged_in": "asked for a logged-in fetch",
}


def rulings_for(article_ids):
    """Every ruling a person has already made on these stories, oldest first.

    {article id: [{"at", "by", "what", "why", "excluded"}]}.

    NOT keyed on the question, which is what `decisions_for` does and what
    hid these. A decision answers one question, so a story ruled `wire` in
    September and later carried to `not_article` came back asking a new
    one -- "is this a story?" -- and its row showed nothing: no decision,
    and "No earlier attempts". The reviewer said yes, it is a story, and
    the restore sent it through classification as if new. On 2026-12-06
    that returned 93 Missouri stories a person had ruled wire to the local
    set.

    `excluded` marks a ruling that took the story OUT of local reporting
    (wire, obituary, opinion ...). It is what the row warns about: a
    restore from here undoes a decision somebody made.
    """
    from review.models import ReviewDecision

    rulings = {str(i): [] for i in article_ids}
    rows = ReviewDecision.objects.filter(
        subject_type="article", subject_id__in=list(rulings)
    ).order_by("decided_at")
    for row in rows.select_related("decided_by"):
        # A rejection names what the story is instead. One that leaves it
        # in the export (a paywall stub kept unenriched) excluded nothing.
        excluded = (
            row.verb == REJECT
            and bool(row.after)
            and row.after not in EXPORTED_STATUSES
        )
        what = (
            f"ruled {row.after.replace('_', ' ')}"
            if excluded
            else _RULED.get(row.verb, row.verb.replace("_", " "))
        )
        rulings[row.subject_id].append(
            {
                "at": row.decided_at,
                "by": getattr(row.decided_by, "username", "") or "",
                "what": what,
                "why": (row.reason or "").strip(),
                "excluded": excluded,
            }
        )
    return rulings


def decisions_for(article_ids):
    """The decision on each question asked of these articles.

    Keyed on (article id, question), NOT on the article. A decision answers
    a question -- `question_for(claim, stage)` -- and an article whose
    status has since changed is asking a new one. The list already knows
    this: `_without_answered` keys on (claim, status) and correctly brings
    such a row back. Keying the render on the article alone then found the
    OLD decision and drew the row as answered, with no buttons: present,
    and undecidable. That is the "18 rows came back permanently" defect
    the queue module records, and on 2026-09-13 it took 74 articles held
    with a fresh claim after a mislabelled rejection.

    One query for a page of rows. Used to render a decided row as decided
    rather than offering verbs that would be refused -- showing an answered
    question with live buttons is how somebody comes to believe they
    changed something they did not.
    """
    from review.models import ReviewDecision

    latest = {}
    for decision in ReviewDecision.objects.filter(
        queue=EXTRACTION_QUEUE_KEY,
        subject_type="article",
        subject_id__in=[str(i) for i in article_ids],
    ).order_by("decided_at"):
        latest[(decision.subject_id, decision.question)] = decision
    return latest


def current_question(article, stage):
    """The question this row is asking right now.

    A held article asks about its claim; any other asks about its status.
    The same key the submit path writes, so a decision is found only when
    it answered THIS question.
    """
    return question_for(claim_under_review(article) or article.status, stage)


#: The verbs, as names. They used to be class attributes on
#: ExtractionDecision, which made a vocabulary look like a property of a
#: table -- and the table is no longer where a decision is written. They
#: belong to the queue, and the queue declares them at the end of this
#: module.
ACCEPT = "accept"
#: The flag is wrong and the article is an ordinary story. The sources
#: queue's middle column: take the change the queue is implicitly
#: proposing, which here is "put it back".
RESTORE = "restore"
#: The flag is wrong in a specific way, and the list says which. The
#: sources queue's Fix, whose value is a list to pick from for the same
#: reason: a field with a right answer and a list of them should not
#: invite typing.
REJECT = "reject"
REEXTRACT = "reextract"
#: Fetch the page again. The body is missing or wrong because of how it was
#: captured -- before a login worked, before the paywall decoder, behind a
#: wall -- and the page itself is fine. Re-parsing the capture cannot help,
#: because the capture IS the problem; only a new request can. Until this
#: existed a row with no body offered Accept alone, and Accept keeps a real
#: story out of the export.
FETCH_AGAIN = "fetch_again"
#: The same, for a publisher the crawler holds credentials for: the fetch is
#: made as a subscriber. Offered instead of FETCH_AGAIN on those hosts, never
#: beside it -- extraction logs in on every credentialed host and refuses to
#: fetch one anonymously, so on such a host the two would be one request.
FETCH_LOGGED_IN = "fetch_logged_in"
FETCH_VERBS = (FETCH_AGAIN, FETCH_LOGGED_IN)

#: The verbs by which a person says "this is a story": put it back, or
#: fetch it again because the capture is wrong. The crawler reads the same
#: three (`src/enrichment/hold.py` STORY_RULINGS).
STORY_RULINGS = (RESTORE, *FETCH_VERBS)

#: The claims that say "this is not a story". A person who rejects one has
#: ruled the record a story, in the same sense as the verbs above (the
#: crawler's `src/enrichment/hold.py` NOT_A_STORY_CLAIMS, since #799).
NOT_A_STORY_CLAIMS = frozenset({"not_article", "not_news_gate", "boilerplate_dump"})

#: The link status extraction reads for a rewound link, and the note it reads
#: beside it (MizzouNewsCrawler src/pipeline/refetch.py: REFETCH, `mark`).
#: The article keeps its id, labels and history; extraction replaces its body
#: in place and the classify and enrich stages answer again from the new text.
#:
#: A cross-service fact restated here, like EXPORTED_STATUSES below: a
#: candidate for lnic-contracts at its next release.
REFETCH_LINK_STATUS = "refetch"
REFETCH_META_KEY = "refetch"

#: The statuses the export selects (MizzouNewsCrawler
#: src/enrichment/repository.py EXPORTABLE_STATUSES). Stated here because
#: a reviewer has to be told what a decision does to the export, and
#: `enrichment_skipped` is exported -- unenriched, but exported.
#:
#: A cross-service fact, and a candidate for lnic-contracts: it is
#: written by one service and read by another, and restating it is
#: exactly the drift that package exists to stop. Left here until the
#: next contract release rather than bundled into an unrelated one.
EXPORTED_STATUSES = ("enriched", "enrichment_skipped")


def _host_of(article):
    """The publisher an article came from, as a string."""
    link = getattr(article, "candidate_link", None)
    source = getattr(link, "source", None)
    return str(source) if source else ""


#: The statuses enrichment itself ends on (MizzouNewsCrawler
#: src/enrichment/repository.py TERMINAL_STATUSES). An article carrying
#: one of these has been all the way through.
ENRICHMENT_FINISHED = ("enriched", "enrichment_skipped", "out_of_scope")


def _enrichment_is_done_with_it(article):
    """Has enrichment already finished with this row?

    The distinction that decides what Reject can mean.

    An article excluded by a content-type call -- `not_article`,
    `obituary`, `wire` -- has a pipeline to be put back into, so "it is a
    real story, put it back" is a complete instruction.

    An article enrichment has finished with has no such place: it already
    went through. Rejecting the call on one of those is "the type is
    wrong", and the only useful next word is which type -- which is why
    the row will not submit without one.
    """
    return getattr(article, "status", "") in ENRICHMENT_FINISHED


#: What Restore denies, per status.
#:
#: Restore always writes the same thing -- the rewind status -- but what
#: a reviewer is SAYING differs by the row, and that is the half the
#: label was missing. On an `obituary` row the reviewer is saying it is
#: not an obituary; the classification is what gets dropped.
#:
#: Only the status is dropped. The detector's own record of what it
#: called and how confident it was is kept: it is evidence, nothing
#: downstream excludes on it, and it is the raw material for measuring
#: the detector against the decisions people make about it.
_RESTORE_DENIES = {
    "obituary": "It is not an obituary",
    "not_article": "It is a real story",
    "weather": "It is not a weather report",
    "opinion": "It is not opinion",
    "wire": "It is not wire copy",
    IN_REVIEW: "The flagged field is right",
}


def _what_restore_does(article):
    """What restoring does to THIS row.

    "It is an ordinary story — back to the pipeline" was true and told a
    reviewer almost nothing. Asked directly whether restoring an
    `obituary` removes the obituary call, the page had no answer on it:
    the one thing the verb actually writes is the status, and the label
    never named it.

    So it names it. On a row enrichment finished with, the choice is
    whether the story gets enriched at all; everywhere else it is which
    classification is being dropped.
    """
    if _enrichment_is_done_with_it(article):
        return "Enrich it — the story is there; back for enrichment, then export"
    denial = _RESTORE_DENIES.get(getattr(article, "status", ""))
    if denial:
        return f"{denial} — drop the call, back to the pipeline"
    return "It is an ordinary story — back to the pipeline"


def _what_reject_does(article):
    """What rejecting does to THIS row.

    "It is a real story, put it back" is the answer for a row excluded as
    not-an-article: there is a pipeline to put it back into.

    It is not the answer for one the pipeline has finished with. A
    scope-recorded article is `enrichment_skipped` and in the export, and
    it said "enrich it again" -- which is not a thing a reviewer wants,
    and read beside "Accept: stays in the export" both options said keep
    it. Rejecting that call means the type is wrong, and the only useful
    next word is which type.
    """
    if _enrichment_is_done_with_it(article):
        return "Wrong — say what it is below"
    return "It is a real story, put it back"


def _what_accept_does(article):
    """What accepting does to THIS row.

    On a finished article, nothing. Saying so is the point: "Stays in the
    export, unenriched" describes a state and left a reviewer working out
    for themselves whether the button would change it.
    """
    if getattr(article, "status", "") in EXPORTED_STATUSES:
        return "Nothing changes — it stays exported, unenriched"
    return "Nothing changes — it stays out of the export"


#: What a person can say an article actually is.
#:
#: Every one of these is a status the pipeline already writes (production,
#: 2026-09-04: obituary 4,475, weather 2,369, paywall 2,161, opinion
#: 2,061, not_article 1,258, out_of_scope 3,769). Nothing here invents a
#: vocabulary; it offers the one the crawler uses.
#:
#: Reject answers "the classification is wrong" when what the article
#: really is happens to be a news story. It does not answer "this is not
#: an obituary, it is a weather report", and a reviewer looking at a
#: 53,926-character bylined sports feature filed as an obituary needs to
#: be able to say which of the two they mean.
#: The one value in the list that is not a content type.
#:
#: "It is a real article, and the body is unusable" -- ROT47 that never
#: decoded, JavaScript that was captured instead of prose, a list of
#: states or counties where the story should be. The article is not
#: miscategorised; the capture is broken, and exporting it would export
#: the garbage.
#:
#: There is no status for it, and inventing one would be wrong: statuses
#: are the pipeline's (SCOPE.md §2.2). It goes to `paused` -- out of the
#: pipeline, out of the export, waiting for work -- and the decision
#: records what was wrong with it, so the cleaning that produced it can
#: be found and fixed rather than the row quietly disappearing.
BAD_CAPTURE = "text_is_garbage"


def _offered_types():
    """The type list with any revised labels applied."""
    from review.vocabulary import content_types

    return content_types()


#: What choosing a type does to the article's status.
#:
#: Choosing one always takes the article out of enrichment and, with one
#: exception, out of the export. It is not a note about the row: it is
#: what every later stage reads.
#:
#: The exception is a paywalled stub. Its text is a teaser or a login
#: wall, but the CIN label and the byline are real observations, so it is
#: exported and not enriched any further -- which is what
#: `enrichment_skipped` means. Writing the `paywall` status instead would
#: have taken it out of the export and lost them.
#:
#: `text_is_garbage` is not a type at all (see BAD_CAPTURE) and goes to
#: `paused`, where re-extraction looks.
#: A type whose status depends on where the article is, not on the type.
#:
#: "It is a news story" is the one answer that puts an article BACK, and
#: where back is depends on the stage that excluded it -- `cleaned` before
#: labelling, `labeled` after enrichment. A fixed status here would send
#: an enrichment-stage row to `cleaned` and re-run labelling on an article
#: that had already been through it.
REWIND = "__rewind__"

#: Extraction's OWN types: verbs about the capture rather than kinds of
#: URL. "It is a news story" puts the record back; a paywalled stub keeps it
#: exportable unenriched; "non-local" is a scope ruling. Everything else a
#: reviewer can name is a KIND, and the kinds are the contract's.
EXTRACTION_OWN_TYPES = (
    ("news", "News", REWIND),
    ("paywall", "Paywalled stub", "enrichment_skipped"),
    ("out_of_scope", "Non-local", "out_of_scope"),
    (BAD_CAPTURE, "An article, but the body is garbage", REEXTRACT_TO),
)

#: What each type a reviewer can choose becomes. Built from the contract
#: rather than restated: the story kinds land where WITHHELD_STATUS says
#: (a column is opinion), the not-a-story kinds where `not_story_status_for`
#: says (a section front has a status of its own; the rest are
#: `not_article`). The two queues used to carry their own lists and they
#: drifted -- extraction offered one word, "Not an article", for
#: seventeen things discovery could name, and a reviewer holding legal
#: notices reached for "Out of scope" instead. 61 rows.
TYPE_BECOMES = {
    **{value: status for value, _label, status in EXTRACTION_OWN_TYPES},
    **{kind: _verdict.WITHHELD_STATUS[kind] for kind, _label in _verdict.STORY_KINDS},
    **{
        kind: _verdict.not_story_status_for(kind)
        for kind, _label in _verdict.NOT_STORY_KINDS
    },
}

CONTENT_TYPES = (
    *({"value": v, "label": label} for v, label, _s in EXTRACTION_OWN_TYPES),
    *({"value": v, "label": label} for v, label in _verdict.STORY_KINDS),
    *({"value": v, "label": label} for v, label in _verdict.NOT_STORY_KINDS),
)


#: The queue this module declares. Named before the declaration so the
#: reader above can use it; the queue itself is built at the end of the
#: module, once its verbs and their apply function exist.
EXTRACTION_QUEUE_KEY = "extraction"


#: Where the hold records what it held, so the article can be put back.
#:
#: `status` is overwritten by IN_REVIEW, so the claim being reviewed and
#: the status to restore have to live somewhere else. metadata is where the
#: crawler already keeps this kind of note -- housekeeping writes
#: pause_reason there -- and it survives the round trip through a page load,
#: which an attribute on the instance does not.
REVIEW_META_KEY = _contract.METADATA_KEY


#: The keys the hold must record. The crawler writes them
#: (src/pipeline/review_hold.py) and this reads them; a key renamed on
#: either side strands every article held after the rename, because the
#: status to restore and the claim being reviewed both live here.
REQUIRED_NOTE_KEYS = _contract.REQUIRED_KEYS


def review_note(article):
    """What the hold recorded about this article, or {}."""
    return _contract.from_metadata(getattr(article, "metadata", None))


def note_is_readable(article):
    """Can this article be put back where it came from?

    An article on IN_REVIEW whose note cannot be read is stranded: the
    status to restore is gone, so ACCEPT has nothing to restore it to and
    it stays out of the pipeline for ever.

    The failure this guards is a rename across two repositories. The
    crawler writes the note and this reads it, and nothing enforces the
    shape jointly, so a key renamed on one side is invisible until an
    article is held and cannot be released.

    Reported rather than assumed away. Silently treating such an article
    as "never held" is how the data would go missing without anybody
    seeing it -- the queue shows it instead, saying what is wrong.
    """
    if getattr(article, "status", "") != IN_REVIEW:
        return True
    return _contract.is_readable(review_note(article))


def unreadable_note_reason(article):
    """What is wrong with the note, for a reviewer to read."""
    if note_is_readable(article):
        return ""
    note = review_note(article)
    if not note:
        return (
            "Held for review with no note recorded. The status it was held "
            "from cannot be recovered from the article, so it cannot be "
            "released automatically."
        )
    missing = _contract.missing_keys(note)
    return (
        "Held for review with an incomplete note — missing "
        f"{', '.join(missing)}. Written by the crawler and read here; a key "
        "renamed on either side strands the article."
    )


def status_before_review(article):
    """The status this article carried when review took it.

    Read from metadata rather than from an attribute. Held on the instance
    it survived exactly one function call: the status was overwritten by
    IN_REVIEW, the original was lost on the next page load, and ACCEPT then
    had nothing to put the article back to -- a one-way door.
    """
    return review_note(article).get("status_before", "")


def claim_under_review(article):
    """The claim being reviewed, which IN_REVIEW would otherwise hide.

    Once held, `status` says `in_review` and no longer says what was
    claimed -- so the question cannot be formed from it.
    """
    return review_note(article).get("claim", "")


def question_for(status, stage):
    """What is being asked, as a stable key.

    A decision answers a question, not an article. Keyed on the article
    alone, the first decision would silence every later question about it
    -- and an article whose byline is later found to be garbage is a new
    question, askable even though its classification was settled months
    ago.

    The claim and the stage that made it. Re-flagging the same claim
    produces the same key and stays answered; a different claim is a
    different question and surfaces.
    """
    return f"{status or 'unknown'}:{stage or 'unknown'}"


#: Written beside the status so the request is legible to whatever acts
#: on it, and distinguishable from housekeeping's own "null_text".
REEXTRACT_PAUSE_REASON = "reextract_requested"


def stage_of(article, enrichment=None, labels_updated_at=None):
    """Which stage decided this article's status.

    The enrichment row is the discriminator, and it is absolute: an
    article the enrichment gate ruled on always has one, and an article
    extraction ruled on never does.
    """
    if enrichment is not None:
        return ENRICHMENT
    if labels_updated_at is not None:
        return LABELING
    return EXTRACTION


def stage_of_row(article):
    """The stage of a queue row, from what the queue annotated on it.

    ONE ANSWER FOR THE PAGE AND FOR THE DECISION (plan item L7, 2026-12-08).
    The page asked `stage_of` with the row's enrichment fact and showed
    "enrichment"; applying the decision asked it with nothing and recorded
    "extraction". So a Restore of an enrichment hold rewound to `cleaned`
    instead of `labeled`, and its answer was filed under a question the
    crawler's enrichment hold never reads (src/enrichment/hold.py reads
    only its own stage) -- the hold was raised again and asked again.
    """
    return stage_of(
        article,
        enrichment=getattr(article, "enr_present", None),
        labels_updated_at=getattr(article, "labels_updated_at", None),
    )


def has_body_to_rewind_to(article) -> bool:
    """Is there anything for the pipeline to reprocess?

    Extraction drops `text` when it calls a body furniture, and on 788
    rows dropped `raw` as well. Rewinding one of those sends an empty
    body to the labeler, so Reject on it is not a decision anybody can
    act on.
    """
    return bool((getattr(article, "raw", "") or "").strip()) or bool(
        (getattr(article, "text", "") or "").strip()
    )


def can_reextract(article) -> bool:
    """Is the page as captured still in the archive?

    The bucket keeps 30 days. Without a path there is nothing to re-parse
    and the row is Accept-only.
    """
    return bool((getattr(article, "raw_gcs_path", "") or "").strip())


def _publisher_logs_in(article) -> bool:
    """Whether the crawler signs in to this article's publisher: it is
    marked as needing a login AND one is stored (`auth_secret_name`, the
    Secret Manager name the crawler reads). The flag alone offered "Fetch
    again, logged in" on publishers the crawler had no login for, and the
    fetch came back the same stub."""
    link = getattr(article, "candidate_link", None)
    source = getattr(link, "source", None)
    return bool(
        getattr(source, "requires_login", False)
        and getattr(source, "auth_secret_name", None)
    )


def _walled_without_a_login(article) -> bool:
    """A publisher that walls its stories and that the crawler cannot sign
    in to: fetching again brings back the same stub."""
    link = getattr(article, "candidate_link", None)
    source = getattr(link, "source", None)
    walled = bool(getattr(source, "has_paywall", False))
    return walled and not _publisher_logs_in(article)


def _what_fetching_again_does(article) -> str:
    if _walled_without_a_login(article):
        return (
            "No login is stored for this paywalled site, so the page will "
            "likely come back as the same stub. Add one on the Paywalls page."
        )
    return "Fetch the page again on the next extraction run"


#: The extraction type a reviewer picks for a teaser or a login wall.
PAYWALL_TYPE = "paywall"


def stub_is_final(article) -> bool:
    """Whether a paywalled stub is the last word on this article.

    Only when the publisher is marked as walling its stories
    (`has_paywall`) and the crawler holds no login for it
    (`requires_login`). Anywhere else the stub is the capture's fault: a
    site with no paywall is free to read, and a site the crawler can sign
    in to is read as a subscriber. A reviewer who calls those a paywalled
    stub is asking for the page again, and gets it -- logged in where the
    crawler has a login, anonymously where it does not.

    Recorded 2026-12-06: 20 March stories sat as paywall stubs on sites
    with no login, among them two complete KOMU stories of 2,960 and 8,004
    characters, and five Carpenter papers whose new sites are free.
    """
    link = getattr(article, "candidate_link", None)
    source = getattr(link, "source", None)
    if link is None:
        # Nothing to fetch, so the stub is all there will be.
        return True
    return bool(getattr(source, "has_paywall", False)) and not _publisher_logs_in(
        article
    )


def can_fetch_again(article) -> bool:
    """Is there a link to fetch, not already waiting to be fetched?"""
    link = getattr(article, "candidate_link", None)
    return link is not None and getattr(link, "status", None) != REFETCH_LINK_STATUS


def fetch_verb_for(article):
    """FETCH_LOGGED_IN on a publisher with credentials, else FETCH_AGAIN."""
    return FETCH_LOGGED_IN if _publisher_logs_in(article) else FETCH_AGAIN


def _ask_for_the_page_again(article, *, user, reason, logged_in):
    """Rewind the article's link the way the crawler's `refetch.mark` does.

    The link goes to `refetch`, which extraction selects; the note records who
    asked, why and what the link was, so a replaced body is never a body
    nobody asked for. Returns the note, for the article's metadata.
    """
    link = article.candidate_link
    note = {
        "by": _who(user),
        "reason": (reason or "").strip()
        or "a reviewer asked for the page to be fetched again",
        "at": timezone.now().isoformat(),
        "previous_link_status": link.status,
        "requested_from": "datadesk review",
        "logged_in": bool(logged_in),
    }
    link.status = REFETCH_LINK_STATUS
    link.save(update_fields=["status"])
    _owe_a_fetch(link, user=user, reason=note["reason"])
    return note


def _owe_a_fetch(link, *, user, reason):
    """Flag the rewound link for housekeeping, unless it already is.

    A rewind alone puts the link at `refetch`, which the GENERAL extraction
    queue serves -- beside every other link waiting to be fetched, and only
    when somebody runs a full extraction for that dataset. Housekeeping, which
    runs six times a day and serves only what is flagged in `pipeline_rework`,
    never saw it: a reviewer's "Fetch again" on a Mizzou story did nothing
    until an extraction was started by hand, because that dataset's scheduled
    pipeline is suspended.

    With the row, the next housekeeping run fetches the page, and then
    classifies and enriches the article through the flag it inherits from its
    link (MizzouNewsCrawler src/pipeline/rework.py, which learned the `refetch`
    status in #755). One outstanding row per link: asking twice is the same
    ask, and the crawler's partial unique index would refuse the second.
    """
    from lnic_contracts import pipeline_rework as _rework

    from explorer.models import PipelineRework
    from review.services import audited_create

    if user is None:
        # An audited write needs somebody to attribute it to. Without one the
        # rewind still stands and the general queue still serves it.
        return None
    outstanding = PipelineRework.objects.filter(
        record_type=_rework.CANDIDATE_LINK,
        record_id=str(link.id),
        stage=_rework.EXTRACT,
        done_at__isnull=True,
    ).exists()
    if outstanding:
        return None
    return audited_create(
        user,
        [
            PipelineRework(
                record_type=_rework.CANDIDATE_LINK,
                record_id=str(link.id),
                stage=_rework.EXTRACT,
                reason=f"refetch: {reason}",
                requested_by=_who(user),
            )
        ],
        action="review:refetch",
        reason="a reviewer asked for the page to be fetched again",
    )


def _who(user) -> str:
    if user is None:
        return "datadesk"
    return (
        getattr(user, "email", "") or getattr(user, "get_username", lambda: "")()
    ) or str(user)


def verbs_for(article, stage):
    """Which decisions this row can actually carry out.

    A verb that cannot be performed is not offered. Reject needs a body to
    return to the pipeline; re-extract needs the archived page.
    """
    verbs = [ACCEPT]
    if has_body_to_rewind_to(article):
        # Restore wherever there is a body, including on rows enrichment
        # has finished with.
        #
        # This used to skip them, on the reasoning that an article that
        # already went through has nowhere to be put back into. That was
        # wrong, and it removed the one action those rows most need. An
        # `enrichment_skipped` row rewinds to `labeled`, which is the
        # status enrichment selects, so restoring it IS "enrich it" --
        # and it then exports enriched rather than exported-unenriched.
        #
        # It is not a no-op on the rows in the queue today. Every
        # `scope_recorded_not_excluded` row was written by the bulk March
        # update, not by the live gate, so its later enrichment steps
        # never ran at all. Only the sublabel was ever wrong here.
        verbs.append(RESTORE)
        # Reject is always available with a body: whatever the row is
        # now, a person can say what it should have been.
        verbs.append(REJECT)
    elif can_reextract(article):
        verbs.append(REEXTRACT)
    # Wherever the body may be the capture's fault rather than the page's,
    # which is any row this queue asks about: a missing body, a wall, a
    # teaser, a page judged furniture. Offered beside the others, never
    # instead of them.
    if can_fetch_again(article):
        verbs.append(fetch_verb_for(article))
    return verbs


def rewind_target(stage):
    """The status REJECT writes, or None where the stage is unknown."""
    return REWIND_TO.get(stage)


def _metadata_of(article):
    """The article's metadata as a mapping, whatever the driver returned.

    `json` columns come back parsed from psycopg3 and as text from
    anything that stores them as text, and a decision written over either
    shape has to merge with what is already there.
    """
    import json

    meta = getattr(article, "metadata", None)
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            meta = None
    return meta if isinstance(meta, dict) else {}


def record(
    article,
    *,
    decision,
    stage,
    user,
    reason="",
    label="",
    article_status="",
    content_type="",
):
    """Write the decision, and the status where the decision requires it.

    ACCEPT writes nothing to the crawler: the article's status already
    excludes it, so the only thing needed is that the queue stops asking.
    REJECT and REEXTRACT each write one field -- the status -- and differ
    only in how far back it goes.
    """
    from review.models import ReviewDecision

    # Read before the rewind. Taken afterwards this recorded the status
    # the decision PRODUCED rather than the claim it answered, so every
    # rejected row said it had been classified as "labeled".
    claimed = article_status or getattr(article, "status", "")

    # Where the article was before review held it. Only meaningful once a
    # record is parked in `in_review`; until then the claim IS the prior
    # status and the two agree.
    # The claim, and the status to restore, from the note the hold left.
    # Falls back to the current status for a record that was never held --
    # nothing the queue surfaces today is, and the two then agree.
    held_before = status_before_review(article)
    before = held_before or claimed
    if not article_status:
        claimed = claim_under_review(article) or claimed

    rewound = ""
    target = None
    if decision == ACCEPT:
        # The classification stands. If review parked the article, put it
        # back on the status it was flagged with -- leaving it in
        # `in_review` would hold it out of the pipeline for ever on the
        # strength of a decision that said nothing was wrong.
        if getattr(article, "status", "") == IN_REVIEW and before != IN_REVIEW:
            target = before
    elif decision == RESTORE:
        target = rewind_target(stage)
    elif decision == REJECT:
        # The disposition comes from the list, applied below. Rejecting
        # without one is refused before it reaches here.
        target = None
    elif decision in FETCH_VERBS:
        # The status stays. Extraction replaces the body in place and writes
        # the status the new capture earns; setting one here would assert a
        # verdict about a page nobody has fetched yet.
        target = None
    elif decision == REEXTRACT:
        # Out of the pipeline rather than back into it: there is no status
        # meaning "re-parse me", and the one that looks like it --
        # `extracted` -- asserts extraction succeeded and would be undone
        # by housekeeping.
        target = REEXTRACT_TO
    # The answer, written onto the article where the pipeline can see it.
    #
    # The console's own record is not enough. The crawler raises a hold
    # from the article's own fields, so a claim answered here is raised
    # again by the next run that reads those fields -- held, released,
    # held again, with the decision undone by a stage that never knew it
    # was made. The two databases do not join, so the fact has to travel
    # on the row.
    #
    # Merged into whatever metadata the article carries, never written
    # over it: the crawler keeps the hold note in the same column.
    answered = _contract.record_decision(
        _metadata_of(article),
        _contract.build_decision(claim=claimed, stage=stage, decision=decision),
    )

    # What the reviewer said it actually is, if they said. Refused rather
    # than guessed at: the value comes from a form, and a status this does
    # not recognise would be written straight through to the pipeline.
    said = (content_type or "").strip()
    bad_capture = said == BAD_CAPTURE
    if said and said not in TYPE_BECOMES:
        raise ValueError(f"{said!r} is not a content type this queue offers")

    # A paywalled stub is a capture to fetch again, not a verdict, unless the
    # publisher walls its stories AND the crawler holds no login for it. See
    # `stub_is_final`.
    stub_to_fetch = said == PAYWALL_TYPE and not stub_is_final(article)

    # A garbage body is a capture to fetch again too (rule: a bad-capture
    # ruling means a re-fetch). It used to park the story at `paused` and
    # ask for nothing; twelve Mizzou March stories sat there from September
    # to December. The story is still parked -- its garbage body is not
    # classified or exported -- until the fetch brings a better one.
    fetch_bad_capture = bad_capture and can_fetch_again(article)

    refetch_note = None
    if decision in FETCH_VERBS or stub_to_fetch or fetch_bad_capture:
        refetch_note = _ask_for_the_page_again(
            article,
            user=user,
            reason=reason,
            logged_in=(
                decision == FETCH_LOGGED_IN
                if decision in FETCH_VERBS
                else _publisher_logs_in(article)
            ),
        )
        answered = {**answered, REFETCH_META_KEY: refetch_note}
    article.metadata = answered
    written = ["metadata"]

    # The chosen type decides the status whatever the verb was: a corrected
    # type is not a note about the article, it is the article's status, and
    # every later stage reads that. Accept plus a type means the exclusion
    # was right and the reason was wrong.
    if said and not stub_to_fetch:
        # A final paywalled stub becomes `enrichment_skipped` -- exported,
        # not enriched again -- and everything else becomes a status no
        # stage selects. A broken capture is not a category at all and goes
        # where re-extraction looks.
        target = TYPE_BECOMES[said]
        if target == REWIND:
            # Back into the pipeline, at the point the stage rewinds to.
            target = rewind_target(stage)
    elif stub_to_fetch:
        # As for "Fetch again": the status stays, and extraction writes the
        # one the new capture earns.
        target = None

    if target:
        article.status = target
        written.append("status")
        rewound = target
        if target in PIPELINE_REWINDS:
            # A rewind that leaves the attempt count alone is not a rewind.
            #
            # Enrichment selects `status = 'labeled' AND enrichment_attempts
            # < max_attempts` (enrichment/repository.py). An article that
            # failed three times before anybody looked at it keeps that
            # count through the rewind, so it sits at `labeled` where no
            # stage will ever select it again: never enriched, never
            # exported, and no longer flagged, because the status it was
            # flagged on is the one the rewind took away. The record goes
            # quiet rather than coming back.
            #
            # The count is a record of what the pipeline tried on its own.
            # A person overruling the verdict is exactly the case where
            # those attempts should stop counting -- the judgement they
            # produced has just been rejected.
            article.enrichment_attempts = 0
            written.append("enrichment_attempts")
    article.save(update_fields=written)

    # One record for every queue in the console (review/models.py
    # ReviewDecision). ExtractionDecision is left with the rows migration
    # 0015 carried across and is written to no longer: two records for one
    # decision meant the read paths could disagree about what had been
    # decided, which they did -- a decided row rendered blank because the
    # writer and the reader had come apart.
    entry, _ = ReviewDecision.objects.update_or_create(
        subject_type="article",
        subject_id=str(article.pk),
        field="",
        question=question_for(claimed, stage),
        defaults={
            "queue": EXTRACTION_QUEUE_KEY,
            "subject_label": label or (getattr(article, "title", "") or "")[:300],
            "claim": claimed,
            "stage": stage,
            "verb": decision,
            "before": before,
            "after": target or before,
            # What the verb did, plus what the reviewer found. The
            # capture finding is recorded rather than only acted on: the
            # cleaning that produced it is the thing to fix, and a row
            # that merely disappears into `paused` says nothing about
            # which of ROT47, JavaScript or a county list it was.
            "wrote": {
                **({"rewound_to": rewound} if rewound else {}),
                # The publisher, with the finding. A garbage body is
                # rarely one story -- it is a site whose extraction is
                # wrong -- and counting them per publisher is the point
                # of recording it rather than only acting on it. The
                # decisions are in this database and the articles in the
                # crawler's, which do not join, so the host travels on
                # the row or the question cannot be asked at all.
                **(
                    {"body": "garbage", "host": _host_of(article)}
                    if bad_capture
                    else {}
                ),
                # The type a person chose, recorded whatever it was. The
                # status says where the article went; this says what
                # somebody decided it is, which is the thing worth
                # counting against a detector that keeps getting it
                # wrong.
                **({"content_type": said} if said else {}),
                # What was asked of the crawler, so "what did I send back
                # to be fetched" is a query rather than a memory.
                **(
                    {
                        "link_status": REFETCH_LINK_STATUS,
                        "logged_in": refetch_note["logged_in"],
                        "previous_link_status": refetch_note["previous_link_status"],
                    }
                    if refetch_note
                    else {}
                ),
            },
            "reason": reason,
            "decided_by": user,
            "decided_at": timezone.now(),
        },
    )
    return entry


# --- the extraction queue, declared ------------------------------------------
#
# The verbs were written into the template, three times over: the button
# text, the tooltip that says what will happen, and the tally in the dock.
# Here they are said once, and review/kernel.py renders and submits them.


def _apply_extraction(article, verb, value, user):
    """Carry out one extraction decision and say what it wrote.

    The rules are unchanged -- `record` still holds them -- so this is
    the shape the kernel needs, not a second implementation of the
    disposition.
    """
    stage = stage_of_row(article)
    entry = record(
        article,
        decision=verb.name,
        stage=stage,
        user=user,
        # The queue's qualifier: what the reviewer said it actually is,
        # given alongside the verb rather than instead of it.
        content_type=value,
        label=(getattr(article, "title", "") or "")[:300],
    )
    return {
        "label": entry.subject_label,
        "before": entry.before,
        "after": entry.after,
        "wrote": entry.wrote,
        "reason": entry.reason,
    }


EXTRACTION_QUEUE = kernel.register(
    kernel.Queue(
        key=EXTRACTION_QUEUE_KEY,
        subject_type="article",
        verbs=(
            kernel.Verb(
                name=ACCEPT,
                label="Accept",
                # Per row: what the current status does differs by row,
                # and one phrase for all of them was false on some.
                sublabel="The current status stands",
                sublabel_for=_what_accept_does,
                past="accepted",
                tone="accept",
            ),
            kernel.Verb(
                name=RESTORE,
                label="Restore",
                sublabel="It is an ordinary story — back to the pipeline",
                sublabel_for=_what_restore_does,
                past="restored",
                tone="reject",
            ),
            kernel.Verb(
                name=REJECT,
                label="Reject",
                # Always with the disposition. Rejecting a flag says the
                # call was wrong; the list says what it should have been,
                # and one without the other is half an answer. The
                # sources queue's Fix works the same way: a verb and the
                # value it writes, not two decisions to combine.
                sublabel="It is something else",
                past="rejected",
                takes_value=True,
                # Read when the row is rendered, not when this module is
                # imported: the words are revisable on the schema page,
                # and a list fixed at import offers whatever they were
                # when the process started.
                values=CONTENT_TYPES,
                values_for=_offered_types,
                tone="fix",
            ),
            kernel.Verb(
                name=REEXTRACT,
                label="Re-extract",
                sublabel="Re-parse the capture",
                past="sent for re-extraction",
                tone="fix",
            ),
            kernel.Verb(
                name=FETCH_AGAIN,
                label="Fetch again",
                sublabel="Fetch the page again on the next extraction run",
                sublabel_for=_what_fetching_again_does,
                past="sent to be fetched again",
                tone="fix",
            ),
            kernel.Verb(
                name=FETCH_LOGGED_IN,
                label="Fetch again, logged in",
                sublabel="Fetch the page again as a subscriber",
                past="sent to be fetched logged in",
                tone="fix",
            ),
        ),
        apply=_apply_extraction,
        # Which of the three a PARTICULAR row can carry out.
        verbs_for=lambda article: verbs_for(article, stage_of_row(article)),
    )
)
