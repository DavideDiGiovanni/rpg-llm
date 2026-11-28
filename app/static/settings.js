"use strict";

/** Set up the Modelli tab of the Opzioni window; returns the function that reloads it when the window opens. */
function setupSettings(onSave) {
  const dialog = byId("options-dialog");
  const form = byId("settings-form");
  const fields = byId("settings-fields");
  const generationFields = byId("generation-fields");
  const picker = byId("settings-profile");
  const errorNode = byId("settings-error");
  const progress = byId("settings-progress");
  const save = byId("save-settings");
  const reload = byId("reload-settings");
  const refreshModels = byId("refresh-models");
  const modelStatus = byId("model-catalog-status");
  const control = (name) => form.elements.namedItem(name);
  const threshold = control("compaction_threshold");
  const optionNames = ["num_ctx", "num_predict", "temperature", "top_p", "top_k", "min_p", "repeat_penalty"];
  let draft = null;
  let activeProfile = "game";
  let busy = false;
  let reloadAvailable = false;
  let catalog;
  let initialParameters;
  const customEdits = new Map();
  const selectedModes = new Map();

  const profile = () => draft.settings[activeProfile];
  const archive = ({ provider, model }) => draft.settings.presets?.[provider]?.[model];
  const modelKey = ({ provider, model }) => JSON.stringify([activeProfile, provider, model]);
  const parameters = ({ think, options }) => ({ think, options });

  function connectionKey() {
    return JSON.stringify([control("provider").value, control("base_url").value.trim()]);
  }

  function renderControls() {
    form.hidden = !draft;
    fields.disabled = busy;
    save.hidden = !draft;
    save.disabled = busy || reloadAvailable;
    reload.hidden = !reloadAvailable;
    reload.disabled = busy;
  }

  function showError(error) {
    errorNode.textContent = error instanceof TypeError ? "Impossibile raggiungere l’app." : error?.message ?? "";
    errorNode.hidden = !error;
  }

  function showThinkLevel() {
    const custom = control("think_mode").value === "custom";
    byId("think-level-field").hidden = !custom;
    control("think_level").disabled = !custom;
  }

  function validateThreshold() {
    threshold.setCustomValidity(threshold.valueAsNumber === 0 ? "La soglia deve essere maggiore di zero." : "");
  }

  function renderModelOptions() {
    const current = profile().model;
    const related = catalog?.key === connectionKey() ? catalog : null;
    const models = related?.models ?? [];
    const options = models.map((model) => new Option(model, model));
    const currentAvailable = models.includes(current);
    if (!currentAvailable) {
      const unavailable = new Option(current, current);
      unavailable.disabled = true;
      options.unshift(unavailable);
    }
    const select = control("model");
    select.replaceChildren(...options);
    select.value = current;
    select.disabled = !models.length;
    const supported = control("provider").value === "ollama";
    refreshModels.disabled = !supported || !!related?.loading;
    modelStatus.textContent = !supported ? "Il catalogo è disponibile per Ollama."
      : !related ? "Aggiorna l’elenco per questo indirizzo."
      : related.status || (!currentAvailable && models.length ? "Il modello configurato non è nell’elenco." : "");
    modelStatus.hidden = !modelStatus.textContent;
  }

  async function loadModels() {
    const baseUrl = control("base_url");
    if (control("provider").value !== "ollama" || !baseUrl.value.trim() || !baseUrl.checkValidity()) {
      renderModelOptions();
      return;
    }
    const request = { key: connectionKey(), loading: true, status: "Lettura dei modelli di Ollama…" };
    catalog = request;
    renderModelOptions();
    try {
      const { models } = await api("/api/settings/models", { base_url: baseUrl.value.trim() });
      request.models = models;
      request.status = models.length ? "" : "Nessun modello installato su questo server Ollama.";
    } catch (error) {
      request.status = error instanceof TypeError ? "Impossibile raggiungere l’app." : error.message;
    } finally {
      request.loading = false;
      if (catalog === request && draft && request.key === connectionKey()) renderModelOptions();
    }
  }

  function fillParameters() {
    const current = profile();
    const hasDefault = !!archive(current);
    const preset = control("preset");
    preset.value = hasDefault ? current.preset : "initial";
    preset.disabled = !hasDefault;
    generationFields.disabled = hasDefault && current.preset === "default";
    byId("preset-note").textContent = !hasDefault ? "Il primo salvataggio crea il default di questo modello."
      : generationFields.disabled ? "Puoi modificare il default in settings.json." : "";
    control("think_level").value = typeof current.think === "string" ? current.think : "";
    control("think_mode").value = typeof current.think === "string" ? "custom"
      : current.think === true ? "on" : current.think === false ? "off" : "auto";
    showThinkLevel();
    for (const name of optionNames) control(name).value = current.options[name];
  }

  function fillProfile() {
    const current = profile();
    picker.value = activeProfile;
    byId("memory-note").hidden = activeProfile !== "memory";
    const provider = control("provider");
    if (!Array.from(provider.options).some(({ value }) => value === current.provider)) {
      provider.add(new Option(current.provider, current.provider));
    }
    provider.value = current.provider;
    control("base_url").value = current.base_url;
    fillParameters();
    if (catalog?.key === connectionKey()) renderModelOptions();
    else loadModels();
  }

  function keepProfile() {
    const current = profile();
    current.provider = control("provider").value;
    current.base_url = control("base_url").value.trim();
    const key = modelKey(current);
    selectedModes.set(key, current.preset);
    if (generationFields.disabled) return;
    const thinkValues = { off: false, on: true, auto: null, custom: control("think_level").value.trim() };
    const values = {
      think: thinkValues[control("think_mode").value],
      options: Object.fromEntries(optionNames.map((name) => [name, control(name).valueAsNumber])),
    };
    Object.assign(current, values);
    customEdits.set(key, values);
  }

  function selectPreset(mode) {
    const current = profile();
    const available = archive(current);
    const key = modelKey(current);
    current.preset = mode;
    const tuned = customEdits.get(key) ?? available?.custom?.[activeProfile];
    const values = mode === "default" ? available.default : tuned ?? available?.default ?? initialParameters[activeProfile];
    Object.assign(current, values);
    fillParameters();
  }

  async function performSettings(label, action) {
    if (busy) return;
    busy = true;
    progress.textContent = label;
    showError(null);
    renderControls();
    try {
      await action();
    } catch (error) {
      showError(error);
      reloadAvailable ||= !draft || (error instanceof ApiError && error.status === 409);
    } finally {
      busy = false;
      progress.textContent = "";
      renderControls();
    }
  }

  function loadSettings() {
    return performSettings("Lettura delle impostazioni…", async () => {
      const updated = await api("/api/settings");
      draft = updated;
      threshold.value = Number(((updated.settings.compaction_threshold ?? 0.8) * 100).toPrecision(15));
      validateThreshold();
      reloadAvailable = false;
      catalog = null;
      customEdits.clear();
      selectedModes.clear();
      initialParameters = { game: parameters(updated.settings.game), memory: parameters(updated.settings.memory) };
      fillProfile();
    });
  }

  reload.addEventListener("click", loadSettings);
  refreshModels.addEventListener("click", loadModels);
  control("provider").addEventListener("change", loadModels);
  control("base_url").addEventListener("input", renderModelOptions);
  control("base_url").addEventListener("change", loadModels);
  control("think_mode").addEventListener("change", showThinkLevel);
  threshold.addEventListener("input", validateThreshold);
  control("model").addEventListener("change", (event) => {
    const next = event.target.value;
    const current = profile();
    if (catalog?.key !== connectionKey() || !catalog.models?.includes(next) || !form.reportValidity()) {
      event.target.value = current.model;
      return;
    }
    keepProfile();
    current.model = next;
    const available = archive(current);
    const mode = selectedModes.get(modelKey(current)) ?? (available && !available.custom?.[activeProfile] ? "default" : "custom");
    selectPreset(mode);
  });
  control("preset").addEventListener("change", (event) => {
    const next = event.target.value;
    keepProfile();
    selectPreset(next);
  });
  picker.addEventListener("change", () => {
    if (!form.reportValidity()) {
      picker.value = activeProfile;
      return;
    }
    keepProfile();
    activeProfile = picker.value;
    fillProfile();
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!draft || busy || reloadAvailable) return;
    keepProfile();
    draft.settings.compaction_threshold = threshold.valueAsNumber / 100;
    performSettings("Salvataggio…", async () => {
      const updated = await api("/api/settings", draft, "PUT");
      onSave(updated.settings.game);
      dialog.close();
    });
  });

  return function open() {
    if (busy) return;
    draft = null;
    activeProfile = "game";
    reloadAvailable = false;
    loadSettings();
  };
}
