import asyncio
import json
from typing import get_args

import pytest
import yaml

from app.campaign.routes import PlayedChoice
from app.core.models import SceneSelection
from app.core.prompts import FRAGMENTS, PROMPTS_DIR, PromptName, prompt_rules, prompt_text
from app.i18n import CATALOGS, PLACEHOLDER, AppError, translate
from app.llm.provider import ChatResult, Settings
from app.llm.settings_api import LanguageChoice, settings_router
from app.main import create_app
from app.memories.prompts import memory_instructions
from app.memories.routes import memories_router
from tests.conftest import all_routes, player_turn


def test_catalogs_have_the_same_keys_in_the_same_order():
    assert list(CATALOGS["it"]) == list(CATALOGS["en"])


def test_translations_keep_the_placeholders():
    mismatched = [
        key for key, text in CATALOGS["en"].items()
        if set(PLACEHOLDER.findall(text)) != set(PLACEHOLDER.findall(CATALOGS["it"].get(key, "")))
    ]
    assert mismatched == []


def test_translate_fills_placeholders_and_falls_back_to_english():
    assert translate("it", "error.card.exists", name="Lia") == "Esiste già una scheda chiamata Lia."
    assert translate("fr", "error.card.exists", name="Lia") == "A card named Lia already exists."


def test_error_detail_follows_the_interface_language(project):
    settings = json.loads(project.settings_path.read_text())
    project.settings_path.write_text(json.dumps({**settings, "language": "it"}))
    app = create_app(project.root)
    session_info = next(
        route.endpoint for route in all_routes(app) if getattr(route, "path", "") == "/api/sessions/{session_id}"
    )
    with pytest.raises(AppError) as error:
        session_info("missing")
    response = asyncio.run(app.exception_handlers[AppError](None, error.value))
    assert (response.status_code, json.loads(response.body)) == (404, {"detail": "Sessione non trovata."})


def narrator_rules(language):
    return prompt_rules("roleplay_turns", language, length=prompt_text("length.narrator_turns.balanced", language))


def test_options_language_selects_narration_and_memory_prompts(project, campaign):
    class Provider:
        def __init__(self):
            self.prompts = []

        def chat(self, messages):
            self.prompts.append(messages[0]["content"])
            return "Lia looks at the traveler."

        def structured_chat(self, messages, schema):
            self.prompts.append(messages[0]["content"])
            return ChatResult(content='{"proposals":[]}')

    provider = Provider()

    def provider_factory(_profile):
        return provider

    app = create_app(project.root, provider_factory)
    options = settings_router(project)
    memories = memories_router(project, lambda: Settings.read(project.settings_path), provider_factory)
    routes = {
        (method, route.path): route.endpoint
        for route in [*all_routes(app), *options.routes, *memories.routes]
        if hasattr(route, "methods") for method in route.methods
    }
    choose_language = routes["PUT", "/api/settings/language"]
    create_scene = routes["POST", "/api/sessions"]
    analyze = routes["POST", "/api/sessions/{session_id}/memories/analyze"]
    choose_language(LanguageChoice(language="en"))
    routes["PUT", "/api/campaigns/{campaign_id}/played"](campaign.id, PlayedChoice(played="viandante"))
    scene = create_scene(SceneSelection(campaign=campaign.id, location="valdombra", character="lia"))

    for language in ("it", "en"):
        choose_language(LanguageChoice(language=language))
        player_turn(project, lambda path: routes["POST", path], scene.id, "I greet Lia.")
        analyze(scene.id)

    opening, italian_turn, italian_memory, english_turn, english_memory = provider.prompts
    assert opening.startswith(narrator_rules("en"))
    assert "apertura della scena in italiano" not in opening
    assert english_turn.startswith(narrator_rules("en"))
    assert italian_turn.startswith(narrator_rules("it"))
    assert english_memory == memory_instructions("en")
    assert italian_memory == memory_instructions("it")


def test_every_language_has_the_same_prompts():
    files = {language: {path.name for path in (PROMPTS_DIR / language).iterdir()} for language in ("en", "it")}
    assert files["en"] == files["it"] == {f"{name}.md" for name in get_args(PromptName)} | {FRAGMENTS}
    keys = {language: set(yaml.safe_load((PROMPTS_DIR / language / FRAGMENTS).read_text())) for language in files}
    assert keys["en"] == keys["it"]
