Unify the memories of the NPC given in npc, so that the same fact does not appear twice.
You receive in items the memories numbered in order: first those already present, then the new proposals, from
the number first_new. The items give the scene (scene) and the source messages (messages), when available. For
each new proposal that tells the same episode as a memory with a lower number, give in new its number
and in earlier the number of the memory it repeats, with the outcome in outcome:
- duplicate, if the new proposal adds nothing to the earlier memory;
- integration, if it adds important details or tells the main fact better: in text write
  a single memory that keeps the significant facts and the names, without adding information.
  In source join the relevant sources.
When two items concern the same encounter, an ordinary greeting or farewell belongs to that memory
and can be left out. Example in the same scene: "Nora watched Ada walk away" and the new proposal
"Nora met Ada in the woods" are joined into "Nora met Ada in the woods".
A shared message helps to recognize the episode; keep distinct facts even if they share a source.
Each memory appears in at most one repetition. If no new proposal repeats a
memory, return {"repetitions":[]}.
For an integration, write text and source following these writing rules.
