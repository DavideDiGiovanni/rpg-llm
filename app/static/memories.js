"use strict";

function setupMemories(onChanged) {
  const status = byId("memory-status");
  const error = byId("memory-error");
  const updateProfile = byId("update-profile");
  const writeProfile = byId("write-profile");
  const editor = byId("profile-editor");
  const editorPerson = byId("profile-person");
  const editorText = byId("profile-text");
  const memoryEditor = byId("memory-editor");
  let editedMemory = null;
  const panel = reviewPanel({
    path: (scene) => `/api/sessions/${encodeURIComponent(scene.id)}/memories`,
    render,
    updateStatus,
    fallbackError: "Impossibile aggiornare le memorie. Riprova.",
    onReload: onChanged,
  });

  function updateStatus(view) {
    const approvedCount = view.data?.entries.filter((entry) => entry.status === "approved").length ?? 0;
    updateProfile.disabled = view.busy || !approvedCount;
    writeProfile.disabled = view.busy || !view.data;
    byId("rewrite-memories").disabled = view.busy || !approvedCount;
    byId("reorganize-memories").disabled = view.busy || approvedCount < 2;
    status.textContent = view.message;
    error.textContent = view.error;
    error.hidden = !view.error;
    const panel = byId("character-panel");
    for (const button of panel.querySelectorAll(".character-details button:not(#open-portraits)")) {
      button.disabled = view.busy;
    }
  }

  function profileInForce(profile) {
    const inForce = new Map();
    for (const version of profile) {
      if (version.status === "approved") inForce.set(version.person, version);
    }
    return [...inForce.values()].sort((a, b) => (a.person !== null) - (b.person !== null)
      || (a.person ?? "").localeCompare(b.person ?? "", "it"));
  }

  function profileItem(view, version) {
    const memories = view.data.entries.filter((entry) => version.memories.includes(entry.id)).map((entry) => entry.text);
    return panelItem({
      title: version.person,
      text: version.text,
      note: version.origin === "manual" ? "Scritto a mano"
        : memories.length ? `Motivato da: ${memories.join("; ")}` : "Proposto dal modello",
      actions: [["Modifica", () => openEditor(version)], ["Annulla", () => undoProfile(view, version)]],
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
    editor.hidden = false;
    editorText.focus();
  }

  function openMemoryEditor(entry) {
    editedMemory = entry;
    byId("memory-text").value = entry.text;
    byId("memory-source").value = entry.source;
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
    return entry.evidence?.length ? collapsible("Citazioni", citationLines(entry.evidence)) : null;
  }

  function citationLines(evidence) {
    return evidence.map(({ message_number, quote }) => {
      const reference = document.createElement("p");
      const citation = document.createElement("q");
      citation.textContent = quote;
      reference.append(`Messaggio ${message_number} · `, citation);
      return reference;
    });
  }

  function mergedSources(view, entry) {
    const sources = view.data.entries.filter(({ id }) => entry.merged_from.includes(id));
    return collapsible("Ricordi d'origine", sources.flatMap((source) => {
      const original = document.createElement("p");
      original.textContent = source.text;
      return [original, ...citationLines(source.evidence)];
    }));
  }

  function memoryOrigin(view, entry) {
    if (entry.origin === "offscreen") {
      return ["Fuori scena", recordedDayLabel(entry)].filter(Boolean).join(" · ");
    }
    if (entry.origin === "merge") return `Fusione di ${entry.merged_from.length} ricordi`;
    const references = entry.message_numbers;
    const excerpt = references.length === 1 ? `Messaggio ${references[0]}` : `Messaggi ${references.join(", ")}`;
    return entry.session === view.id ? excerpt : `Altra scena, ${excerpt.toLowerCase()}`;
  }

  function memoryActions(view, entry) {
    if (entry.status === "archived") return [["Ripristina", () => changeMemory(view, entry, "approved")]];
    return [
      entry.pinned ? ["Sblocca", () => pinMemory(view, entry, false)] : ["Fissa", () => pinMemory(view, entry, true)],
      ["Modifica", () => openMemoryEditor(entry)],
      ...(entry.pinned ? [] : [["Archivia", () => changeMemory(view, entry, "archived")]]),
      ["Annulla", () => changeMemory(view, entry, "pending")],
    ];
  }

  function memoryItem(view, entry) {
    const marks = `${entry.proposed_text ? " · modificato a mano" : ""}`;
    return panelItem({
      text: entry.text,
      note: `${entry.source} · ${memoryOrigin(view, entry)}${marks}`,
      extra: entry.origin === "merge" ? mergedSources(view, entry) : citations(entry),
      actions: memoryActions(view, entry),
    });
  }

  function render(view) {
    const entries = view.data?.entries ?? [];
    const approved = entries.filter(({ status }) => status === "approved");
    fillSection(byId("pinned-memories"), approved.filter(({ pinned }) => pinned).map((entry) => memoryItem(view, entry)));
    fillSection(byId("approved-memories"), approved.filter(({ pinned }) => !pinned).map((entry) => memoryItem(view, entry)));
    byId("memory-empty").hidden = !view.data || Boolean(approved.length);
    fillGroup(byId("archived-memories"), entries.filter(({ status }) => status === "archived")
      .map((entry) => memoryItem(view, entry)));
    renderProfile(view);
    updateStatus(view);
  }

  function changeMemory(view, entry, decision) {
    void panel.perform(view, "Salvataggio…", async () => {
      const path = `${view.path}/${encodeURIComponent(entry.id)}`;
      view.data = await api(path, { status: decision }, "PUT");
      view.message = decision === "archived" ? "Ricordo archiviato."
        : decision === "approved" ? "Ricordo ripristinato." : "Approvazione annullata: il ricordo torna in Da rivedere.";
      onChanged(view.id);
    });
  }

  function pinMemory(view, entry, pinned) {
    void panel.perform(view, "Salvataggio…", async () => {
      view.data = await api(`${view.path}/${encodeURIComponent(entry.id)}/pin`, { pinned }, "PUT");
      view.message = pinned ? "Ricordo fissato." : "Ricordo sbloccato.";
      onChanged(view.id);
    });
  }

  byId("reorganize-memories").addEventListener("click", () => {
    const view = panel.current();
    if (!view) return;
    void panel.perform(view, "Riordino dei ricordi in corso…", async () => {
      const known = new Set(view.data?.entries.map((entry) => entry.id));
      view.data = await requestJson(`${view.path}/reorganize/analyze`, { method: "POST" });
      const merges = view.data.entries.filter((entry) => entry.status === "pending" && !known.has(entry.id)).length;
      const archives = view.data.entries.filter((entry) => entry.archive_reason).length;
      const rejected = view.data.rejected_proposals ?? 0;
      view.message = merges || archives
        ? `In Da rivedere: ${merges} fusioni e ${archives} archiviazioni.`
        : "I ricordi sono già in ordine.";
      if (rejected) view.message += ` Scartate: ${rejected}, il motivo è nel log delle memorie.`;
      onChanged(view.id);
    });
  });

  byId("rewrite-memories").addEventListener("click", () => {
    const view = panel.current();
    if (!view) return;
    void panel.perform(view, "Revisione dei ricordi in corso…", async () => {
      view.data = await requestJson(`${view.path}/rewrites/analyze`, { method: "POST" });
      const proposed = view.data.entries.filter((entry) => entry.rewrite).length;
      view.message = proposed === 1 ? "1 riscrittura in Da rivedere."
        : proposed ? `${proposed} riscritture in Da rivedere.` : "I ricordi sono già chiari.";
      onChanged(view.id);
    });
  });

  function undoProfile(view, version) {
    void panel.perform(view, "Salvataggio…", async () => {
      view.data = await api(`${view.path}/profile/${encodeURIComponent(version.id)}`, { status: "pending" }, "PUT");
      view.message = "Approvazione annullata: torna in vigore la versione precedente.";
      onChanged(view.id);
    });
  }

  updateProfile.addEventListener("click", () => {
    const view = panel.current();
    if (!view) return;
    void panel.perform(view, "Aggiornamento del profilo in corso…", async () => {
      const known = new Set(view.data?.profile.map((version) => version.id));
      view.data = await requestJson(`${view.path}/profile/analyze`, { method: "POST" });
      const added = view.data.profile.filter((version) => !known.has(version.id)).length;
      const rejected = view.data.rejected_proposals ?? 0;
      view.message = added === 1 ? "1 proposta per il profilo in Da rivedere."
        : added ? `${added} proposte per il profilo in Da rivedere.` : "Nessun cambiamento da proporre al profilo.";
      if (rejected) view.message += ` Scartate: ${rejected}, il motivo è nel log delle memorie.`;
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
    if (!view || !entry) return;
    void panel.perform(view, "Salvataggio…", async () => {
      const path = `${view.path}/${encodeURIComponent(entry.id)}/text`;
      view.data = await api(path, {
        text: byId("memory-text").value.trim(), source: byId("memory-source").value.trim(),
      }, "PUT");
      memoryEditor.hidden = true;
      view.message = "Ricordo modificato.";
      if (entry.status === "approved") onChanged(view.id);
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
    void panel.perform(view, "Salvataggio…", async () => {
      const person = editorPerson.value.trim() || null;
      view.data = await api(`${view.path}/profile/manual`, { person, text: editorText.value.trim() });
      editor.hidden = true;
      view.message = "Profilo aggiornato.";
      onChanged(view.id);
    });
  });


  return (scene) => {
    editor.hidden = true;
    memoryEditor.hidden = true;
    panel.open(scene, "Caricamento memorie…");
  };
}
