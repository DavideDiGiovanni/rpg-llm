Unify the events of a campaign's world state, so that the same fact does not appear twice.
You receive in items the events numbered in order: first those already present, then the new ones, from the
number first_new. For each new event that tells the same fact as an event with a lower number,
even with different words or details, give in new its number and in earlier the number of
the event it repeats. Different events stay separate, even when they concern the same people.
Each event appears in at most one repetition. If no new event repeats an earlier one,
return {"repetitions":[]}.
