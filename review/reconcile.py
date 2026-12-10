"""Making the record agree with what a reviewer said about it.

A review decision changes one column at the moment it is made, and
nothing afterwards checks that the rest of the record agrees. Measured
after 810 discovery and 3,602 extraction decisions: 100 articles exist
for URLs a reviewer called "not a story", 58 of them enriched and 16
published; all 16 "re-extract" articles are still paused; 17 rejected
articles sit at `labeled`, queued to be enriched.

None of that is a failed write. Each decision did what it was written to
do. This is the part nobody wrote.

See `MizzouNewsCrawler/docs/QUEUE_RECONCILIATION.md` for the rules and
what they were measured against.

WHY HERE. The reconciler needs to read dispositions and write crawler
statuses, and this console is the only thing that already holds both:
`review_reviewdecision` in its own database, `crawler_rw` for the other.
`Article.status` and `CandidateLink.status` are both inside the write
boundary (`services.WRITABLE`), so every change goes through the audited
path rather than around it. Putting it in the crawler would mean giving
the crawler credentials for this database to read a table it otherwise
has no business in.
"""

from dataclasses import dataclass, field

#: Statuses a record is finished at. Nothing here moves one of these.
TERMINAL = ("enriched", "enrichment_skipped", "not_article")

#: What the crawler's three BigQuery syncs select on. An article outside
#: this set is not published, which is how retraction works: no deletes,
#: and `article_geoids` now carries the same filter so a retracted
#: story's counties leave with it.
PUBLISHED = ("enriched", "enrichment_skipped")

#: Where a record goes when a reviewer says it should never have been
#: fetched. Terminal, and outside `PUBLISHED`.
REJECTED = "not_article"

#: What extraction selects, and it is a LINK status. An article sent
#: back for a fetch has to reach its link: extraction reads
#: `candidate_links.status`, so setting an article status schedules
#: nothing. See docs/PIPELINE_STATES.md.
FETCHABLE_LINK = "article"

#: A link rewound for another fetch. Extraction serves it and writes the
#: status the new capture earns; nothing here moves it.
from review.dispositions import NOT_A_STORY_CLAIMS  # noqa: E402
from review.dispositions import PIPELINE_REWINDS  # noqa: E402
from review.dispositions import STORY_RULINGS  # noqa: E402
from review.dispositions import REFETCH_LINK_STATUS as REFETCH_LINK  # noqa: E402

#: What classification selects (`analyze` defaults to
#: `['cleaned','local']`). There is no article status meaning "clean me
#: again" -- cleaning happens inside extraction and `cleaned` is its
#: output -- so this is where a record with a usable body goes back to.
CLASSIFIABLE = "cleaned"


@dataclass
class Change:
    """One record, and the reason it is being moved."""

    model: str
    pk: str
    field: str
    before: str
    after: str
    rule: str


@dataclass(frozen=True)
class Rework:
    """A record a rewind handed to a crawler stage.

    The status change alone schedules nothing housekeeping can find: every
    stage selects by status, and a rewound record shares its status with
    the whole backlog. This is the row that says which records were asked
    for. The crawler closes it and queues the stage after it.
    """

    record_type: str
    record_id: str
    stage: str
    reason: str


#: The crawler stages housekeeping runs, in order. `discovered` is not
#: here: discovery and URL verification are the pipeline's own crons, and
#: housekeeping starts at records ready for extraction. A rule that wants
#: a stage outside this set is asking for something no workflow runs.
HOUSEKEEPING_STAGES = ("extract", "classify", "enrich")

#: Link statuses that record what a fetch of the page got: gone, a PDF, no
#: story on it, or the story already held under another URL. Each is the
#: page's answer; none is a status a discovery ruling should undo.
FETCH_ANSWERED = frozenset(
    {"404", "410", "not_found", "pdf_document", "no_story_text", "duplicate"}
)

#: The status a record must already carry for a stage to select it. A row
#: written against any other status sits open forever, because the stage
#: reads `pipeline_rework` AND its own status filter.
STAGE_SELECTS = {
    # `refetch` too: extraction serves a link rewound for another fetch.
    "extract": ("article", REFETCH_LINK),
    "classify": ("cleaned", "local"),
    "enrich": ("labeled",),
}


@dataclass
class Plan:
    """Everything a run would do, before it does any of it.

    Rules propose; the plan resolves. A record is the unit: two rules
    that agree about one move it once, and two that disagree move it not
    at all. Before this, the last rule to run won -- silently, and only
    because the two rules that overlapped on the first night happened to
    agree.
    """

    proposals: list = field(default_factory=list)
    changes: list = field(default_factory=list)
    #: Records already in the right status that nothing has asked a stage
    #: to carry. No status to write; only the missing request.
    repairs: list = field(default_factory=list)
    rework: list = field(default_factory=list)
    skipped: list = field(default_factory=list)

    def add(self, model, pk, fieldname, before, after, rule, stage=None):
        """Propose a move, and the stage it owes afterwards, if any.

        A record ALREADY in the target status still owes the stage its
        work when nothing has asked for it. The status change and the
        rework row are two writes -- they cannot be one transaction,
        because the audit entry lands in a different database -- so a run
        that dies between them leaves a record moved and unasked-for, and
        the next run sees the status it wanted and plans nothing. Two
        production articles were stranded that way: moved to `cleaned` by
        a run whose row insert was refused, then invisible to every run
        after it.

        So a no-op move with a stage is a REPAIR: no status change, and a
        rework row if there is not one already. A no-op with no stage is
        nothing at all.
        """
        if stage is not None:
            assert stage in HOUSEKEEPING_STAGES, stage
            assert after in STAGE_SELECTS[stage], (stage, after)
        if (before or "") == (after or ""):
            if stage is not None:
                self.proposals.append(
                    (Change(model, pk, fieldname, before or "", after, rule), stage)
                )
            return
        self.proposals.append(
            (Change(model, pk, fieldname, before or "", after, rule), stage)
        )

    def refuse(self, pk, why):
        self.skipped.append((pk, why))

    def resolve(self):
        """Turn proposals into changes, one per record.

        A record two rules disagree about is refused with both answers in
        the reason, and owes nothing: the rework row is the instruction,
        and a refusal is the absence of one.
        """
        by_record = {}
        for change, stage in self.proposals:
            by_record.setdefault((change.model, change.pk), []).append((change, stage))

        for (model, pk), entries in by_record.items():
            wanted = {c.after for c, _ in entries}
            if len(wanted) > 1:
                rules = ", ".join(sorted(f"{c.rule} -> {c.after}" for c, _ in entries))
                self.refuse(pk, f"rules disagree about this {model}: {rules}")
                continue
            change, stage = entries[0]
            if change.before != change.after:
                self.changes.append(change)
            else:
                # A repair: the record is already where the stage looks,
                # and only the request for work is missing.
                self.repairs.append(change)
            if stage is None:
                continue
            record_type = "article" if model == "article" else "candidate_link"
            row = Rework(record_type, pk, stage, change.rule)
            if row not in self.rework:
                self.rework.append(row)
        return self

    def by_rule(self):
        counts = {}
        for change in self.changes:
            counts[change.rule] = counts.get(change.rule, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))

    def retracted(self):
        """Changes that take an article out of BigQuery.

        Counted separately because it is the only thing here that is not
        ordinary processing: a story stops being published as local news.
        """
        return [
            c
            for c in self.changes
            if c.model == "article"
            and c.before in PUBLISHED
            and c.after not in PUBLISHED
        ]


def _decisions(queue, verbs=None):
    """The current decision about each subject in a queue.

    Decisions are a history, not a state: a person who said "not a story"
    and then "story" left both rows, and reading every row makes two rules
    disagree about a record the reviewer was clear on. The latest row for
    a subject is the verdict. Filtered by verb AFTER that, so a superseded
    verb disappears rather than still matching its own rule.
    """
    from review.models import ReviewDecision

    latest = {}
    for row in ReviewDecision.objects.filter(queue=queue).order_by(
        "-decided_at", "-id"
    ):
        latest.setdefault((row.subject_type, row.subject_id), row)
    rows = list(latest.values())
    if verbs:
        rows = [row for row in rows if row.verb in verbs]
    return rows


def _decided_at(queue):
    """When each subject in a queue was last decided about.

    The two queues ask about the same story from two ends -- discovery
    about the link, extraction about the article -- and a person can answer
    both. The later answer is the one they hold now. A rule that reads one
    queue and acts on the article must give way where the other queue has
    a later answer, or each rule enforces its own queue's verdict and the
    two overwrite each other night after night.

    Measured 2026-12-07: "Missouri lawmaker proposes repeal of stadium tax
    credit" was called not a story in discovery on 09-09 and restored as a
    story in the extraction queue on 09-13. The discovery rule retracted it
    again on 12-07, the first night it was anywhere but `not_article`.
    """
    return {row.subject_id: row.decided_at for row in _decisions(queue)}


def _answered_later(at, other, key):
    """Whether the other queue's answer about `key` is newer than `at`."""
    later = other.get(key)
    return later is not None and at is not None and later > at


def _latest_decision_at():
    """When a person last decided about each record, keyed as rework rows are.

    The extraction queue decides about an article, discovery about a link.
    A rework row answers the decision it was written for, and no later one:
    a story held, restored, held again and restored again is owed the work
    a second time. Counting any row, open or closed, as "already asked" left
    the second restore with nothing asking for it (plan item B9).
    """
    latest = {}
    queues = (("extraction", "article"), ("discovery", "candidate_link"))
    for queue, record_type in queues:
        for subject_id, at in _decided_at(queue).items():
            latest[(record_type, str(subject_id))] = at
    return latest


def _already_asked(row_type, record_id, done_at, requested_at, decided):
    """Whether a rework row already answers the latest decision about it.

    Open: the ask is outstanding, and asking twice is the same ask. Closed:
    only if it was written at or after the latest decision -- a row from
    before it answered an earlier decision.
    """
    if done_at is None:
        return True
    at = decided.get((row_type, str(record_id)))
    return at is None or requested_at is None or requested_at >= at


def plan_not_a_story(plan):
    """A URL that should never have been fetched, and everything
    downstream of it.

    The article is moved out of `PUBLISHED`, which removes it from every
    BigQuery sync. Its enrichment, CIN labels and entities are kept: they
    cannot reach a published figure once the status excludes them, and
    deleting them destroys the record of what the pipeline concluded --
    which is the set a reviewer disagreed with, and so the training data.
    """
    from explorer.models import Article

    decided = {
        row.subject_id: row.decided_at for row in _decisions("discovery", ["not_story"])
    }
    if not decided:
        return
    in_extraction = _decided_at("extraction")
    for article in Article.objects.filter(candidate_link_id__in=list(decided)).only(
        "id", "status", "candidate_link_id"
    ):
        if article.status == REJECTED:
            continue
        if _answered_later(
            decided.get(article.candidate_link_id), in_extraction, article.id
        ):
            continue
        plan.add(
            "article",
            article.id,
            "status",
            article.status,
            REJECTED,
            "discovery: not a story",
        )


#: Statuses that put a record back INTO the pipeline. A decision that wrote
#: one handed the record to a stage, and whatever that stage writes next is
#: the pipeline doing what was asked, not a contradiction of the reviewer.
#: Only a retraction nobody decided on is undone. `paused` is where
#: re-extraction looks.
BACK_INTO_THE_PIPELINE = {
    CLASSIFIABLE: "classify",
    "local": "classify",
    "labeled": "enrich",
    "paused": None,
}


def _status_decided(row):
    """The status an extraction-queue decision settled on, or None.

    `after` is what the decision wrote: the status the reviewer's chosen
    type becomes (`wire`, `opinion`, `obituary`, `enrichment_skipped`, ...),
    a rewind, or `not_article`. A rejection recorded before types existed
    carries no `after` and still means `not_article`.

    None for a decision that asked for the page to be fetched again: the
    status then is whatever the new capture earns, and extraction writes
    it.
    """
    wrote = row.wrote or {}
    if wrote.get("link_status"):
        return None
    if row.after:
        return row.after
    return REJECTED if row.verb == "reject" else None


def plan_rejected_in_extraction(plan):
    """What the extraction queue decided an article is, kept.

    The reviewer rejects a claim and says, in the list beside the verb,
    what the article actually is. The status that type becomes is written
    at decision time and recorded as the decision's `after`. This rule
    enforced `not_article` on every rejection instead, whatever the type:
    1,466 articles a reviewer called wire, opinion, an obituary, a
    paywalled stub or a garbage body sat at `not_article` on 2026-12-07,
    48 of the stubs out of the export. On 12-07 alone it retracted 233
    decided the day before (125 wire, 54 columns, 22 obituaries).

    Two kinds of decided status are kept differently:

      - a kind the pipeline never moves on from (`wire`, `opinion`,
        `obituary`, `enrichment_skipped`, `not_article`, ...) is enforced
        whatever the record now says, except that a stub ruling is not
        contradicted by a re-fetch that got the story: both statuses are
        published, and the full story is the better of the two;
      - a status that hands the record back to the pipeline (`cleaned`,
        `labeled`, `paused`) is restored only from `not_article`, a
        retraction nobody decided on. Anything else there is the stage
        doing its work.

    A `restore` is read the same way: it rewinds, so it falls in the
    second group.
    """
    from explorer.models import Article

    decided = {row.subject_id: row for row in _decisions("extraction")}
    rows = {
        pk: row
        for pk, row in decided.items()
        if row.verb in ("reject", "restore") and _status_decided(row)
    }
    if not rows:
        return
    in_discovery = _decided_at("discovery")
    for article in Article.objects.filter(id__in=list(rows)).only(
        "id", "status", "candidate_link_id"
    ):
        row = rows[article.id]
        if _answered_later(row.decided_at, in_discovery, article.candidate_link_id):
            continue
        wanted = _status_decided(row)
        kind = (row.wrote or {}).get("content_type") or row.value or ""
        if wanted in BACK_INTO_THE_PIPELINE:
            if article.status != REJECTED:
                continue
            plan.add(
                "article",
                article.id,
                "status",
                article.status,
                wanted,
                f"extraction: {row.verb}, back to {wanted}",
                stage=BACK_INTO_THE_PIPELINE[wanted],
            )
            continue
        if article.status == wanted:
            continue
        if wanted in PUBLISHED and article.status in PUBLISHED:
            continue
        plan.add(
            "article",
            article.id,
            "status",
            article.status,
            wanted,
            (
                "extraction: rejected"
                if wanted == REJECTED
                else f"extraction: {kind or wanted} is kept as {wanted}"
            ),
        )


def plan_kind_mismatch(plan):
    """A story whose kind forbids the state it is in.

    `lnic_contracts.discovery_verdict` maps a reviewer's kind to a link
    status, and it is the contract both sides read. This enforces that
    mapping rather than restating it: a reviewer who said "opinion"
    should not find the article enriched, which is what happened to 4
    opinion pieces and 20 columns before the mapping was applied at
    decision time.
    """
    from lnic_contracts import discovery_verdict

    from explorer.models import Article, CandidateLink

    decided = {
        row.subject_id: (row.value or "").strip()
        for row in _decisions("discovery", ["story"])
        if (row.value or "").strip()
    }
    if not decided:
        return

    links = {
        link.id: link
        for link in CandidateLink.objects.filter(id__in=list(decided)).only(
            "id", "status", "meta"
        )
    }
    # THE LINK AND ITS STORY MOVE TOGETHER (plan item B10). The story loop
    # below gives way where the extraction queue answered about the article
    # after this discovery ruling; this loop did not, so it moved the link
    # to `article` while the story stayed `labeled` -- 7 such pairs on
    # 2026-12-08. The same guard, read from the link's articles.
    decided_at = _decided_at("discovery")
    in_extraction = _decided_at("extraction")
    articles_of = {}
    for article_id, link_id in Article.objects.filter(
        candidate_link_id__in=list(decided)
    ).values_list("id", "candidate_link_id"):
        articles_of.setdefault(link_id, []).append(article_id)
    for link_id, kind in decided.items():
        link = links.get(link_id)
        if link is None:
            plan.refuse(link_id, "link no longer exists")
            continue
        if any(
            _answered_later(decided_at.get(link_id), in_extraction, article_id)
            for article_id in articles_of.get(link_id, ())
        ):
            continue
        if articles_of.get(link_id):
            # A LINK WITH A STORY TAKES ITS STATUS FROM THE STORY.
            #
            # The crawler's repair-link-status sets it every housekeeping
            # run, and the story loop below enforces the kind on the story
            # itself. Moving the link here too put two writers on one
            # column: on 2026-12-09 this rule moved 198 Mizzou links back to
            # `article` (139 obituaries, 30 opinion) that the repair had set
            # from their stories hours before, and the repair set them back.
            continue
        if link.status in FETCH_ANSWERED:
            # THE PAGE HAS ANSWERED. A 404 is the publisher's answer, and
            # moving the link back to `article` asks for the same page
            # again: three Mizzou links were fetched 87 to 90 times by
            # 2026-12-09, each ending 404, each moved back the same night.
            continue
        if link.status == REFETCH_LINK:
            # A fetch somebody asked for and extraction has not made yet.
            # Moving the link to `article` cancels it: the article already
            # exists, so extraction no longer serves the link and the
            # crawler closes its request unfetched. KOLR's "Greene County
            # pursuit ends" and two others were cancelled that way on
            # 2026-12-07, two hours after they were queued.
            continue
        verdict = discovery_verdict.build(
            verdict=discovery_verdict.IS_A_STORY, kind=kind, decided_by=""
        )
        wanted = discovery_verdict.link_status_for(verdict)
        # THE 449. `link_status_for` used to answer `discovered` --
        # verification's INPUT -- for a post-verification review, so a
        # reviewer's approval was handed back to the process it approved.
        # It now answers `article`, and this rule moves the links written
        # the old way as a matter of course: it compares each link's
        # current status against the contract's answer, whatever wrote it.
        #
        # A link this rule moves to `article` is verified and unfetched, so
        # it owes the fetch -- named here, by the rule that moves it,
        # because nothing downstream can tell the difference between a link
        # this run verified and the 4,802 already sitting at `article`.
        # Unless it already has an article: extraction skips those
        # (`NOT EXISTS` in its batch query), so the row would never close.
        owes_a_fetch = (
            wanted == FETCHABLE_LINK
            and not Article.objects.filter(candidate_link_id=link.id).exists()
        )
        plan.add(
            "candidate_link",
            link.id,
            "status",
            link.status,
            wanted,
            f"discovery: kind is {kind}",
            stage="extract" if owes_a_fetch else None,
        )

    # And the article, where one exists in a state the kind forbids. A
    # withheld kind is a kind no enrichment stage selects, so an article
    # sitting at a published status contradicts the reviewer -- unless the
    # extraction queue has said something about the article since.
    for article in Article.objects.filter(candidate_link_id__in=list(decided)).only(
        "id", "status", "text", "candidate_link_id"
    ):
        if _answered_later(
            decided_at.get(article.candidate_link_id), in_extraction, article.id
        ):
            continue
        kind = decided.get(article.candidate_link_id, "")
        verdict = discovery_verdict.build(
            verdict=discovery_verdict.IS_A_STORY, kind=kind, decided_by=""
        )
        wanted_link = discovery_verdict.link_status_for(verdict)

        # THE KIND DECIDES THE ARTICLE'S STATUS, WHATEVER IT IS NOW.
        #
        # `status_for` answers for the kinds no enrichment stage selects --
        # obituary, opinion, weather, and column, which is an opinion type.
        # An article of one of those is kept and never enriched, and the
        # status IS the instruction: there is no separate flag.
        #
        # This used to fire only on an article already in the export, so a
        # column sitting at `labeled` was left there -- and `labeled` is
        # what enrichment selects. Housekeeping then carried reviewed
        # columns and wire straight into enrichment: 2 columns and 3 wire
        # articles were in the enrich set, and 4 more columns had already
        # reached `enrichment_skipped` only because the content gate caught
        # them. CIN coding and model budget spent on opinion content a
        # reviewer had already named.
        wanted_article = discovery_verdict.status_for(verdict)
        if wanted_article and article.status != wanted_article:
            plan.add(
                "article",
                article.id,
                "status",
                article.status,
                wanted_article,
                f"discovery: {kind} is kept and never enriched",
            )
            continue

        if wanted_link == discovery_verdict.VERIFIED_STATUS:
            # An ordinary story. Nothing about the kind constrains the
            # article -- except that a superseded "not a story" decision
            # already retracted it, and nothing put it back. Latest-wins
            # makes the retraction rule stop firing; it does not undo
            # what an earlier night wrote. So an article at `not_article`
            # whose reviewer has since called it a story goes back to
            # classification, where a story with a body re-enters.
            if article.status == REJECTED:
                if (article.text or "").strip():
                    plan.add(
                        "article",
                        article.id,
                        "status",
                        article.status,
                        CLASSIFIABLE,
                        "discovery: restored, back to classification",
                        stage="classify",
                    )
                else:
                    plan.refuse(
                        article.candidate_link_id,
                        "restored, but the article has no body: needs a "
                        "method, not a status",
                    )
            continue
        # A withheld kind -- `wire`, `other`, `non_english` -- for which
        # `status_for` answers None because no article should exist at all.
        # One does, so it must not be published: an article the reviewer
        # called wire is excluded from the corpus by its status.
        if article.status in PUBLISHED:
            plan.add(
                "article",
                article.id,
                "status",
                article.status,
                kind,
                f"discovery: {kind} should not be published",
            )
        elif article.status in (CLASSIFIABLE, "local", "labeled"):
            # And must not be on its way there either. `labeled` is what
            # enrichment selects, so a wire article left at `labeled` is
            # one housekeeping run away from being enriched -- three were.
            plan.add(
                "article",
                article.id,
                "status",
                article.status,
                kind,
                f"discovery: {kind} is not enriched",
            )


def report_stalled_extractions(plan):
    """Articles extraction could not turn into text -- REPORTED, never
    re-queued.

    A re-fetch without knowing why the last one failed runs the same
    method against the same page and fails the same way. The telemetry
    says so plainly, and in two different ways:

      77 articles, `text IS NULL`, `pause_reason='null_text'`:
          telemetry `is_success = true`, HTTP 200, newspaper4k. The fetch
          worked. The parser produced nothing from a page that came back
          fine -- a paywall interstitial, or markup newspaper4k cannot
          read, or a body rendered in JavaScript. Re-queuing repeats it.
          These carry no review disposition either, so they are not this
          module's business except to be counted.

      16 articles, `text = ''`, a reviewer asked to re-extract:
          telemetry `is_success = false`. 15 only ever tried
          `http_fetch`; the 16th tried Selenium and failed. "Re-extract"
          as the reviewer meant it needs a DIFFERENT method, which no
          status change expresses.

    The empty-string group is also a gap in the pipeline rather than in
    this rule: housekeeping pauses on `text IS NULL`, so `text = ''`
    slips past it and is never parked with a reason.
    """
    from explorer.models import Article

    for article in Article.objects.filter(status="paused").only(
        "id", "status", "text", "metadata"
    ):
        reason = (article.metadata or {}).get("pause_reason")
        if reason == "null_text":
            plan.refuse(
                article.id,
                "extraction returned 200 and no text; needs a method, not a retry",
            )
        elif not (article.text or "").strip():
            plan.refuse(
                article.id,
                "extraction failed and left empty text; needs a method, not a retry",
            )


def plan_parked_by_review(plan):
    """Articles the review queue parked, which the queue's own verdict
    should release.

    101 paused articles carry no `pause_reason`, and 101 is exactly the
    number with an extraction-queue decision (49 reject, 36 accept, 16
    reextract). They were parked by review, not by a pipeline failure.

    `reject` has its own rule and reaches the status its type became. `reextract` is
    reported rather than applied, above. The rest hold a usable body and
    go back to `cleaned`, which is what classification selects (`analyze`
    defaults to `['cleaned','local']`), so they are labelled and enriched
    in the ordinary way.
    """
    from explorer.models import Article

    decided = {
        row.subject_id: row.verb
        for row in _decisions("extraction", ["restore", "accept"])
    }
    if not decided:
        return

    for article in Article.objects.filter(id__in=list(decided), status="paused").only(
        "id", "status", "text", "metadata"
    ):
        if (article.metadata or {}).get("pause_reason") == "null_text":
            continue
        if not (article.text or "").strip():
            # Nothing to classify. Reported by the rule above.
            continue
        verb = decided[article.id]
        plan.add(
            "article",
            article.id,
            "status",
            article.status,
            CLASSIFIABLE,
            f"review: {verb}, back to classification",
            stage="classify",
        )


def plan_work_a_disposition_still_owes(plan):
    """Every disposed record short of a terminal status owes the stage its
    current status is the input to.

    THE REQUIREMENT. A review decision puts a record back into the
    pipeline. From there it has to reach a terminal status -- in the
    export, or deliberately not enriched -- and nothing else will carry
    it: the pipeline's own crons are suspended, and every stage selects by
    status, so a rewound record is indistinguishable from the backlog
    unless something names it. `pipeline_rework` names it. This rule keeps
    naming it at each step, and each stage queues the next as it finishes.

    A record is owed the stage its CURRENT status feeds:

        candidate_link at `article`   -> extract   (verified, unfetched)
        article at `cleaned`/`local`  -> classify
        article at `labeled`          -> enrich

    Terminal statuses owe nothing: `enriched` and `enrichment_skipped` are
    in the export, `not_article` is retracted, and `wire`, `obituary`,
    `opinion`, `weather` and `out_of_scope` are kinds no enrichment stage
    selects -- recording the kind IS the instruction to stop.

    WHY IT IS NOT A SWEEP. Every record is named by a disposition. Of 450
    articles at `cleaned`, 105 have one and 345 are the pipeline's own
    backlog, which is not asked for. Of 85,189 at `labeled`, 46.

    A row already present, open, or closed after the latest decision about
    the record, means the record has been asked for: a stage carried it, and
    the disposition never goes away, so re-asking on it would redo the work
    every night forever. A closed row from BEFORE the latest decision answered
    an earlier one, and the new decision earns its own row (plan item B9).
    """
    from lnic_contracts import discovery_verdict

    from explorer.models import Article, CandidateLink, PipelineRework

    #: Status a record is sitting in -> the stage that takes it.
    ARTICLE_READY_FOR = {
        CLASSIFIABLE: "classify",
        "local": "classify",
        "labeled": "enrich",
    }
    LINK_READY_FOR = {FETCHABLE_LINK: "extract"}

    #: Dispositions that put a record back into the pipeline. A rejection
    #: takes it out, and has its own rule.
    decided_articles = {
        row.subject_id: row.verb
        for row in _decisions("extraction", ["accept", "restore", "reextract"])
    }
    # A KIND THAT ASSIGNS A STATUS OWES NO STAGE.
    #
    # `obituary`, `opinion`, `weather` and `column` are kept and never
    # enriched, and `wire`, `other` and `non_english` are never fetched. For
    # all of them the status IS the instruction, and `plan_kind_mismatch`
    # writes it -- so claiming the article here as well put two rules in
    # disagreement about one record, and the conflict guard then refused
    # BOTH. A reviewed column sat at `labeled` with nothing moving it, one
    # housekeeping run from being enriched.
    decided_links = {}
    for row in _decisions("discovery", ["story"]):
        kind = (row.value or "").strip()
        if kind:
            note = discovery_verdict.build(
                verdict=discovery_verdict.IS_A_STORY, kind=kind, decided_by=""
            )
            if (
                discovery_verdict.status_for(note) is not None
                or kind in discovery_verdict.UNFETCHED_TYPES
            ):
                continue
        decided_links[row.subject_id] = kind or row.verb
    if not decided_articles and not decided_links:
        return

    owed = []

    # Links a decision restored that verification has since advanced to
    # `article`: verified URLs waiting to be fetched. Extraction skips a
    # link that already has an article (`NOT EXISTS` in its batch query),
    # so one that does is not owed a fetch.
    for link in CandidateLink.objects.filter(
        id__in=list(decided_links), status__in=list(LINK_READY_FOR)
    ).only("id", "status"):
        if Article.objects.filter(candidate_link_id=link.id).exists():
            continue
        owed.append(("candidate_link", link.id, LINK_READY_FOR[link.status], "story"))

    # Articles, whether the decision was about the article or about the
    # link in front of it: once an article exists, the article is what the
    # remaining stages act on.
    articles = Article.objects.filter(status__in=list(ARTICLE_READY_FOR)).only(
        "id", "status", "candidate_link_id"
    )
    for article in articles:
        verb = decided_articles.get(article.id)
        if verb is None and article.candidate_link_id in decided_links:
            verb = "story"
        if verb is None:
            continue
        owed.append(("article", article.id, ARTICLE_READY_FOR[article.status], verb))

    if not owed:
        return

    decided = _latest_decision_at()
    asked = {
        (row.record_type, row.record_id, row.stage)
        for row in PipelineRework.objects.filter(
            record_id__in=[record_id for _, record_id, _, _ in owed]
        )
        if _already_asked(
            row.record_type, row.record_id, row.done_at, row.requested_at, decided
        )
    }
    for record_type, record_id, stage, verb in owed:
        if (record_type, record_id, stage) in asked:
            continue
        model = "article" if record_type == "article" else "candidate_link"
        status = FETCHABLE_LINK if record_type == "candidate_link" else None
        if status is None:
            status = (
                next(st for st, sg in ARTICLE_READY_FOR.items() if sg == stage)
                if stage != "classify"
                else CLASSIFIABLE
            )
        plan.add(
            model,
            record_id,
            "status",
            status,
            status,
            f"review: {verb}, waiting for {stage}",
            stage=stage,
        )


@dataclass(frozen=True)
class Window:
    """One dataset and a publish-date window, named by the person running it.

    The two rules below release records parked before the rules that would
    have kept them moving existed. They are NOT nightly: run nightly they
    reached every dataset -- 38 WSU stories and 3 Mizzou stories outside
    March on the first dry run -- and those are not to be processed
    (decided 2026-12-10). They run only for the window given on the command
    line (`reconcile_queues --release DATASET --since --until`).
    """

    dataset_id: str
    start: object
    end: object


def _in_window(articles, window):
    from review.queue import _dated_within

    return articles.filter(dataset_id=window.dataset_id).filter(
        _dated_within(window.start, window.end)
    )


def plan_release_a_story_the_gate_held(plan, window):
    """A story a person ruled a story, held again by enrichment's gate.

    Rule, 2026-12-09: "Why would an automated gate hold a story we labeled
    as a story. If the content is lacking that is a new/different judgment
    than the admin ruling it is a story." The crawler's gate no longer
    holds such a story; this releases the ones it held before it learned
    that. Six Mizzou March stories sat at `in_review` in no queue -- the
    queue counted the claim as answered and hid them.

    Back to `labeled` for enrichment, which now enriches it or, where the
    content is lacking, ends it at `enrichment_skipped` with the reason.
    Only where the person's LATEST word is a story ruling: an accept of the
    hold made after it is the person agreeing with the gate.
    """
    from lnic_contracts import review_note as _contract

    from explorer.models import Article

    # A rejected not-a-story claim is the same ruling said the other way
    # round: "Notice of Election - April 2026" was held as not-news, the
    # claim was rejected, and the gate held it again (2026-12-10).
    # Only where the rejection handed the record back to the pipeline: a
    # reviewer who rejects the claim and says "wire" has ruled it wire,
    # and `plan_rejected_in_extraction` keeps that.
    ruled = {
        row.subject_id: row.verb
        for row in _decisions("extraction")
        if row.verb in STORY_RULINGS
        or (
            row.verb == "reject"
            and row.claim in NOT_A_STORY_CLAIMS
            and _status_decided(row) in BACK_INTO_THE_PIPELINE
        )
    }
    if not ruled:
        return
    held = _in_window(
        Article.objects.filter(id__in=list(ruled), status=_contract.IN_REVIEW),
        window,
    )
    for article in held.only("id", "status", "metadata"):
        note = (article.metadata or {}).get(_contract.METADATA_KEY) or {}
        if note.get("stage") != "enrichment":
            continue
        plan.add(
            "article",
            article.id,
            "status",
            article.status,
            "labeled",
            f"review: {ruled[article.id]}, a story the gate held",
            stage="enrich",
        )


def plan_fetch_a_bad_capture(plan, window):
    """A story whose body a person called garbage is owed a fetch.

    Rule (memory: a refetch or paywall-stub ruling means a re-fetch): "An
    article, but the body is garbage" says the capture is wrong, and the
    only thing that fixes a capture is fetching the page again -- logged in
    where the crawler holds a login, anonymously where it does not. The
    decision parked the story at `paused` and asked for nothing: twelve
    Mizzou March stories ruled that way in September were still parked on
    2026-12-09.

    Asked once per decision. A fetch that gets nothing better leaves the
    story where it was and closes its row `no_improvement`, and that row,
    written after the decision, is the answer: the story is not asked for
    again. A publisher the crawler will not serve (paused, or a login it
    needs and does not hold) is left alone; its stories wait with it.
    """
    from explorer.models import Article, PipelineRework
    from explorer.owed import _unservable_sources
    from review.dispositions import BAD_CAPTURE, REEXTRACT_TO

    decided = {
        row.subject_id: row
        for row in _decisions("extraction", ["reject"])
        if ((row.wrote or {}).get("content_type") or row.value or "") == BAD_CAPTURE
    }
    if not decided:
        return
    unserved = set(_unservable_sources().values_list("id", flat=True))
    articles = (
        _in_window(
            Article.objects.filter(id__in=list(decided), status=REEXTRACT_TO),
            window,
        )
        .select_related("candidate_link")
        .only(
            "id",
            "status",
            "candidate_link__id",
            "candidate_link__status",
            "candidate_link__source",
        )
    )
    for article in articles:
        link = article.candidate_link
        if link is None or link.status == REFETCH_LINK:
            continue
        if link.source_id in unserved:
            continue
        row = decided[article.id]
        if PipelineRework.objects.filter(
            record_type="candidate_link",
            record_id=link.id,
            requested_at__gte=row.decided_at,
        ).exists():
            continue
        plan.add(
            "candidate_link",
            link.id,
            "status",
            link.status,
            REFETCH_LINK,
            "extraction: the body is garbage, fetch it again",
            stage="extract",
        )


RULES = (
    plan_not_a_story,
    plan_rejected_in_extraction,
    plan_kind_mismatch,
    plan_parked_by_review,
    # After the rules that move records: a record this run has just moved
    # already carries its request, and this asks for the ones nothing did.
    plan_work_a_disposition_still_owes,
    report_stalled_extractions,
)


#: Run only for a named dataset and window (`Window`): the Active rows of
#: Nightly Reconciliation, or the one named on the command line. Never for
#: the whole corpus.
RELEASE_RULES = (
    plan_release_a_story_the_gate_held,
    plan_fetch_a_bad_capture,
)


def build_plan(release=None, windows=()):
    """What a run would do, without doing any of it.

    `release`, a `Window`, adds `RELEASE_RULES` for that dataset and window.
    `windows` are the Active rows of Nightly Reconciliation
    (review/nightly.py): the same rules, for each. Two windows that overlap
    propose the same move twice, and the plan resolves it to one.
    """
    plan = Plan()
    for rule in RULES:
        rule(plan)
    for window in [release, *windows]:
        if window is None:
            continue
        for rule in RELEASE_RULES:
            rule(plan, window)
    return plan.resolve()


def apply_plan(plan, user):
    """Carry out a plan through the audited write path.

    One audit entry per rule rather than per row: a reconciliation is one
    action with a reason, and 159 entries saying "not a story" is a log
    nobody reads. Grouped by model too, because `audited_update` takes
    rows of one model.

    The rework rows come last, and only for changes that were written: a
    row is an instruction to a crawler stage, and instructing a stage to
    work on a record whose status was not moved is how a run spends a
    night on nothing.
    """
    from explorer.models import Article, CandidateLink
    from review.services import audited_update

    models = {"article": Article, "candidate_link": CandidateLink}
    written = []
    grouped = {}
    for change in plan.changes:
        grouped.setdefault((change.rule, change.model, change.after), []).append(change)

    moved = set()
    for (rule, model_name, after), changes in grouped.items():
        model = models[model_name]
        rows = list(model.objects.filter(pk__in=[c.pk for c in changes]))
        if not rows:
            continue
        # A REWIND RESETS THE ATTEMPT COUNT, as a reviewer's does
        # (dispositions.py). "Wild Turkey Numbers Falling" was restored to
        # classification eight times between 2026-09-26 and 10-10 with its
        # count at 3: enrichment refused it at `labeled` on every run after,
        # and its re-check request held the 2026-12-07 housekeeping runs open.
        values = {"status": after}
        if model is Article and after in PIPELINE_REWINDS:
            values["enrichment_attempts"] = 0
        entry = audited_update(
            user,
            rows,
            values,
            action=f"reconcile:{model_name}",
            reason=f"{rule} ({len(rows)} rows)",
        )
        moved.update((model_name, str(row.pk)) for row in rows)
        written.append((rule, model_name, after, len(rows), entry.pk))

    # A repair has no status to write and its record is already where the
    # stage looks, so it counts as in place: the row is the only thing
    # missing.
    moved.update((c.model, str(c.pk)) for c in plan.repairs)
    _request_rework(plan, user, moved)
    return written


def _request_rework(plan, user, moved):
    """Write the outstanding-work rows for the records that moved.

    `ON CONFLICT DO NOTHING` is not available through the ORM's audited
    create, and the crawler's partial unique index would raise on a row
    that is already outstanding -- which happens whenever a run finds a
    record the crawler has not taken yet. So the outstanding rows are
    read first and those requests are skipped: asking twice is the same
    ask.
    """
    from explorer.models import PipelineRework
    from review.services import audited_create

    wanted = [row for row in plan.rework if (row.record_type, row.record_id) in moved]
    if not wanted:
        return None

    # Outstanding rows for a record this run MOVED: asking twice is the
    # same ask. For a repair the test is any row at all, open or closed --
    # a closed row means housekeeping already carried it, and the
    # disposition that sent it back never goes away, so re-asking would
    # redo the work every night forever.
    repaired = {(c.model, str(c.pk)) for c in plan.repairs}
    decided = _latest_decision_at()
    rows = PipelineRework.objects.filter(
        record_id__in=[row.record_id for row in wanted]
    ).values_list("record_type", "record_id", "stage", "done_at", "requested_at")
    outstanding = {
        (record_type, record_id, stage)
        for record_type, record_id, stage, done_at, requested_at in rows
        if done_at is None
        or (
            (record_type if record_type == "article" else "candidate_link", record_id)
            in repaired
            and _already_asked(record_type, record_id, done_at, requested_at, decided)
        )
    }
    fresh = [
        PipelineRework(
            record_type=row.record_type,
            record_id=row.record_id,
            stage=row.stage,
            reason=row.reason,
            requested_by=user.get_username(),
        )
        for row in wanted
        if (row.record_type, row.record_id, row.stage) not in outstanding
    ]
    if not fresh:
        return None
    return audited_create(
        user,
        fresh,
        action="reconcile:rework",
        reason=f"{len(fresh)} record(s) owe a crawler stage",
    )
