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
  const parent = byId("card-location-parent");
  const createLocation = byId("card-location-create");
  const playable = byId("card-location-playable");
  const textField = byId("card-text-field");
  const openingField = byId("card-opening-field");
  const submit = form.querySelector('button[type="submit"]');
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
  let locationFolders = new Map();
  let wantsOpening = true;
  let newDescription = "";
  let reuseDescription = "";
  let preparing = false;
  let saving = false;

  const template = async (name) => (await api(`/api/templates/${name}`)).markdown;

  function destinationOptions() {
    const labels = new Map();
    const choices = [];
    for (const id of locationFolders.keys()) {
      const segments = id.split("/");
      const label = segments.map((segment, index) => (
        locationFolders.get(segments.slice(0, index + 1).join("/"))?.name ?? segment
      )).join(" › ");
      choices.push({ id, label });
      labels.set(label, (labels.get(label) ?? 0) + 1);
    }
    return choices.sort((a, b) => a.label.localeCompare(b.label) || a.id.localeCompare(b.id))
      .map(({ id, label }) => new Option(labels.get(label) > 1 ? `${label} (${id})` : label, id));
  }

  function existingLocation() {
    return createLocation.checked ? undefined : locationFolders.get(parent.value);
  }

  function updateLocationFields() {
    const createNew = createLocation.checked;
    const existing = existingLocation();
    const destinationReady = createNew || Boolean(existing);
    const editDescription = destinationReady && !existing?.has_description;
    const enableOpening = destinationReady && !existing?.selectable;
    const writeOpening = enableOpening && wantsOpening;
    parent.required = !createNew;
    parent.options[0].textContent = t(createNew ? "cards.location_root" : "cards.location_existing");
    byId("card-hint").hidden = !createNew;
    byId("card-description-existing").hidden = !existing?.has_description;
    byId("card-text-label").textContent = t(createNew ? "cards.card" : "cards.location_description");
    textField.hidden = !editDescription;
    text.disabled = !editDescription;
    text.required = createNew;
    playable.checked = Boolean(existing?.selectable || writeOpening);
    playable.disabled = !enableOpening;
    openingField.hidden = !writeOpening;
    opening.disabled = !writeOpening;
    submit.disabled = !createNew && !writeOpening && !(editDescription && text.value.trim());
  }

  function setBusy(busy) {
    saving = busy;
    for (const element of form.querySelectorAll("button, textarea, select, input")) element.disabled = busy;
    if (kind !== "location") {
      for (const field of [parent, opening, createLocation, playable]) field.disabled = true;
    } else if (!busy) updateLocationFields();
  }

  createLocation.addEventListener("change", () => {
    if (createLocation.checked) {
      reuseDescription = text.value;
      text.value = newDescription;
    } else {
      newDescription = text.value;
      text.value = reuseDescription;
    }
    updateLocationFields();
  });
  parent.addEventListener("change", updateLocationFields);
  playable.addEventListener("change", () => {
    wantsOpening = playable.checked;
    updateLocationFields();
  });
  text.addEventListener("input", () => {
    if (kind === "location" && !createLocation.checked) updateLocationFields();
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (saving || submit.disabled) return;
    const values = {};
    if (!text.disabled) values.markdown = text.value.trim();
    if (kind === "location") {
      values.create_new = createLocation.checked;
      values.playable = !opening.disabled;
      if (values.playable) values.opening = opening.value.trim();
    }
    // Square brackets mark the hints left to fill; a Markdown link is not one.
    const hints = [values.markdown, values.opening].some((value) => value && /\[[^\]\n]+\](?!\()/.test(value));
    if (hints && !confirm(t("cards.hints_left"))) return;
    if (kind === "location" && parent.value) values.parent = parent.value;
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
  dialog.addEventListener("cancel", (event) => {
    if (saving) event.preventDefault();
  });
  dialog.addEventListener("close", () => {
    resolve?.(created);
    resolve = null;
  });

  return async (chosenKind, chosenWorld = null, isCurrent = () => true) => {
    if (preparing || resolve) return null;
    preparing = true;
    kind = chosenKind;
    world = chosenWorld;
    created = null;
    const settings = kinds[kind];
    error.hidden = true;
    const isLocation = kind === "location";
    const requests = await Promise.allSettled([
      template(settings.template),
      settings.opening ? template(settings.opening) : "",
      isLocation ? api(`/api/worlds/${encodeURIComponent(world)}/location-folders`) : [],
    ]);
    preparing = false;
    if (!isCurrent()) return null;
    const [cardTemplate, openingTemplate, folders] = requests;
    text.value = cardTemplate.value ?? "";
    opening.value = openingTemplate.value ?? "";
    const failure = requests.find(({ status }) => status === "rejected");
    if (failure) {
      // The card can still be written from scratch and saved at the root.
      error.textContent = failure.reason.message;
      error.hidden = false;
    }
    byId("card-title").textContent = settings.title;
    byId("card-location-parent-field").hidden = !isLocation;
    if (isLocation) {
      locationFolders = new Map((folders.value ?? []).map((folder) => [folder.id, folder]));
      parent.replaceChildren(new Option(t("cards.location_root"), ""), ...destinationOptions());
      createLocation.checked = true;
      wantsOpening = true;
      reuseDescription = "";
    } else {
      byId("card-hint").hidden = false;
      byId("card-text-label").textContent = t("cards.card");
      textField.hidden = false;
      text.required = true;
      openingField.hidden = true;
    }
    setBusy(false);
    dialog.showModal();
    text.focus();
    text.setSelectionRange(0, 0);
    text.scrollTop = 0;
    return new Promise((done) => {
      resolve = done;
    });
  };
}
