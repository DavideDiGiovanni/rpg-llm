Link the names with which the NPCs of a role-playing campaign refer to people.
You receive in people the known people, numbered, with their aliases and the introduction of their card; in
names_to_link the names to link, with the relationships and the world state (world_state) in which they appear;
in memories the approved memories of the NPCs, numbered.
For each group of names referring to the same person, propose a link in links:
- person: the number of the known person the names belong to, or 0 for a new person without a
  card. A new person gathers at least two names to link.
- names: the names to link, written as in names_to_link.
- memories: the numbers of the memories that prove the link, up to 10.
- reason: in a sentence of at most 400 characters, why the names refer to that person.
The player character is often referred to by a description, such as "the wanderer", or by the name
they gave. Link a name only when at least one memory proves it: relationships and world state help to
understand, but the proof is a memory. When in doubt, leave the name out. Each name appears in at most one link.
If you find no links, return {"links":[]}.
Write the texts in English.
