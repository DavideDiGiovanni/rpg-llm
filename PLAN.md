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

What is built is described in [Next phases](#next-phases) and in `docs/design/`. Here is only what still has to be tried by Dave or the testers, in the app: when a check passes, delete its line; when it fails, move it to the [Backlog](#backlog) with what was seen. Version 0.9 becomes 1.0 when everything below is closed or moved out and a long campaign has been played to its end without manual edits to the data.

### Scenes and turns

- [ ] Every scene in turns after the removal of the **Narrator** mode (31b): each character, the player's included, is a separate profile and the narrator is the game master who narrates everyone in the third person and decides every outcome ([Game rules](docs/design/game-rules.md)); characters address a newcomer only with a reason; the card's bond sits beside the campaign relationship in **Who is here**; the player character can open a scene absent and use **Enter the scene**; **Start with direction** on a turn of the narrator or of a character.
- [ ] The narrator's limits ([Game rules](docs/design/game-rules.md)): it stays around the scene's location, never plays an absent NPC with a card and adds supporting characters only when needed.
- [ ] Mortal danger and monsters ([Scenes and time](docs/design/scenes-and-time.md#scenes-in-turns)): how the characters react.
- [ ] Characters who leave on their own with `[ESCO]` (the campaign's option **Characters may leave the scene on their own** included) and **End scene** offered when everyone has left.
- [ ] **Reply length** (brief, balanced, descriptive) in **Options → Models**, in both the narrator's and the characters' turns.
- [ ] Playing the narrator (31e): the **Narrator** choice, the empty scene with the material for the opening, written turns with **Edit** and **Delete**, **Take the turn**, **Enters in their own words**, the × that clears **Your character**.
- [ ] **Interpret** (31f) on a turn of an NPC and of the narrator, the "interpreted" label, **Out of game** in the turn panel with nobody played, **Introduce** on the narrator's turn, and **Hand over control** (31i).
- [ ] **Your character** (31c, 31d): a new campaign without a character, the choice kept in the campaign and locked while a scene is open, **Play nobody** and **Start** on every seat, the choice in **Next scene**, the character played with memories, profile and off-screen actions.
- [ ] **Out of game** and **Regenerate with direction** (19); the lasting direction of a campaign (21: also whether the narrator should propose a direction after an out-of-game correction); one open scene per campaign and **Pass time** between scenes (24); **No time skip** in the Time step of **End scene**.
- [ ] Scenes with several NPCs (17), new NPCs in **End scene** (18) and the NPCs who enter and leave without repeating themselves.
- [ ] Elowen no longer asks again what she already asked (pending goals): [Known bugs](#known-bugs).

### Memories and characters

- [ ] On a new scene, with the configured model: continuity of the story over a long campaign, quality of the updates, memory intensity and fading, quotes that leave the subject implied, name linking in **End scene**, and whether a meeting in an unusual place becomes a memory that says how it went.
- [ ] Priorities (`your_priorities`) and the voice (`speech` as `your_voice`) of the cards, seen in a real scene: whether facts are weighed better for each character.
- [ ] The unification of repeated memories merges the three or four memories a scene can leave of one episode.
- [ ] The memory the turn receives (the choice by relevance) and the **Memories** tab of the Campaign window (31h2): reading without a scene, **Add memory** with and without scene, **Delete** on a memory, on a merge and on a profile section, the count of pending proposals.
- [ ] Relationship bonds: the bond proposed with the relationship («amica → fidanzata»), the change and the cited memories in the review, the bond in force in graph, turns and `memories.md`.
- [ ] How a character is now: the campaign card's **Now** fields at the end of each scene, the history and **Undo** in the Campaign window, the **Who you are** block, tensions and slow changes proposed above thresholds, **Propose again** (one button in the review and in the profile), no profile rewrite after **Meanwhile**, and whether characters who act only off screen keep a stale **Now**.
- [ ] The inner life of the NPCs (ambition, goals, fears, commitments) in the **World** window, in the draft of **New NPCs** and in the turns.
- [ ] **Save and continue**: the progress line, the **Next scene** warning (**Try again** after Ollama goes off is covered by `test_deferred.py`), the turn's duration with the 12b while the queue works.
- [ ] The memory log: no pending proposals reappearing in the right column.

### World

- [ ] What characters know of each other (27): the public section of the cards, known to whoever lives where the character is known.
- [ ] What characters know of the events ([World and characters](docs/design/world-and-characters.md#what-characters-know-of-the-events)): witnesses, places, the four reaches, news spreading, secrets told in scenes and off screen, what is seen from afar, rumors in the openings, news in **Now** with its source, who knows each event in the Campaign window.
- [ ] The world that lives off screen ([Scenes and time](docs/design/scenes-and-time.md#off-screen-npc-actions)): who may act, the time scale, the **For** and **With** lines and the settled questions in **Meanwhile**.
- [ ] The **World** window (28), the first location included ([Known bugs](#known-bugs)); the language-independent worlds (29); the campaign copy of the world and of the cards (30a, 31g); the **Campaign** window (31h1) and its **Campaign** tab (31h3): name and direction, facts in force, events by date, the scene's **World** panel refreshed on closing.

### Interface and installation

- [ ] **Options** and the import on another PC; the help tooltips of **Options** and of the technical buttons, and **Show help tooltips** in **General**.
- [ ] The version «RPG LLM 0.9» at the bottom of the scenes column, flush to the bottom while the list scrolls (also on a narrow screen).
- [ ] A full start with `rpg.cmd` on Windows.
- [ ] The messages with Ollama off or a model not installed (**End scene** included).
- [ ] Screenshots for the README: main menu, a scene in turns, the Campaign window, the Memories window, **Options → Models** (in `docs/images/`).

### Models

- [ ] The worst case, `gemma4:12b` and then e4b, on a new scene: quality, latency of the turns (about 10 s with the 12b on two turns, rules of about 1,900 tokens) and the duration of **End scene**.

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
23. **Done.** First-person memories, chosen on 2026-12-01 as the only memory voice (see the backlog). See [Writing memories](docs/design/memories.md#writing-memories).
24. **Implemented, to try in the browser.** [One open scene per campaign](docs/design/scenes-and-time.md#end-scene-and-campaign-time): **New scene** waits until the open scene is closed, and **Pass time** shows only when all of them are, moving the date between scenes.
25. [World chronicle](docs/design/world-and-characters.md#world-chronicle-planned): a **Chronicle** tab that tells the approved events day by day.
26. **Done.** [Scenes in turns](docs/design/scenes-and-time.md#scenes-in-turns), since 2026-12-04 the only way of playing: the narrator and each NPC with a card play separate turns, driven by a turn panel. First phase: manual turns. Since 2026-12-05, [automatic turns](docs/design/scenes-and-time.md#automatic-turns): **Play automatically** plays n rounds, waiting for the player on their turn.
27. **Implemented, to be checked in play.** [What characters know of each other](docs/design/world-and-characters.md#what-characters-know-of-each-other): the public section of the cards, known to whoever lives where the character is known.
28. **Implemented, to try in the browser.** [World window](docs/design/world-and-characters.md#world-window): building and editing a world from the page, as forms, with a guided creation that resumes from the first step not completed, and every character's reputation place by place. Next: the model drafts each step, approved like the other proposals.
29. **Implemented, to be checked in play.** Language-independent worlds, so that a world can be written and played in any language:
    1. **29a, done.** [English folder and file names](docs/design/interface.md#project-layout-and-data-folders): `worlds/`, `locations/`, `characters/`, `players/`, `campaigns/`, `card.md` for every card; the worlds in the old `mondi/` move at startup, and old archives are converted on import.
    2. **29b, done.** [Card data](docs/design/world-and-characters.md#card-data): the structured data of the cards (`home`, `reputation`, `relations`, `weakness`, `speech`) in a YAML front matter with English keys, places and people named by id instead of relative links; the body headings recognized in every language; the narrator receives the front matter as text with labels in the game's language.
    3. **29c, done.** [Card templates per language](docs/design/interface.md#cards-templates-and-portraits), in `config/templates/{en,it}/` with English file names; the setting of a new world takes its sections from the template in the interface language, an existing world keeps its own.
    4. **29d, done.** [Prompts per language](docs/design/saves-and-options.md#language): every prompt in `config/prompts/{en,it}/`, out of the Python code, with English JSON keys and values for the models; the draft of a new NPC asks for the fields of the **World** window instead of the older Italian card format.
30. [Campaign characters](docs/design/world-and-characters.md#campaign-copy-of-the-world) (redesigned on 2026-12-02): the world's NPCs are templates, and each campaign plays its own copies; since 31g the whole world is copied.
    1. **30a, implemented, to try in the browser**: a new campaign copies every world NPC's `card.md` to `campaigns/<id>/characters/<id>/card.md`, next to its memories; from then on every card lookup of the campaign reads only its copies, and a world NPC added later is copied when missing. Portraits stay in the world. **Create NPC** writes its card, and its portraits, in the campaign. Relations write the other side only on cards of the same campaign. Saves copy the cards without images. Existing campaigns, and imported ones, get a copy of the current world cards at startup. Since 31g a world NPC added later no longer reaches a started campaign, and portraits are copied too.
    2. **30b, absorbed into 31h1**: the **Campaign** window edits the campaign's cards with the forms of the **World** window, and marks the NPCs created in the campaign.
    3. **30c**: **Promote to world NPC** in the card of an NPC created in the campaign, with a confirmation: a copy of the card and its portraits becomes a world template, available to the campaigns created afterwards; the campaign keeps its card, memories and notes. Relations toward other NPCs created in the campaign become names without a card in the world's copy.
    4. **30d**: the draft of a new NPC knows every section of the world's NPC cards, the template's and the extra ones, with a short sample of each, plus an example card with neutral names in `config/templates/{en,it}/`; the draft in **End scene** shows a field for each extra section.
31. **Implemented, to try in the browser.** Playable characters (decided on 2026-12-04): the player is no longer a kind of character. The player chooses whom to play among every character of the campaign, those created in play included, the narrator, or nobody to watch the others play; every character has memories, a profile and off-screen actions, and cards and memories can be edited at any time.
    1. **31a, done.** **End scene** can keep the story time, so several scenes in a row share a moment.
    2. **31b, done.** The **Narrator** mode is removed: every scene is played in turns; **Pass turn** no longer carries a direction.
    3. **31c, done.** [One kind of character](docs/design/world-and-characters.md#playable-characters): the player cards of `players/` join `characters/`, with a migration at startup for the world cards (text under the appearance heading, a free id on a clash, `player:` relations become `character:`); the player seat (`@player`, `player_start`) and the player's special cases (reputation, analysis, aliases, off-screen actions) go, and the character played is a seat in `characters` whose turns are `user` messages with `author`. The campaign keeps `played`; **New scene** chooses it among the campaign's characters until 31d. **Pass turn** is a skip. Archives with `players/` are no longer imported. Campaigns played before are not converted.
    4. **31d, done.** [Your character](docs/design/interface.md) in the campaign column, among every character of the campaign or nobody, saved in the campaign at once (`PUT /api/campaigns/{id}/played`) until changed or cleared, and fixed while a scene is open; the **Next scene** step of **End scene** can change it too. **New scene** takes it from the campaign and its cast leaves it out; without a character every seat plays with **Start**. The narrator will be the seat `@narrator`, refused until 31e.
    5. **31e, done.** [Playing the narrator](docs/design/scenes-and-time.md#playing-the-narrator): **Narrator** in **Your character** and in the **Next scene** step; the player writes the narrator's turns, saved as generated ones (a hidden request and a reply marked `written`, with **Edit** and **Delete** but no **Regenerate**), the opening included, with the location's opening and the off-screen actions shown in the empty scene; the narrator's model never replies (**Out of game**, **Introduce** and **Narrate the exit** are not offered). **Enters in their own words**, in every scene, has a newcomer tell their own entrance. **Introduce after my action** is removed from every scene, and a × in the **Your character** button replaces **Play nobody**.
    6. **31f, done.** [Interpret](docs/design/scenes-and-time.md#written-turns-and-interpret), in the turn panel next to **Start with direction**: the player writes the current turn of the narrator or of an NPC in a field of the panel, with the focus; the other commands stay available and an empty field sends nothing. Every written turn, the character played's included, is saved as a generated one (a hidden request and a reply with `author` and `written`), so it reaches the models as any other turn and the lines of the character played can be quoted by memories; it is marked "interpreted" only in the chat when its seat is not the one played. `/turns/write` takes the seat written. The player's message no longer waits for a reply, and **Save and regenerate** goes. **Out of game** reaches the turn panel when nobody is played; **Introduce** on the narrator's turn plays it with the entrance.
    7. **31g, done.** [Campaign copy of the world](docs/design/world-and-characters.md#campaign-copy-of-the-world): a new campaign copies the world's setting, locations and characters, with their order and images, and from then on reads only its copy; changes to the world reach only the campaigns created afterwards, with no more copies of the NPCs added later. Location galleries, the setting shown from the header and the order of characters and locations belong to the campaign. Saves copy the setting and the locations without images. Campaigns, imports and saves without a copy receive one of the current world once.
    8. **31h, implemented, to try in the browser**: everything editable, in three steps. Detailed decisions in Dave's notes.
        1. **31h1, done.** [Campaign window](docs/design/world-and-characters.md#world-window): the column's **World** button becomes **Campaign** and opens the window on the campaign's copy (setting, locations, characters, knowledge, relationships), with the characters **From the world** and **Created in the campaign** apart; a × clears the campaign, and the button is **World** again and edits the template. **Edit card** in the character panel and in the choice windows, the "created in the campaign" mark, **New location** back in **Choose location**, the former name kept as an alias when a campaign's character is renamed.
        2. **31h2, done.** [Memories tab](docs/design/memories.md#memories-tab-of-the-campaign-window) of the Campaign window, for the memories and profile of every character, the one played included, with or without a scene: edit, pin, archive, delete, add without a quote, delete a profile section with all its versions. The memory archive is read by campaign and character (`memories/edits.py` holds the changes shared with the scene's routes); `MemoryEntry.session` may be empty.
        3. **31h3, done.** [Campaign tab](docs/design/world-and-characters.md#campaign-world-state) of the Campaign window, where it opens: the campaign's name and direction, out of **Options**, and the world state without a scene (`/api/campaigns/{campaign}/world`): facts in force edited as new manual versions, added and deleted with all their versions; approved events by date, added by hand (`origin: manual`) with a free date and who knows them, edited in text and date, deleted. The archive keeps the events in date order; the world state is read by campaign, with the transcript check only for the scene.
    9. **31i, done.** [Hand over control](docs/design/scenes-and-time.md#playing-the-narrator), the reverse of **Interpret**: since 2026-12-05 the model plays a single turn of the seat played, the narrator or a character, and the player keeps the seat.

## Consolidation

Decided on 2026-12-02: consolidate what has just been introduced before adding large features, leaving to the code what can be deterministic and to the model what needs interpretation. In order of priority:

1. **What an NPC knows in scenes in turns.** An NPC receives its own memories and only what it lives from its entrance to its exit; what it knows and thinks of the other characters reaches the NPC, not the narrator. Done for the transcript, the opening, the out-of-game exchanges and the player character's reputation. Implemented on 2026-12-02, to check in play: [the narrator's view of the NPCs](docs/design/world-and-characters.md#the-narrators-view-of-the-npcs), a short portrait built by the code (presentation, appearance, the new **Strengths** and the **Weaknesses**, what is said where the scene is) instead of the card, profile and memories; the section «Cosa sanno l'uno dell'altro» moves to each NPC's own turn, where the NPC's turn gathers, for each person present, the relationship (campaign, then card, else the rumor) and the shared memories in a [Who is here](docs/design/world-and-characters.md#what-characters-know-of-each-other) section, taken out of the general memories. Still open:
    - an NPC who entered after some of the summarized messages receives the whole shared summary, including what happened before its entrance;
    - an NPC who left and came back loses the transcript of its earlier presence, and keeps only its approved memories;
    - the world lore and the location card reach every NPC in full.
2. **Automatic benchmarks for the Memory model.** Done on 2026-12-16 for the memories: `./rpg bench [--task recall|unify] [--model TAG] [--runs N] [--case TEXT] [--show] [--no-judge]` runs three tasks on the Pietralta fixture (`backend/bench/`): the recollection of nine character-and-scene cases (`recall_cases.json`), the unification of repeated memories in four cases (`unify_cases.json`) and, since the same day, the profile update in five cases (`profile_cases.json`): the character's card and memories are rewound to just before a scene's update, the real approved memories of the fixture are replayed, and the judge grades whether the new «Now» and the relationship proposals are grounded, concise and consistent (whether they are current only compares models). The code only counts the memories and finds duplicates; a ChatGPT judge reads what the character lived and grades faithful, voice, distinct and proportion from 1 to 5 (a run passes with 4 or more; completeness is only compared between models, because the judge always finds a detail to add). No regex on the content, so models are not pushed towards one wording. Details in `.local/bench/results/`. Baseline: ChatGPT 16 of 18 runs, mean grades faithful 4.7, complete 3.1, voice 4.8, distinct 5.0, proportion 4.9; `gemma4:12b` 8 of 18, faithful 3.4, complete 2.1, voice 3.9, distinct 3.8, proportion 3.9 (5–6 memories where GPT writes 1–3, duplicates, details not in the scene). Findings on 2026-12-16 with ChatGPT: the judge grades unification 5 on every criterion, but a pass paired each memory with at most one other, so three versions of one fact left two memories (fixed the same day: the pass repeats up to 3 times while it changes something, and three versions now leave one); fragments of one episode are still never joined; and in dense deals (Morwen and Vargan) the recollection conflates who offers what to whom in about 1 run of 2, while an invented place name appeared in 1 run of 5. Profile task, first runs with ChatGPT (calibration cut short by the usage limit): grounded 4–5 for Elowen once the judge also saw the scene's last messages, which the model gets; Tobren and Morwen not rerun after that change (before it, 2: the relationship proposals add motives and advice that the memories do not show, and goals that should be pending questions). Still to do, when the practices with the large models are settled: rerun the profile task, then the small models (e4b, 12b). The old `.local/memtest/` is obsolete.
3. **Long campaigns with many NPCs**: done on 2026-12-16 with no model: `./rpg longcampaign [--scenes N] [--npcs N] [--checkpoints 25,50,100] [--keep]` (`backend/bench/long_campaign.py`) writes into a temporary project a campaign of invented scenes (36 messages each, 4 NPCs), approved memories (3 per character and scene), profile versions and 3 portraits per NPC, ends every scene with the real **End scene** route and measures the other routes. With 200 scenes, 40 NPCs and 600 memories for the character played (the largest archive): scene list 65 ms, **Pass time** 76 ms, library 10 ms, portrait galleries of 40 NPCs 12 ms, **End scene** 60 ms (the autosaves included), scene context flat at about 4,700 tokens of 32,768, memories of a turn capped at the budget (1,024 tokens) but their choice takes 240 ms (it grows linearly), an autosave 0.5 MB (two kept, manual ones are not pruned), a manual save 40 ms; the campaign folder and the export are dominated by the images (about 95 MB for 120 noisy test portraits). Nothing grows without bound except the lists read whole (scenes, archives), by about 0.3 ms per scene and 0.12 ms per memory. Not covered: the world state (facts and events), the compaction of a scene, the transcripts of real length, and the time of the model's tasks, which a model measures (see the benchmark).
4. **Tokens and latency of each turn** (since 2026-12-16 every ChatGPT call, the benchmark and its judge included, is also counted in `.local/logs/chatgpt-usage.jsonl`: time, model, effort, whether structured, outcome and the tokens the API reports, cached and reasoning ones too, to know what the app spends of the account). Measured on 2026-12-16 with `gpt-6.2-sol` on a scene of two NPCs in a new campaign: a model turn costs about 3.4k input and 85 output tokens (three calls per round with the narrator), and **End scene** with every analysis about 35k input and 3k output (memories 12k, profiles 8k, world 5k, **Meanwhile** 5k, closing and opening 4k); so a scene of 10 rounds took 40 calls and 137k input tokens. In a long campaign the prompts of memories and profiles are larger, so count more. Latency with `gemma4:12b` (game and memory) on an RTX 3080, measured the same day on a scene of three NPCs in a new campaign: 23 turns in 537 s, 23 s a turn on average (up to 34 s) with prompts of 8k tokens on average, not the 10 s of the earlier two-NPC test with 2.2k-token prompts; **Save and continue** itself 11 s (the next opening); the 11 turns of the next scene played while the queue analyzed the first took 43 s on average (up to 71 s) with shorter prompts (4.6k), about twice as long, and the queue finished before the player's fourth round ended. With `gemma4:e4b` for both profiles the same scene took 5.1 s a turn (up to 10 s, 6.4k-token prompts), **Save and continue** 3 s, and the turns played while the queue worked 8.0 s (up to 15 s): about 4.5 times faster than the 12b, and the queue finished in time again. Quality was not compared.: record them and show them, also to measure the effect of the **Verbosity option**. Recorded since 2026-12-05 in `.local/logs/turns.jsonl` (estimated tokens of rules, memories, turn request and transcript, the provider's prompt tokens, reply tokens and seconds); since 2026-12-06 each turn also writes its whole prompt and reply to `.local/logs/prompts/<scene>/`, one Markdown file per turn named in the record's `prompt`; the **Memories** tab of the Campaign window shows what of each character enters its next turn. Still to show: tokens and latency in the page.
5. **Dependencies between the modules**: checked again on 2026-12-16: no cycle between modules, not even counting the imports inside functions; `core` imports only `i18n` and `paths`; the only upward link was `llm` importing `training` (the memory log), removed the same day by moving the writing of the JSONL files to `core/training_data.py`: `training/` now holds only the export command.
6. Then the **Dynamic reputations** of the backlog.

## After 1.0

Not needed to declare 1.0 (see [Status](#status)); to do afterwards, in this order, each measured with `./rpg bench` and its ChatGPT judge. A full run with two runs per case takes roughly a fifth of a five-hour ChatGPT window: check it with `./rpg usage` after the first one, and run it when the window is free.

Left out of 1.0 by decision of 2026-12-16, and still to evaluate later: maps (15), the world chronicle (25), **Promote to world NPC** (30c), the moral system, the Story mode, the fine-tuning of the Memory model with automatic approval, graphic themes, the data collection of the world entries and relationships written by hand, and showing tokens and latency in the page.

1. Baseline of the profile task: rerun `./rpg bench --task profile --runs 2` (Tobren and Morwen were not rerun after the judge began to see the end of the scene).
2. Dense deals: in the memory of Morwen and Vargan the model mixes up who offers what to whom, in about one run of two. Try a prompt change (length, a rule on roles) and measure it.
3. Profile proposals that add motives and advice the memories do not show (Vargan, Tobren): correct the prompt and measure again.
4. Small models: `gemma4:e4b` and `gemma4:12b` on the three tasks, to choose the default Memory model. Latency is known (e4b is about 4.5 times faster than the 12b on a turn, see [Consolidation](#consolidation) n. 4); fidelity is not.
5. Fragments of one episode: decide whether to join them when the memories are written, since the unification does not.
6. The prompts of the narrator, the compaction summary and name linking for a 12b ([Backlog](#decided-to-implement)), and the turn prompt, which reaches about 8,000 tokens halfway through a scene with three NPCs on the 12b (1,900 of fixed rules): fewer constraints at once, neutral examples, a shorter turn prompt. NPCs that open several turns with the same phrase also belong here.

## Backlog

### Known bugs

- The first location created in the **World** window seemed accepted but did not appear in the list; creating it again failed because the location already existed. Reported on 2026-12-05 with `gemma4:26b`. Not reproduced through the editor routes on 2026-12-05 and again on 2026-12-16 (`test_a_world_is_built_step_by_step` now checks the first location in the answer and in a new read, and the second attempt answering 409): the server saves and lists it, so the fault would be in the page (a failed redraw in `frontend/js/world-editor.js` after the answer, which shows the generic error and leaves the list stale). Not tried in the browser; the steps that led to it are needed.
- NPCs repeat themselves and sound like robots. Reported on 2026-12-03, to be solved: the second time Elowen was met, they asked Lasher again, almost in the same words, whether someone at the inn was putting up with an illness to save the bread money, although they had already asked and Lasher had promised to spread the word. Likely causes, to verify on the prompt of that turn: the card's short-term goal about who cannot pay for medicines stays unchanged after being acted on, and nothing tells the NPC that this request was already made. Related to **NPC goals and commitments** under [Scenes and campaign time](#scenes-and-campaign-time). Cause confirmed on 2026-12-16 on Elowen's card history (campaign 9f6a53…): her goal about who cannot pay stayed word for word through four updates, after she had asked the Viandante for names and he had promised them. Fixed in the prompts the same day, to verify in play: a goal that depends on someone else becomes a wait («Aspetto i nomi che il Viandante mi ha promesso») and is removed when it ends, and the turn prompt says not to ask again what was already asked. In the Pietralta campaign of 2026-12-14 (249 NPC turns) no turns repeated each other, with the newer prompts.

### Decided, to implement

- **First person as the only memory voice** (decided on 2026-12-01; first-person memories are already exported with step 22), in this order:
  1. **done on 2026-12-05**: `memory_voice` removed from settings, **Options** and code, with the third-person analysis and its prompts;
  2. first person for off-screen actions, memories added by hand and the Who they are now and What they think of… labels;
  3. conversion of existing archives, approved by the player, with **Improve memories** or a dedicated step;
  4. design documents, README and tests.
- **Dynamic reputations**: the first part is done (2026-12-06): what is said in a place is its public events, which spread to whoever lives there and enter the turns as news or as what a character has heard of the people present ([World and characters](docs/design/world-and-characters.md#what-characters-know-of-the-events)). Still to design: the reputation of the cards changing with the events, and rumors that change as they spread.
- Review the narrator, compaction summary (`scene_summary.md`) and name linking (`alias_links.md`) prompts for a 12b model: fewer constraints at once, concrete examples with neutral names, no names from a campaign.

### Technical

- Data collection misses the world entries and profile relationships added by hand.
- Split the frontend into native ES modules without a build step, with a single runner for the operations in progress.
- Long campaigns, to check again: profile, reorganization and unification see at most 40 memories; archives and automatic saves grow without limit; the scene list, **Pass time** and the portrait lists get slower or exceed the context as the campaign grows (measured on 2026-12-16 up to 200 scenes: see [Consolidation](#consolidation) n. 3, no limit exceeded).

### To evaluate

- **Moral system**, to develop: how the actions of the characters are judged and what follows from it. Its relation with reputations and relationships is to be designed.
- Play as the narrator.
- New NPCs: recover memories from closed scenes where the character already appeared, and propose an NPC when the narrator introduces a new name during a turn.

- The unification of repetitions leaves some duplicates of the same batch: with `gemma4:12b`, a last batch can repeat two memories proposed earlier in the same analysis.
- A **Story** mode next to the current free play. Before the first scene the player gives an outline, picks archetypes from the world's documents, or leaves the narrator free. The narrator writes a plot outline hidden from the player and follows it, bringing in characters and locations where the story needs them.
- Fine-tune the small Memory model once the collection of step 22 holds a few hundred reviewed examples with stable prompts: LoRA on the reviewed memories and world updates and on the preferred and rejected pairs, in a single adapter for both tasks, compared with the memory and world regression check before and after.
- After the fine-tuning of the Memory model, decided on 2026-12-12: an option to approve the memories automatically, for a model trained well enough to do it. In the queue of **Save and continue** the memories would be approved right after the analysis, so the profile reads them in the same pass instead of one scene behind. **Meanwhile** reads the raw end of the scene and does not depend on approvals, so it needs no change.
- Fine-tune the Game profile by distillation: a larger teacher model plays the narrator, and a small model learns its rules and style. The data come from the teacher's turns in the testers' games, with the full prompt, and from the preferences the game already produces: the version kept after **Regenerate** against the discarded ones, the narrator messages edited by hand, and the turns followed by an **Out of game** question. A first goal is brevity: the local Gemma models stay very wordy even when asked to be short. Try the **Verbosity option** first, and measure the reply length before and after. The fine-tuning of the Memory model comes first as a pilot. To check: the video memory needed for LoRA on long contexts, the license of the teacher model, and how to measure a narrator's quality.
- **Local models**, discussed on 2026-12-18, theory only so far:
  - **A small Memory model in the background.** A well-trained model of about 4B processes the memories while the player plays with the 12b. On an RTX 3080 (10 GB) the 12b and a 4B do not both fit on the GPU, and swapping models at every call costs seconds. To measure: the 4B on the CPU (does the queue end within the next scene?), both on the GPU with a quantized context cache (q8), or llama-server with part of the 4B on the CPU, through a generic OpenAI-compatible provider in `llm/provider.py` (it would also cover Unsloth, vLLM and LM Studio). Unsloth is for training (QLoRA of a 4B fits in 10 GB, export to GGUF); its server runs on llama-server, like Ollama, so it brings no gain in inference. Instead of waiting for hundreds of reviewed examples, distill from a teacher: the recollection task first, measured with `./rpg bench` before and after.
  - **Uncensored models.** Both profiles must handle erotic and violent scenes (murders, gore), and the Memory model must not soften them, or memories lose fidelity. The abliterated models (heretic) stop refusing but still write vague prose, because the base never learned it; that takes a roleplay fine-tune. The constraint is Italian: most roleplay fine-tunes are trained in English. Qwen 3.5 is excluded (tried by Dave: a made-up mix of Italian, Spanish and English). Leaderboards (UGI, EQ-Bench) are unreliable and only in English.
  - **Candidates for narration:** roleplay fine-tunes of Gemma 4, such as TheDrummer's Orion-26B-A4B (MoE with 4B active, part of the experts on the CPU; Artemis 31B, dense, is too large); from Mistral, Ministral 3 14B and the fine-tunes of Mistral Nemo 12B (Rocinante X: little censorship, but an old base that loses coherence in long scenes); Mistral Small 24B writes well but is slow in 10 GB. Models made for Italian (Minerva, Velvet, EuroLLM) speak well but narrate and follow instructions poorly.
  - **Candidates for the Memory model**, to train: `gemma4:e4b` or e2b (in NuMind's structured extraction test e4b beats Qwen3.5-4B) against Ministral 3 3B or 8B.
  - **The teacher.** ChatGPT refuses or softens the explicit scenes, and so does the benchmark's judge, so a model distilled from it would learn everything but those scenes. Options: a large uncensored teacher through an API, a large local model working in the background, or the explicit scenes reviewed by hand (the collection of step 22).
  - **First test:** one scene in Italian with a violent passage and an erotic one, the same for three or four candidates, to compare the prose under the same conditions.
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
- To do if the variant is confirmed: move memories added by hand to the first person (off-screen actions done on 2026-12-06: the model proposes the actor's first-person memory and its intensity); propose the conversion of third-person archives, approved like the other proposals; show the NPC's memories on its card as personal experience.
- To design with the improved memory management, raised on 2026-12-04: **parallel scenes**. **End scene** may leave the story time unchanged, so several scenes can be played at the same moment. The first time advance after them, with its **Meanwhile** step and the updates, must take every one of those scenes into account, not only the last one played.
- To discuss, raised on 2026-12-05: **too many memories**. A short test piled up a great many, and fading by story time does not help when a lot happens in a few days. Proposal to refine: a cap per character by intensity, for example up to 10 light and 15 strong, indelible ones excluded; a new strong memory takes the place of the oldest light one, a new light one replaces the oldest light one, until the strong ones fade.
- **Linking people mentioned in a memory**:
  - Planned. A memory can link each mention to a person in the campaign, using the person's identifier. The app generates a Markdown link to the character card, when available, using the name or description in the memory as its label. For example, Eleonora's «Nessel» and «the master merchant» can both open Borwick's `card.md`. The text keeps Eleonora's wording and point of view.
  - Link unambiguous approved aliases automatically. In the review and editing views for pending and approved memories, show **Person referred to** for each mention. Suggest Borwick when «Nessel» is a unique surname match. The player can confirm the suggestion, choose another person or leave the mention unresolved, with the source quote visible.
  - Use confirmed links to prioritize memories about a person who returns to the scene. A confirmation applies to the specific mention. The player can also choose to add its wording as a campaign alias. An old memory can be linked when opened.
  - Start with automatic alias matches, surname suggestions and the review control. Then evaluate whether the Memory model should propose links for descriptions such as «the master merchant» from the scene context.

### Campaign world state, aliases and characters

Design: [world-and-characters.md](docs/design/world-and-characters.md).

- To implement: the **Profile** step of **End scene** says when memories are still waiting for approval, because the profile and the relationships change only with new approved memories; today **Propose profile** then proposes nothing, without saying why. Offer the way back to the review, as the **New NPCs** step does.
- To evaluate: **Identity proposal**, modeled on the Nemesis system. During the world update, for a character without a card the player has interacted with at length, the model proposes a card modeled on the existing ones: introduction, appearance, personality, weakness, way of speaking and relationships.
  - The signal for proposing it: the lines addressed to the character, its presence in several events or in several scenes.
  - The facts already established in play are constraints, proven by quotes from the transcript; the model invents only the rest.
  - Once approved, the card goes into the campaign's own characters (see [Decided, to implement](#decided-to-implement)): the NPC can be chosen for scenes, has memories and a profile and acts off screen. The memories of the scene in which it was born are extracted with **Update**.
  - It requires the campaign aliases, to link the names the character was referred to by before it had one. The card starts without a portrait.
- To evaluate: a numeric value for each NPC's relationship with the player's character, positive or negative, as a level of "nemesis" or alliance. It would be updated with the approved memories and would accompany the relationship in the NPC's profile.
- To evaluate: extras. People without a card are the placeholders of extras. The app counts the scenes in which one of their aliases appears, from the transcripts, without a separate file. After a number of appearances, for example when the story returns several times to the same inn, an extra joins the candidates of **New NPCs** in **End scene**, even without a strong interaction. When the card is created, its aliases move to the card, as for the world-state characters.

### Scenes and campaign time

Design: [scenes-and-time.md](docs/design/scenes-and-time.md).

- To design, raised on 2026-12-03: **NPCs know how much time has passed**. In the evening of day 2 Rowena still asked whether Tobren had come back, although he had returned on day 1. Memories enter the prompts as plain sentences without their date, and a time-bound goal on a card, such as Rowena's about Tobren being due for supper, stays until edited by hand. The cause of that turn is still to verify on its prompt. Related to **NPC goals and commitments** below and to the repeated requests under [Known bugs](#known-bugs).
- To evaluate: the context cost of many NPCs. The approved memories of the NPCs present already share one budget, while each card enters in full; the context meter could show the share of each NPC.
- To evaluate: a single memory analysis for all the NPCs present at **End scene**, in place of one pass per NPC, to verify with the local models because it may lower the quality.
- To discuss with the optimization (point 4 of [Consolidation](#consolidation)), raised on 2026-12-06: **the save between one scene and the next is very slow**, because every scene goes through memories, world, profiles and **Meanwhile** whatever happened in it. Proposal to evaluate: close the scene quickly and do each update when the next scene needs it.
  - Same moment, another place: save and open the next scene; a fact that changes the situation at once, such as a collapsing bridge, is recorded with its witnesses first.
  - An NPC who just lived something comes back: update only the memories and conditions it needs for its next turn; the wider profile can wait.
  - Time passes enough for new initiatives: run **Meanwhile** on the relevant events of the scenes just played, NPCs with a commitment, deadline or goal first.
  - Take the profile rewrite out of the mandatory end-of-scene path: keep at once what affects the next play (a wound, a promise, a secret just learned); update mood, tensions and wider changes when a scene brings them into play or enough material has piled up.
  - In the interface, **Save and continue**, which keeps the pending work and lets the player go on, next to **Update before continuing**, for when the next scene depends on what just happened.
  - Measure how much of the wait comes from switching between the Game and Memory models in Ollama; if it weighs a lot, group the Memory work into a single pass.
  - Measured on 2026-12-12 on a two-NPC scene of twelve turns (gemma4:12b and e4b on an RTX 3080, and ChatGPT): an Ollama model switch costs 4–6.6 s, about three per **End scene** with **Meanwhile**; the time goes almost all into generating the reply (4–9 s per call), the prompt costs at most 2 s. The heaviest hidden step is the profile rewrite after **Meanwhile**, for every character who acted (six in the test, two of them just updated in the Profile step): 30 of the 34 s of closing with ChatGPT. Its proposals reach only the pending proposals box of a later scene. **End scene** takes about 40–50 s without a time skip, and about 100 s with three days and **Meanwhile** on ChatGPT; estimated 2–2.5 min on Ollama.
  - Done on 2026-12-12: every JSON task starts from a 4,096-token output limit, and **Meanwhile** retries truncated replies too, instead of failing at the 1,024 tokens of the Reply limit. Tried and dropped: asking for compact JSON saves 30–40% of the generated tokens, but gemma4:12b then proposes fewer memories and facts.
  - Done on 2026-12-12: no profile rewrite after **Meanwhile**; the memories of the actions wait for the character's next profile update at the end of a scene where it is present. To check in play: whether characters who act only off screen for several time skips keep a stale **Now** that the next **Meanwhile** ignores.
  - Done on 2026-12-12: **End scene** reorganizes a character's memories again only after 15 new approved memories (a run takes 13–40 s), skips merges the player dismissed, and keeps the first 8 merges and 10 archivings of a longer reply instead of failing.
  - Done on 2026-12-12: **Save and continue** in the Review step of **End scene**: the scene's memories and world are analyzed in a persistent queue after the next opening, with the player's model calls first; the queue also updates the profile of the scene's characters from the memories approved since, one scene behind. To try in the browser: the progress line and **Try again** in the pending proposals box, the proposals of the characters absent from the next scene, a turn played while the queue runs.
  - Tried and dropped on 2026-12-12, on gemma4:12b with five runs each: a shorter `situation` in **Meanwhile** saves 16% of the tokens (about 2.5 s) but left every situation empty in one run of five; asking for the JSON on one line halves the tokens but drops the situation every time. **Meanwhile** stays as it is.
  - Done on 2026-12-12, from point 4 of the retrieval notes: the memory test of an old promise that names nobody present (`.local/bench/memory_recall_test.py`, and three cases in `test_long_campaign.py`). The turn's memories fill the budget with short lines first, rank strong memories above light ones and memories sharing the scene's words above the town's name: the promise now stays in the prompt up to 82 memories instead of leaving it from 22. No embeddings for now.
  - Done on 2026-12-12, after a review of the repository: coherence between a scene closed with **Save and continue** and the next one. The queue analyzes the characters of the next scene first, the pending memories of the scene closed last enter their turns as provisional until reviewed, and the Next scene step names who goes on.
  - Criterion: an update is worth the wait if postponing it can make the next turn play badly; if it only changes how complete a card is, it can wait.
- To evaluate, after goals and commitments in the campaign profile: a **dynamic psychology**, in which the whole inner life evolves during the campaign, each part at its own pace, so that the model does not rewrite a character's identity after the last scene:
  - commitments change fast: an appointment can be cancelled in an instant;
  - goals change often, when reached, abandoned or replaced;
  - relationships change with the events, as the bond already does;
  - fears change gradually, through repeated or marking experiences;
  - the ambition changes slowly, only after significant experiences;
  - the personality changes very slowly, as **Who they are now** of the profile already does for lasting traits.
- To implement: the player's character has an entry in the Characters section of the world state, for example «ricercato per aver colpito il re» ("wanted for striking the king"). Off-screen actions propose it as a consequence of what the NPCs do, without making the player's character act.
- Start with manual review of the updates to lore and memories. Later evaluate saving new memories automatically, with approval for changes to the canon, contradictions and removals.

### Saves and options

Design: [saves-and-options.md](docs/design/saves-and-options.md).

- **Export world** could move to the **World** window, and the maps of step 15 could be shown there.

## Documentation

- The project's original code is released under the [MIT License](LICENSE), with copyright attributed to Dave.
- The documentation is in English: `README.md` for what the project is and `docs/user-guide.md` for setup and use, `PLAN.md` for status and open work, `docs/design/` for how each feature works.
- `docs/it/` is reserved for the game instructions in Italian, to be written.

### End-to-end test

Prepare a scene with two NPCs who know the player by different names, a piece of private information, a testimony, a declared immediate outcome and an attempt. Force compaction and resume the scene with each NPC. Verify the outcomes, the continuity of the scene and what each one knows. Approve and undo an update to verify that the state is rebuilt.
