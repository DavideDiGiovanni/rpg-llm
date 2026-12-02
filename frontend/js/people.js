"use strict";

// The Characters window of a campaign: the people who entered the story, their aliases and their relations,
// as a list and as a graph.

const PERSON_STATUS = { met: t("people.status_met"), named: t("people.status_named"), hidden: t("people.status_hidden") };
const RELATION_ORIGIN = { card: t("people.from_card"), campaign: t("common.in_campaign") };
const GRAPH_STYLE = [
  {
    selector: "node",
    style: {
      label: "data(name)", color: "#f5e8d8", "font-size": 13, "text-valign": "bottom", "text-margin-y": 6,
      "text-background-color": "#191513", "text-background-opacity": 0.8, "text-background-padding": 2,
      "background-color": "#7d7066", "border-width": 2, "border-color": "#49382d", width: 56, height: 56,
    },
  },
  { selector: "node[thumbnail]", style: { "background-image": "data(thumbnail)", "background-fit": "cover" } },
  { selector: "node.met", style: { "border-color": "#e7b879", "border-width": 3 } },
  { selector: "node.met[!thumbnail]", style: { "background-color": "#e7b879" } },
  { selector: "node.player", style: { "border-color": "#8fc1e3" } },
  { selector: "node.player[!thumbnail]", style: { "background-color": "#8fc1e3" } },
  { selector: "node.named", style: { opacity: 0.75, "background-image-opacity": 0.35 } },
  { selector: "node.hidden", style: { opacity: 0.4, "background-image-opacity": 0.2 } },
  {
    selector: "edge",
    style: {
      width: 1.5, "curve-style": "bezier", "control-point-step-size": 40, "line-color": "#bca995",
      "target-arrow-color": "#bca995", "target-arrow-shape": "triangle", "font-size": 11,
      color: "#bca995", "text-background-color": "#201a17",
      "text-background-opacity": 1, "text-background-padding": 2,
    },
  },
  { selector: "edge.card", style: { "line-style": "dashed" } },
  // With many relations the labels would overlap: they show for the people in focus.
  { selector: "edge.labelled, edge.focused", style: { label: "data(label)" } },
  { selector: ".faded", style: { opacity: 0.12 } },
  { selector: "edge.focused", style: { width: 2.5 } },
  { selector: "edge:selected", style: { "line-color": "#e7b879", "target-arrow-color": "#e7b879", width: 3 } },
];

/** hooks.campaignId() is the selected campaign; hooks.onChanged() follows a change of the aliases. */
function setupPeople({ campaignId, onChanged }) {
  const dialog = byId("people-dialog");
  const progress = byId("people-progress");
  const error = byId("people-error");
  let campaign = null;
  let data = null;
  let working = false;
  let graph = null;
  // The people whose card the player has expanded, kept while the list is rebuilt.
  const expanded = new Set();

  const aliases = () => aliasesPath(campaign);
  const positionsKey = () => `gdr.people-positions.${campaign}`;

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

  async function reload() {
    data = await api(`/api/campaigns/${encodeURIComponent(campaign)}/people`);
    renderList();
    if (!byId("people-graph-panel").hidden) renderGraph();
  }

  function changeAliases(message, request) {
    void work(message, async () => {
      await request();
      await reload();
      onChanged();
    });
  }

  /** Let the player pick one of the people, grouped as in the list: met, named, then the others. */
  function askPerson(title, people) {
    const choice = byId("person-choice-dialog");
    const field = byId("person-choice-field");
    byId("person-choice-title").textContent = title;
    const groups = Object.entries(PERSON_STATUS).map(([status, label]) => {
      const group = document.createElement("optgroup");
      group.label = label;
      group.append(...people.filter((person) => person.status === status).map((person) => {
        const others = person.aliases.filter((alias) => alias !== person.name);
        return new Option(others.length ? `${person.name} (${others.join(", ")})` : person.name, person.id);
      }));
      return group;
    }).filter((group) => group.children.length);
    field.replaceChildren(...groups);
    choice.returnValue = "";
    choice.showModal();
    return new Promise((resolve) => {
      choice.addEventListener("close", () => {
        resolve(choice.returnValue === "confirm" ? people.find(({ id }) => id === field.value) ?? null : null);
      }, { once: true });
    });
  }

  function personPath(person) {
    return `${aliases()}/people/${encodeURIComponent(person.id)}`;
  }

  function personActions(person) {
    const others = data.people.filter((other) => other.id !== person.id);
    if (person.unlinked) {
      return [[t("people.link_to_person"), async () => {
        const target = await askPerson(
          t("people.whose_name", { name: person.name }), others.filter((other) => !other.unlinked),
        );
        if (target) {
          changeAliases(t("common.saving"), () => api(`${personPath(target)}/names`, { name: person.name }));
        }
      }]];
    }
    const actions = [[t("people.add_name"), async () => {
      const name = await askName({
        title: t("people.new_name_of", { name: person.name }), label: t("common.name"), value: "", confirm: t("people.add"),
      });
      if (name) changeAliases(t("common.saving"), () => api(`${personPath(person)}/names`, { name }));
    }]];
    for (const alias of person.names.filter(({ status }) => status === "approved")) {
      actions.push([t("people.remove_name", { name: alias.name }), () => changeAliases(t("common.saving"), () => requestJson(
        `${personPath(person)}/names/${encodeURIComponent(alias.id)}`, { method: "DELETE" },
      ))]);
    }
    // Two cards stay two people; a name only cited in a relation becomes a name of this person.
    actions.push([t("people.merge"), async () => {
      const target = await askPerson(
        t("people.merge_into", { name: person.name }), others.filter((other) => !(person.card && other.card)),
      );
      if (!target) return;
      changeAliases(t("people.merging"), () => (target.unlinked
        ? api(`${personPath(person)}/names`, { name: target.name })
        : api(`${personPath(person)}/merge`, { into: target.id })));
    }]);
    return actions;
  }

  function relationItem(relation, other) {
    const item = document.createElement("li");
    const who = document.createElement("strong");
    who.textContent = relation.label ? `${other} (${relation.label})` : other;
    const origin = document.createElement("span");
    origin.className = "memory-evidence";
    origin.textContent = ` · ${RELATION_ORIGIN[relation.origin]}`;
    item.append(who, `: ${relation.text}`, origin);
    return item;
  }

  function relationSection(title, items) {
    if (!items.length) return [];
    const heading = document.createElement("p");
    heading.className = "profile-title";
    heading.textContent = title;
    const list = document.createElement("ul");
    list.className = "people-relations";
    list.replaceChildren(...items);
    return [heading, list];
  }

  function personCard(person) {
    const nameOf = (id) => data.people.find((other) => other.id === id)?.name ?? id;
    const item = document.createElement("li");
    item.className = `people-card ${person.status}`;
    const details = [];
    const thumb = document.createElement("img");
    thumb.className = "character-thumb";
    thumb.alt = "";
    thumb.hidden = !person.thumbnail;
    if (person.thumbnail) thumb.src = person.thumbnail;
    const title = document.createElement("div");
    const name = document.createElement("p");
    name.className = "people-name";
    name.textContent = person.name;
    const status = document.createElement("p");
    status.className = "memory-evidence";
    status.textContent = person.id === data.player ? t("common.your_character") : PERSON_STATUS[person.status];
    title.append(name, status);
    const others = person.aliases.filter((alias) => alias !== person.name);
    if (others.length) {
      const aliasLine = document.createElement("p");
      aliasLine.className = "character-copy";
      aliasLine.textContent = t("people.other_names", { names: others.join(", ") });
      details.push(aliasLine);
    }
    if (person.situation) {
      const situation = document.createElement("p");
      situation.className = "character-copy";
      situation.textContent = person.situation;
      details.push(situation);
    }
    const outgoing = data.relations.filter(({ source }) => source === person.id);
    const incoming = data.relations.filter(({ target }) => target === person.id);
    const otherLines = person.other_relations.map((line) => {
      const entry = document.createElement("li");
      entry.textContent = line;
      return entry;
    });
    details.push(
      ...relationSection(t("people.thinks_of_others"), [
        ...outgoing.map((relation) => relationItem(relation, nameOf(relation.target))), ...otherLines,
      ]),
      ...relationSection(t("people.others_think"), incoming.map((relation) => relationItem(relation, nameOf(relation.source)))),
    );
    // The card shows only its header until the player expands it.
    const header = document.createElement(details.length ? "summary" : "div");
    header.className = "people-card-header";
    header.append(thumb, title);
    if (details.length) {
      const card = document.createElement("details");
      card.open = expanded.has(person.id);
      card.addEventListener("toggle", () => {
        if (card.open) expanded.add(person.id);
        else expanded.delete(person.id);
      });
      card.append(header, ...details);
      item.append(card);
    } else {
      item.append(header);
    }
    item.append(actionMenu(t("common.actions_of", { name: person.name }), personActions(person)));
    return item;
  }

  function renderList() {
    const rank = { met: 0, named: 1 };
    const shown = data.people
      .filter(({ status }) => status !== "hidden")
      .toSorted((a, b) => rank[a.status] - rank[b.status] || (b.id === data.player) - (a.id === data.player));
    byId("people-list").replaceChildren(...shown.map(personCard));
    const unlinked = data.people.filter(({ unlinked: free }) => free).length;
    const notice = byId("people-unlinked");
    notice.hidden = !unlinked;
    notice.textContent = t(unlinked === 1 ? "people.unlinked.one" : "people.unlinked.other", { count: unlinked });
  }

  function readPositions() {
    try {
      return JSON.parse(localStorage.getItem(positionsKey())) ?? {};
    } catch {
      return {};
    }
  }

  function savePosition(node) {
    const positions = readPositions();
    positions[node.id()] = node.position();
    try {
      localStorage.setItem(positionsKey(), JSON.stringify(positions));
    } catch {
      // Without storage the graph is laid out again next time.
    }
  }

  function showEdge(relation) {
    const panel = byId("people-edge");
    const nameOf = (id) => data.people.find((person) => person.id === id)?.name ?? id;
    const heading = document.createElement("p");
    heading.className = "profile-title";
    heading.textContent = `${nameOf(relation.source)} → ${nameOf(relation.target)}`
      + (relation.label ? ` · ${relation.label}` : "");
    const text = document.createElement("p");
    text.className = "character-copy";
    text.textContent = relation.text;
    const origin = document.createElement("p");
    origin.className = "memory-evidence";
    origin.textContent = RELATION_ORIGIN[relation.origin];
    panel.replaceChildren(heading, text, origin);
    if (relation.memories.length) panel.append(citedMemories(relation.memories));
    panel.hidden = false;
  }

  function renderGraph() {
    graph?.destroy();
    byId("people-edge").hidden = true;
    const showAll = byId("people-show-all").checked;
    const people = data.people.filter(({ status }) => showAll || status !== "hidden");
    const visible = new Set(people.map(({ id }) => id));
    const saved = readPositions();
    const radius = 120 + people.length * 30;
    const nodes = people.map((person, index) => ({
      group: "nodes",
      data: { id: person.id, name: person.name, ...(person.thumbnail ? { thumbnail: person.thumbnail } : {}) },
      classes: [person.status, person.id === data.player ? "player" : ""].filter(Boolean),
      position: saved[person.id] ?? {
        x: radius * Math.cos((2 * Math.PI * index) / people.length),
        y: radius * Math.sin((2 * Math.PI * index) / people.length),
      },
      locked: Boolean(saved[person.id]),
    }));
    const edges = data.relations
      .filter(({ source, target }) => visible.has(source) && visible.has(target))
      .map((relation, index) => ({
        group: "edges",
        data: { id: `relation-${index}`, source: relation.source, target: relation.target, label: relation.label, index },
        classes: [relation.origin],
      }));
    // Few relations keep their labels; with more, a click on a person shows those around them.
    if (edges.length <= 8) for (const edge of edges) edge.classes.push("labelled");
    const relations = data.relations;
    graph = cytoscape({
      container: byId("people-graph"),
      elements: [...nodes, ...edges],
      style: GRAPH_STYLE,
      layout: { name: "preset" },
      wheelSensitivity: 0.3,
    });
    if (nodes.some(({ locked }) => !locked)) {
      // Deterministic: the same people and relations start from the same circle and end in the same places.
      // The nodes placed by hand stay where they are, and the new ones settle around them.
      graph.layout({
        name: "cose", randomize: false, animate: false, fit: false, padding: 40,
        idealEdgeLength: () => 160, nodeRepulsion: () => 1_200_000, nodeOverlap: 40,
        componentSpacing: 160, gravity: 0.2, numIter: 2500,
      }).run();
    }
    graph.nodes().unlock();
    graph.fit(undefined, 50);
    // A few nodes would otherwise fill the whole window.
    if (graph.zoom() > 1.4) {
      graph.zoom(1.4);
      graph.center();
    }
    graph.on("dragfree", "node", (event) => savePosition(event.target));
    graph.on("tap", "edge", (event) => {
      focus(event.target.connectedNodes());
      showEdge(relations[event.target.data("index")]);
    });
    graph.on("tap", "node", (event) => {
      focus(event.target);
      byId("people-edge").hidden = true;
    });
    graph.on("tap", (event) => {
      if (event.target !== graph) return;
      graph.elements().removeClass("faded focused");
      byId("people-edge").hidden = true;
    });
  }

  /** Bring forward the given people and their relations, with labels, and fade the rest. */
  function focus(people) {
    const shown = people.union(people.connectedEdges()).union(people.connectedEdges().connectedNodes());
    graph.elements().removeClass("focused").addClass("faded");
    shown.removeClass("faded").addClass("focused");
  }

  function showTab(tab) {
    const graphTab = tab === "graph";
    byId("people-tab-list").setAttribute("aria-selected", String(!graphTab));
    byId("people-tab-graph").setAttribute("aria-selected", String(graphTab));
    byId("people-list-panel").hidden = graphTab;
    byId("people-graph-panel").hidden = !graphTab;
    if (graphTab && data) renderGraph();
  }

  byId("people-tab-list").addEventListener("click", () => showTab("list"));
  byId("people-tab-graph").addEventListener("click", () => showTab("graph"));
  byId("people-arrange").addEventListener("click", () => {
    try {
      localStorage.removeItem(positionsKey());
    } catch {
      // Nothing saved to forget.
    }
    if (data) renderGraph();
  });
  byId("people-show-all").addEventListener("change", () => {
    if (data) renderGraph();
  });
  byId("people-link").addEventListener("click", () => changeAliases(
    t("people.linking_names"),
    () => withMemoryModel(() => api(`${aliases()}/link`, { all: true })),
  ));
  dialog.addEventListener("close", () => {
    graph?.destroy();
    graph = null;
  });

  return function open() {
    campaign = campaignId();
    if (!campaign) return;
    data = null;
    byId("people-list").replaceChildren();
    showTab("list");
    dialog.showModal();
    void work(t("people.loading"), reload);
  };
}
