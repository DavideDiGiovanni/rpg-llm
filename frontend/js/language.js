"use strict";

/** Set up the memory training data option, read from the settings, and reload the page once saved. */
function setupDataCollection() {
  const checkbox = byId("data-collection");
  const error = byId("data-collection-error");
  checkbox.disabled = true;
  api("/api/settings").then(({ settings }) => {
    checkbox.checked = settings.memory_data_collection;
    checkbox.disabled = false;
  }).catch(() => {});

  checkbox.addEventListener("change", async () => {
    checkbox.disabled = true;
    error.hidden = true;
    try {
      await api("/api/settings/data-collection", { enabled: checkbox.checked }, "PUT");
      location.reload();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
      checkbox.checked = !checkbox.checked;
      checkbox.disabled = false;
    }
  });
}

/** Set up how the memory analysis writes memories, read from the settings. */
function setupMemoryVoice() {
  const select = byId("memory-voice");
  const error = byId("memory-voice-error");
  select.disabled = true;
  api("/api/settings").then(({ settings }) => {
    select.value = settings.memory_voice;
    select.disabled = false;
  }).catch(() => {});

  select.addEventListener("change", async () => {
    const previous = select.value === "first" ? "third" : "first";
    select.disabled = true;
    error.hidden = true;
    try {
      await api("/api/settings/memory-voice", { voice: select.value }, "PUT");
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
      select.value = previous;
    } finally {
      select.disabled = false;
    }
  });
}

/** Set up the scene mode chosen when opening a scene, read from the settings and saved on every change. */
function setupSceneMode() {
  const selects = [byId("new-scene-mode"), byId("end-next-mode")];
  let saved = "narrator";
  const playerRows = [byId("new-scene-player-row"), byId("end-next-player-row")];
  const show = (mode) => {
    selects.forEach((select) => { select.value = mode; });
    // Only in a scene in turns can the player character stay out of the scene at the opening.
    playerRows.forEach((row) => { row.hidden = mode !== "turns"; });
  };
  api("/api/settings").then(({ settings }) => {
    saved = settings.scene_mode;
    show(saved);
  }).catch(() => {});

  for (const select of selects) {
    select.addEventListener("change", async () => {
      const mode = select.value;
      show(mode);
      try {
        await api("/api/settings/scene-mode", { mode }, "PUT");
        saved = mode;
      } catch (failure) {
        show(saved);
        showError(failure);
      }
    });
  }
}

/** Set up the language preference and reload the page once saved. */
function setupLanguage() {
  const select = byId("language");
  const error = byId("language-error");
  const current = window.I18N?.language ?? "en";
  const languages = Object.entries(window.I18N?.languages ?? {});
  select.replaceChildren(...languages.map(([code, name]) => new Option(name, code)));
  select.value = current;

  select.addEventListener("change", async () => {
    select.disabled = true;
    error.hidden = true;
    try {
      await api("/api/settings/language", { language: select.value }, "PUT");
      location.reload();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
      select.value = current;
      select.disabled = false;
    }
  });
}
