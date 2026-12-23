# RPG LLM user guide

The full guide to the app: setup, options, memories, world state, models and folders. For a short introduction see the [README](../README.md); for the plan, [PLAN.md](../PLAN.md).

## Getting started

### Windows

With Python 3.14 or later installed, double-click `rpg.cmd` in the project folder. On the first run it creates a Windows-specific Python environment in `.local/venv-windows`, installs the Python dependencies and creates `config/settings.json` if needed. Once the server is ready, it opens the browser at `http://127.0.0.1:8000`. Press **Ctrl+C** in the launcher window to stop it.

In **Options → Models**, connect your ChatGPT account or choose a model installed on a running Ollama instance.

To start in LAN mode on another port, run `.\rpg.cmd --lan --port 8010` in PowerShell and open `http://<server-LAN-IP>:8010` on the other devices.

### Linux

From the project folder, with Python 3.11 or later:

```sh
./rpg start
```

On the first run the script creates the Python environment in `.local/venv`, installs the dependencies and copies `config/settings.example.json` to `config/settings.json`. It reinstalls the dependencies whenever the `requirements` files change. The other commands:

| Command | Effect |
| --- | --- |
| `./rpg stop` | stops the server and unloads the Ollama models it used |
| `./rpg restart` | restarts the server, after a change to the Python code |
| `./rpg status` | shows the version, and the running server's bind address and port |
| `./rpg logs` | shows the last lines of `.local/logs/uvicorn.log`; `./rpg logs -f` follows them |
| `./rpg test` | runs the tests |
| `./rpg usage` | shows, by day (UTC), the ChatGPT calls and tokens the app used, read from `.local/logs/chatgpt-usage.jsonl` |
| `./rpg lint` | checks the Python code with ruff |
| `./rpg bench` | runs the Memory model benchmark, see [Tests](#tests) |
| `./rpg longcampaign` | builds a synthetic long campaign and measures it, see [Tests](#tests) |

By default the server listens on `127.0.0.1:8000`. Set `PORT` to use another port. To make the server reachable from other devices on your LAN, run `PORT=8010 ./rpg start --lan` and open `http://<server-LAN-IP>:8010` on those devices. If the server is already running, use `PORT=8010 ./rpg restart --lan`. Use `./rpg stop --lan` to stop a server listening on the LAN. Plain `./rpg stop` stops either mode, and plain `./rpg restart` starts it on localhost.

### Updates

On an interactive launch from a Git clone, `rpg.cmd`, `./rpg start` and `./rpg restart` check the current branch's remote for updates. If a fast-forward update is available, answer the English prompt with **Y** or press **Enter** to apply it. Answer **n** to start with the current version. Launching also works without Git or a network connection.

The launcher skips the update if the branch has diverged or versioned files have local changes, including edits to prompts and templates. Updates protect `worlds/` (campaigns and saves included) except the world-building instructions `worlds/AGENTS.md` and `worlds/CLAUDE.md`, `config/settings.json`, `.trash/` and `.local/`. Git also refuses to overwrite other existing local files.

### First scene

Open [RPG LLM](http://127.0.0.1:8000). The first time, create a campaign in the **Create your first campaign** box: give it a name and pick the world, for example **Unnamed world**. **Plot or direction** is optional: write the story you want to live, for example «the king has been poisoned and my character wants to find out who did it», and the narrator will steer the campaign that way. The **Campaign** tab of the **Campaign** window, opened by **Campaign** under the campaign list, renames the campaign and changes or clears its plot or direction. Later, choose the campaign from the list at the top of the column, or press **New campaign** to create another one. The app saves the selected campaign as `last_campaign` in `config/settings.json` and starts from it the next time. Under the campaign list, **Your character** picks whom you play among all the characters of the campaign, those created in play included, for example Viandante: the window shows each one with the scenes played in the campaign and their card. The campaign keeps the choice for the next scenes until you change it; the × in the button clears it, to watch the others play with **Start** on every turn. **Narrator**, at the top of the same window, lets you play the narrator: you write the opening, the outcomes and the supporting characters, and the characters play with **Start**. The scene opens empty and shows the location's opening text and what happened off screen; **Use as a draft** copies the text into the input box. Your narrator turns can be edited and deleted, not regenerated; on a character's turn **Take the turn** gives the turn back to you. **Hand over control**, next to **Send** on your turn, lets the model play that single turn of your narrator or your character. In **+ Characters**, **Enters in their own words** has a newcomer tell their own entrance, as **Leaves in their own words** does for an exit; otherwise write the entrance or exit yourself, then mark it with **Mark as already present** or **Mark as already gone**. While a scene of the campaign is open the choice is locked: change it in the **Next scene** step of **End scene**, or once the scene is over. In **New scene**, the character you play is left out of the cast. Press **Choose location**: the window lists the campaign's locations, each with an introduction and the number of scenes you played there in the campaign. Click a location without sublocations to open its description and any opening text. Use **Choose** to select a playable location such as Ponte di Valdombra, or **New location**, below the list, to create one in the campaign and choose it. To start with one or more NPCs, press **Add character**: the window lists the NPCs with a thumbnail, an introduction and whether you have already met them in the campaign. Clicking an NPC opens their full card, with the portraits and, if you have met them, their profile in the campaign; **Choose** adds them to the scene, for example Lia. Press **Start scene** with whichever NPCs you want, or with the cast empty. In both windows you can reorder entries within their group by dragging a row's ⠿ handle, or with the up and down arrows while the handle is selected; the order is saved. Click the world name in the header to read its description as the campaign has it, even before opening a scene. Below the world name, a single line shows the location, the story date, the day's weather when available, the campaign and your character. Worlds, locations and characters are created in the **World** window; a campaign plays its own copy of its world, made when it is created, which you edit in the **Campaign** window.

**New world** and **Edit world**, next to the world in the campaign form, open the **World** window. So does **World** in the column after you clear the campaign with the × in the campaign list: the column then offers a world to edit, until you choose a campaign again. Its tabs follow the steps to build a world: **Setting**, **Locations**, **Characters**, **Knowledge** and **Relationships**. The setting is written section by section: the world in brief, then Geography, Society, Religion, Economy and Current tensions in a new world (an existing world keeps its own sections), with **Add section** for any other; the text boxes grow with what you write. A new world starts from its setting; the window then opens at the first step not completed, marked ●, with ✓ on the steps done, and **Next** moves on. In **Characters**, **Strengths** and **Weaknesses** are always there, but you can leave them empty: in a scene in turns they are what the narrator knows of the NPC, with the appearance, so write there whether they carry a weapon. **Inner life** holds what drives the NPC even when nobody is watching: their ambition, one to three short-term goals, their fears and their commitments, such as a promise or a task, with whom and by when. Only the NPC knows it: they act on it in their turns, and the narrator of a scene in turns never sees it. In **Knowledge** choose where each NPC lives, or **Elsewhere** for one from outside, and what people say of it, area by area: where it lives, the city, the region or everywhere. Whoever lives in an area, or in a location inside it, knows that entry before play. In **Relationships**, which shows the main portrait of the selected NPC and the thumbnail of each person with a card, pick the person from the list, write the bond, such as «father», and what the character feels; below, write what the other NPC feels in return, or leave it empty if they do not know each other. In **Locations**, clearing **Playable** keeps the scene opening, read-only, for when the location is playable again. **Rumors** holds what people talk about there when a campaign starts, one per line, such as «Di notte si vede una luce al vecchio mulino»: whoever lives around the location knows it, the narrator hears it as talk of the place when a scene opens, and it fades as fresher news arrives. Put the hooks of your world there rather than in the setting or the opening, where they would stay in every scene; the top of a location shows its main image, managed from **Choose location**. **Portraits**, at the top of a character, opens its gallery and shows the main portrait. There are no separate player cards: any character can be played, so write the one you mean to play as a full card. Older worlds with player cards in `players/` have them moved among the characters when the app starts, with their text under **Appearance**. Each card shows what is missing. Every field is plain text: for a list, write one item per line, and leave a blank line between paragraphs. The window writes the same Markdown files you can edit by hand. A world is the template of its campaigns: each campaign plays its own copy of the setting, the locations and the characters, with their images, made when the campaign is created. A change to the world, a new location or character included, reaches only the campaigns created afterwards, and what changes in a campaign, its portraits and images included, stays in that campaign. Campaigns created before this change receive a copy of the world as it is the first time the app starts.

**Campaign**, under the campaign list, opens the **Campaign** window: the same tabs on the campaign's own copy of its world, with no guided steps, plus a **Campaign** tab, where the window opens, and a **Memories** tab. Changes there stay in the campaign and reach an open scene at its next turn. **Characters** and **Relationships** list the characters from the world first, then those created in the campaign, which the choice windows mark as "Created in the campaign". **Edit card**, under a character's portrait in the scene panel or in a card of the choice windows, opens the window on that character or location. Renaming a character in the campaign keeps the old name as one of its aliases, so earlier scenes and memories still point to them.

The location picker follows the folders inside the world's `locations/` directory. For example, `locations/Città 1/Castello/Giardino/` appears under the initially closed menus **Città 1** and **Castello** when it contains `card.md` or `opening.md`. A folder with sublocations shows its own description in the menu when available. If it contains `opening.md`, its row shows **Choose** and the number of scenes played there or “Never visited”, even while the menu is closed. Saved scenes reference permanent locations by their relative path, so moving a folder changes the reference. Below the list, **Temporary location** asks for a name and a short opening for a single scene, without adding the location to the world. The name appears in **Saved scenes**, and the introduction is stored with that scene.

The card templates in `config/templates/en/` and `config/templates/it/` show the format of each card, for writing a world by hand. A new world in the **World** window takes its setting sections from `world.md` in the interface language; to change them, edit that file.

The saved scenes of the selected campaign appear at the bottom of the column, latest in the story first, with a title such as «Lia · Ponte di Valdombra» and a subtitle such as «Viandante · Anno 1, primavera, giorno 1, mattina». Among scenes with the same date, the one played last comes first; hovering over a scene shows when you played it. Choosing another campaign closes the open scene, and the list shows only that campaign's scenes. **New scene** and **Saved scenes** collapse and expand with a click on their title; the model status always stays visible at the bottom of the column. On narrow screens the column collapses when you open a scene. On wide screens the ☰ buttons at the ends of the chat header hide and reopen the column on their side; drag a column's edge towards the chat to change its width. The browser remembers your choices.

## End scene

In the creation form, choose the **Starting season**, set to Spring by default. The campaign starts on year 1, day 1, morning of the chosen season. Each season has 30 days, and the seasons follow one another in the order spring, summer, autumn, winter. After day 30 of winter, spring of the following year begins. The times of day are dawn, morning, noon, afternoon, evening and night.

Each campaign day has a temperature in °C and weather, drawn at random according to the season. The scenes of that day get the same conditions, even after reopening the campaign or loading a save. When you press **Start scene**, the narrator prepares the opening using the date, the time of day and the weather. The narrator adapts the location's `opening.md` or the temporary scene's introduction and keeps the starting facts. Read the first message before choosing your character's action. The NPCs present from the start appear in the opening. **Pass turn**, next to **Send**, skips your character's turn and lets the others talk and act, until a moment where you can step in.

The narrator stays in the scene's location and its immediate surroundings: when your character sets off for another place, it narrates the departure and stops, so use **End scene** and open the next scene there. NPCs with a card who are not in the scene can be talked about, but appear only when you bring them in with **+ Characters**.

Up to 10 characters can take part in a scene, yours included and counting those who left: to add more, use **End scene** and open a new one. In an open scene, press **+ Characters** next to **Send** and choose an NPC: the **Entering the scene** window opens with them, and **Add character** adds others who enter together. **Introduce** has the narrator bring them all in with one entrance. **Mark as already present**, next to **Introduce**, records instead that the listed NPCs were already present from a message you click in the chat, so the narrator does not stage their entrance. **Leaves the scene**, in the side panel, offers two choices for the NPC shown in the panel: **Narrate the exit** has the narrator write a reply in which the NPC leaves, while **Mark as already gone** records the narrator message in which the NPC already left, which you click in the chat. While you choose, a bar at the top of the chat asks for the message and offers **Confirm** and **Cancel**. In both cases that message is the last one the NPC lives: their memories stop there, and **End scene** analyzes them up to that message, so the game is not interrupted. An NPC who has left can come back later with **+ Characters**; before the entrance the app analyzes their memories up to the exit. During **End scene**, the memory analysis uses the transcript from each NPC's entry point. The world update covers the whole scene.

Each scene starts from the campaign date, and a campaign has one open scene at a time: use **End scene** to close it and move on to the next one. When every scene is closed, **Pass time** lets more story time pass before the next one.

**End scene**, in the header, opens a step-by-step window:

1. **Review**: **Update memories and world** has the Memory profile analyse the turns not yet evaluated for memories and the world. **Save and continue** instead goes straight to **Time**: the memories and the world of the scene are analyzed while you read the next opening, one model call at a time and after your own turns, and their proposals appear in the pending proposals box with the progress; each character's **Now** and relationships then follow one scene behind, from the memories you have approved. A character who goes on into the next scene meanwhile plays with the memories of the scene just closed as provisional, until you review them; the **Next scene** step says who. Use **Update memories and world** when the next scene depends on what just happened. When the NPC has more than 30 approved, unpinned memories, and at least 15 new ones since the last reorganization, it also reorganizes them as **Merge and archive memories** does. Below it, all pending memory and world proposals, merges included, appear in a single list, to approve or discard one by one or with **Approve all**. **Propose again** discards the pending memory and world proposals of the scene and analyzes it again from its start, for example after changing the Memory model; it is refused once one of them is approved. Press **Next** without updating to skip the analysis. After the review, **New NPCs** offers to create cards for the characters of this scene who have none; if you went on without updating the world, it warns that some may be missing and **Back to review** takes you there. A character only described in the story gets a proposed name that fits the setting.
2. **Profile**: the first time it opens, the Memory profile updates how each character is now, on their campaign card, and proposes what they think of the people they know and, after strong events, changes of their card (ambition, fears, appearance, a turn of character). The proposals appear only here during **End scene**, with the same controls as the review; approving a change of the card writes it there. The **Propose profile** button becomes **Propose again** after the first proposal: it takes back the last update and makes a new one. If relationships or the world state still contain names not linked to a person, the Memory profile proposes their aliases, which appear in **Pending proposals**.
3. **Time**. Choose a later time on the same day, skip ahead one or more days, or choose **No time skip** to play the next scene at the same moment, with no note and no **Meanwhile** step. When skipping days, morning is preselected and you can choose another time. You can add a note on what happened meanwhile: the **Meanwhile** step turns it into actions that update the world and the memories of each NPC involved, and the next scene receives it as it is only if you skip that step. **Close the scene** makes it read-only and advances the campaign date.
4. **Meanwhile**. If time advances, the Game profile receives the arrival date and weather and proposes what the characters did off-scene: a day moves a couple of them on what is waiting, a week also their goals, a longer time also their ambitions. Each action shows **For**, the goals, commitments or news it follows and what became of them, and **With**, whoever took part and remembers it too; below the actions, the requests and commitments the time settled without an action. You can edit each text and dismiss individual actions or settled items. **Confirm** applies the remaining actions to the world and to the NPCs' memories. **Dismiss all** closes the step and leaves everything as it was. The **Propose what the NPCs do meanwhile** checkbox, in the Time step, turns this step on or off for the campaign.
5. **Next scene**: the character and any still-selectable permanent location start from those of the closed scene. After a temporary scene, choose a location again. **Choose location** and **Choose character** open the same windows as for a new scene. Then open the new scene, which receives the note on the time that has passed.

**Pass time**, at the top right when every scene of the campaign is closed, advances the campaign date between scenes; while a scene is open, **End scene** and **Remove scene** take its place. **Export scene** downloads the scene's transcript as a Markdown file to read or share. After the first scene the window includes the Review, Time and Meanwhile steps, applied to the scene played last; its transcript stays as it was. Before the first scene it offers the Time step on its own.

While a step waits for the model, an overlay darkens the window and shows a loading indicator with the current task, for example «Elaborando le memorie…».

If you close the window before the end, the scene stays open and the proposals stay in the **Pending proposals** box. To correct a campaign's date, use `PUT /api/campaigns/<campaign-id>/date` with `{"year": 1, "season": "primavera", "day": 3, "moment": "sera"}`.

Run a single instance per project folder. The app process keeps the operations in progress in one registry (`backend/app/core/tasks.py`): an operation already running on the same scene, NPC or campaign is refused with a message.

## Options

The ⚙ button in the chat header opens **Options**, with three tabs: **General**, with the language for the interface and the narration and memory prompts, the Memory training data and the help tooltips, **Models**, described in [Models](#models), and **Saves**, with the **Game**, **Export and import** and **Delete campaign** sections. The **Saves** sections apply to the selected campaign.

### Language

**Language**, in the **General** tab, sets the language to English or Italian. The choice is saved as `language` in `config/settings.json` and the page reloads. Every model task uses the corresponding prompts from `config/prompts/en/` or `config/prompts/it/`, and every text the models write follows that language. World cards, saved transcripts and evidence quotes retain their original text.

### Memory training data

**Collect Memory model training data**, in the **General** tab, is off by default and is saved as `memory_data_collection` in `config/settings.json`. Turn it on only if you want to help train a small Memory model: your scenes and your review decisions are then saved in `.local/training/` in the project folder, on your PC only. With the option off, nothing is saved there and memories work as described in [Portraits and memories](#portraits-and-memories).

With the option on, only the analysis of NPC memories changes, whether it runs from **Update**, **End scene** or compaction:

- proposals that the automatic checks would discard for their wording, such as a memory in the second person or one that copies the narration, reach **Pending proposals** with a note naming the check. Proposals whose quote does not match the transcript are still discarded;
- the analysis can propose up to five memories per batch instead of three; the fourth and the fifth carry a note;
- **Dismiss** asks for an optional reason: wrong fact, the NPC did not witness it, duplicate, trivial, or badly written;
- **Approve all** is hidden, in the NPC groups and at the bottom of the box, so each memory gets its own decision.

The folder holds two files: `proposals.jsonl` with every request to the Memory model (memories, world state, profiles, name linking, memory merges and compaction summaries), with the prompt, the reply and the outcome of the checks, and `reviews.jsonl` with each approval, dismissal, undo and edit. To share the data, send the `.local/training/` folder as a zip archive. Delete the folder to remove the data collected so far.

When the model misses a memory, use **Add memory** in the NPC panel's ⋯ menu: click in the chat the narrator reply in which the NPC lives the fact, then copy the passage that proves it into **Quote** and write the memory. It is the most useful example for the dataset, because it teaches what the model did not see.

`./rpg training-export` turns the two files into training examples in `.local/training/export/`: `sft.jsonl` with the expected reply of each reviewed batch, and `dpo.jsonl` with the expected reply next to the model's original one. Each example names its task: memories, world state, profile, name linking, **Improve memories** or **Reorganize memories**. Use `--model gemma4:26b-a4b-it-qat` or `--since 2026-12-01` to keep only some analyses. A batch with proposals still pending is left out, so decide every proposal of a batch.

When you review with the option on:

- approve a memory when the NPC really saw, heard or lived the fact, the sentence is clear on its own and the fact is worth remembering;
- edit it when the fact is right and the wording is wrong: the dataset keeps both texts, and your version is the best example;
- dismiss it, with a reason when one fits, when the fact is wrong, the NPC was not there, it repeats a memory, or it is too minor to matter;
- judge flagged proposals like the others: the note says what a check found, and your decision tells whether the check was right.

### Help tooltips

The less obvious fields of **Options**, such as **Preset** and the generation parameters, have a **?** mark beside their name: hover over it or focus it to read what the field does. **Show help tooltips**, in the **General** tab, is on by default and is saved as `help_tooltips` in `config/settings.json`; turn it off to hide the marks.

### Game

The **Game** section is the save and load menu. With a scene open, **Save** saves the scene and the campaign state at that point: date, the campaign's copy of the world with the characters' cards, memories and notes, world state and aliases. The app also saves automatically when each scene opens and in **End scene** before closing the scene, keeping only the last two: the end of the previous scene and the start of the current one. These saves are in the **Autosaves** group.

**Load** continues play from a save in a new campaign and opens the saved scene. The app asks for the new campaign's name, proposing the original's with a number, for example «Valdombra (2)». The original campaign stays as it was. The ⋯ menu of a manual save lets you rename or delete it.

### Export and import

**Export campaign** downloads a `.zip` file with the selected campaign's world and that campaign alone; **Export world** downloads the same world with all its campaigns. The world is complete: lore, locations, maps and characters with their portraits. An archive from an older version with player cards in `players/` cannot be imported. Each campaign carries its calendar, scenes, memories, world state, aliases and saves. The archive has the same structure as the `worlds/` folder. After the import you find the campaign date and the same weather for each day.

**Import** loads an exported archive, also from another PC. A new world is added in full. In a world that already exists, the app adds only the missing files and keeps the ones you already have as they are, even when they differ. A campaign already in the project is skipped: to get a copy of it, load one of its saves. A campaign whose name is already taken gets a number, as in «Valdombra (2)». At the end the app selects the imported campaign and shows the outcome, with the skipped campaigns and the differing files kept as they were. The archive can be at most 500 MB, also once extracted.

### Delete campaign

**Delete campaign** asks for confirmation and moves the selected campaign, with its scenes, memories and saves, to `.trash/<world>/campaigns/<campaign-id>/`. To recover it, copy that folder into `worlds/<world>/campaigns/`. If the open scene belongs to the deleted campaign, the scene closes.

**Save**, **Load** and **Delete campaign** need the whole campaign: they are unavailable while the narrator is replying or any update of the campaign is running, such as an analysis, a profile proposal or name linking, and while they run those wait.

## Tests

The tests need no Ollama: they use a fake provider and a temporary copy of the sample world in `backend/tests/fixtures/worlds/`, with the location Valdombra, the NPC Lia and the character Viandante.

```sh
./rpg test
```

Arguments are passed to pytest, for example `./rpg test backend/tests/test_world.py` or `./rpg test -k ritratti`.

`./rpg lint` checks the Python code with ruff; `./rpg lint --fix` also applies the automatic fixes, including the import order.

Two other checks are not part of `./rpg test`:

- `./rpg bench [--task recall|unify|profile] [--model OLLAMA_TAG] [--runs N] [--show] [--no-judge]` replays the Memory model's tasks on the closed scenes of the Pietralta fixture in `backend/bench/` and grades them with the Memory model of your settings (or `--model`). A ChatGPT judge reads what each character lived, so the grades need a ChatGPT connection; `--no-judge` skips it. Nothing is saved: it works on a temporary copy.
- `./rpg longcampaign [--scenes N] [--npcs N]` writes a campaign of invented scenes, memories and portraits into a temporary project, with no model, and prints how long the scene list, **Pass time**, the galleries, **End scene**, the saves and the export take and how large the context and the archives get. With 200 scenes and 40 characters everything grows linearly and stays well under a second.

## Portraits and memories

To the right of the chat are the **Pending proposals** box and two collapsible panels: **World** and the NPC panel. The NPC panel opens with portrait, name and introduction; **Full card** shows the card and the notes. Next come **Who they are now**, **What they think of…**, **Key memories** and **Memories**, and at the bottom the collapsed **Archived memories** menu. The **World** panel shows Characters, Locations and Events. Each entry has a ⋯ menu with its actions and quotes; the ⋯ menu next to each panel's title holds the tools. Open **Portraits** by clicking the portrait to browse the gallery, upload JPEG, PNG or WebP images, choose the main one or remove the selected picture. You can also copy images into `worlds/<world>/characters/<npc>/images/`. To recover a removed portrait, copy it from `.local/removed-portraits/<world>/characters/<npc>/` into the `images/` folder. Your character has portraits like the other characters: click their thumbnail next to the input box to open them. The thumbnail also appears next to your messages; without a portrait it shows the name's initial. Locations can have images too: in **Choose location**, press **Images** below a location's **Choose**, or open the location and press **Images** there. During a scene, the main image of its location stays at the top of the right column, and a click on it opens the gallery. They are in `worlds/<world>/locations/<location>/images/`. On narrow screens the panels sit above the chat. The model status is at the bottom of the scenes column.

Press **Update**, at the top of the **Pending proposals** box, to have the Memory profile analyse the scene's new turns for the NPC's memories and for the world state. On narrow screens, ▾ next to **Update** collapses the box. All pending proposals appear in that box, each with its type, grouped by owner: one group for each NPC with memories, merges, rewrites and profile, and the **World** group with events, characters and locations. You can read the quotes, approve or discard each proposal, approve a whole group with its **Approve all**, or approve everything with **Approve all** at the bottom of the box. At the end of each analysis the Memory profile consolidates the new proposals: it discards those that repeat an existing memory or event and merges those that add details into an earlier memory. A merge with an approved memory appears as a merge proposal and, once approved, archives the earlier memory. From the ⋯ menu of an entry in the panel you can undo its approval. **Edit**, in a memory's ⋯ menu, rewrites its text, source and intensity; the archive keeps the model's original wording. In the NPC panel's ⋯ menu, **Rewrite unclear memories** asks the Memory profile to rewrite the unclear ones with an explicit subject, from the NPC's point of view; the rewrites appear in the **Pending proposals** box. An approved rewrite archives the old wording, which comes back if you undo it, and keeps the memory's pin. Each request examines memories not examined before, from the most recent. While the Memory model works on a request from the page, such as **Update**, **Propose profile** or **Merge and archive memories**, a light veil covers the chat and the next turn waits for it to finish. If no useful fact comes up, the analysis can end with no proposals. Each analysis resumes from the last message already analysed and saves its progress after each batch of turns. Proposals whose quotes do not appear in the transcript are discarded, and **Pending proposals** shows how many. The details of each model response, with the reason for each discard, are in `.local/logs/memory-analysis.jsonl`. Memories belong to the NPC within the campaign and apply to all the campaign's scenes with that NPC. A memory's ⋯ menu shows whether it originated in another scene. They are stored in `worlds/<world>/campaigns/<campaign-id>/characters/<npc>/`:

- `memories.json` is the archive with proposals, approvals and, for each scene, the last message analysed;
- `memories.md` holds the current profile and the approved memories, one sentence per memory, with the pinned ones under **Key memories**; the app regenerates it at every approval, edit, undo or deletion. Sources and quotes are in the entries' ⋯ menu;
- `notes.md` holds your handwritten notes, which you can read in **Full card**.

In the NPC panel's ⋯ menu, **Propose profile** asks the Memory profile to update how the character is now and to propose what they think of the people they know (**What they think of…**), starting from the campaign card and the approved memories. Each proposal lists the memories behind it and, when there is one, the current text; you can approve or discard it in **Pending proposals**. **Edit**, in a section's ⋯ menu, and **Add manually**, in the panel's ⋯ menu, save a new version written by you. **Undo** brings back the section's previous version. When the card and a relationship describe the same aspect, the NPC follows the relationship.

How a character is now lives on their campaign card: in the Campaign window, the card's **Now** fields hold the questions and requests still waiting for an answer, the short-term goals, the commitments, the mood and the condition (wounds, illness, tiredness), and **Inner life** holds the tensions, where recent events pull against their nature. The app rewrites **Now** at the end of each scene where the character is present, also from what they did off screen since then; you can correct it there. **Changes to the card**, below, lists every change, by the app or by you, and **Undo** puts back the card as it was before the latest one. A save does not overwrite a card the app changed after you opened it: open it again.

News travel on their own. Whoever was present at an event knows it; a public event, such as a brawl at the inn, is talked about the next day by whoever lives in the town, and a sensational one by the whole region a few days later; a secret stays with the witnesses until someone tells it. A character told a secret may keep it or let it slip, according to their card, and whoever overhears it may spread it too. Each character's turn receives the news they heard lately, with who told them or that it is a rumor. In the **Campaign** tab of the Campaign window every event shows who knows it and how, and **Edit** changes how far it reaches.

The NPC's context receives the current profile and the approved memories in the `memories.md` format, up to about a tenth of the Game context window and at most 1,024 tokens, followed by `notes.md`. Who they are now always enters; then come pinned memories and the relationships with people present in the scene, then the memories relevant to the scene, then the other relationships and the most recent memories. A memory is relevant when it names a person or a location that appeared in the last eight messages, or the scene's location and the locations that contain it, or when it contains an alias of a person who is present, that is one of their aliases appears in those messages.

Each memory has an intensity: **light** memories, such as a meeting in the woods, fade after 30 days of story time; **strong** ones, such as a quarrel, after 120 days; **indelible** ones, such as a blow to the king, never fade. A faded memory leaves the narrator's context and stays in the panel marked as faded: pin it to bring it back. What the NPC thinks of you stays in the profile.

In a memory's ⋯ menu, **Pin** marks it as important and **Unlock** removes the mark. **Archive** removes a memory from `memories.md` and from the context: you find it in the **Archived memories** menu, where **Restore** brings it back among the approved ones. Pinned memories cannot be archived. **Merge and archive memories**, in the panel's ⋯ menu, asks the Memory profile to propose merges of two or three memories about the same fact, and archivings of outdated memories, among the 40 most recent approved memories that are not pinned. The merges appear in **Pending proposals**; the archivings apply at once, and **Restore** in **Archived memories** brings a memory back. An approved merge archives the source memories; undoing its approval brings them back among the approved ones. The quotes stay on the source memories and can be read under the merge.

The **Memories** tab of the **Campaign** window shows the memories and profile of every character of the campaign, yours included, even with no scene open. While a scene of the campaign is open, a line at the top says how many memories and tokens the character's next turn receives there, or would receive entering it, and each memory and profile section in force is marked «in the prompt» or «out of the prompt». There each memory has **Pin**, **Edit**, **Archive** or **Restore** and **Delete**, and each profile section **Edit** and **Delete**. **Delete** asks for confirmation and removes the memory for good, together with the original memories of a merge; on a profile section it removes all its versions. **Add memory** writes a memory without a quote, with its text, source and intensity, and optionally the scene where it happened and the number of the reply in it; it is approved at once and reads "Written by hand". **Add to profile** writes a section. Pending proposals are reviewed in the scene: the tab only says how many there are.

## World state

The world state records what actually happened in the campaign, even when no character knows it: where the characters are and how they are doing, what changed in the locations, and the events in order. Each event gives the date it happened and who knows about it: known to everyone, known only to those present, or secret.

If a proposal exceeds the text limit, **Update**, **Merge and archive memories**, **Improve memories** and **Propose profile** can ask the Memory model to shorten it once before showing the proposals.

**Update** also analyses the world state. The proposals appear in the **Pending proposals** box, with the transcript quote that supports them; approve or discard them. A newer proposal about a character or a location replaces those still pending. **Edit** and **Undo**, in an entry's ⋯ menu, and **Add manually**, in the **World** panel's ⋯ menu, work as for the NPC profile. The narrator receives the world state up to about a tenth of the Game context window and at most 1,024 tokens: first the facts about the scene's location, the NPC, your character and the people present, then those about the locations that contain the scene's location, then the most recent approved events, then the other facts.

The **Campaign** tab of the **Campaign** window edits the world state even with no scene open: below the campaign's name and direction it lists the characters and locations in force and the approved events by date. **Edit** on a character or location writes a new version, **Delete** removes it with all its versions, and **Add entry** writes a new one. **Add event** writes an event with its date, by default the date of the open scene or of the campaign, and who knows it; **Edit** changes the text and date of an event, and **Delete** removes it for good. Events stay in date order, so the narrator's most recent events are the latest in the story. Pending proposals are reviewed in the scene: the tab only says how many there are.

The state is saved in `worlds/<world>/campaigns/<campaign-id>/`: `world_state.json` is the archive with all versions and the last message analysed in each scene, and the app generates `world_state.md` from the approved entries.

## Characters and aliases

Press **Characters**, in the campaign section, to see who matters in the campaign and how the characters see each other, even with no scene open.

A character appears when they enter the story. They are **met** when they have had at least one scene in the campaign; your character always is. They are **mentioned** when one of their names appears in a scene, a memory, a relationship or the world state, but you have not met them yet. The others stay hidden.

Relationships come from two sources: the card's relationships, written in the **World** window, and the **What they think of…** relationships that arise in the campaign. If an NPC has both towards the same person, the campaign one applies. A relationship with a person who has a card points to that card; for a person without a card the name counts, matched against the aliases.

The window has two tabs:

- **List**: met characters first, then mentioned ones. For each one you find name, aliases, where they are and in what condition, what they think of the others and what the others think of them, with the origin of each relationship.
- **Graph**: one node for each character, in colour if met and in grey if mentioned, and one arrow for each relationship between two nodes. Lia → Berto and Berto → Lia are two separate arrows. The arrow shows the bond, such as «maestro»; it is dashed for a card relationship and solid for a campaign one. Clicking an arrow shows the relationship, its origin and the memories behind it. **Show all** adds the hidden characters in light grey. Clicking a character highlights their relationships, with the bond on the arrows; with few relationships the bonds are always visible. You can zoom and pan the graph and drag the nodes: the browser remembers their positions, and **Rearrange** forgets them and lays out the whole graph again.

**Aliases** are the different names characters use for the same person, such as «il viandante» and «Milo Ferri» for the character Viandante; they gather that person into one entry in the list and one node in the graph. The card's name is always an alias. The app links names on its own when they differ only in case, accents and leading article: «il viandante» goes to Viandante. For the other names in relationships and in the world state, **Link names**, in the window's ⋯ menu, asks the Memory profile whom they belong to, quoting the memories behind each answer; **End scene** also asks after the Profile step. The proposals appear in **Pending proposals**, in the **Characters** group. From a person's ⋯ menu you add or remove a name, or merge the person into another. A character counts as mentioned only through their aliases: if the narrator calls Berto only «il mercante», add «il mercante» to his names so that he appears.

Aliases are saved in `worlds/<world>/campaigns/<campaign-id>/aliases.json`.

## Models

Open ⚙ **Options → Models** to choose a provider and a model separately for **Game** and **Memory**.

### ChatGPT

Open the game on the server computer at `http://127.0.0.1:8000` or your configured port. Select **ChatGPT**, choose **Continue with ChatGPT**, and authorize the game to use your plan. Then choose a model from your account's catalog and a reasoning level if the model provides one. Save and play a turn. You can start with ChatGPT for Game and Ollama for Memory, then try ChatGPT for Memory with **Update memories**.

Requests send the relevant campaign context to OpenAI and use the connected account's plan. When Game uses ChatGPT, its narration context budget defaults to 65,536 tokens. Change it in **Options → Models → Game** or set `chatgpt_game_context` in `config/settings.json`. The default 80% threshold triggers compaction at about 52,429 tokens, including the reply reserve. Use **Manage usage** to review your plan usage; the app also counts each call it makes in `.local/logs/chatgpt-usage.jsonl` (model, outcome and the tokens the API reports), and `./rpg usage` totals them by day. The connection is saved in `.local/chatgpt/` and can be removed from the same tab. Connecting and disconnecting the account works only on the server computer at a loopback address. Devices on your LAN use the saved connection: they can choose ChatGPT models and play with them, using your plan.

### Ollama

Choose a model installed on your Ollama server. The first save of a new model sets its **Default** preset. With **Default** the thinking, context and generation fields are locked: choose **Custom**, or press **Customize parameters**, to edit them. The **Custom** preset keeps context, generation parameters and thinking for the selected model and profile. Switch to **Default** and save to restore the initial parameters; the custom preset stays available. With **Default**, the **Memory** profile uses temperature 0.1, so memory analyses stay stable.

The presets are in `config/settings.json`. To edit a model's baseline by hand, use `presets.ollama.<tag>.default`. To edit a custom preset, use `presets.ollama.<tag>.custom.game` or `presets.ollama.<tag>.custom.memory`. Game settings take effect on the next turn.

The example configuration names no model: choose one for each profile before playing. Until then, starting a scene, playing a turn or running an analysis stops with a message that points to **Options → Models**; the same happens when the chosen model is no longer installed on Ollama. The Ollama profiles start with 32,768 tokens and thinking off. Memory uses temperature 0.1. Use `ollama list` to see the installed tags.

If Ollama does not answer, the app names the address it tried: start Ollama, then press **Update list** in the **Models** tab.

Choose **Reply length** in the **Models** tab to make the narrator and the characters reply briefly, balanced (the default) or descriptively.

The model stays loaded for 30 minutes after the last request, so a pause in play does not reload it. To free the video memory sooner, or later, choose **Keep the Ollama model loaded** in the **Models** tab; the choice applies to both profiles. Stopping the app, with `./rpg stop` or Ctrl+C on Windows, unloads the models it used.

The app keeps a single model loaded in Ollama at a time: before each request it unloads the other models loaded on the same server, so the model in use fits entirely on the GPU. If Game and Memory use different models, each switch takes a few seconds of loading. Use `ollama ps` to see the loaded model.

#### Faster Gemma 4 12B with a draft model

Ollama can pair a Gemma 4 12B model with the small multi-token prediction (MTP) drafter that Google published for it: the drafter proposes the next tokens and the model checks them, so the text is the one the model alone would write, only sooner. Download `MTP/mtp-gemma-4-12B-it-Q4_0.gguf` (about 250 MB) from the Hugging Face repository `unsloth/gemma-4-12B-it-qat-GGUF` into a folder, for example `.local/models/`, and write next to it a file `heretic-12b-mtp.Modelfile`:

```
FROM igorls/gemma-4-12B-it-qat-q4_0-unquantized-heretic:Q4_0
DRAFT ./mtp-gemma-4-12B-it-Q4_0.gguf
PARAMETER draft_num_predict 2
```

Then run `ollama create heretic-12b-mtp -f heretic-12b-mtp.Modelfile` in that folder and choose `heretic-12b-mtp` in **Options → Models**. `FROM` can name any installed Gemma 4 12B, such as `gemma4:12b`; the drafter was trained on the QAT versions, which gain the most. Ollama copies the drafter among its own files, so the downloaded file can be deleted afterwards. The drafter needs Ollama 0.31 or later and takes about 250 MB more video memory.

## Replying, regenerating and editing

The narrator's reply appears as the model writes it; **Stop** ends it and keeps the text written so far. If the model stops with an error, the scene stays as it was and you can start the turn again.

**Scene direction**, next to **End scene**, gives the narrator and the characters a direction for every turn of the scene, for example «today they only talk about work», until you change or clear it. Under the narrator's last reply, the opening of the scene included until another turn is played, **Regenerate** asks for a new version, and the ‹ › arrows browse the versions: the scene uses the one shown, and the others are discarded when you send the next turn. **Regenerate with direction** asks for a new version following what you write, for example "Lia does not know about the theft"; the direction appears under that version. **Edit** on the last turn, generated or written by you, corrects its text; a turn you wrote is never regenerated. **Delete** removes the last message from the scene after asking for confirmation, and the turn goes back to whoever wrote it. Deleting the message with which a character left the scene brings them back. Regenerate, Edit and Delete are unavailable once **Update**, **End scene** or compaction has already analysed the last turn; the button tells you why.

**Out of game**, next to **Send**, or in the turn panel when you play nobody, sends what you wrote to the narrator from you as the player, for example to ask for a clarification or to point out a mistake. The narrator answers briefly, out of game, and the scene stays where it was. The exchange appears in the chat with the "Out of game" label; the narrator keeps it in mind for the following turns of the scene, while memories, world and summaries leave it out. Under an out-of-game answer only **Regenerate** is available, to ask again; to have a narrator reply redone, use Regenerate or Edit before writing out of game.

## Scenes in turns

Every scene is played in turns: the narrator and each NPC with a card play separate turns, and a round goes narrator, then the characters present in the order they entered, yours included. Each character receives only what is theirs: an NPC plays from its own card and memories, with a **Who is here** part that gives, for each person present, its relationship with them, or what it has heard of them, and the memories it shares with them, while the narrator knows of each NPC only a short portrait: who they are, their appearance, their strengths and weaknesses, and what is said of them where the scene takes place.

Your character is one of the characters, like the NPCs, with memories, a profile and actions off screen that you are free to ignore: the narrator is the game master, narrates everyone in the third person, by name, and decides the outcome of every action, yours included, so write what your character says and tries to do. You steer the narrator only from behind the scenes, with **Out of game** and with direction. In **New scene**, and in the **Next scene** step of **End scene**, you can clear **My character is in the scene from the start**: the scene then opens without your character, the others play without counting you among those present, and **Take the turn** becomes **Enter the scene**: your next message is your character's entrance. Passing that turn without writing leaves you out of the scene.

On the turn of the narrator or of an NPC, a panel takes the place of the input box and shows who plays, for example "It's Lia's turn". **Start**, or Enter, has them play their turn, **Skip**, or Space, moves to the next one with no message, **Narrator** calls the narrator now, **Start with direction** has the narrator or the NPC play following what you write, without having to regenerate, **Play automatically** plays the next turns one after the other for the number of rounds beside it, which counts down, waiting for you on your turn and going on once you have played, **Interpret** opens a box where you write that turn yourself, in place of the narrator or of the NPC: Enter sends it, and it counts as their turn for everyone, marked "interpreted" only in the chat. **Take the turn** moves you to the current place for good, with the others moving down by one, and **+ Characters** brings in an NPC, who takes the current place and plays next; on the narrator's turn, **Introduce** has the narrator play its turn bringing them in. The right column follows whoever plays: on an NPC's turn it shows their whole panel, on yours or the narrator's only the name and the picture, in the place of the NPC's portrait, until you choose an NPC in the selector. The text you left in the input box waits for your turn. An NPC plays only what they say and try to do; the narrator resolves the attempts and describes the outcomes. An NPC with nothing to add passes with a short line, shown discreetly in the chat. An NPC stays where the scene takes place: one who has a reason to go elsewhere takes leave and leaves the scene on their own, and when everyone has left the panel offers **End scene**.

On your turn, **Send** records your message and passes the turn on, with no immediate reply; **Pass turn** skips it with no message and keeps what you wrote for your next turn; **Hand over control** has your character's model play that turn alone. To steer someone else's turn, use **Start with direction** on it, or write it yourself with **Interpret**. In **Leaves the scene**, **Leaves in their own words** has the NPC tell in the first person how they leave.

## Scene context

The indicator in the chat shows an estimate of the prompt and the space reserved for the reply. The text you are typing counts once you send it. At the configured threshold, 80% by default, the turn first runs the memory and world update of **Update** on the turns not yet evaluated; then the **Memory** profile summarises the oldest turns without repeating memories and world state already approved. The new proposals stay in the **Pending proposals** box and play continues. **Game** receives the summary and the latest turns in full. The full transcript stays available in the chat.

The compact indicator is below the input field. Open it to see the token count, reserve, threshold and messages already summarised. Set the threshold in the **Models** tab of **Options** or with `compaction_threshold` in `config/settings.json` (`0.8` means 80%). The summary is saved in the session and is used to resume the scene from the current point.

## Folders

```
rpg                  start and test script
VERSION              the release number, shown at the bottom of the page and by ./rpg status
CHANGELOG.md         what each release brings
docs/                this guide and the design documents (docs/design/)
backend/app/         the server (FastAPI), in packages: core, llm, scenes, memories, world, campaign, training
backend/tests/       tests, with the sample world in backend/tests/fixtures/worlds/
backend/bench/       the Memory model benchmark and the synthetic long campaign
.local/              what stays on your PC: logs, the ChatGPT connection, temporary files
frontend/            the web interface: index.html, css/, js/, vendor/ and assets/
config/
  settings.json      models and parameters, local (example in settings.example.json)
  prompts/{en,it}/   the prompts of every model task, and fragments.yaml for their short pieces
  templates/{en,it}/ card templates (world.md, location.md, opening.md, character.md)
worlds/<world>/
  world.md           general rules of the world, with its name in the first heading
  maps/              world maps, as reference material
  locations/<location>/  card.md, opening.md, images/, portraits.json
  characters/<id>/   card.md, images/, portraits.json: every character, any of whom you can play
  campaigns/<id>/
    campaign.json    name, world, character played and calendar
    world_state.json world state in the campaign, with the generated world_state.md
    aliases.json     the names characters use for the same person
    world.md, locations/  the campaign's own copy of the world's setting and locations
    scenes/          the saved scenes, one per file
    characters/<id>/ the campaign's copy of the card, with the memories.json, memories.md and notes.md
    checkpoints/<id>/  the saves: checkpoint.json and the copy of the campaign at that point
```

Every card is called `card.md`: the folder it is in says whether it belongs to a location or a character. The app moves a world still in the old `mondi/` folder, with Italian names, to `worlds/` when it starts, and imports archives exported with the old names.

- `worlds/` holds personal content and is excluded from version control; for the file structure, see the example in `backend/tests/fixtures/worlds/`. Only `worlds/AGENTS.md` is versioned, with `worlds/CLAUDE.md` pointing to it: open an AI coding agent in `worlds/` and it reads the instructions to build a world from scratch or bring an existing one up to date, with locations, characters, what they know of each other and their relationships.
- Keep exported ZIP archives in a local folder excluded from Git, such as `.local/esportazioni/`, because they also contain scenes, memories and saves.
- Characters belong to a world. To use one in another world, copy their folder: from then on the two cards evolve separately.
- The optional location's `card.md` supplies the location's name and description. `opening.md` makes the location selectable and holds the starting situation that the narrator adapts for the scene's first message.
- A location can contain others, as subfolders such as `citta/castello/giardino/`. The narrator receives the scene's location with a placement line, such as «Giardino › Castello › Città», and the cards of the locations that contain it. In a nested location's `card.md`, describe its position inside the location that contains it, such as «in the north wing», without repeating the outer locations.
- A character's `card.md` holds the character's identity and basic traits, the same whether a model or you play them.
- The data the app reads from a character's `card.md` sits at the top, between two `---` lines, in YAML with English keys; the World window writes it for you. `home` is the id of the location where the character lives, such as `valdombra/locanda`, and `reputation` lists what people know of the character, with no secrets, area by area: each entry has a `place`, a location id or `everywhere`, and its `text`. The rest of the card is free text in the world's language. Whoever lives inside an area knows what is said there before play and nothing else of the card: whoever lives at the inn knows what is said at the inn and in the whole village, whoever lives elsewhere in the village only the second; whoever has no `home` knows only what is said everywhere. For example, with Morwen known in the village as a shady stranger, the innkeeper who lives at the village inn is wary of her, while a newcomer is not. The narrator receives who knows what of the characters in the scene, and the memory and profile analyses receive what the NPC already knew, so that meeting a known person is not a first acquaintance.
- Portraits and location images are in `images/`, with the main one set in `portraits.json`. Inside a location, `images` is therefore never a sublocation, and no location can be called that.
- `order.json` in `locations/` and `characters/` keeps the order chosen in the selection windows.

Use a top-level Markdown heading for the name shown in the library. For an NPC, use the name the narrator calls them by, for example «Lia»: rank and house go in the card's text. Memory quotes must contain this name.

## License

The project code is open source. You may use, modify and redistribute it, including modified versions, as long as you keep Dave's copyright notice and the license text in copies or substantial portions. [MIT License](../LICENSE)

The bundled Cytoscape.js library carries its own copyright and license notices.
