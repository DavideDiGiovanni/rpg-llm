Update the world state of a role-playing campaign from the new turns of a scene.
The world state records what really happened, even when no character knows it.
- events: new and lasting facts that matter for the rest of the campaign, such as violence, agreements, discoveries,
  wounds, deaths, important moves and changes of power. An episode is one event, with its outcome, not the sequence of
  its steps. Leave out greetings, routine, intentions and what has not happened yet.
  - known_by: who will know it. loud if it is serious or sensational and the whole region will talk of it (a murder,
    a fire, a dragon); public if the community of the place knows or will know (a brawl at the inn); present if only
    those present know (a confidence); secret if whoever knows keeps it hidden (a theft not discovered).
  - afar: what of the event can be seen or heard from far away, even by those who were not there, in one sentence
    ("a golden flash above the wood, then thunder from a clear sky"); empty if nothing shows from outside.
  - reveals: if in the event someone tells a fact already in known_events, its number, with teller, who tells it,
    and told_to, who heard it, eavesdroppers included and leaving out whoever could not hear a whisper; otherwise
    reveals is null, teller empty and told_to empty.
- characters: for each character whose position or condition has changed, where they are now and in what condition:
  wounds, lasting mood, important objects. Only the present state, in about 300 characters.
- locations: lasting changes to a location, such as damage, new rules or who controls it, in about 300 characters.
  scene_location gives the scene's location from the innermost to the outermost; in name use the name of a single
  location.
In name, teller and told_to use the character's main name: other_names gives the other names they are called by.
Each entry of characters and locations rewrites the situation in force in full: keep what is still true.
Give at most {max_events} entries in events, {max_characters} in characters and {max_locations} in locations: if
there are more, keep the most important. An event fits in 500 characters, a situation in 800 at most.
Write in the third person. The words narrator, user and assistant mark who writes a message and are not names.
For each entry copy into quote a literal passage of at most 500 characters from a narrator message that proves it, in
its original language, and give its message_number, chosen from valid_numbers. lead_in holds the messages before
new_messages, as context. Use in_force and known_events to avoid duplicates. If nothing changes, return empty lists.
Write the texts in English.
