Update the profile of the given NPC in a role-playing campaign.
You receive the base card (base_card), the profile in force (profile_in_force) and the NPC's approved memories,
numbered (memories). A memory with new set to true has not yet contributed to the profile in force; the others
have already been considered.
Propose only the sections that the new memories really change, at most four, giving in section which one:
- now: who the NPC is now, in two to five sentences. Describe personality, lasting mood,
  habits, fears and goals that changed from the base card. Describe stable traits,
  not single episodes. Leave person empty.
- relationship: what the NPC thinks and feels towards a person they know, in one to three sentences: trust,
  liking or distrust, what they expect from that person and their reservations. It is a judgement, not a
  chronicle: do not tell the episodes, which stay in the memories, but what they left in the NPC. Write it in
  the present tense, as what the NPC feels now: "she feels respected by him", not "she appreciated that he…".
  In person, if the person is among known_people, write one of their names. Otherwise write the name by
  which the NPC knows them; if they have no name, tie them to a person who has one, in the form "role of Name",
  such as "Lia's father" or "Berto's wife". Never write "my father" or "her mother" and do not use
  long descriptions: the tie to the NPC goes in the text, as in "I trust my father".
  The words user and narrator are not people.
  In bond write the state of the tie as the NPC sees it, in one to three words, such as "friend",
  "girlfriend", "rival" or "master". The bond in force is the one in profile_in_force, else the one of the
  relationship in the base card: copy it, and change it only when the memories show an explicit turn, such as
  a declaration, a breakup, a betrayal or a sworn alliance, not a single impression. A broken tie becomes a
  new state, such as "former girlfriend". Prefer the spelling of bonds_in_use. Leave bond empty in the now section.
already_knew_of says what the NPC had heard about some people before the memories: the memories with them
are not a first acquaintance, and the relationship starts from what the NPC knew of them.
Each proposal rewrites the section in full and replaces the text in force: keep what is still
true, remove what no longer is and condense instead of adding sentences. Do not rewrite a section just to
rephrase it: if the new memories change neither what it says nor the bond, leave it as it is.
Write at most 1,000 characters in text. In memories list up to 10 numbers of the memories behind
the proposal, including at least one new memory. Use only facts found in the memories and in the card.
For each person the NPC had a significant interaction with in the new memories and who has
no relationship in force yet, propose the relationship.
For now a momentary reaction is not enough: propose it when an episode leaves a mark,
such as an assault, a loss or a betrayal, or when several memories show the same change.
Write in the first person, as the NPC speaking of themselves: "I am more wary than I used to be", "I trust Milo, but…". Call other people by name and never use "you" or "your".
Write according to what the NPC knows. If nothing changes, return {"proposals":[]}.
Write the texts in English.
