"""The world editor: every card of a world as a form, written back in the format of the templates.

The cards stay Markdown files that the app reads and anyone can edit by hand. The editor reads the front matter of
the characters and the sections of every body into fields, and writes the fields back. Sections it does not
know are kept as extra sections, keys of the front matter it does not know as they are.
The fields hold plain text: one line per list item and a blank line between paragraphs, with no Markdown marks.
"""

import re
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, status
from pydantic import BaseModel, Field, StringConstraints

from app.core.cards import (
    CARD_LOCK,
    EVERYWHERE,
    FIRST_HEADING,
    NPC_KEYS,
    Card,
    CardData,
    Fame,
    Relation,
    body_field,
    parse_card,
    render_card,
    split_card,
)
from app.core.models import CardSource, LocationId, ProjectDataError, Slug
from app.core.names import name_key
from app.core.storage import (
    CARD_FILE,
    LOCATION_OPENING,
    ORDER_FILE,
    WORLD_CARD,
    Project,
    read_text,
    slugify,
    write_atomically,
)
from app.i18n import AppError, Language, translate
from app.llm.settings_api import interface_language
from app.memories.archive import ARCHIVE_LOCK, read_archive, save_archive
from app.memories.now import latest_now_change, now_fields, record_change, review_now
from app.world.aliases import CardLink, keep_former_name


# The opening of a location that is no longer playable, kept for when it is playable again.
SUSPENDED_OPENING = "opening.disabled.md"
LIST_ITEM = re.compile(r"^[-*+][ \t]+")
HEADING_LINE = re.compile(r"^#+[ \t]*")
BOLD = re.compile(r"\*\*(.+?)\*\*")
WORLDS = "/api/editor/worlds"
CAMPAIGNS = "/api/editor/campaigns"
# Guards every save: a character's save also rewrites the cards of the people it relates to.
EDITOR_LOCK = CARD_LOCK

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=40000)]
Line = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
# Short-term goals an NPC pursues at once; more are hinted at, not refused.
MAX_GOALS = 3
Step = Literal["world", "locations", "characters", "knowledge", "done"]


class FameForm(BaseModel):
    """What is said of a character in an area, known to whoever lives there or in a location inside it."""

    place: LocationId | None = None
    everywhere: bool = False
    text: Text = ""


class PublicForm(BaseModel):
    """The public section of a character: where it lives and what is said of it, area by area."""

    home: LocationId | None = None
    fame: list[FameForm] = Field(default_factory=list)


class RelationSide(BaseModel):
    bond: Line = ""
    text: Line = ""


class RelationForm(RelationSide):
    """A relationship of the card: a person with a card, or a person without one named by «name»."""

    target: CardLink | None = None
    name: Line = ""
    # What an NPC target feels in return, from its own card: empty when it has no line about this character.
    # None for a person without a card, and on save to leave the target's card as it is.
    reverse: RelationSide | None = None


class CardSection(BaseModel):
    title: Name
    text: Text = ""


class CharacterForm(BaseModel):
    name: Name
    intro: Text = ""
    appearance: Text = ""
    personality: Text = ""
    strengths: Line = ""
    weakness: Line = ""
    speech: Line = ""
    ambition: Line = ""
    goals: list[Line] = Field(default_factory=list)
    fears: Line = ""
    commitments: list[Line] = Field(default_factory=list)
    # How the character is now, on a campaign's copy only: the app rewrites it at the end of each scene.
    pending: list[Line] = Field(default_factory=list)
    mood: Line = ""
    condition: Line = ""
    tensions: list[Line] = Field(default_factory=list)
    public: PublicForm = Field(default_factory=PublicForm)
    relations: list[RelationForm] = Field(default_factory=list)
    # The card's sections the editor has no field for.
    sections: list[CardSection] = Field(default_factory=list)
    # The card as it was read, so that a save does not overwrite a change made since; None skips the check.
    revision: str | None = None


class LocationForm(BaseModel):
    name: Name
    description: Text = ""
    playable: bool = False
    # The opening without the italic marks; a location no longer playable keeps it for when it is playable again.
    opening: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ""
    # What is talked about there when a campaign starts, in the card's front matter.
    rumors: list[Line] = Field(default_factory=list)


class NewLocation(LocationForm):
    parent: LocationId | None = None


class LoreSection(CardSection):
    # A section of the template in a new world, which keeps its title; the others can be renamed and removed.
    fixed: bool = False
    # The template's guidance, for a section with the title of one of its sections.
    hint: str = ""


class LoreForm(BaseModel):
    name: Name
    # The setting in a paragraph, before the first section.
    intro: Text = ""
    # The template's guidance for the paragraph.
    intro_hint: str = ""
    sections: list[LoreSection] = Field(default_factory=list)


class EditorCheck(BaseModel):
    """Something to fix or complete in a card: an error breaks a link, a missing part leaves the world less alive."""

    kind: Literal["world", "locations", "characters"]
    id: str
    severity: Literal["error", "missing", "hint"]
    key: str
    params: dict[str, str] = Field(default_factory=dict)


class CharacterView(BaseModel):
    id: Slug
    form: CharacterForm
    # In a campaign: created during play, with no world card of the same id.
    in_campaign: bool = False


class LocationView(BaseModel):
    id: LocationId
    parent: LocationId | None
    form: LocationForm


class WorldEditor(BaseModel):
    id: Slug
    # Set when the editor works on a campaign's own copy of its world.
    campaign: Slug | None = None
    lore: LoreForm
    locations: list[LocationView]
    characters: list[CharacterView]
    checks: list[EditorCheck]
    # The first step of the guided creation the world has not completed.
    step: Step
    # The names of the world's campaigns, which keep their own copies of the world.
    campaigns: list[str]
    # The id of the card the request created.
    created: str | None = None


Issues = list[EditorCheck]


def card_revision(card: Card) -> str:
    return sha256(render_card(card, NPC_KEYS).encode()).hexdigest()[:16]


def joined(*blocks: str) -> str:
    return "\n\n".join(block for block in blocks if block)


def paragraphs(text: str) -> list[str]:
    return [block.strip() for block in re.split(r"\n\s*\n", text) if block.strip()]


def one_line(text: str) -> str:
    return " ".join(text.split())


def plain_text(markdown: str) -> str:
    """Card text as a field shows it: a list item per line, each paragraph on one line, no Markdown marks."""
    blocks = []
    for block in paragraphs(markdown):
        lines: list[str] = []
        joinable = False
        for raw in block.splitlines():
            line = BOLD.sub(r"\1", raw.strip())
            if not line:
                continue
            if item := LIST_ITEM.match(line):
                lines.append(line[item.end():])
                joinable = False
            elif heading := HEADING_LINE.match(line):
                lines.append(line[heading.end():])
                joinable = False
            elif joinable:
                # A paragraph wrapped over several lines.
                lines[-1] += f" {line}"
            else:
                lines.append(line)
                joinable = True
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def location_card(form: LocationForm) -> str:
    """A location's card: the rumors in its front matter, then its title and description."""
    body = joined(f"# {form.name}", card_text(form.description))
    rumors = [rumor for rumor in form.rumors if rumor]
    return render_card(Card(data=CardData(rumors=rumors), body=body)) if rumors else body


def card_text(text: str) -> str:
    """A field's plain text as card Markdown: a block of several lines is a list, a single line a paragraph."""
    blocks = []
    for block in paragraphs(text):
        # Marks at the start of a line would turn it into a heading or a list item of their own.
        lines = [HEADING_LINE.sub("", LIST_ITEM.sub("", line.strip())) for line in block.splitlines()]
        lines = [line for line in lines if line]
        if lines:
            blocks.append(lines[0] if len(lines) == 1 else "\n".join(f"- {line}" for line in lines))
    return "\n\n".join(blocks)


class WorldCards:
    """The cards of one world, read as forms and written back."""

    def __init__(self, project: Project, world: Slug, language: Language, cards: CardSource | None = None):
        self.project = project
        self.world = world
        # Where the cards of the people are: the world's, or a campaign's own copies.
        self.cards = cards or CardSource(world)
        # The language of the body headings of a new card and of the template's guidance.
        self.language = language
        project.world_card(self.cards)
        self.folders = {folder.id: folder for folder in project.location_folders(self.cards)}
        self.titles: dict[str, str] = {entry.id: entry.name for entry in project.cast(self.cards)}
        keys: dict[str, list[CardLink]] = {}
        for slug, title in self.titles.items():
            keys.setdefault(name_key(title), []).append(CardLink(id=slug))
        # The card a name without a link belongs to, when only one card has that title.
        self.cards_by_name = {key: links[0] for key, links in keys.items() if len(links) == 1}

    # Reading

    def read_character(self, slug: Slug, issues: Issues) -> CharacterForm:
        return self.character_form(slug, self.project.read_card(self.cards, slug), issues)

    def character_form(self, slug: str, card: Card, issues: Issues) -> CharacterForm:
        """An NPC's card as a form."""
        title, intro, sections = split_card(card.body)
        data = card.data
        form = CharacterForm(
            name=title or slug, intro=plain_text(intro), strengths=one_line(data.strengths),
            weakness=one_line(data.weakness), speech=one_line(data.speech), ambition=one_line(data.ambition),
            goals=[one_line(goal) for goal in data.goals], fears=one_line(data.fears),
            commitments=[one_line(commitment) for commitment in data.commitments],
            pending=[one_line(item) for item in data.pending], mood=one_line(data.mood),
            condition=one_line(data.condition),
            tensions=[one_line(item) for item in data.tensions], revision=card_revision(card),
            public=self.public_form(slug, data, issues),
            relations=[self.relation_row(relation) for relation in data.relations],
        )
        fields: dict[str, list[str]] = {"appearance": [], "personality": []}
        for heading, text in sections:
            if (field := body_field(heading)) is not None:
                fields[field].append(text)
            else:
                form.sections.append(CardSection(title=heading, text=plain_text(text)))
        form.appearance = plain_text(joined(*fields["appearance"]))
        form.personality = plain_text(joined(*fields["personality"]))
        return form

    def relation_row(self, relation: Relation) -> RelationForm:
        slug = relation.character
        if slug is None:
            return RelationForm(name=relation.name, bond=relation.bond, text=relation.feeling)
        return RelationForm(
            target=CardLink(id=slug), name=self.titles.get(slug, slug), bond=relation.bond, text=relation.feeling,
        )

    def public_form(self, slug: str, data: CardData, issues: Issues) -> PublicForm:
        """Where the character lives and what is said of it; a place that is no location of the world is an error."""
        unknown = [data.home] if data.home and data.home not in self.folders else []
        fame = []
        for entry in data.reputation:
            if not entry.everywhere and entry.place not in self.folders:
                unknown.append(entry.place)
            place = entry.place if entry.place in self.folders else None
            fame.append(FameForm(place=place, everywhere=entry.everywhere, text=plain_text(entry.text)))
        for value in unknown:
            issues.append(EditorCheck(kind="characters", id=slug, severity="error", key="unknown_place", params={"place": value}))
        return PublicForm(home=data.home if data.home in self.folders else None, fame=fame)

    def read_location(self, location: LocationId) -> LocationForm:
        folder = self.project.location_dir(self.cards) / location
        card = folder / CARD_FILE
        title, body, rumors = "", "", []
        if card.is_file():
            rumors = parse_card(read_text(card), f"{location}/{CARD_FILE}").data.rumors
            heading = FIRST_HEADING.search(text := read_text(card))
            title = heading[1].strip() if heading else ""
            body = text[heading.end():].strip() if heading else text
        opening = self.project.location_opening(self.cards, location)
        suspended = folder / SUSPENDED_OPENING
        if opening is None and suspended.is_file():
            opening_text = read_text(suspended)
        else:
            opening_text = opening or ""
        return LocationForm(
            name=title or self.project.location_name(self.cards, location), description=plain_text(body),
            playable=opening is not None, opening=italic_text(opening_text), rumors=rumors,
        )

    def read_lore(self) -> LoreForm:
        """The world card in its own sections: the template only shapes a new world."""
        title, intro, sections = split_card(self.project.world_card(self.cards))
        return LoreForm(
            name=title or self.world, intro=plain_text(intro), intro_hint=new_lore(self.project, self.language).intro_hint,
            sections=lore_sections(self.project, sections, self.language),
        )

    def editor(self) -> WorldEditor:
        issues: Issues = []
        lore = self.read_lore()
        locations = [
            LocationView(id=folder.id, parent=folder.id.rpartition("/")[0] or None, form=self.read_location(folder.id))
            for folder in self.folders.values()
        ]
        campaign = self.cards.campaign
        characters = [
            CharacterView(
                id=entry.id, form=self.read_character(entry.id, issues),
                in_campaign=self.project.created_in_campaign(self.cards, entry.id),
            )
            for entry in self.project.cast(self.cards)
        ]
        self.add_reverse_relations(characters)
        editor = WorldEditor(
            id=self.world, campaign=campaign, lore=lore, locations=locations, characters=characters, checks=[],
            step="done",
            campaigns=[] if campaign else [
                other.name for other in self.project.campaigns() if other.world == self.world
            ],
        )
        editor.checks = [*issues, *self.checks(editor)]
        # A campaign's copy is played already: no guided creation.
        if campaign is None:
            editor.step = guided_step(editor)
        return editor

    def add_reverse_relations(self, characters: list[CharacterView]) -> None:
        """Give each relation toward an NPC that NPC's own line, adding a row for a line that has no answer."""
        by_id = {character.id: character for character in characters}
        lines: dict[tuple[str, str], RelationForm] = {}
        for character in characters:
            for row in character.form.relations:
                if row.target and row.target.id in by_id:
                    lines.setdefault((character.id, row.target.id), row)
        for (source, target), row in lines.items():
            answer = lines.get((target, source))
            row.reverse = RelationSide(bond=answer.bond, text=answer.text) if answer else RelationSide()
            if answer is None and target != source:
                by_id[target].form.relations.append(RelationForm(
                    target=CardLink(id=source), name=by_id[source].form.name,
                    reverse=RelationSide(bond=row.bond, text=row.text),
                ))

    def checks(self, editor: WorldEditor) -> Issues:
        checks: Issues = []

        def add(kind, owner, severity, key, **params):
            checks.append(EditorCheck(kind=kind, id=owner, severity=severity, key=key, params=params))

        if not editor.lore.intro and not any(section.text for section in editor.lore.sections):
            add("world", self.world, "missing", "no_lore")
        if not any(location.form.playable for location in editor.locations):
            add("world", self.world, "missing", "no_playable")
        for location in editor.locations:
            if not self.folders[location.id].has_description:
                add("locations", location.id, "hint", "no_description")
            if location.form.playable and not location.form.opening:
                add("locations", location.id, "missing", "no_opening")
        if not editor.characters:
            add("world", self.world, "missing", "no_characters")
        for character in editor.characters:
            form = character.form
            if not any(entry.text for entry in form.public.fame):
                add("characters", character.id, "missing", "no_public_text")
            if not form.strengths:
                add("characters", character.id, "hint", "no_strengths")
            if not form.weakness:
                add("characters", character.id, "hint", "no_weakness")
            if not form.speech:
                add("characters", character.id, "hint", "no_speech")
            if not (form.ambition or form.goals):
                add("characters", character.id, "hint", "no_inner_life")
            if len(form.goals) > MAX_GOALS:
                add("characters", character.id, "hint", "many_goals")
            for row in form.relations:
                if row.target and row.target.id not in self.titles:
                    add("characters", character.id, "error", "broken_link", name=row.name)
                elif row.reverse is not None and (row.bond or row.text) and not (row.reverse.bond or row.reverse.text):
                    add("characters", character.id, "hint", "one_sided", name=self.titles[row.target.id])
        return checks

    # Writing

    def card_path(self, slug: Slug | None, name: str) -> Path:
        """The card to write: an existing one, or where a new card with that name will go."""
        if slug is not None and slug not in self.titles:
            raise AppError("error.editor.unknown_card", status_code=404, card=slug)
        slug = slug or slugify(name)
        if not slug:
            raise AppError("error.card.invalid_name", status_code=422)
        return self.project.card_path(self.cards, slug)

    def existing_card(self, path: Path) -> Card:
        return parse_card(read_text(path), path.name) if path.is_file() else Card()

    def check_location(self, location: LocationId) -> LocationId:
        if location not in self.folders:
            raise AppError("error.editor.unknown_location", status_code=422, location=location)
        return location

    def relation(self, row: RelationForm) -> Relation:
        bond, feeling = row.bond, one_line(row.text)
        if row.target is None:
            return Relation(name=row.name, bond=bond, feeling=feeling)
        if row.target.id not in self.titles:
            raise AppError("error.editor.unknown_card", status_code=422, card=row.target.id)
        return Relation(character=row.target.id, bond=bond, feeling=feeling)

    def public_data(self, public: PublicForm) -> dict:
        reputation = [
            Fame(place=EVERYWHERE if entry.everywhere else self.check_location(entry.place), text=card_text(entry.text))
            for entry in public.fame if entry.text
        ]
        return {"home": self.check_location(public.home) if public.home else None, "reputation": reputation}

    def render_character(self, card: Path, form: CharacterForm) -> str:
        existing = self.existing_card(card)
        headings = {
            field: translate(self.language, f"card.{field}") for field in ("appearance", "personality")
        } | {field: heading for heading, _text in split_card(existing.body)[2] if (field := body_field(heading))}
        blocks = [f"# {form.name}", card_text(form.intro)]
        for field, text in (("appearance", form.appearance), ("personality", form.personality)):
            if text:
                blocks += [f"## {headings[field]}", card_text(text)]
        blocks += [render_section(section) for section in form.sections]
        data = existing.data.model_copy(update={
            **self.public_data(form.public), "strengths": form.strengths, "weakness": form.weakness, "speech": form.speech,
            "ambition": form.ambition, "goals": [goal for goal in form.goals if goal], "fears": form.fears,
            "commitments": [commitment for commitment in form.commitments if commitment],
            "relations": [self.relation(row) for row in form.relations if written(row)],
            **{key: [item for item in getattr(form, key) if item] for key in ("pending", "tensions")},
            "mood": form.mood, "condition": form.condition,
        })
        return render_card(Card(data=data, body=joined(*blocks)), NPC_KEYS)

    def write(self, path: Path, text: str) -> None:
        write_atomically(self.project.root, path, f"{text.strip()}\n".encode())

    def save_character(self, slug: Slug | None, form: CharacterForm) -> Slug:
        self.validate_public(form.public)
        card = self.card_path(slug, form.name)
        if slug is not None and form.revision is not None and form.revision != card_revision(self.existing_card(card)):
            raise AppError("error.editor.card_changed", status_code=409)
        markdown = self.render_character(card, form)
        others = {}
        this = CardLink(id=card.parent.name)
        for row in form.relations:
            if row.reverse is None or row.target is None:
                continue
            if row.target == this:
                raise AppError("error.editor.self_relation", status_code=422)
            other = others.get(row.target.id) or self.read_character(row.target.id, [])
            others[row.target.id] = other
            replace_answer(other, this, form.name, row.reverse)
        former = self.titles.get(slug) if slug is not None else None
        if slug is None:
            slug = self.project.create_cast_card(self.cards, markdown.strip()).id
        else:
            self.record_manual_change(slug, card, markdown)
            self.write(card, markdown)
        self.titles[slug] = form.name
        if self.cards.campaign is not None and former is not None and name_key(former) != name_key(form.name):
            # The campaign's scenes, memories and aliases still name the character by the former title.
            keep_former_name(self.project, self.cards, CardLink(id=slug), former)
        for other_slug, other in others.items():
            path = self.project.card_path(self.cards, other_slug)
            self.write(path, self.render_character(path, other))
        return slug

    def record_manual_change(self, slug: Slug, card: Path, markdown: str) -> None:
        """Keep a campaign card as it was before the player's change, in the character's history."""
        if self.cards.campaign is None:
            return
        with ARCHIVE_LOCK:
            archive = read_archive(self.project, self.cards, slug)
            before = card.read_text(encoding="utf-8")
            corrected = now_fields(markdown)
            if corrected != now_fields(before) and (change := latest_now_change(archive)) is not None:
                review_now(self.project, slug, change, "approved", now=corrected)
            if record_change(archive, before, markdown, "manual", story_date=self.project.campaign(self.cards.campaign).date):
                save_archive(self.project, self.cards, slug, archive)

    def validate_public(self, public: PublicForm) -> None:
        if any(not entry.everywhere and entry.place is None and entry.text for entry in public.fame):
            raise AppError("error.editor.place_required", status_code=422)

    def save_location(self, location: LocationId, form: LocationForm) -> None:
        if location not in self.folders:
            raise AppError("error.editor.unknown_location", status_code=422, location=location)
        folder = self.project.location_dir(self.cards) / location
        self.write(folder / CARD_FILE, location_card(form))
        kept, dropped = (LOCATION_OPENING, SUSPENDED_OPENING) if form.playable else (SUSPENDED_OPENING, LOCATION_OPENING)
        if form.playable or form.opening:
            self.write(folder / kept, italic(form.opening))
        else:
            (folder / kept).unlink(missing_ok=True)
        (folder / dropped).unlink(missing_ok=True)

    def add_location(self, form: NewLocation) -> LocationId:
        opening = italic(form.opening) if form.playable else None
        description = location_card(form)
        entry = self.project.create_location(self.cards, form.parent, description, opening)
        directory = self.project.location_dir(self.cards)
        if (directory / ORDER_FILE).is_file():
            self.project.save_location_order(self.cards, [location.id for location in self.project.locations(self.cards)])
        return entry.id

    def save_lore(self, form: LoreForm) -> None:
        self.write(self.project.source_dir(self.cards) / WORLD_CARD, render_lore(form))


def world_template(project: Project, language: Language) -> tuple[str, str, list[tuple[str, str]]]:
    path = project.template_path("world", language)
    return split_card(read_text(path)) if path.is_file() else ("", "", [])


def new_lore(project: Project, language: Language) -> LoreForm:
    """A new world's setting: the sections of the template, each with its guidance."""
    _, intro, sections = world_template(project, language)
    return LoreForm(
        name="-", intro_hint=plain_text(intro),
        sections=[LoreSection(title=title, fixed=True, hint=plain_text(hint)) for title, hint in sections],
    )


def lore_sections(project: Project, sections: list[tuple[str, str]], language: Language) -> list[LoreSection]:
    """The sections of a world card, whatever their language; a section of the template gets its guidance."""
    hints = {name_key(title): plain_text(hint) for title, hint in world_template(project, language)[2]}
    return [
        LoreSection(title=title, text=plain_text(text), hint=hints.get(name_key(title), "")) for title, text in sections
    ]


def render_section(section: CardSection) -> str:
    """A section with text; an empty one is not written."""
    return joined(f"## {section.title}", card_text(section.text)) if section.text else ""


def render_lore(form: LoreForm) -> str:
    return joined(f"# {form.name}", card_text(form.intro), *(render_section(section) for section in form.sections))


def written(row: RelationForm) -> bool:
    """Whether a relation row becomes a line: a row of an NPC's answer only has no line of its own."""
    return bool(row.bond or row.text) if row.target else bool(row.name)


def replace_answer(other: CharacterForm, this: CardLink, name: str, answer: RelationSide) -> None:
    """Set the other character's line about this one, keeping its place; an empty answer removes it."""
    index = next((index for index, row in enumerate(other.relations) if row.target == this), len(other.relations))
    other.relations = [row for row in other.relations if row.target != this]
    if answer.bond or answer.text:
        other.relations.insert(index, RelationForm(target=this, name=name, bond=answer.bond, text=answer.text))


def italic(text: str) -> str:
    return text if not text or text.startswith("*") else f"*{text}*"


def italic_text(text: str) -> str:
    """The opening without the italic marks that wrap it."""
    text = text.strip()
    if len(text) > 1 and text[0] == text[-1] == "*" and not text.startswith("**"):
        return text[1:-1].strip()
    return text


def guided_step(editor: WorldEditor) -> Step:
    characters = [character.form for character in editor.characters]
    if not editor.lore.intro and not any(section.text for section in editor.lore.sections):
        return "world"
    if not any(location.form.playable for location in editor.locations):
        return "locations"
    if not characters:
        return "characters"
    if any(not any(entry.text for entry in form.public.fame) for form in characters):
        return "knowledge"
    return "done"


def editor_router(project: Project) -> APIRouter:
    router = APIRouter()

    def run(cards: CardSource, change: Callable[[WorldCards], str | None] | None = None) -> WorldEditor:
        try:
            language = interface_language(project.settings_path)
            with EDITOR_LOCK:
                created = change(WorldCards(project, cards.world, language, cards)) if change else None
                editor = WorldCards(project, cards.world, language, cards).editor()
        except ProjectDataError as error:
            raise AppError(error.key, status_code=422, **error.params) from error
        editor.created = created
        return editor

    def add_card_routes(prefix: str, source: Callable[[Slug], CardSource]) -> None:
        """The routes that read and write the cards of a world, or of a campaign's copy of its world."""

        @router.get(prefix + "/{owner}")
        def show_editor(owner: Slug) -> WorldEditor:
            return run(source(owner))

        @router.put(prefix + "/{owner}/lore")
        def save_lore(owner: Slug, form: LoreForm) -> WorldEditor:
            return run(source(owner), lambda cards: cards.save_lore(form))

        @router.post(prefix + "/{owner}/locations", status_code=status.HTTP_201_CREATED)
        def add_location(owner: Slug, form: NewLocation) -> WorldEditor:
            return run(source(owner), lambda cards: cards.add_location(form))

        @router.put(prefix + "/{owner}/locations/{location:path}")
        def save_location(owner: Slug, location: LocationId, form: LocationForm) -> WorldEditor:
            return run(source(owner), lambda cards: cards.save_location(location, form))

        @router.post(prefix + "/{owner}/characters", status_code=status.HTTP_201_CREATED)
        def add_character(owner: Slug, form: CharacterForm) -> WorldEditor:
            return run(source(owner), lambda cards: cards.save_character(None, form))

        @router.put(prefix + "/{owner}/characters/{character}")
        def save_character(owner: Slug, character: Slug, form: CharacterForm) -> WorldEditor:
            return run(source(owner), lambda cards: cards.save_character(character, form))

    @router.get("/api/editor/lore-template")
    def lore_template() -> LoreForm:
        """The sections and guidance of a new world's setting."""
        return new_lore(project, interface_language(project.settings_path))

    @router.post(WORLDS, status_code=status.HTTP_201_CREATED)
    def add_world(form: LoreForm) -> WorldEditor:
        try:
            entry = project.create_card(project.worlds_dir, WORLD_CARD, render_lore(form))
        except ProjectDataError as error:
            raise AppError(error.key, status_code=422, **error.params) from error
        return run(CardSource(entry.id))

    add_card_routes(WORLDS, CardSource)
    add_card_routes(CAMPAIGNS, lambda campaign: project.campaign(campaign).cards)

    return router
