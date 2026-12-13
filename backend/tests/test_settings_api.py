import json

import pytest

from app.i18n import AppError
from app.llm import settings_api
from app.llm.settings_api import (
    CampaignChoice,
    EnabledChoice,
    LanguageChoice,
    SettingsSnapshot,
    interface_language,
    settings_router,
)


@pytest.fixture
def routes(project):
    return {
        (method, route.path.removeprefix("/api/settings")): route.endpoint
        for route in settings_router(project).routes
        for method in route.methods
    }


def with_game_model(snapshot: SettingsSnapshot, model: str) -> SettingsSnapshot:
    changed = snapshot.model_copy(deep=True)
    changed.settings.game.model = model
    return changed


def test_saving_an_installed_model(project, routes, monkeypatch):
    monkeypatch.setattr(settings_api, "list_ollama_models", lambda address: ["gemma4:12b"])

    saved = routes["PUT", ""](with_game_model(routes["GET", ""](), "gemma4:12b"))

    assert saved.settings.game.model == "gemma4:12b"
    assert routes["GET", ""]().revision == saved.revision


def test_saving_how_long_the_model_stays_loaded(routes):
    changed = routes["GET", ""]()
    changed.settings.ollama_keep_alive = "1h"

    routes["PUT", ""](SettingsSnapshot.model_validate(changed.model_dump(mode="json")))

    assert routes["GET", ""]().settings.ollama_keep_alive == "1h"


def test_saving_the_reply_length(routes):
    changed = routes["GET", ""]()
    assert changed.settings.verbosity == "balanced"
    changed.settings.verbosity = "brief"

    routes["PUT", ""](SettingsSnapshot.model_validate(changed.model_dump(mode="json")))

    assert routes["GET", ""]().settings.verbosity == "brief"


def test_the_retired_scene_mode_is_dropped(project, routes):
    settings = json.loads(project.settings_path.read_text(encoding="utf-8"))
    project.settings_path.write_text(json.dumps({**settings, "scene_mode": "turns"}), encoding="utf-8")

    routes["PUT", "/last-campaign"](CampaignChoice(campaign="valdombra"))

    assert "scene_mode" not in json.loads(project.settings_path.read_text(encoding="utf-8"))


def test_saving_the_last_campaign(routes):
    routes["PUT", "/last-campaign"](CampaignChoice(campaign="valdombra"))

    assert routes["GET", ""]().settings.last_campaign == "valdombra"


def test_help_tooltips_are_shown_until_turned_off(routes):
    assert routes["GET", ""]().settings.help_tooltips

    routes["PUT", "/help-tooltips"](EnabledChoice(enabled=False))

    assert not routes["GET", ""]().settings.help_tooltips


def test_a_model_that_is_not_installed_is_refused(project, routes, monkeypatch):
    monkeypatch.setattr(settings_api, "list_ollama_models", lambda address: [])
    before = project.settings_path.read_bytes()

    with pytest.raises(AppError) as raised:
        routes["PUT", ""](with_game_model(routes["GET", ""](), "gemma4:12b"))

    assert raised.value.key == "error.settings.model_not_installed"
    assert project.settings_path.read_bytes() == before


def test_settings_changed_elsewhere_are_not_overwritten(routes):
    stale = routes["GET", ""]()
    routes["PUT", "/language"](LanguageChoice(language="it"))

    with pytest.raises(AppError) as raised:
        routes["PUT", ""](stale)

    assert raised.value.key == "error.settings.changed"
    assert routes["GET", ""]().settings.language == "it"


@pytest.mark.parametrize(("contents", "key"), [
    (None, "error.settings.missing_file"),
    (b'{"language": "xx"}', "error.settings.invalid"),
])
def test_unusable_settings_file(project, routes, contents, key):
    if contents is None:
        project.settings_path.unlink()
    else:
        project.settings_path.write_bytes(contents)

    with pytest.raises(AppError) as raised:
        routes["GET", ""]()

    assert raised.value.key == key
    assert interface_language(project.settings_path) == "en"
