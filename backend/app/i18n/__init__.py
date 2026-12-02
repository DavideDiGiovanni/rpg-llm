"""The interface texts in every supported language, and the errors that carry them."""

import re
from typing import Literal

from app.i18n import en, it


Language = Literal["en", "it"]
DEFAULT_LANGUAGE: Language = "en"
CATALOGS: dict[Language, dict[str, str]] = {"en": en.MESSAGES, "it": it.MESSAGES}
LANGUAGE_NAMES: dict[Language, str] = {"en": en.NAME, "it": it.NAME}

PLACEHOLDER = re.compile(r"\{(\w+)\}")


def translate(language: str, key: str, **params: object) -> str:
    """The text of a key in a language, with {name} placeholders filled; English when the language lacks it."""
    template = CATALOGS.get(language, {}).get(key) or CATALOGS[DEFAULT_LANGUAGE].get(key, key)
    return fill(template, **params)


def fill(template: str, **params: object) -> str:
    """The template with its {name} placeholders filled; unknown ones, such as braces of a JSON example, stay."""
    return PLACEHOLDER.sub(lambda match: str(params.get(match[1], match[0])), template)


class AppError(Exception):
    """An error the interface shows to the player, translated in the language of the settings."""

    status_code = 400

    def __init__(self, key: str, *, status_code: int | None = None, **params: object):
        super().__init__(key)
        self.key = key
        self.params = params
        if status_code is not None:
            self.status_code = status_code

    def message(self, language: str) -> str:
        """The translated text; a callable param, such as a story date, is rendered in the same language."""
        params = {name: value(language) if callable(value) else value for name, value in self.params.items()}
        return translate(language, self.key, **params)

    def __str__(self) -> str:
        return self.message(DEFAULT_LANGUAGE)


def story_date_text(language: str, date, *, include_moment: bool = True) -> str:
    """A story date in the interface language; date is a StoryDate."""
    parts = {
        "year": date.year,
        "season": translate(language, f"season.{date.season}"),
        "day": date.day,
        "moment": translate(language, f"moment.{date.moment}"),
    }
    return translate(language, "date.full" if include_moment else "date.day", **parts)


def weather_text(language: str, weather) -> str:
    """A day's weather in the interface language; weather is a DailyWeather."""
    return f"{translate(language, f'weather.{weather.condition}')}, {weather.temperature} °C"
