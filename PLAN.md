# RPG LLM project plan

This file tracks status, decisions on the way of working and what is left to do. How each feature works is described in the design documents: open only those the task touches.

## Design documents

- [Game rules](docs/design/game-rules.md): player autonomy, narrator behavior and style.
- [Data and interface](docs/design/interface.md): project layout, data folders, web page, replies, model settings.
- [Session consolidation and memories](docs/design/memories.md): compaction, memory analysis, NPC memories and profile.
- [Training data for the Memory model](docs/design/training-data.md): data collection and export for the Memory model.
- [Campaign world state, aliases and characters](docs/design/world-and-characters.md): world state, aliases, Characters list and graph.
- [Scenes and campaign time](docs/design/scenes-and-time.md): End scene, campaign calendar, cast, off-screen actions.
- [Saves and options](docs/design/saves-and-options.md): saves, language, export, import, deletion.
- [Models and initial parameters](docs/design/models.md): providers, model parameters, loading.

## Status

The numbers refer to [Next phases](#next-phases).

- **In progress:** 9 (memories in a long campaign), 15 (maps), 17 (scenes with several NPCs).
- **Implemented, still to be checked:** 18 (new NPCs), 19 (out of game), 23 (first-person memories).
- **Partly done:** 22 (training data: export of every Memory model task).
- **To verify in play with the configured model:** narrative continuity over long campaigns, the quality of the updates, memory intensity and fading, quotes that leave the subject implied, name linking in **End scene**.
- **To try in the browser:** the **Options** window and importing on another PC.

## Next phases

1. **Done.** Play and resume a first web scene with a world, a main NPC and a player card in folders. Try declared outcomes, attempts and private information.
2. **Done.** Add portraits and gallery. Make the Game and Memory profiles editable from the page, saved in `config/settings.json`.
3. **Done.** Implement the context indicator and verify compaction at 80% with a deliberately small window. Compare E2B and E4B on the same turns.
4. **Done.** The **Update memories** button analyzes the new turns of the scene on request, proposes NPC memories with a source and lets you review them.
5. **Done.** Introduce the campaign and the location: each scene is part of a campaign and takes place in a location of the world, and NPC memories move from the scene to the campaign. Generate `memorie.md` with the Memories section and include `appunti.md` in the context.
6. **Done.** The Who they are now and What they think of… sections are in `memorie.md`, and the campaign world state in `stato.md`, with proposals, approval, manual editing and history.
7. **Done.** Memories and world are updated at compaction, with the summary focused on the scene. The campaign keeps the story date, and **End scene** brings the updates together and advances time.
8. **Done.** Between scenes and with **Pass time** the model proposes the off-screen NPC actions, which the player edits, dismisses or confirms.
9. **In progress.** Pinned memories, selection of the memories relevant to the scene, **Reorganize memories** with merges and archivings. Verify them on a long campaign and evaluate which updates to automate.
10. **Done.** Add the **Saves**: save and load the campaign, with scene, memories and world state, as in a video game.
11. **Done.** Simplify the interface. Done: scene column, campaign separated from the new scene, location and character choice windows with reordering, also in the **Next scene** step of **End scene**. Also done: the **Pending proposals** box with **Update**, and the panels with the entries in force, the ⋯ menus and the NPC card on request.
12. **Done.** Add the campaign aliases and the **Characters** tab with list and relationship graph, in two parts:
    1. **12a**: the aliases, with automatic linking, Memory profile proposals, manual editing and use in the selection of relevant memories.
    2. **12b**: the **Characters** tab with **List** and **Graph**.
13. **Done.** Export and import campaigns and worlds and delete campaigns, in the **Options** window with the **Models** and **Saves** tabs and the ⚙ button in the chat header. Make the scene column sections collapsible, with the model status always visible at the bottom.
14. **Cancelled.** The web model log has been removed. The logs can still be read on disk.
15. **In progress.** Nested locations and temporary scenes are implemented. Maps in the **World** panel are pending.
16. **Done.** English documentation (the Italian translation was later removed) and the interface language in the **General** tab of **Options**.
17. **In progress.** Scenes with several NPCs. Done: the cast in **New scene**, group entrances with **+ Characters**, **Mark as already present**, **Pass turn** with an optional direction, exits from the scene, narrated exits, the choice of a message in the chat and present-tense narration. To verify in play with the configured model.
18. **Implemented, to be checked in play.** New NPCs in **End scene**, as described in [New NPCs from the scene](docs/design/scenes-and-time.md#new-npcs-from-the-scene). To consider later: recovering memories from closed scenes where the character already appeared, and proposing an NPC when the narrator introduces a new name during a turn.
19. **Done.** Out-of-game channel. **Out of game**, next to **Send** and **Pass turn**, sends the text of the input box as a question to the narrator, who answers briefly as the narrator without advancing the scene. The exchange appears in the chat with its own style and stays in the narrator's history until compaction; the memory, world, alias and off-screen analyses and the summary ignore it. **Regenerate** accepts a direction, as **Pass turn** does: the direction belongs to the version it produces, appears with it when browsing the versions, and the analyses ignore it.
20. Portrait focal point. A click on a portrait sets the point that its thumbnail and the main portrait keep in view, saved with the image. The **Portraits** window recommends a portrait or square format.
21. Lasting directions for the narrator: a campaign text, edited by hand, that always enters the narrator's prompt. To evaluate afterwards: the narrator proposes a direction after an out-of-game correction, approved like the other proposals.
22. **Done.** Training data for the Memory model, as described in [Training data for the Memory model](docs/design/training-data.md#training-data-for-the-memory-model), in two parts:
    1. **22a** (**done**): the collection option, the evidence and heuristic checks with their keys, flagged proposals in the review box, the review events with the reasons, the two files in `.local/training/` and the review guide for testers.
    2. **22b** (**done**): the memories added by hand and the `./rpg training-export` command.
    3. **22c** (collection done, export to do): every Memory model task in the dataset, as described in **Every Memory model task in the dataset**.
23. **Implemented, to be compared.** First-person memories as an experimental variant of the analysis, described in **First-person memories (experimental)**.
24. Consistency between open scenes of the same campaign:
    1. **24a**: a character present in a scene that is not closed cannot join another scene. This holds for the player character and for NPCs, in **New scene**, in **+ Characters** and in the **Next scene** step of **End scene**: the choice stops with the message "This character is already present in another scene".
    2. **24b**: outside a scene, **Pass time** can be clicked only when every scene of the campaign is closed.
25. World chronicle. A **Chronicle** tab, beside **Characters** in the scenes column, tells what is happening in the world in the voice of a scribe, day by day, from the approved events of the world state. Entries carry the story date ("Year 1, summer, day 3") and, when it adds colour, the weather of the day.
    - The app writes the days not yet told when the tab opens, so **End scene** does not wait for another model reply. It skips days without events and joins a jump of several days off screen into one entry. The text is saved per day; when an event of that day is undone or edited, the day is rewritten.
    - The **Game** profile writes it, as for off-screen actions, because it is narrative text: it stays out of the Memory model data collection and out of the narrator's context, which already receives the world state.
    - The scribe is omniscient: it tells every approved event, secrets and off-screen actions included, because the player has already read and approved them in the review. The text marks who knows each fact, from the event's "who knows": "At court it was openly discussed…" for a public fact, "Few learned that…" for one known to those present, "No one knew, but…" for a secret one. So the player tells apart what their character can know. A court scribe, limited to public facts, would make sense only if one day the review no longer showed everything to the player.

## Backlog

### Decided, to implement

- **First person as the only memory voice** (decided on 2026-12-01), in this order:
  1. export of first-person memories for fine-tuning, because `./rpg training-export` writes only third-person examples; the third-person data already collected stays as history;
  2. removal of `memory_voice` from settings, **Options** and code, of the `third` branches and of the memory prompts no longer used;
  3. first person for off-screen actions, memories added by hand and the Who they are now and What they think of… labels;
  4. conversion of existing archives, approved by the player, with **Improve memories** or a dedicated step;
  5. design documents, README and tests.
- Simplify the world analysis (`WORLD_INSTRUCTIONS` in `app/world.py`) as done for memories: it still asks for an exact quote and for events, characters and locations in one reply.
- Review the narrator, compaction summary (`app/context.py`) and name linking prompts for a 12b model: fewer constraints at once, concrete examples with neutral names, no names from a campaign.

### Technical

- Data collection misses the archivings of **Reorganize memories** and their restores, the outcomes of event unification, and the world entries and profile relationships added by hand.
- Split the frontend into native ES modules without a build step, with a single runner for the operations in progress.
- Add ruff and a `./rpg lint` command.
- Add tests for `app/settings_api.py`, `app/portraits.py` and the parsing of Ollama streaming.
- Make the **Pending proposals** box collapsible on mobile.
- Long campaigns, to check again: profile, reorganization and unification see at most 40 memories; archives and automatic saves grow without limit; the scene list, **Pass time** and the portrait lists get slower or exceed the context as the campaign grows.

### To evaluate

- Play as the narrator.

- The unification of repetitions leaves some duplicates of the same batch: with `gemma4:12b`, a last batch can repeat two memories proposed earlier in the same analysis.
- A **Story** mode next to the current free play. Before the first scene the player gives an outline, picks archetypes from the world's documents, or leaves the narrator free. The narrator writes a plot outline hidden from the player and follows it, bringing in characters and locations where the story needs them.
- Keep the model loaded during play: send `keep_alive` with every request, for example 30 minutes and configurable in `config/settings.json`, so a pause longer than Ollama's default 5 minutes does not reload the model. The cost is the video memory held for that time.
- Fine-tune the small Memory model once the collection of step 22 holds a few hundred reviewed examples with stable prompts: LoRA on the reviewed memories and world updates and on the preferred and rejected pairs, in a single adapter for both tasks, compared with the memory and world regression check before and after.
- Fine-tune the Game profile by distillation: a larger teacher model plays the narrator, and a small model learns its rules and style. The data come from the teacher's turns in the testers' games, with the full prompt, and from the preferences the game already produces: the version kept after **Regenerate** against the discarded ones, the narrator messages edited by hand, and the turns followed by an **Out of game** question. The fine-tuning of the Memory model comes first as a pilot. To check: the video memory needed for LoRA on long contexts, the license of the teacher model, and how to measure a narrator's quality.
- Last in the list: graphic themes selectable in **Options**, built on the color variables of the stylesheet.

### Game rules

Design: [game-rules.md](docs/design/game-rules.md).

- To evaluate: make it clearer who speaks or acts, also with a label such as `Lia:` when it resolves an ambiguity. With the label, the thumbnail of the speaking character, recognized through the aliases, could appear next to the line. Leave room for passages of narration only, action only or dialogue only. Check whether it improves the attribution of memories.

### Data and interface

Design: [interface.md](docs/design/interface.md).

- To implement with the maps of step 15: the location image in the **Choose location** window.
- To improve: the interface has many buttons with different functions and feels crowded. It should be simplified as much as possible: group actions by purpose, show only the frequently used ones up front, move the others into menus or into the **End scene** flow, and use consistent names across memories, profile and world.
- To implement: **maps** in the **World** panel. The images in `mondi/<mondo>/mappe/` can be viewed from the page; a location's map is shown when the scene takes place there.
- To evaluate: when the lore exceeds its share of the context, split it into sections and send the narrator only those relevant to the scene, with the same criterion as memories. Today the lore enters in full.
- To implement: the checks that do not need a model move to `tests/` with pytest and a fake provider, so they stay in the repository.

### Session consolidation and memories

Design: [memories.md](docs/design/memories.md).

- To verify in play: whether a meeting in a place unusual for the NPC reliably becomes a memory that also says how it went, for example «Aveline ha incontrato Lasher nel Bosco Antico e ha rifiutato la sua scorta».
- To do if the variant is confirmed: move off-screen actions and memories added by hand to the first person; propose the conversion of third-person archives, approved like the other proposals; show the NPC's memories on its card as personal experience.
- **Linking people mentioned in a memory**:
  - Planned. A memory can link each mention to a person in the campaign, using the person's identifier. The app generates a Markdown link to the character card, when available, using the name or description in the memory as its label. For example, Eleonora's «Nessel» and «the master merchant» can both open Borwick's `character.md`. The text keeps Eleonora's wording and point of view.
  - Link unambiguous approved aliases automatically. In the review and editing views for pending and approved memories, show **Person referred to** for each mention. Suggest Borwick when «Nessel» is a unique surname match. The player can confirm the suggestion, choose another person or leave the mention unresolved, with the source quote visible.
  - Use confirmed links to prioritize memories about a person who returns to the scene. A confirmation applies to the specific mention. The player can also choose to add its wording as a campaign alias. An old memory can be linked when opened.
  - Start with automatic alias matches, surname suggestions and the review control. Then evaluate whether the Memory model should propose links for descriptions such as «the master merchant» from the scene context.

### Campaign world state, aliases and characters

Design: [world-and-characters.md](docs/design/world-and-characters.md).

- To implement: a public event proposes a memory to each NPC with a card who would hear of it, with source «voce» ("rumor") or «sentito da…» ("heard from…"), to be approved like the other memories.
- To evaluate: **Identity proposal**, modeled on the Nemesis system. During the world update, for a character without a card the player has interacted with at length, the model proposes a card modeled on the existing ones: introduction, appearance, personality, weakness, way of speaking and relationships.
  - The signal for proposing it: the lines addressed to the character, its presence in several events or in several scenes.
  - The facts already established in play are constraints, proven by quotes from the transcript; the model invents only the rest.
  - Once approved, the card goes into `mondi/<mondo>/personaggi/`: the NPC can be chosen for scenes, has memories and a profile and acts off screen. The memories of the scene in which it was born are extracted with **Update**.
  - It requires the campaign aliases, to link the names the character was referred to by before it had one. The card starts without a portrait.
- To evaluate: a numeric value for each NPC's relationship with the player's character, positive or negative, as a level of "nemesis" or alliance. It would be updated with the approved memories and would accompany the relationship in the NPC's profile.
- To evaluate: extras. People without a card are the placeholders of extras. The app counts the scenes in which one of their aliases appears, from the transcripts, without a separate file. After a number of appearances, for example when the story returns several times to the same inn, an extra joins the candidates of **New NPCs** in **End scene**, even without a strong interaction. When the card is created, its aliases move to the card, as for the world-state characters.
- To evaluate: pass the aliases to the world state analysis, so the subjects of the Characters section use a single name per person.

### Scenes and campaign time

Design: [scenes-and-time.md](docs/design/scenes-and-time.md).

- To evaluate: the context cost of many NPCs. The approved memories of the NPCs present already share one budget, while each card enters in full; the context meter could show the share of each NPC.
- To evaluate: a single memory analysis for all the NPCs present at **End scene**, in place of one pass per NPC, to verify with the local models because it may lower the quality.
- To evaluate: whether the narrator stops at the threshold when the player's character leaves the location of the scene, once the autonomous NPC creation of step 18 is available.
- To implement: NPCs with a card not yet met in the campaign also act off screen when recent events concern them, for example when they are named or a family member of theirs is affected.
- To implement: the player's character has an entry in the Characters section of the world state, for example «ricercato per aver colpito il re» ("wanted for striking the king"). Off-screen actions propose it as a consequence of what the NPCs do, without making the player's character act.
- Start with manual review of the updates to lore and memories. Later evaluate saving new memories automatically, with approval for changes to the canon, contradictions and removals.

### Saves and options

Design: [saves-and-options.md](docs/design/saves-and-options.md).

- A **World** tab will be added when the world has content to manage from the page, such as the maps of step 15; at that point **Export world** can move there.

## Documentation

- The project's original code is released under the [MIT License](LICENSE), with copyright attributed to Dave.
- The documentation is in English: `README.md` for setup and use, `PLAN.md` for status and open work, `docs/design/` for how each feature works.
- `docs/it/` is reserved for the game instructions in Italian, to be written.

### End-to-end test

Prepare a scene with two NPCs who know the player by different names, a piece of private information, a testimony, a declared immediate outcome and an attempt. Force compaction and resume the scene with each NPC. Verify the outcomes, the continuity of the scene and what each one knows. Approve and undo an update to verify that the state is rebuilt.
