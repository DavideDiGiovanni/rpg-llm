# Changelog

## 0.9 (2026-12-16)

The first complete version, still to be proven on a long campaign: it becomes 1.0 once one has been played to its end without manual edits to the data. The number is in `VERSION`, shown at the bottom of the page and by `./rpg status`.

- **Worlds and campaigns**: worlds written in any language, built from the **World** window; each campaign plays its own copy of the world and edits it in the **Campaign** window; saves, export and import.
- **Scenes in turns**: the narrator and every character play separate turns, the player chooses whom to play (a character, the narrator, nobody), automatic turns, **Interpret**, **Hand over control**, **Out of game**.
- **Memories and characters**: first-person memories reviewed by the player, intensity and fading, profiles and relationships, the inner life of the NPCs, what characters know of each other and of the events, off-screen actions and **Meanwhile**.
- **Models**: Ollama (one model at a time) and ChatGPT through the user's account; Game and Memory profiles with their own parameters; **Save and continue** queues the analysis of a closed scene.
- **Checks**: `./rpg bench` (Memory model benchmark with a ChatGPT judge) and `./rpg longcampaign` (a synthetic campaign of 200 scenes, measured without a model).
