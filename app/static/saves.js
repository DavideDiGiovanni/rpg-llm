"use strict";

// The Salvataggi tab of the Opzioni window: save the open scene with its campaign, load a save into a new campaign,
// export and import campaigns and worlds, and move a campaign to the trash.

/** Ask for a name in a small window: the trimmed name, or null when the player cancels. */
function askName({ title, label, value, confirm }) {
  const dialog = byId("name-dialog");
  const field = byId("name-field");
  byId("name-title").textContent = title;
  byId("name-label").textContent = label;
  byId("name-confirm").textContent = confirm;
  field.value = value;
  dialog.returnValue = "";
  dialog.showModal();
  field.select();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => {
      resolve(dialog.returnValue === "confirm" ? field.value.trim() || null : null);
    }, { once: true });
  });
}

const saveTime = new Intl.DateTimeFormat("it-IT", { dateStyle: "medium", timeStyle: "short" });
// How many differing files the import outcome names before summing up the rest.
const LISTED_FILES = 10;

/** Throw the error of a request whose answer is not JSON on success, such as a deletion or a download. */
async function ensureOk(response) {
  if (response.ok) return;
  const data = await response.json().catch(() => null);
  throw new ApiError(response.status, data?.detail ?? `La richiesta è fallita (HTTP ${response.status}).`);
}

/**
 * hooks.current() gives the open scene and the selected campaign, hooks.campaignName(id) names a campaign or
 * gives null, hooks.sceneLabel(sessionId) names a scene, hooks.onLoaded(loaded) opens the campaign created by a
 * load, hooks.onImported(result) and hooks.onDeleted(campaign) update the page.
 * Returns the function that shows the tab for the current campaign.
 */
function setupSaves({ current, campaignName, sceneLabel, onLoaded, onImported, onDeleted }) {
  const dialog = byId("options-dialog");
  const panel = byId("options-saves");
  const form = byId("save-form");
  const nameField = byId("save-name");
  const error = byId("saves-error");
  const importFile = byId("import-file");
  let saves = [];
  let working = false;

  const basePath = () => `/api/campaigns/${encodeURIComponent(current().campaign.id)}/checkpoints`;

  function defaultName(scene) {
    const count = scene.messages.length;
    return scene.date ? `${storyDateLabel(scene.date)} · messaggio ${count}` : `Messaggio ${count}`;
  }

  /** Run a request from the tab, one at a time, showing its progress and errors in the tab. */
  async function work(progress, action) {
    if (working) return;
    working = true;
    error.hidden = true;
    byId("saves-progress").textContent = progress;
    render();
    try {
      await action();
    } catch (failure) {
      error.textContent = failure instanceof TypeError ? "Impossibile raggiungere l’app." : failure.message;
      error.hidden = false;
    } finally {
      working = false;
      byId("saves-progress").textContent = "";
      render();
    }
  }

  async function reload() {
    saves = current().campaign ? (await api(basePath())).toReversed() : [];
  }

  function save() {
    const name = nameField.value.trim();
    const { scene } = current();
    if (!name || !scene) return;
    work("Salvataggio…", async () => {
      await api(`/api/sessions/${encodeURIComponent(scene.id)}/checkpoints`, { name });
      await reload();
      nameField.value = defaultName(scene);
    });
  }

  function load(checkpoint) {
    work("Caricamento del salvataggio…", async () => {
      const loaded = await api(`${basePath()}/${encodeURIComponent(checkpoint.id)}/load`, {});
      dialog.close();
      onLoaded(loaded);
    });
  }

  async function rename(checkpoint) {
    const name = await askName({ title: "Rinomina il salvataggio", label: "Nome", value: checkpoint.name, confirm: "Rinomina" });
    if (!name) return;
    work("Salvataggio del nome…", async () => {
      await api(`${basePath()}/${encodeURIComponent(checkpoint.id)}`, { name }, "PUT");
      await reload();
    });
  }

  function remove(checkpoint) {
    if (!confirm(`Eliminare il salvataggio «${checkpoint.name}»? Non si potrà recuperare.`)) return;
    work("Eliminazione del salvataggio…", async () => {
      await ensureOk(await fetch(`${basePath()}/${encodeURIComponent(checkpoint.id)}`, { method: "DELETE" }));
      await reload();
    });
  }

  /** Download the archive the server builds, with the file name it gives. */
  function download(path) {
    work("Preparazione dell’archivio…", async () => {
      const response = await fetch(path);
      await ensureOk(response);
      const disposition = response.headers.get("Content-Disposition") ?? "";
      const link = document.createElement("a");
      link.download = /filename="?([^";]+)"?/.exec(disposition)?.[1] ?? "esportazione.zip";
      link.href = URL.createObjectURL(await response.blob());
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href));
    });
  }

  function showImportResult(result) {
    const lines = [];
    if (result.world_created) lines.push(`Mondo aggiunto con ${result.added_files} file.`);
    else if (result.added_files) lines.push(`File aggiunti al mondo: ${result.added_files}.`);
    if (result.campaigns.length) {
      lines.push(`Campagne importate: ${result.campaigns.map(({ name }) => `«${name}»`).join(", ")}.`);
    }
    for (const { name, reason } of result.skipped) lines.push(`«${name}» non importata: ${reason}.`);
    const different = result.different_files;
    if (different.length) {
      const listed = different.slice(0, LISTED_FILES).join(", ");
      const others = different.length > LISTED_FILES ? ` e altri ${different.length - LISTED_FILES}` : "";
      lines.push(`File diversi da quelli del progetto, lasciati com’erano: ${listed}${others}.`);
    }
    if (!lines.length) lines.push("L’archivio non conteneva nulla di nuovo.");
    const box = byId("import-result");
    box.replaceChildren(...lines.map((line) => Object.assign(document.createElement("p"), { textContent: line })));
    box.hidden = false;
  }

  function importArchive(file) {
    work("Importazione dell’archivio…", async () => {
      const result = await requestJson("/api/import", {
        method: "POST", headers: { "Content-Type": "application/zip" }, body: file,
      });
      await onImported(result);
      await reload();
      showImportResult(result);
    });
  }

  function deleteCampaign() {
    const { campaign } = current();
    if (!campaign) return;
    const question = `Spostare la campagna «${campaign.name}» nel cestino? Potrai recuperarla dalla cartella .trash/ del progetto.`;
    if (!confirm(question)) return;
    work("Eliminazione della campagna…", async () => {
      await ensureOk(await fetch(`/api/campaigns/${encodeURIComponent(campaign.id)}`, { method: "DELETE" }));
      await onDeleted(campaign);
      await reload();
    });
  }

  function saveItem(checkpoint) {
    const item = document.createElement("li");
    item.className = "memory-entry save-entry";
    const text = document.createElement("div");
    const title = document.createElement("p");
    title.className = "profile-title";
    title.textContent = checkpoint.name;
    const meta = document.createElement("p");
    meta.className = "memory-evidence";
    meta.textContent = [
      sceneLabel(checkpoint.session),
      checkpoint.date && storyDateLabel(checkpoint.date),
      saveTime.format(new Date(checkpoint.created_at)),
    ].filter(Boolean).join(" · ");
    text.append(title, meta);
    const actions = decisionButtons([["Carica", () => load(checkpoint)]]);
    actions.querySelector("button").className = "primary";
    item.append(text, actions);
    if (checkpoint.kind === "manual") {
      item.append(actionMenu("Azioni del salvataggio", [
        ["Rinomina", () => rename(checkpoint)],
        ["Elimina", () => remove(checkpoint)],
      ]));
    }
    return item;
  }

  function renderOrigin(campaign) {
    const origin = campaign?.origin;
    const node = byId("saves-origin");
    node.hidden = !origin;
    if (!origin) return;
    const originName = campaignName(origin.campaign);
    node.textContent = originName
      ? `Campagna caricata da «${origin.name}» di ${originName}.`
      : `Campagna caricata dal salvataggio «${origin.name}».`;
  }

  function render() {
    const { scene, campaign } = current();
    const manual = saves.filter(({ kind }) => kind === "manual");
    const automatic = saves.filter(({ kind }) => kind === "auto");
    byId("saves-list").replaceChildren(...manual.map(saveItem));
    byId("saves-auto").replaceChildren(...automatic.map(saveItem));
    byId("saves-empty").hidden = manual.length > 0 || working;
    byId("saves-auto-section").hidden = !automatic.length;
    byId("saves-no-campaign").hidden = Boolean(campaign);
    byId("saves-game").hidden = !campaign;
    byId("saves-delete").hidden = !campaign;
    form.hidden = !scene || scene.closed;
    byId("saves-no-scene").hidden = Boolean(scene);
    renderOrigin(campaign);
    for (const control of panel.querySelectorAll("button, input")) {
      control.disabled = working;
    }
    byId("export-campaign").disabled = working || !campaign;
    byId("export-world").disabled = working || !campaign;
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    save();
  });
  byId("export-campaign").addEventListener("click", () => {
    download(`/api/campaigns/${encodeURIComponent(current().campaign.id)}/export`);
  });
  byId("export-world").addEventListener("click", () => {
    download(`/api/worlds/${encodeURIComponent(current().campaign.world)}/export`);
  });
  byId("import-archive").addEventListener("click", () => importFile.click());
  importFile.addEventListener("change", () => {
    const [file] = importFile.files;
    importFile.value = "";
    if (file) importArchive(file);
  });
  byId("delete-campaign").addEventListener("click", deleteCampaign);

  return function show() {
    if (working) return;
    const { scene } = current();
    saves = [];
    if (scene) nameField.value = defaultName(scene);
    byId("saves-auto-section").open = false;
    byId("import-result").hidden = true;
    error.hidden = true;
    work("Caricamento dei salvataggi…", reload);
  };
}
