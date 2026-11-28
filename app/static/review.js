"use strict";

// Every proposal of a scene that waits for review, shared by the To review box and by the end of scene.

const KNOWN_BY = Object.fromEntries(["pubblico", "presenti", "segreto"].map((code) => [code, t(`known_by.${code}`)]));
const WORLD_GROUP = { key: "world", name: t("common.world") };
const PEOPLE_GROUP = { key: "people", name: t("common.characters") };
// The review groups the player has collapsed, kept while the lists are rebuilt.
const collapsedGroups = new Set();

function sceneApi(sceneId, part) {
  return `/api/sessions/${encodeURIComponent(sceneId)}/${part}`;
}

function quoteDetails(evidence) {
  if (!evidence?.length) return null;
  const details = document.createElement("details");
  details.className = "memory-evidence memory-citations";
  const title = document.createElement("summary");
  title.textContent = t("common.citations");
  details.append(title, ...evidence.map(({ message_number, quote }) => {
    const reference = document.createElement("p");
    const citation = document.createElement("q");
    citation.textContent = quote;
    reference.append(`${t("common.message", { number: message_number })} · `, citation);
    return reference;
  }));
  return details;
}

function aliasesPath(campaignId) {
  return `/api/campaigns/${encodeURIComponent(campaignId)}/aliases`;
}

function citedMemories(memories) {
  if (!memories?.length) return null;
  const details = document.createElement("details");
  details.className = "memory-evidence memory-citations";
  const title = document.createElement("summary");
  title.textContent = t("review.cited_memories");
  details.append(title, ...memories.map((text) => {
    const memory = document.createElement("p");
    memory.textContent = text;
    return memory;
  }));
  return details;
}

function inForce(versions, key) {
  const current = new Map();
  for (const version of versions) {
    if (version.status === "approved") current.set(key(version), version);
  }
  return current;
}

/**
 * The pending proposals of a scene, each with the path that approves or dismisses it and the group of its owner:
 * the NPC for memories and profile, the world for events, characters and places, Characters for the aliases.
 */
async function pendingProposals(scene, npc) {
  const memories = sceneApi(scene.id, "memories");
  const world = sceneApi(scene.id, "world");
  const aliases = aliasesPath(scene.campaign);
  const portraits = galleryPath(scene.world, "characters", npc.id);
  const [memoryState, worldState, aliasState, gallery] = await Promise.all([
    api(memories), api(world), api(aliases), api(portraits).catch(() => null),
  ]);
  const item = (path, id) => `${path}/${encodeURIComponent(id)}`;
  const profileInForce = inForce(memoryState.profile, (version) => version.person);
  const factKey = (fact) => `${fact.kind}|${fact.subject.toLowerCase()}`;
  const factsInForce = inForce(worldState.facts, factKey);
  const thumbnail = gallery?.primary ? `${portraits}/${encodeURIComponent(gallery.primary)}/thumbnail` : null;
  const npcGroup = { key: `npc:${npc.id}`, name: npc.name, thumbnail };
  const textOf = new Map(memoryState.entries.map((entry) => [entry.id, entry.text]));
  const memoryProposals = [
    ...memoryState.entries.filter(({ status }) => status === "pending").map((entry) => ({
      path: item(memories, entry.id),
      title: t(entry.merged_from.length ? "review.memory_merge" : "common.memory"),
      text: entry.text,
      note: entry.source,
      previous: entry.merged_from.map((id) => textOf.get(id)).filter(Boolean).join("\n") || undefined,
      extra: quoteDetails(entry.evidence),
    })),
    ...memoryState.entries.filter(({ rewrite }) => rewrite).map((entry) => ({
      path: item(`${memories}/rewrites`, entry.id),
      title: t("review.memory_rewrite"),
      text: entry.rewrite.text,
      note: t("review.source", { source: entry.rewrite.source }),
      previous: entry.text,
    })),
    ...memoryState.entries.filter(({ archive_reason: reason }) => reason).map((entry) => ({
      path: item(`${memories}/reorganize`, entry.id),
      title: t("review.memory_archiving"),
      text: entry.text,
      note: t("review.reason", { reason: entry.archive_reason }),
    })),
    ...memoryState.profile.filter(({ status }) => status === "pending").map((version) => ({
      path: item(`${memories}/profile`, version.id),
      title: t("review.profile", { person: version.person ?? t("common.who_now") }),
      text: version.text,
      previous: profileInForce.get(version.person)?.text,
    })),
  ];
  const worldProposals = [
    ...worldState.events.filter(({ status }) => status === "pending").map((event) => ({
      path: item(`${world}/events`, event.id),
      title: t("review.event", { known_by: KNOWN_BY[event.known_by] }),
      text: event.text,
      extra: quoteDetails(event.evidence ? [event.evidence] : []),
    })),
    ...worldState.facts.filter(({ status }) => status === "pending").map((fact) => ({
      path: item(`${world}/facts`, fact.id),
      title: `${t(fact.kind === "luogo" ? "common.location" : "common.character")} · ${fact.subject}`,
      text: fact.text,
      previous: factsInForce.get(factKey(fact))?.text,
      extra: quoteDetails(fact.evidence ? [fact.evidence] : []),
    })),
  ];
  const aliasProposals = aliasState.people.flatMap((person) => person.names
    .filter(({ status }) => status === "pending")
    .map((alias) => ({
      path: item(`${aliases}/names`, alias.id),
      title: t("review.alias", { name: person.card || person.aliases.length ? person.name : t("review.new_person") }),
      text: alias.name,
      note: t("review.reason", { reason: alias.reason }),
      extra: citedMemories(alias.memories),
    })));
  return [
    ...memoryProposals.map((proposal) => ({ ...proposal, group: npcGroup })),
    ...worldProposals.map((proposal) => ({ ...proposal, group: WORLD_GROUP })),
    ...aliasProposals.map((proposal) => ({ ...proposal, group: PEOPLE_GROUP })),
  ];
}

/** Analyze the turns not yet reviewed, first for the NPC's memories and then for the world. */
async function updateScene(sceneId) {
  const memories = await requestJson(`${sceneApi(sceneId, "memories")}/analyze`, { method: "POST" });
  const world = await requestJson(`${sceneApi(sceneId, "world")}/analyze`, { method: "POST" });
  return (memories.rejected_proposals ?? 0) + (world.rejected_proposals ?? 0);
}

function proposalItems(proposals, decide) {
  return proposals.map((proposal) => reviewItem({
    ...proposal,
    decisions: [
      [t("common.approve"), () => decide(proposal, "approved")],
      [t("common.dismiss"), () => decide(proposal, "dismissed")],
    ],
  }));
}

/** One collapsible group per owner, with its proposals and an Approve all for the group alone. */
function proposalGroups(proposals, decide, approveAll) {
  const groups = new Map();
  for (const proposal of proposals) {
    if (!groups.has(proposal.group.key)) groups.set(proposal.group.key, { ...proposal.group, proposals: [] });
    groups.get(proposal.group.key).proposals.push(proposal);
  }
  return [...groups.values()].map((group) => {
    const item = document.createElement("li");
    item.className = "review-group";
    const details = document.createElement("details");
    details.open = !collapsedGroups.has(group.key);
    details.addEventListener("toggle", () => {
      if (details.open) collapsedGroups.delete(group.key);
      else collapsedGroups.add(group.key);
    });
    const summary = document.createElement("summary");
    if (group.thumbnail) {
      const thumb = document.createElement("img");
      thumb.className = "character-thumb";
      thumb.src = group.thumbnail;
      thumb.alt = "";
      summary.append(thumb);
    }
    const name = document.createElement("span");
    name.textContent = group.name;
    const count = document.createElement("span");
    count.className = "review-group-count";
    count.textContent = group.proposals.length;
    summary.append(name, count);
    const list = document.createElement("ul");
    list.className = "memory-list";
    list.replaceChildren(...proposalItems(group.proposals, decide));
    const approve = document.createElement("button");
    approve.type = "button";
    approve.className = "secondary";
    approve.textContent = t("review.approve_group", { name: group.name });
    approve.addEventListener("click", () => approveAll(group.proposals));
    details.append(summary, list, approve);
    item.append(details);
    return item;
  });
}

/** The To review box above the side panels, with Update and Approve all. */
function setupReview(onChanged, npcOf) {
  const box = byId("review-box");
  const list = byId("review-list");
  const status = byId("review-status");
  const error = byId("review-error");
  let scene = null;
  let busy = false;
  let proposals = [];

  function setBusy(value) {
    busy = value;
    for (const button of box.querySelectorAll("button")) button.disabled = value;
  }

  async function perform(message, action) {
    if (busy || !scene) return;
    const sceneId = scene.id;
    setBusy(true);
    status.textContent = message;
    error.hidden = true;
    try {
      const done = await action();
      if (scene?.id === sceneId) status.textContent = done ?? "";
    } catch (failure) {
      status.textContent = "";
      error.textContent = failure instanceof ApiError ? failure.message : t("common.failed_retry");
      error.hidden = false;
    } finally {
      setBusy(false);
      if (scene?.id === sceneId) {
        await load().catch(() => {});
        onChanged(sceneId);
      }
    }
  }

  async function load() {
    const sceneId = scene.id;
    const loaded = await pendingProposals(scene, npcOf(scene));
    if (scene?.id !== sceneId) return;
    proposals = loaded;
    list.replaceChildren(...proposalGroups(
      proposals,
      (proposal, decision) => perform(t("common.saving"), async () => {
        await api(proposal.path, { status: decision }, "PUT");
      }),
      (group) => perform(t("common.approving"), async () => {
        for (const { path } of group) await api(path, { status: "approved" }, "PUT");
      }),
    ));
    byId("review-title").textContent = proposals.length
      ? t("review.title_count", { count: proposals.length })
      : t("review.title");
    byId("review-empty").hidden = Boolean(proposals.length);
    byId("review-approve-all").hidden = !proposals.length;
    setBusy(busy);
  }

  byId("update-scene").addEventListener("click", () => perform(t("review.updating"), async () => {
    const before = proposals.length;
    const rejected = await updateScene(scene.id);
    await load();
    const added = proposals.length - before;
    let message = added === 1 ? t("review.new_proposals.one")
      : added > 0 ? t("review.new_proposals.other", { count: added }) : t("review.no_new_proposals");
    if (rejected) message += ` ${t("common.rejected_proposals", { count: rejected })}`;
    return message;
  }));
  byId("review-approve-all").addEventListener("click", () => perform(t("common.approving"), async () => {
    for (const { path } of proposals) await api(path, { status: "approved" }, "PUT");
  }));

  return {
    show(current) {
      if (scene?.id !== current.id) {
        status.textContent = "";
        error.hidden = true;
      }
      scene = current;
      box.hidden = false;
      void load().catch(() => {
        error.textContent = t("review.load_failed");
        error.hidden = false;
      });
    },
    refresh() {
      if (scene && !busy) void load().catch(() => {});
    },
  };
}
