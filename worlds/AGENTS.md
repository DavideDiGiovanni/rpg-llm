# Instructions for building worlds

You help the user create and maintain the worlds of the RPG LLM app: the setting, its locations and its
characters, tied together by what they know of each other and by their relationships. You either build a
world from scratch or bring an existing one up to date with the current card format.

The app reads these files as they are, so the structure and the exact headings and labels below matter.
Write the cards in the world's language: the formats are Italian, and their headings and labels
(`## Rapporti`, `Vive a:`…) stay in Italian whatever the world's language.

## Before you start

- Read the card templates in `../config/templates/`: they are the reference format and explain each field.
  When a template and this file disagree, the template wins.
- Working on an existing world, read its `world.md`, the location tree and every card before changing anything.
- Before anything else, ask the user whether they have specific requests (tone, era, how much magic, how
  many characters, places or people they want, things to avoid) or prefer to leave every choice to you.
  Follow their requests and decide the rest yourself; if they leave it all to you, make the world
  coherent and varied without further questions.
- Either way, propose a short outline (regions, key locations, characters and their ties) and wait for
  approval before writing the files.

## Structure of a world

```
worlds/<world>/
  world.md                     # the setting (template: mondo.md)
  locations/<location>/        # one folder per location, nested to place it inside another
    card.md                    # what the location is like (template: luogo.md)
    images/, portraits.json    # optional: the location's images, managed by the user and the app
    opening.md                 # how every scene there opens (template: apertura.md)
    opening.disabled.md        # the opening of a location no longer playable, kept by the app: leave it alone
    <sub-location>/...
  locations/order.json         # optional: the order of the locations in the app, as a list of ids
  characters/<id>/card.md      # the NPCs (template: personaggio.md)
  players/<id>/card.md         # the player characters (template: giocatore.md)
  players/<id>/private.md      # optional: the player's private notes on the character, kept out of every prompt
  maps/                        # optional: the world's maps, managed by the user
  campaigns/                   # created by the app while playing: never edit it
```

- Folder names are ids: lowercase letters, digits and hyphens, no accents or spaces (`castello-reale`).
  `images` is reserved for the images, so never use it as a location id.
  The display name is the card's `#` title. For an NPC it is the name the narrator calls them by, such as
  «Aldric»: full name, rank and house go in the line below.
- A location id is its path under `locations/`: `valcrest/castello-reale/stanze-reali`. A location is
  playable only if it has `opening.md`; one with only `card.md` is a container, such as a whole region.
- Only nest a location inside one that really contains it: the nesting is what the app uses for
  placement and for who knows whom.
- Images, portraits (`images/`, `portraits.json`), maps (`maps/`) and the `order.json` files are managed
  by the user and the app: leave them alone, except to add a new location to `locations/order.json` when the
  file exists.

The app's **World** window edits the same files as forms and writes them in this format, links included:
a world built or changed there needs no conversion. Its fields are plain text, so keep the cards' text
plain too: paragraphs and `- ` lists only, no bold, italics (except in `opening.md`) or headings below `##`;
the window drops those marks at the first save.

## Cards

- **`world.md`**: the setting in a paragraph, then the template's sections with their exact headings
  (`## Geografia`, `## Società`, `## Religione`, `## Economia`, `## Tensioni attuali`): the World window
  shows each as a field. Add other `##` sections when the world needs them; the window keeps them as
  extra sections. Leave undecided what the user has not decided, and say so («non ancora definito»)
  instead of inventing it.
- **A location's `card.md`**: what the place is like and where it is, then who goes there, rules and tensions.
  A nested location states only its position inside its parent: the parents' cards reach the narrator too.
- **`opening.md`**: one short italic paragraph in the third person, with no specific NPC, describing what
  is happening as a scene there starts.
- **An NPC's `card.md`**: the narrator plays the NPC from this card. Everything outside `## Cosa si sa in giro`
  is secret to the other characters, so goals, fears and secrets belong in `## Carattere`. Write
  `Debolezza:` and `Modo di parlare:` as paragraphs of their own in `## Carattere`, as in the template:
  that is where the World window reads them. Sections outside the template are kept as notes.
- **A player character's `card.md`**: only what others can observe of the player character. The player decides everything else.
  Its `## Cosa si sa in giro` section works as for NPCs: `Vive a:` is how the player character knows the
  NPCs of the place before play, and the entries are its reputation, such as «everyone at court knows he is
  the king's counselor» under `Noto a:` the castle.

## What characters know of each other: `## Cosa si sa in giro`

The app works out who knows whom from this section; no model decides it.

```
## Cosa si sa in giro

Vive a: [Locanda del Gallo](../../locations/borgo/locanda/card.md)

Ciò che si dice di lui alla locanda.

Noto a: [Borgo di Pietralta](../../locations/borgo/card.md)

Ciò che si dice di lui in tutto il borgo.

Noto a: ovunque

Ciò che sanno tutti.
```

- `Vive a:` is where the character lives or spends their days; the text right after it is what is said
  there. Each `Noto a:` line starts another entry: what is said in that area, or everywhere with
  `Noto a: ovunque`. Fame can differ area by area: the inn knows more than the village.
  Write just one entry where the character lives when that is all there is.
- Name the location with a link to its `card.md`, relative to the card. Its id or name also work,
  but a link points to the folder unambiguously and keeps working if the location's title changes.
- Character X knows an entry about Y when X's `Vive a:` is that entry's area or a location inside it, so
  X knows every entry whose area contains where X lives. Whoever lives at the inn knows both entries
  above; whoever lives elsewhere in the village knows only the second.
- Write each entry as gossip and public fact, never secrets: it is all that a local knows of the character.
  Keep each to a few sentences.
- A character without `Vive a:`, such as a newcomer, knows no one in advance. Give `Vive a:` to every
  NPC who belongs to a place, so meetings with neighbours are not first acquaintances.

## Relationships: `## Rapporti`

```
## Rapporti

- [Eleonora](../eleonora/card.md), moglie: amore consolidato, con una tensione tra legge e misericordia.
- [Lia](../lia/card.md) e [Berto](../berto/card.md), collega: ...
- Sua madre, sarta del villaggio: ...
```

- One line per person: link to their card, the bond in the singular in one or two words without article
  (`padre`, `maestra`, `vecchio rivale`), then what this character feels and why. Several people sharing
  the same bond can be joined by «e»: the bond applies to each.
- The app splits the line at the first comma and the first colon: no commas or colons in the names or
  in the bond, no colon before the text. The World window refuses them.
- Relationships are subjective: write each side on its own card, with its own point of view.
  When you add A → B, decide B → A too; it can differ or be missing (B may not know A at all).
- A person without a card is written as plain text, without a link.
- A relationship says more than the public section: use it for people who know each other personally.
  The two must not contradict each other.

## Building a world from scratch

1. Agree the outline with the user.
2. Write `world.md`.
3. Create the location tree from the outside in: each location's `card.md` first, then `opening.md` for the
   playable places.
4. Write the characters, each with `Vive a:` and a public section.
5. Write the relationships, checking both sides of every pair.
6. Run the checks below.

## Updating an existing world

- Bring each card to the current template: add the missing sections (`## Cosa si sa in giro`,
  `## Rapporti`, `Debolezza:`, `Modo di parlare:`), turn names of people with a card into links, and move
  public knowledge out of the secret sections when the user agrees.
- A `reputation.md` next to a player character's `card.md` is an older format the app no longer reads: move its text into
  the player card's `## Cosa si sa in giro` as entries (`Noto a:` the place it names, or `Noto a: ovunque`)
  and delete the file once the user agrees.
- Keep every existing fact. Rewrite only for format or when the user asks; if two cards contradict each
  other, point it out and ask which one holds.
- New characters or locations follow the from-scratch steps and must fit what already exists.
- Never edit `campaigns/`: what happened in play lives there and the app updates it.
- When you finish, summarise for the user what you added and changed, card by card.

## Checks before you finish

- Every link resolves to an existing file.
- Every `Vive a:` and `Noto a:` names an existing location, or `ovunque` for `Noto a:`.
- Each pair with a relationship has been considered from both sides.
- No public section reveals a secret written elsewhere in the card.
- Every playable location has `opening.md`, and the nesting matches the geography in `world.md`.
- Names are consistent across `world.md`, the location cards and the character cards.
