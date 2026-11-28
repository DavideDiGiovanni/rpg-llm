"use strict";

/**
 * The window that creates a character, location, world or player character from its template.
 * The returned function resolves with the new library entry, or with null when the player cancels.
 */
function setupCards() {
  const dialog = byId("card-dialog");
  const form = byId("card-form");
  const text = byId("card-text");
  const opening = byId("card-opening");
  const error = byId("card-error");
  const kinds = {
    character: {
      title: t("common.new_character"), template: "personaggio",
      path: (world) => `/api/worlds/${encodeURIComponent(world)}/characters`,
    },
    location: {
      title: t("common.new_location"), template: "luogo", opening: "apertura",
      path: (world) => `/api/worlds/${encodeURIComponent(world)}/locations`,
    },
    world: { title: t("common.new_world"), template: "mondo", path: () => "/api/worlds" },
    player: {
      title: t("common.new_player"), template: "giocatore",
      path: (world) => `/api/worlds/${encodeURIComponent(world)}/players`,
    },
  };
  let kind = null;
  let world = null;
  let resolve = null;
  let created = null;

  const template = async (name) => (await api(`/api/templates/${name}`)).markdown;

  function setBusy(busy) {
    for (const element of form.querySelectorAll("button, textarea")) element.disabled = busy;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const values = { markdown: text.value.trim(), ...(kinds[kind].opening ? { opening: opening.value.trim() } : {}) };
    // Square brackets mark the hints left to fill; a Markdown link is not one.
    const hints = Object.values(values).some((value) => /\[[^\]\n]+\](?!\()/.test(value));
    if (hints && !confirm(t("cards.hints_left"))) return;
    setBusy(true);
    error.hidden = true;
    try {
      created = await api(kinds[kind].path(world), values);
      dialog.close();
    } catch (failure) {
      error.textContent = failure instanceof ApiError ? failure.message : t("cards.create_failed");
      error.hidden = false;
    } finally {
      setBusy(false);
    }
  });
  byId("card-cancel").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    resolve?.(created);
    resolve = null;
  });

  return async (chosenKind, chosenWorld = null) => {
    kind = chosenKind;
    world = chosenWorld;
    created = null;
    const settings = kinds[kind];
    error.hidden = true;
    try {
      [text.value, opening.value] = await Promise.all([
        template(settings.template), settings.opening ? template(settings.opening) : "",
      ]);
    } catch (failure) {
      // The card can still be written from scratch.
      [text.value, opening.value] = ["", ""];
      error.textContent = failure.message;
      error.hidden = false;
    }
    byId("card-title").textContent = settings.title;
    byId("card-opening-field").hidden = !settings.opening;
    dialog.showModal();
    text.focus();
    text.setSelectionRange(0, 0);
    text.scrollTop = 0;
    return new Promise((done) => {
      resolve = done;
    });
  };
}
