"""Who may act off screen while story time passes, and the open questions each of them starts from.

The app chooses the characters and numbers what is open for each, by the time passed: a day moves what others wait
for, commitments and fresh news; a week also the goals; a longer time also ambitions, fears and tensions. The scales
add up, so a long skip closes the questions of a day too. Whoever a recent event touches may act as well, even if
never met in the campaign: named in it, a witness, told of it, bound to someone it names, or named in the open
questions of another character who may act.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

from app.core.cards import CardData, split_card
from app.core.models import Session, Slug
from app.core.names import name_key, plain
from app.core.storage import MARKDOWN_LINK, Project
from app.core.story_time import StoryDate
from app.i18n import Language
from app.world.aliases import alias_pattern, campaign_people, read_aliases
from app.world.news import CampaignNews
from app.world.state import WorldArchive, WorldEvent, facts_in_force


Scale = Literal["micro", "medium", "macro"]
QuestionKind = Literal["scene", "note", "pending", "commitment", "goal", "news", "event", "ambition", "fear", "tension"]
CardList = Literal["pending", "commitments", "goals"]

# The last day of the micro and medium scales, counted from the day time starts passing.
MICRO_DAYS = 1
MEDIUM_DAYS = 10
SCALE_ACTIONS: dict[Scale, int] = {"micro": 2, "medium": 5, "macro": 8}
NEXT_DAY_ACTIONS = 3
# With a note from the player, one action for each character the note describes.
NOTE_LIMIT = 8
ACTIONS_PER_CHARACTER: dict[Scale, int] = {"micro": 1, "medium": 1, "macro": 2}
SCALE_KINDS: dict[Scale, tuple[QuestionKind, ...]] = {
    "micro": ("event", "pending", "commitment", "news"),
    "medium": ("event", "pending", "commitment", "goal", "news"),
    "macro": ("event", "pending", "commitment", "goal", "news", "ambition", "fear", "tension"),
}
# The questions an action can close, with the list of the card that holds them.
CLOSABLE: dict[QuestionKind, CardList] = {"pending": "pending", "commitment": "commitments", "goal": "goals"}
CAST_LIMIT = 10
# How many days back an event still touches the characters it concerns.
TOUCH_DAYS = 7
PRESENTATION_LENGTH = 300


def time_scale(since: StoryDate, until: StoryDate) -> Scale:
    days = until.ordinal - since.ordinal
    return "micro" if days <= MICRO_DAYS else "medium" if days <= MEDIUM_DAYS else "macro"


def action_limit(since: StoryDate, until: StoryDate, note: str) -> int:
    if note:
        return NOTE_LIMIT
    scale = time_scale(since, until)
    if scale == "micro" and until.ordinal > since.ordinal:
        return NEXT_DAY_ACTIONS
    return SCALE_ACTIONS[scale]


@dataclass(frozen=True)
class Question:
    number: int
    kind: QuestionKind
    text: str
    # The character whose question it is; None for the scene, the note and the characters without a card.
    character: Slug | None = None

    @property
    def card_list(self) -> CardList | None:
        return CLOSABLE.get(self.kind) if self.character else None


@dataclass
class Candidate:
    name: str
    slug: Slug | None
    score: int
    questions: list[tuple[QuestionKind, str]]
    situation: str = ""


@dataclass
class OffscreenCast:
    scale: Scale
    # What the model receives of each character, and their names in the same order.
    characters: list[dict[str, Any]] = field(default_factory=list)
    slugs: dict[str, Slug] = field(default_factory=dict)
    questions: dict[int, Question] = field(default_factory=dict)
    # The question of the end of each scene played at the moment time starts passing, in the order of the scenes.
    scene_questions: list[int] = field(default_factory=list)
    note_question: int | None = None

    @property
    def names(self) -> list[str]:
        return [character["name"] for character in self.characters]


def card_questions(data: CardData, kinds: tuple[QuestionKind, ...]) -> list[tuple[QuestionKind, str]]:
    """The open questions on a character's card, in the order of urgency, limited to the kinds of the scale."""
    found: list[tuple[QuestionKind, str]] = []
    lists: tuple[tuple[QuestionKind, list[str]], ...] = (
        ("pending", data.pending), ("commitment", data.commitments), ("goal", data.goals), ("tension", data.tensions),
    )
    for kind, items in lists:
        found += [(kind, item) for item in items if kind in kinds and item]
    if "ambition" in kinds and data.ambition:
        found.append(("ambition", data.ambition))
    if "fear" in kinds and data.fears:
        found.append(("fear", data.fears))
    return found


def presentation(body: str) -> str:
    """The text before the card's first section, cut at a sentence."""
    _title, intro, _sections = split_card(MARKDOWN_LINK.sub(r"\1", body))
    intro = " ".join(intro.split())
    if len(intro) <= PRESENTATION_LENGTH:
        return intro
    cut = intro[:PRESENTATION_LENGTH]
    end = cut.rfind(". ")
    return cut[:end + 1] if end > 0 else f"{cut.rstrip()}…"


def recent_events(news: CampaignNews, today: StoryDate) -> list[WorldEvent]:
    return [
        event for event in news.events
        if event.origin != "world" and event.date is not None and 0 <= today.ordinal - event.date.ordinal <= TOUCH_DAYS
    ]


def offscreen_cast(
    project: Project, session: Session, world: WorldArchive, met: dict[Slug, str], since: StoryDate,
    until: StoryDate, note: str, present: set[Slug], endings: list[str], language: Language,
) -> OffscreenCast:
    """The characters who may act from since to until, at most CAST_LIMIT, the most concerned first, with their
    open questions numbered in a single series after the scenes and the note.

    Present are the characters of the scenes played at the moment time starts passing; endings names, for each of
    those scenes with messages, how it ended.
    """
    scale = time_scale(since, until)
    kinds = SCALE_KINDS[scale]
    cards = session.cards
    news = CampaignNews(project, cards, since)
    events = recent_events(news, since)
    people = campaign_people(project, cards, read_aliases(project, session.world, session.campaign))
    patterns = {
        person.card.id: alias_pattern([name_key(alias) for alias in person.aliases])
        for person in people if person.card is not None and person.card.kind == "characters"
    }

    def names(slug: Slug, text: str) -> bool:
        pattern = patterns.get(slug)
        return bool(text and pattern and pattern.search(plain(text)))

    datas = {entry.id: project.card_data(cards, entry.id) for entry in project.cast(cards)}
    touching: dict[Slug, list[str]] = {}
    for slug in datas:
        for event in events:
            knowing = news.knowers(event.id).get(slug)
            if names(slug, event.text) or (knowing is not None and knowing.how != "heard"):
                touching.setdefault(slug, []).append(event.text)
    # Whoever is bound to someone an event touches is touched by it too.
    bound: dict[Slug, list[str]] = {}
    for slug, data in datas.items():
        if slug in touching:
            continue
        for relation in data.relations:
            if relation.character in touching:
                bound.setdefault(slug, []).extend(touching[relation.character][:1])

    candidates: dict[Slug, Candidate] = {}

    def candidate(slug: Slug, score: int, touched: list[str]) -> Candidate:
        data = datas[slug]
        questions: list[tuple[QuestionKind, str]] = [("event", text) for text in dict.fromkeys(touched)]
        questions += card_questions(data, kinds)
        if slug in met or touched:
            questions += [("news", line) for line in news.news(slug, language)]
        name = met.get(slug) or project.display_name(project.card_path(cards, slug))
        return Candidate(name=name, slug=slug, score=score + len(questions), questions=questions)

    for slug in datas:
        in_note = names(slug, note)
        touched = touching.get(slug, []) or bound.get(slug, [])
        here = slug in present
        if not (in_note or touched or here or slug in met):
            continue
        found = candidate(slug, 100 * in_note + 50 * (slug in touching) + 30 * here + 10 * (slug in bound), touched)
        has_open = any(kind != "event" for kind, _ in found.questions)
        if in_note or touched or here or (slug in met and (note or has_open)):
            candidates[slug] = found
    # Whoever the open questions of a candidate name may take part: the one Tobren wants to confess his love to.
    asked = " ".join(text for found in candidates.values() for kind, text in found.questions if kind != "news")
    for slug in datas:
        if slug not in candidates and names(slug, asked):
            candidates[slug] = candidate(slug, 5, [])

    owners = {key: person.card.id for person in people if person.card is not None for key in map(name_key, person.aliases)}
    facts = [fact for fact in facts_in_force(world) if fact.kind == "character"]
    others: list[Candidate] = []
    for fact in facts:
        owner = owners.get(name_key(fact.subject))
        if owner in candidates:
            candidates[owner].situation = candidates[owner].situation or fact.text
            continue
        if owner is not None or any(name_key(other.name) == name_key(fact.subject) for other in others):
            continue
        pattern = alias_pattern([name_key(fact.subject)])
        touched = [event.text for event in events if pattern and pattern.search(plain(event.text))]
        in_note = bool(note and pattern and pattern.search(plain(note)))
        if in_note or touched:
            others.append(Candidate(
                name=fact.subject, slug=None, score=100 * in_note + 50, situation=fact.text,
                questions=[("event", text) for text in dict.fromkeys(touched)],
            ))

    chosen = sorted([*candidates.values(), *others], key=lambda item: (-item.score, item.name))[:CAST_LIMIT]
    cast = OffscreenCast(scale=scale)
    number = 0

    def ask(kind: QuestionKind, text: str, character: Slug | None = None) -> int:
        nonlocal number
        number += 1
        cast.questions[number] = Question(number, kind, text, character)
        return number

    cast.scene_questions = [ask("scene", ending) for ending in endings]
    if note:
        cast.note_question = ask("note", note)
    chosen_slugs = {item.slug for item in chosen if item.slug}
    for item in chosen:
        entry: dict[str, Any] = {"name": item.name}
        if item.slug is not None:
            data = datas[item.slug]
            entry["presentation"] = presentation(project.read_card(cards, item.slug).body)
            if data.home:
                entry["home"] = project.place_name(cards, data.home)
            for key in ("weakness", "mood", "condition"):
                if value := getattr(data, key):
                    entry[key] = value
            relations = [
                project.relation_line(cards, relation) for relation in data.relations
                if relation.character in chosen_slugs
            ]
            if relations:
                entry["relations"] = relations
            cast.slugs[item.name] = item.slug
        if item.situation:
            entry["situation"] = item.situation
        entry["open"] = [
            {"number": ask(kind, text, item.slug), "kind": kind, "text": text} for kind, text in item.questions
        ]
        cast.characters.append(entry)
    return cast
