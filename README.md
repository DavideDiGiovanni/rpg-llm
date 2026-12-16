# RPG LLM

A role-playing game you play in a web page, with a language model as the game master and as every character you do not play. It runs on your own computer: the game, the saves and the characters' memories stay in this folder, and only the language model is external (a local [Ollama](https://ollama.com) model or your ChatGPT account).

The game is meant for long stories. A character that appears in the fifth scene remembers what happened to it in the first, from its own point of view, and a rumor stays a rumor until someone confirms it.

## How it works

- **Worlds and campaigns.** A world is a folder of Markdown cards: its lore, its locations and its characters. A campaign is a story played in a world, with its own copy of the cards, its own calendar and weather, and its saves.
- **Scenes.** You choose a place and who is there, and the scene is played in turns. Every character, yours included, is a separate profile that plays its own turns. The narrator is the game master: it describes the world, plays whoever has no profile and decides the outcome of everything that is attempted, yours too. You steer from behind the scenes, with out-of-game requests and stage directions.
- **Memories.** When a scene ends, each character that was in it writes what it remembers, in the first person, only of what it lived, saw or was told. You review the proposals and approve them. The characters' profile (mood, condition, goals, promises, relationships) is updated from the approved memories.
- **World state.** The facts of the story, who knows each of them and how they spread, are kept apart from the transcript and from the individual memories, so that a secret stays with those who know it.
- **Time.** Between scenes days pass. Characters who are not on stage can act on their own, within what their cards and commitments allow, and you find what they did when you meet them again.
- **Your choice of model.** One model plays, another can write the memories. Both are chosen in the options, and the prompts are available in Italian and English.

## Getting started

Linux, with Python 3.11 or later:

```sh
./rpg start
```

Windows, with Python 3.14 or later: double-click `rpg.cmd`.

The first run creates the Python environment and your settings. Open `http://127.0.0.1:8000`, connect your ChatGPT account or pick an installed Ollama model in **Options → Models**, create a campaign and start the first scene. The [user guide](docs/user-guide.md) covers the launcher commands, LAN mode and updates.

## Documentation

- [User guide](docs/user-guide.md): setup, every window and option, memories, world state, models, folders.
- [Design documents](docs/design/): how each part works and why it was decided so.
- [Project plan](PLAN.md): what is done and what comes next.
- [`worlds/AGENTS.md`](worlds/AGENTS.md): how to write a world and its cards, for a person or for an agent.

## License

[MIT](LICENSE). The bundled Cytoscape.js library carries its own copyright and license notices.
