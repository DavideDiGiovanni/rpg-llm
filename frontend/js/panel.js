"use strict";

// Building blocks shared by the side panels that review model proposals: memories, NPC profile and world state.

/** The image gallery of an NPC ("characters"), a player character ("players") or a location ("locations") of a world. */
function galleryPath(world, kind, id) {
  const owner = id.split("/").map(encodeURIComponent).join("/");
  return `/api/worlds/${encodeURIComponent(world)}/${kind}/${owner}/portraits`;
}

/** The gallery of a person of a campaign: an NPC's is the world's for a copied card, the campaign's for one created in it. */
function castGalleryPath(world, campaign, kind, id) {
  return kind === "characters"
    ? `/api/campaigns/${encodeURIComponent(campaign)}/characters/${encodeURIComponent(id)}/portraits`
    : galleryPath(world, kind, id);
}

function actionButton(label, onClick, primary = false) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = primary ? "primary" : "secondary";
  button.textContent = label;
  button.addEventListener("click", onClick);
  return button;
}

/**
 * The decision buttons of a proposal. A decision whose action is a list of choices replaces the buttons with those
 * choices, under its question, and Cancel brings the buttons back.
 */
function decisionButtons(decisions) {
  const actions = document.createElement("div");
  actions.className = "memory-actions";
  const buttons = decisions.map(([label, onClick], index) => (Array.isArray(onClick)
    ? actionButton(label, () => {
      const question = document.createElement("p");
      question.className = "memory-evidence choice-question";
      question.textContent = onClick.question;
      actions.replaceChildren(
        question,
        ...onClick.map(([choice, pick]) => actionButton(choice, pick)),
        actionButton(t("common.cancel"), () => actions.replaceChildren(...buttons)),
      );
    })
    : actionButton(label, onClick, index === 0)));
  actions.append(...buttons);
  return actions;
}

function reviewItem({ title, text, note, previous, extra, decisions }) {
  const item = document.createElement("li");
  item.className = "memory-entry";
  if (title) {
    const heading = document.createElement("p");
    heading.className = "profile-title";
    heading.textContent = title;
    item.append(heading);
  }
  const body = document.createElement("p");
  body.className = "character-copy";
  body.textContent = text;
  item.append(body);
  if (note) {
    const detail = document.createElement("p");
    detail.className = "memory-evidence";
    detail.textContent = note;
    item.append(detail);
  }
  if (previous) {
    const details = document.createElement("details");
    details.className = "memory-evidence memory-citations";
    const summary = document.createElement("summary");
    summary.textContent = t("review.text_in_force");
    const inForce = document.createElement("p");
    inForce.textContent = previous;
    details.append(summary, inForce);
    item.append(details);
  }
  if (extra) item.append(extra);
  item.append(decisionButtons(decisions));
  return item;
}

/** A ⋯ menu with one button per action and, below them, details such as notes and citations. */
function actionMenu(label, actions, details = []) {
  const menu = document.createElement("details");
  menu.className = "item-menu";
  const summary = document.createElement("summary");
  summary.textContent = "⋯";
  summary.title = label;
  summary.setAttribute("aria-label", label);
  const list = document.createElement("div");
  list.className = "item-menu-list";
  for (const [text, onClick] of actions) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = text;
    button.addEventListener("click", () => {
      menu.open = false;
      onClick();
    });
    list.append(button);
  }
  list.append(...details.filter(Boolean));
  menu.append(summary, list);
  return menu;
}

/** An entry in force in a side panel: its text, and a ⋯ menu with its actions, note and citations. */
function panelItem({ title, text, note, extra, actions }) {
  const item = document.createElement("li");
  item.className = "panel-item";
  const body = document.createElement("div");
  if (title) {
    const heading = document.createElement("p");
    heading.className = "profile-title";
    heading.textContent = title;
    body.append(heading);
  }
  const paragraph = document.createElement("p");
  paragraph.className = "character-copy";
  putText(paragraph, text);
  body.append(paragraph);
  let detail = null;
  if (note) {
    detail = document.createElement("p");
    detail.className = "memory-evidence";
    detail.textContent = note;
  }
  item.append(body, actionMenu(t("common.actions_of", { name: title ?? text.slice(0, 40) }), actions, [detail, extra]));
  return item;
}

/** Fill a section of a side panel and hide it while it is empty. */
function fillSection(section, items) {
  section.querySelector("ul").replaceChildren(...items);
  section.hidden = !items.length;
}

// Close the open ⋯ menus when the player clicks elsewhere.
document.addEventListener("click", (event) => {
  const chosen = event.target.closest(".item-menu-list button");
  for (const menu of document.querySelectorAll(".item-menu[open]")) {
    if (!menu.contains(event.target) || menu.contains(chosen)) menu.open = false;
  }
});

function fillGroup(group, items) {
  group.querySelector("ul").replaceChildren(...items);
  const summary = group.querySelector("summary");
  summary.textContent = `${t(summary.dataset.i18n)} · ${items.length}`;
  group.hidden = !items.length;
}

/** Render the small Markdown subset of the generated files: headings, paragraphs and lists. */
function renderMarkdown(target, text) {
  target.replaceChildren();
  let list = null;
  for (const line of text.split("\n").map((line) => line.trim())) {
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (!line || line.startsWith("<!--") || heading?.[1].length === 1) {
      list = null;
    } else if (heading) {
      const element = document.createElement(heading[1].length === 2 ? "h3" : "h4");
      element.textContent = heading[2];
      target.append(element);
      list = null;
    } else if (line.startsWith("- ")) {
      if (!list) target.append(list = document.createElement("ul"));
      const item = document.createElement("li");
      putText(item, line.slice(2));
      list.append(item);
    } else {
      const paragraph = document.createElement("p");
      putText(paragraph, line);
      target.append(paragraph);
      list = null;
    }
  }
}

/**
 * Keeps one view per owner, runs one request at a time on it and keeps a request alive
 * while the player switches views, so that coming back shows its outcome.
 */
function reviewPanel({ path, key = (scene) => scene.id, render, updateStatus, fallbackError, onReload }) {
  const requests = new Map();
  let current = null;

  async function perform(view, message, action) {
    if (view !== current || view.busy) return;
    view.busy = true;
    view.message = message;
    view.error = "";
    requests.set(view.key, view);
    updateStatus(view);
    try {
      await action();
    } catch (failure) {
      if (failure instanceof ApiError && [404, 409].includes(failure.status) && view.data) {
        try {
          view.data = await api(view.path());
          onReload?.(view.id);
        } catch {
          // Keep the error that caused the update to fail.
        }
      }
      view.message = "";
      view.error = failure instanceof ApiError ? failure.message : fallbackError;
    } finally {
      if (requests.get(view.key) === view) requests.delete(view.key);
      view.busy = false;
      view.loading = false;
      if (current === view) render(view);
    }
  }

  function open(scene, loadingMessage, loaded = null) {
    const owner = key(scene);
    const pending = requests.get(owner);
    if (loaded && pending?.loading) requests.delete(owner);
    const view = requests.get(owner) ?? {
      id: scene.id, key: owner, path: (part) => path(scene, part), busy: false,
      message: loaded?.message ?? "", error: "", data: loaded?.data ?? null,
    };
    current = view;
    render(view);
    if (view.busy || loaded) return;
    view.loading = true;
    void perform(view, loadingMessage, async () => {
      view.data = await api(view.path());
      view.message = "";
    });
  }

  return { perform, open, current: () => current };
}
