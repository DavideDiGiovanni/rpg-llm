"use strict";

/**
 * Set up the switches of Options → General read from the settings: the memory training data, which reloads the page
 * once saved, and the help tooltips.
 */
function setupGeneralSwitches() {
  const switches = [
    { id: "data-collection", setting: "memory_data_collection", saved: () => location.reload() },
    { id: "help-tooltips", setting: "help_tooltips", saved: showHelpTips, read: showHelpTips },
  ];
  const settings = api("/api/settings");
  for (const { id, setting, saved, read } of switches) {
    const checkbox = byId(id);
    const error = byId(`${id}-error`);
    checkbox.disabled = true;
    settings.then(({ settings: values }) => {
      checkbox.checked = values[setting];
      checkbox.disabled = false;
      read?.(checkbox.checked);
    }).catch(() => {});

    checkbox.addEventListener("change", async () => {
      checkbox.disabled = true;
      error.hidden = true;
      try {
        await api(`/api/settings/${id}`, { enabled: checkbox.checked }, "PUT");
        saved(checkbox.checked);
      } catch (failure) {
        error.textContent = failure.message;
        error.hidden = false;
        checkbox.checked = !checkbox.checked;
      }
      checkbox.disabled = false;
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
