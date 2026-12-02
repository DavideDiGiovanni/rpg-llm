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
- **Implemented, still to be checked:** 18 (new NPCs), 19 (out of game), 21 (campaign direction), 23 (first-person memories), 27 (what characters know of each other), 28 (World window), 29 (language-independent worlds: the English prompts of every task, new in 29d).
- **To verify in play with the configured model:** narrative continuity over long campaigns, the quality of the updates, memory intensity and fading, quotes that leave the subject implied, name linking in **End scene**.
- **To try in the browser:** the **Options** window and importing on another PC.

## Next phases

1. **Done.** First web scene with a world, an NPC and a player card.
2. **Done.** Portraits, gallery and model profiles editable from the page.
3. **Done.** Context indicator and compaction.
4. **Done.** NPC memories analyzed on request and reviewed.
5. **Done.** Campaigns and locations.
6. **Done.** NPC profile and campaign world state.
7. **Done.** Updates at compaction, story date and **End scene**.
8. **Done.** Off-screen NPC actions.
9. **In progress.** Memories in a long campaign: verify them and evaluate which updates to automate.
10. **Done.** Saves.
11. **Done.** Simpler interface.
12. **Done.** Campaign aliases and the **Characters** tab.
13. **Done.** Export, import and deletion in **Options**.
14. **Cancelled.** Web model log; the logs can still be read on disk.
15. **In progress.** Nested locations and temporary scenes are done; maps are pending.
16. **Done.** English documentation and interface language.
17. **In progress.** Scenes with several NPCs: to verify in play.
18. **Implemented, to be checked in play.** [New NPCs in **End scene**](docs/design/scenes-and-time.md#new-npcs-from-the-scene).
19. **Implemented, to be checked in play.** **Out of game** and **Regenerate with direction**.
20. Portrait focal point. A click on a portrait sets the point that its thumbnail and the main portrait keep in view, saved with the image. The **Portraits** window recommends a portrait or square format.
21. **Implemented, to be checked in play.** Lasting directions for the narrator: the [campaign's plot or direction](docs/design/saves-and-options.md#campaign), chosen when the campaign is created and editable in **Options**, always enters the narrator's prompt. To evaluate afterwards: the narrator proposes a direction after an out-of-game correction, approved like the other proposals.
22. **Done.** [Training data for the Memory model](docs/design/training-data.md#training-data-for-the-memory-model), with the export of every reviewed Memory model task.
23. **Implemented, to be compared.** First-person memories as an experimental variant of the analysis. See [First-person memories](docs/design/memories.md#first-person-memories-experimental).
24. Consistency between open scenes of the same campaign:
    1. **24a**: a character present in a scene that is not closed cannot join another scene. This holds for the player character and for NPCs, in **New scene**, in **+ Characters** and in the **Next scene** step of **End scene**: the choice stops with the message "This character is already present in another scene".
    2. **24b**: outside a scene, **Pass time** can be clicked only when every scene of the campaign is closed.
    3. **24c**, to discuss: story time across open scenes. Today a scene set in the morning blocks a new scene at noon until it is closed, and **End scene** proposes a time skip that moves the whole campaign. Time must stay consistent, and the characters of one scene cannot appear in another. The simplest option is to allow a single open scene per campaign, which would also settle 24a and 24b.
25. [World chronicle](docs/design/world-and-characters.md#world-chronicle-planned): a **Chronicle** tab that tells the approved events day by day.
26. **Done.** [Scenes in turns](docs/design/scenes-and-time.md#scenes-in-turns), a mode chosen when a scene opens: the narrator and each NPC with a card play separate turns, driven by a turn panel. First phase: manual turns. Next: automatic turns, with a trigger that calls the narrator back.
27. **Implemented, to be checked in play.** [What characters know of each other](docs/design/world-and-characters.md#what-characters-know-of-each-other): the public section of the cards, known to whoever lives where the character is known.
28. **Implemented, to try in the browser.** [World window](docs/design/world-and-characters.md#world-window): building and editing a world from the page, as forms, with a guided creation that resumes from the first step not completed, and the player character's reputation place by place. Next: the model drafts each step, approved like the other proposals.
29. **Implemented, to be checked in play.** Language-independent worlds, so that a world can be written and played in any language:
    1. **29a, done.** [English folder and file names](docs/design/interface.md#project-layout-and-data-folders): `worlds/`, `locations/`, `characters/`, `players/`, `campaigns/`, `card.md` for every card; the worlds in the old `mondi/` move at startup, and old archives are converted on import.
    2. **29b, done.** [Card data](docs/design/world-and-characters.md#card-data): the structured data of the cards (`home`, `reputation`, `relations`, `weakness`, `speech`) in a YAML front matter with English keys, places and people named by id instead of relative links; the body headings recognized in every language; the narrator receives the front matter as text with labels in the game's language.
    3. **29c, done.** [Card templates per language](docs/design/interface.md#cards-templates-and-portraits), in `config/templates/{en,it}/` with English file names; the setting of a new world takes its sections from the template in the interface language, an existing world keeps its own.
    4. **29d, done.** [Prompts per language](docs/design/saves-and-options.md#language): every prompt in `config/prompts/{en,it}/`, out of the Python code, with English JSON keys and values for the models; the draft of a new NPC asks for the fields of the **World** window instead of the older Italian card format.
30. Campaign NPCs, after 29 (see **Campaign characters** in the backlog):
    1. **30a**: the cards made with **Create NPC** go to `campaigns/<id>/characters/<id>/card.md`, next to the NPC's memories, so saves, export and deletion of the campaign carry them and a new campaign does not see them. A card is looked up in the world, then in the campaign; ids are unique across both, and when both have one (an old save loaded after a promotion, an import) the world wins. A campaign card's relations write the other side only on other cards of the same campaign, never on world cards.
    2. **30b**: the **Characters** tab lists them with an asterisk and a "Campaign NPC" line in the open card, and edits them with the forms of the **World** window; the **Portraits** window shows them in their own group.
    3. **30c**: **Promote to fixed NPC** in a campaign NPC's card, with a confirmation: the card and its portraits move to the world, the memories and notes stay in the campaign, relations with other NPCs of the campaign stay as names without a card. No way back.
    4. **30d**: the draft of a new NPC knows every section of the world's NPC cards, the template's and the extra ones, with a short sample of each, plus an example card with neutral names in `config/templates/{en,it}/`; the draft in **End scene** shows a field for each extra section.

## Backlog

### Decided, to implement

- **First person as the only memory voice** (decided on 2026-12-01; first-person memories are already exported with step 22), in this order:
  1. removal of `memory_voice` from settings, **Options** and code, of the `third` branches and of the memory prompts no longer used;
  2. first person for off-screen actions, memories added by hand and the Who they are now and What they think of… labels;
  3. conversion of existing archives, approved by the player, with **Improve memories** or a dedicated step;
  4. design documents, README and tests.
- **Campaign characters** (decided on 2026-12-01). The NPCs in `worlds/<world>/characters/` are the world's original characters, always available to every campaign. The NPCs created during a campaign, today with **Create NPC** in **End scene** and later with the **Identity proposal**, belong only to that campaign: their cards live in a dedicated section of the campaign folder and are not visible to the other campaigns. The same will apply to the locations, once their creation during play is introduced. Decided on 2026-12-02, to implement as phase 30. Dave moves the NPCs already created during play by hand.
- Simplify the world analysis (`config/prompts/{en,it}/world_update.md`) as done for memories: it still asks for an exact quote and for events, characters and locations in one reply.
- Review the narrator, compaction summary (`scene_summary.md`) and name linking (`alias_links.md`) prompts for a 12b model: fewer constraints at once, concrete examples with neutral names, no names from a campaign.

### Technical

- Data collection misses the world entries and profile relationships added by hand.
- Split the frontend into native ES modules without a build step, with a single runner for the operations in progress.
- Add ruff and a `./rpg lint` command.
- Add tests for `backend/app/llm/settings_api.py`, `backend/app/campaign/portraits.py` and the parsing of Ollama streaming.
- Make the **Pending proposals** box collapsible on mobile.
- Long campaigns, to check again: profile, reorganization and unification see at most 40 memories; archives and automatic saves grow without limit; the scene list, **Pass time** and the portrait lists get slower or exceed the context as the campaign grows.

### To evaluate

- **Out-of-game marker in every language**: the transcript marks out-of-game exchanges with `[Fuori gioco]` (`OUT_OF_GAME_TAG` in `backend/app/scenes/context.py`), which the narrator and the NPC turns read in English games too. A marker per language, or a neutral one, needs the scenes already saved with the Italian one to keep working. Left open by phase 29.
- Play as the narrator.
- New NPCs: recover memories from closed scenes where the character already appeared, and propose an NPC when the narrator introduces a new name during a turn.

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
- To implement: **maps** in the **World** panel. The images in `worlds/<world>/maps/` can be viewed from the page; a location's map is shown when the scene takes place there.
- To evaluate: when the lore exceeds its share of the context, split it into sections and send the narrator only those relevant to the scene, with the same criterion as memories. Today the lore enters in full.
- To implement: the checks that do not need a model move to `backend/tests/` with pytest and a fake provider, so they stay in the repository.

### Session consolidation and memories

Design: [memories.md](docs/design/memories.md).

- To verify in play: whether a meeting in a place unusual for the NPC reliably becomes a memory that also says how it went, for example «Aveline ha incontrato Lasher nel Bosco Antico e ha rifiutato la sua scorta».
- To do if the variant is confirmed: move off-screen actions and memories added by hand to the first person; propose the conversion of third-person archives, approved like the other proposals; show the NPC's memories on its card as personal experience.
- **Linking people mentioned in a memory**:
  - Planned. A memory can link each mention to a person in the campaign, using the person's identifier. The app generates a Markdown link to the character card, when available, using the name or description in the memory as its label. For example, Eleonora's «Nessel» and «the master merchant» can both open Borwick's `card.md`. The text keeps Eleonora's wording and point of view.
  - Link unambiguous approved aliases automatically. In the review and editing views for pending and approved memories, show **Person referred to** for each mention. Suggest Borwick when «Nessel» is a unique surname match. The player can confirm the suggestion, choose another person or leave the mention unresolved, with the source quote visible.
  - Use confirmed links to prioritize memories about a person who returns to the scene. A confirmation applies to the specific mention. The player can also choose to add its wording as a campaign alias. An old memory can be linked when opened.
  - Start with automatic alias matches, surname suggestions and the review control. Then evaluate whether the Memory model should propose links for descriptions such as «the master merchant» from the scene context.

### Campaign world state, aliases and characters

Design: [world-and-characters.md](docs/design/world-and-characters.md).

- To implement: a public event proposes a memory to each NPC with a card who would hear of it, with source «voce» ("rumor") or «sentito da…» ("heard from…"), to be approved like the other memories.
- To implement: the Memory model also updates the bond of a relationship, such as «amica», together with its text in **Propose profile** and in the **Profile** step of **End scene**. Today the campaign relationship changes only the text: the graph keeps the bond of the card, even when the relationship has changed, and a relationship born in play has none.
- To evaluate: **Identity proposal**, modeled on the Nemesis system. During the world update, for a character without a card the player has interacted with at length, the model proposes a card modeled on the existing ones: introduction, appearance, personality, weakness, way of speaking and relationships.
  - The signal for proposing it: the lines addressed to the character, its presence in several events or in several scenes.
  - The facts already established in play are constraints, proven by quotes from the transcript; the model invents only the rest.
  - Once approved, the card goes into the campaign's own characters (see [Decided, to implement](#decided-to-implement)): the NPC can be chosen for scenes, has memories and a profile and acts off screen. The memories of the scene in which it was born are extracted with **Update**.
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

- **Export world** could move to the **World** window, and the maps of step 15 could be shown there.

## Documentation

- The project's original code is released under the [MIT License](LICENSE), with copyright attributed to Dave.
- The documentation is in English: `README.md` for setup and use, `PLAN.md` for status and open work, `docs/design/` for how each feature works.
- `docs/it/` is reserved for the game instructions in Italian, to be written.

### End-to-end test

Prepare a scene with two NPCs who know the player by different names, a piece of private information, a testimony, a declared immediate outcome and an attempt. Force compaction and resume the scene with each NPC. Verify the outcomes, the continuity of the scene and what each one knows. Approve and undo an update to verify that the state is rebuilt.
