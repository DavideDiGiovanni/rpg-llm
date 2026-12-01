"use strict";

// The Options window, opened by the ⚙ button: the General, Models and Saves tabs.

/** showModels() and showSaves() refresh their tab each time the window opens. */
function setupOptions({ showModels, showSaves }) {
  const dialog = byId("options-dialog");
  const tabs = {
    general: byId("options-tab-general"), models: byId("options-tab-models"), saves: byId("options-tab-saves"),
  };
  const panels = { general: byId("options-general"), models: byId("options-models"), saves: byId("options-saves") };

  function showTab(selected) {
    for (const [name, tab] of Object.entries(tabs)) {
      tab.setAttribute("aria-selected", String(name === selected));
      panels[name].hidden = name !== selected;
    }
  }

  for (const [name, tab] of Object.entries(tabs)) tab.addEventListener("click", () => showTab(name));
  byId("open-options").addEventListener("click", () => {
    showModels();
    showSaves();
    dialog.showModal();
  });
}
