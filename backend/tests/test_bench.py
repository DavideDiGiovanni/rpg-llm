import json
from types import SimpleNamespace

import pytest

from bench import profile, recall, unify
from bench.common import HERE, temporary_project
from bench.judge import UnifyVerdict
from bench.recall import check
from bench.run import grade_failures
from tests.conftest import JsonProvider


def entries(*texts):
    return [SimpleNamespace(text=text) for text in texts]


CASE = {"max_memories": 2}


def test_check_passes_few_distinct_memories():
    assert check(CASE, entries("Ho preso un argento da Vargan.", "Morwen mi aspetta al Gallo.")) == []


def test_check_reports_too_many_and_duplicate_memories():
    failures = check(CASE, entries(
        "Ho preso un argento da Vargan.", "Ho preso un argento da Vargan davanti al Gallo.", "Un'altra cosa.",
    ))

    assert "3 memories, at most 2" in failures
    assert any(failure.startswith("duplicate") for failure in failures)


@pytest.fixture
def fixture_project(tmp_path):
    return temporary_project(tmp_path)


def cases(task):
    return json.loads((HERE / f"{task.NAME}_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("task", [recall, unify, profile])
def test_every_case_names_a_scene_and_a_character_of_the_fixture(fixture_project, task):
    for case in cases(task):
        session = fixture_project.read(case["scene"])
        assert case["character"] in session.characters, case["name"]


def test_rewinding_a_profile_case_restores_the_card_and_splits_the_memories(fixture_project):
    case = cases(profile)[0]
    session = fixture_project.read(case["scene"])

    read, new = profile.rewind(fixture_project, session, case["character"], case["scene"])
    assert new and not set(read) & set(new)
    before = profile.now_fields(fixture_project, session, case["character"])

    # A second rewind starts again from the untouched history, so it gives the same split and the same card.
    assert profile.rewind(fixture_project, session, case["character"], case["scene"]) == (read, new)
    assert profile.now_fields(fixture_project, session, case["character"]) == before


def test_unify_reports_unchanged_memories_and_the_limit_of_a_case(fixture_project, monkeypatch):
    monkeypatch.setattr(unify, "provider_factory", lambda _profile: JsonProvider({"repetitions": []}))
    settings = unify.Settings.read(fixture_project.settings_path)
    distinct = next(case for case in cases(unify) if case.get("unchanged"))
    repeated = next(case for case in cases(unify) if "at_most" in case)

    kept = unify.attempt(fixture_project, settings, distinct, None)
    assert kept.failures == []
    assert kept.lines[0].endswith(f"-> {len(distinct['earlier']) + len(distinct['new'])} left")

    # The model joins nothing, so the repeated memories are all left and the case's limit is missed.
    assert any("at most" in failure for failure in unify.attempt(fixture_project, settings, repeated, None).failures)


def test_the_judge_fails_a_run_for_a_grade_below_four_except_those_only_compared():
    verdict = UnifyVerdict(
        repetitions_gone=5, nothing_lost=3, faithful=5, voice=5, problems=["A fact of the earlier memories is lost."],
    )

    assert grade_failures(verdict, set()) == ["judge: nothing_lost 3", "  - A fact of the earlier memories is lost."]
    assert grade_failures(verdict, {"nothing_lost"}) == []
