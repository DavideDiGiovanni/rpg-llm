"use strict";

// The Saves tab of the Options window: rename the campaign and change its direction, save the open scene with its
// campaign, load a save into a new campaign, export and import campaigns and worlds, and move a campaign to the trash.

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

const saveTime = new Intl.DateTimeFormat(document.documentElement.lang, { dateStyle: "medium", timeStyle: "short" });
// How many differing files the import outcome names before summing up the rest.
const LISTED_FILES = 10;

/** Throw the error of a request whose answer is not JSON on success, such as a deletion or a download. */
async function ensureOk(response) {
  if (response.ok) return;
  const data = await response.json().catch(() => null);
  throw new ApiError(response.status, data?.detail ?? t("common.request_failed", { status: response.status }));
}

/**
 * hooks.current() gives the open scene and the selected campaign, hooks.campaignName(id) names a campaign or
 * gives null, hooks.sceneLabel(sessionId) names a scene, hooks.onLoaded(loaded) opens the campaign created by a
 * load, hooks.onChanged(campaign), hooks.onImported(result) and hooks.onDeleted(campaign) update the page.
 * Returns the function that shows the tab for the current campaign.
 */
function setupSaves({ current, campaignName, sceneLabel, onLoaded, onChanged, onImported, onDeleted }) {
  const dialog = byId("options-dialog");
  const panel = byId("options-saves");
  const form = byId("save-form");
  const nameField = byId("save-name");
  const error = byId("saves-error");
  const importFile = byId("import-file");
  const campaignForm = byId("campaign-edit-form");
  const campaignNameField = byId("campaign-edit-name");
  const directionField = byId("campaign-edit-direction");
  let saves = [];
  let working = false;

  const basePath = () => `/api/campaigns/${encodeURIComponent(current().campaign.id)}/checkpoints`;

  function defaultName(scene) {
    const count = scene.messages.length;
    return scene.date
      ? t("saves.default_name", { date: storyDateLabel(scene.date), count })
      : t("common.message", { number: count });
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
      error.textContent = failure.message;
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
    work(t("common.saving"), async () => {
      await api(`/api/sessions/${encodeURIComponent(scene.id)}/checkpoints`, { name });
      await reload();
      nameField.value = defaultName(scene);
    });
  }

  function saveCampaign() {
    const { campaign } = current();
    if (!campaign) return;
    work(t("campaign.saving"), async () => {
      const changed = await api(`/api/campaigns/${encodeURIComponent(campaign.id)}`, {
        name: campaignNameField.value.trim(), direction: directionField.value,
      }, "PUT");
      await onChanged(changed);
    });
  }

  /** Load a save into a new campaign, named by the player from the name the app would give it. */
  async function load(checkpoint) {
    if (working) return;
    const { campaign } = current();
    const suggested = await api(`/api/campaigns/${encodeURIComponent(campaign.id)}/loaded-name`)
      .then(({ name }) => name, () => campaign.name);
    const name = await askName({
      title: t("saves.load_title"), label: t("saves.load_name"), value: suggested, confirm: t("saves.load"),
    });
    if (!name) return;
    work(t("saves.loading_save"), async () => {
      const loaded = await api(`${basePath()}/${encodeURIComponent(checkpoint.id)}/load`, { name });
      dialog.close();
      onLoaded(loaded);
    });
  }

  async function rename(checkpoint) {
    const name = await askName({
      title: t("saves.rename_title"), label: t("common.name"), value: checkpoint.name, confirm: t("common.rename"),
    });
    if (!name) return;
    work(t("saves.saving_name"), async () => {
      await api(`${basePath()}/${encodeURIComponent(checkpoint.id)}`, { name }, "PUT");
      await reload();
    });
  }

  function remove(checkpoint) {
    if (!confirm(t("saves.delete_confirm", { name: checkpoint.name }))) return;
    work(t("saves.deleting"), async () => {
      await ensureOk(await fetchApp(`${basePath()}/${encodeURIComponent(checkpoint.id)}`, { method: "DELETE" }));
      await reload();
    });
  }

  /** Download the archive the server builds, with the file name it gives. */
  function download(path) {
    work(t("saves.preparing_archive"), async () => {
      const response = await fetchApp(path);
      await ensureOk(response);
      const disposition = response.headers.get("Content-Disposition") ?? "";
      const link = document.createElement("a");
      link.download = /filename="?([^";]+)"?/.exec(disposition)?.[1] ?? t("saves.export_file");
      link.href = URL.createObjectURL(await response.blob());
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href));
    });
  }

  function showImportResult(result) {
    const lines = [];
    if (result.world_created) lines.push(t("saves.world_added", { count: result.added_files }));
    else if (result.added_files) lines.push(t("saves.files_added", { count: result.added_files }));
    if (result.campaigns.length) {
      const names = result.campaigns.map(({ name }) => t("saves.quoted", { name })).join(", ");
      lines.push(t("saves.campaigns_imported", { names }));
    }
    for (const { name, reason } of result.skipped) lines.push(t("saves.campaign_skipped", { name, reason }));
    const different = result.different_files;
    if (different.length) {
      const files = different.slice(0, LISTED_FILES).join(", ");
      const others = different.length - LISTED_FILES;
      lines.push(others > 0 ? t("saves.different_files_more", { files, count: others })
        : t("saves.different_files", { files }));
    }
    if (!lines.length) lines.push(t("saves.nothing_new"));
    const box = byId("import-result");
    box.replaceChildren(...lines.map((line) => Object.assign(document.createElement("p"), { textContent: line })));
    box.hidden = false;
  }

  function importArchive(file) {
    work(t("saves.importing"), async () => {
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
    if (!confirm(t("saves.delete_campaign_confirm", { name: campaign.name }))) return;
    work(t("saves.deleting_campaign"), async () => {
      await ensureOk(await fetchApp(`/api/campaigns/${encodeURIComponent(campaign.id)}`, { method: "DELETE" }));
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
    item.append(text, decisionButtons([[t("saves.load"), () => load(checkpoint)]]));
    if (checkpoint.kind === "manual") {
      item.append(actionMenu(t("saves.actions"), [
        [t("common.rename"), () => rename(checkpoint)],
        [t("common.delete"), () => remove(checkpoint)],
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
      ? t("saves.origin", { save: origin.name, campaign: originName })
      : t("saves.origin_save", { save: origin.name });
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
    byId("saves-campaign").hidden = !campaign;
    byId("saves-delete").hidden = !campaign;
    form.hidden = !scene || scene.closed;
    byId("saves-no-scene").hidden = Boolean(scene);
    renderOrigin(campaign);
    for (const control of panel.querySelectorAll("button, input, textarea")) {
      control.disabled = working;
    }
    byId("export-campaign").disabled = working || !campaign;
    byId("export-world").disabled = working || !campaign;
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    save();
  });
  campaignForm.addEventListener("submit", (event) => {
    event.preventDefault();
    saveCampaign();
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
    const { scene, campaign } = current();
    saves = [];
    if (scene) nameField.value = defaultName(scene);
    campaignNameField.value = campaign?.name ?? "";
    directionField.value = campaign?.direction ?? "";
    byId("saves-auto-section").open = false;
    byId("import-result").hidden = true;
    error.hidden = true;
    work(t("saves.loading"), reload);
  };
}
