"use strict";

function setupMemories(onChanged) {
  const status = byId("memory-status");
  const error = byId("memory-error");
  const updateProfile = byId("update-profile");
  const writeProfile = byId("write-profile");
  const editor = byId("profile-editor");
  const editorPerson = byId("profile-person");
  const editorText = byId("profile-text");
  const editorBond = byId("profile-bond");
  const memoryEditor = byId("memory-editor");
  const quoteFields = byId("memory-quote-fields");
  const memoryQuote = byId("memory-quote");
  let editedMemory = null;
  // The narrator reply chosen for a memory added by hand, while the editor adds one.
  let addedReply = null;
  const panel = reviewPanel({
    path: ({ id, character }, part) => sceneMemories(id, character, part),
    key: ({ id, character }) => `${id}:${character}`,
    render,
    updateStatus,
    fallbackError: t("memories.update_failed"),
    onReload: onChanged,
  });

  function updateStatus(view) {
    const approvedCount = view.data?.entries.filter((entry) => entry.status === "approved").length ?? 0;
    updateProfile.disabled = view.busy || !approvedCount;
    writeProfile.disabled = view.busy || !view.data;
    byId("rewrite-memories").disabled = view.busy || !approvedCount;
    byId("reorganize-memories").disabled = view.busy || approvedCount < 2;
    byId("add-memory").disabled = view.busy || !view.data;
    status.textContent = view.message;
    error.textContent = view.error;
    error.hidden = !view.error;
    const panel = byId("character-panel");
    for (const button of panel.querySelectorAll(".character-details button:not(#open-portraits, #edit-character-card)")) {
      button.disabled = view.busy;
    }
  }

  function profileInForce(profile) {
    const inForce = new Map();
    for (const version of profile) {
      if (version.status !== "approved") continue;
      const bond = version.bond || inForce.get(version.person)?.bond || null;
      inForce.set(version.person, { ...version, bond });
    }
    return [...inForce.values()].sort((a, b) => (a.person !== null) - (b.person !== null)
      || (a.person ?? "").localeCompare(b.person ?? "", locale));
  }

  function profileItem(view, version) {
    const memories = view.data.entries.filter((entry) => version.memories.includes(entry.id)).map((entry) => entry.text);
    return panelItem({
      title: version.bond ? `${version.person} (${version.bond})` : version.person,
      text: version.text,
      note: version.origin === "manual" ? t("common.written_by_hand")
        : memories.length ? t("memories.motivated_by", { memories: memories.join("; ") }) : t("memories.proposed_by_model"),
      actions: [[t("common.edit"), () => openEditor(version)], [t("common.undo"), () => undoProfile(view, version)]],
    });
  }

  function renderProfile(view) {
    const inForce = profileInForce(view.data?.profile ?? []);
    fillSection(byId("profile-now"), inForce.filter(({ person }) => person === null)
      .map((version) => profileItem(view, version)));
    fillSection(byId("profile-people"), inForce.filter(({ person }) => person !== null)
      .map((version) => profileItem(view, version)));
  }

  function openEditor(version) {
    editorPerson.value = version?.person ?? "";
    editorText.value = version?.text ?? "";
    editorBond.value = version?.bond ?? "";
    editor.hidden = false;
    editorText.focus();
  }

  /** Open the memory editor on a memory, or empty with the quote fields for one added by hand on a reply. */
  function openMemoryEditor(entry, reply = null) {
    editedMemory = entry;
    addedReply = reply;
    quoteFields.hidden = reply === null;
    memoryQuote.required = reply !== null;
    if (reply !== null) {
      const text = state.scene.messages[reply].content.replace(/\s+/g, " ").trim();
      const limit = memoryQuote.maxLength;
      byId("memory-reply").textContent = t("memories.reply_excerpt", {
        number: reply + 1, text: text.length > limit ? `${text.slice(0, limit)}…` : text,
      });
      memoryQuote.value = "";
    }
    byId("memory-text").value = entry?.text ?? "";
    byId("memory-source").value = entry?.source ?? t("memories.firsthand");
    byId("memory-intensity").value = entry?.intensity ?? "strong";
    memoryEditor.hidden = false;
    memoryEditor.scrollIntoView({ block: "nearest" });
    byId("memory-text").focus();
  }

  function collapsible(label, children) {
    const details = document.createElement("details");
    details.className = "memory-evidence memory-citations";
    const title = document.createElement("summary");
    title.textContent = label;
    details.append(title, ...children);
    return details;
  }

  function citations(entry) {
    return entry.evidence?.length ? collapsible(t("common.citations"), citationLines(entry.evidence)) : null;
  }

  function citationLines(evidence) {
    return evidence.map(({ message_number, quote }) => {
      const reference = document.createElement("p");
      const citation = document.createElement("q");
      citation.textContent = quote;
      reference.append(`${t("common.message", { number: message_number })} · `, citation);
      return reference;
    });
  }

  function mergedSources(view, entry) {
    const sources = view.data.entries.filter(({ id }) => entry.merged_from.includes(id));
    return collapsible(t("memories.original_memories"), sources.flatMap((source) => {
      const original = document.createElement("p");
      original.textContent = source.text;
      return [original, ...citationLines(source.evidence)];
    }));
  }

  function memoryOrigin(view, entry) {
    if (entry.origin === "offscreen") {
      return [t("common.offscreen"), recordedDayLabel(entry)].filter(Boolean).join(" · ");
    }
    if (entry.origin === "merge") return t("memories.merge_of", { count: entry.merged_from.length });
    const references = entry.message_numbers;
    const excerpt = references.length === 1
      ? t("common.message", { number: references[0] })
      : t("memories.messages", { numbers: references.join(", ") });
    const place = entry.session === view.id ? excerpt : t("memories.other_scene", { excerpt: excerpt.toLowerCase() });
    return entry.origin === "manual" ? `${t("memories.origin_manual")} · ${place}` : place;
  }

  function memoryActions(view, entry) {
    if (entry.status === "archived") return [[t("memories.restore"), () => changeMemory(view, entry, "approved")]];
    return [
      entry.pinned
        ? [t("memories.unpin"), () => pinMemory(view, entry, false)]
        : [t("memories.pin"), () => pinMemory(view, entry, true)],
      [t("common.edit"), () => openMemoryEditor(entry)],
      ...(entry.pinned ? [] : [[t("memories.archive"), () => changeMemory(view, entry, "archived")]]),
      [t("common.undo"), () => changeMemory(view, entry, "pending")],
    ];
  }

  function memoryItem(view, entry) {
    const faded = view.data.faded.includes(entry.id) ? ` · ${t("memories.faded")}` : "";
    const marks = entry.edited_by_hand || entry.proposed_text ? ` · ${t("memories.edited_by_hand")}` : "";
    return panelItem({
      text: entry.text,
      note: `${entry.source} · ${intensityLabel(entry)}${faded} · ${memoryOrigin(view, entry)}${marks}`,
      extra: entry.origin === "merge" ? mergedSources(view, entry) : citations(entry),
      actions: memoryActions(view, entry),
    });
  }

  function render(view) {
    const entries = view.data?.entries ?? [];
    const approved = entries.filter(({ status }) => status === "approved");
    const pending = entries.filter(({ status }) => status === "pending");
    fillSection(byId("pending-memories"), proposalItems(
      pending.map((entry) => memoryProposal(entry, entries, view.path)),
      (proposal, decision, reason) => panel.perform(view, t("common.saving"), async () => {
        view.data = await decideProposal(proposal, decision, reason);
        view.message = "";
        onChanged(view.id);
      }),
      async (updated) => {
        if (panel.current() === view) {
          const data = updated ?? await api(view.path());
          if (panel.current() === view) {
            view.data = data;
            render(view);
          }
        }
        onChanged(view.id);
      },
    ));
    fillSection(byId("pinned-memories"), approved.filter(({ pinned }) => pinned).map((entry) => memoryItem(view, entry)));
    fillSection(byId("approved-memories"), approved.filter(({ pinned }) => !pinned).map((entry) => memoryItem(view, entry)));
    byId("memory-empty").hidden = !view.data || Boolean(approved.length || pending.length);
    fillGroup(byId("archived-memories"), entries.filter(({ status }) => status === "archived")
      .map((entry) => memoryItem(view, entry)));
    renderProfile(view);
    updateStatus(view);
  }

  function changeMemory(view, entry, decision) {
    void panel.perform(view, t("common.saving"), async () => {
      const path = view.path(encodeURIComponent(entry.id));
      view.data = await api(path, { status: decision }, "PUT");
      view.message = decision === "archived" ? t("memories.archived")
        : decision === "approved" ? t("memories.restored") : t("memories.approval_undone");
      onChanged(view.id);
    });
  }

  function pinMemory(view, entry, pinned) {
    void panel.perform(view, t("common.saving"), async () => {
      view.data = await api(view.path(`${encodeURIComponent(entry.id)}/pin`), { pinned }, "PUT");
      view.message = t(pinned ? "memories.pinned" : "memories.unpinned");
      onChanged(view.id);
    });
  }

  byId("reorganize-memories").addEventListener("click", () => {
    const view = panel.current();
    if (!view) return;
    void panel.perform(view, t("memories.reorganizing"), async () => {
      const known = new Set(view.data?.entries.map((entry) => entry.id));
      view.data = await withMemoryModel(() => requestJson(view.path("reorganize/analyze"), { method: "POST" }));
      const merges = view.data.entries.filter((entry) => entry.status === "pending" && !known.has(entry.id)).length;
      const archives = view.data.archived ?? 0;
      const rejected = view.data.rejected_proposals ?? 0;
      view.message = merges || archives
        ? t("memories.reorganize_result", { merges, archives })
        : t("memories.already_in_order");
      if (rejected) view.message += ` ${t("common.rejected_proposals", { count: rejected })}`;
      onChanged(view.id);
    });
  });

  byId("rewrite-memories").addEventListener("click", () => {
    const view = panel.current();
    if (!view) return;
    void panel.perform(view, t("memories.rewriting"), async () => {
      view.data = await withMemoryModel(() => requestJson(view.path("rewrites/analyze"), { method: "POST" }));
      const proposed = view.data.entries
        .filter((entry) => entry.status === "pending" && mergeKind(entry) === "review.memory_rewrite").length;
      view.message = proposed === 1 ? t("memories.rewrites.one")
        : proposed ? t("memories.rewrites.other", { count: proposed }) : t("memories.already_clear");
      onChanged(view.id);
    });
  });

  function undoProfile(view, version) {
    void panel.perform(view, t("common.saving"), async () => {
      view.data = await api(view.path(`profile/${encodeURIComponent(version.id)}`), { status: "pending" }, "PUT");
      view.message = t("memories.profile_undone");
      onChanged(view.id);
    });
  }

  updateProfile.addEventListener("click", () => {
    const view = panel.current();
    if (!view) return;
    void panel.perform(view, t("memories.updating_profile"), async () => {
      const known = new Set(view.data?.profile.map((version) => version.id));
      view.data = await withMemoryModel(() => requestJson(view.path("profile/analyze"), { method: "POST" }));
      const added = view.data.profile.filter((version) => !known.has(version.id)).length;
      const rejected = view.data.rejected_proposals ?? 0;
      view.message = added === 1 ? t("memories.profile_proposals.one")
        : added ? t("memories.profile_proposals.other", { count: added }) : t("memories.no_profile_change");
      if (rejected) view.message += ` ${t("common.rejected_proposals", { count: rejected })}`;
      onChanged(view.id);
    });
  });

  byId("cancel-memory").addEventListener("click", () => {
    memoryEditor.hidden = true;
  });
  memoryEditor.addEventListener("submit", (event) => {
    event.preventDefault();
    const view = panel.current();
    const entry = editedMemory;
    const reply = addedReply;
    if (!view || (!entry && reply === null)) return;
    const memory = {
      text: byId("memory-text").value.trim(), source: byId("memory-source").value.trim(),
      intensity: byId("memory-intensity").value,
    };
    void panel.perform(view, t("common.saving"), async () => {
      if (entry) {
        view.data = await api(view.path(`${encodeURIComponent(entry.id)}/text`), memory, "PUT");
      } else {
        view.data = await api(view.path("manual"), { ...memory, message: reply, quote: byId("memory-quote").value.trim() });
      }
      if (panel.current() === view) memoryEditor.hidden = true;
      view.message = t(entry ? "memories.edited" : "memories.added");
      if (!entry || entry.status === "approved") onChanged(view.id);
    });
  });

  byId("add-memory").addEventListener("click", () => {
    const scene = state.scene;
    const character = state.sidebarCharacter;
    if (!scene || !character || busy()) return;
    byId("character-panel").querySelector(".panel-tools").open = false;
    startMessagePick(scene, {
      choosable: (message, index) => livedReply(scene, character, message, index),
      prompt: t("memories.pick_reply", { name: npcLabel(scene, character) }),
      onConfirm: (reply) => openMemoryEditor(null, reply),
    });
  });

  writeProfile.addEventListener("click", () => openEditor(null));
  byId("cancel-profile").addEventListener("click", () => {
    editor.hidden = true;
  });
  editor.addEventListener("submit", (event) => {
    event.preventDefault();
    const view = panel.current();
    if (!view) return;
    void panel.perform(view, t("common.saving"), async () => {
      const person = editorPerson.value.trim() || null;
      const bond = person ? editorBond.value.trim() : "";
      view.data = await api(view.path("profile/manual"), { person, bond, text: editorText.value.trim() });
      if (panel.current() === view) editor.hidden = true;
      view.message = t("memories.profile_updated");
      onChanged(view.id);
    });
  });


  /** Show the scene's panel; a refresh after a change elsewhere keeps the editors open. */
  return (scene, character, { refresh = false, analysis = null } = {}) => {
    if (!refresh) {
      editor.hidden = true;
      memoryEditor.hidden = true;
    }
    panel.open({ id: scene.id, character }, t("memories.loading"), analysis);
  };
}
