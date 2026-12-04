"use strict";

/** The approved version in force for each character and place, characters first, by name. */
function factsInForce(facts) {
  const inForce = new Map();
  for (const fact of facts) {
    if (fact.status === "approved") inForce.set(`${fact.kind}|${fact.subject.toLowerCase()}`, fact);
  }
  return [...inForce.values()].sort((a, b) => (a.kind !== "character") - (b.kind !== "character")
    || a.subject.localeCompare(b.subject, locale));
}

function setupWorld(onChanged) {
  const status = byId("world-status");
  const error = byId("world-error");
  const editor = byId("world-editor");
  const editorKind = byId("world-kind");
  const editorSubject = byId("world-subject");
  const editorText = byId("world-text");
  const panel = reviewPanel({
    path: (scene, part) => sceneApi(scene.id, part ? `world/${part}` : "world"),
    render,
    updateStatus,
    fallbackError: t("world.update_failed"),
  });

  function evidenceNote(view, evidence, fallback) {
    if (!evidence) return fallback;
    const key = evidence.session === view.id ? "world.evidence" : "world.evidence_other_scene";
    return t(key, { number: evidence.message_number, quote: evidence.quote });
  }

  function factItem(view, fact) {
    return panelItem({
      title: fact.subject,
      text: fact.text,
      note: fact.origin === "offscreen" ? t("common.offscreen") : evidenceNote(view, fact.evidence, t("common.written_by_hand")),
      actions: [[t("common.edit"), () => openEditor(fact)], [t("common.undo"), () => undo(view, "facts", fact)]],
    });
  }

  function eventItem(view, event) {
    return panelItem({
      text: event.text,
      note: [
        recordedDayLabel(event),
        KNOWN_BY[event.known_by],
        event.origin === "offscreen" ? t("world.offscreen_note") : evidenceNote(view, event.evidence, t("common.written_by_hand")),
      ].filter(Boolean).join(" · "),
      actions: [[t("common.undo"), () => undo(view, "events", event)]],
    });
  }

  function render(view) {
    const facts = view.data?.facts ?? [];
    const events = view.data?.events ?? [];
    const inForce = factsInForce(facts);
    const approvedEvents = events.filter(({ status }) => status === "approved");
    fillSection(byId("world-characters"), inForce.filter(({ kind }) => kind === "character")
      .map((fact) => factItem(view, fact)));
    fillSection(byId("world-places"), inForce.filter(({ kind }) => kind === "location").map((fact) => factItem(view, fact)));
    fillSection(byId("world-events"), approvedEvents.map((event) => eventItem(view, event)));
    byId("world-empty").hidden = !view.data || Boolean(inForce.length || approvedEvents.length);
    updateStatus(view);
  }

  function updateStatus(view) {
    byId("write-world").disabled = view.busy || !view.data;
    status.textContent = view.message;
    error.textContent = view.error;
    error.hidden = !view.error;
    for (const button of byId("world-panel").querySelectorAll(".character-details button")) button.disabled = view.busy;
  }

  function undo(view, collection, item) {
    void panel.perform(view, t("common.saving"), async () => {
      view.data = await api(view.path(`${collection}/${encodeURIComponent(item.id)}`), { status: "pending" }, "PUT");
      view.message = t("world.approval_undone");
      onChanged(view.id);
    });
  }

  function openEditor(fact) {
    editorKind.value = fact?.kind ?? "character";
    editorSubject.value = fact?.subject ?? "";
    editorText.value = fact?.text ?? "";
    editor.hidden = false;
    editorText.focus();
  }

  byId("write-world").addEventListener("click", () => openEditor(null));
  byId("cancel-world").addEventListener("click", () => {
    editor.hidden = true;
  });
  editor.addEventListener("submit", (event) => {
    event.preventDefault();
    const view = panel.current();
    if (!view) return;
    void panel.perform(view, t("common.saving"), async () => {
      view.data = await api(view.path("facts/manual"), {
        kind: editorKind.value, subject: editorSubject.value.trim(), text: editorText.value.trim(),
      });
      editor.hidden = true;
      view.message = t("world.updated");
      onChanged(view.id);
    });
  });

  /** Show the scene's panel; a refresh after a change elsewhere keeps the editor open. */
  return (scene, { refresh = false } = {}) => {
    if (!refresh) editor.hidden = true;
    panel.open(scene, t("world.loading"));
  };
}
