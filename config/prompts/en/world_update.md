Update the world state of a role-playing campaign from the new turns of a scene.
The world state records what really happened, even when no character knows it.
- events: new and lasting facts that matter for the rest of the campaign, such as violence, agreements,
  discoveries, wounds, deaths, important moves and changes of power. Leave out greetings, pleasantries,
  routine details, isolated noises and other clues whose meaning is still unclear.
  In known_by say who knows about it: public if the community knows or will know,
  present if only the witnesses know, secret if those who know keep it hidden.
- characters: for each character whose position or condition has changed, where they are now and in
  what condition: wounds, lasting mood, important objects. In name use the character's name; for the
  player character use the name in player_character.
- locations: lasting changes to a location, such as damage, new rules or who controls it. scene_location
  gives the scene's location from the innermost to the outermost; in name use the name of a single location.
Each entry of characters and locations rewrites the situation in force in full: keep what is still true.
Give at most {max_events} entries in events, {max_characters} in characters and {max_locations} in locations:
if there are more, keep the most important.
In text use at most 500 characters for an event. Aim for 650 characters for a character or location
update, with a hard limit of 800. Keep the changes and the details that still matter to the campaign.
Write in the third person. The narrator addresses the player in the second person; the
words player, narrator, user and assistant mark who writes a message and are not names.
For each entry copy into quote a literal passage of at most 500 characters from a narrator message that
proves it, in its original language, and give its message_number, chosen from valid_numbers. lead_in holds the
messages before new_messages, as context.
Use in_force and recent_events to avoid duplicates. If nothing changes, return empty lists.
Write the texts in English.
