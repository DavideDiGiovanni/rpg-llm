# Instructions for building worlds

You help the user create and maintain the worlds of the RPG LLM app: the setting, its locations and its
characters, tied together by what they know of each other and by their relationships. You either build a
world from scratch or bring an existing one up to date with the current card format.

The app reads these files as they are, so the structure and the exact keys below matter.
Write the cards' text in the world's language. The data the app reads from the characters' cards is a YAML
front matter with English keys, the same in every language.

## Before you start

- Read the card templates in `../config/templates/<language>/`, `en/` or `it/`, in the world's language (for
  another language, follow `en/` and write the text in the world's language): they are the reference format
  and explain each field.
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
  world.md                     # the setting (template: world.md)
  locations/<location>/        # one folder per location, nested to place it inside another
    card.md                    # what the location is like (template: location.md)
    images/, portraits.json    # optional: the location's images, managed by the user and the app
    opening.md                 # how every scene there opens (template: opening.md)
    opening.disabled.md        # the opening of a location no longer playable, kept by the app: leave it alone
    <sub-location>/...
  locations/order.json         # optional: the order of the locations in the app, as a list of ids
  characters/<id>/card.md      # the characters, any of whom the player can play (template: character.md)
  maps/                        # optional: the world's maps, managed by the user
  campaigns/                   # created by the app while playing: never edit it
```

- The world is a template: each campaign copies its setting, locations and characters, with their images, when
  it starts and plays its own copy. Changing the world, adding a location or a character included, does not change
  the campaigns already started, only the ones created afterwards.
- There is no separate player card: the player chooses whom to play among the characters, so write the
  character meant for the player as a full card like the others.

- Folder names are ids: lowercase letters, digits and hyphens, no accents or spaces (`castello-reale`).
  `images` is reserved for the images, so never use it as a location id.
  The folder name is also how the cards refer to each other: never rename a folder.
  The display name is the card's `#` title. For an NPC it is the name the narrator calls them by, such as
  «Aldric»: full name, rank and house go in the line below.
- A location id is its path under `locations/`: `valcrest/castello-reale/stanze-reali`. A location is
  playable only if it has `opening.md`; one with only `card.md` is a container, such as a whole region.
- Only nest a location inside one that really contains it: the nesting is what the app uses for
  placement and for who knows whom.
- Images, portraits (`images/`, `portraits.json`), maps (`maps/`) and the `order.json` files are managed
  by the user and the app: leave them alone, except to add a new location to `locations/order.json` when the
  file exists.

The app's **World** window edits the same files as forms and writes them in this format, front matter included:
a world built or changed there needs no conversion. Its fields are plain text, so keep the cards' text
plain too: paragraphs and `- ` lists only, no bold, italics (except in `opening.md`) or headings below `##`;
the window drops those marks at the first save.

## Cards

- A character's `speech` is the colour of the voice: tone, rhythm and vocabulary, such as «voce bassa e vellutata,
  senza fretta». Never a behaviour or a catchphrase, such as «ripete gli ordini ricevuti» or «pieno di domande»: the
  model playing the character applies it in every turn, and the character sounds like a puppet.
- `world.md`, the location cards and `opening.md` describe the world as it stands, a static state: no plot
  threads, mysteries or events waiting to be investigated, such as «people wonder about the light in the mill».
  The narrator describes the places in every scene and would keep pulling such a hook in. A tension is a lasting
  condition, such as a rivalry between guilds, not a story to follow; the plot and its direction belong to the
  campaign. A place changes only when something happens to it in play.
- **`world.md`**: the setting in a paragraph, then the template's sections, such as `## Geography` or
  `## Geografia`: the World window shows every `##` section of the card as a field, and gives the template's
  guidance to those with its exact headings. Add other `##` sections when the world needs them. Leave undecided what the user has not decided, and say so («non ancora definito»)
  instead of inventing it.
- **A location's `card.md`**: what the place is like and where it is, then who goes there, rules and tensions.
  A nested location states only its position inside its parent: the parents' cards reach the narrator too.
- **`opening.md`**: one short italic paragraph in the third person, with no specific NPC, describing what
  is happening as a scene there starts.
- **A character's `card.md`**: the character is played from this card, in its own turns, by a model or by the
  player. The narrator sees only the line of presentation, `## Aspetto`, `strengths`, `weakness` and
  what is said of it where the scene is: write in `## Aspetto` whether it carries a weapon. The front matter
  holds its data (below); the body holds the `#` title, a line of presentation, `## Aspetto` and `## Carattere`.
  Everything except `home` and `reputation` is secret to the other characters: secrets belong in
  `## Carattere`, and what drives the NPC in its inner life (below). The two headings are recognized in the app's languages (`## Appearance` and
  `## Personality` in English); other `##` sections are kept as notes.

## The front matter

```
---
home: borgo/locanda
reputation:
  - place: borgo/locanda
    text: Ciò che si dice sul suo conto alla locanda.
  - place: borgo
    text: Ciò che si dice sul suo conto in tutto il borgo.
  - place: everywhere
    text: Ciò che sanno tutti.
strengths: ciò in cui eccelle, come l'abilità con la spada o l'ascendente sui soldati.
weakness: i difetti o i limiti che lo mettono in difficoltà.
speech: tono, ritmo e lessico della voce, per esempio «voce bassa, senza fretta; complimenti che suonano come minacce».
ambition: ciò che vuole dalla vita, a lungo termine.
goals:
  - ciò che sta cercando di ottenere adesso
fears: ciò che teme davvero.
commitments:
  - una promessa, un incarico o un appuntamento in corso, con chi e per quando
relations:
  - character: eleonora
    bond: moglie
    feeling: amore consolidato, con una tensione tra legge e misericordia.
  - character: lasher
    bond: consigliere
    feeling: ne ascolta il giudizio più di quello di chiunque altro.
  - name: Sua madre
    bond: sarta del villaggio
    feeling: le manca.
---

# Aldric
```

- The keys stay in English; the values are in the world's language. Leave out a key with nothing to say,
  except `strengths` and `weakness` in an NPC's card: keep them, empty (`strengths: ""`) if undecided.
- The inner life of an NPC, `ambition`, `goals` (one to three), `fears` and `commitments`, is what moves it
  even when nobody is watching: it acts on it in its turns, and the actions off screen follow it. Make it concrete
  and tied to the world, such as «pagare il debito con Vargan prima del raccolto», not «essere felice». Ambition
  and fears are lasting; goals and commitments are what the NPC is busy with when the campaign starts, with
  whom and by when. The narrator of a scene in turns never sees them.
- Do not write `pending`, `mood`, `condition` or `tensions` in a world's card: they belong to a
  campaign's copy, where the app keeps how the character is now and rewrites them at the end of each scene. What a
  character has heard comes from the campaign's events, never from the card.
- A location's card may start with a front matter holding `rumors`: what is talked about there when a campaign
  starts, one short sentence each, such as «Di notte qualcuno ha visto una luce al vecchio mulino». They become
  public events of the campaign's first day, known to whoever lives around the location, and fade as fresher news
  arrives. Write the hooks of the world there, not in `world.md` or in the location's `opening.md`, where they would
  stay in every prompt forever.
- A place is a location id, its path under `locations/` (`borgo/locanda`), or `everywhere` in `reputation`.
  A person is the id of their card with `character:`, or `name:` with the plain name for a person without a card.
- YAML: a value containing `: ` or starting with a quote, `[`, `{`, `#`, `*`, `&`, `!` or `-` goes between
  double quotes (`text: "Lo dicono tutti: è onesto."`). For text over several paragraphs, write `text: |`
  and indent the paragraphs below it.

### What characters know of each other: `home` and `reputation`

The app works out who knows whom from these keys; no model decides it.

- `home` is where the character lives or spends their days. Each `reputation` entry is what is said in an
  area, its `place`, or everywhere. Fame can differ area by area: the inn knows more than the village.
  What is said where the character lives is the entry whose place is its `home`; write just that one
  when that is all there is.
- Character X knows an entry about Y when X's `home` is that entry's place or a location inside it, so
  X knows every entry whose area contains where X lives. Whoever lives at the inn knows both entries
  above; whoever lives elsewhere in the village knows only the second.
- Write each entry as gossip and public fact, never secrets: it is all that a local knows of the character.
  Keep each to a few sentences.
- A character without `home`, such as a newcomer, knows no one in advance. Give `home` to every
  NPC who belongs to a place, so meetings with neighbours are not first acquaintances.

### Relationships: `relations`

- One entry per person: the person, the bond in the singular in one or two words without article
  (`padre`, `maestra`, `vecchio rivale`), then in `feeling` what this character feels and why.
- Relationships are subjective: write each side on its own card, with its own point of view.
  When you add A → B, decide B → A too; it can differ or be missing (B may not know A at all).
- A relationship says more than the public data: use it for people who know each other personally.
  The two must not contradict each other.

## Building a world from scratch

1. Agree the outline with the user.
2. Write `world.md`.
3. Create the location tree from the outside in: each location's `card.md` first, then `opening.md` for the
   playable places.
4. Write the characters, each with `home` and `reputation`.
5. Write the relationships, checking both sides of every pair.
6. Run the checks below.

## Updating an existing world

- Bring each card to the current template: add the missing keys (`home`, `reputation`, `relations`,
  `strengths`, `weakness`, `speech`) and move public knowledge out of the secret sections when the user agrees.
- Cards still in the older format, with `## Cosa si sa in giro` (`Vive a:`, `Noto a:`), `## Rapporti`
  and `Debolezza:` / `Modo di parlare:` paragraphs, are converted by the app when it starts, keeping a copy
  in `.local/migrations/`. Let the app convert them rather than doing it by hand, then check the result:
  a place it could not resolve stays as written and the World window flags it.
- A `players/` folder holds player character cards in an older format: the app moves them into `characters/`
  when it starts, and the relations written with `player:` become `character:`. Then bring those cards to the
  character template. A `reputation.md` next to a card is an older format the app no longer reads: move its text
  into the card's `reputation` and delete the file once the user agrees.
- Keep every existing fact. Rewrite only for format or when the user asks; if two cards contradict each
  other, point it out and ask which one holds.
- New characters or locations follow the from-scratch steps and must fit what already exists.
- Never edit `campaigns/`: what happened in play lives there and the app updates it.
- When you finish, summarise for the user what you added and changed, card by card.

## Checks before you finish

- Every front matter is valid YAML between two `---` lines at the very top of the card.
- Every `home` and `place` is an existing location id, or `everywhere` for a `place`.
- Every `character:` is the id of an existing card.
- Each pair with a relationship has been considered from both sides.
- No `reputation` entry reveals a secret written elsewhere in the card.
- Every playable location has `opening.md`, and the nesting matches the geography in `world.md`.
- Names are consistent across `world.md`, the location cards and the character cards.
