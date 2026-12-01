from hashlib import sha256
from typing import Annotated, Literal

from pydantic import BaseModel, Field, PositiveInt, model_validator


Season = Literal["primavera", "estate", "autunno", "inverno"]
SEASONS = ("primavera", "estate", "autunno", "inverno")
DAYS_PER_SEASON = 30
MOMENTS = ("alba", "mattina", "mezzogiorno", "pomeriggio", "sera", "notte")
Moment = Literal["alba", "mattina", "mezzogiorno", "pomeriggio", "sera", "notte"]


def calendar_parts(ordinal: int) -> tuple[int, Season, int]:
    year, within_year = divmod(ordinal - 1, len(SEASONS) * DAYS_PER_SEASON)
    season, day = divmod(within_year, DAYS_PER_SEASON)
    return year + 1, SEASONS[season], day + 1


class StoryDate(BaseModel):
    year: PositiveInt = 1
    season: Season = "primavera"
    day: Annotated[int, Field(ge=1, le=DAYS_PER_SEASON)] = 1
    moment: Moment = "mattina"

    @model_validator(mode="before")
    @classmethod
    def read_legacy_date(cls, value):
        if isinstance(value, dict) and "year" not in value and "season" not in value:
            day = value.get("day")
            if isinstance(day, int) and day > DAYS_PER_SEASON:
                year, season, day = calendar_parts(day)
                return {**value, "year": year, "season": season, "day": day}
        return value

    @property
    def ordinal(self) -> int:
        return ((self.year - 1) * len(SEASONS) + SEASONS.index(self.season)) * DAYS_PER_SEASON + self.day

    @property
    def position(self) -> tuple[int, int]:
        return self.ordinal, MOMENTS.index(self.moment)

    def advance(self, days: int, moment: Moment) -> "StoryDate":
        year, season, day = calendar_parts(self.ordinal + days)
        return StoryDate(year=year, season=season, day=day, moment=moment)

    def label(self, *, include_moment: bool = True) -> str:
        day = f"Anno {self.year}, {self.season}, giorno {self.day}"
        return f"{day}, {self.moment}" if include_moment else day


# Weather weights add up to 100. Temperatures are a daily reference in °C for a temperate climate.
WEATHER = ("soleggiato", "nuvoloso", "pioggia leggera", "pioggia")
WeatherCondition = Literal["soleggiato", "nuvoloso", "pioggia leggera", "pioggia"]
SEASONAL_WEATHER = {
    "primavera": ((35, 30, 20, 15), (9, 21)),
    "estate": ((60, 20, 12, 8), (20, 33)),
    "autunno": ((25, 35, 22, 18), (7, 18)),
    "inverno": ((20, 45, 20, 15), (-4, 8)),
}


class DailyWeather(BaseModel):
    condition: WeatherCondition
    temperature: int

    def label(self) -> str:
        return f"{self.condition}, {self.temperature} °C"


def daily_weather(seed: str, date: StoryDate) -> DailyWeather:
    """Reproduce a campaign's draw for a calendar day, including in a loaded checkpoint."""
    draw = sha256(f"{seed}:{date.ordinal}".encode()).digest()
    chance = int.from_bytes(draw[:8]) % 100
    weights, (low, high) = SEASONAL_WEATHER[date.season]
    temperature = low + int.from_bytes(draw[8:16]) % (high - low + 1)
    for weather, weight in zip(WEATHER, weights, strict=True):
        if chance < weight:
            return DailyWeather(condition=weather, temperature=temperature)
        chance -= weight
    raise ValueError("Weather weights must cover every possible draw.")
