"use strict";

// The World window: every card of a world as forms, one tab per step of the guided creation. The Campaign window is
// the same window on a campaign's own copy of its world, with no guided creation.
// The backend reads and writes the Markdown cards; this window only sends and receives fields.

const EDITOR_TABS = ["world", "locations", "characters", "knowledge", "relations"];
// The tab where each check of an NPC shows; the checks of the other cards show on their own tab.
const CHARACTER_CHECK_TABS = {
  no_strengths: "characters", no_weakness: "characters", no_speech: "characters",
  no_inner_life: "characters", many_goals: "characters",
  no_public_text: "knowledge", unknown_place: "knowledge",
  one_sided: "relations", broken_link: "relations",
};
const WORLD_CHECK_TABS = { no_lore: "world", no_playable: "locations", no_characters: "characters" };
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
  // The campaign whose copy of the world the window edits, as the library lists it; null for a world.
  let campaign = null;
  // The cards created since the window opened, by kind.
  let created = {};
  // The memories of each character, read since the window opened, and the memory or profile form open in the tab.
  const memoryStates = new Map();
  // What of each character's memories its next turn receives in the open scene: null without one.
  const promptStates = new Map();
  let memoryForm = null;
  // The campaign's world state, read when the Campaign tab is first shown, and the fact or event form open in it.
  let worldState = null;
  // Who knows each event today, by event id.
  let worldKnowers = {};
  let worldForm = null;
  let onClose = null;

  const worldPath = () => (campaign
    ? `/api/editor/campaigns/${encodeURIComponent(campaign.id)}`
    : `/api/editor/worlds/${encodeURIComponent(data.id)}`);
  const characters = () => data?.characters ?? [];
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
    return characters().filter(({ id, form }) => self.id !== id && inside(form.public.home)).map(({ form }) => form.name);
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
      if (select && result.created) {
        selected[select] = result.created;
        created[select] = [...(created[select] ?? []), result.created];
      }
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

  const loadGallery = (kind, id) => api(castGalleryPath(data.id, campaign?.id, kind, id)).catch(() => null);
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
    button?.addEventListener("click", () => openImages(data.id, kind, id, name, show, campaign?.id ?? null));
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
    // The campaign's own data and the memories belong to a campaign: the World window has neither.
    const names = campaign ? ["campaign", ...EDITOR_TABS, "memories"] : EDITOR_TABS;
    tabs.replaceChildren(...names.map((name, index) => {
      // A campaign's copy is played already: its tabs show no progress of the guided creation.
      const guided = data && !campaign;
      const state = !guided ? "" : done || index < stepIndex ? "done" : index === stepIndex ? "current" : "";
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
    title.textContent = campaign ? t("editor.campaign_title", { name: campaign.name })
      : data ? t("editor.title", { name: data.lore.name }) : t("common.new_world");
    campaigns.hidden = !data?.campaigns.length;
    campaigns.textContent = data?.campaigns.length ? t("editor.campaigns", { names: data.campaigns.join(", ") }) : "";
    renderTabs();
    const view = { campaign: campaignTab, world: worldTab, locations: locationsTab, characters: charactersTab, knowledge: knowledgeTab,
      relations: relationsTab, memories: memoriesTab }[tab]();
    panel.replaceChildren(...[view, nextStep()].filter(Boolean));
    for (const element of panel.querySelectorAll("textarea")) grow(element);
    dirty = false;
  }

  function nextStep() {
    const index = EDITOR_TABS.indexOf(tab);
    if (!data || campaign) return null;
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
    const items = entries.flatMap((entry, index) => {
      const button = node("button", {
        type: "button", class: "editor-item", "aria-current": String(entry.id === selected[kind]),
        style: entry.depth ? `padding-inline-start: ${0.6 + entry.depth * 1.1}rem` : null,
      }, node("span", {}, entry.name), badge(entry.checks));
      button.addEventListener("click", () => {
        if (!leave()) return;
        selected[kind] = entry.id;
        render();
      });
      const startsGroup = entry.group && entry.group !== entries[index - 1]?.group;
      return startsGroup ? [node("h3", { class: "editor-group" }, entry.group), button] : [button];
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
    const form = location?.form ?? { name: "", description: "", playable: true, opening: "", rumors: [] };
    const name = input(form.name, { required: true, maxlength: 200 });
    const parent = location ? null : locationSelect("", { empty: t("editor.top_level") });
    const description = textarea(form.description, 6);
    const playable = node("input", { type: "checkbox", ".checked": form.playable });
    const opening = textarea(form.opening, 4, { maxlength: 4000 });
    const rumors = textarea((form.rumors ?? []).join("\n"), 3);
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
      const body = {
        name: name.value, description: description.value, playable: playable.checked, opening: opening.value,
        rumors: rumors.value.split("\n").map((line) => line.trim()).filter(Boolean),
      };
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
    field(t("editor.rumors"), rumors, t("editor.rumors_hint")),
    actions(submitButton(location ? t("common.save") : t("editor.create"))));
  }

  // Characters

  const emptyCharacter = () => ({
    name: "", intro: "", appearance: "", personality: "", strengths: "", weakness: "", speech: "",
    ambition: "", goals: [], fears: "", commitments: [],
    pending: [], mood: "", condition: "", tensions: [],
    public: { home: null, fame: [] }, relations: [], sections: [], revision: null,
  });

  /** Save an NPC's card with some fields changed; the other NPCs' cards change only from the Relations tab. */
  function saveCharacter(id, changes, keepAnswers = false) {
    const current = characters().find((entry) => entry.id === id)?.form ?? emptyCharacter();
    const relations = keepAnswers ? changes.relations : current.relations.map((row) => ({ ...row, reverse: null }));
    const form = { ...current, ...changes, relations };
    if (id) save(() => api(`${worldPath()}/characters/${encodeURIComponent(id)}`, form, "PUT"));
    else save(() => api(`${worldPath()}/characters`, form), { select: "characters" });
  }

  /** The characters of a list; in a campaign, those of the world first, then those created in the campaign. */
  function characterEntries(tabName) {
    const entries = characters().map(({ id, form, in_campaign: inCampaign }) => ({
      id, name: form.name, checks: checksFor("characters", id, tabName),
      group: campaign ? t(inCampaign ? "editor.group_campaign" : "editor.group_world") : null, inCampaign,
    }));
    return campaign ? [...entries.filter((entry) => !entry.inCampaign), ...entries.filter((entry) => entry.inCampaign)] : entries;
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
    // How the character is now: only a campaign's copy has it, and the app rewrites it at the end of each scene.
    if (campaign) Object.assign(fields, { mood: textarea(form.mood, 1), condition: textarea(form.condition, 1) });
    // One item per line.
    const lists = Object.fromEntries(["goals", "commitments", ...(campaign ? ["pending", "tensions"] : [])]
      .map((key) => [key, textarea(form[key].join("\n"), 3)]));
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
      campaign ? null : field(t("card.goals"), lists.goals, t("editor.goals_hint")),
      field(t("card.fears"), fields.fears),
      campaign ? field(t("card.tensions"), lists.tensions, t("editor.tensions_hint"))
        : field(t("card.commitments"), lists.commitments, t("editor.commitments_hint"))),
    campaign ? node("fieldset", { class: "editor-inner-life" },
      node("legend", {}, t("card.now")),
      node("p", { class: "notice" }, t("editor.now_hint")),
      field(t("card.pending"), lists.pending, t("editor.lines_hint")),
      field(t("card.goals"), lists.goals, t("editor.goals_hint")),
      field(t("card.commitments"), lists.commitments, t("editor.commitments_hint")),
      field(t("card.mood"), fields.mood),
      field(t("card.condition"), fields.condition),
      id ? cardHistory(id) : null) : null,
    node("details", { class: "editor-notes", open: Boolean(form.sections.length) },
      node("summary", {}, t("editor.notes")), node("p", { class: "notice" }, t("editor.notes_hint")), sections.element),
    actions(submitButton(id ? t("common.save") : t("editor.create"))));
  }

  /** The latest changes of a campaign card, by the app or by hand; the most recent can be undone. */
  function cardHistory(id) {
    const list = node("ul", { class: "memory-list" });
    const details = node("details", { class: "memory-group" }, node("summary", {}, t("editor.card_history")), list);
    const path = `/api/campaigns/${encodeURIComponent(campaign.id)}/characters/${encodeURIComponent(id)}/card-history`;
    const fill = (changes) => list.replaceChildren(...(changes.length ? changes.map((change) => {
      const labels = { body: "editor.card_text", reputation: "card.public" };
      const fields = change.fields.map((key) => t(labels[key] ?? `card.${key}`)).join(", ");
      const when = change.story_date ? `${storyDateLabel(change.story_date)} · ` : "";
      const undo = change.undoable ? node("button", { type: "button", class: "secondary" }, t("common.undo")) : null;
      undo?.addEventListener("click", () => {
        if (!leave()) return;
        void work(t("editor.saving"), async () => {
          fill(await api(`${path}/${encodeURIComponent(change.id)}/undo`, {}));
          data = await api(worldPath());
          changed = true;
          render();
        });
      });
      return node("li", { class: "memory-item" },
        node("p", {}, `${when}${t(change.origin === "model" ? "editor.changed_by_app" : "editor.changed_by_hand")}: ${fields}`),
        change.closed.length ? node("p", { class: "notice" }, change.closed.join("; ")) : null,
        undo);
    }) : [node("li", { class: "notice" }, t("editor.no_card_changes"))]));
    details.addEventListener("toggle", () => {
      if (details.open) void api(path).then(fill, () => fill([]));
    }, { once: true });
    return details;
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
   * inside it, knows what is said there.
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
      field(t("editor.home"), home, t("editor.home_hint")),
      node("span", { class: "field-label" }, t("editor.fame")),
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

  // Campaign

  const campaignWorldPath = (part = "") => `/api/campaigns/${encodeURIComponent(campaign.id)}/world${part ? `/${part}` : ""}`;

  function campaignTab() {
    return node("div", {}, campaignForm(), worldStateView());
  }

  /** The campaign's name and direction, which the narrator always receives. */
  function campaignForm() {
    const name = input(campaign.name, { required: true, maxlength: 80 });
    const direction = textarea(campaign.direction, 4, { maxlength: 4000, placeholder: t("campaign.direction_hint") });
    const mayLeave = node("input", { type: "checkbox", ".checked": campaign.characters_may_leave });
    return formElement(() => {
      void work(t("campaign.saving"), async () => {
        campaign = await api(`/api/campaigns/${encodeURIComponent(campaign.id)}`, {
          name: name.value.trim(), direction: direction.value.trim(), characters_may_leave: mayLeave.checked,
        }, "PUT");
        changed = true;
        render();
      });
    },
    field(t("campaign.name"), name),
    field(t("campaign.direction"), direction, t("campaign.direction_note")),
    node("label", { class: "end-option" }, mayLeave, node("span", {}, t("campaign.characters_may_leave"))),
    node("p", { class: "notice" }, t("campaign.characters_may_leave_note")),
    actions(submitButton(t("common.save"))));
  }

  function changeWorld(request) {
    void work(t("editor.saving"), async () => {
      worldState = await request();
      worldKnowers = await api(campaignWorldPath("knowers")).catch(() => ({}));
      worldForm = null;
      changed = true;
      render();
    });
  }

  function openWorldForm(kind, item = null) {
    if (!leave()) return;
    worldForm = { kind, item };
    render();
    panel.querySelector(".editor-world-state form textarea")?.focus();
  }

  function cancelWorldForm() {
    const cancel = node("button", { type: "button", class: "secondary" }, t("common.cancel"));
    cancel.addEventListener("click", () => {
      if (!leave()) return;
      worldForm = null;
      render();
    });
    return cancel;
  }

  function originNote({ origin, evidence }) {
    if (origin === "offscreen") return t("common.offscreen");
    if (!evidence) return t("common.written_by_hand");
    return t("world.evidence_in_scene", {
      scene: sceneLabel(evidence.session), number: evidence.message_number, quote: evidence.quote,
    });
  }

  function factItem(fact) {
    const remove = () => {
      if (!window.confirm(t("world.delete_fact_confirm", { subject: fact.subject }))) return;
      const query = new URLSearchParams({ kind: fact.kind, subject: fact.subject });
      changeWorld(deleteRequest(campaignWorldPath(`facts?${query}`)));
    };
    return panelItem({
      title: fact.subject, text: fact.text, note: originNote(fact),
      actions: [[t("common.edit"), () => openWorldForm("fact", fact)], [t("common.delete"), remove]],
    });
  }

  /** Who knows the event today: «Rowena (seen), Brom (from Tobren), Elowen (rumor)». */
  function knowersNote(event) {
    const knowers = worldKnowers[event.id] ?? [];
    if (!knowers.length) return "";
    const how = ({ how, source }) => (how === "told" && source ? t("world.told_by", { name: source }) : t(`world.how.${how}`));
    return t("world.knowers", { names: knowers.map((knower) => `${knower.name} (${how(knower)})`).join(", ") });
  }

  function eventItem(event) {
    const remove = () => {
      if (window.confirm(t("world.delete_event_confirm"))) {
        changeWorld(deleteRequest(campaignWorldPath(`events/${encodeURIComponent(event.id)}`)));
      }
    };
    return panelItem({
      text: event.text,
      note: [recordedDayLabel(event), KNOWN_BY[event.known_by], originNote(event), knowersNote(event)]
        .filter(Boolean).join(" · "),
      actions: [[t("common.edit"), () => openWorldForm("event", event)], [t("common.delete"), remove]],
    });
  }

  /** The world state of the campaign: the facts in force and the approved events, by date. */
  function worldStateView() {
    if (!worldState) {
      void Promise.all([api(campaignWorldPath()), api(campaignWorldPath("knowers")).catch(() => ({}))]).then(([loaded, knowers]) => {
        worldState = loaded;
        worldKnowers = knowers;
        if (tab === "campaign" && !dirty) render();
      }, (failure) => {
        error.textContent = failure instanceof ApiError ? failure.message : t("world.update_failed");
        error.hidden = false;
      });
      return node("p", { class: "notice" }, t("world.loading"));
    }
    const { facts, events } = worldState;
    const pending = [...facts, ...events].filter(({ status }) => status === "pending").length;
    const inForce = factsInForce(facts);
    const position = (event) => {
      const date = event.story_date ?? (event.day ? storyDateAt(event.day - 1) : null);
      return date ? storyDayIndex(date) : -1;
    };
    const approved = events.filter(({ status }) => status === "approved").sort((a, b) => position(a) - position(b));
    const addFact = node("button", { type: "button", class: "secondary" }, `+ ${t("world.add_fact")}`);
    addFact.addEventListener("click", () => openWorldForm("fact"));
    const addEvent = node("button", { type: "button", class: "secondary" }, `+ ${t("world.add_event")}`);
    addEvent.addEventListener("click", () => openWorldForm("event"));
    const form = worldForm && (worldForm.kind === "fact" ? factForm : eventForm)(worldForm.item);
    return node("div", { class: "editor-world-state" },
      node("h3", {}, t("world.state")),
      pending ? node("p", { class: "notice" }, t("world.pending_in_scene", { count: pending })) : null,
      form ?? actions(addFact, addEvent),
      memorySection(t("common.characters"), inForce.filter(({ kind }) => kind === "character").map(factItem)),
      memorySection(t("world.locations"), inForce.filter(({ kind }) => kind === "location").map(factItem)),
      memorySection(t("world.events"), approved.map(eventItem)),
      inForce.length || approved.length ? null : node("p", { class: "notice" }, t("world.empty")));
  }

  /** A fact written by hand, new or as a new version of the one in force for its character or place. */
  function factForm(fact) {
    const kind = node("select", { disabled: Boolean(fact) },
      new Option(t("common.character"), "character"), new Option(t("common.location"), "location"));
    kind.value = fact?.kind ?? "character";
    const subject = input(fact?.subject, { required: true, maxlength: 80, readonly: Boolean(fact) });
    const text = textarea(fact?.text, 4, { required: true, minlength: 8, maxlength: 800 });
    return formElement(() => changeWorld(() => api(campaignWorldPath("facts/manual"), {
      kind: kind.value, subject: subject.value.trim(), text: text.value.trim(),
    })),
    node("h3", {}, t(fact ? "world.edit_fact" : "world.add_fact")),
    field(t("world.entry"), kind),
    field(t("common.name"), subject),
    field(t("world.situation"), text),
    actions(submitButton(t("common.save")), cancelWorldForm()));
  }

  /** An event written by hand, or a change to the text and date of one, on any date. */
  function eventForm(event) {
    const start = event?.story_date ?? (event?.day ? storyDateAt(event.day - 1) : null) ?? worldState.today;
    const text = textarea(event?.text, 3, { required: true, minlength: 8, maxlength: 500 });
    const year = node("input", { type: "number", min: 1, step: 1, required: true, ".value": start.year,
      "aria-label": t("world.year") });
    const season = node("select", { "aria-label": t("world.season") },
      SEASONS.map((value) => new Option(t(`season.${value}`), value)));
    season.value = start.season;
    const day = node("input", { type: "number", min: 1, max: DAYS_PER_SEASON, step: 1, required: true,
      ".value": start.day, "aria-label": t("world.day") });
    const knownBy = node("select", {}, Object.entries(KNOWN_BY).map(([code, label]) => new Option(label, code)));
    knownBy.value = event?.known_by ?? "public";
    return formElement(() => {
      const storyDate = {
        year: Number(year.value), season: season.value, day: Number(day.value), moment: start.moment ?? "mattina",
      };
      const body = { text: text.value.trim(), story_date: storyDate, known_by: knownBy.value };
      changeWorld(event
        ? () => api(campaignWorldPath(`events/${encodeURIComponent(event.id)}`), { ...body, expected_text: event.text }, "PATCH")
        : () => api(campaignWorldPath("events/manual"), body));
    },
    node("h3", {}, t(event ? "world.edit_event" : "world.add_event")),
    field(t("world.event"), text),
    node("div", { class: "editor-field" }, node("span", {}, t("world.date")), node("div", { class: "editor-date" }, day, season, year)),
    field(t("world.known_by"), knownBy),
    actions(submitButton(t("common.save")), cancelWorldForm()));
  }

  // Memories

  const memoriesPath = (id, part = "") => `/api/campaigns/${encodeURIComponent(campaign.id)}/characters/`
    + `${encodeURIComponent(id)}/memories${part ? `/${part}` : ""}`;

  function memoriesTab() {
    if (!characters().length) return node("p", { class: "notice" }, t("editor.no_characters_yet"));
    return node("div", {}, node("p", { class: "notice" }, t("editor.memories_hint")),
      split("memories", characterEntries("memories"), null, memoriesPanel));
  }

  /** The memories and profile of a character, read when first shown since the window opened. */
  function memoriesPanel(id) {
    if (memoryForm?.character !== id) memoryForm = null;
    if (!promptStates.has(id)) {
      promptStates.set(id, undefined);
      void api(memoriesPath(id, "prompt")).then((prompt) => {
        promptStates.set(id, prompt);
        if (tab === "memories" && selected.memories === id && !dirty && memoryStates.has(id)) render();
      }, () => promptStates.delete(id));
    }
    const loaded = memoryStates.get(id);
    if (loaded) return memoriesView(id, loaded);
    void api(memoriesPath(id)).then((memories) => {
      memoryStates.set(id, memories);
      if (tab === "memories" && selected.memories === id && !dirty) render();
    }, (failure) => {
      error.textContent = failure instanceof ApiError ? failure.message : t("memories.update_failed");
      error.hidden = false;
    });
    return node("p", { class: "notice" }, t("memories.loading"));
  }

  function changeMemories(id, request) {
    void work(t("editor.saving"), async () => {
      memoryStates.set(id, await request());
      promptStates.delete(id);
      memoryForm = null;
      changed = true;
      render();
    });
  }

  const deleteRequest = (path) => () => requestJson(path, { method: "DELETE" });

  function openMemoryForm(character, kind, item = null) {
    if (!leave()) return;
    memoryForm = { character, kind, item };
    render();
    panel.querySelector(".editor-memories form textarea")?.focus();
  }

  function memoryActions(id, entry) {
    const path = (part = "") => memoriesPath(id, [encodeURIComponent(entry.id), part].filter(Boolean).join("/"));
    const remove = [t("common.delete"), () => {
      if (window.confirm(t("memories.delete_confirm"))) changeMemories(id, deleteRequest(path()));
    }];
    const status = (value) => () => changeMemories(id, () => api(path(), { status: value }, "PUT"));
    if (entry.status === "archived") return [[t("memories.restore"), status("approved")], remove];
    return [
      [t(entry.pinned ? "memories.unpin" : "memories.pin"),
        () => changeMemories(id, () => api(path("pin"), { pinned: !entry.pinned }, "PUT"))],
      [t("common.edit"), () => openMemoryForm(id, "memory", entry)],
      ...(entry.pinned ? [] : [[t("memories.archive"), status("archived")]]),
      remove,
    ];
  }

  function profileActions(id, version) {
    const section = version.person === null ? "" : `?${new URLSearchParams({ person: version.person })}`;
    return [
      [t("common.edit"), () => openMemoryForm(id, "profile", version)],
      [t("common.delete"), () => {
        if (window.confirm(t("memories.delete_section_confirm"))) {
          changeMemories(id, deleteRequest(memoriesPath(id, `profile/sections${section}`)));
        }
      }],
    ];
  }

  function memorySection(heading, items) {
    return items.length ? node("section", { class: "panel-section" }, node("h3", {}, heading),
      node("ul", { class: "memory-list" }, items)) : null;
  }

  function memoriesView(id, memories) {
    const { entries, faded } = memories;
    const pending = [...entries, ...memories.profile].filter(({ status }) => status === "pending").length;
    const approved = entries.filter(({ status }) => status === "approved");
    const archived = entries.filter(({ status }) => status === "archived");
    const prompt = promptStates.get(id);
    const inPrompt = prompt ? new Set(prompt.ids) : null;
    const promptMark = (item) => (!inPrompt || item.status !== "approved" || faded.includes(item.id) ? null
      : inPrompt.has(item.id) ? "in" : "out");
    const item = (entry) => memoryItem(entry, {
      entries, faded, sceneId: null, actions: memoryActions(id, entry), promptMark: promptMark(entry),
    });
    const inForce = profileInForce(memories.profile);
    const section = (version) => profileItem(version, entries, profileActions(id, version), promptMark(version));
    const remembered = approved.filter((entry) => !faded.includes(entry.id));
    const summary = prompt === null ? t("memories.prompt_no_scene") : prompt ? t(
      prompt.present ? "memories.prompt_summary" : "memories.prompt_summary_absent",
      {
        count: remembered.filter((entry) => inPrompt.has(entry.id)).length, total: remembered.length,
        tokens: prompt.tokens, budget: prompt.budget,
      },
    ) : null;
    const addMemory = node("button", { type: "button", class: "secondary" }, `+ ${t("memories.add")}`);
    addMemory.addEventListener("click", () => openMemoryForm(id, "memory"));
    const addProfile = node("button", { type: "button", class: "secondary" }, `+ ${t("memories.add_to_profile")}`);
    addProfile.addEventListener("click", () => openMemoryForm(id, "profile"));
    const form = memoryForm && (memoryForm.kind === "memory" ? memoryEntryForm : profileForm)(id, memoryForm.item);
    return node("div", { class: "editor-memories" },
      summary ? node("p", { class: "notice" }, summary) : null,
      pending ? node("p", { class: "notice" }, t("memories.pending_in_scene", { count: pending })) : null,
      form ?? actions(addMemory, addProfile),
      memorySection(t("character.what_they_think"), inForce.map(section)),
      memorySection(t("character.key_memories"), approved.filter(({ pinned }) => pinned).map(item)),
      memorySection(t("character.memories"), approved.filter(({ pinned }) => !pinned).map(item)),
      approved.length ? null : node("p", { class: "notice" }, t("character.no_memories")),
      archived.length ? node("details", { class: "memory-group" },
        node("summary", {}, `${t("character.archived_memories")} · ${archived.length}`),
        node("ul", { class: "memory-list" }, archived.map(item))) : null);
  }

  function cancelMemoryForm() {
    const cancel = node("button", { type: "button", class: "secondary" }, t("common.cancel"));
    cancel.addEventListener("click", () => {
      if (!leave()) return;
      memoryForm = null;
      render();
    });
    return cancel;
  }

  /** Edit a memory, or add one by hand, with a scene of the campaign where the character was and a reply in it. */
  function memoryEntryForm(id, entry) {
    const text = textarea(entry?.text, 3, { required: true, minlength: 8, maxlength: 500 });
    const source = input(entry?.source ?? t("memories.firsthand"), { required: true, minlength: 5, maxlength: 300 });
    const intensity = node("select", {}, ["light", "strong", "indelible"]
      .map((value) => new Option(t(`memories.intensity_${value}`), value)));
    intensity.value = entry?.intensity ?? "strong";
    const scenes = state.sessions.filter((scene) => scene.campaign === campaign.id && scene.characters.includes(id))
      .sort(byStoryDate);
    const scene = node("select", {}, new Option(t("memories.no_scene"), ""), scenes.map((option) => new Option(
      [option.date ? storyDateLabel(option.date) : "", sceneLabel(option.id)].filter(Boolean).join(" · "), option.id,
    )));
    const message = node("input", { type: "number", min: 1, step: 1, disabled: true });
    scene.addEventListener("change", () => {
      message.disabled = !scene.value;
      if (!scene.value) message.value = "";
    });
    return formElement(() => {
      const memory = { text: text.value.trim(), source: source.value.trim(), intensity: intensity.value };
      if (entry) {
        changeMemories(id, () => api(memoriesPath(id, `${encodeURIComponent(entry.id)}/text`), memory, "PUT"));
        return;
      }
      const reply = message.value ? Number(message.value) - 1 : null;
      changeMemories(id, () => api(memoriesPath(id, "manual"), { ...memory, session: scene.value || null, message: reply }));
    },
    node("h3", {}, t(entry ? "memories.edit" : "memories.add")),
    field(t("common.memory"), text),
    field(t("character.memory_source"), source),
    field(t("memories.intensity"), intensity),
    entry ? null : field(t("memories.scene"), scene, t("memories.scene_hint")),
    entry ? null : field(t("memories.message"), message, t("memories.message_hint")),
    actions(submitButton(t("common.save")), cancelMemoryForm()));
  }

  /** A profile section written by hand: a new version in force at once. */
  function profileForm(id, version) {
    const person = input(version?.person, { maxlength: 80, required: true });
    const bond = input(version?.bond, { maxlength: 40 });
    const text = textarea(version?.text, 5, { required: true, minlength: 20, maxlength: 1000 });
    return formElement(() => {
      changeMemories(id, () => api(memoriesPath(id, "profile/manual"), {
        person: person.value.trim(), bond: bond.value.trim(), text: text.value.trim(),
      }));
    },
    node("h3", {}, t(version ? "memories.edit_profile" : "memories.add_to_profile")),
    field(t("character.profile_person"), person),
    field(t("character.profile_bond"), bond),
    field(t("character.profile_text"), text),
    actions(submitButton(t("common.save")), cancelMemoryForm()));
  }

  // Window

  dialog.addEventListener("cancel", (event) => {
    if (!leave()) event.preventDefault();
  });
  byId("world-editor-close").addEventListener("click", (event) => {
    if (!leave()) event.preventDefault();
  });
  dialog.addEventListener("close", () => {
    if (changed) onChanged({ world: data?.id ?? null, campaign: campaign?.id ?? null });
    onClose?.(created);
    changed = false;
    onClose = null;
  });

  /**
   * Open a world at the first step of the guided creation it has not completed, or at the given tab; without a
   * world, create one. With a campaign, open its own copy of the world, at its setting or at the given tab.
   * card opens that tab on a card, newCard on a new one; onClose receives the ids of the cards created, by kind.
   */
  return async function open(
    { world = null, campaign: target = null } = {},
    { tab: startTab = null, card = null, newCard = false, onClose: closed = null } = {},
  ) {
    data = null;
    dirty = false;
    changed = false;
    campaign = target;
    created = {};
    memoryStates.clear();
    promptStates.clear();
    memoryForm = null;
    worldState = null;
    worldForm = null;
    onClose = closed;
    tab = "world";
    for (const key of Object.keys(selected)) delete selected[key];
    error.hidden = true;
    panel.replaceChildren();
    renderTabs();
    dialog.showModal();
    await work(t("common.loading"), async () => {
      loreTemplate ??= await api("/api/editor/lore-template");
      if (campaign || world) {
        data = await api(campaign ? worldPath() : `/api/editor/worlds/${encodeURIComponent(world)}`);
        tab = startTab ?? (campaign ? "campaign" : data.step === "done" ? "world" : data.step);
        if (newCard) selected[tab] = null;
        else if (card) selected[tab] = card;
      }
      render();
    });
  };
}
