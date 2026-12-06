"""The reason shown for a story names what stopped it.

2026-12-06. A row in the extraction review queue read:

    Sports story content clearly present
    Enrichment's content gate stopped it

"SEMO Baseball wins 12th-straight versus UT Martin" was enriched on 21 August
with the gate's verdict "news" and the reason above. A reviewer rejected it on
26 September, which is what made it `not_article`. The queue showed the gate's
stored reason under the words for a gate that refuses, because the reason is
stored whichever way the gate rules and nothing asked which way that was.
89 `not_article` rows were in that state.
"""

import pytest

from review import queue as review_queue
from review.vocabulary import declared_flags

PASSED = "Sports story content clearly present"


def _row(**over):
    base = {
        "status": "not_article",
        "enr_skip_reason": "",
        "enr_gate_reason": PASSED,
        "enr_is_news": True,
        "metadata": {},
        "text_length": 2337,
    }
    return type("Row", (), {**base, **over})()


@pytest.mark.django_db
def test_a_story_the_gate_passed_is_not_said_to_be_stopped_by_it():
    flag, hint = review_queue.flag_of(_row())
    assert "gate stopped it" not in hint
    assert flag != PASSED


@pytest.mark.django_db
def test_a_later_rejection_is_named_with_its_date_and_what_the_story_was():
    row = _row(
        metadata={
            "review_decided": {
                "enriched:extraction": {
                    "at": "2026-09-26T16:20:57.856573+00:00",
                    "claim": "enriched",
                    "stage": "extraction",
                    "decision": "reject",
                }
            }
        }
    )
    flag, hint = review_queue.flag_of(row)
    assert flag == "rejected_in_review"
    assert "Rejected in review on 2026-09-26 when it was enriched." in hint
    assert f'The content gate had passed it: "{PASSED}"' in hint


@pytest.mark.django_db
def test_the_most_recent_rejection_is_the_one_named():
    row = _row(
        metadata={
            "review_decided": {
                "obituary:extraction": {
                    "at": "2026-09-05T16:18:28+00:00",
                    "claim": "obituary",
                    "decision": "restore",
                },
                "labeled:extraction": {
                    "at": "2026-09-10T00:00:00+00:00",
                    "claim": "labeled",
                    "decision": "reject",
                },
                "enriched:extraction": {
                    "at": "2026-09-25T01:06:44+00:00",
                    "claim": "enriched",
                    "decision": "reject",
                },
            }
        }
    )
    _flag, hint = review_queue.flag_of(row)
    assert "on 2026-09-25 when it was enriched" in hint


@pytest.mark.django_db
def test_with_no_decision_recorded_it_says_so_and_still_does_not_blame_the_gate():
    flag, hint = review_queue.flag_of(_row())
    assert flag == "stopped_after_gate_passed"
    assert hint.startswith("Taken out after enrichment with no reason recorded.")
    assert PASSED in hint


@pytest.mark.django_db
@pytest.mark.parametrize("is_news", [False, None])
def test_a_story_the_gate_refused_still_says_the_gate_stopped_it(is_news):
    """`False` from the gate, and `None` where it wrote a verdict of
    `not_news` without the flag -- both are refusals."""
    refusal = "Only author bio and ads, no story content."
    row = _row(enr_gate_reason=refusal, enr_is_news=is_news)
    flag, hint = review_queue.flag_of(row)
    assert flag == refusal
    assert hint == "Enrichment's content gate stopped it"


@pytest.mark.django_db
def test_a_recorded_skip_reason_still_comes_first():
    row = _row(status="enrichment_skipped", enr_skip_reason="paywall_stub")
    assert review_queue.flag_of(row)[0] == "paywall_stub"


def test_the_two_new_flags_can_have_their_words_revised():
    flags = dict(declared_flags())
    assert "rejected_in_review" in flags and "stopped_after_gate_passed" in flags
