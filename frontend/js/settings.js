"use strict";

/** Set up the Models tab of the Options window; returns the function that reloads it when the window opens. */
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
  const presetNote = byId("preset-note");
  const customizePreset = byId("customize-preset");
  const refreshModels = byId("refresh-models");
  const modelStatus = byId("model-catalog-status");
  const connectChatGPT = byId("connect-chatgpt");
  const disconnectChatGPT = byId("disconnect-chatgpt");
  const chatGPTSignIn = byId("chatgpt-sign-in-link");
  const control = (name) => form.elements.namedItem(name);
  const threshold = control("compaction_threshold");
  const chatgptContext = control("chatgpt_game_context");
  const keepAlive = control("ollama_keep_alive");
  const verbosity = control("verbosity");
  const optionNames = ["num_ctx", "num_predict", "temperature", "top_p", "top_k", "min_p", "repeat_penalty"];
  const effortOrder = ["none", "minimal", "low", "medium", "high", "xhigh", "max"];
  let draft = null;
  let activeProfile = "game";
  let busy = false;
  let reloadAvailable = false;
  let catalog;
  let initialParameters;
  let chatGPTConnection = null;
  let connectionAction = false;
  let connectionVersion = 0;
  let connectionTimer;
  const customEdits = new Map();
  const selectedModes = new Map();
  const providerDrafts = new Map();
  const reasoningEdits = new Map();

  const profile = () => draft.settings[activeProfile];
  const archive = ({ provider, model }) => draft.settings.presets?.[provider]?.[model];
  const modelKey = ({ provider, model }) => JSON.stringify([activeProfile, provider, model]);
  const parameters = ({ think, options }) => ({ think, options });
  const usesChatGPT = () => profile().provider === "chatgpt";

  function connectionKey() {
    if (usesChatGPT()) return "chatgpt";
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
    errorNode.textContent = error?.message ?? "";
    errorNode.hidden = !error;
  }

  function showThinkLevel() {
    const custom = control("think_mode").value === "custom";
    byId("think-level-field").hidden = !custom;
    control("think_level").disabled = !custom;
  }

  function validateThreshold() {
    threshold.setCustomValidity(threshold.valueAsNumber === 0 ? t("settings.threshold_positive") : "");
  }

  /** Select the saved duration, adding it to the list when it was written by hand in settings.json. */
  function fillKeepAlive(value) {
    if (!Array.from(keepAlive.options).some((option) => option.value === String(value))) {
      keepAlive.add(new Option(value, value));
    }
    keepAlive.value = value;
  }

  function renderReasoning(models) {
    const select = control("reasoning_effort");
    const current = profile();
    const model = usesChatGPT() ? models.find(({ id }) => id === current.model) : null;
    byId("chatgpt-reasoning-field").hidden = !model;
    const supported = effortOrder.filter((effort) => model?.reasoning_efforts?.includes(effort));
    select.disabled = !supported.length;
    if (!model) return;
    const choices = supported.length ? supported : [""];
    select.replaceChildren(...choices.map((effort) => new Option(t(`settings.effort_${effort || "default"}`), effort)));
    const preferred = reasoningEdits.get(modelKey(current)) ?? current.reasoning_effort;
    const effort = supported.includes(preferred) ? preferred : supported[0];
    select.value = effort ?? "";
    current.reasoning_effort = effort ?? null;
  }

  function renderModelOptions() {
    const chatgpt = usesChatGPT();
    const current = profile().model;
    const related = catalog?.key === connectionKey() ? catalog : null;
    const models = related?.models ?? [];
    const options = models.map(({ id, name }) => new Option(name, id));
    const currentAvailable = models.some(({ id }) => id === current);
    if (!currentAvailable) {
      const unavailable = new Option(current || t("settings.choose_model"), current);
      unavailable.disabled = true;
      options.unshift(unavailable);
    }
    const select = control("model");
    select.replaceChildren(...options);
    select.value = current;
    select.disabled = !models.length;
    const supported = chatgpt ? !!chatGPTConnection?.connected : control("provider").value === "ollama";
    refreshModels.disabled = !supported || !!related?.loading;
    modelStatus.textContent = related?.status || (!currentAvailable && models.length ? t("settings.model_not_listed") : "");
    if (!chatgpt && !related) {
      modelStatus.textContent = t(supported ? "settings.catalog_refresh" : "settings.catalog_ollama_only");
    }
    modelStatus.hidden = !modelStatus.textContent;
    renderReasoning(models);
  }

  async function loadModels() {
    const chatgpt = usesChatGPT();
    const baseUrl = control("base_url");
    const canLoad = chatgpt ? chatGPTConnection?.connected
      : control("provider").value === "ollama" && baseUrl.value.trim() && baseUrl.checkValidity();
    if (!canLoad) {
      renderModelOptions();
      return;
    }
    const request = {
      key: connectionKey(), loading: true, status: t(chatgpt ? "settings.chatgpt_reading_models" : "settings.reading_models"),
    };
    catalog = request;
    renderModelOptions();
    try {
      const { models } = chatgpt ? await api("/api/chatgpt/models")
        : await api("/api/settings/models", { base_url: baseUrl.value.trim() });
      request.models = chatgpt ? models : models.map((id) => ({ id, name: id }));
      request.status = models.length ? "" : t(chatgpt ? "settings.chatgpt_no_models" : "settings.no_models");
    } catch (error) {
      request.status = error.message;
      if (chatgpt && dialog.open && catalog === request && error instanceof ApiError && error.status === 401) {
        checkChatGPTConnection();
      }
    } finally {
      request.loading = false;
      if (catalog === request && draft && request.key === connectionKey()) renderModelOptions();
    }
  }

  function renderChatGPTConnection() {
    const connected = chatGPTConnection?.connected;
    const pending = chatGPTConnection?.pending;
    const account = chatGPTConnection?.account;
    const status = !chatGPTConnection ? "checking" : connected ? "connected" : pending ? "pending" : "disconnected";
    byId("chatgpt-connection-status").textContent = connected && account
      ? t("settings.chatgpt_connected_account", { account }) : t(`settings.chatgpt_${status}`);
    const error = byId("chatgpt-connection-error");
    error.textContent = chatGPTConnection?.error ?? "";
    error.hidden = !error.textContent;
    connectChatGPT.hidden = !!connected;
    connectChatGPT.disabled = !chatGPTConnection || connectionAction;
    connectChatGPT.textContent = t(pending ? "settings.chatgpt_restart" : "settings.chatgpt_connect");
    disconnectChatGPT.hidden = !connected;
    disconnectChatGPT.disabled = connectionAction;
    chatGPTSignIn.hidden = !pending || !chatGPTSignIn.hasAttribute("href");
    byId("chatgpt-usage-link").hidden = !connected;
  }

  function updateChatGPTConnection(status) {
    const connectionChanged = !!chatGPTConnection?.connected !== status.connected
      || (status.connected && chatGPTConnection?.account !== status.account);
    chatGPTConnection = status;
    if (connectionChanged && catalog?.key === "chatgpt") catalog = null;
    if (!status.pending) chatGPTSignIn.removeAttribute("href");
    renderChatGPTConnection();
    if (draft && usesChatGPT()) {
      if (connectionChanged && status.connected) loadModels();
      else renderModelOptions();
    }
    clearTimeout(connectionTimer);
    if (status.pending) connectionTimer = setTimeout(checkChatGPTConnection, 1000);
  }

  async function checkChatGPTConnection() {
    if (connectionAction) return;
    clearTimeout(connectionTimer);
    const version = ++connectionVersion;
    let status;
    try {
      status = await api("/api/chatgpt/status");
    } catch (error) {
      status = { connected: false, pending: false, ...chatGPTConnection, error: error.message };
    }
    if (dialog.open && version === connectionVersion) updateChatGPTConnection(status);
  }

  async function changeChatGPTConnection(connect) {
    if (connectionAction) return;
    connectionAction = true;
    const version = ++connectionVersion;
    clearTimeout(connectionTimer);
    const popup = connect ? window.open("about:blank", "_blank") : null;
    if (popup) popup.opener = null;
    renderChatGPTConnection();
    let status;
    try {
      if (connect) {
        const { url } = await api("/api/chatgpt/connect", {});
        const destination = new URL(url);
        if (destination.origin !== "https://auth.openai.com") throw new Error(t("error.chatgpt.auth_failed"));
        chatGPTSignIn.href = destination.href;
        if (popup && !popup.closed) popup.location.replace(destination.href);
        status = { connected: false, pending: true };
      } else {
        status = await api("/api/chatgpt/disconnect", {});
      }
    } catch (error) {
      popup?.close();
      if (!connect) {
        try {
          status = await api("/api/chatgpt/status");
        } catch {
          // Keep the last known status if the local app is unavailable.
        }
      }
      status = { connected: false, pending: false, ...(status ?? chatGPTConnection), error: error.message };
    } finally {
      connectionAction = false;
    }
    if (dialog.open && version === connectionVersion) updateChatGPTConnection(status);
    else if (dialog.open && draft && usesChatGPT()) checkChatGPTConnection();
  }

  function fillParameters() {
    const current = profile();
    const hasDefault = !!archive(current);
    const preset = control("preset");
    preset.value = hasDefault ? current.preset : "initial";
    preset.disabled = !hasDefault;
    generationFields.disabled = hasDefault && current.preset === "default";
    presetNote.textContent = hasDefault ? "" : t("settings.first_save_note");
    customizePreset.hidden = !generationFields.disabled;
    control("think_level").value = typeof current.think === "string" ? current.think : "";
    control("think_mode").value = typeof current.think === "string" ? "custom"
      : current.think === true ? "on" : current.think === false ? "off" : "auto";
    showThinkLevel();
    for (const name of optionNames) control(name).value = current.options[name];
  }

  function fillProfile() {
    const current = profile();
    picker.value = activeProfile;
    const chatgpt = usesChatGPT();
    const showContext = chatgpt && activeProfile === "game";
    byId("chatgpt-context-field").hidden = !showContext;
    chatgptContext.disabled = !showContext;
    chatgptContext.value = draft.settings.chatgpt_game_context;
    const memoryNote = byId("memory-note");
    memoryNote.hidden = activeProfile !== "memory";
    memoryNote.textContent = t(chatgpt ? "settings.chatgpt_memory_note" : "settings.memory_note");
    const provider = control("provider");
    if (!Array.from(provider.options).some(({ value }) => value === current.provider)) {
      provider.add(new Option(current.provider, current.provider));
    }
    provider.value = current.provider;
    byId("provider-url-field").hidden = chatgpt;
    byId("keep-alive-field").hidden = chatgpt;
    byId("keep-alive-note").hidden = chatgpt;
    control("base_url").disabled = chatgpt;
    control("base_url").value = current.base_url ?? "";
    byId("chatgpt-connection").hidden = !chatgpt;
    byId("preset-field").hidden = chatgpt;
    presetNote.hidden = chatgpt;
    generationFields.hidden = chatgpt;
    if (chatgpt) {
      control("preset").disabled = true;
      customizePreset.hidden = true;
      generationFields.disabled = true;
      renderChatGPTConnection();
      checkChatGPTConnection();
    } else {
      fillParameters();
    }
    if (catalog?.key === connectionKey()) renderModelOptions();
    else loadModels();
  }

  function keepProfile() {
    const current = profile();
    if (usesChatGPT()) return;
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

  /** The Default preset of a model for the active profile: Memory lowers the temperature. */
  function roleDefault(values) {
    if (activeProfile !== "memory") return values;
    return { ...values, options: { ...values.options, temperature: draft.memory_temperature } };
  }

  function selectPreset(mode) {
    const current = profile();
    const available = archive(current);
    const key = modelKey(current);
    current.preset = mode;
    const tuned = customEdits.get(key) ?? available?.custom?.[activeProfile];
    const values = mode === "default" ? roleDefault(available.default) : tuned ?? available?.default ?? initialParameters[activeProfile];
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
    return performSettings(t("settings.reading"), async () => {
      const updated = await api("/api/settings");
      draft = updated;
      threshold.value = Number(((updated.settings.compaction_threshold ?? 0.8) * 100).toPrecision(15));
      validateThreshold();
      fillKeepAlive(updated.settings.ollama_keep_alive);
      verbosity.value = updated.settings.verbosity;
      reloadAvailable = false;
      catalog = null;
      customEdits.clear();
      selectedModes.clear();
      providerDrafts.clear();
      reasoningEdits.clear();
      initialParameters = Object.fromEntries(["game", "memory"].map((role) => [role, parameters(
        updated.settings[role].provider === "chatgpt" ? updated.ollama_defaults[role] : updated.settings[role],
      )]));
      fillProfile();
    });
  }

  reload.addEventListener("click", loadSettings);
  refreshModels.addEventListener("click", loadModels);
  connectChatGPT.addEventListener("click", () => changeChatGPTConnection(true));
  disconnectChatGPT.addEventListener("click", () => changeChatGPTConnection(false));
  control("provider").addEventListener("change", (event) => {
    const next = event.target.value;
    const current = profile();
    keepProfile();
    providerDrafts.set(`${activeProfile}:${current.provider}`, current);
    const previous = providerDrafts.get(`${activeProfile}:${next}`);
    draft.settings[activeProfile] = previous ?? (next === "chatgpt"
      ? { provider: "chatgpt", model: "", reasoning_effort: null }
      : { ...draft.ollama_defaults[activeProfile], provider: next });
    fillProfile();
  });
  control("base_url").addEventListener("input", renderModelOptions);
  control("base_url").addEventListener("change", loadModels);
  control("think_mode").addEventListener("change", showThinkLevel);
  threshold.addEventListener("input", validateThreshold);
  chatgptContext.addEventListener("input", () => {
    if (chatgptContext.validity.valid) draft.settings.chatgpt_game_context = chatgptContext.valueAsNumber;
  });
  keepAlive.addEventListener("change", () => {
    draft.settings.ollama_keep_alive = keepAlive.value;
  });
  verbosity.addEventListener("change", () => {
    draft.settings.verbosity = verbosity.value;
  });
  control("model").addEventListener("change", (event) => {
    const next = event.target.value;
    const current = profile();
    if (catalog?.key !== connectionKey() || !catalog.models?.some(({ id }) => id === next) || !form.reportValidity()) {
      event.target.value = current.model;
      return;
    }
    keepProfile();
    if (usesChatGPT() && current.model) reasoningEdits.set(modelKey(current), current.reasoning_effort);
    current.model = next;
    if (usesChatGPT()) {
      current.reasoning_effort = reasoningEdits.get(modelKey(current)) ?? null;
      renderReasoning(catalog.models);
      return;
    }
    const available = archive(current);
    const mode = selectedModes.get(modelKey(current)) ?? (available && !available.custom?.[activeProfile] ? "default" : "custom");
    selectPreset(mode);
  });
  control("reasoning_effort").addEventListener("change", (event) => {
    const current = profile();
    current.reasoning_effort = event.target.value || null;
    reasoningEdits.set(modelKey(current), current.reasoning_effort);
  });
  control("preset").addEventListener("change", (event) => {
    const next = event.target.value;
    keepProfile();
    selectPreset(next);
  });
  customizePreset.addEventListener("click", () => {
    keepProfile();
    selectPreset("custom");
    control("think_mode").focus();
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
    if ([draft.settings.game, draft.settings.memory].some(({ provider, model }) => provider === "chatgpt" && !model)) {
      showError(new Error(t("settings.chatgpt_choose_model")));
      return;
    }
    draft.settings.compaction_threshold = threshold.valueAsNumber / 100;
    performSettings(t("common.saving"), async () => {
      const settings = { ...draft.settings };
      for (const role of ["game", "memory"]) {
        const { provider, model, reasoning_effort } = settings[role];
        if (provider === "chatgpt") settings[role] = { provider, model, reasoning_effort };
      }
      const updated = await api("/api/settings", { settings, revision: draft.revision }, "PUT");
      onSave(updated.settings.game, updated.game_context_limit);
      dialog.close();
    });
  });

  dialog.addEventListener("close", () => {
    ++connectionVersion;
    clearTimeout(connectionTimer);
  });

  return function open() {
    if (busy) return;
    draft = null;
    activeProfile = "game";
    reloadAvailable = false;
    chatGPTConnection = null;
    loadSettings();
  };
}
