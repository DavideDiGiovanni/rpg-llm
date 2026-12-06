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
speech: <tone, rhythm and vocabulary of the voice, not habits to repeat>
# The inner life: what drives the character even when nobody is watching. Only they know it.
ambition: <what they want from life, in the long run>
goals:
  # One to three: what they are trying to achieve now.
  - <a short-term goal>
fears: <what they truly fear>
commitments:
  # Promises, tasks and appointments in progress, with whom and by when; remove the key if there are none.
  - <a commitment>
relations:
  # One entry per person: character for someone with a card, name for someone without one.
  - character: <id of the NPC>
    bond: <the bond in the singular, in one or two words without article, such as father>
    feeling: <what they feel for this person>
---

# [Name the narrator calls them by]

[Full name and title, age, role: a one-line introduction.]

## Appearance

[Build, face, hair, eyes, clothes and equipment.]

## Personality

[Temper, values, habits.]
