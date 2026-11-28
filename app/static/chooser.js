"use strict";

/**
 * The window for choosing the location of a scene or the NPC to meet: a list the player can reorder,
 * the full sheet of an entry and, for locations, the form that adds one to the campaign's world.
 */
function setupChooser({ onOrdered, onCreated, createCard, openPortraits }) {
  const dialog = byId("chooser-dialog");
  const list = byId("chooser-list");
  const sheet = byId("chooser-sheet");
  const create = byId("chooser-new");
  let kind = null;
  let campaign = null;
  let shown = null;
  let onChoose = null;

  const plural = (count, one, many) => (count === 1 ? `1 ${one}` : `${count} ${many}`);
  const kinds = {
    characters: {
      title: "Scegli personaggio",
      create: "Nuovo personaggio",
      card: "character",
      order: () => `/api/worlds/${encodeURIComponent(campaign.world)}/characters/order`,
      status: ({ scenes, memories }) => (scenes
        ? `Già incontrato · ${plural(scenes, "scena", "scene")} · ${plural(memories, "ricordo", "ricordi")}`
        : "Mai incontrato"),
      fill(entry) {
        showPortraits(entry.gallery);
        renderMarkdown(byId("sheet-text"), entry.sheet);
        showExtra("Nella campagna", entry.profile.map((version) => (version.person === null
          ? `## Chi è ora\n\n${version.text}`
          : `### ${version.person}\n\n${version.text}`)).join("\n\n"));
      },
    },
    players: {
      title: "Scegli il tuo personaggio",
      create: "Nuovo personaggio giocante",
      card: "player",
      order: () => `/api/worlds/${encodeURIComponent(campaign.world)}/players/order`,
      status: ({ scenes }) => (scenes ? plural(scenes, "scena giocata", "scene giocate") : "Mai giocato"),
      fill(entry) {
        showPortraits(entry.gallery);
        renderMarkdown(byId("sheet-text"), entry.sheet);
        showExtra("", "");
      },
    },
    locations: {
      title: "Scegli luogo",
      create: "Nuovo luogo",
      card: "location",
      order: () => `/api/worlds/${encodeURIComponent(campaign.world)}/locations/order`,
      status: ({ scenes }) => (scenes ? plural(scenes, "scena giocata", "scene giocate") : "Mai visitato"),
      fill(entry) {
        showPortraits(null);
        renderMarkdown(byId("sheet-text"), entry.description);
        showExtra("Apertura delle scene", entry.opening);
      },
    },
  };

  function path(id) {
    const base = `/api/campaigns/${encodeURIComponent(campaign.id)}/${kind}`;
    return id ? `${base}/${encodeURIComponent(id)}` : base;
  }

  async function load(action, message) {
    byId("chooser-progress").textContent = message;
    byId("chooser-error").hidden = true;
    try {
      await action();
    } catch (failure) {
      const error = byId("chooser-error");
      error.textContent = failure instanceof ApiError ? failure.message : "Impossibile completare la richiesta.";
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
    dialog.close();
    onChoose(entry);
  }

  function renderList(entries) {
    list.replaceChildren(...entries.map((entry) => {
      const item = document.createElement("li");
      item.className = "cast-item";
      item.dataset.id = entry.id;
      const handle = document.createElement("button");
      handle.type = "button";
      handle.className = "drag-handle";
      handle.textContent = "⠿";
      handle.setAttribute("aria-label", `Sposta ${entry.name}: trascina o usa le frecce su e giù`);
      const open = document.createElement("button");
      open.type = "button";
      open.className = "cast-open";
      const text = document.createElement("span");
      text.className = "cast-text";
      const name = document.createElement("strong");
      name.textContent = entry.name;
      const intro = document.createElement("span");
      intro.textContent = entry.intro;
      const status = document.createElement("span");
      status.className = "cast-meetings";
      status.textContent = kinds[kind].status(entry);
      text.append(name, intro, status);
      if (entry.thumbnail) open.append(thumbnail(entry.thumbnail));
      open.append(text);
      open.addEventListener("click", () => void showSheet(entry.id));
      const pick = document.createElement("button");
      pick.type = "button";
      pick.className = "primary";
      pick.textContent = "Scegli";
      pick.addEventListener("click", () => choose(entry));
      item.append(handle, open, pick);
      return item;
    }));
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
      button.setAttribute("aria-label", `Mostra ${image.name}`);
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
      shown = await api(path(id));
      byId("sheet-name").textContent = shown.name;
      byId("sheet-status").textContent = kinds[kind].status(shown);
      kinds[kind].fill(shown);
      byId("chooser-portraits").hidden = kind !== "players";
      showPart(sheet);
    }, "Caricamento della scheda…");
  }

  function showPart(part) {
    for (const element of [list, sheet]) element.hidden = element !== part;
    create.hidden = part !== list;
    dialog.scrollTop = 0;
  }

  function saveOrder(ids) {
    const orderedKind = kind;
    const orderedCampaign = campaign;
    void load(async () => {
      try {
        onOrdered(orderedKind, orderedCampaign, await api(kinds[orderedKind].order(), { ids }, "PUT"));
      } catch (failure) {
        renderList(await api(path()));
        throw failure;
      }
    }, "Salvataggio dell'ordine…");
  }

  makeSortable(list, saveOrder);
  byId("chooser-back").addEventListener("click", () => showPart(list));
  byId("chooser-portraits").addEventListener("click", () => {
    if (!shown) return;
    const entry = shown;
    openPortraits(campaign, entry, () => {
      if (shown?.id === entry.id) void showSheet(entry.id);
      void load(async () => renderList(await api(path())), "");
    });
  });
  byId("chooser-choose").addEventListener("click", () => {
    if (shown) choose(shown);
  });
  create.addEventListener("click", () => void load(async () => {
    const created = await createCard(kinds[kind].card, campaign.world);
    if (!created) return;
    onCreated(kind, campaign, created);
    choose(created);
  }, ""));

  return (chosenKind, chosenCampaign, chosen) => {
    kind = chosenKind;
    campaign = chosenCampaign;
    onChoose = chosen;
    shown = null;
    byId("chooser-title").textContent = kinds[kind].title;
    create.textContent = kinds[kind].create;
    list.replaceChildren();
    showPart(list);
    dialog.showModal();
    void load(async () => renderList(await api(path())), "Caricamento…");
  };
}
