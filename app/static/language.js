"use strict";

/** Set up the General tab of the Options window: the interface language, which reloads the page once saved. */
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
      error.textContent = failure instanceof TypeError ? t("common.unreachable") : failure.message;
      error.hidden = false;
      select.value = current;
      select.disabled = false;
    }
  });
}
