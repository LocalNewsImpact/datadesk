"""A round is measured against its finish line, and the result is kept.

Whether new definitions passed their pilot is the decision the whole
programme turns on. The conditions are fixed numbers, "not yet" is never
shown as "no", and an evaluation that has been recorded is never
changed.

See docs/CIN_V2_DATADESK.md, WP8.
"""

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from accounts.models import DATADESK, Grant
from accounts.privileges import ADMIN
from review import cin_metrics
from review.classification import (
    GATE_FIRST_PAIR,
    RELIABILITY_TARGET,
    ClassificationCohort,
    ClassificationDecision,
    ClassificationSample,
    ClassificationStory,
    CodebookVersion,
    GateResult,
    LeadDecision,
    Round,
    V1Decision,
    counted_decisions,
    gate,
    hold_review,
    open_round,
    practice_agreement,
    record_lead_decision,
)

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


def test_the_thresholds_are_the_ones_the_procedure_states():
    """Alpha 0.80 is the condition; 83% is how it reads as a percentage."""
    assert (RELIABILITY_TARGET, GATE_FIRST_PAIR) == (0.80, 0.83)


@pytest.fixture
def coders(db):
    return [
        User.objects.create_user(n, email=f"{n}@localnewsimpact.org") for n in "abc"
    ]


def _pilot(civic, other, base=2):
    """A pilot over V1 stories: `civic` and `other` are how many of each,
    every one coded by V1 with the first two coders disagreeing on the
    civic ones and agreeing on the others."""
    version = CodebookVersion.v1()
    pilot = open_round("Pilot", Round.COMPARISON, base_coders=base)
    cohort = ClassificationCohort.objects.create(
        number=1, slug="cohort-1", round=pilot, codebook_version=version
    )
    for i in range(civic + other):
        is_civic = i < civic
        story = ClassificationStory.objects.create(
            id=f"v1:{i}",
            headline=f"h{i}",
            body="t",
            civic=is_civic,
            v1_outcome=ClassificationStory.NO_LABEL,
        )
        V1Decision.objects.create(
            story=story,
            group="A",
            primary_label="Civic Life" if is_civic else "Sports",
        )
        V1Decision.objects.create(
            story=story,
            group="C",
            primary_label="Civic information" if is_civic else "Sports",
        )
        ClassificationSample.objects.create(
            cohort=cohort,
            article_id=story.id,
            stratum="civic" if is_civic else "other",
        )
    return pilot, cohort


def _code(cohort, story, coders, labels):
    for coder, label in zip(coders, labels, strict=False):
        ClassificationDecision.objects.create(
            cohort=cohort,
            article_id=story,
            decided_by=coder,
            primary_label=label,
            codebook_version=cohort.codebook_version,
        )


def _civic(i):
    """Both civic categories get used, as they would be."""
    return "Civic information" if i % 2 else "Civic Life"


def _by_name(result):
    return {c["name"]: c for c in result["conditions"]}


def _readings(result):
    return {r["name"]: r for r in result["measures"]["first_pair"]}


def test_a_pilot_passes_when_every_alpha_is_met(coders):
    pilot, cohort = _pilot(civic=10, other=10)
    for i in range(10):
        _code(cohort, f"v1:{i}", coders, (_civic(i), _civic(i)))
    for i in range(10, 20):
        _code(cohort, f"v1:{i}", coders, ("Sports", "Sports"))
    result = gate(pilot)
    assert result["outcome"] == GateResult.PASS
    rows = _by_name(result)
    # Three conditions, each an alpha against 0.80.
    assert list(rows) == ["All stories", "Civic information", "Civic Life"]
    overall = rows["All stories"]
    assert overall["value"] == pytest.approx(1.0)
    assert (overall["n"], overall["threshold"]) == (20, 0.80)
    assert overall["low"] == pytest.approx(1.0) == overall["high"]
    assert rows["Civic Life"]["threshold"] == 0.80
    # Beside each, what V1 coders did on the same stories: they split on
    # every civic story, and never chose the same civic category.
    then = {r["name"]: r for r in result["measures"]["v1_stories"]}
    assert then["All V1 stories"]["value"] == pytest.approx(1.0)
    assert then["All V1 stories"]["v1"] < 0.80 and then["Civic Life"]["v1"] < 0
    assert result["measures"]["new_stories"] == []


def test_new_stories_count_toward_the_pass_and_are_reported_apart(coders):
    """A pilot holds V1 stories and new ones. It passes on all of them;
    the V1 stories are also shown against V1, and the new ones alone."""
    pilot, cohort = _pilot(civic=10, other=10)
    for i in range(10):
        ClassificationSample.objects.create(
            cohort=cohort,
            article_id=f"new-{i}",
            stratum=ClassificationSample.CATEGORY,
            inclusion_probability=1.0,
            model_label="Health",
        )
    for i in range(10):
        _code(cohort, f"v1:{i}", coders, (_civic(i), _civic(i)))
    for i in range(10, 20):
        _code(cohort, f"v1:{i}", coders, ("Sports", "Sports"))
    for i in range(10):
        # Coders split on every new story.
        _code(cohort, f"new-{i}", coders, ("Health", "Education"))
    result = gate(pilot)
    rows = _by_name(result)
    assert rows["All stories"]["n"] == 30
    assert rows["All stories"]["outcome"] == GateResult.FAIL
    v1_part = {r["name"]: r for r in result["measures"]["v1_stories"]}
    new_part = {r["name"]: r for r in result["measures"]["new_stories"]}
    assert v1_part["All V1 stories"]["value"] == pytest.approx(1.0)
    assert v1_part["All V1 stories"]["n"] == 20
    assert new_part["All new stories"]["n"] == 10
    assert new_part["All new stories"]["value"] < 0
    assert _readings(result)["The new stories"]["value"] == 0.0
    assert _readings(result)["All V1 stories"]["value"] == 1.0


def test_a_failed_pilot_says_when_the_weighted_figure_is_still_reliable(client, coders):
    """The pilot passes on the primary category alone. Where it fails
    there and coders chose each other's category as their secondary, the
    weighted figure says so, and the outcome stays a fail."""
    pilot, cohort = _pilot(civic=10, other=10)
    for i in range(10):
        for coder, (primary, secondary) in zip(
            coders,
            (
                ("Civic Life", "Civic information"),
                ("Civic information", "Civic Life") if i < 3 else ("Civic Life", ""),
            ),
            strict=False,
        ):
            ClassificationDecision.objects.create(
                cohort=cohort,
                article_id=f"v1:{i}",
                decided_by=coder,
                primary_label=primary,
                secondary_label=secondary,
                codebook_version=cohort.codebook_version,
            )
    for i in range(10, 20):
        _code(cohort, f"v1:{i}", coders, ("Sports", "Sports"))
    result = gate(pilot)
    assert result["outcome"] == GateResult.FAIL
    strict = _by_name(result)
    weighted = {r["name"]: r for r in result["measures"]["weighted"]}
    assert list(weighted) == list(strict)
    for name in strict:
        assert weighted[name]["value"] > strict[name]["value"]
        assert "outcome" not in weighted[name]
    assert strict["All stories"]["value"] < 0.80 <= weighted["All stories"]["value"]
    assert result["measures"]["crossover_credit"] == pytest.approx(0.7 / 0.9)

    admin = User.objects.create_user("admin", password="x")
    Grant.objects.create(user=admin, app=DATADESK, role=ADMIN, scope="")
    client.force_login(admin)
    body = client.get(reverse("review:cin_round", args=[pilot.pk])).content.decode()
    assert "With part credit for a second choice" in body and "78%" in body


def test_percent_agreement_is_shown_and_decides_nothing(coders):
    pilot, cohort = _pilot(civic=10, other=10)
    for i in range(10):
        _code(cohort, f"v1:{i}", coders, (_civic(i), _civic(i)))
    for i in range(10, 20):
        _code(cohort, f"v1:{i}", coders, ("Sports", "Sports"))
    result = gate(pilot)
    rows = _readings(result)
    civic = rows["The civic stories"]
    assert (civic["value"], civic["n"]) == (1.0, 10)
    assert civic["v1"] == 0.0 and rows["The other stories"]["v1"] == 1.0
    assert civic["low"] < 1.0 and civic["high"] == pytest.approx(1.0)
    assert all("outcome" not in row and "threshold" not in row for row in rows.values())
    assert result["measures"]["first_pair_reading"] == 0.83


def test_one_alpha_missed_fails_the_pilot_and_names_it(coders):
    pilot, cohort = _pilot(civic=10, other=10)
    for i in range(10):
        # Coders split on 3 of the 10 civic stories.
        second = "Civic information" if i < 3 else "Civic Life"
        _code(cohort, f"v1:{i}", coders, ("Civic Life", second))
    for i in range(10, 20):
        _code(cohort, f"v1:{i}", coders, ("Sports", "Sports"))
    result = gate(pilot)
    assert result["outcome"] == GateResult.FAIL
    rows = _by_name(result)
    # Civic information: chosen on 3 stories and never matched, which is
    # worse than chance.
    assert rows["Civic information"]["value"] < 0
    assert rows["Civic information"]["outcome"] == GateResult.FAIL
    assert rows["Civic Life"]["outcome"] == GateResult.FAIL
    # 17 of 20 stories matched: 85%, and an alpha of 0.74.
    assert rows["All stories"]["value"] == pytest.approx(0.7406, abs=1e-3)
    assert rows["All stories"]["outcome"] == GateResult.FAIL
    assert _readings(result)["The civic stories"]["value"] == pytest.approx(0.7)


def test_alpha_is_over_every_coder_on_a_story(coders):
    """Three coders read each pilot story. The first two agreeing does
    not make a story agreed where the third chose something else."""
    pilot, cohort = _pilot(civic=10, other=10, base=3)
    for i in range(10):
        _code(cohort, f"v1:{i}", coders, (_civic(i), _civic(i), "Health"))
    for i in range(10, 20):
        _code(cohort, f"v1:{i}", coders, ("Sports", "Sports", "Sports"))
    result = gate(pilot)
    assert _readings(result)["All V1 stories"]["value"] == pytest.approx(1.0)
    assert _by_name(result)["All stories"]["value"] < 0.80
    assert result["outcome"] == GateResult.FAIL


def test_the_all_stories_percentage_counts_civic_at_its_true_share(coders):
    """The pilot holds every civic story and only some of the others, so
    civic stories are a larger share of it than of the V1 stories."""
    pilot, cohort = _pilot(civic=10, other=10)
    # 30 more non-civic V1 stories that are not in the pilot.
    for i in range(100, 130):
        ClassificationStory.objects.create(
            id=f"v1:{i}", v1_outcome=ClassificationStory.LABEL_09
        )
    for i in range(10):
        second = "Civic information" if i < 5 else "Civic Life"
        _code(cohort, f"v1:{i}", coders, ("Civic Life", second))
    for i in range(10, 20):
        _code(cohort, f"v1:{i}", coders, ("Sports", "Sports"))
    overall = _readings(gate(pilot))["All V1 stories"]
    # Civic 50%, other 100%; civic is 10 of 50 kept, so 0.2*0.5 + 0.8*1.
    assert overall["value"] == pytest.approx(0.9)
    assert "20%" in overall["population"]


def test_an_unfinished_pilot_is_not_enough_data_whatever_the_figures(coders):
    pilot, cohort = _pilot(civic=10, other=10)
    for i in range(19):  # one story still has no answers
        label = "Civic Life" if i < 10 else "Sports"
        _code(cohort, f"v1:{i}", coders, (label, label))
    result = gate(pilot)
    assert result["outcome"] == GateResult.NOT_ENOUGH
    assert _by_name(result)["Civic Life"]["outcome"] == GateResult.PASS


def test_a_rejected_pair_is_not_scored_and_a_mixed_pair_is_a_mismatch(coders):
    pilot, cohort = _pilot(civic=0, other=4)
    _code(cohort, "v1:0", coders, ("Sports", "Sports"))
    _code(cohort, "v1:1", coders, ("", ""))  # two rejections: not scored
    _code(cohort, "v1:2", coders, ("Sports", ""))  # mismatch
    _code(cohort, "v1:3", coders, ("Sports", "Sports"))
    result = gate(pilot)
    overall = _readings(result)["All V1 stories"]
    assert overall["n"] == 3 and overall["value"] == pytest.approx(2 / 3)
    # Alpha leaves the twice-rejected story out the same way.
    assert _by_name(result)["All stories"]["n"] == 3


def test_a_recorded_evaluation_keeps_its_figures(coders):
    pilot, cohort = _pilot(civic=10, other=10)
    for i in range(20):
        label = _civic(i) if i < 10 else "Sports"
        _code(cohort, f"v1:{i}", coders, (label, label))
    record = gate(pilot, by=coders[0], record=True)["record"]
    assert record.outcome == GateResult.PASS and record.evaluated_by == coders[0]
    assert len(record.conditions) == 3
    assert len(record.measures["first_pair"]) == 5
    # The change from V1 on the same stories, measured when it is recorded.
    change = record.measures["civic_change"]
    assert change["change"] == pytest.approx(1.0) and change["low"] > 0
    assert record.measures["labelled_share"] == 1.0
    assert record.conditions[0]["value"] == pytest.approx(1.0)

    record.outcome = GateResult.FAIL
    with pytest.raises(ValueError):
        record.save()
    # Evaluating again adds a row and leaves the first alone.
    gate(pilot, by=coders[0], record=True)
    assert GateResult.objects.filter(round=pilot).count() == 2


def test_stories_left_with_no_label_are_counted_by_category(coders):
    pilot, cohort = _pilot(civic=0, other=2)
    _code(cohort, "v1:0", coders, ("Sports", "Health"))
    _code(cohort, "v1:1", coders, ("Sports", "Sports"))
    measures = gate(pilot)["measures"]
    assert measures["left_out"] == {"Sports": 1, "Health": 1}
    assert measures["labelled_share"] == 0.5


def test_a_practice_round_is_finished_by_its_review(coders):
    practice = open_round("Practice", Round.PRACTICE)
    assert gate(practice)["outcome"] == GateResult.NOT_ENOUGH
    hold_review(practice, by=coders[0])
    names = [c["name"] for c in gate(practice)["conditions"]]
    assert names == [
        "Every coder has coded every story",
        "The review has been held",
    ]


def _practice(coders, rows):
    """A practice round under V1 with every coder answering each story:
    `rows` is one tuple of labels per story."""
    practice = open_round("Practice", Round.PRACTICE)
    cohort = ClassificationCohort.objects.create(
        number=1,
        slug="cohort-1",
        round=practice,
        codebook_version=CodebookVersion.v1(),
    )
    for i, labels in enumerate(rows):
        ClassificationSample.objects.create(cohort=cohort, article_id=f"p:{i}")
        _code(cohort, f"p:{i}", coders, labels)
    return practice


def test_a_practice_round_shows_the_pilots_figures_and_stores_none(coders):
    """The pilot's measures over the practice answers, live: never in a
    recorded evaluation, never in a counted figure."""
    rows = [(_civic(i),) * 3 for i in range(8)] + [
        ("Sports", "Sports", "Health"),
        ("Civic Life", "Civic information", "Civic Life"),
    ]
    practice = _practice(coders, rows)
    result = practice_agreement(practice)

    stories = {
        f"p:{i}": [{"coder": c, "label": label} for c, label in enumerate(labels)]
        for i, labels in enumerate(rows)
    }
    alpha = {r["name"]: r for r in result["alpha"]}
    assert list(alpha) == ["All stories", "Civic information", "Civic Life"]
    assert alpha["All stories"]["value"] == pytest.approx(
        cin_metrics.krippendorff_alpha(stories)
    )
    assert alpha["Civic information"]["value"] == pytest.approx(
        cin_metrics.krippendorff_alpha(stories, "Civic information")
    )
    assert alpha["All stories"]["threshold"] == RELIABILITY_TARGET
    assert alpha["All stories"]["n"] == 10
    assert [r["name"] for r in result["weighted"]] == list(alpha)
    assert result["first_pair"][0]["value"] == pytest.approx(0.9)
    assert (result["stories"], result["answers"], result["v1"]) == (10, 30, False)

    # Nothing stored, and practice still counts toward no figure.
    assert not GateResult.objects.exists()
    first = gate(practice)["conditions"][0]["name"]
    assert first == "Every coder has coded every story"
    assert not counted_decisions(practice.codebook_version).exists()


def test_the_practice_round_page_shows_its_agreement(client, coders):
    admin = User.objects.create_user("admin", password="x")
    Grant.objects.create(user=admin, app=DATADESK, role=ADMIN, scope="")
    client.force_login(admin)
    practice = _practice(coders, [("Sports",) * 3, ("Civic Life",) * 3])
    body = client.get(reverse("review:cin_round", args=[practice.pk])).content.decode()
    assert "Agreement so far, as the pilot would measure it" in body
    assert "Krippendorff" in body and "never" in body
    assert "Measured against the finish line" not in body
    assert not GateResult.objects.exists()


def test_a_training_round_passes_when_every_category_has_its_number(coders):
    training = open_round(
        "Training", Round.COLLECTION, base_coders=2, finish_rule={"per_category": 1}
    )
    result = gate(training)
    assert result["outcome"] == GateResult.NOT_ENOUGH
    assert len(result["conditions"]) == 10
    # Watched against the alpha a pilot passes on, not a percentage.
    assert result["measures"]["alpha_target"] == 0.80
    assert set(result["measures"]["alpha"]) == {"rate", "low", "high", "n"}


def test_an_admin_records_an_evaluation_from_the_round_page(client, coders):
    admin = User.objects.create_user("admin", password="x")
    Grant.objects.create(user=admin, app=DATADESK, role=ADMIN, scope="")
    client.force_login(admin)
    pilot, cohort = _pilot(civic=10, other=10)
    for i in range(20):
        label = _civic(i) if i < 10 else "Sports"
        _code(cohort, f"v1:{i}", coders, (label, label))
    url = reverse("review:cin_round", args=[pilot.pk])
    body = client.get(url).content.decode()
    assert "Measured against the finish line" in body
    assert "Krippendorff" in body and "0.80" in body
    assert "The civic stories" in body and "83%" in body
    body = client.post(url, {"action": "evaluate"}).content.decode()
    assert "Recorded: pass." in body
    assert GateResult.objects.get().evaluated_by == admin


def test_a_category_nobody_chose_cannot_be_passed(coders):
    """A pilot in which no coder used Civic Information has no evidence
    about Civic Information. That is not enough data, not a pass."""
    pilot, cohort = _pilot(civic=10, other=10)
    for i in range(20):
        label = "Civic Life" if i < 10 else "Sports"
        _code(cohort, f"v1:{i}", coders, (label, label))
    result = gate(pilot)
    assert _by_name(result)["Civic information"]["value"] is None
    assert result["outcome"] == GateResult.NOT_ENOUGH


def _failed_pilot_with_crossovers(coders):
    pilot, cohort = _pilot(civic=10, other=10)
    for i in range(10):
        answers = (
            ("Civic Life", "Civic information"),
            ("Civic information", "Civic Life") if i < 3 else ("Civic Life", ""),
        )
        for coder, (primary, secondary) in zip(coders, answers, strict=False):
            ClassificationDecision.objects.create(
                cohort=cohort,
                article_id=f"v1:{i}",
                decided_by=coder,
                primary_label=primary,
                secondary_label=secondary,
                codebook_version=cohort.codebook_version,
            )
    for i in range(10, 20):
        _code(cohort, f"v1:{i}", coders, ("Sports", "Sports"))
    return pilot


def test_the_leads_decision_on_a_failed_pilot_is_written_down(coders):
    """Keeping definitions that missed the strict conditions is a
    judgement. It is recorded with its reason against the figures it was
    taken on, and never changed."""
    pilot = _failed_pilot_with_crossovers(coders)
    with pytest.raises(ValueError, match="Record an evaluation first"):
        record_lead_decision(pilot, LeadDecision.KEEP, "weighted alpha holds")
    record = gate(pilot, by=coders[0], record=True)["record"]
    assert record.outcome == GateResult.FAIL
    with pytest.raises(ValueError, match="needs its reason"):
        record_lead_decision(pilot, LeadDecision.KEEP, "  ")
    with pytest.raises(ValueError, match="Choose whether"):
        record_lead_decision(pilot, "maybe", "because")
    made = record_lead_decision(
        pilot, LeadDecision.KEEP, "Weighted alpha is 0.80 or higher.", by=coders[0]
    )
    assert (made.gate, made.choice, made.decided_by) == (record, "keep", coders[0])
    made.reason = "something else"
    with pytest.raises(ValueError):
        made.save()
    # The round's outcome is untouched: the decision sits beside it.
    assert gate(pilot)["outcome"] == GateResult.FAIL


def test_there_is_nothing_to_decide_on_a_pilot_that_passed(coders):
    pilot, cohort = _pilot(civic=10, other=10)
    for i in range(20):
        label = _civic(i) if i < 10 else "Sports"
        _code(cohort, f"v1:{i}", coders, (label, label))
    assert gate(pilot, record=True)["outcome"] == GateResult.PASS
    with pytest.raises(ValueError, match="not a fail"):
        record_lead_decision(pilot, LeadDecision.KEEP, "no need")


def test_secondary_use_is_recorded_with_an_evaluation_and_shown(client, coders):
    pilot = _failed_pilot_with_crossovers(coders)
    record = gate(pilot, record=True)["record"]
    use = record.measures["secondary_use"]
    # Coder a added a secondary to all ten civic stories; coder b to three.
    assert (use["overall"]["hits"], use["overall"]["n"]) == (13, 40)
    assert use["pairs"]["crossover_both"] == 3 and use["pairs"]["apart"] == 0
    assert use["crossovers_between"] == [
        {"labels": ["Civic Life", "Civic information"], "count": 3}
    ]

    admin = User.objects.create_user("admin", password="x")
    Grant.objects.create(user=admin, app=DATADESK, role=ADMIN, scope="")
    client.force_login(admin)
    url = reverse("review:cin_round", args=[pilot.pk])
    body = client.get(url).content.decode()
    assert "Secondary categories" in body and "13 of 40" in body
    assert "Record this decision" in body
    body = client.post(
        url, {"action": "decide", "choice": "revise", "reason": "Order still unclear."}
    ).content.decode()
    assert "Decision recorded" in body and "Order still unclear." in body
    assert LeadDecision.objects.get().decided_by == admin
    body = client.post(url, {"action": "decide", "choice": "keep"}).content.decode()
    assert "A decision needs its reason." in body
    assert LeadDecision.objects.count() == 1
