# Saves and options

## Campaign

- A campaign has a name, unique within its world, and an optional **plot or direction**: a text of the player, up to 4,000 characters, on the story they want to live, such as "the king has been poisoned and my character wants to find out who did it". Both are chosen in the campaign form and saved in `campaign.json` (`name`, `direction`).
- The narrator always receives the direction, after the world lore and the scene's location, as a section «Trama e direzione della campagna» that asks it to steer events and NPCs gradually that way, without deciding for the character the player plays and without letting NPCs know what they cannot know. The NPCs' own turns and the Memory model do not receive it.
- The **Campaign** tab of the [Campaign window](world-and-characters.md#world-window), opened by **Campaign** in the campaign column, edits the name and the plot or direction of the selected campaign, saved together with **Save** (`PUT /api/campaigns/<campaign>`); an empty field removes the direction. Until phase 31h3 the form was in the **Saves** tab of **Options**.

- The selected campaign is saved as `last_campaign` in `config/settings.json` whenever it changes, and the page starts from it. The browser reopens its last scene only if it belongs to that campaign.

## Saves

- The **Game** section of the **Saves** tab, in the **Options** window, works like the save and load menu of a video game. It is the only place in the interface for saving and loading, and it applies to the selected campaign.
- **Save**, at the top of the section, saves the open scene with a name, initially the story date and the message number, such as "Year 1, spring, day 3, evening · message 42". It does not appear in closed scenes. Without an open scene the section shows "Open a scene to save".
- Below is the list of the campaign's saves, most recent first: name, NPC and location of the scene, story date and time of the save, with the **Load** button. The ⋯ menu of a manual save holds **Rename** and **Delete**. Autosaves are in the collapsed **Autosaves** group.
- The app saves automatically when each scene opens and in **End scene** just before the final change. The end-of-scene save holds the review approvals and the original date.
- A save copies the state of the campaign at that point: `campaign.json`, the campaign's copy of the world (`world.md`, `locations/`), `world_state.json` with `world_state.md`, the `characters/` folder with each character's card, memories and notes, all without images, and the scene file. It lives in `campaigns/<campaign>/checkpoints/<id>/` with `checkpoint.json`: name, scene, message count, story date, time of the save, type (manual or automatic) and the campaign scenes that existed at that moment. The other scenes are not copied.
- **Load** continues the game in a new campaign, a copy of the campaign at the time of the save, and opens the saved scene, reopened if it was closed. The original campaign stays as it was: loading loses nothing, and the memories, world and scenes after the save stay in the original campaign with no need to reconcile them. The player names the new campaign in a small window, which proposes the name of the original campaign with the first free number, such as «Valdombra (2)»; a name already used in the world is refused.
- The loaded campaign also contains the other scenes that existed at the time of the save, in their current state: the turns played in those scenes after the save remain to be analyzed with **Update**. The scenes get new ids, replaced everywhere in the copy: analyzed messages of memories and world, memory scenes and world evidence. The campaign records its source campaign and save, which the **Game** section shows at the top.
- **Save** and **Load** need the whole campaign: they are refused while any operation on the campaign is in progress (a narrator reply, an analysis, a profile proposal, a rewrite, a reorganization, name linking), and every other operation on the campaign is refused while they run.

## Options

- The ⚙ button in the chat header opens the **Options** window, reachable also with the scene column hidden and without an open scene. The window has three tabs:
  - **General**: the language for the interface and the narration and memory prompts, described in [Language](#language);
  - **Models**: the **Game** and **Memory** profiles, the compaction threshold and the **Reply length** (`verbosity` in `config/settings.json`: `brief`, `balanced`, the default, or `descriptive`). The choice fills the `{length}` placeholder of `roleplay_turns.md` and `character_turn.md` with the `length.narrator_turns.*` or `length.character.*` fragment, so it applies to every scene from the next reply. With **Brief** or **Descriptive**, the turn request also recalls the length with a `length.reminder.*` fragment, because a 12b–26b model forgets rules placed far up in a long prompt: the narrator's after the player's message, a character's at the end of the line that asks for its turn, since as a separate last line it made local models answer with their name label, like a transcript line. **Balanced** adds none. A name label at the start of a character's reply, copied from the transcript, is removed with the turn markers;
  - **Saves**: the sections **Game**, described in [Saves](#saves), **Export and import** and **Delete campaign**, all referring to the selected campaign. The campaign's name and direction are edited in the **Campaign** window ([Campaign](#campaign)).

### Language

- The interface is available in English and Italian, with English as the default. The **Language** field in the **General** tab saves the choice in `config/settings.json` (`"language": "en"` or `"it"`) and reloads the page.
- The choice also selects the prompts of every model task from `config/prompts/en/` or `config/prompts/it/`, loaded by `backend/app/core/prompts.py`: one Markdown file per task, such as `roleplay_turns.md`, `memory.md`, `world_update.md` or `npc_draft.md`, and `fragments.yaml` for the short pieces, such as headings, one-line rules and labels, by key with `{name}` placeholders. Both languages have the same files and keys, and a test checks it. `memory_style.md` holds the writing rules of memories, shared by extraction, deduplication, rewrites and merges. The JSON the models receive and return has English keys and values in every language, such as `new_messages`, `known_by: secret` or `role: narrator`, so a task keeps the same schema whatever the language; the prompts name those keys. The narration and every text the models write, from memories to world state, profiles, name links, off-screen actions and summaries, follow the selected language. Cards, saved transcripts and evidence quotes keep their original text. The pages the app writes on disk, `world_state.md` and `memories.md`, follow the interface language when they are written. Story dates, seasons, times of day and weather are shown in the interface language.
- The texts live in `backend/app/i18n/`, one Python dictionary per language (`en.py`, `it.py`) with dotted keys such as `common.save` and `{name}` placeholders. A key missing from a language falls back to English, and a test checks that every language has the same keys and placeholders.
- The page loads `/i18n.js`, which holds the dictionary of the chosen language, before the other scripts. The HTML marks its texts with `data-i18n` attributes and the scripts use `t(key, params)`. The server raises `AppError` with a key, translated into the language of the settings when the response is built.

### Export and import

- **Export campaign** downloads a `.zip` file with the campaign's world and only the selected campaign; **Export world** downloads the same world with all its campaigns. The file takes the name of the campaign or the world.
- The archive has the project structure, `worlds/<world>/…`, so it can also be opened by hand and a later export reproduces the same structure. The zip keeps the portraits as they are, while a JSON file would have to encode them in base64.
- The `campaign.json` file exports the starting season, the current date and the seed used to reproduce the daily weather. The scene dates, the steps of the time skips and the save dates travel in the respective campaign files.
- The world goes in whole: lore, locations, maps, characters with their portraits, and the `order.json` files. An archive with a `players/` folder, from before every character could be played, is refused. The next scene, the off-screen actions and the graph can involve any character of the world. Each campaign goes in with its complete folder, saves included. Thumbnails are left out, because the server regenerates them.
- The export reads the campaign under the same locks as the saves, so the copy is consistent even during a turn.
- **Import** accepts an archive from **Export campaign** or **Export world**, including a world with no campaigns. The rules:
  - a world missing from the project is created in full;
  - in a world already present, missing files are added, identical ones are skipped and different ones stay as they are in the project. The app never overwrites an existing file and at the end lists the different files;
  - each campaign keeps its id and its saves. A campaign with an id or a scene already present in the project is skipped and appears in the outcome: to get a copy of it, load one of its saves. If the name is already in use, the app adds the first free number, as for loaded saves.
- After the import the app selects the first imported campaign and shows the outcome: campaigns imported and skipped, files added and different files left as they were.
- The import accepts only files under `worlds/<world>/` of a single world, without absolute paths, `..` or symbolic links, up to 500 MB, also once extracted. It checks `campaign.json` and the scenes of each campaign before writing any file, and writes `campaign.json` last, as when loading a save: an interrupted campaign does not appear in the list.

### Delete campaign

- **Delete campaign** asks for confirmation and moves the folder of the selected campaign, saves included, to `.trash/<world>/campaigns/<id>/`, from which it can be recovered by copying it back. Every loaded save and every import adds a campaign: this keeps the list clean.
- If the open scene belongs to the deleted campaign, the scene closes and the app selects another campaign. Like **Save** and **Load**, deletion needs the whole campaign.
