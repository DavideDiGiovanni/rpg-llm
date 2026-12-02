---
# The data the app reads, with English keys. A place is its id, the path under locations/ such as
# valcrest/royal-castle; a person is the name of their folder, such as aldric.
home: <id of the place where they live or that they frequent; remove the line if they come from elsewhere>
reputation:
  # What is said about them, without secrets: known to whoever lives in that place or in one inside it.
  - place: <id of the place where they live>
    text: <what is said about them there>
  - place: <id of another area where people talk about them, such as the city or the region, or everywhere>
    text: <what is said about them in that area; otherwise remove the entry>
strengths: <what they excel at, such as skill with the sword or sway over the soldiers; leave "" if undecided>
weakness: <the flaws or limits that get them into trouble; leave "" if undecided>
speech: <tone, rhythm, recurring expressions>
relations:
  # One entry per person: character for an NPC, player for a player character, name for someone without a card.
  - character: <id of the NPC>
    bond: <the bond in the singular, in one or two words without article, such as father>
    feeling: <what they feel for this person>
---

# [Name the narrator calls them by]

[Full name and title, age, role: a one-line introduction.]

## Appearance

[Build, face, hair, eyes, clothes and equipment.]

## Personality

[Temper, values, habits, what they want and what they fear.]
