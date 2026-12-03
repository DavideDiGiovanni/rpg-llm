"use strict";

// The World window: every card of a world as forms, one tab per step of the guided creation.
// The backend reads and writes the Markdown cards; this window only sends and receives fields.

const EDITOR_TABS = ["world", "locations", "characters", "knowledge", "relations", "players"];
// The tab where each check of an NPC shows; the checks of the other cards show on their own tab.
const CHARACTER_CHECK_TABS = {
  no_strengths: "characters", no_weakness: "characters", no_speech: "characters",
  no_inner_life: "characters", many_goals: "characters",
  no_public_text: "knowledge", unknown_place: "knowledge",
  one_sided: "relations", broken_link: "relations",
};
const WORLD_CHECK_TABS = { no_lore: "world", no_playable: "locations", no_characters: "characters", no_players: "players" };
const EVERYWHERE = "*";

/** An element with attributes, properties (prefixed with a dot, such as ".value") and children. */
function node(tag, attributes = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith(".")) element[name.slice(1)] = value;
    else element.setAttribute(name, value === true ? "" : value);
  }
  element.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
  return element;
}

/**
 * hooks.onChanged(world) follows any saved change, so the library can be read again;
 * hooks.openImages(world, kind, id, name, onChange) opens the gallery of a card.
 */
function setupWorldEditor({ onChanged, openImages }) {
  const dialog = byId("world-editor-dialog");
  const title = byId("world-editor-title");
  const tabs = byId("world-editor-tabs");
  const panel = byId("world-editor-panel");
  const progress = byId("world-editor-progress");
  const error = byId("world-editor-error");
  const campaigns = byId("world-editor-campaigns");
  let data = null;
  let tab = "world";
  // The card shown in each tab with a list: an id, or null for a new card.
  const selected = {};
  // The NPCs open in the Knowledge tab, kept across saves.
  const openKnowledge = new Set();
  let dirty = false;
  let changed = false;
  let working = false;
  let loreTemplate = null;

  const worldPath = () => `/api/editor/worlds/${encodeURIComponent(data.id)}`;
  const characters = () => data?.characters ?? [];
  const players = () => data?.players ?? [];
  const characterName = (id) => characters().find((entry) => entry.id === id)?.form.name ?? id;
  const locationName = (id) => data.locations.find((location) => location.id === id)?.form.name ?? id;

  function locationLabel(id) {
    const segments = id.split("/");
    return segments.map((_, index) => locationName(segments.slice(0, index + 1).join("/"))).join(" › ");
  }

  function sortedLocations() {
    return [...data.locations].sort((a, b) => locationLabel(a.id).localeCompare(locationLabel(b.id)));
  }

  /** The people who know what is said in an area: who lives there or in a location inside it, but the card itself. */
  function peopleLivingIn(area, self) {
    const inside = (home) => home && (home === area || home.startsWith(`${area}/`));
    const others = (kind, entries) => entries.filter(({ id, form }) => !(self.kind === kind && self.id === id)
      && inside(form.public.home)).map(({ form }) => form.name);
    return [...others("characters", characters()), ...others("players", players())];
  }

  function knowersText(area, self) {
    if (area === EVERYWHERE) return t("editor.known_by_everyone");
    if (!area) return "";
    const names = peopleLivingIn(area, self);
    return names.length ? t("editor.known_by", { names: names.join(", ") }) : t("editor.known_by_nobody");
  }

  function checksFor(kind, id, tabName) {
    return (data?.checks ?? []).filter((check) => {
      if (check.kind !== kind || check.id !== id) return false;
      if (kind === "characters") return (CHARACTER_CHECK_TABS[check.key] ?? "characters") === tabName;
      if (kind === "world") return WORLD_CHECK_TABS[check.key] === tabName;
      return true;
    });
  }

  function checkList(checks) {
    if (!checks.length) return null;
    return node("ul", { class: "editor-checks" }, checks.map((check) => node(
      "li", { class: `editor-check ${check.severity}` }, t(`editor.check.${check.key}`, check.params),
    )));
  }

  function badge(checks) {
    const count = checks.filter(({ severity }) => severity !== "hint").length;
    return count ? node("span", { class: "editor-badge", "aria-label": t("editor.to_fix", { count }) }, String(count)) : null;
  }

  async function work(message, action) {
    if (working) return;
    working = true;
    progress.textContent = message;
    error.hidden = true;
    try {
      await action();
    } catch (failure) {
      error.textContent = failure instanceof ApiError ? failure.message : t("common.failed_retry");
      error.hidden = false;
    } finally {
      working = false;
      progress.textContent = "";
    }
  }

  function leave() {
    if (dirty && !window.confirm(t("editor.discard"))) return false;
    dirty = false;
    return true;
  }

  function save(request, { select = null } = {}) {
    void work(t("editor.saving"), async () => {
      const result = await request();
      data = result;
      changed = true;
      dirty = false;
      if (select) selected[select] = result.created ?? selected[select];
      render();
    });
  }

  // Fields

  function field(label, control, hint = "") {
    return node("label", { class: "editor-field" }, node("span", {}, label), control,
      hint ? node("span", { class: "notice" }, hint) : null);
  }

  const input = (value, attributes = {}) => node("input", { type: "text", ".value": value ?? "", maxlength: 4000, ...attributes });
  const textarea = (value, rows, attributes = {}) => {
    const element = node("textarea", { rows, ".value": value ?? "", class: "editor-grow", ...attributes });
    element.addEventListener("input", () => grow(element));
    return element;
  };

  /** Fit a text area to its text; the player can still make it taller by dragging its corner. */
  function grow(element) {
    element.style.height = "";
    element.style.height = `${element.scrollHeight + 2}px`;
  }

  function locationSelect(value, { empty = t("editor.elsewhere"), everywhere = false, exclude = null } = {}) {
    const options = [new Option(empty, "")];
    if (everywhere) options.push(new Option(t("editor.everywhere"), EVERYWHERE));
    for (const location of sortedLocations()) {
      if (exclude && (location.id === exclude || location.id.startsWith(`${exclude}/`))) continue;
      options.push(new Option(locationLabel(location.id), location.id));
    }
    const select = node("select", {}, options);
    select.value = value ?? "";
    return select;
  }

  const loadGallery = (kind, id) => api(galleryPath(data.id, kind, id)).catch(() => null);
  const primaryImage = (gallery) => gallery?.images.find((entry) => entry.name === gallery.primary) ?? null;

  /** Show in image the thumbnail of a card's main image, hidden while it loads and when the card has none. */
  function showThumbnail(image, kind, id, gallery = null) {
    const card = kind && id ? `${kind}:${id}` : "";
    image.dataset.card = card;
    image.hidden = true;
    if (!card) return;
    void (gallery ?? loadGallery(kind, id)).then((loaded) => {
      const primary = primaryImage(loaded);
      if (!primary || image.dataset.card !== card) return;
      image.src = `${primary.url}/thumbnail`;
      image.hidden = false;
    });
  }

  /** The main image of a card, with the button that opens its gallery unless the gallery is managed elsewhere. */
  function imagesBlock(kind, id, name, { withButton = true, gallery = loadGallery(kind, id) } = {}) {
    const image = node("img", { class: "editor-image", alt: t("portraits.image_of", { name }), hidden: true });
    const show = (loaded) => {
      const primary = primaryImage(loaded);
      if (primary) image.src = primary.url;
      image.hidden = !primary;
    };
    const button = withButton ? node("button", { type: "button", class: "secondary" }, t("common.portraits")) : null;
    button?.addEventListener("click", () => openImages(data.id, kind, id, name, show));
    void gallery.then(show);
    return node("div", { class: "editor-images" }, image, button);
  }

  function actions(...buttons) {
    return node("div", { class: "modal-actions" }, buttons);
  }

  const submitButton = (label) => node("button", { class: "primary", type: "submit" }, label);

  // Tabs

  function renderTabs() {
    const stepIndex = data ? EDITOR_TABS.indexOf(data.step === "done" ? EDITOR_TABS.at(-1) : data.step) : 0;
    const done = data?.step === "done";
    tabs.replaceChildren(...EDITOR_TABS.map((name, index) => {
      const state = !data ? "" : done || index < stepIndex ? "done" : index === stepIndex ? "current" : "";
      const button = node("button", {
        type: "button", role: "tab", class: state, "aria-selected": String(name === tab), disabled: !data && name !== "world",
      }, t(`editor.tab_${name}`));
      button.addEventListener("click", () => {
        if (name === tab || !leave()) return;
        tab = name;
        render();
      });
      return button;
    }));
  }

  function render() {
    title.textContent = data ? t("editor.title", { name: data.lore.name }) : t("common.new_world");
    campaigns.hidden = !data?.campaigns.length;
    campaigns.textContent = data?.campaigns.length ? t("editor.campaigns", { names: data.campaigns.join(", ") }) : "";
    renderTabs();
    const view = { world: worldTab, locations: locationsTab, characters: charactersTab, knowledge: knowledgeTab,
      relations: relationsTab, players: playersTab }[tab]();
    panel.replaceChildren(...[view, nextStep()].filter(Boolean));
    for (const element of panel.querySelectorAll("textarea")) grow(element);
    dirty = false;
  }

  function nextStep() {
    const index = EDITOR_TABS.indexOf(tab);
    if (!data) return null;
    if (index === EDITOR_TABS.length - 1) {
      return data.step === "done" ? node("p", { class: "notice editor-ready" }, t("editor.ready")) : null;
    }
    const button = node("button", { class: "secondary editor-next", type: "button" },
      t("editor.next", { step: t(`editor.tab_${EDITOR_TABS[index + 1]}`) }));
    button.addEventListener("click", () => {
      if (!leave()) return;
      tab = EDITOR_TABS[index + 1];
      render();
    });
    return button;
  }

  /** A list of cards beside the form of the selected one, with a button for a new card. */
  function split(kind, entries, newLabel, form) {
    if (!(kind in selected) || (selected[kind] !== null && !entries.some(({ id }) => id === selected[kind]))) {
      selected[kind] = entries[0]?.id ?? null;
    }
    const items = entries.map((entry) => {
      const button = node("button", {
        type: "button", class: "editor-item", "aria-current": String(entry.id === selected[kind]),
        style: entry.depth ? `padding-inline-start: ${0.6 + entry.depth * 1.1}rem` : null,
      }, node("span", {}, entry.name), badge(entry.checks));
      button.addEventListener("click", () => {
        if (!leave()) return;
        selected[kind] = entry.id;
        render();
      });
      return button;
    });
    const create = newLabel ? node("button", { type: "button", class: "secondary" }, `+ ${newLabel}`) : null;
    create?.addEventListener("click", () => {
      if (!leave()) return;
      selected[kind] = null;
      render();
    });
    return node("div", { class: "editor-split" }, node("nav", { class: "editor-list" }, items, create), form(selected[kind]));
  }

  function formElement(onSubmit, ...children) {
    const form = node("form", { class: "editor-form" }, children);
    form.addEventListener("input", () => { dirty = true; });
    form.addEventListener("change", () => { dirty = true; });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      onSubmit();
    });
    return form;
  }

  // World

  function worldTab() {
    const lore = data?.lore ?? loreTemplate;
    const name = input(data ? lore.name : "", { required: true, maxlength: 200 });
    const intro = textarea(lore.intro, 3, { placeholder: lore.intro_hint });
    const sections = sectionList(lore.sections);
    return formElement(() => {
      const form = { name: name.value, intro: intro.value, sections: sections.value() };
      if (data) {
        save(() => api(`${worldPath()}/lore`, form, "PUT"));
        return;
      }
      void work(t("editor.saving"), async () => {
        data = await api("/api/editor/worlds", form);
        changed = true;
        tab = "locations";
        render();
      });
    },
    checkList(data ? checksFor("world", data.id, "world") : []),
    node("p", { class: "notice" }, t("editor.text_hint")),
    field(t("common.name"), name),
    field(t("editor.world_intro"), intro),
    sections.element,
    actions(submitButton(data ? t("common.save") : t("editor.create_world"))));
  }

  /** Sections with a title and a text, with a button for a new one; those without a title are left out. */
  function sectionList(initial) {
    const sections = node("div", { class: "editor-sections" }, initial.map(sectionField));
    const add = node("button", { type: "button", class: "secondary" }, `+ ${t("editor.add_section")}`);
    add.addEventListener("click", () => {
      const section = sectionField({ title: "", text: "", fixed: false, hint: "" });
      sections.append(section);
      grow(section.querySelector("textarea"));
      section.querySelector("input").focus();
      dirty = true;
    });
    const value = () => [...sections.children].map((section) => section.section()).filter(({ title }) => title.trim());
    return { element: node("div", {}, sections, add), value };
  }

  /** A section of a card: those of the template keep their title, the others can be renamed or removed. */
  function sectionField(section) {
    const text = textarea(section.text, 3, { placeholder: (section.hint ?? "").replace(/[[\]]/g, "") });
    if (section.fixed) {
      const element = field(section.title, text);
      element.section = () => ({ title: section.title, text: text.value });
      return element;
    }
    const title = input(section.title, { maxlength: 200, placeholder: t("editor.section_title"), "aria-label": t("editor.section_title") });
    const remove = node("button", { type: "button", class: "secondary editor-remove", "aria-label": t("editor.remove") }, "×");
    const element = node("div", { class: "editor-field" }, node("div", { class: "editor-relation-fields" }, title, remove), text);
    remove.addEventListener("click", () => {
      element.remove();
      dirty = true;
    });
    element.section = () => ({ title: title.value, text: text.value });
    return element;
  }

  // Locations

  function locationsTab() {
    const entries = sortedLocations().map((location) => ({
      id: location.id, name: location.form.name, depth: location.id.split("/").length - 1,
      checks: checksFor("locations", location.id, "locations"),
    }));
    return node("div", {}, checkList(checksFor("world", data.id, "locations")),
      split("locations", entries, t("editor.new_location"), locationForm));
  }

  function locationForm(id) {
    const location = data.locations.find((entry) => entry.id === id);
    const form = location?.form ?? { name: "", description: "", playable: true, opening: "" };
    const name = input(form.name, { required: true, maxlength: 200 });
    const parent = location ? null : locationSelect("", { empty: t("editor.top_level") });
    const description = textarea(form.description, 6);
    const playable = node("input", { type: "checkbox", ".checked": form.playable });
    const opening = textarea(form.opening, 4, { maxlength: 4000 });
    const openingField = field(t("editor.opening"), opening, t("editor.opening_hint"));
    const suspended = node("p", { class: "notice" }, t("editor.opening_suspended"));
    // A location that is no longer playable keeps its opening, read-only, for when it is playable again.
    const showOpening = () => {
      opening.readOnly = !playable.checked;
      openingField.hidden = !playable.checked && !opening.value.trim();
      suspended.hidden = playable.checked || openingField.hidden;
      grow(opening);
    };
    playable.addEventListener("change", showOpening);
    showOpening();
    return formElement(() => {
      const body = { name: name.value, description: description.value, playable: playable.checked, opening: opening.value };
      if (location) {
        save(() => api(`${worldPath()}/locations/${id.split("/").map(encodeURIComponent).join("/")}`, body, "PUT"));
      } else {
        save(() => api(`${worldPath()}/locations`, { ...body, parent: parent.value || null }), { select: "locations" });
      }
    },
    location ? imagesBlock("locations", id, form.name, { withButton: false }) : null,
    checkList(location ? checksFor("locations", id, "locations") : []),
    field(t("common.name"), name),
    location
      ? (location.parent ? node("p", { class: "notice" }, t("editor.inside", { place: locationLabel(location.parent) })) : null)
      : field(t("editor.inside_field"), parent),
    field(t("editor.description"), description, t("editor.location_hint")),
    node("label", { class: "end-option" }, playable, node("span", {}, t("editor.playable"))),
    openingField, suspended,
    actions(submitButton(location ? t("common.save") : t("editor.create"))));
  }

  // Characters

  const emptyCharacter = () => ({
    name: "", intro: "", appearance: "", personality: "", strengths: "", weakness: "", speech: "",
    ambition: "", goals: [], fears: "", commitments: [],
    public: { home: null, fame: [] }, relations: [], sections: [],
  });

  /** Save an NPC's card with some fields changed; the other NPCs' cards change only from the Relations tab. */
  function saveCharacter(id, changes, keepAnswers = false) {
    const current = characters().find((entry) => entry.id === id)?.form ?? emptyCharacter();
    const relations = keepAnswers ? changes.relations : current.relations.map((row) => ({ ...row, reverse: null }));
    const form = { ...current, ...changes, relations };
    if (id) save(() => api(`${worldPath()}/characters/${encodeURIComponent(id)}`, form, "PUT"));
    else save(() => api(`${worldPath()}/characters`, form), { select: "characters" });
  }

  function characterEntries(tabName) {
    return characters().map(({ id, form }) => ({ id, name: form.name, checks: checksFor("characters", id, tabName) }));
  }

  function charactersTab() {
    return node("div", {}, checkList(checksFor("world", data.id, "characters")),
      split("characters", characterEntries("characters"), t("common.new_character"), characterForm));
  }

  function characterForm(id) {
    const form = characters().find((entry) => entry.id === id)?.form ?? emptyCharacter();
    const fields = {
      name: input(form.name, { required: true, maxlength: 200 }),
      intro: textarea(form.intro, 2),
      appearance: textarea(form.appearance, 4),
      personality: textarea(form.personality, 5),
      strengths: textarea(form.strengths, 2),
      weakness: textarea(form.weakness, 2),
      speech: textarea(form.speech, 2),
      ambition: textarea(form.ambition, 2),
      fears: textarea(form.fears, 2),
    };
    // One goal or commitment per line.
    const lists = { goals: textarea(form.goals.join("\n"), 3), commitments: textarea(form.commitments.join("\n"), 3) };
    const sections = sectionList(form.sections);
    return formElement(() => {
      const values = Object.fromEntries(Object.entries(fields).map(([key, control]) => [key, control.value]));
      const items = Object.fromEntries(Object.entries(lists).map(([key, control]) => [
        key, control.value.split("\n").map((line) => line.trim()).filter(Boolean),
      ]));
      saveCharacter(id, { ...values, ...items, sections: sections.value() });
    },
    id ? imagesBlock("characters", id, form.name) : null,
    checkList(id ? checksFor("characters", id, "characters") : []),
    field(t("editor.npc_name"), fields.name, t("editor.npc_name_hint")),
    field(t("editor.intro"), fields.intro, t("editor.intro_hint")),
    field(t("editor.appearance"), fields.appearance),
    field(t("editor.personality"), fields.personality, t("editor.personality_hint")),
    field(t("editor.strengths"), fields.strengths),
    field(t("editor.weakness"), fields.weakness),
    field(t("editor.speech"), fields.speech),
    node("fieldset", { class: "editor-inner-life" },
      node("legend", {}, t("card.inner_life")),
      node("p", { class: "notice" }, t("editor.inner_life_hint")),
      field(t("card.ambition"), fields.ambition, t("editor.ambition_hint")),
      field(t("card.goals"), lists.goals, t("editor.goals_hint")),
      field(t("card.fears"), fields.fears),
      field(t("card.commitments"), lists.commitments, t("editor.commitments_hint"))),
    node("details", { class: "editor-notes", open: Boolean(form.sections.length) },
      node("summary", {}, t("editor.notes")), node("p", { class: "notice" }, t("editor.notes_hint")), sections.element),
    actions(submitButton(id ? t("common.save") : t("editor.create"))));
  }

  // Knowledge

  function knowledgeTab() {
    const intro = node("p", { class: "notice" }, t("editor.knowledge_hint"));
    if (!characters().length) return node("div", {}, intro, node("p", { class: "notice" }, t("editor.no_characters_yet")));
    const byHome = new Map();
    for (const character of characters()) {
      const home = character.form.public.home ?? "";
      if (!byHome.has(home)) byHome.set(home, []);
      byHome.get(home).push(character);
    }
    // Those who live elsewhere come first.
    const homeLabel = (home) => (home ? locationLabel(home) : "");
    const homes = [...byHome.keys()].sort((a, b) => homeLabel(a).localeCompare(homeLabel(b)));
    return node("div", { class: "editor-knowledge" }, intro, homes.map((home) => node("section", { class: "editor-knowledge-group" },
      node("h3", {}, home ? locationLabel(home) : t("editor.elsewhere")),
      byHome.get(home).sort((a, b) => a.form.name.localeCompare(b.form.name)).map(({ id, form }) => knowledgeCard(id, form)))));
  }

  /** A collapsible card: closed it shows the thumbnail and name; it opens by itself while something is to fix. */
  function knowledgeCard(id, form) {
    const checks = checksFor("characters", id, "knowledge");
    const gallery = loadGallery("characters", id);
    const thumbnail = node("img", { class: "avatar", alt: "", hidden: true });
    showThumbnail(thumbnail, "characters", id, gallery);
    const open = openKnowledge.has(id) || checks.some(({ severity }) => severity !== "hint");
    const card = node("details", { class: "editor-card editor-knowledge-card", open },
      node("summary", {}, thumbnail, node("span", {}, form.name), badge(checks)),
      node("div", { class: "editor-knowledge-body" },
        imagesBlock("characters", id, form.name, { withButton: false, gallery }), knowledgeForm(id, form, checks)));
    card.addEventListener("toggle", () => {
      if (card.open) openKnowledge.add(id);
      else openKnowledge.delete(id);
    });
    return card;
  }

  function knowledgeForm(id, form, checks) {
    const publicFields = fameFields(form.public, { kind: "characters", id });
    return formElement(() => saveCharacter(id, { public: publicFields.value() }),
    checkList(checks),
    publicFields.element,
    actions(submitButton(t("common.save"))));
  }

  /**
   * Where a character lives and what is said of it, area by area: whoever lives in an area, or in a location
   * inside it, knows what is said there. The same fields serve NPCs and player characters.
   */
  function fameFields(public_, self) {
    const home = locationSelect(public_.home);
    const entries = node("div", { class: "editor-fame" });
    for (const entry of public_.fame) entries.append(fameRow(entry, self));
    const add = node("button", { type: "button", class: "secondary" }, `+ ${t("editor.add_fame")}`);
    add.addEventListener("click", () => {
      // The first entry is usually what is said where the character lives.
      const place = entries.children.length ? null : home.value || null;
      const row = fameRow({ place, everywhere: false, text: "" }, self);
      entries.append(row);
      grow(row.querySelector("textarea"));
      row.querySelector("textarea").focus();
      dirty = true;
    });
    const element = node("div", { class: "editor-public" },
      field(t("editor.home"), home, t(self.kind === "players" ? "editor.player_home_hint" : "editor.home_hint")),
      node("span", { class: "field-label" }, t(self.kind === "players" ? "editor.reputation" : "editor.fame")),
      node("p", { class: "notice" }, t("editor.fame_hint")),
      entries, add);
    const value = () => ({
      home: home.value || null,
      fame: [...entries.children].map((row) => row.entry()).filter((entry) => entry.text.trim()),
    });
    return { element, value };
  }

  function fameRow(entry, self) {
    const place = locationSelect(entry.everywhere ? EVERYWHERE : entry.place, { empty: t("editor.choose_place"), everywhere: true });
    const text = textarea(entry.text, 2, { placeholder: t("editor.fame_text_hint") });
    const knowers = node("p", { class: "notice" });
    const showKnowers = () => { knowers.textContent = knowersText(place.value, self); };
    place.addEventListener("change", showKnowers);
    showKnowers();
    const remove = node("button", { type: "button", class: "secondary editor-remove", "aria-label": t("editor.remove") }, "×");
    const row = node("div", { class: "editor-card" }, node("div", { class: "editor-relation-fields" }, place, remove), knowers, text);
    remove.addEventListener("click", () => {
      row.remove();
      dirty = true;
    });
    row.entry = () => ({
      place: place.value && place.value !== EVERYWHERE ? place.value : null,
      everywhere: place.value === EVERYWHERE, text: text.value,
    });
    return row;
  }

  // Relations

  function relationsTab() {
    const intro = node("p", { class: "notice" }, t("editor.relations_hint"));
    if (!characters().length) return node("div", {}, intro, node("p", { class: "notice" }, t("editor.no_characters_yet")));
    return node("div", {}, intro, split("relations", characterEntries("relations"), null, relationsForm));
  }

  function targetKey(target) {
    return target ? `${target.kind}:${target.id}` : "";
  }

  /** What the other NPC feels for this one, from the other NPC's own card. */
  function answerOf(otherId, id) {
    const row = characters().find((entry) => entry.id === otherId)?.form.relations
      .find((relation) => relation.target?.kind === "characters" && relation.target.id === id && (relation.bond || relation.text));
    return { bond: row?.bond ?? "", text: row?.text ?? "" };
  }

  function relationsForm(id) {
    const form = characters().find((entry) => entry.id === id)?.form;
    const rows = node("div", { class: "editor-relations" });
    for (const relation of form.relations) rows.append(relationRow(id, form.name, relation));
    const add = node("button", { type: "button", class: "secondary" }, `+ ${t("editor.add_relation")}`);
    add.addEventListener("click", () => {
      const row = relationRow(id, form.name, { target: null, name: "", bond: "", text: "", reverse: null });
      rows.append(row);
      for (const element of row.querySelectorAll("textarea")) grow(element);
      dirty = true;
    });
    return formElement(() => {
      const relations = [...rows.children].map((row) => row.relation()).filter(Boolean);
      saveCharacter(id, { relations }, true);
    },
    node("h3", {}, form.name),
    imagesBlock("characters", id, form.name, { withButton: false }),
    checkList(checksFor("characters", id, "relations")),
    rows, add,
    actions(submitButton(t("common.save"))));
  }

  function relationRow(id, name, relation) {
    const person = node("select", { "aria-label": t("editor.person") },
      new Option(t("editor.choose_person"), ""),
      node("optgroup", { label: t("common.characters") }, characters().filter((entry) => entry.id !== id)
        .map((entry) => new Option(entry.form.name, `characters:${entry.id}`))),
      node("optgroup", { label: t("editor.players") }, players().map((entry) => new Option(entry.form.name, `players:${entry.id}`))),
      node("optgroup", { label: t("editor.others") }, new Option(t("editor.other_person"), "other")));
    person.value = relation.target ? targetKey(relation.target) : relation.name ? "other" : "";
    const otherName = input(relation.target ? "" : relation.name, { placeholder: t("editor.other_person_hint"), maxlength: 200 });
    const bond = input(relation.bond, { placeholder: t("editor.bond_hint"), maxlength: 80 });
    const text = textarea(relation.text, 1, { placeholder: t("editor.feeling_hint"), maxlength: 4000 });
    const answerLabel = node("span", { class: "field-label" });
    const answerBond = input(relation.reverse?.bond, { placeholder: t("editor.bond_hint"), maxlength: 80 });
    const answerText = textarea(relation.reverse?.text, 1, { placeholder: t("editor.answer_hint"), maxlength: 4000 });
    const answer = node("div", { class: "editor-answer" }, answerLabel, node("div", { class: "editor-relation-fields" }, answerBond, answerText));
    const remove = node("button", { type: "button", class: "secondary editor-remove", "aria-label": t("editor.remove") }, "×");
    const thumbnail = node("img", { class: "avatar", alt: "", hidden: true });
    const row = node("div", { class: "editor-relation" },
      node("div", { class: "editor-relation-fields" }, thumbnail, person, otherName, bond, text, remove), answer);

    function update(prefill) {
      const [kind, otherId] = person.value.split(":");
      showThumbnail(thumbnail, kind, otherId);
      otherName.hidden = person.value !== "other";
      answer.hidden = kind !== "characters";
      if (kind === "characters") {
        answerLabel.textContent = t("editor.answer", { other: characterName(otherId), name: name || t("editor.this_character") });
        if (prefill) {
          const current = answerOf(otherId, id);
          answerBond.value = current.bond;
          answerText.value = current.text;
        }
      }
    }
    person.addEventListener("change", () => update(true));
    remove.addEventListener("click", () => {
      row.remove();
      dirty = true;
    });
    update(false);
    row.relation = () => {
      if (!person.value) return null;
      const [kind, otherId] = person.value.split(":");
      if (person.value === "other") {
        return otherName.value.trim()
          ? { target: null, name: otherName.value, bond: bond.value, text: text.value, reverse: null } : null;
      }
      return {
        target: { kind, id: otherId }, name: "", bond: bond.value, text: text.value,
        reverse: kind === "characters" ? { bond: answerBond.value, text: answerText.value } : null,
      };
    };
    return row;
  }

  // Players

  function playersTab() {
    const entries = players().map(({ id, form }) => ({ id, name: form.name, checks: checksFor("players", id, "players") }));
    return node("div", {}, checkList(checksFor("world", data.id, "players")),
      split("players", entries, t("common.new_player"), playerForm));
  }

  function playerForm(id) {
    const form = players().find((entry) => entry.id === id)?.form
      ?? { name: "", description: "", public: { home: null, fame: [] }, private_notes: "" };
    const name = input(form.name, { required: true, maxlength: 200 });
    const description = textarea(form.description, 6);
    const publicFields = fameFields(form.public, { kind: "players", id });
    const privateNotes = textarea(form.private_notes, 4);
    return formElement(() => {
      const body = { name: name.value, description: description.value, public: publicFields.value(), private_notes: privateNotes.value };
      if (id) save(() => api(`${worldPath()}/players/${encodeURIComponent(id)}`, body, "PUT"));
      else save(() => api(`${worldPath()}/players`, body), { select: "players" });
    },
    id ? imagesBlock("players", id, form.name) : null,
    checkList(id ? checksFor("players", id, "players") : []),
    field(t("common.name"), name),
    field(t("editor.player_description"), description, t("editor.player_description_hint")),
    publicFields.element,
    field(t("editor.private_notes"), privateNotes, t("editor.private_notes_hint")),
    actions(submitButton(id ? t("common.save") : t("editor.create"))));
  }

  // Window

  dialog.addEventListener("cancel", (event) => {
    if (!leave()) event.preventDefault();
  });
  byId("world-editor-close").addEventListener("click", (event) => {
    if (!leave()) event.preventDefault();
  });
  dialog.addEventListener("close", () => {
    if (changed) onChanged(data?.id ?? null);
    changed = false;
  });

  /**
   * Open a world at the first step of the guided creation it has not completed, or at the given tab;
   * newCard opens that tab on a new card. Without a world, create one.
   */
  return async function open(world = null, { tab: startTab = null, newCard = false } = {}) {
    data = null;
    dirty = false;
    changed = false;
    tab = "world";
    for (const key of Object.keys(selected)) delete selected[key];
    error.hidden = true;
    panel.replaceChildren();
    renderTabs();
    dialog.showModal();
    await work(t("common.loading"), async () => {
      loreTemplate ??= await api("/api/editor/lore-template");
      if (world) {
        data = await api(`/api/editor/worlds/${encodeURIComponent(world)}`);
        tab = startTab ?? (data.step === "done" ? "world" : data.step);
        if (newCard) selected[tab] = null;
      }
      render();
    });
  };
}
