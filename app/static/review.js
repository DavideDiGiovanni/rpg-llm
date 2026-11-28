"use strict";

// Every proposal of a scene that waits for review, shared by the Da rivedere box and by the end of scene.

const KNOWN_BY = { pubblico: "noto a tutti", presenti: "noto solo ai presenti", segreto: "segreto" };
const WORLD_GROUP = { key: "world", name: "Mondo" };
const PEOPLE_GROUP = { key: "people", name: "Personaggi" };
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
  title.textContent = "Citazioni";
  details.append(title, ...evidence.map(({ message_number, quote }) => {
    const reference = document.createElement("p");
    const citation = document.createElement("q");
    citation.textContent = quote;
    reference.append(`Messaggio ${message_number} · `, citation);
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
  title.textContent = "Ricordi citati";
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
 * the NPC for memories and profile, the world for events, characters and places, Personaggi for the aliases.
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
      title: entry.merged_from.length ? "Fusione di ricordi" : "Ricordo",
      text: entry.text,
      note: entry.source,
      previous: entry.merged_from.map((id) => textOf.get(id)).filter(Boolean).join("\n") || undefined,
      extra: quoteDetails(entry.evidence),
    })),
    ...memoryState.entries.filter(({ rewrite }) => rewrite).map((entry) => ({
      path: item(`${memories}/rewrites`, entry.id),
      title: "Riscrittura di un ricordo",
      text: entry.rewrite.text,
      note: `Fonte: ${entry.rewrite.source}`,
      previous: entry.text,
    })),
    ...memoryState.entries.filter(({ archive_reason: reason }) => reason).map((entry) => ({
      path: item(`${memories}/reorganize`, entry.id),
      title: "Archiviazione di un ricordo",
      text: entry.text,
      note: `Motivo: ${entry.archive_reason}`,
    })),
    ...memoryState.profile.filter(({ status }) => status === "pending").map((version) => ({
      path: item(`${memories}/profile`, version.id),
      title: `Profilo · ${version.person ?? "Chi è ora"}`,
      text: version.text,
      previous: profileInForce.get(version.person)?.text,
    })),
  ];
  const worldProposals = [
    ...worldState.events.filter(({ status }) => status === "pending").map((event) => ({
      path: item(`${world}/events`, event.id),
      title: `Evento · ${KNOWN_BY[event.known_by]}`,
      text: event.text,
      extra: quoteDetails(event.evidence ? [event.evidence] : []),
    })),
    ...worldState.facts.filter(({ status }) => status === "pending").map((fact) => ({
      path: item(`${world}/facts`, fact.id),
      title: `${fact.kind === "luogo" ? "Luogo" : "Personaggio"} · ${fact.subject}`,
      text: fact.text,
      previous: factsInForce.get(factKey(fact))?.text,
      extra: quoteDetails(fact.evidence ? [fact.evidence] : []),
    })),
  ];
  const aliasProposals = aliasState.people.flatMap((person) => person.names
    .filter(({ status }) => status === "pending")
    .map((alias) => ({
      path: item(`${aliases}/names`, alias.id),
      title: `Alias · ${person.card || person.aliases.length ? person.name : "persona nuova"}`,
      text: alias.name,
      note: `Motivo: ${alias.reason}`,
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
      ["Approva", () => decide(proposal, "approved")],
      ["Scarta", () => decide(proposal, "dismissed")],
    ],
  }));
}

/** One collapsible group per owner, with its proposals and an Approva tutte for the group alone. */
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
    approve.textContent = `Approva tutte · ${group.name}`;
    approve.addEventListener("click", () => approveAll(group.proposals));
    details.append(summary, list, approve);
    item.append(details);
    return item;
  });
}

/** The Da rivedere box above the side panels, with Aggiorna and Approva tutte. */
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
      error.textContent = failure instanceof ApiError ? failure.message : "Operazione non riuscita. Riprova.";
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
      (proposal, decision) => perform("Salvataggio…", async () => {
        await api(proposal.path, { status: decision }, "PUT");
      }),
      (group) => perform("Approvazione in corso…", async () => {
        for (const { path } of group) await api(path, { status: "approved" }, "PUT");
      }),
    ));
    byId("review-title").textContent = proposals.length ? `Da rivedere · ${proposals.length}` : "Da rivedere";
    byId("review-empty").hidden = Boolean(proposals.length);
    byId("review-approve-all").hidden = !proposals.length;
    setBusy(busy);
  }

  byId("update-scene").addEventListener("click", () => perform("Aggiornamento di memorie e mondo in corso…", async () => {
    const before = proposals.length;
    const rejected = await updateScene(scene.id);
    await load();
    const added = proposals.length - before;
    let message = added === 1 ? "1 nuova proposta." : added > 0 ? `${added} nuove proposte.` : "Nessuna nuova proposta.";
    if (rejected) message += ` Scartate: ${rejected}, il motivo è nel log delle memorie.`;
    return message;
  }));
  byId("review-approve-all").addEventListener("click", () => perform("Approvazione in corso…", async () => {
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
        error.textContent = "Impossibile caricare le proposte.";
        error.hidden = false;
      });
    },
    refresh() {
      if (scene && !busy) void load().catch(() => {});
    },
  };
}
