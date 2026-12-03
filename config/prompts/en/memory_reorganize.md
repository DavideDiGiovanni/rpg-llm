Reorganize the memories of the NPC given in npc, so that they stay few and clear in a long campaign.
You receive in memories the approved memories, numbered from the oldest to the most recent, each with its source.
Propose two kinds of changes:
- merges: two or three memories describing the same episode or the same fact become a single
  memory. The merged text keeps all the facts and names of the original memories and adds nothing, in at most
  500 characters: if that is not enough, drop the minor details or do not merge those memories. The source
  joins the original sources, for example "experienced firsthand and told by Berto".
- archives: a memory superseded by a more recent one, for example a position or an agreement that
  a later memory changes. Give the reason in reason, in one sentence. Light memories fade on their own
  over time: do not archive them just because they are not very important.
Each memory gives its intensity. Each memory appears in at most one proposal. If the memories are already in
order, return {"merges":[],"archives":[]}.
