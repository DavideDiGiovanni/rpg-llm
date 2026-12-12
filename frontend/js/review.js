"use strict";

// Every proposal of a scene that waits for review, shared by the pending proposals box and by the end of scene.

const KNOWN_BY = Object.fromEntries(["loud", "public", "present", "secret"].map((code) => [code, t(`known_by.${code}`)]));
const WORLD_GROUP = { key: "world", name: t("common.world") };
const PEOPLE_GROUP = { key: "people", name: t("common.characters") };
// How often the pending proposals box looks again at the analyses queued by Save and continue.
const DEFERRED_POLL_MS = 4000;
// The review groups the player has collapsed, kept while the lists are rebuilt.
const collapsedGroups = new Set();
const DISMISS_REASONS = ["wrong_fact", "not_witnessed", "duplicate", "trivial", "wording"];

/** Whether the player collects memory training data, which changes how memory proposals are reviewed. */
function collectingData() {
  return Boolean(state.library?.memory_data_collection);
}

function sceneApi(sceneId, part) {
  return `/api/sessions/${encodeURIComponent(sceneId)}/${part}`;
}

function forCharacter(path, character) {
  return `${path}?${new URLSearchParams({ character })}`;
}

function sceneMemories(sceneId, character, part = "") {
  return forCharacter(sceneApi(sceneId, part ? `memories/${part}` : "memories"), character);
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

/** The title key of a memory proposal: a new memory, a clearer wording of one memory, or a merge of several. */
function mergeKind(entry) {
  if (!entry.merged_from.length) return "common.memory";
  return entry.origin === "merge" && entry.merged_from.length === 1 ? "review.memory_rewrite" : "review.memory_merge";
}

/** The translated intensity of a memory, which says how long it stays in the narrator's context. */
function intensityLabel(entry) {
  return t(`memories.intensity_${entry.intensity}`);
}

/**
 * The note naming the heuristic check a proposal failed: shown while collecting training data, and always for
 * first-person memories, whose checks warn instead of discarding.
 */
function flagNote(entry) {
  const collecting = collectingData();
  if (!entry.flagged_by || !(collecting || entry.voice === "first")) return null;
  const note = document.createElement("p");
  note.className = "memory-evidence review-flag";
  note.textContent = t(collecting ? "review.flagged" : "review.warning", { check: t(`review.check.${entry.flagged_by}`) });
  return note;
}

function memoryProposal(entry, entries, path) {
  const extra = document.createDocumentFragment();
  extra.append(...[flagNote(entry), quoteDetails(entry.evidence)].filter(Boolean));
  const id = encodeURIComponent(entry.id);
  return {
    path: path(id),
    title: t(mergeKind(entry)),
    text: entry.text,
    memory: { source: entry.source, intensity: entry.intensity },
    edited: entry.edited_by_hand,
    editor: { min: 8, max: 500, path: path(`${id}/text`), method: "PUT" },
    previous: entry.merged_from.map((id) => entries.find((source) => source.id === id)?.text)
      .filter(Boolean).join("\n") || undefined,
    extra,
    onlyPending: true,
    fromAnalysis: entry.origin === "scene",
  };
}

function decideProposal({ path, onlyPending, editor, memory, text, kind }, status, reason = null) {
  const body = onlyPending ? { status, only_pending: true } : { status };
  if (editor && (kind !== "profile" || status === "approved")) {
    if (memory) body.expected = { text, ...memory };
    else body.expected_text = text;
  }
  return api(path, reason ? { ...body, reason } : body, "PUT");
}

async function pendingNpcProposals(scene, character) {
  const memories = (part) => sceneMemories(scene.id, character, part);
  const portraits = castGalleryPath(scene.world, scene.campaign, "characters", character);
  const [memoryState, gallery] = await Promise.all([
    api(memories()), api(portraits).catch(() => null),
  ]);
  const profileInForce = inForce(memoryState.profile, (version) => version.person);
  const memoryTexts = new Map(memoryState.entries.map((entry) => [entry.id, entry.text]));
  const thumbnail = gallery?.primary ? `${portraits}/${encodeURIComponent(gallery.primary)}/thumbnail` : null;
  const group = { key: `npc:${character}`, name: npcLabel(scene, character), thumbnail };
  const proposals = [
    ...memoryState.entries.filter(({ status }) => status === "pending").map((entry) => ({
      ...memoryProposal(entry, memoryState.entries, memories),
      group,
    })),
    ...memoryState.profile.filter(({ status }) => status === "pending").map((version) => ({
      group,
      kind: "profile",
      path: memories(`profile/${encodeURIComponent(version.id)}`),
      title: version.section === "relationship"
        ? t("review.profile", { person: version.person ?? t("common.who_now") })
        : t("review.card_change", { section: t(`card.${version.section}`) }),
      text: version.text,
      edited: Boolean(version.proposed_text),
      editor: { min: 20, max: 1000 },
      relationship: version.person === null ? null : { bond: version.bond ?? "", before: version.bond_before ?? "" },
      previous: version.section === "relationship" ? profileInForce.get(version.person)?.text : version.text_before,
      extra: citedMemories(version.memories.map((id) => memoryTexts.get(id)).filter(Boolean)),
    })),
  ];
  return { character, proposals, canProposeProfile: memoryState.entries.some(({ status }) => status === "approved") };
}

/** The scene's pending proposals, grouped by the owner of the memories, world facts, or aliases. */
async function pendingProposals(scene) {
  const world = sceneApi(scene.id, "world");
  const aliases = aliasesPath(scene.campaign);
  const [npcs, worldState, aliasState] = await Promise.all([
    Promise.all(sceneCharacters(scene).map((character) => pendingNpcProposals(scene, character))), api(world), api(aliases),
  ]);
  const item = (path, id) => `${path}/${encodeURIComponent(id)}`;
  const factKey = (fact) => `${fact.kind}|${fact.subject.toLowerCase()}`;
  const factsInForce = inForce(worldState.facts, factKey);
  const worldProposals = [
    ...worldState.events.filter(({ status }) => status === "pending").map((event) => ({
      path: item(`${world}/events`, event.id),
      title: t("review.event", { known_by: KNOWN_BY[event.known_by] }),
      text: event.text,
      edited: Boolean(event.proposed_text),
      editor: { min: 8, max: 500 },
      extra: quoteDetails(event.evidence ? [event.evidence] : []),
    })),
    ...worldState.facts.filter(({ status }) => status === "pending").map((fact) => ({
      path: item(`${world}/facts`, fact.id),
      title: `${t(fact.kind === "location" ? "common.location" : "common.character")} · ${fact.subject}`,
      text: fact.text,
      edited: Boolean(fact.proposed_text),
      editor: { min: 8, max: 800 },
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
  return {
    proposals: [
      ...npcs.flatMap(({ proposals }) => proposals),
      ...worldProposals.map((proposal) => ({ ...proposal, group: WORLD_GROUP })),
      ...aliasProposals.map((proposal) => ({ ...proposal, group: PEOPLE_GROUP })),
    ],
    profileCandidates: npcs.filter(({ canProposeProfile }) => canProposeProfile).map(({ character }) => character),
  };
}

/** The scenes closed with Save and continue whose analyses are queued, running, or have proposals left. */
function deferredScenes(scene) {
  if (!scene.campaign) return Promise.resolve([]);
  return api(`/api/campaigns/${encodeURIComponent(scene.campaign)}/deferred`).catch(() => []);
}

/** The pending proposals of the characters of those scenes who are not in this one, from their latest scene. */
async function previousSceneProposals(scene, deferred) {
  const present = new Set(sceneCharacters(scene));
  const owners = new Map();
  for (const { scene: id, characters } of deferred) {
    for (const character of characters) if (!present.has(character)) owners.set(character, id);
  }
  const groups = await Promise.all([...owners].map(([character, id]) =>
    pendingNpcProposals({ ...scene, id }, character).catch(() => ({ proposals: [] }))));
  return groups.flatMap(({ proposals }) => proposals.map((proposal) => ({
    ...proposal, group: { ...proposal.group, name: t("review.previous_scene", { name: proposal.group.name }) },
  })));
}

/** Run analyses serially, keeping progress even if one fails. */
async function analyzeReviewPaths(paths) {
  let rejected = 0;
  let failure = null;
  for (const path of paths) {
    try {
      const result = await requestJson(path, { method: "POST" });
      rejected += result.rejected_proposals ?? 0;
    } catch (error) {
      failure ??= error;
    }
  }
  if (failure) throw failure;
  return rejected;
}

/** Analyze the turns not yet reviewed for each NPC, then analyze the world once. */
function updateScene(scene) {
  return analyzeReviewPaths([
    ...sceneCharacters(scene).map((character) => sceneMemories(scene.id, character, "analyze")),
    sceneApi(scene.id, "world/analyze"),
  ]);
}

function editProposal(proposal, onSaved, reload) {
  const dialog = byId("proposal-editor-dialog");
  const form = byId("proposal-editor-form");
  const field = byId("proposal-editor-text");
  const source = byId("proposal-editor-source");
  const intensity = byId("proposal-editor-intensity");
  const error = byId("proposal-editor-error");
  const save = byId("proposal-editor-save");
  const cancel = byId("proposal-editor-cancel");
  const bond = byId("proposal-editor-bond");
  const { editor, memory, relationship } = proposal;
  const inputs = [field, ...(memory ? [source, intensity] : []), ...(relationship ? [bond] : [])];
  byId("proposal-editor-label").textContent = proposal.title;
  byId("proposal-editor-memory").hidden = !memory;
  byId("proposal-editor-relationship").hidden = !relationship;
  bond.value = relationship?.bond ?? "";
  source.disabled = intensity.disabled = !memory;
  source.value = memory?.source ?? "";
  if (memory) intensity.value = memory.intensity;
  field.minLength = editor.min;
  field.maxLength = editor.max;
  field.value = proposal.text;
  const initialText = field.value;
  const initialSource = source.value;
  for (const input of [field, source]) {
    input.setCustomValidity("");
    input.oninput = () => input.setCustomValidity("");
  }
  error.hidden = true;
  cancel.onclick = () => dialog.close();
  dialog.oncancel = (event) => {
    if (save.disabled) event.preventDefault();
  };
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (save.disabled) return;
    for (const input of memory ? [field, source] : [field]) {
      if (input.value.trim().length < input.minLength) {
        input.setCustomValidity(t("review.text_too_short", { count: input.minLength }));
        input.reportValidity();
        return;
      }
    }
    const body = { text: field.value === initialText ? proposal.text : field.value.trim() };
    if (memory) {
      Object.assign(body, {
        source: source.value === initialSource ? memory.source : source.value.trim(),
        intensity: intensity.value,
        only_pending: true,
        expected: { text: proposal.text, ...memory },
      });
    } else if (proposal.kind !== "profile") {
      body.expected_text = proposal.text;
    }
    if (relationship) body.bond = bond.value.trim();
    error.hidden = true;
    for (const input of [...inputs, save, cancel]) input.disabled = true;
    save.textContent = t("common.saving");
    try {
      const result = await api(editor.path ?? proposal.path, body, editor.method ?? "PATCH");
      await onSaved(body, result);
      dialog.close();
    } catch (failure) {
      error.textContent = failure instanceof ApiError ? failure.message : t("common.failed_retry");
      error.hidden = false;
      if (failure instanceof ApiError && [404, 409].includes(failure.status)) void reload().catch(() => {});
    } finally {
      for (const input of [...inputs, save, cancel]) input.disabled = false;
      save.textContent = t("common.save");
    }
  };
  dialog.showModal();
}

/** The bond of a relationship proposal, and the one it replaces when it changes. */
function bondNote(relationship) {
  if (!relationship?.bond) return null;
  const { bond, before } = relationship;
  return before && before.toLocaleLowerCase() !== bond.toLocaleLowerCase()
    ? t("review.bond_changed", { before, after: bond }) : t("review.bond", { bond });
}

function proposalItem(proposal, decide, reload) {
  const edit = () => editProposal(proposal, async ({ text, source, intensity, bond }, result) => {
    const { memory, relationship } = proposal;
    const changed = text !== proposal.text || (memory && (source !== memory.source || intensity !== memory.intensity))
      || (relationship && bond !== relationship.bond);
    if (changed) proposal.edited = true;
    proposal.text = text;
    if (relationship) relationship.bond = bond;
    if (memory) Object.assign(memory, { source, intensity });
    item.replaceWith(proposalItem(proposal, decide, reload));
    await reload(result).catch(() => {});
  }, reload);
  const note = [
    proposal.memory ? `${proposal.memory.source} · ${intensityLabel(proposal.memory)}` : proposal.note,
    bondNote(proposal.relationship),
    proposal.edited ? t("memories.edited_by_hand") : null,
  ].filter(Boolean).join(" · ");
  const item = reviewItem({
    ...proposal,
    note,
    extra: proposal.extra?.cloneNode(true),
    decisions: [
      [t("common.approve"), () => decide(proposal, "approved")],
      ...(proposal.editor ? [[t("common.edit"), edit]] : []),
      [t("common.dismiss"), proposal.fromAnalysis && collectingData()
        ? Object.assign([
          ...DISMISS_REASONS.map((reason) => [t(`review.dismiss_reason.${reason}`), () => decide(proposal, "dismissed", reason)]),
          [t("review.dismiss_reason.none"), () => decide(proposal, "dismissed")],
        ], { question: t("review.dismiss_reason.question") })
        : () => decide(proposal, "dismissed")],
    ],
  });
  return item;
}

function proposalItems(proposals, decide, reload) {
  return proposals.map((proposal) => proposalItem(proposal, decide, reload));
}

/** One collapsible group per owner, with its proposals and an Approve all for the group alone. */
function proposalGroups(proposals, decide, approveAll, reload) {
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
    list.replaceChildren(...proposalItems(group.proposals, decide, reload));
    const approve = document.createElement("button");
    approve.type = "button";
    approve.className = "secondary";
    approve.textContent = t("review.approve_group", { name: group.name });
    approve.addEventListener("click", () => approveAll(group.proposals));
    approve.hidden = collectingData() && group.key.startsWith("npc:");
    details.append(summary, list, approve);
    item.append(details);
    return item;
  });
}

/** The pending proposals box above the side panels, with Update and Approve all. */
function setupReview(onChanged) {
  const box = byId("review-box");
  const list = byId("review-list");
  const status = byId("review-status");
  const error = byId("review-error");
  let scene = null;
  let busy = false;
  let proposals = [];
  let latestLoad = 0;
  let deferredTimer = null;
  let deferredRunning = false;

  function setBusy(value) {
    busy = value;
    for (const button of box.querySelectorAll("button:not(#review-toggle)")) button.disabled = value;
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
      if (scene?.id !== sceneId) return;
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

  /** Show how the queued analyses go, and look again in a few seconds while they run. */
  function showDeferred(deferred) {
    const running = deferred.find(({ finished, error }) => !finished && !error);
    const failed = deferred.find(({ error }) => error);
    const line = byId("review-deferred");
    line.textContent = failed ? t("review.deferred_error", { error: failed.error })
      : running ? t("review.deferred_progress", { done: running.done, total: running.total }) : "";
    line.hidden = !line.textContent;
    byId("review-deferred-retry").hidden = !failed;
    clearTimeout(deferredTimer);
    if (running) deferredTimer = setTimeout(() => (busy ? null : load().catch(() => {})), DEFERRED_POLL_MS);
    // The side panels show the memories and the world the queue has just analyzed.
    if (deferredRunning && !running) onChanged(scene.id);
    deferredRunning = Boolean(running);
  }

  async function load() {
    const request = ++latestLoad;
    const [{ proposals: loaded }, deferred] = await Promise.all([pendingProposals(scene), deferredScenes(scene)]);
    const previous = await previousSceneProposals(scene, deferred);
    if (request !== latestLoad) return;
    proposals = [...loaded, ...previous];
    showDeferred(deferred);
    list.replaceChildren(...proposalGroups(
      proposals,
      (proposal, decision, reason) => perform(t("common.saving"), async () => {
        await decideProposal(proposal, decision, reason);
      }),
      (group) => perform(t("common.approving"), async () => {
        for (const proposal of group) await decideProposal(proposal, "approved");
      }),
      async () => {
        onChanged(scene.id);
        await load();
      },
    ));
    byId("review-title").textContent = proposals.length
      ? t("review.title_count", { count: proposals.length })
      : t("review.title");
    byId("review-empty").hidden = Boolean(proposals.length);
    byId("review-approve-all").hidden = !proposals.length || collectingData();
    setBusy(busy);
  }

  byId("update-scene").addEventListener("click", () => perform(t("review.updating"), async () => {
    const before = proposals.length;
    const rejected = await withMemoryModel(() => updateScene(scene));
    await load();
    const added = proposals.length - before;
    let message = added === 1 ? t("review.new_proposals.one")
      : added > 0 ? t("review.new_proposals.other", { count: added }) : t("review.no_new_proposals");
    if (rejected) message += ` ${t("common.rejected_proposals", { count: rejected })}`;
    return message;
  }));
  // Only narrow screens show the button and hide the proposals of a collapsed box.
  byId("review-toggle").addEventListener("click", (event) => {
    const collapsed = box.classList.toggle("collapsed");
    event.currentTarget.setAttribute("aria-expanded", String(!collapsed));
  });
  byId("review-deferred-retry").addEventListener("click", () => perform(t("common.saving"), async () => {
    await api(`/api/campaigns/${encodeURIComponent(scene.campaign)}/deferred/retry`, {});
  }));
  byId("review-approve-all").addEventListener("click", () => perform(t("common.approving"), async () => {
    for (const proposal of proposals) await decideProposal(proposal, "approved");
  }));

  return {
    show(current) {
      if (scene?.id !== current.id) {
        clearTimeout(deferredTimer);
        deferredRunning = false;
        status.textContent = "";
        error.hidden = true;
        proposals = [];
        list.replaceChildren();
        byId("review-title").textContent = t("review.title");
        byId("review-empty").hidden = true;
        byId("review-approve-all").hidden = true;
      }
      scene = current;
      box.hidden = false;
      void load().catch(() => {
        if (scene !== current) return;
        error.textContent = t("review.load_failed");
        error.hidden = false;
      });
    },
    refresh() {
      if (scene && !busy) void load().catch(() => {});
    },
  };
}
