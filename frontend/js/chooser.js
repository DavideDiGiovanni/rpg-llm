"use strict";

function campaignLibraryPath(campaignId, kind, id) {
  const base = `/api/campaigns/${encodeURIComponent(campaignId)}/${kind}`;
  return id ? `${base}/${id.split("/").map(encodeURIComponent).join("/")}` : base;
}

/**
 * The window for choosing the location of a scene or the NPC to meet: a list the player can reorder,
 * the full sheet of an entry and, for locations, the form that adds one to the campaign's world.
 */
function setupChooser({ onEntries, onCreated, createCard, openPortraits }) {
  const dialog = byId("chooser-dialog");
  const list = byId("chooser-list");
  const sheet = byId("chooser-sheet");
  const create = byId("chooser-new");
  const custom = byId("chooser-custom");
  const customForm = byId("chooser-custom-form");
  const customName = byId("chooser-custom-name");
  const customIntro = byId("chooser-custom-intro");
  let kind = null;
  let campaign = null;
  let shown = null;
  let onChoose = null;
  let selected = new Set();
  let chooserVersion = 0;
  // Only the latest request for the list and for the card may fill the window: a slower earlier one is ignored.
  const latestRequests = { list: 0, sheet: 0 };

  /** Read a path for a part of the window, resolving to null when a newer request for it has started. */
  async function latest(part, requestPath) {
    const request = ++latestRequests[part];
    const data = await api(requestPath);
    return request === latestRequests[part] ? data : null;
  }

  async function reloadList(revealId) {
    const entries = await latest("list", path());
    if (!entries) return;
    if (kind === "locations") {
      onEntries(kind, campaign, entries.map(({ id, name, selectable }) => ({ id, name, selectable })));
    }
    renderList(entries, revealId);
  }

  const plural = (count, key) => t(count === 1 ? `${key}.one` : `${key}.other`, { count });
  const kinds = {
    characters: {
      title: t("common.choose_character"),
      create: t("common.new_character"),
      card: "character",
      order: () => `/api/worlds/${encodeURIComponent(campaign.world)}/characters/order`,
      status: ({ scenes, memories }) => (scenes
        ? t("chooser.met", { scenes: plural(scenes, "chooser.scenes"), memories: plural(memories, "chooser.memories") })
        : t("chooser.never_met")),
      fill(entry) {
        showPortraits(entry.gallery);
        renderMarkdown(byId("sheet-text"), entry.sheet);
        showExtra(t("common.in_campaign"), entry.profile.map((version) => (version.person === null
          ? `## ${t("common.who_now")}\n\n${version.text}`
          : `### ${version.person}\n\n${version.text}`)).join("\n\n"));
      },
    },
    players: {
      title: t("common.choose_your_character"),
      create: t("common.new_player"),
      card: "player",
      order: () => `/api/worlds/${encodeURIComponent(campaign.world)}/players/order`,
      status: ({ scenes }) => (scenes ? plural(scenes, "chooser.scenes_played") : t("chooser.never_played")),
      fill(entry) {
        showPortraits(entry.gallery);
        renderMarkdown(byId("sheet-text"), entry.sheet);
        showExtra("", "");
      },
    },
    locations: {
      title: t("common.choose_location"),
      create: t("common.new_location"),
      card: "location",
      order: () => `/api/worlds/${encodeURIComponent(campaign.world)}/locations/order`,
      status: ({ scenes }) => (scenes ? plural(scenes, "chooser.scenes_played") : t("chooser.never_visited")),
      images: t("common.images"),
      fill(entry) {
        showPortraits(entry.gallery);
        renderMarkdown(byId("sheet-text"), entry.description);
        showExtra(t("chooser.scene_opening"), entry.opening);
      },
    },
  };

  function path(id) {
    return campaignLibraryPath(campaign.id, kind, id);
  }

  async function load(action, message) {
    byId("chooser-progress").textContent = message;
    byId("chooser-error").hidden = true;
    try {
      await action();
    } catch (failure) {
      const error = byId("chooser-error");
      error.textContent = failure instanceof ApiError ? failure.message : t("chooser.request_failed");
      error.hidden = false;
    } finally {
      byId("chooser-progress").textContent = "";
    }
  }

  function thumbnail(url) {
    const image = document.createElement("img");
    image.className = "character-thumb";
    image.alt = "";
    image.loading = "lazy";
    image.src = url;
    return image;
  }

  function choose(entry) {
    if (!canChoose(entry) || selected.has(entry.id)) return;
    dialog.close();
    onChoose(entry);
  }

  function canChoose(entry) {
    return kind !== "locations" || Boolean(entry.selectable || entry.custom_location);
  }

  function chooseButton(entry) {
    const pick = document.createElement("button");
    pick.type = "button";
    pick.className = "primary";
    pick.disabled = selected.has(entry.id);
    pick.textContent = t(pick.disabled ? "cast.selected" : "common.choose");
    pick.setAttribute("aria-label", `${pick.textContent} · ${entry.name}`);
    pick.addEventListener("click", () => choose(entry));
    return pick;
  }

  function openImages(entry) {
    openPortraits(campaign, kind, entry, () => {
      if (shown?.id === entry.id) void showSheet(entry.id);
      void load(reloadList, "");
    });
  }

  /** The buttons of a location's row: Choose when it is playable, then Images. */
  function locationActions(entry) {
    const actions = document.createElement("div");
    actions.className = "location-actions";
    if (canChoose(entry)) actions.append(chooseButton(entry));
    const images = document.createElement("button");
    images.type = "button";
    images.className = "secondary";
    images.textContent = t("common.images");
    images.setAttribute("aria-label", `${images.textContent} · ${entry.name}`);
    images.addEventListener("click", () => openImages(entry));
    actions.append(images);
    return actions;
  }

  function dragHandle(name) {
    const handle = document.createElement("button");
    handle.type = "button";
    handle.className = "drag-handle";
    handle.textContent = "⠿";
    handle.setAttribute("aria-label", t("chooser.move", { name }));
    return handle;
  }

  function renderEntry(entry) {
    const item = document.createElement("li");
    item.className = "cast-item";
    item.dataset.id = entry.id;
    if (kind === "locations") item.dataset.place = "";
    const open = document.createElement("button");
    open.type = "button";
    open.className = "cast-open";
    const text = document.createElement("span");
    text.className = "cast-text";
    const name = document.createElement("strong");
    name.textContent = entry.name;
    text.append(name);
    if (entry.intro) {
      const intro = document.createElement("span");
      intro.textContent = entry.intro;
      text.append(intro);
    }
    if (canChoose(entry) || entry.scenes) text.append(entryStatus(entry));
    if (entry.thumbnail) open.append(thumbnail(entry.thumbnail));
    open.append(text);
    open.addEventListener("click", () => void showSheet(entry.id));
    item.append(dragHandle(entry.name), open);
    if (kind === "locations") item.append(locationActions(entry));
    else if (canChoose(entry)) item.append(chooseButton(entry));
    return item;
  }

  function entryStatus(entry) {
    const status = document.createElement("span");
    status.className = "cast-meetings";
    status.textContent = kinds[kind].status(entry);
    return status;
  }

  /** Keep folders in the order of their first location in the saved world order. */
  function locationTree(entries) {
    const roots = new Map();
    for (const entry of entries) {
      let siblings = roots;
      for (const location of [...entry.ancestors, entry]) {
        const { id, name } = location;
        if (!siblings.has(id)) siblings.set(id, { id, name, children: new Map() });
        const node = siblings.get(id);
        if (location === entry) node.entry = entry;
        siblings = node.children;
      }
    }
    return roots;
  }

  function renderLocations(nodes, expanded) {
    return Array.from(nodes.values(), ({ id, name, entry, children }) => {
      if (!children.size) return renderEntry(entry);
      const title = entry?.name ?? name;
      const item = document.createElement("li");
      item.className = "location-branch";
      item.dataset.id = id;
      if (entry) item.dataset.place = "";
      const folder = document.createElement("details");
      folder.open = expanded.has(id);
      item.append(dragHandle(title), folder);
      const label = document.createElement("summary");
      label.textContent = title;
      if (entry?.intro) {
        const intro = document.createElement("span");
        intro.className = "location-intro";
        intro.textContent = entry.intro;
        label.append(intro);
      }
      if (entry?.selectable || entry?.scenes) label.append(entryStatus(entry));
      folder.append(label);
      if (entry?.description) {
        const description = document.createElement("div");
        description.className = "markdown-view location-description";
        renderMarkdown(description, entry.description);
        folder.append(description);
      }
      if (entry) {
        const actions = locationActions(entry);
        actions.classList.add("location-branch-actions");
        item.append(actions);
      }
      const nested = document.createElement("ul");
      nested.className = "cast-list location-children";
      nested.append(...renderLocations(children, expanded));
      folder.append(nested);
      makeSortable(nested, saveOrder);
      return item;
    });
  }

  function renderList(entries, revealId) {
    if (kind === "locations") {
      const expanded = new Set(Array.from(list.querySelectorAll("details[open]"), (folder) => folder.parentElement.dataset.id));
      for (const { id } of entries.find((entry) => entry.id === revealId)?.ancestors ?? []) expanded.add(id);
      list.replaceChildren(...renderLocations(locationTree(entries), expanded));
    } else {
      list.replaceChildren(...entries.map((entry) => renderEntry(entry)));
    }
  }

  function showPortraits(gallery) {
    const portrait = byId("sheet-portrait");
    const primary = gallery?.images.find(({ name }) => name === gallery.primary);
    portrait.hidden = !primary;
    if (primary) portrait.src = primary.url;
    const images = gallery && gallery.images.length > 1 ? gallery.images : [];
    byId("sheet-gallery").replaceChildren(...images.map((image) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "portrait-trigger";
      button.setAttribute("aria-label", t("chooser.show_image", { name: image.name }));
      button.append(thumbnail(`${image.url}/thumbnail`));
      button.addEventListener("click", () => {
        portrait.src = image.url;
        portrait.hidden = false;
      });
      item.append(button);
      return item;
    }));
  }

  function showExtra(title, markdown) {
    byId("sheet-extra").hidden = !markdown;
    byId("sheet-extra-title").textContent = title;
    renderMarkdown(byId("sheet-extra-text"), markdown);
  }

  function showSheet(id) {
    return load(async () => {
      const entry = await latest("sheet", path(id));
      if (!entry) return;
      shown = entry;
      byId("sheet-name").textContent = shown.name;
      const status = byId("sheet-status");
      status.hidden = !canChoose(shown) && !shown.scenes;
      status.textContent = kinds[kind].status(shown);
      const pick = byId("chooser-choose");
      pick.hidden = !canChoose(shown);
      pick.disabled = selected.has(shown.id);
      pick.textContent = t(pick.disabled ? "cast.selected" : "common.choose");
      kinds[kind].fill(shown);
      byId("chooser-portraits").textContent = kinds[kind].images ?? t("common.portraits");
      showPart(sheet);
    }, t("common.loading_card"));
  }

  function showPart(part) {
    for (const element of [list, sheet, customForm]) element.hidden = element !== part;
    create.hidden = part !== list;
    custom.hidden = part !== list || kind !== "locations";
    dialog.scrollTop = 0;
  }

  function saveOrder(ids) {
    const orderedKind = kind;
    const orderedCampaign = campaign;
    const orderedIds = kind === "locations"
      ? Array.from(list.querySelectorAll("[data-place]"), (item) => item.dataset.id)
      : ids;
    void load(async () => {
      try {
        onEntries(orderedKind, orderedCampaign, await api(kinds[orderedKind].order(), { ids: orderedIds }, "PUT"));
      } catch (failure) {
        await reloadList();
        throw failure;
      }
    }, t("chooser.saving_order"));
  }

  makeSortable(list, saveOrder);
  byId("chooser-back").addEventListener("click", () => showPart(list));
  byId("chooser-custom-open").addEventListener("click", () => {
    latestRequests.sheet += 1;
    showPart(customForm);
    customName.focus();
  });
  byId("chooser-custom-back").addEventListener("click", () => {
    showPart(list);
    byId("chooser-custom-open").focus();
  });
  for (const field of [customName, customIntro]) {
    field.addEventListener("input", () => field.setCustomValidity(""));
  }
  customForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const name = customName.value.trim();
    const introduction = customIntro.value.trim();
    if (!name || !introduction) {
      const field = !name ? customName : customIntro;
      field.setCustomValidity(t("chooser.custom_required"));
      field.reportValidity();
      return;
    }
    choose({ id: "", name, custom_location: { name, introduction } });
  });
  byId("chooser-portraits").addEventListener("click", () => {
    if (shown) openImages(shown);
  });
  byId("chooser-choose").addEventListener("click", () => {
    if (shown) choose(shown);
  });
  create.addEventListener("click", () => void load(async () => {
    const requestedKind = kind;
    const requestedCampaign = campaign;
    const version = chooserVersion;
    const isCurrent = () => dialog.open && chooserVersion === version;
    const created = await createCard(kinds[requestedKind].card, requestedCampaign.world, isCurrent);
    if (!created) return;
    onCreated(requestedKind, requestedCampaign, created);
    if (!isCurrent()) return;
    if (canChoose(created)) choose(created);
    else await reloadList(created.id);
  }, ""));

  return (chosenKind, chosenCampaign, chosen, selectedIds = []) => {
    chooserVersion += 1;
    kind = chosenKind;
    campaign = chosenCampaign;
    onChoose = chosen;
    selected = new Set(selectedIds);
    shown = null;
    customForm.reset();
    customName.setCustomValidity("");
    customIntro.setCustomValidity("");
    byId("chooser-title").textContent = kinds[kind].title;
    create.textContent = kinds[kind].create;
    list.replaceChildren();
    showPart(list);
    dialog.showModal();
    latestRequests.sheet += 1;
    void load(reloadList, t("common.loading"));
  };
}

/** An ordered cast shared by New scene and the Next scene step. */
function setupCastPicker(container, openChooser, campaign, { excluded = () => [], onChange = () => {} } = {}) {
  const add = container.querySelector("button");
  const empty = container.querySelector(".notice");
  const list = container.querySelector("ul");
  let members = [];
  let disabled = false;

  function render() {
    empty.hidden = Boolean(members.length);
    list.hidden = !members.length;
    list.replaceChildren(...members.map((member, index) => {
      const row = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = member.name;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "secondary";
      remove.textContent = "×";
      remove.title = t("cast.remove_character", { name: member.name });
      remove.setAttribute("aria-label", remove.title);
      remove.disabled = disabled;
      remove.addEventListener("click", () => {
        members.splice(index, 1);
        render();
        (list.children[index]?.querySelector("button") ?? add).focus();
      });
      row.append(avatar(member.thumbnail, member.name), name, remove);
      return row;
    }));
    onChange();
  }

  const ids = () => members.map(({ id }) => id);
  add.addEventListener("click", () => {
    const current = campaign();
    if (!current) return;
    openChooser("characters", current, (entry) => {
      members.push(entry);
      render();
    }, [...excluded(), ...ids()]);
  });

  return {
    ids,
    set(entries) {
      members = [...entries];
      render();
    },
    setDisabled(value) {
      disabled = value;
      add.disabled = value;
      for (const button of list.querySelectorAll("button")) button.disabled = value;
    },
  };
}
