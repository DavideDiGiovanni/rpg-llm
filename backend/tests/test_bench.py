from types import SimpleNamespace

from bench.recall import check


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
