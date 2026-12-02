"""The world editor: every card of a world as a form, written back in the Markdown format of the templates.

The cards stay Markdown files that the app reads and anyone can edit by hand. The editor parses them into fields and
renders the fields back, writing the links between cards itself. Sections it does not know are kept as extra sections.
The fields hold plain text: one line per list item and a blank line between paragraphs, with no Markdown marks.
"""

import os
import re
from collections.abc import Callable
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal

from fastapi import APIRouter, status
from pydantic import BaseModel, Field, StringConstraints

from app.core.models import LocationId, ProjectDataError, Slug
from app.core.names import name_key
from app.core.storage import (
    CAST,
    EVERYWHERE,
    FIRST_HEADING,
    LOCATION_CARD,
    LOCATION_OPENING,
    ORDER_FILE,
    WORLD_CARD,
    CastKind,
    Project,
    read_text,
    slugify,
    write_atomically,
)
from app.i18n import AppError
from app.world.aliases import CardLink
from app.world.people import card_relations


# The player's own notes on the player character, kept out of every prompt.
PRIVATE_NOTES = "private.md"
# The opening of a location that is no longer playable, kept for when it is playable again.
SUSPENDED_OPENING = "opening.disabled.md"
PUBLIC_HEADING = "Cosa si sa in giro"
RELATIONS_HEADING = "Rapporti"
SECTION_HEADING = re.compile(r"^##[ \t]+(.+?)[ \t]*$", re.MULTILINE)
LABELED_PARAGRAPH = re.compile(r"^(Debolezza|Modo di parlare):[ \t]*(.*)$", re.DOTALL)
# The app splits a relation line at its first comma and first colon, and a card title is the label of its links.
SEPARATORS = re.compile(r"[,:]")
LIST_ITEM = re.compile(r"^[-*+][ \t]+")
HEADING_LINE = re.compile(r"^#+[ \t]*")
BOLD = re.compile(r"\*\*(.+?)\*\*")
WORLDS = "/api/editor/worlds"
# Guards every save: a character's save also rewrites the cards of the people it relates to.
EDITOR_LOCK = Lock()

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=40000)]
Line = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Step = Literal["world", "locations", "characters", "knowledge", "relations", "players", "done"]


class FameForm(BaseModel):
    """What is said of a character in an area, known to whoever lives there or in a location inside it."""

    place: LocationId | None = None
    everywhere: bool = False
    text: Text = ""


class PublicForm(BaseModel):
    """The public section of an NPC or a player character: where it lives and what is said of it, area by area."""

    home: LocationId | None = None
    fame: list[FameForm] = Field(default_factory=list)


class RelationSide(BaseModel):
    bond: Line = ""
    text: Line = ""


class RelationForm(RelationSide):
    """A line of the Rapporti section: a person with a card, or a person without one named by «name»."""

    target: CardLink | None = None
    name: Line = ""
    # What an NPC target feels in return, from its own card: empty when it has no line about this character.
    # None for a player character or a person without a card, and on save to leave the target's card as it is.
    reverse: RelationSide | None = None


class CardSection(BaseModel):
    title: Name
    text: Text = ""


class CharacterForm(BaseModel):
    name: Name
    intro: Text = ""
    appearance: Text = ""
    personality: Text = ""
    weakness: Line = ""
    speech: Line = ""
    public: PublicForm = Field(default_factory=PublicForm)
    relations: list[RelationForm] = Field(default_factory=list)
    # The card's sections the editor has no field for.
    sections: list[CardSection] = Field(default_factory=list)
    # Lines of the Rapporti section that are not relations, kept as they are after the relations.
    relations_note: Text = ""


class PlayerForm(BaseModel):
    name: Name
    # What others can observe of the player character.
    description: Text = ""
    # Where the player character lives and its reputation.
    public: PublicForm = Field(default_factory=PublicForm)
    # The player's own notes, such as background and hidden goals: never sent to a model.
    private_notes: Text = ""


class LocationForm(BaseModel):
    name: Name
    description: Text = ""
    playable: bool = False
    # The opening without the italic marks; a location no longer playable keeps it for when it is playable again.
    opening: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ""


class NewLocation(LocationForm):
    parent: LocationId | None = None


class LoreSection(CardSection):
    # A section of the world template, which the editor always shows; the others can be renamed and removed.
    fixed: bool = False
    # The template's guidance for a fixed section.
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

    kind: Literal["world", "locations", "characters", "players"]
    id: str
    severity: Literal["error", "missing", "hint"]
    key: str
    params: dict[str, str] = Field(default_factory=dict)


class CharacterView(BaseModel):
    id: Slug
    form: CharacterForm


class PlayerView(BaseModel):
    id: Slug
    form: PlayerForm


class LocationView(BaseModel):
    id: LocationId
    parent: LocationId | None
    form: LocationForm


class WorldEditor(BaseModel):
    id: Slug
    lore: LoreForm
    locations: list[LocationView]
    characters: list[CharacterView]
    players: list[PlayerView]
    checks: list[EditorCheck]
    # The first step of the guided creation the world has not completed.
    step: Step
    # The names of the world's campaigns, which see every change at once.
    campaigns: list[str]
    # The id of the card the request created.
    created: str | None = None


Issues = list[EditorCheck]


def split_card(card: str) -> tuple[str, str, list[tuple[str, str]]]:
    """The title, the text before the first section and each level-two section with its heading."""
    heading = FIRST_HEADING.search(card)
    title = heading[1].strip() if heading else ""
    body = card[heading.end():] if heading else card
    intro, *parts = SECTION_HEADING.split(body)
    sections = [(name.strip(), text.strip()) for name, text in zip(parts[::2], parts[1::2])]
    return title, intro.strip(), sections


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


def relative_link(card: Path, target: Path, label: str) -> str:
    return f"[{label}]({Path(os.path.relpath(target, card.parent)).as_posix()})"


class WorldCards:
    """The cards of one world, read as forms and written back."""

    def __init__(self, project: Project, world: Slug):
        self.project = project
        self.world = world
        project.world_card(world)
        self.folders = {folder.id: folder for folder in project.location_folders(world)}
        self.titles: dict[tuple[str, str], str] = {
            (kind, entry.id): entry.name for kind in CAST for entry in project.cast(world, kind)
        }
        keys: dict[str, list[CardLink]] = {}
        for (kind, slug), title in self.titles.items():
            keys.setdefault(name_key(title), []).append(CardLink(kind=kind, id=slug))
        # The card a name without a link belongs to, when only one card has that title.
        self.cards_by_name = {key: links[0] for key, links in keys.items() if len(links) == 1}

    # Reading

    def read_character(self, slug: Slug, issues: Issues) -> CharacterForm:
        path = self.project.card_path(self.world, "characters", slug)
        return self.parse_character(path, read_text(path), issues)

    def parse_character(self, path: Path, card: str, issues: Issues) -> CharacterForm:
        """An NPC's card text as a form, its links read relative to the card's path."""
        slug = path.parent.name
        title, intro, sections = split_card(card)
        fields = {"appearance": [], "personality": [], "relations_note": []}
        form = CharacterForm(name=title or slug, intro=plain_text(intro))
        for heading, text in sections:
            match name_key(heading):
                case "aspetto":
                    fields["appearance"].append(text)
                case "carattere":
                    for paragraph in paragraphs(text):
                        if labeled := LABELED_PARAGRAPH.match(paragraph):
                            field = "weakness" if labeled[1] == "Debolezza" else "speech"
                            setattr(form, field, one_line(labeled[2]))
                        else:
                            fields["personality"].append(paragraph)
                case "cosa si sa in giro":
                    form.public = self.read_public("characters", path, card, issues)
                case "rapporti":
                    form.relations = self.read_relations(text)
                    others = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("-")]
                    fields["relations_note"].extend(others)
                case _:
                    form.sections.append(CardSection(title=heading, text=plain_text(text)))
        form.appearance = plain_text(joined(*fields["appearance"]))
        form.personality = plain_text(joined(*fields["personality"]))
        form.relations_note = "\n".join(fields["relations_note"])
        return form

    def read_relations(self, section: str) -> list[RelationForm]:
        rows = []
        for relation in card_relations(f"## {RELATIONS_HEADING}\n{section}"):
            for name, link in zip(relation.names, relation.cards):
                rows.append(RelationForm(
                    target=link or self.cards_by_name.get(name_key(name)), name=name, bond=relation.label,
                    text=relation.text,
                ))
        return rows

    def read_public(self, kind: CastKind, path: Path, card: str, issues: Issues) -> PublicForm:
        slug = path.parent.name
        public = self.project.parse_public(self.world, path, card)
        unknown = [entry.value for entry in public.fame if entry.value and not entry.everywhere and entry.place is None]
        if public.home_value and public.home is None:
            unknown.insert(0, public.home_value)
        for value in unknown:
            issues.append(EditorCheck(kind=kind, id=slug, severity="error", key="unknown_place", params={"place": value}))
        return PublicForm(home=public.home, fame=[
            FameForm(place=entry.place, everywhere=entry.everywhere, text=plain_text(entry.text)) for entry in public.fame
        ])

    def read_player(self, slug: Slug, issues: Issues) -> PlayerForm:
        path = self.project.card_path(self.world, "players", slug)
        card = read_text(path)
        title, intro, sections = split_card(card)
        description = [intro]
        public = PublicForm()
        for heading, text in sections:
            if name_key(heading) == name_key(PUBLIC_HEADING):
                public = self.read_public("players", path, card, issues)
            else:
                description.append(f"## {heading}\n\n{text}")
        notes = path.with_name(PRIVATE_NOTES)
        return PlayerForm(
            name=title or slug, description=plain_text(joined(*description)), public=public,
            private_notes=plain_text(read_text(notes)) if notes.is_file() else "",
        )

    def read_location(self, location: LocationId) -> LocationForm:
        folder = self.project.location_dir(self.world) / location
        card = folder / LOCATION_CARD
        title, body = "", ""
        if card.is_file():
            heading = FIRST_HEADING.search(text := read_text(card))
            title = heading[1].strip() if heading else ""
            body = text[heading.end():].strip() if heading else text
        opening = self.project.location_opening(self.world, location)
        suspended = folder / SUSPENDED_OPENING
        if opening is None and suspended.is_file():
            opening_text = read_text(suspended)
        else:
            opening_text = opening or ""
        return LocationForm(
            name=title or self.project.location_name(self.world, location), description=plain_text(body),
            playable=opening is not None, opening=italic_text(opening_text),
        )

    def read_lore(self) -> LoreForm:
        """The world card in sections: those of the template first, in the card's order, then the others."""
        title, intro, sections = split_card(self.project.world_card(self.world))
        return LoreForm(
            name=title or self.world, intro=plain_text(intro), intro_hint=template_intro(self.project),
            sections=lore_sections(self.project, sections),
        )

    def editor(self) -> WorldEditor:
        issues: Issues = []
        lore = self.read_lore()
        locations = [
            LocationView(id=folder.id, parent=folder.id.rpartition("/")[0] or None, form=self.read_location(folder.id))
            for folder in self.folders.values()
        ]
        characters = [
            CharacterView(id=entry.id, form=self.read_character(entry.id, issues))
            for entry in self.project.cast(self.world, "characters")
        ]
        self.add_reverse_relations(characters)
        players = [
            PlayerView(id=entry.id, form=self.read_player(entry.id, issues))
            for entry in self.project.cast(self.world, "players")
        ]
        editor = WorldEditor(
            id=self.world, lore=lore, locations=locations,
            characters=characters, players=players, checks=[], step="done",
            campaigns=[campaign.name for campaign in self.project.campaigns() if campaign.world == self.world],
        )
        editor.checks = [*issues, *self.checks(editor)]
        editor.step = guided_step(editor)
        return editor

    def add_reverse_relations(self, characters: list[CharacterView]) -> None:
        """Give each relation toward an NPC that NPC's own line, adding a row for a line that has no answer."""
        by_id = {character.id: character for character in characters}
        lines: dict[tuple[str, str], RelationForm] = {}
        for character in characters:
            for row in character.form.relations:
                if row.target and row.target.kind == "characters" and row.target.id in by_id:
                    lines.setdefault((character.id, row.target.id), row)
        for (source, target), row in lines.items():
            answer = lines.get((target, source))
            row.reverse = RelationSide(bond=answer.bond, text=answer.text) if answer else RelationSide()
            if answer is None and target != source:
                by_id[target].form.relations.append(RelationForm(
                    target=CardLink(kind="characters", id=source), name=by_id[source].form.name,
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
            if form.public.home is None:
                add("characters", character.id, "missing", "no_home")
            if not any(entry.text for entry in form.public.fame):
                add("characters", character.id, "missing", "no_public_text")
            if not form.weakness:
                add("characters", character.id, "hint", "no_weakness")
            if not form.speech:
                add("characters", character.id, "hint", "no_speech")
            if not any(row.bond or row.text for row in form.relations):
                add("characters", character.id, "hint", "no_relations")
            for row in form.relations:
                if row.target and (row.target.kind, row.target.id) not in self.titles:
                    add("characters", character.id, "error", "broken_link", name=row.name)
                elif row.reverse is not None and (row.bond or row.text) and not (row.reverse.bond or row.reverse.text):
                    add("characters", character.id, "hint", "one_sided", name=self.titles[row.target.kind, row.target.id])
        if not editor.players:
            add("world", self.world, "missing", "no_players")
        for player in editor.players:
            if player.form.public.home is None:
                add("players", player.id, "hint", "player_no_home")
        return checks

    # Writing

    def card_path(self, kind: CastKind, slug: Slug | None, name: str) -> Path:
        """The card to write: an existing one, or where a new card with that name will go."""
        if slug is not None and (kind, slug) not in self.titles:
            raise AppError("error.editor.unknown_card", status_code=404, card=slug)
        slug = slug or slugify(name)
        if not slug:
            raise AppError("error.card.invalid_name", status_code=422)
        return self.project.card_path(self.world, kind, slug)

    def location_link(self, card: Path, location: LocationId) -> str:
        if location not in self.folders:
            raise AppError("error.editor.unknown_location", status_code=422, location=location)
        folder = self.project.location_dir(self.world) / location
        target = folder / LOCATION_CARD if (folder / LOCATION_CARD).is_file() else folder
        return relative_link(card, target, self.folders[location].name)

    def person_link(self, card: Path, target: CardLink) -> str:
        title = self.titles.get((target.kind, target.id))
        if title is None:
            raise AppError("error.editor.unknown_card", status_code=422, card=target.id)
        return relative_link(card, self.project.card_path(self.world, target.kind, target.id), title)

    def render_character(self, card: Path, form: CharacterForm) -> str:
        blocks = [f"# {form.name}", card_text(form.intro)]
        if form.appearance:
            blocks += ["## Aspetto", card_text(form.appearance)]
        character = joined(
            card_text(form.personality),
            f"Debolezza: {form.weakness}" if form.weakness else "",
            f"Modo di parlare: {form.speech}" if form.speech else "",
        )
        if character:
            blocks += ["## Carattere", character]
        blocks.append(self.render_public(card, form.public))
        lines = [self.relation_line(card, row.target, row.name, row) for row in form.relations if written(row)]
        if lines or form.relations_note:
            blocks += [f"## {RELATIONS_HEADING}", "\n".join(lines), form.relations_note]
        blocks += [render_section(section) for section in form.sections]
        return joined(*blocks) + "\n"

    def relation_line(self, card: Path, target: CardLink | None, name: str, side: RelationSide) -> str:
        who = self.person_link(card, target) if target else name
        return f"- {who}" + (f", {side.bond}" if side.bond else "") + (f": {one_line(side.text)}" if side.text else "")

    def render_player(self, card: Path, form: PlayerForm) -> str:
        return joined(f"# {form.name}", card_text(form.description), self.render_public(card, form.public)) + "\n"

    def render_public(self, card: Path, public: PublicForm) -> str:
        """«Vive a» and what is said there, then a «Noto a» line before what is said in each other area."""
        entries = [entry.model_copy(update={"text": card_text(entry.text)}) for entry in public.fame if entry.text]
        at_home = [entry.text for entry in entries if public.home and not entry.everywhere and entry.place == public.home]
        others = [entry for entry in entries if entry.everywhere or entry.place != public.home]
        if not public.home and not entries:
            return ""
        home = f"Vive a: {self.location_link(card, public.home)}" if public.home else ""
        lines = [
            (f"Noto a: {EVERYWHERE if entry.everywhere else self.location_link(card, entry.place)}", entry.text)
            for entry in others
        ]
        if home and lines and not at_home:
            # As the cards write it: the wider area right below where the character lives.
            (first, text), *lines = lines
            home, at_home = f"{home}\n{first}", [text]
        return joined(f"## {PUBLIC_HEADING}", home, *at_home, *(joined(line, text) for line, text in lines))

    def write(self, path: Path, text: str) -> None:
        write_atomically(self.project.root, path, f"{text.strip()}\n".encode())

    def write_or_remove(self, path: Path, text: str) -> None:
        if text:
            self.write(path, text)
        else:
            path.unlink(missing_ok=True)

    def save_character(self, slug: Slug | None, form: CharacterForm) -> Slug:
        validate_character(form, slug)
        self.validate_public(form.public)
        card = self.card_path("characters", slug, form.name)
        markdown = self.render_character(card, form)
        others = {}
        this = CardLink(kind="characters", id=card.parent.name)
        for row in form.relations:
            if row.reverse is None or row.target is None or row.target.kind != "characters":
                continue
            if row.target == this:
                raise AppError("error.editor.self_relation", status_code=422)
            other = others.get(row.target.id) or self.read_character(row.target.id, [])
            others[row.target.id] = other
            replace_answer(other, this, form.name, row.reverse)
        if slug is None:
            slug = self.project.create_card(card.parent.parent, card.name, markdown.strip()).id
        else:
            self.write(card, markdown)
        self.titles["characters", slug] = form.name
        for other_slug, other in others.items():
            path = self.project.card_path(self.world, "characters", other_slug)
            self.write(path, self.render_character(path, other))
        return slug

    def validate_public(self, public: PublicForm) -> None:
        if any(not entry.everywhere and entry.place is None and entry.text for entry in public.fame):
            raise AppError("error.editor.place_required", status_code=422)

    def save_player(self, slug: Slug | None, form: PlayerForm) -> Slug:
        validate_name(form.name)
        self.validate_public(form.public)
        card = self.card_path("players", slug, form.name)
        markdown = self.render_player(card, form)
        if slug is None:
            slug = self.project.create_card(card.parent.parent, card.name, markdown.strip()).id
            card = self.project.card_path(self.world, "players", slug)
        else:
            self.write(card, markdown)
        self.write_or_remove(card.with_name(PRIVATE_NOTES), card_text(form.private_notes))
        return slug

    def save_location(self, location: LocationId, form: LocationForm) -> None:
        if location not in self.folders:
            raise AppError("error.editor.unknown_location", status_code=422, location=location)
        folder = self.project.location_dir(self.world) / location
        self.write(folder / LOCATION_CARD, joined(f"# {form.name}", card_text(form.description)))
        kept, dropped = (LOCATION_OPENING, SUSPENDED_OPENING) if form.playable else (SUSPENDED_OPENING, LOCATION_OPENING)
        if form.playable or form.opening:
            self.write(folder / kept, italic(form.opening))
        else:
            (folder / kept).unlink(missing_ok=True)
        (folder / dropped).unlink(missing_ok=True)

    def add_location(self, form: NewLocation) -> LocationId:
        opening = italic(form.opening) if form.playable else None
        description = joined(f"# {form.name}", card_text(form.description))
        entry = self.project.create_location(self.world, form.parent, description, opening)
        directory = self.project.location_dir(self.world)
        if (directory / ORDER_FILE).is_file():
            self.project.save_location_order(self.world, [location.id for location in self.project.locations(self.world)])
        return entry.id

    def save_lore(self, form: LoreForm) -> None:
        self.write(self.project.worlds_dir / self.world / WORLD_CARD, render_lore(form))


def world_template(project: Project) -> tuple[str, str, list[tuple[str, str]]]:
    path = project.config_dir / "templates" / "mondo.md"
    return split_card(read_text(path)) if path.is_file() else ("", "", [])


def template_intro(project: Project) -> str:
    return plain_text(world_template(project)[1])


def template_sections(project: Project) -> list[tuple[str, str]]:
    """The sections of the world template, each with its guidance."""
    return world_template(project)[2]


def lore_sections(project: Project, sections: list[tuple[str, str]]) -> list[LoreSection]:
    hints = {name_key(title): (title, plain_text(hint)) for title, hint in template_sections(project)}
    found = [
        LoreSection(title=title, text=plain_text(text), fixed=name_key(title) in hints, hint=hints.get(name_key(title), ("", ""))[1])
        for title, text in sections
    ]
    present = {name_key(section.title) for section in found}
    missing = [LoreSection(title=title, fixed=True, hint=hint) for key, (title, hint) in hints.items() if key not in present]
    return [*found, *missing]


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


def validate_name(name: str) -> None:
    if SEPARATORS.search(name):
        raise AppError("error.editor.separators", status_code=422, text=name)


def validate_character(form: CharacterForm, slug: Slug | None) -> None:
    validate_name(form.name)
    for row in form.relations:
        sides = [row, row.reverse] if row.reverse else [row]
        for value in [row.name if row.target is None else "", *(side.bond for side in sides)]:
            validate_name(value)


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
    if any(form.public.home is None or not any(entry.text for entry in form.public.fame) for form in characters):
        return "knowledge"
    if any(not any(row.bond or row.text for row in form.relations) for form in characters):
        return "relations"
    if not editor.players:
        return "players"
    return "done"


def editor_router(project: Project) -> APIRouter:
    router = APIRouter()

    def run(world: Slug, change: Callable[[WorldCards], str | None] | None = None) -> WorldEditor:
        try:
            with EDITOR_LOCK:
                created = change(WorldCards(project, world)) if change else None
                editor = WorldCards(project, world).editor()
        except ProjectDataError as error:
            raise AppError(error.key, status_code=422, **error.params) from error
        editor.created = created
        return editor

    @router.get("/api/editor/lore-template")
    def lore_template() -> LoreForm:
        """The sections and guidance of a new world's setting."""
        return LoreForm(name="-", intro_hint=template_intro(project), sections=lore_sections(project, []))

    @router.post(WORLDS, status_code=status.HTTP_201_CREATED)
    def add_world(form: LoreForm) -> WorldEditor:
        try:
            entry = project.create_card(project.worlds_dir, WORLD_CARD, render_lore(form))
        except ProjectDataError as error:
            raise AppError(error.key, status_code=422, **error.params) from error
        return run(entry.id)

    @router.get(WORLDS + "/{world}")
    def world_editor(world: Slug) -> WorldEditor:
        return run(world)

    @router.put(WORLDS + "/{world}/lore")
    def save_lore(world: Slug, form: LoreForm) -> WorldEditor:
        return run(world, lambda cards: cards.save_lore(form))

    @router.post(WORLDS + "/{world}/locations", status_code=status.HTTP_201_CREATED)
    def add_location(world: Slug, form: NewLocation) -> WorldEditor:
        return run(world, lambda cards: cards.add_location(form))

    @router.put(WORLDS + "/{world}/locations/{location:path}")
    def save_location(world: Slug, location: LocationId, form: LocationForm) -> WorldEditor:
        return run(world, lambda cards: cards.save_location(location, form))

    @router.post(WORLDS + "/{world}/characters", status_code=status.HTTP_201_CREATED)
    def add_character(world: Slug, form: CharacterForm) -> WorldEditor:
        return run(world, lambda cards: cards.save_character(None, form))

    @router.put(WORLDS + "/{world}/characters/{character}")
    def save_character(world: Slug, character: Slug, form: CharacterForm) -> WorldEditor:
        return run(world, lambda cards: cards.save_character(character, form))

    @router.post(WORLDS + "/{world}/players", status_code=status.HTTP_201_CREATED)
    def add_player(world: Slug, form: PlayerForm) -> WorldEditor:
        return run(world, lambda cards: cards.save_player(None, form))

    @router.put(WORLDS + "/{world}/players/{player}")
    def save_player(world: Slug, player: Slug, form: PlayerForm) -> WorldEditor:
        return run(world, lambda cards: cards.save_player(player, form))

    return router
