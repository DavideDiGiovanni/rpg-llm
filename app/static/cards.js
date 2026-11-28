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
      title: "Nuovo personaggio", template: "personaggio",
      path: (world) => `/api/worlds/${encodeURIComponent(world)}/characters`,
    },
    location: {
      title: "Nuovo luogo", template: "luogo", opening: "apertura",
      path: (world) => `/api/worlds/${encodeURIComponent(world)}/locations`,
    },
    world: { title: "Nuovo mondo", template: "mondo", path: () => "/api/worlds" },
    player: {
      title: "Nuovo personaggio giocante", template: "giocatore",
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
    if (hints && !confirm("Nel testo restano indicazioni tra parentesi quadre. Salvare comunque?")) return;
    setBusy(true);
    error.hidden = true;
    try {
      created = await api(kinds[kind].path(world), values);
      dialog.close();
    } catch (failure) {
      error.textContent = failure instanceof ApiError ? failure.message : "Impossibile creare la scheda.";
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
    const [markdown, scene] = await Promise.all([
      template(settings.template), settings.opening ? template(settings.opening) : "",
    ]);
    byId("card-title").textContent = settings.title;
    text.value = markdown;
    opening.value = scene;
    byId("card-opening-field").hidden = !settings.opening;
    error.hidden = true;
    dialog.showModal();
    text.focus();
    text.setSelectionRange(0, 0);
    text.scrollTop = 0;
    return new Promise((done) => {
      resolve = done;
    });
  };
}
