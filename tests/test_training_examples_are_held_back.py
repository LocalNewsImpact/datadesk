"""Hand-picked training examples are held back, with their tidied text.

The stories used to train coders are chosen and cleaned by hand. They
must never come up in a pilot or a training batch, and a coder shown one
in the queue must see the cleaned text, not the crawler's.
"""

import json

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from review.classification import (
    TRAINING_EXAMPLES,
    ClassificationAssignment,
    ClassificationCohort,
    ClassificationSample,
    ClassificationStory,
    Round,
    draw_cohort,
    reserve_stories,
    stories_for,
)

pytestmark = pytest.mark.django_db(databases=["default", "crawler"])


@pytest.fixture
def corpus(crawler_schema):
    """Six labelled crawler stories whose stored text carries page furniture."""
    from explorer.models import Article, CandidateLink, Source

    source = Source.objects.using("crawler").create(
        id="s1", host="a.example", canonical_name="A Paper"
    )
    for n in range(6):
        link = CandidateLink.objects.using("crawler").create(
            id=f"cl-{n}",
            url=f"https://a.example/{n}",
            source=source,
            status="extracted",
        )
        Article.objects.using("crawler").create(
            id=f"a-{n}",
            candidate_link=link,
            url=f"https://a.example/{n}",
            title=f"Story {n}",
            text=f"By A Reporter SHARE Story {n} as stored.",
            status="labeled",
            primary_label="Health",
            primary_label_confidence=0.9,
        )


def _picked(*numbers):
    return [
        {
            "id": f"a-{n}",
            "title": f"Story {n}",
            "text": f"Story {n}, cleaned.\n\nSecond paragraph.",
        }
        for n in numbers
    ]


def _everything(stratum, words=True):
    from explorer.models import Article

    return Article.objects.using("crawler").all()


def test_held_stories_sit_in_one_practice_batch(corpus):
    cohort, added, refreshed, elsewhere = reserve_stories(_picked(0, 1, 2))

    assert (added, refreshed, elsewhere) == (3, 0, [])
    assert cohort.round.name == TRAINING_EXAMPLES
    assert cohort.round.kind == Round.PRACTICE
    samples = ClassificationSample.objects.filter(cohort=cohort)
    assert sorted(samples.values_list("article_id", flat=True)) == ["a-0", "a-1", "a-2"]
    assert set(samples.values_list("model_label", flat=True)) == {"Health"}


def test_nobody_is_given_a_held_story(corpus):
    reserve_stories(_picked(0, 1))

    assert ClassificationAssignment.objects.count() == 0


def test_a_later_draw_never_takes_a_held_story(corpus):
    reserve_stories(_picked(0, 1, 2))

    cohort, drawn = draw_cohort(
        6, shares={ClassificationSample.RANDOM: 1.0}, pool=_everything
    )

    taken = set(
        ClassificationSample.objects.filter(cohort=cohort).values_list(
            "article_id", flat=True
        )
    )
    assert taken == {"a-3", "a-4", "a-5"}
    assert drawn == {ClassificationSample.RANDOM: 3}


def test_a_coder_is_shown_the_cleaned_text(corpus):
    reserve_stories(_picked(0))

    found = stories_for(["a-0", "a-3"])

    assert found["a-0"].text == "Story 0, cleaned.\n\nSecond paragraph."
    assert found["a-0"].title == "Story 0"
    assert found["a-3"].text == "By A Reporter SHARE Story 3 as stored."


def test_the_crawlers_own_text_is_not_changed(corpus):
    from explorer.models import Article

    reserve_stories(_picked(0))

    stored = Article.objects.using("crawler").get(id="a-0").text
    assert stored == "By A Reporter SHARE Story 0 as stored."


def test_running_it_again_adds_the_new_and_refreshes_the_text(corpus):
    first, *_ = reserve_stories(_picked(0, 1))
    again = _picked(0, 1, 2)
    again[0]["text"] = "Story 0, cleaned again."

    cohort, added, refreshed, elsewhere = reserve_stories(again)

    assert cohort.id == first.id
    assert (added, refreshed, elsewhere) == (1, 2, [])
    batches = ClassificationCohort.objects.filter(round__name=TRAINING_EXAMPLES)
    assert batches.count() == 1
    assert ClassificationStory.objects.get(id="a-0").body == "Story 0, cleaned again."


def test_a_story_another_batch_holds_is_left_as_it_is(corpus):
    other, _ = draw_cohort(
        6, shares={ClassificationSample.RANDOM: 1.0}, pool=_everything
    )

    cohort, added, refreshed, elsewhere = reserve_stories(_picked(0))

    assert (added, refreshed, elsewhere) == (0, 0, ["a-0"])
    assert not ClassificationStory.objects.filter(id="a-0").exists()
    assert not ClassificationSample.objects.filter(cohort=cohort).exists()


def test_a_story_the_crawler_does_not_have_is_refused(corpus):
    with pytest.raises(ValueError, match="not in the crawler"):
        reserve_stories(_picked(0, 99))

    assert not ClassificationSample.objects.exists()


def test_the_command_reads_a_list_of_stories(corpus, tmp_path, capsys):
    path = tmp_path / "stories.json"
    path.write_text(json.dumps(_picked(0, 1)), encoding="utf-8")

    call_command("reserve_training_stories", str(path), "--dry-run")
    assert not ClassificationSample.objects.exists()

    call_command("reserve_training_stories", str(path))
    assert ClassificationSample.objects.count() == 2
    assert "2 added, 0 refreshed" in capsys.readouterr().out


def test_the_command_refuses_a_story_with_no_text(corpus, tmp_path):
    path = tmp_path / "stories.json"
    path.write_text(json.dumps([{"id": "a-0", "title": "Story 0", "text": " "}]))

    with pytest.raises(CommandError, match="has no text"):
        call_command("reserve_training_stories", str(path))
