import asyncio
import json

import pytest

from app.i18n import CATALOGS, PLACEHOLDER, AppError, translate
from app.main import create_app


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
        route.endpoint for route in app.routes if getattr(route, "path", "") == "/api/sessions/{session_id}"
    )
    with pytest.raises(AppError) as error:
        session_info("missing")
    response = asyncio.run(app.exception_handlers[AppError](None, error.value))
    assert (response.status_code, json.loads(response.body)) == (404, {"detail": "Sessione non trovata."})
