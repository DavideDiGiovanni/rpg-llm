"use strict";

const byId = (id) => document.getElementById(id);
const fields = {
  worlds: byId("world"),
  players: byId("player"),
};
const campaignField = byId("campaign");
const characterField = byId("character");
const campaignForm = byId("campaign-form");
const locationField = byId("location");
const playerField = byId("chosen-player");
const campaignName = byId("campaign-name");
const campaignSeason = byId("campaign-season");
const mobile = matchMedia("(max-width: 45rem)");
const compactCharacter = matchMedia("(max-width: 60rem)");
const transcript = byId("transcript");
const scrollToBottom = byId("scroll-to-bottom");
let followTranscript = true;
let characterNotesRequest;
let contextRequest;
const dateFormat = new Intl.DateTimeFormat("it-IT", {
  dateStyle: "medium",
  timeStyle: "medium",
});
const SEASONS = ["primavera", "estate", "autunno", "inverno"];
const DAYS_PER_SEASON = 30;
const MOMENTS = ["alba", "mattina", "mezzogiorno", "pomeriggio", "sera", "notte"];
const numberFormat = new Intl.NumberFormat("it-IT", { maximumFractionDigits: 1 });
const state = {
  library: null,
  sessions: [],
  scene: null,
  busy: false,
  nearThreshold: false,
  drafts: new Map(),
  // Whether the last turn of the open scene can be regenerated or edited, and why not.
  lastTurn: null,
  // The thumbnail of the open scene's player character, beside the composer and the player's messages.
  playerThumbnail: null,
};

class ApiError extends Error {
  constructor(status, detail) {
    super(detail);
    this.status = status;
  }
}

function api(path, body, method = "POST") {
  const options = body === undefined
    ? {}
    : {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      };
  return requestJson(path, options);
}

async function requestJson(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof data?.detail === "string" ? data.detail : null;
    throw new ApiError(response.status, detail || `La richiesta è fallita (HTTP ${response.status}).`);
  }
  if (data === null) {
    throw new Error("L’app ha ricevuto una risposta illeggibile.");
  }
  return data;
}

function labelFor(collection, id) {
  return state.library?.[collection]?.find((entry) => entry.id === id)?.name ?? id;
}

/** The locations, NPCs ("characters") or player characters ("players") of a world. */
function worldList(world, kind) {
  return state.library?.worlds.find(({ id }) => id === world)?.[kind] ?? [];
}

function entryLabel(world, kind, id) {
  return worldList(world, kind).find((entry) => entry.id === id)?.name ?? id;
}

function selectedCampaign() {
  return state.library?.campaigns.find(({ id }) => id === campaignField.value) ?? null;
}

function lastSceneId() {
  try {
    return localStorage.getItem("gdr.lastScene");
  } catch {
    return null;
  }
}

function rememberScene(id) {
  try {
    localStorage.setItem("gdr.lastScene", id);
  } catch {
    // La riapertura manuale resta disponibile dalla lista delle scene.
  }
}

function showError(error) {
  const target = byId("error");
  target.textContent = error instanceof TypeError
    ? "Impossibile raggiungere l’app. Verifica che sia in esecuzione e riprova."
    : error?.message ?? "";
  target.hidden = !target.textContent;
}

function updateControls() {
  for (const field of [...Object.values(fields), campaignField]) {
    field.disabled = state.busy || !field.value;
  }
  campaignName.disabled = state.busy;
  campaignSeason.disabled = state.busy;
  byId("create-campaign").disabled = state.busy
    || [campaignName, ...Object.values(fields)].some((field) => !field.value.trim());
  byId("open-new-campaign").disabled = state.busy;
  for (const { button } of Object.values(choices)) {
    button.disabled = state.busy || !selectedCampaign();
  }
  const required = [campaignField, playerField, locationField, characterField];
  byId("start").disabled = state.busy || required.some((field) => !field.value.trim());
  byId("end-scene").disabled = state.busy;
  byId("pass-time").disabled = state.busy;
  byId("retry").disabled = state.busy;
  byId("message").readOnly = state.busy;
  byId("send").disabled = state.busy || !byId("message").value.trim();
  byId("pass-turn").disabled = state.busy;
  for (const button of byId("messages").querySelectorAll(".turn-tools button, .message-editor textarea")) {
    button.disabled = state.busy;
  }
  for (const button of byId("saved-scenes").querySelectorAll("button")) {
    button.disabled = state.busy;
  }
}

async function perform(progress, action) {
  if (state.busy) return;
  state.busy = true;
  showError(null);
  byId("progress").textContent = progress;
  updateControls();
  try {
    await action();
  } catch (error) {
    showError(error);
  } finally {
    state.busy = false;
    byId("progress").textContent = "";
    updateControls();
  }
}

function fillField(field, entries) {
  const previous = field.value;
  const options = entries.map(({ id, name }) => new Option(name, id));
  field.replaceChildren(...(options.length ? options : [new Option("Nessuna scheda", "")]));
  if (entries.some(({ id }) => id === previous)) field.value = previous;
}

/** The player characters offered for a new campaign are those of the chosen world. */
function fillPlayers() {
  fillField(fields.players, worldList(fields.worlds.value, "players"));
}

function fillLibrary() {
  fillField(fields.worlds, state.library?.worlds ?? []);
  fillPlayers();

  const previousCampaign = campaignField.value;
  const campaigns = (state.library?.campaigns ?? []).map(
    ({ id, name, world }) => new Option(`${name} · ${labelFor("worlds", world)}`, id),
  );
  campaignField.replaceChildren(...campaigns);
  if ([...campaignField.options].some(({ value }) => value === previousCampaign)) campaignField.value = previousCampaign;
  placeCampaignForm();
  fillLocations();

  renderConnection();

  const library = state.library;
  const notice = byId("library-notice");
  const hasMissingEntries = Object.values(fields).some((field) => !field.value) || !worldList(fields.worlds.value, "characters").length;
  notice.textContent = library
    ? "Servono le schede del mondo, di almeno un NPC e del tuo personaggio."
    : "Impossibile leggere la libreria.";
  notice.hidden = !hasMissingEntries;
}

/** Without campaigns the form to create one stays in the column; otherwise it opens in its own window. */
function placeCampaignForm() {
  const first = !state.library?.campaigns.length;
  byId("campaign-picker").hidden = first;
  byId("first-campaign").hidden = !first;
  if (first) byId("first-campaign").after(campaignForm);
  else if (!byId("campaign-dialog").open) byId("campaign-dialog-content").append(campaignForm);
}

// What the new scene form shows for each choice made in the chooser window.
const choices = {
  players: { field: playerField, button: byId("choose-player"), label: "il tuo personaggio" },
  locations: { field: locationField, button: byId("choose-location"), label: "luogo" },
  characters: { field: characterField, button: byId("choose-character"), label: "personaggio" },
};

function choose(kind, entry) {
  const { field, button, label } = choices[kind];
  field.value = entry?.id ?? "";
  button.querySelector(".scene-choice-value").hidden = !entry;
  button.querySelector(".scene-choice-name").textContent = entry?.name ?? "";
  button.querySelector(".scene-choice-action").textContent = `${entry ? "Cambia" : "Scegli"} ${label}`;
  const thumb = button.querySelector(".character-thumb");
  if (thumb) {
    thumb.hidden = !entry?.thumbnail;
    if (entry?.thumbnail) thumb.src = entry.thumbnail;
  }
  updateControls();
}

/** Start from the last player character used in the campaign, with its thumbnail once the list arrives. */
function choosePlayerOf(campaign, playerId = campaign.player) {
  choose("players", worldList(campaign.world, "players").find(({ id }) => id === playerId) ?? null);
  void api(`/api/campaigns/${encodeURIComponent(campaign.id)}/players`).then((heroes) => {
    const hero = heroes.find(({ id }) => id === playerField.value);
    if (hero && selectedCampaign()?.id === campaign.id) choose("players", hero);
  }).catch(() => {});
}

/** A small round portrait, or the initial of the name when there is none. */
function avatar(thumbnail, name) {
  const element = document.createElement(thumbnail ? "img" : "span");
  element.className = "avatar";
  if (thumbnail) {
    element.src = thumbnail;
    element.alt = "";
  } else {
    element.textContent = name.trim().charAt(0).toUpperCase();
    element.setAttribute("aria-hidden", "true");
  }
  return element;
}

function showComposerPortrait(scene) {
  const player = entryLabel(scene.world, "players", scene.player);
  const button = byId("composer-portrait");
  button.replaceChildren(avatar(state.playerThumbnail, player));
  button.title = `Ritratti di ${player}`;
  button.setAttribute("aria-label", `Ritratti di ${player}`);
}

/** Load the portrait of the scene's player character, then show it beside the composer and the messages. */
async function loadPlayerPortrait(scene) {
  const path = galleryPath(scene.world, "players", scene.player);
  const gallery = await api(path).catch(() => null);
  if (state.scene?.id !== scene.id) return;
  state.playerThumbnail = gallery?.primary ? `${path}/${encodeURIComponent(gallery.primary)}/thumbnail` : null;
  renderScene();
}

function openPlayerPortraits() {
  const scene = state.scene;
  if (!scene) return;
  portraits.open(galleryPath(scene.world, "players", scene.player), entryLabel(scene.world, "players", scene.player),
    () => playerPortraitChanged(scene.world, scene.player));
}

/** Follow a change of a player character's portraits wherever their thumbnail shows. */
function playerPortraitChanged(world, player) {
  if (state.scene?.world === world && state.scene.player === player) void loadPlayerPortrait(state.scene);
  const campaign = selectedCampaign();
  if (campaign?.world === world && playerField.value === player) choosePlayerOf(campaign, player);
}

/** Show the new scene form for the selected campaign, keeping the chosen location if it is in its world. */
function fillLocations() {
  const campaign = selectedCampaign();
  byId("new-scene-section").hidden = !campaign;
  const kept = worldList(campaign?.world, "locations").find(({ id }) => id === locationField.value);
  choose("locations", kept ?? null);
  if (campaign) choosePlayerOf(campaign);
}

function renderConnection(profile) {
  const library = state.library;
  const model = profile?.model ?? library?.model;
  const context = profile?.options.num_ctx ?? library?.num_ctx;
  const connection = byId("connection-label");
  byId("connection-dot").dataset.ready = Boolean(model);
  if (model) {
    connection.textContent = context
      ? `${model} · ${context.toLocaleString("it-IT")} token configurati`
      : model;
  } else {
    connection.textContent = library ? "Nessun modello configurato" : "Libreria non disponibile";
  }
}

/** The NPC and the location of a scene, when it is known. */
function sceneLabel(sessionId) {
  const scene = state.sessions.find(({ id }) => id === sessionId);
  if (!scene) return "";
  return `${entryLabel(scene.world, "characters", scene.character)} a ${entryLabel(scene.world, "locations", scene.location)}`;
}

function storyDateLabel(date, { showMoment = true } = {}) {
  const day = `Anno ${date.year}, ${date.season}, giorno ${date.day}`;
  return showMoment ? `${day}, ${date.moment}` : day;
}

function storyDayIndex({ year, season, day }) {
  return ((year - 1) * SEASONS.length + SEASONS.indexOf(season)) * DAYS_PER_SEASON + day - 1;
}

function storyDateAt(dayIndex, moment) {
  const seasonIndex = Math.floor(dayIndex / DAYS_PER_SEASON);
  return {
    year: Math.floor(seasonIndex / SEASONS.length) + 1,
    season: SEASONS[seasonIndex % SEASONS.length],
    day: dayIndex % DAYS_PER_SEASON + 1,
    moment,
  };
}

function recordedDayLabel({ story_date: date, day }) {
  const calendarDate = date ?? (day ? storyDateAt(day - 1) : null);
  return calendarDate ? storyDateLabel(calendarDate, { showMoment: false }) : "";
}

/** Latest story date first; scenes without one, from before story dates, go last. Ties go to the last played. */
function byStoryDate(a, b) {
  const position = ({ date }) => date ? storyDayIndex(date) * MOMENTS.length + MOMENTS.indexOf(date.moment) : -1;
  return position(b) - position(a) || Date.parse(b.updated_at) - Date.parse(a.updated_at);
}

function renderSavedScenes() {
  const list = byId("saved-scenes");
  const notice = byId("saved-notice");
  list.replaceChildren();
  // Only the scenes of the selected campaign, so that events of different campaigns never mix.
  const scenes = state.sessions.filter(({ campaign }) => campaign === campaignField.value);
  notice.hidden = Boolean(scenes.length);
  notice.textContent = "Nessuna scena in questa campagna.";

  for (const { id, world, location, character, player, closed, date: storyDate, updated_at: updatedAt }
    of scenes.toSorted(byStoryDate)) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "saved-scene";
    if (state.scene?.id === id) button.setAttribute("aria-current", "true");
    button.onclick = () => openScene(id);

    const name = document.createElement("span");
    name.className = "saved-scene-name";
    name.textContent = `${entryLabel(world, "characters", character)} · ${entryLabel(world, "locations", location)}`;

    const meta = document.createElement("span");
    meta.className = "saved-scene-meta";
    const played = new Date(updatedAt);
    const playedLabel = Number.isNaN(played.getTime()) ? "" : dateFormat.format(played);
    const when = storyDate ? storyDateLabel(storyDate) : playedLabel;
    meta.textContent = [entryLabel(world, "players", player), when].filter(Boolean).join(" · ");
    const lastPlayed = storyDate && playedLabel ? `Ultima partita: ${playedLabel}` : "";
    button.title = [closed ? "Scena chiusa" : "", lastPlayed].filter(Boolean).join(" · ");

    button.append(name, meta);
    item.append(button);
    list.append(item);
  }
}

function putText(target, text) {
  let index = 0;
  for (const match of text.matchAll(/\*\*([^*\n]+)\*\*|\*([^*\n]+)\*/g)) {
    target.append(text.slice(index, match.index));
    const emphasis = document.createElement(match[1] ? "strong" : "em");
    emphasis.textContent = match[1] ?? match[2];
    target.append(emphasis);
    index = match.index + match[0].length;
  }
  target.append(text.slice(index));
}

function updateTranscriptPosition() {
  const distance = transcript.scrollHeight - transcript.clientHeight - transcript.scrollTop;
  followTranscript = distance <= 32;
  scrollToBottom.hidden = followTranscript;
}

function positionTranscript() {
  if (followTranscript) transcript.scrollTop = transcript.scrollHeight;
  updateTranscriptPosition();
}

async function loadContextUsage(scene, { reset = false } = {}) {
  contextRequest?.abort();
  const request = new AbortController();
  contextRequest = request;
  const summary = byId("context-summary");
  const details = byId("context-details");
  const meter = byId("context-meter");
  const panel = byId("scene-context");
  panel.hidden = false;
  if (reset) {
    panel.open = false;
    summary.textContent = "Calcolo del contesto…";
    details.textContent = "";
    meter.hidden = true;
  }
  try {
    const path = `/api/sessions/${encodeURIComponent(scene.id)}/context`;
    const usage = await requestJson(path, { signal: request.signal });
    if (request.signal.aborted) return;
    const { estimated_tokens: prompt, response_reserve: reserve, context_limit: limit,
      threshold_percent: threshold, compacted_messages: compacted } = usage;
    const used = prompt + reserve;
    const percent = 100 * used / limit;
    if (!Number.isFinite(percent) || limit <= 0 || !Number.isFinite(threshold)) {
      throw new Error("Stima del contesto illeggibile.");
    }
    const count = (value) => numberFormat.format(value);
    const visiblePercent = Math.min(100, percent);
    const progress = `${count(percent)}%`;
    summary.textContent = `Contesto stimato · ${progress}`;
    const notes = [
      `${count(used)} / ${count(limit)} token`,
      `${count(reserve)} token riservati alla risposta`,
      `soglia ${count(threshold)}%`,
    ];
    if (compacted > 0) notes.push(compacted === 1 ? "1 messaggio riassunto" : `${count(compacted)} messaggi riassunti`);
    details.textContent = notes.join(" · ");
    meter.style.setProperty("--context-used", `${visiblePercent}%`);
    meter.style.setProperty("--context-threshold", `${threshold}%`);
    meter.setAttribute("aria-valuenow", visiblePercent);
    meter.setAttribute("aria-valuetext", progress);
    meter.dataset.atThreshold = percent >= threshold;
    state.nearThreshold = percent >= threshold;
    meter.hidden = false;
  } catch {
    if (request.signal.aborted) return;
    summary.textContent = "Stima del contesto non disponibile.";
    details.textContent = "";
    meter.hidden = true;
  }
}

async function loadCharacterNotes(scene) {
  characterNotesRequest?.abort();
  const request = new AbortController();
  characterNotesRequest = request;
  const status = byId("character-load-status");
  const sheet = byId("character-sheet");
  const memories = byId("character-memories");
  status.textContent = "Caricamento della scheda…";
  byId("character-intro").textContent = "";
  byId("sheet-section").open = false;
  sheet.replaceChildren();
  memories.replaceChildren();
  memories.hidden = true;
  try {
    const path = `/api/sessions/${encodeURIComponent(scene.id)}/character`;
    const notes = await requestJson(path, { signal: request.signal });
    if (request.signal.aborted) return;
    renderMarkdown(sheet, notes.sheet || "Scheda vuota.");
    const intro = notes.sheet.split(/\n\s*\n/).map((block) => block.trim()).find((block) => block && !block.startsWith("#"));
    putText(byId("character-intro"), intro ?? "");
    if (notes.memories) {
      putText(memories, notes.memories);
      memories.hidden = false;
    }
    status.textContent = "";
  } catch (error) {
    if (request.signal.aborted) return;
    status.textContent = error instanceof ApiError ? error.message : "Impossibile caricare la scheda e le memorie.";
  }
}

/** The controls under the last turn: versions, Rigenera and Modifica, or why they are not available. */
function addTurnTools(list) {
  const scene = state.scene;
  const [user, reply] = scene.messages.slice(-2);
  const known = state.lastTurn?.scene === scene.id && state.lastTurn.count === scene.messages.length;
  if (scene.closed || !known || user?.role !== "user" || reply?.role !== "assistant") return;
  const [userItem, replyItem] = [...list.children].slice(-2);
  if (!state.lastTurn.editable) {
    const note = document.createElement("p");
    note.className = "turn-note";
    note.textContent = `Rigenera e Modifica non sono disponibili. ${state.lastTurn.reason}`;
    replyItem.append(note);
    return;
  }
  const tools = (buttons) => {
    const row = document.createElement("div");
    row.className = "turn-tools";
    for (const [label, onClick, title] of buttons) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "secondary";
      button.textContent = label;
      if (title) button.title = title;
      button.disabled = state.busy;
      button.addEventListener("click", onClick);
      row.append(button);
    }
    return row;
  };
  const versions = reply.variants.length;
  const current = reply.variants.indexOf(reply.content);
  replyItem.append(tools([
    ...(versions > 1 ? [
      ["‹", () => chooseVariant((current - 1 + versions) % versions), "Versione precedente"],
      [`${current + 1}/${versions}`, () => {}, "Versione mostrata"],
      ["›", () => chooseVariant((current + 1) % versions), "Versione successiva"],
    ] : []),
    ["Rigenera", () => regenerate()],
    ["Modifica", () => editMessage(replyItem, reply.content, "Salva", (content) => saveReply(content))],
  ]));
  userItem.append(tools([
    ["Modifica", () => editMessage(userItem, user.content, "Salva e rigenera", (content) => regenerate(content))],
  ]));
}

/** Replace the text of a message with a field to correct it. */
function editMessage(item, content, action, save) {
  const form = document.createElement("form");
  form.className = "message-editor";
  const field = document.createElement("textarea");
  field.rows = Math.min(12, Math.max(3, Math.ceil(content.length / 70)));
  field.value = content;
  field.required = true;
  const confirm = document.createElement("button");
  confirm.className = "primary";
  confirm.type = "submit";
  confirm.textContent = action;
  const cancel = document.createElement("button");
  cancel.className = "secondary";
  cancel.type = "button";
  cancel.textContent = "Annulla";
  cancel.addEventListener("click", () => renderScene());
  const actions = document.createElement("div");
  actions.className = "turn-tools";
  actions.append(confirm, cancel);
  form.append(field, actions);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (field.value.trim()) save(field.value.trim());
  });
  item.querySelector(".message-body").replaceWith(form);
  item.querySelector(".turn-tools:not(form .turn-tools)")?.remove();
  field.focus();
}

async function loadLastTurn(scene) {
  try {
    const result = await api(`/api/sessions/${encodeURIComponent(scene.id)}/last-turn`);
    if (state.scene?.id !== scene.id) return;
    state.lastTurn = { ...result, scene: scene.id, count: scene.messages.length };
    renderScene();
  } catch {
    state.lastTurn = null;
  }
}

/** Read a reply that streams as lines of JSON: show each piece of text, then return the saved scene. */
async function streamReply(path, body, onText) {
  const response = await fetch(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const detail = typeof data?.detail === "string" ? data.detail : null;
    throw new ApiError(response.status, detail || `La richiesta è fallita (HTTP ${response.status}).`);
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    const lines = buffer.split("\n");
    buffer = lines.pop();
    for (const line of lines.filter((entry) => entry.trim())) {
      const event = JSON.parse(line);
      if (event.text) onText(event.text);
      else if (event.error) throw new ApiError(502, event.error);
      else if (event.session) return event.session;
    }
  }
  throw new Error("La risposta del narratore si è interrotta.");
}

/** Show the reply while it is written, under the given messages, and return the saved scene. */
async function narrate(path, body, visibleMessages) {
  let text = "";
  renderScene([...visibleMessages, { role: "assistant", content: "" }]);
  const live = byId("messages").lastElementChild.querySelector(".message-body");
  live.classList.add("writing");
  byId("stop").hidden = false;
  byId("send").hidden = true;
  try {
    return await streamReply(path, body, (piece) => {
      text += piece;
      live.replaceChildren();
      putText(live, text);
      positionTranscript();
    });
  } finally {
    byId("stop").hidden = true;
    byId("send").hidden = false;
  }
}

function showReplyScene(scene, previous) {
  showScene(scene, { collapseTools: false });
  void loadLastTurn(scene);
  if (scene.compaction?.compacted_messages !== previous.compaction?.compacted_messages) {
    showMemories(scene);
    showWorld(scene);
    review.show(scene);
  }
}

function regenerate(content = null) {
  const scene = state.scene;
  const path = `/api/sessions/${encodeURIComponent(scene.id)}/regenerate`;
  const messages = scene.messages.slice(0, -1);
  if (content) messages[messages.length - 1] = { ...messages.at(-1), content, opening_pass: false };
  perform("Il narratore sta riscrivendo la risposta…", async () => {
    try {
      showReplyScene(await narrate(path, { expected_message_count: scene.messages.length, content }, messages), scene);
    } catch (error) {
      renderScene();
      throw error;
    }
  });
}

function changeScene(path, body, progress) {
  const scene = state.scene;
  perform(progress, async () => {
    const updated = await api(`/api/sessions/${encodeURIComponent(scene.id)}/${path}`, {
      ...body, expected_message_count: scene.messages.length,
    }, "PUT");
    showScene(updated, { collapseTools: false });
    void loadLastTurn(updated);
  });
}

function chooseVariant(index) {
  changeScene("variant", { index }, "Cambio della versione…");
}

function saveReply(content) {
  changeScene("reply", { content }, "Salvataggio della risposta…");
}

function renderScene(visibleMessages = state.scene.messages) {
  const scene = state.scene;
  const player = entryLabel(scene.world, "players", scene.player);
  const previousTop = transcript.scrollTop;
  byId("scene-title").textContent = labelFor("worlds", scene.world);
  const meta = byId("scene-meta");
  meta.textContent = [
    entryLabel(scene.world, "locations", scene.location),
    scene.date ? storyDateLabel(scene.date) : "",
    scene.weather?.condition,
    labelFor("campaigns", scene.campaign),
    player,
  ].filter(Boolean).join(" · ");
  meta.hidden = false;
  byId("end-scene").hidden = scene.closed;
  byId("pass-time").hidden = scene.closed;
  byId("empty-message").textContent = scene.closed ? "Questa scena è chiusa." : "La scena è pronta. Scrivi il tuo primo turno.";
  byId("turn").hidden = scene.closed;
  const opening = visibleMessages[0];
  const introduce = byId("pass-turn");
  introduce.textContent = `Introduci ${entryLabel(scene.world, "characters", scene.character)}`;
  introduce.hidden = scene.closed || !byId("stop").hidden || !opening || Boolean(opening.story_date)
    || visibleMessages.some(({ role }) => role === "user");
  byId("closed-notice").hidden = !scene.closed;
  showComposerPortrait(scene);

  const messages = byId("messages");
  messages.replaceChildren();
  for (const { role, content, opening_pass: openingPass } of visibleMessages) {
    if (!["assistant", "user"].includes(role)) continue;
    const item = document.createElement("li");
    item.className = "message";
    item.dataset.role = role;
    const speaker = document.createElement("p");
    speaker.className = "speaker";
    if (openingPass) speaker.textContent = "Fuori gioco";
    else if (role === "user") speaker.append(avatar(state.playerThumbnail, player), player);
    else speaker.textContent = "Narratore";
    const body = document.createElement("p");
    body.className = "message-body";
    putText(body, content);
    item.append(speaker, body);
    messages.append(item);
  }
  if (visibleMessages === scene.messages) addTurnTools(messages);
  const hasMessages = Boolean(messages.childElementCount);
  messages.hidden = !hasMessages;
  byId("empty-state").hidden = hasMessages;
  if (!followTranscript) transcript.scrollTop = previousTop;
  positionTranscript();
}

/** Close the open scene and show the empty stage, as when the app starts. */
function closeScene() {
  state.scene = null;
  contextRequest?.abort();
  characterNotesRequest?.abort();
  byId("scene-title").textContent = "Nessuna scena aperta";
  for (const id of ["scene-meta", "pass-time", "end-scene", "messages", "turn", "closed-notice", "scene-context",
    "character-sidebar"]) {
    byId(id).hidden = true;
  }
  byId("empty-message").textContent = "Inizia una scena o riprendine una salvata.";
  byId("empty-state").hidden = false;
  renderSavedScenes();
}

function selectCampaign() {
  if (state.scene && state.scene.campaign !== campaignField.value) closeScene();
  fillLocations();
  renderSavedScenes();
}

function showScene(scene, { collapseTools = true } = {}) {
  const changedScene = state.scene?.id !== scene.id;
  state.scene = scene;
  if (campaignField.value !== scene.campaign) {
    campaignField.value = scene.campaign;
    fillLocations();
  }
  state.sessions = [...state.sessions.filter(({ id }) => id !== scene.id), scene];
  byId("message").value = state.drafts.get(scene.id) ?? "";
  rememberScene(scene.id);
  if (collapseTools && mobile.matches) byId("scene-tools").open = false;
  if (changedScene) {
    followTranscript = true;
    const npc = entryLabel(scene.world, "characters", scene.character);
    byId("character-sidebar").hidden = false;
    byId("character-name").textContent = npc;
    if (compactCharacter.matches) byId("character-panel").open = false;
    portraits.showScene(galleryPath(scene.world, "characters", scene.character), npc);
    state.playerThumbnail = null;
    void loadPlayerPortrait(scene);
    loadCharacterNotes(scene);
    showMemories(scene);
    showWorld(scene);
    review.show(scene);
  }
  renderScene();
  renderSavedScenes();
  loadContextUsage(scene, { reset: changedScene });
  if (changedScene) void loadLastTurn(scene);
}

function openScene(id) {
  if (id === state.scene?.id) {
    if (mobile.matches) byId("scene-tools").open = false;
    return;
  }
  return perform("Apertura della scena…", async () => {
    showScene(await api(`/api/sessions/${encodeURIComponent(id)}`));
  });
}

function load() {
  return perform("Caricamento della libreria e delle scene…", async () => {
    const [library, sessions] = await Promise.allSettled([
      api("/api/library"),
      api("/api/sessions"),
    ]);
    byId("retry").hidden = library.status === "fulfilled" && sessions.status === "fulfilled";

    if (library.status === "fulfilled") state.library = library.value;
    fillLibrary();

    if (sessions.status === "fulfilled") {
      state.sessions = sessions.value;
      renderSavedScenes();
      const previous = lastSceneId();
      if (!state.scene && state.sessions.some(({ id }) => id === previous)) {
        showScene(await api(`/api/sessions/${encodeURIComponent(previous)}`));
      }
    } else {
      const notice = byId("saved-notice");
      notice.textContent = "Impossibile leggere le scene salvate.";
      notice.hidden = false;
    }
    if (library.status === "rejected") throw library.reason;
    if (sessions.status === "rejected") throw sessions.reason;
  });
}

function createCampaign() {
  return perform("Creazione della campagna…", async () => {
    const campaign = await api("/api/campaigns", {
      name: campaignName.value.trim(), world: fields.worlds.value, player: fields.players.value,
      start_season: campaignSeason.value,
    });
    state.library.campaigns.push(campaign);
    campaignName.value = "";
    campaignSeason.selectedIndex = 0;
    byId("campaign-dialog").close();
    fillLibrary();
    campaignField.value = campaign.id;
    selectCampaign();
  });
}

function startCampaignScene() {
  return perform("Il narratore prepara l’apertura della scena…", async () => {
    const campaign = selectedCampaign();
    const start = byId("start");
    const label = start.textContent;
    start.textContent = "Preparazione della scena…";
    try {
      const scene = await api("/api/sessions", {
        campaign: campaign.id, player: playerField.value, location: locationField.value, character: characterField.value,
      });
      updateCampaign({ ...campaign, player: scene.player });
      showScene(scene);
    } finally {
      start.textContent = label;
    }
  });
}

byId("retry").addEventListener("click", load);
byId("new-scene").addEventListener("submit", (event) => {
  event.preventDefault();
  startCampaignScene();
});
campaignForm.addEventListener("submit", (event) => {
  event.preventDefault();
  createCampaign();
});
byId("open-new-campaign").addEventListener("click", () => {
  byId("campaign-dialog").showModal();
  campaignName.focus();
});
byId("campaign-dialog").addEventListener("close", placeCampaignForm);
campaignField.addEventListener("change", selectCampaign);
campaignName.addEventListener("input", updateControls);
const createCard = setupCards();
const openChooser = setupChooser({
  createCard,
  onOrdered: (kind, campaign, entries) => {
    state.library.worlds.find(({ id }) => id === campaign.world)[kind] = entries;
  },
  onCreated: (kind, campaign, entry) => worldList(campaign.world, kind).push(entry),
  openPortraits: (campaign, entry, onChange) => portraits.open(galleryPath(campaign.world, "players", entry.id), entry.name, () => {
    onChange();
    playerPortraitChanged(campaign.world, entry.id);
  }),
});
fields.worlds.addEventListener("change", () => {
  fillPlayers();
  updateControls();
});
byId("new-world").addEventListener("click", async () => {
  const created = await createCard("world");
  if (!created) return;
  state.library.worlds.push({ ...created, locations: [], characters: [], players: [] });
  fillLibrary();
  fields.worlds.value = created.id;
  fillPlayers();
  updateControls();
});
byId("new-player").addEventListener("click", async () => {
  const world = fields.worlds.value;
  const created = await createCard("player", world);
  if (!created) return;
  worldList(world, "players").push(created);
  fillPlayers();
  fields.players.value = created.id;
  updateControls();
});
for (const [kind, { button }] of Object.entries(choices)) {
  button.addEventListener("click", () => {
    const campaign = selectedCampaign();
    if (campaign) openChooser(kind, campaign, (entry) => choose(kind, entry));
  });
}
function updateCampaign(campaign) {
  state.library.campaigns = state.library.campaigns.map((entry) => (entry.id === campaign.id ? campaign : entry));
}

const openEndScene = setupEndScene({
  library: () => state.library,
  choose: openChooser,
  onCampaign: updateCampaign,
  onTimePassed: (session, campaign) => {
    showError(null);
    updateCampaign(campaign);
    showScene(session, { collapseTools: false });
  },
  onOpened: (scene) => {
    const campaign = { ...state.library.campaigns.find(({ id }) => id === scene.campaign), player: scene.player };
    updateCampaign(campaign);
    if (selectedCampaign()?.id === campaign.id) choosePlayerOf(campaign);
    showScene(scene);
  },
  onDone: (scene) => {
    if (state.scene?.id !== scene.id) return;
    showMemories(scene);
    showWorld(scene);
    review.show(scene);
    loadContextUsage(scene);
    void loadLastTurn(scene);
  },
});
byId("end-scene").addEventListener("click", () => {
  if (state.scene && !state.scene.closed) openEndScene(state.scene);
});
/** Read campaigns and scenes again after they changed outside the page, keeping the selected campaign if it exists. */
async function reloadCampaigns(selected = campaignField.value) {
  const [library, sessions] = await Promise.all([api("/api/library"), api("/api/sessions")]);
  state.library = library;
  state.sessions = sessions;
  fillLibrary();
  if ([...campaignField.options].some(({ value }) => value === selected)) campaignField.value = selected;
  selectCampaign();
  updateControls();
}

const showSaves = setupSaves({
  current: () => ({ scene: state.scene, campaign: selectedCampaign() }),
  campaignName: (id) => state.library?.campaigns.find((campaign) => campaign.id === id)?.name ?? null,
  sceneLabel,
  onLoaded: (loaded) => perform("Apertura della campagna caricata…", async () => {
    state.library.campaigns.push(loaded.campaign);
    state.sessions = await api("/api/sessions");
    fillLibrary();
    showScene(loaded.session);
  }),
  onImported: (result) => reloadCampaigns(result.campaigns[0]?.id),
  onDeleted: (campaign) => {
    if (state.scene?.campaign === campaign.id) closeScene();
    return reloadCampaigns();
  },
});
const openPeople = setupPeople({
  campaignId: () => campaignField.value,
  onChanged: () => review.refresh(),
});
byId("open-people").addEventListener("click", openPeople);
byId("pass-time").addEventListener("click", () => {
  if (state.scene && !state.scene.closed) openEndScene(state.scene, "skip");
});

byId("message").addEventListener("input", (event) => {
  if (state.scene) state.drafts.set(state.scene.id, event.currentTarget.value);
  updateControls();
});

byId("stop").addEventListener("click", () => {
  if (state.scene) void fetch(`/api/sessions/${encodeURIComponent(state.scene.id)}/stop`, { method: "POST" });
});

byId("message").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.altKey || event.isComposing) return;

  event.preventDefault();
  if (!event.repeat && !byId("send").disabled) byId("turn").requestSubmit();
});

function sendPlayerTurn(passTurn = false) {
  const scene = state.scene;
  const message = byId("message");
  const draft = message.value;
  const content = passTurn ? "Introduzione del PNG richiesta." : draft.trim();
  if (!scene || !content) return;
  const turn = passTurn ? { pass_turn: true } : { content };
  const progress = state.nearThreshold
    ? "Aggiornamento di memorie e mondo, compattazione della scena e risposta del narratore…"
    : passTurn ? "Il narratore sta introducendo il personaggio…" : "Il narratore sta rispondendo…";
  perform(progress, async () => {
    if (!passTurn) message.value = "";
    const path = `/api/sessions/${encodeURIComponent(scene.id)}`;
    let updated;
    try {
      updated = await narrate(`${path}/turn`, { ...turn, expected_message_count: scene.messages.length },
        [...scene.messages, { role: "user", content, opening_pass: passTurn }]);
    } catch (error) {
      state.drafts.set(scene.id, draft);
      message.value = draft;
      renderScene();
      if (!(error instanceof ApiError) || error.status !== 409) throw error;
      byId("progress").textContent = "Aggiornamento della scena…";
      showScene(await api(path), { collapseTools: false });
      throw new Error(`${error.message} Controlla gli ultimi turni prima di inviare di nuovo.`);
    }
    if (!passTurn) state.drafts.delete(scene.id);
    showReplyScene(updated, scene);
  });
}

byId("turn").addEventListener("submit", (event) => {
  event.preventDefault();
  sendPlayerTurn();
});
byId("pass-turn").addEventListener("click", () => sendPlayerTurn(true));

const portraits = setupPortraits();
byId("composer-portrait").addEventListener("click", openPlayerPortraits);
const refreshContext = (sceneId) => {
  if (state.scene?.id !== sceneId) return;
  loadContextUsage(state.scene);
  review.refresh();
};
const showMemories = setupMemories(refreshContext);
const showWorld = setupWorld(refreshContext);
const review = setupReview((sceneId) => {
  if (state.scene?.id !== sceneId) return;
  showMemories(state.scene);
  showWorld(state.scene);
  loadContextUsage(state.scene);
  void loadLastTurn(state.scene);
}, (scene) => ({ id: scene.character, name: entryLabel(scene.world, "characters", scene.character) }));
byId("scene-tools").open = true;
setupColumns();
// The collapsible sections of the scenes column stay as the player left them.
for (const section of [byId("new-scene-section"), byId("saved-section")]) {
  const key = `gdr.section.${section.id}`;
  try {
    section.open = localStorage.getItem(key) !== "closed";
  } catch {
    // Without storage the sections start open.
  }
  section.addEventListener("toggle", () => {
    try {
      localStorage.setItem(key, section.open ? "open" : "closed");
    } catch {
      // The choice lasts until the page reloads.
    }
  });
}
mobile.addEventListener("change", ({ matches }) => {
  if (!matches) byId("scene-tools").open = true;
});
byId("character-panel").open = !compactCharacter.matches;
compactCharacter.addEventListener("change", ({ matches }) => {
  byId("character-panel").open = !matches;
});
transcript.addEventListener("scroll", updateTranscriptPosition, { passive: true });
scrollToBottom.addEventListener("click", () => {
  transcript.focus({ preventScroll: true });
  followTranscript = true;
  positionTranscript();
});
new ResizeObserver(positionTranscript).observe(transcript);
const showModels = setupSettings((profile) => {
  if (state.library) {
    state.library.model = profile.model;
    state.library.num_ctx = profile.options.num_ctx;
  }
  renderConnection(profile);
  if (state.scene) loadContextUsage(state.scene);
  if (!state.library) load();
});
setupOptions({ showModels, showSaves });
load();
