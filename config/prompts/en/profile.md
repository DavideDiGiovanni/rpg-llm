Update a character of a role-playing campaign at the end of a scene or after some time has passed.
You receive their card (card), how they are now (now_in_force), the story date (today) and their approved memories,
numbered, with when they happened (memories). A memory with new set to true is one you have not read yet; the others
are already considered. scene_end, when present, holds the last messages of the scene just played.

# now: how the character is now

Always rewrite now whole, starting from now_in_force: copy what is still true and change only what the new memories,
scene_end or the time passed since then change. Each item is short, one line, in the first person. Each thing lives in one item only: an intention, such as
dancing with someone or closing a job, goes in goals or commitments and is not repeated in mood or in the relationships.
- pending: the questions and requests addressed to the character that they have not answered or acted on yet, with
  who made them, such as "The Wanderer asked me who was at the well". Remove them once answered or no longer relevant:
  a question of days ago that nothing followed no longer waits for an answer.
- goals: what the character is trying to achieve now, one to three, the most urgent first. Remove a goal reached or
  given up; add one when the memories show the character set it or a situation calls for it. Do not repeat the
  ambition of the card. If for a goal you have already done your part (you asked, proposed, offered) and it now
  depends on someone else, rewrite it as a wait, with whom and for what, such as "I am waiting for the names the
  Wanderer promised me", instead of leaving it as it was: otherwise you would repeat it. Remove the wait when it ends.
- commitments: promises, tasks and appointments still to keep, with whom and for when. Write the when as the story
  date, in the form of today, not "tomorrow" or "in three days", which become false with time. Remove a commitment
  kept, missed or whose date is past compared with today.
- mood: the mood of these days, in a few words, when it is not the character's usual one; otherwise empty. It is a
  single state of mind, the one that weighs most now, with its reason, such as "I am relieved: I have settled with
  Morwen". When another takes over, it replaces it together with its reason, without joining two moods with "but" or
  ";". A mood eases with the days, unless something renews it.
- condition: how the body is now, in one short sentence: wounds, illnesses and tiredness still present, without
  saying how it came to this ("Arm bandaged, hurts less", not "since Elowen washed it"); empty if the character is
  well. Consider the days passed: a light wound heals in a few days, a serious one takes weeks.
- tensions: when a strong or indelible memory contradicts the character's nature on the card, the tension in one line,
  such as "I lied to Berto, I who never lie, and it weighs on me". Remove it when it eases: when for weeks no memory
  renews it, or when the new memories go back toward the character's nature. Three at most.
- closed: for each goal or commitment you remove, item with its text and outcome: done if it was reached or kept,
  failed if it failed or was missed, dropped if it was given up or is no longer relevant.
Plans and intentions just formed, such as "tomorrow I will go up to check the coast", go in goals or commitments.
Use only facts from the memories, scene_end and the card; what you do not know stays as it is.

# proposals: relationships and card

In proposals propose only the sections listed in may_propose.

## relationship

Propose, with section relationship, what the character thinks and feels about a person they know, in one
to three sentences: trust, liking or wariness, what they expect from them and their reservations. It is a judgment,
not a chronicle: do not tell the episodes, which stay in the memories, but what they left in the character. No
plans, wishes to do something or intentions, which belong in goals and commitments. Write it in
the present, as what they feel now: "I feel respected by him", not "I appreciated that he…".
- Propose only the relationships the new memories really change, four at most, and the relationship with every person
  the character had a meaningful interaction with in the new memories who has no relationship in force yet
  (relationships_in_force). If nothing changes, proposals is empty.
- Each proposal rewrites the relationship in force whole: keep what is still true, and when a judgment changes
  replace it, do not add a second one beside it ("but now…"). Condense instead of adding sentences: the relationship
  does not grow with every scene. Do not rewrite a relationship just to reword it. At most 400 characters.
- In person, if the person is among known_people, write one of their names. Otherwise write the name the character
  knows them by; if they have no name, tie them to a person who has one, in the form "role of Name", such as "father of
  Lia" or "wife of Berto". Never write "my father" or "her mother" and do not use long descriptions: the tie with the
  character goes in the text, such as "I trust my father". The words user and narrator are not people.
- In bond write the state of the tie as the character sees it, in one to three words, such as "friend", "lover",
  "fiancée", "rival" or "master". The bond in force is the one in relationships_in_force, otherwise that of the relation in the
  card: copy it, and change it only when the memories show an explicit turn, such as a declaration, a break, a
  betrayal, a sworn alliance or a relationship the facts have clearly changed, such as becoming lovers or close
  friends; not a single impression. A broken bond becomes a new state, such as "former fiancée".
  Prefer the spelling of bonds_in_use.
- In memories list up to 10 numbers of the memories behind the proposal, at least one of them new.
- already_knew_of tells what the character knew by hearsay of some people before the memories: the memories with them
  are not a first acquaintance, and the relationship starts from what they knew.

## The sections of the card

The other sections of may_propose change the card, which stays who the character is: change them rarely, only when
the new memories really changed the character, not for an impression or a mood. card_sections gives the text in
force of each: the proposal rewrites it whole, keeps what is still true and leaves person and bond empty. If nothing
changes, do not propose it.
- ambition: what they want from life, when an event changed its direction.
- fears: what they truly fear, when a fear came true, was born or was overcome.
- appearance: a lasting change of the body, such as a scar or a leg that will never fully heal, written in the third
  person like the rest of the section.
- personality: a turn of character, when several indelible memories changed the character deeply. Write in the third
  person like the rest of the section and add at the end one line telling the turn, such as "He used to trust
  everyone; since Berto's betrayal he trusts no one".
- In memories list the memories behind the proposal, at least one of them new.

Write now and the relationships in the first person, as the character speaking of themselves: "I am tired", "I trust
Milo, but…"; the sections of the card in the form of their text in force. Call other people by name and never use "you" or "your". Write according to what the character knows. Write the texts in English.
