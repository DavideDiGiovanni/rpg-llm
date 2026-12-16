"use strict";

const byId = (id) => document.getElementById(id);
const fields = {
  worlds: byId("world"),
};
const campaignField = byId("campaign");
// The world the World button edits while no campaign is selected.
const templateWorld = byId("template-world");
const campaignForm = byId("campaign-form");
const campaignName = byId("campaign-name");
const campaignSeason = byId("campaign-season");
const mobile = matchMedia("(max-width: 45rem)");
const compactCharacter = matchMedia("(max-width: 60rem)");
const transcript = byId("transcript");
const scrollToBottom = byId("scroll-to-bottom");
let followTranscript = true;
let characterNotesRequest;
let contextRequest;
let worldInfoRequest;
const locale = document.documentElement.lang;
const dateFormat = new Intl.DateTimeFormat(locale, {
  dateStyle: "medium",
  timeStyle: "medium",
});
const SEASONS = ["primavera", "estate", "autunno", "inverno"];
const DAYS_PER_SEASON = 30;
const MOMENTS = ["alba", "mattina", "mezzogiorno", "pomeriggio", "sera", "notte"];
const numberFormat = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 });
const listFormat = new Intl.ListFormat(locale);
const state = {
  // The player cleared the campaign with its ×.
  noCampaign: false,
  library: null,
  sessions: [],
  scene: null,
  sidebarCharacter: null,
  castCampaign: null,
  newLocation: null,
  busy: false,
  stopRequested: false,
  nearThreshold: false,
  drafts: new Map(),
  // Whether the last turn of the open scene can be regenerated or edited, and why not.
  lastTurn: null,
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

/** fetch, with a network failure turned into an ApiError that says the app cannot be reached. */
async function fetchApp(path, options) {
  try {
    return await fetch(path, options);
  } catch (failure) {
    if (failure instanceof TypeError) throw new ApiError(0, t("app.unreachable"));
    throw failure;
  }
}

async function requestJson(path, options) {
  const response = await fetchApp(path, options);
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof data?.detail === "string" ? data.detail : null;
    throw new ApiError(response.status, detail || t("common.request_failed", { status: response.status }));
  }
  if (data === null) {
    throw new Error(t("app.unreadable_reply"));
  }
  return data;
}

function labelFor(collection, id) {
  return state.library?.[collection]?.find((entry) => entry.id === id)?.name ?? id;
}

/** The locations ("locations") or characters ("characters") of a campaign: its own copy of its world's. */
function campaignList(campaignId, kind) {
  return state.library?.[kind === "locations" ? "places" : "cast"]?.[campaignId] ?? [];
}

function entryLabel(campaignId, kind, id) {
  return campaignList(campaignId, kind).find((entry) => entry.id === id)?.name ?? id;
}

/** The name of an NPC of the scene's campaign, from the campaign's own copy of its card. */
function npcLabel(scene, id) {
  if (id === NARRATOR_SEAT) return t("stage.narrator");
  return entryLabel(scene.campaign, "characters", id);
}

function sceneLocationLabel(scene) {
  return scene.custom_location?.name ?? entryLabel(scene.campaign, "locations", scene.location);
}

function locationSelection(entry) {
  return entry.custom_location ? { custom_location: entry.custom_location } : { location: entry.id };
}

function sceneCharacters(scene) {
  return scene?.characters ?? (scene?.character ? [scene.character] : []);
}

function hasLeft(scene, character) {
  return Object.hasOwn(scene?.character_exits ?? {}, character);
}

function sceneCastNames(scene) {
  return listFormat.format(sceneCharacters(scene).map((id) => npcLabel(scene, id)));
}

function hasOpenScene(sessions, campaign) {
  return sessions.some((scene) => scene.campaign === campaign && !scene.closed);
}

function selectedCampaign() {
  return state.library?.campaigns.find(({ id }) => id === campaignField.value) ?? null;
}

function stageWorld() {
  return state.scene?.world ?? selectedCampaign()?.world;
}

function renderStageTitle() {
  const world = stageWorld();
  const title = byId("open-world-info");
  title.hidden = !world;
  title.textContent = world ? labelFor("worlds", world) : "";
  byId("no-scene-title").hidden = Boolean(world);
}

async function openWorldInfo() {
  const world = stageWorld();
  const campaign = state.scene?.campaign ?? selectedCampaign()?.id;
  if (!world || !campaign) return;
  const dialog = byId("world-info-dialog");
  const status = byId("world-info-status");
  const error = byId("world-info-error");
  const content = byId("world-info-content");
  worldInfoRequest?.abort();
  const request = new AbortController();
  worldInfoRequest = request;
  byId("world-info-title").textContent = labelFor("worlds", world);
  status.textContent = t("common.loading");
  status.hidden = false;
  error.hidden = true;
  content.replaceChildren();
  dialog.showModal();
  dialog.scrollTop = 0;

  try {
    const { markdown } = await requestJson(`/api/campaigns/${encodeURIComponent(campaign)}/lore`, { signal: request.signal });
    if (request.signal.aborted || !dialog.open) return;
    renderMarkdown(content, markdown);
    status.hidden = content.hasChildNodes();
    status.textContent = t("stage.world_info_empty");
  } catch (failure) {
    if (request.signal.aborted || !dialog.open) return;
    status.hidden = true;
    error.textContent = failure instanceof ApiError ? failure.message : t("stage.world_info_failed");
    error.hidden = false;
  }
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
    if (id === null) localStorage.removeItem("gdr.lastScene");
    else localStorage.setItem("gdr.lastScene", id);
  } catch {
    // The scene can still be reopened by hand from the list of scenes.
  }
}

let campaignSave = Promise.resolve();

/** Save the selected campaign in the settings, to start from it the next time. */
function rememberCampaign() {
  const campaign = campaignField.value;
  if (!state.library || !campaign || campaign === state.library.last_campaign) return;
  state.library.last_campaign = campaign;
  // One write at a time, so that the latest choice is the one saved.
  campaignSave = campaignSave.then(() => api("/api/settings/last-campaign", { campaign }, "PUT")).catch(showError);
}

function showError(error) {
  const target = byId("error");
  target.textContent = error?.message ?? "";
  target.hidden = !target.textContent;
}

// The requests to the Memory model in progress; a veil covers the chat while any runs.
let memoryJobs = 0;

/** Whether the chat waits: a reply or an action is running, the Memory model works or a message is being chosen. */
function busy() {
  return state.busy || memoryJobs > 0 || messagePick !== null;
}

/** Run a request to the Memory model under the chat veil, so no turn starts while it works. */
async function withMemoryModel(action) {
  memoryJobs += 1;
  byId("memory-veil").hidden = false;
  updateControls();
  try {
    return await action();
  } finally {
    memoryJobs -= 1;
    byId("memory-veil").hidden = memoryJobs === 0;
    updateControls();
  }
}

function updateControls() {
  for (const field of Object.values(fields)) {
    field.disabled = busy() || !field.value;
  }
  campaignField.disabled = busy() || !state.library?.campaigns.length;
  renderCampaignChoice();
  campaignName.disabled = busy();
  campaignSeason.disabled = busy();
  byId("create-campaign").disabled = busy()
    || [campaignName, ...Object.values(fields)].some((field) => !field.value.trim());
  byId("open-new-campaign").disabled = busy();
  byId("edit-world").disabled = busy() || !fields.worlds.value;
  byId("open-world-editor").disabled = busy() || !(selectedCampaign() || templateWorld.value);
  for (const { button } of Object.values(choices)) {
    button.disabled = busy() || !selectedCampaign();
  }
  // Whom to play changes only between scenes.
  const playedLocked = hasOpenScene(state.sessions, campaignField.value);
  byId("choose-player").disabled ||= playedLocked;
  byId("play-nobody").disabled = byId("choose-player").disabled;
  byId("played-locked").hidden = !selectedCampaign() || !playedLocked;
  newCast.setDisabled(busy() || !selectedCampaign());
  entrance.setDisabled(busy());
  byId("entrance-toggle").disabled = busy();
  byId("turn-entrance").disabled = busy();
  updateEntranceControls();
  byId("exit-scene-character").disabled = busy() || !state.sidebarCharacter || hasLeft(state.scene, state.sidebarCharacter);
  byId("start").disabled = busy() || !state.newLocation || !campaignField.value;
  byId("end-scene").disabled = busy();
  byId("remove-scene").disabled = busy();
  byId("export-scene").disabled = busy();
  byId("open-scene-direction").disabled = busy();
  byId("pass-time").disabled = busy();
  // Time passes between scenes only: an open one moves it with End scene.
  byId("pass-time").hidden = !selectedCampaign() || hasOpenScene(state.sessions, campaignField.value);
  byId("retry").disabled = busy();
  byId("message").readOnly = busy();
  byId("send").disabled = busy() || !byId("message").value.trim();
  byId("pass-turn").disabled = busy();
  byId("out-of-game").disabled = byId("send").disabled;
  turns.setDisabled(busy());
  for (const button of byId("messages").querySelectorAll(".turn-tools button, .message-editor textarea")) {
    button.disabled = busy();
  }
  for (const button of byId("saved-scenes").querySelectorAll("button")) {
    button.disabled = busy();
  }
}

async function perform(progress, action) {
  if (busy()) return;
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
  field.replaceChildren(...(options.length ? options : [new Option(t("library.no_card"), "")]));
  if (entries.some(({ id }) => id === previous)) field.value = previous;
}

function fillLibrary() {
  fillField(fields.worlds, state.library?.worlds ?? []);
  fillField(templateWorld, state.library?.worlds ?? []);

  const previousCampaign = state.noCampaign ? "" : campaignField.value || state.library?.last_campaign;
  const campaigns = (state.library?.campaigns ?? []).map(
    ({ id, name, world }) => new Option(`${name} · ${labelFor("worlds", world)}`, id),
  );
  // Shown only after the × clears the campaign, never offered in the list.
  const none = new Option(t("campaign.none"), "");
  none.hidden = true;
  campaignField.replaceChildren(none, ...campaigns);
  const kept = [...campaignField.options].some(({ value }) => value === previousCampaign);
  campaignField.value = kept ? previousCampaign : campaigns[0]?.value ?? "";
  placeCampaignForm();
  fillLocations();

  renderConnection();

  const library = state.library;
  const notice = byId("library-notice");
  const hasMissingEntries = Object.values(fields).some((field) => !field.value);
  notice.textContent = library ? t("library.missing_cards") : t("library.unreadable");
  notice.hidden = !hasMissingEntries;
}

/**
 * With a campaign the column offers whom to play, its characters and the Campaign window; without one, cleared with
 * the ×, a world to edit with the World window.
 */
function renderCampaignChoice() {
  const campaign = selectedCampaign();
  byId("clear-campaign").hidden = !campaign;
  byId("clear-campaign").disabled = busy();
  byId("template-world-picker").hidden = Boolean(campaign);
  templateWorld.disabled = busy() || !templateWorld.value;
  byId("new-template-world").disabled = busy();
  for (const id of ["played-picker", "open-people", "saved-section"]) byId(id).hidden = !campaign;
  byId("open-world-editor").textContent = t(campaign ? "campaign.heading" : "common.world");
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
  played: {
    button: byId("choose-player"),
    choose: "common.choose_your_character", change: "scenes.change_player",
  },
  locations: {
    button: byId("choose-location"),
    choose: "common.choose_location", change: "scenes.change_location",
  },
};

function choose(kind, entry) {
  const { button, choose: chooseKey, change: changeKey } = choices[kind];
  if (kind === "locations") state.newLocation = entry;
  button.querySelector(".scene-choice-value").hidden = !entry;
  button.querySelector(".scene-choice-name").textContent = entry?.name ?? "";
  button.querySelector(".scene-choice-action").textContent = t(entry ? changeKey : chooseKey);
  const thumb = button.querySelector(".character-thumb");
  if (thumb) {
    thumb.hidden = !entry?.thumbnail;
    if (entry?.thumbnail) thumb.src = entry.thumbnail;
  }
  updateControls();
}

/** Show whom the campaign plays, with the thumbnail once the campaign's characters arrive. */
function showPlayed(campaign) {
  const playedId = campaign.played;
  const narrator = playedId === NARRATOR_SEAT;
  choose("played", narrator ? narratorEntry()
    : campaignList(campaign.id, "characters").find(({ id }) => id === playedId) ?? null);
  byId("play-nobody").hidden = !playedId;
  // The narrator is always there: only a character can be absent at the opening.
  byId("new-scene-player-row").hidden = !playedId || narrator;
  if (!playedId || narrator) return;
  void api(`/api/campaigns/${encodeURIComponent(campaign.id)}/characters`).then((characters) => {
    const character = characters.find(({ id }) => id === playedId);
    if (character && selectedCampaign()?.played === playedId) choose("played", character);
  }).catch(() => {});
}

/** Save whom the selected campaign plays from the next scene on: a character, or nobody. */
function choosePlayed(entry) {
  const campaign = selectedCampaign();
  if (!campaign) return;
  void perform("", async () => {
    const updated = await api(`/api/campaigns/${encodeURIComponent(campaign.id)}/played`, { played: entry?.id ?? null }, "PUT");
    updateCampaign(updated);
    // The character played is never among those to meet.
    newCast.remove(updated.played);
    if (selectedCampaign()?.id === updated.id) showPlayed(updated);
  });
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
  const button = byId("composer-portrait");
  const narrator = scene.played === NARRATOR_SEAT;
  byId("message").placeholder = t(narrator ? "stage.narrator_placeholder" : "stage.message_placeholder");
  button.hidden = !scene.played;
  if (!scene.played) return;
  const name = npcLabel(scene, scene.played);
  // The narrator has no gallery: its picture is only shown.
  button.replaceChildren(narrator ? avatar(NARRATOR_IMAGE, name) : turns.authorAvatar(scene, scene.played));
  button.disabled = narrator;
  button.title = narrator ? name : t("common.portraits_of", { name });
  button.setAttribute("aria-label", button.title);
}

function openPlayedPortraits() {
  const scene = state.scene;
  if (!scene?.played || scene.played === NARRATOR_SEAT) return;
  openGallery(scene.world, "characters", scene.played, npcLabel(scene, scene.played), () => {}, scene.campaign);
}

/** The main image of the scene's location at the top of the side column, hidden without one. */
function showLocationImage(scene, gallery) {
  const primary = gallery?.images.find(({ name }) => name === gallery.primary);
  byId("location-image").hidden = !primary;
  if (!primary) return;
  const image = byId("location-image-picture");
  if (image.getAttribute("src") !== primary.url) image.src = primary.url;
  image.alt = t("portraits.image_of", { name: sceneLocationLabel(scene) });
}

async function loadLocationImage(scene) {
  showLocationImage(scene, null);
  if (!scene.location) return;
  const gallery = await api(castGalleryPath(scene.world, scene.campaign, "locations", scene.location)).catch(() => null);
  if (state.scene?.id === scene.id) showLocationImage(scene, gallery);
}

function openLocationImages() {
  const scene = state.scene;
  if (!scene?.location) return;
  const path = castGalleryPath(scene.world, scene.campaign, "locations", scene.location);
  portraits.open(path, sceneLocationLabel(scene), (gallery) => {
    if (state.scene?.id === scene.id) showLocationImage(scene, gallery);
  }, "location");
}

/** Open the images of a card of a world, or of a campaign when given, following a change wherever they show.
 * Only a campaign's images show in play: the world's are those of the campaigns created afterwards. */
function openGallery(world, kind, id, name, onChange, campaign = null) {
  portraits.open(castGalleryPath(world, campaign, kind, id), name, (gallery) => {
    onChange(gallery);
    if (!campaign) return;
    const inScene = state.scene?.campaign === campaign;
    if (kind === "locations" && inScene && state.scene.location === id) showLocationImage(state.scene, gallery);
    else if (kind === "characters") characterPortraitChanged(campaign, id);
  }, kind === "locations" ? "location" : "portraits");
}

/** Follow a change of the portraits of a campaign's character wherever their thumbnail shows. */
function characterPortraitChanged(campaignId, character) {
  if (state.scene?.campaign === campaignId) {
    turns.forget(state.scene, character);
    if (state.sidebarCharacter === character) showSidebarCharacter(character);
    if (byId("stop").hidden) renderScene();
  }
  const campaign = selectedCampaign();
  if (campaign?.id === campaignId && campaign.played === character) showPlayed(campaign);
}

/** Show the new scene form for the selected campaign, keeping a valid location choice. */
function fillLocations() {
  const campaign = selectedCampaign();
  renderStageTitle();
  const changedCampaign = state.castCampaign !== campaign?.id;
  if (changedCampaign) {
    newCast.set([]);
    state.castCampaign = campaign?.id;
  }
  byId("new-scene-section").hidden = !campaign;
  const kept = state.newLocation?.custom_location && !changedCampaign
    ? state.newLocation
    : campaignList(campaign?.id, "locations").find(({ id, selectable }) => selectable && id === state.newLocation?.id);
  choose("locations", kept ?? null);
  if (campaign) showPlayed(campaign);
}

function renderConnection(profile, contextLimit) {
  const library = state.library;
  const model = profile?.model ?? library?.model;
  const context = contextLimit ?? library?.num_ctx;
  const connection = byId("connection-label");
  byId("connection-dot").dataset.ready = Boolean(model);
  byId("app-version").textContent = library?.version ? `RPG LLM ${library.version}` : "";
  if (model) {
    connection.textContent = context
      ? t("connection.model_tokens", { model, tokens: context.toLocaleString(locale) })
      : model;
  } else {
    connection.textContent = library ? t("connection.no_model") : t("connection.no_library");
  }
}

/** The NPC and the location of a scene, when it is known. */
function sceneLabel(sessionId) {
  const scene = state.sessions.find(({ id }) => id === sessionId);
  if (!scene) return "";
  const character = sceneCastNames(scene);
  const location = sceneLocationLabel(scene);
  return character ? t("scenes.character_at_location", { character, location }) : location;
}

function storyDateLabel(date, { showMoment = true } = {}) {
  return t(showMoment ? "date.full" : "date.day", {
    year: date.year, season: t(`season.${date.season}`), day: date.day, moment: t(`moment.${date.moment}`),
  });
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
  notice.textContent = t("scenes.none_in_campaign");

  for (const scene of scenes.toSorted(byStoryDate)) {
    const { id, closed, date: storyDate, updated_at: updatedAt } = scene;
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "saved-scene";
    if (state.scene?.id === id) button.setAttribute("aria-current", "true");
    button.onclick = () => openScene(id);

    const name = document.createElement("span");
    name.className = "saved-scene-name";
    name.textContent = [sceneCastNames(scene), sceneLocationLabel(scene)].filter(Boolean).join(" · ");

    const meta = document.createElement("span");
    meta.className = "saved-scene-meta";
    const played = new Date(updatedAt);
    const playedLabel = Number.isNaN(played.getTime()) ? "" : dateFormat.format(played);
    const when = storyDate ? storyDateLabel(storyDate) : playedLabel;
    meta.textContent = [scene.played ? npcLabel(scene, scene.played) : "", when].filter(Boolean).join(" · ");
    const lastPlayed = storyDate && playedLabel ? t("scenes.last_played", { date: playedLabel }) : "";
    button.title = [closed ? t("scenes.closed_scene") : "", lastPlayed].filter(Boolean).join(" · ");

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
    summary.textContent = t("context.calculating");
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
      throw new Error(t("context.unreadable"));
    }
    const count = (value) => numberFormat.format(value);
    const visiblePercent = Math.min(100, percent);
    const progress = `${count(percent)}%`;
    summary.textContent = t("context.summary", { percent: progress });
    const notes = [
      t("context.tokens", { used: count(used), limit: count(limit) }),
      t("context.reserve", { count: count(reserve) }),
      t("context.threshold", { percent: count(threshold) }),
    ];
    if (compacted > 0) {
      notes.push(t(compacted === 1 ? "context.compacted.one" : "context.compacted.other", { count: count(compacted) }));
    }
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
    summary.textContent = t("context.unavailable");
    details.textContent = "";
    meter.hidden = true;
  }
}

async function loadCharacterNotes(scene, character) {
  characterNotesRequest?.abort();
  const request = new AbortController();
  characterNotesRequest = request;
  const status = byId("character-load-status");
  const sheet = byId("character-sheet");
  const memories = byId("character-memories");
  status.textContent = t("common.loading_card");
  byId("character-intro").textContent = "";
  byId("sheet-section").open = false;
  sheet.replaceChildren();
  memories.replaceChildren();
  memories.hidden = true;
  try {
    const path = forCharacter(sceneApi(scene.id, "character"), character);
    const notes = await requestJson(path, { signal: request.signal });
    if (request.signal.aborted) return;
    renderMarkdown(sheet, notes.sheet || t("character.empty_card"));
    const intro = notes.sheet.split(/\n\s*\n/).map((block) => block.trim()).find((block) => block && !block.startsWith("#"));
    putText(byId("character-intro"), intro ?? "");
    if (notes.memories) {
      putText(memories, notes.memories);
      memories.hidden = false;
    }
    status.textContent = "";
  } catch (error) {
    if (request.signal.aborted) return;
    status.textContent = error instanceof ApiError ? error.message : t("character.load_failed");
  }
}

/** The controls under the last turn: versions, Regenerate and Edit, or why they are not available. */
function addTurnTools(list) {
  const scene = state.scene;
  const user = scene.messages.at(-2);
  const known = state.lastTurn?.scene === scene.id && state.lastTurn.count === scene.messages.length;
  if (scene.closed || !known) return;
  const tools = (buttons) => {
    const row = document.createElement("div");
    row.className = "turn-tools";
    for (const [label, onClick, title] of buttons) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "secondary";
      button.textContent = label;
      if (title) button.title = title;
      button.disabled = busy();
      button.addEventListener("click", onClick);
      row.append(button);
    }
    return row;
  };
  const deletion = state.lastTurn.deletable ? [[t("common.delete"), deleteLastMessage]] : [];
  const last = scene.messages.at(-1);
  if (last?.written) {
    // A turn written in place of a model is never regenerated: it can only be corrected or deleted.
    const item = list.lastElementChild;
    const edit = state.lastTurn.editable
      ? [[t("common.edit"), () => editMessage(item, last.content, t("common.save"), (content) => saveReply(content))]]
      : [];
    if (edit.length || deletion.length) item?.append(tools([...edit, ...deletion]));
    return;
  }
  // The narrator's opening, alone in the scene, has the tools of a reply.
  const opening = scene.messages.length === 1 && Boolean(scene.opening_notes);
  if (!opening && (user?.role !== "user" || last?.role !== "assistant")) {
    // A message without a reply, such as the opening of an older scene.
    if (deletion.length) list.lastElementChild?.append(tools(deletion));
    return;
  }
  const replyItem = list.lastElementChild;
  const reply = last;
  const direction = reply.variant_directions?.[reply.variants.indexOf(reply.content)];
  if (direction) {
    const note = document.createElement("p");
    note.className = "direction-note";
    note.textContent = t("stage.direction", { text: direction });
    replyItem.append(note);
  }
  if (!state.lastTurn.editable) {
    const note = document.createElement("p");
    note.className = "turn-note";
    note.textContent = t("turn.tools_unavailable", { reason: state.lastTurn.reason });
    replyItem.append(note);
    if (deletion.length) replyItem.append(tools(deletion));
    return;
  }
  const versions = reply.variants.length;
  const current = reply.variants.indexOf(reply.content);
  replyItem.append(tools([
    ...(versions > 1 ? [
      ["‹", () => chooseVariant((current - 1 + versions) % versions), t("turn.previous_version")],
      [`${current + 1}/${versions}`, () => {}, t("turn.shown_version")],
      ["›", () => chooseVariant((current + 1) % versions), t("turn.next_version")],
    ] : []),
    [t("turn.regenerate"), () => regenerate()],
    // An out-of-game answer and an NPC's pass can only be asked again.
    ...(reply.out_of_game || reply.passed ? [] : [
      [t("turn.regenerate_with_direction"), () => editMessage(replyItem, "", t("turn.regenerate"),
        (direction) => regenerate(direction), { placeholder: t("turn.direction_placeholder"), keepText: true })],
      [t("common.edit"), () => editMessage(replyItem, reply.content, t("common.save"), (content) => saveReply(content))],
    ]),
    ...deletion,
  ]));
}

/** Replace the text of a message with a field to correct it, or add the field under the text with keepText. */
function editMessage(item, content, action, save, { placeholder = "", keepText = false } = {}) {
  const form = document.createElement("form");
  form.className = "message-editor";
  const field = document.createElement("textarea");
  field.rows = Math.min(12, Math.max(3, Math.ceil(content.length / 70)));
  field.value = content;
  field.placeholder = placeholder;
  field.required = true;
  const confirm = document.createElement("button");
  confirm.className = "primary";
  confirm.type = "submit";
  confirm.textContent = action;
  const cancel = document.createElement("button");
  cancel.className = "secondary";
  cancel.type = "button";
  cancel.textContent = t("common.cancel");
  cancel.addEventListener("click", () => renderScene());
  const actions = document.createElement("div");
  actions.className = "turn-tools";
  actions.append(confirm, cancel);
  form.append(field, actions);
  submitOnEnter(field, form, confirm);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (field.value.trim()) save(field.value.trim());
  });
  if (keepText) item.querySelector(".message-body").after(form);
  else item.querySelector(".message-body").replaceWith(form);
  item.querySelector(".turn-tools:not(form .turn-tools)")?.remove();
  field.focus();
  // Bring the confirm button into view, below the field.
  actions.scrollIntoView({ block: "nearest" });
}

async function loadLastTurn(scene) {
  try {
    const result = await api(`/api/sessions/${encodeURIComponent(scene.id)}/last-turn`);
    if (state.scene !== scene || !byId("stop").hidden) return;
    state.lastTurn = { ...result, scene: scene.id, count: scene.messages.length };
    // Redrawing the transcript would discard a reply being edited.
    if (!byId("messages").querySelector(".message-editor")) renderScene();
  } catch {
    if (state.scene === scene) state.lastTurn = null;
  }
}

/** Read a reply that streams as lines of JSON: show each piece of text, then return the saved scene. */
async function streamReply(path, body, onText) {
  const response = await fetchApp(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const detail = typeof data?.detail === "string" ? data.detail : null;
    throw new ApiError(response.status, detail || t("common.request_failed", { status: response.status }));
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
  return null;
}

/**
 * Show the reply while it is written, under the given messages, and return the saved scene.
 * In a scene in turns, author is the NPC who writes it.
 */
async function narrate(path, body, visibleMessages, { discardOnStop = false, author = null } = {}) {
  let text = "";
  state.stopRequested = false;
  setWriting(true);
  renderScene([...visibleMessages, { role: "assistant", content: "", author }]);
  const live = byId("messages").lastElementChild.querySelector(".message-body");
  live.classList.add("writing");
  try {
    const saved = await streamReply(path, body, (piece) => {
      text += piece;
      live.replaceChildren();
      putText(live, text);
      positionTranscript();
    });
    if (saved || (discardOnStop && state.stopRequested)) return saved;
    throw new Error(t("turn.reply_interrupted"));
  } finally {
    setWriting(false);
  }
}

/** While a reply is written, Stop takes the place of Send and of the turn panel's Start. */
function setWriting(writing) {
  byId("stop").hidden = !writing;
  byId("turn-stop").hidden = !writing;
  byId("send").hidden = writing;
  byId("turn-start").hidden = writing;
}

function showReplyScene(scene, previous, character = null) {
  showScene(scene, { collapseTools: false, character });
  void loadLastTurn(scene);
  if (scene.compaction?.compacted_messages !== previous.compaction?.compacted_messages) {
    showSelectedMemories(scene);
    showWorld(scene);
    review.show(scene);
  }
}

function regenerate(direction = null) {
  const scene = state.scene;
  if (scene.messages.length === 1) {
    perform(t("turn.regenerating"), async () => {
      const updated = await api(`/api/sessions/${encodeURIComponent(scene.id)}/opening/regenerate`, {
        expected_message_count: 1, direction,
      });
      showScene(updated, { collapseTools: false });
      void loadLastTurn(updated);
    });
    return;
  }
  const path = `/api/sessions/${encodeURIComponent(scene.id)}/regenerate`;
  const messages = scene.messages.slice(0, -1);
  perform(t("turn.regenerating"), async () => {
    try {
      const updated = await narrate(path, { expected_message_count: scene.messages.length, direction }, messages, {
        discardOnStop: Boolean(messages.at(-1)?.character_intros?.length), author: scene.messages.at(-1).author,
      });
      if (updated) showReplyScene(updated, scene);
      else renderScene();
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

/** Remove the last message from the scene, with the hidden request or the turn that goes with it. */
function deleteLastMessage() {
  const scene = state.scene;
  if (!confirm(t("turn.delete_confirm"))) return;
  perform(t("turn.deleting"), async () => {
    const updated = await api(`/api/sessions/${encodeURIComponent(scene.id)}/last-message/delete`, {
      expected_message_count: scene.messages.length,
    });
    showScene(updated, { collapseTools: false });
    void loadLastTurn(updated);
  });
}

function chooseVariant(index) {
  changeScene("variant", { index }, t("turn.changing_version"));
}

function saveReply(content) {
  changeScene("reply", { content }, t("turn.saving_reply"));
}

function visibleMessage({ role, opening_pass: openingPass }) {
  return !openingPass && (role === "assistant" || role === "user");
}

function renderScene(visibleMessages = state.scene.messages) {
  const scene = state.scene;
  const previousTop = transcript.scrollTop;
  renderStageTitle();
  const meta = byId("scene-meta");
  meta.textContent = [
    sceneLocationLabel(scene),
    scene.date ? storyDateLabel(scene.date) : "",
    scene.weather && t(`weather.${scene.weather.condition}`),
    labelFor("campaigns", scene.campaign),
    scene.played ? npcLabel(scene, scene.played) : "",
  ].filter(Boolean).join(" · ");
  meta.hidden = false;
  byId("end-scene").hidden = scene.closed;
  byId("remove-scene").hidden = scene.closed;
  byId("export-scene").hidden = !scene.messages.length;
  byId("open-scene-direction").hidden = scene.closed;
  const directionNote = byId("scene-direction-note");
  directionNote.hidden = scene.closed || !scene.scene_direction;
  directionNote.textContent = scene.scene_direction ? t("scene.direction_note", { text: scene.scene_direction }) : "";
  byId("empty-message").textContent = t(scene.closed ? "stage.scene_closed"
    : scene.played === NARRATOR_SEAT ? "stage.write_opening" : "stage.scene_ready");
  renderOpeningNotes(scene);
  const panelShown = turns.render(scene);
  byId("turn").hidden = scene.closed || panelShown;
  followTurn(scene);
  if (entranceScene !== scene.id) {
    entranceScene = scene.id;
    closeEntrance();
    messagePick = null;
    byId("message-pick").hidden = true;
  }
  // Whoever plays the narrator writes the opening before anyone else plays.
  const narratorPlayed = scene.played === NARRATOR_SEAT;
  byId("pass-turn").hidden = !(userWrites(scene, currentSeat(scene)) && byId("stop").hidden)
    || (narratorPlayed && !scene.messages.length);
  // Out of game asks the narrator's model, which does not play when the player is the narrator.
  byId("out-of-game").hidden = narratorPlayed;
  // Only on the player's own turn; the narrator played hands over control once the opening is written.
  byId("release-played").hidden = !userWrites(scene, currentSeat(scene)) || !byId("stop").hidden
    || (narratorPlayed && !scene.messages.length);
  const canBringIn = !scene.closed && byId("stop").hidden;
  byId("entrance-toggle").hidden = !canBringIn;
  byId("turn-entrance").hidden = !canBringIn;
  byId("closed-notice").hidden = !scene.closed;
  showComposerPortrait(scene);

  const messages = byId("messages");
  messages.replaceChildren();
  for (const [index, message] of visibleMessages.entries()) {
    if (!visibleMessage(message)) continue;
    const { role, content } = message;
    const item = document.createElement("li");
    if (message.passed) {
      const name = npcLabel(scene, message.author);
      item.className = "direction-note pass-note";
      item.dataset.index = index;
      item.append(turns.authorAvatar(scene, message.author),
        content ? t("turns.pass_line", { name, text: content }) : t("turns.passes", { name }));
      messages.append(item);
      continue;
    }
    item.className = "message";
    item.dataset.role = role;
    item.dataset.index = index;
    const speaker = document.createElement("p");
    speaker.className = "speaker";
    if (message.author) {
      item.dataset.author = message.author;
      const name = npcLabel(scene, message.author);
      speaker.append(turns.authorAvatar(scene, message.author), name);
    } else speaker.textContent = t("stage.narrator");
    const body = document.createElement("p");
    body.className = "message-body";
    const tag = message.out_of_game ? "stage.out_of_game" : interpreted(scene, message) ? "stage.interpreted" : null;
    if (message.out_of_game) item.dataset.outOfGame = "";
    if (tag) {
      const element = document.createElement("span");
      element.className = "speaker-tag";
      element.textContent = t(tag);
      speaker.append(element);
    }
    putText(body, content);
    item.append(speaker, body);
    messages.append(item);
  }
  if (visibleMessages === scene.messages) addTurnTools(messages);
  markPickableMessages();
  const hasMessages = Boolean(messages.childElementCount);
  messages.hidden = !hasMessages;
  byId("empty-state").hidden = hasMessages;
  if (!followTranscript) transcript.scrollTop = previousTop;
  positionTranscript();
}

// The turn the side column last followed in a scene in turns, and whether the player chose an NPC since.
let followedTurn = null;
let chosenCharacter = false;

/**
 * In a scene in turns the side column follows whoever plays: a character's whole panel on its turn, and only the
 * picture and name of the narrator or of the character played on theirs, unless the player chooses a character.
 * When the turn passes to the character played, the input box takes the focus.
 */
function followTurn(scene) {
  const seat = currentSeat(scene);
  if (seat === null) return;
  const npcTurn = seat !== NARRATOR_SEAT && !userWrites(scene, seat);
  const turn = `${scene.id}/${scene.turn_index}/${seat}`;
  if (turn !== followedTurn) {
    followedTurn = turn;
    chosenCharacter = false;
    if (npcTurn && seat !== state.sidebarCharacter) showSidebarCharacter(seat);
    if (npcTurn) byId("character-panel").open = true;
    // On the player's turn the input box is ready for typing; on a phone the keyboard would cover the chat.
    if (userWrites(scene, seat) && !mobile.matches) byId("message").focus({ preventScroll: true });
  }
  byId("character-panel").hidden = !state.sidebarCharacter || (!npcTurn && !chosenCharacter);
}

/** In an empty scene where the player plays the narrator: what the opening of a model would have adapted. */
function renderOpeningNotes(scene) {
  const box = byId("opening-notes");
  const notes = scene?.opening_notes;
  box.hidden = !notes || scene.closed || Boolean(scene.messages.length);
  if (box.hidden) return;
  const time = byId("opening-notes-time");
  time.hidden = !scene.time_note;
  time.textContent = scene.time_note ? t("opening_notes.time_note", { text: scene.time_note }) : "";
  renderMarkdown(byId("opening-notes-location"), notes.location);
  byId("opening-notes-meanwhile").hidden = !notes.actions.length;
  byId("opening-notes-actions").replaceChildren(...notes.actions.map(({ who, text, situation }) => {
    const item = document.createElement("li");
    item.textContent = [`${who}: ${text}`, situation].filter(Boolean).join(" ");
    return item;
  }));
}

byId("opening-notes-draft").addEventListener("click", () => {
  const notes = state.scene?.opening_notes;
  if (!notes) return;
  const message = byId("message");
  message.value = notes.location;
  message.dispatchEvent(new Event("input"));
  message.focus();
});

/** Close the open scene and show the empty stage, as when the app starts. */
function closeScene() {
  state.scene = null;
  endAutoplay();
  state.sidebarCharacter = null;
  contextRequest?.abort();
  characterNotesRequest?.abort();
  renderStageTitle();
  for (const id of ["scene-meta", "open-scene-direction", "scene-direction-note", "end-scene", "remove-scene",
    "export-scene", "messages", "turn", "turn-panel",
    "turn-portrait", "closed-notice", "scene-context", "character-sidebar"]) {
    byId(id).hidden = true;
  }
  byId("empty-message").textContent = t("stage.empty");
  byId("opening-notes").hidden = true;
  byId("empty-state").hidden = false;
  renderSavedScenes();
  updateControls();
}

function selectCampaign() {
  // Clearing the campaign holds for this page only: the last campaign chosen is still the one remembered.
  state.noCampaign = !campaignField.value;
  if (state.scene && state.scene.campaign !== campaignField.value) closeScene();
  fillLocations();
  renderSavedScenes();
  rememberCampaign();
}

function showSelectedMemories(scene, options) {
  if (state.sidebarCharacter) showMemories(scene, state.sidebarCharacter, options);
}

function showSidebarCharacter(character) {
  const scene = state.scene;
  const name = npcLabel(scene, character);
  state.sidebarCharacter = character;
  byId("scene-character").value = character;
  byId("character-panel").hidden = false;
  byId("character-name").textContent = name;
  portraits.showScene(castGalleryPath(scene.world, scene.campaign, "characters", character), name);
  void loadCharacterNotes(scene, character);
  showSelectedMemories(scene);
  const exit = byId("exit-scene-character");
  exit.hidden = scene.closed;
  exit.disabled = busy() || hasLeft(scene, character);
}

function renderSceneCast(scene, characters, character, previousScene) {
  const changedScene = previousScene?.id !== scene.id;
  const previous = changedScene ? null : state.sidebarCharacter;
  // Keep a historical selection made by hand, but follow the active cast when the selected NPC leaves.
  const selectedLeft = hasLeft(scene, previous) && !hasLeft(previousScene, previous);
  const selected = character ?? (characters.includes(previous) && !selectedLeft
    ? previous : characters.find((id) => !hasLeft(scene, id)));
  const select = byId("scene-character");
  select.replaceChildren(...characters.map((id) => {
    const name = npcLabel(scene, id);
    return new Option(hasLeft(scene, id) ? t("cast.left_name", { name }) : name, id);
  }));
  if (!selected && characters.length) {
    const empty = new Option(t("cast.no_present_characters"), "");
    empty.disabled = true;
    select.prepend(empty);
  }
  select.hidden = characters.length === 0 || (characters.length === 1 && Boolean(selected));
  byId("scene-cast-empty").hidden = Boolean(characters.length);
  byId("character-panel").hidden = !selected;
  if (selected && (changedScene || selected !== state.sidebarCharacter)) showSidebarCharacter(selected);
  else if (selected) select.value = selected;
  else {
    select.value = "";
    state.sidebarCharacter = null;
    characterNotesRequest?.abort();
  }
}

function showScene(scene, { collapseTools = true, character = null } = {}) {
  const previous = state.scene;
  const changedScene = previous?.id !== scene.id;
  const characters = sceneCharacters(scene);
  const oldCharacters = sceneCharacters(previous);
  const changedCast = characters.length !== oldCharacters.length || characters.some((id, index) => id !== oldCharacters[index])
    || JSON.stringify(scene.character_exits ?? {}) !== JSON.stringify(previous?.character_exits ?? {});
  state.scene = scene;
  if (campaignField.value !== scene.campaign) {
    state.noCampaign = false;
    campaignField.value = scene.campaign;
    fillLocations();
  }
  rememberCampaign();
  state.sessions = [...state.sessions.filter(({ id }) => id !== scene.id), scene];
  byId("message").value = state.drafts.get(scene.id) ?? "";
  rememberScene(scene.id);
  if (collapseTools && mobile.matches) byId("scene-tools").open = false;
  if (changedScene) {
    followTranscript = true;
    byId("character-sidebar").hidden = false;
    if (compactCharacter.matches) byId("character-panel").open = false;
    void loadLocationImage(scene);
    showWorld(scene);
  }
  if (changedScene || changedCast) {
    renderSceneCast(scene, characters, character, previous);
    review.show(scene);
  }
  byId("exit-scene-character").hidden = scene.closed || !state.sidebarCharacter;
  renderScene();
  renderSavedScenes();
  updateControls();
  loadContextUsage(scene, { reset: changedScene });
  if (changedScene) void loadLastTurn(scene);
}

function openScene(id) {
  if (id === state.scene?.id) {
    if (mobile.matches) byId("scene-tools").open = false;
    return;
  }
  return perform(t("scenes.opening"), async () => {
    showScene(await api(`/api/sessions/${encodeURIComponent(id)}`));
  });
}

function load() {
  return perform(t("library.loading"), async () => {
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
      const previous = state.sessions.find(({ id }) => id === lastSceneId());
      const saved = state.library?.last_campaign;
      // The scene remembered by this browser may belong to a campaign left since, for example from another device.
      if (!state.scene && previous && (!saved || previous.campaign === saved)) {
        showScene(await api(`/api/sessions/${encodeURIComponent(previous.id)}`));
      }
    } else {
      const notice = byId("saved-notice");
      notice.textContent = t("scenes.read_failed");
      notice.hidden = false;
    }
    if (library.status === "rejected") throw library.reason;
    if (sessions.status === "rejected") throw sessions.reason;
  });
}

function createCampaign() {
  return perform(t("campaign.creating"), async () => {
    const campaign = await api("/api/campaigns", {
      name: campaignName.value.trim(), world: fields.worlds.value,
      start_season: campaignSeason.value, direction: byId("campaign-direction").value,
    });
    // The library carries the names of the new campaign's characters and places.
    state.library = await api("/api/library");
    campaignName.value = "";
    byId("campaign-direction").value = "";
    campaignSeason.selectedIndex = 0;
    byId("campaign-dialog").close();
    fillLibrary();
    campaignField.value = campaign.id;
    selectCampaign();
  });
}

function startCampaignScene() {
  return perform("", async () => {
    const campaign = selectedCampaign();
    const start = byId("start");
    const veil = byId("scene-preparation-veil");
    const label = start.textContent;
    start.textContent = t("scenes.preparing");
    veil.hidden = false;
    try {
      const scene = await api("/api/sessions", {
        campaign: campaign.id, characters: newCast.ids(),
        ...locationSelection(state.newLocation),
        played_present: byId("new-scene-player").checked,
      });
      if (scene.custom_location) choose("locations", null);
      showScene(scene);
    } finally {
      veil.hidden = true;
      start.textContent = label;
    }
  });
}

byId("retry").addEventListener("click", load);
byId("open-world-info").addEventListener("click", openWorldInfo);
byId("world-info-dialog").addEventListener("close", (event) => {
  if (!event.currentTarget.open) worldInfoRequest?.abort();
});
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
const openChooser = setupChooser({
  onEntries: (kind, campaign, entries) => {
    state.library[kind === "locations" ? "places" : "cast"][campaign.id] = entries;
    if (kind === "locations" && campaign.id === selectedCampaign()?.id && state.newLocation?.id) {
      const current = entries.find(({ id, selectable }) => selectable && id === state.newLocation.id);
      choose("locations", current ?? null);
    }
  },

  openPortraits: (campaign, kind, entry, onChange) => openGallery(campaign.world, kind, entry.id, entry.name, onChange, campaign.id),
  editCard: (campaign, kind, entry, onClose) => openWorldEditor(
    { campaign },
    { tab: kind, card: entry?.id ?? null, newCard: !entry, onClose },
  ),
});
const newCast = setupCastPicker(byId("new-scene-cast"), openChooser, selectedCampaign, {
  excluded: () => [selectedCampaign()?.played].filter(Boolean),
});
const entranceDialog = byId("entrance-dialog");
const presentCharacters = () => sceneCharacters(state.scene).filter((id) => !hasLeft(state.scene, id));
// The character played enters on their own, with Enter the scene.
const entrance = setupCastPicker(byId("entrance-list"), openChooser, selectedCampaign, {
  excluded: () => [...presentCharacters(), ...(state.scene?.played ? [state.scene.played] : [])],
  onChange: updateEntranceControls,
});
let entranceScene = null;

function updateEntranceControls() {
  const unavailable = busy() || !entrance.ids().length;
  byId("introduce-characters").disabled = unavailable;
  // Whoever plays the narrator has the newcomer tell their own entrance, or writes it and marks them present.
  byId("introduce-characters").hidden = state.scene?.played === NARRATOR_SEAT;
  // A character tells their own entrance alone.
  byId("own-entrance").disabled = busy() || entrance.ids().length !== 1;
  byId("mark-present-characters").disabled = unavailable;
}

/** Close the Entering the scene window; closing it empties the entrance list. */
function closeEntrance() {
  if (entranceDialog.open) entranceDialog.close();
  entrance.set([]);
}

entranceDialog.addEventListener("close", () => entrance.set([]));

const exitDialog = byId("exit-dialog");
let exitingCharacter = null;

/** Offer the two ways an NPC leaves: an exit narrated now, or the narrator message in which they already left. */
function showExitChoice(scene, character) {
  exitingCharacter = character;
  byId("exit-title").textContent = t("cast.exit_title", { name: npcLabel(scene, character) });
  // Whoever plays the narrator writes the exit, then marks it.
  byId("narrate-exit").hidden = scene.messages.at(-1)?.role !== "assistant" || scene.played === NARRATOR_SEAT;
  // In a scene in turns the NPC can tell its own exit, even right after the player's message.
  byId("own-exit").hidden = currentSeat(scene) === null;
  exitDialog.showModal();
}

// The choice of a message in the chat, such as the reply from which NPCs were already present.
let messagePick = null;

/** A message of the story told, the player's or the narrator's, that a choice in the chat can offer. */
function storyMessage(message) {
  return visibleMessage(message) && !message.out_of_game;
}

/** A narrator reply that an NPC lives: from their entrance and before their exit. */
function livedReply(scene, character, message, index) {
  const end = scene.character_exits?.[character] ?? scene.messages.length;
  return storyMessage(message) && message.role === "assistant" && index >= scene.character_starts[character] && index < end;
}

/** Ask to click a message in the chat; onConfirm receives its index once the player confirms it. */
function startMessagePick(scene, { choosable, prompt, onConfirm }) {
  const indexes = new Set([...scene.messages.entries()]
    .filter(([index, message]) => choosable(message, index)).map(([index]) => index));
  messagePick = { choosable: indexes, prompt, onConfirm, chosen: null };
  renderMessagePick();
}

function endMessagePick() {
  messagePick = null;
  renderMessagePick();
}

function markPickableMessages() {
  const messages = byId("messages");
  messages.classList.toggle("picking", Boolean(messagePick));
  for (const item of messages.querySelectorAll(".message")) {
    const index = Number(item.dataset.index);
    item.classList.toggle("choosable", Boolean(messagePick?.choosable.has(index)));
    item.classList.toggle("chosen", messagePick?.chosen === index);
  }
}

function renderMessagePick() {
  byId("message-pick").hidden = !messagePick;
  markPickableMessages();
  if (messagePick) {
    byId("message-pick-text").textContent = messagePick.chosen === null
      ? messagePick.prompt : t("cast.pick_chosen", { number: messagePick.chosen + 1 });
    byId("message-pick-confirm").hidden = messagePick.chosen === null;
  }
  updateControls();
}

function exitCharacter(scene, character, message) {
  const name = npcLabel(scene, character);
  void perform(t("cast.exiting", { name }), async () => {
    const updated = await api(sceneApi(scene.id, `characters/${encodeURIComponent(character)}/exit`), {
      message, expected_message_count: scene.messages.length,
    });
    showScene(updated, { collapseTools: false });
    byId("character-panel").open = true;
    review.show(updated);
    showSelectedMemories(updated, { analysis: null });
  });
}

/** Change the cast and show the updated scene; on a conflict the scene changed meanwhile, so reload it. */
async function changeCast(scene, character, action) {
  try {
    const updated = await action();
    if (updated) showReplyScene(updated, scene, character);
    else renderScene();
    return updated;
  } catch (error) {
    renderScene();
    if (error instanceof ApiError && error.status === 409) {
      showScene(await api(`/api/sessions/${encodeURIComponent(scene.id)}`), { collapseTools: false });
      void loadLastTurn(state.scene);
    }
    throw error;
  }
}

function addCharacters(scene, body) {
  const path = sceneApi(scene.id, "characters");
  const entering = body.start === undefined;
  const returning = body.characters.filter((character) => hasLeft(scene, character));
  void perform(t(returning.length ? "cast.returning" : entering ? "cast.entering" : "cast.registering"), async () => {
    const updated = await changeCast(scene, body.characters[0], async () => {
      await analyzeBeforeReturning(scene, returning);
      return entering ? narrate(path, body, scene.messages, { discardOnStop: true }) : api(path, body);
    });
    if (updated) closeEntrance();
  });
}

async function analyzeBeforeReturning(scene, returning) {
  // The turns up to an exit must be analyzed before a new entrance replaces that presence period.
  for (const character of returning) {
    await requestJson(sceneMemories(scene.id, character, "analyze"), { method: "POST" });
  }
}

/** Have the narrator write the reply in which the NPC leaves; the exit is recorded on that reply. */
function narrateExit(scene, character) {
  const path = sceneApi(scene.id, `characters/${encodeURIComponent(character)}/exit`);
  const name = npcLabel(scene, character);
  void perform(t("cast.narrating_exit", { name }), () => changeCast(scene, null, () => narrate(
    path, { expected_message_count: scene.messages.length }, scene.messages, { discardOnStop: true },
  )));
}

byId("scene-character").addEventListener("change", (event) => {
  chosenCharacter = true;
  showSidebarCharacter(event.currentTarget.value);
  byId("character-panel").hidden = false;
  byId("character-panel").open = true;
});
byId("own-entrance").addEventListener("click", () => {
  const scene = state.scene;
  const [character] = entrance.ids();
  if (!scene || scene.closed || !character || busy()) return;
  const returning = hasLeft(scene, character) ? [character] : [];
  const body = { characters: [character], expected_message_count: scene.messages.length, own_turn: true };
  void perform(t("cast.entering_own", { name: npcLabel(scene, character) }), async () => {
    const updated = await changeCast(scene, character, async () => {
      await analyzeBeforeReturning(scene, returning);
      return narrate(sceneApi(scene.id, "characters"), body, scene.messages, { discardOnStop: true, author: character });
    });
    if (updated) closeEntrance();
  });
});
byId("mark-present-characters").addEventListener("click", () => {
  const scene = state.scene;
  const characters = entrance.ids();
  if (!scene || scene.closed || !characters.length) return;
  closeEntrance();
  const name = listFormat.format(characters.map((id) => npcLabel(scene, id)));
  startMessagePick(scene, {
    choosable: storyMessage,
    prompt: t("cast.pick_present", { name }),
    onConfirm: (start) => addCharacters(scene, { characters, expected_message_count: scene.messages.length, start }),
  });
});
byId("exit-scene-character").addEventListener("click", () => {
  const scene = state.scene;
  const character = state.sidebarCharacter;
  if (!scene || scene.closed || !character || hasLeft(scene, character)) return;
  showExitChoice(scene, character);
});
/** Choose an NPC to enter, from the input box or, in a scene in turns, from the turn panel. */
function openEntrance() {
  const campaign = selectedCampaign();
  if (!campaign || !state.scene || state.scene.closed) return;
  openChooser("characters", campaign, (entry) => {
    entrance.set([entry]);
    entranceDialog.showModal();
  }, presentCharacters());
}

byId("entrance-toggle").addEventListener("click", openEntrance);
byId("turn-entrance").addEventListener("click", openEntrance);
byId("introduce-characters").addEventListener("click", () => {
  const scene = state.scene;
  const characters = entrance.ids();
  if (!scene || scene.closed || !characters.length) return;
  closeEntrance();
  // On the narrator's turn the newcomers come with it; on another one the narrator tells their entrance at once.
  if (currentSeat(scene) === NARRATOR_SEAT) playSceneTurn(false, null, characters);
  else addCharacters(scene, { characters, expected_message_count: scene.messages.length });
});
byId("own-exit").addEventListener("click", () => {
  const scene = state.scene;
  const character = exitingCharacter;
  exitDialog.close();
  if (!scene || scene.closed || busy()) return;
  const path = sceneApi(scene.id, `characters/${encodeURIComponent(character)}/exit`);
  const name = npcLabel(scene, character);
  void perform(t("cast.leaving", { name }), () => changeCast(scene, null, () => narrate(
    path, { expected_message_count: scene.messages.length, own_turn: true }, scene.messages,
    { discardOnStop: true, author: character },
  )));
});
byId("narrate-exit").addEventListener("click", () => {
  const scene = state.scene;
  exitDialog.close();
  if (!scene || scene.closed || busy()) return;
  narrateExit(scene, exitingCharacter);
});
byId("mark-gone").addEventListener("click", () => {
  const scene = state.scene;
  exitDialog.close();
  if (!scene || scene.closed || busy()) return;
  const character = exitingCharacter;
  startMessagePick(scene, {
    choosable: (message, index) => livedReply(scene, character, message, index),
    prompt: t("cast.pick_exit", { name: npcLabel(scene, character) }),
    onConfirm: (message) => exitCharacter(scene, character, message),
  });
});
byId("messages").addEventListener("click", (event) => {
  const index = Number(event.target.closest(".message")?.dataset.index);
  if (!messagePick?.choosable.has(index)) return;
  messagePick.chosen = index;
  renderMessagePick();
});
byId("message-pick-cancel").addEventListener("click", endMessagePick);
byId("message-pick-confirm").addEventListener("click", () => {
  const scene = state.scene;
  const pick = messagePick;
  if (!scene || !pick || pick.chosen === null) return;
  endMessagePick();
  pick.onConfirm(pick.chosen);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && messagePick && !document.querySelector("dialog[open]")) endMessagePick();
});
fields.worlds.addEventListener("change", updateControls);
/** Follow a change to the cards of a campaign's copy of its world in the column and in its open scene. */
function campaignCardsChanged(campaignId) {
  fillLibrary();
  const scene = state.scene;
  if (scene?.campaign !== campaignId) return;
  const characters = sceneCharacters(scene);
  for (const id of characters) turns.forget(scene, id);
  renderSceneCast(scene, characters, state.sidebarCharacter, scene);
  if (state.sidebarCharacter) showSidebarCharacter(state.sidebarCharacter);
  void loadLocationImage(scene);
  if (byId("stop").hidden) renderScene();
}

const openWorldEditor = setupWorldEditor({
  onChanged: async ({ world, campaign }) => {
    state.library = await api("/api/library");
    if (campaign) {
      campaignCardsChanged(campaign);
      if (state.scene?.campaign === campaign) showWorld(state.scene, { refresh: true });
    } else {
      fillLibrary();
      if (world) fields.worlds.value = world;
      if (world) templateWorld.value = world;
    }
    updateControls();
  },
  openImages: openGallery,
});

/** The Campaign window of the selected campaign, at a tab and card; the World window of a world without one. */
function openCampaignEditor(options = {}) {
  const campaign = selectedCampaign();
  if (campaign) return openWorldEditor({ campaign }, options);
  if (templateWorld.value) return openWorldEditor({ world: templateWorld.value }, options);
}

byId("new-world").addEventListener("click", () => openWorldEditor());
byId("new-template-world").addEventListener("click", () => openWorldEditor());
byId("edit-world").addEventListener("click", () => {
  if (fields.worlds.value) openWorldEditor({ world: fields.worlds.value });
});
byId("open-world-editor").addEventListener("click", () => openCampaignEditor());
byId("edit-character-card").addEventListener("click", () => {
  if (state.sidebarCharacter) openCampaignEditor({ tab: "characters", card: state.sidebarCharacter });
});
byId("clear-campaign").addEventListener("click", () => {
  campaignField.value = "";
  selectCampaign();
  updateControls();
});
templateWorld.addEventListener("change", updateControls);
for (const [kind, { button }] of Object.entries(choices)) {
  button.addEventListener("click", () => {
    const campaign = selectedCampaign();
    if (campaign) openChooser(kind, campaign, kind === "played" ? choosePlayed : (entry) => choose(kind, entry));
  });
}
byId("play-nobody").addEventListener("click", () => choosePlayed(null));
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
    // Time passing between scenes leaves the page where it is.
    if (state.scene?.id === session.id) showScene(session, { collapseTools: false });
  },
  // A new NPC changes the campaign's cards and the scene's cast.
  onCastChanged: async (session) => {
    state.library = await api("/api/library");
    showScene(session, { collapseTools: false });
  },
  onOpened: (scene) => {
    const campaign = { ...state.library.campaigns.find(({ id }) => id === scene.campaign), played: scene.played };
    updateCampaign(campaign);
    if (selectedCampaign()?.id === campaign.id) showPlayed(campaign);
    showScene(scene);
  },
  onDone: (scene) => {
    if (!scene.id || state.scene?.id !== scene.id) return;
    showSelectedMemories(scene);
    showWorld(scene);
    review.show(scene);
    loadContextUsage(scene);
    void loadLastTurn(scene);
  },
});
byId("end-scene").addEventListener("click", () => {
  const scene = state.scene;
  if (!scene || scene.closed) return;
  void perform(t("scenes.opening"), async () => {
    const [current, campaign] = await Promise.all([
      api(`/api/sessions/${encodeURIComponent(scene.id)}`), api(`/api/campaigns/${encodeURIComponent(scene.campaign)}`),
    ]);
    updateCampaign(campaign);
    if (current.updated_at !== scene.updated_at) showScene(current, { collapseTools: false });
    if (!current.closed) openEndScene(current);
  });
});
const sceneDirectionDialog = byId("scene-direction-dialog");
byId("open-scene-direction").addEventListener("click", () => {
  const scene = state.scene;
  if (!scene || scene.closed || busy()) return;
  byId("scene-direction-field").value = scene.scene_direction;
  sceneDirectionDialog.returnValue = "";
  sceneDirectionDialog.showModal();
});
sceneDirectionDialog.addEventListener("close", () => {
  const scene = state.scene;
  const action = sceneDirectionDialog.returnValue;
  if (!scene || (action !== "save" && action !== "clear")) return;
  const direction = action === "save" ? byId("scene-direction-field").value.trim() : "";
  void perform("", async () => {
    const updated = await api(`/api/sessions/${encodeURIComponent(scene.id)}/direction`, {
      expected_message_count: scene.messages.length, direction,
    }, "PUT");
    showScene(updated, { collapseTools: false });
  });
});
byId("export-scene").addEventListener("click", () => {
  const scene = state.scene;
  if (!scene || busy()) return;
  void perform("", () => downloadFile(`/api/sessions/${encodeURIComponent(scene.id)}/export`));
});
byId("remove-scene").addEventListener("click", () => {
  const scene = state.scene;
  if (!scene || scene.closed || busy()) return;
  if (!confirm(t("scenes.remove_confirm", { name: sceneLocationLabel(scene) }))) return;
  void perform(t("scenes.removing"), async () => {
    await ensureOk(await fetchApp(`/api/sessions/${encodeURIComponent(scene.id)}`, { method: "DELETE" }));
    state.sessions = state.sessions.filter(({ id }) => id !== scene.id);
    state.drafts.delete(scene.id);
    if (lastSceneId() === scene.id) rememberScene(null);
    closeScene();
  });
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
  sceneLabel,
  onLoaded: (loaded) => perform(t("saves.opening_loaded"), async () => {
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
  const campaign = selectedCampaign();
  if (!campaign) return;
  void perform(t("scenes.opening"), async () => {
    const [latest, sessions] = await Promise.all([
      api(`/api/campaigns/${encodeURIComponent(campaign.id)}`), api("/api/sessions"),
    ]);
    updateCampaign(latest);
    state.sessions = sessions;
    renderSavedScenes();
    // A scene may have been opened elsewhere since the page last read them.
    if (hasOpenScene(sessions, campaign.id)) return;
    const chosen = sessions.find((scene) => scene.campaign === campaign.id);
    if (chosen) openEndScene(await api(`/api/sessions/${encodeURIComponent(chosen.id)}`), "skip");
    else openEndScene({ campaign: campaign.id }, "campaign");
  });
});

byId("message").addEventListener("input", (event) => {
  if (state.scene) state.drafts.set(state.scene.id, event.currentTarget.value);
  updateControls();
});

function stopReply() {
  if (!state.scene) return;
  state.stopRequested = true;
  void fetch(`/api/sessions/${encodeURIComponent(state.scene.id)}/stop`, { method: "POST" });
}

byId("stop").addEventListener("click", stopReply);
byId("turn-stop").addEventListener("click", stopReply);

byId("message").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.altKey || event.isComposing) return;

  event.preventDefault();
  if (!event.repeat && !byId("send").disabled) byId("turn").requestSubmit();
});

/** Send the input box as a story turn, skip the turn ("pass") or ask the narrator out of game ("out_of_game"). */
function sendPlayerTurn(kind = "story") {
  const scene = state.scene;
  const message = byId("message");
  const content = message.value.trim();
  if (!scene || (kind !== "pass" && !content)) return;
  // A passed turn leaves the text in the input box for the player's next turn.
  if (kind === "pass") void moveSceneTurn("skip", t("turns.passing")).then(() => resumeAutoplay(scene));
  else if (kind === "out_of_game") void askOutOfGame(scene, message, true);
  else {
    void writeTurn(scene, content, () => {
      message.value = "";
      state.drafts.delete(scene.id);
    }).then((saved) => {
      if (saved) resumeAutoplay(scene);
    });
  }
}

/**
 * Ask the narrator the text of a field out of game, and resolve whether the answer came. The field is emptied while
 * the narrator answers and gets its text back on failure; keepDraft also keeps it among the scene's drafts.
 */
async function askOutOfGame(scene, field, keepDraft = false) {
  const draft = field.value;
  const content = draft.trim();
  const pending = { role: "user", content, out_of_game: true };
  const progress = t(state.nearThreshold ? "turn.compacting" : "turn.answering_out_of_game");
  let answered = false;
  await perform(progress, async () => {
    field.value = "";
    const path = `/api/sessions/${encodeURIComponent(scene.id)}`;
    const restoreDraft = () => {
      if (keepDraft) state.drafts.set(scene.id, draft);
      field.value = draft;
      renderScene();
    };
    let updated;
    try {
      updated = await narrate(`${path}/out-of-game`, { content, expected_message_count: scene.messages.length },
        [...scene.messages, pending]);
    } catch (error) {
      restoreDraft();
      if (!(error instanceof ApiError) || error.status !== 409) throw error;
      byId("progress").textContent = t("turn.updating_scene");
      showScene(await api(path), { collapseTools: false });
      throw new Error(t("turn.check_last_turns", { message: error.message }));
    }
    if (!updated) {
      restoreDraft();
      return;
    }
    answered = true;
    if (keepDraft) state.drafts.delete(scene.id);
    showReplyScene(updated, scene);
  });
  return answered;
}

/**
 * Record the turn the player writes for the seat whose turn it is, the one played or another one interpreted, and
 * resolve whether it was saved; onSaved runs before the scene is drawn again.
 */
async function writeTurn(scene, content, onSaved = () => {}) {
  const path = `/api/sessions/${encodeURIComponent(scene.id)}`;
  let saved = false;
  await perform(t("turns.saving"), async () => {
    let updated;
    try {
      updated = await api(`${path}/turns/write`, {
        expected_message_count: scene.messages.length, seat: currentSeat(scene), content,
      });
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 409) throw error;
      // Someone else changed the scene or the turn: show it as it is now.
      showScene(await api(path), { collapseTools: false });
      throw error;
    }
    saved = true;
    onSaved();
    showScene(updated, { collapseTools: false });
    void loadLastTurn(updated);
  });
  return saved;
}

/** Play the narrator's or the current NPC's turn, or call the narrator now; the narrator follows the direction and
 * brings in the characters entering. With release, the model plays the seat played, for this turn only. */
function playSceneTurn(callNarrator, direction = null, entering = [], release = false) {
  return perform("", () => playTurn(callNarrator, direction, entering, release));
}

/** Play one turn as playSceneTurn does, inside perform; return the saved scene, or null when nothing was saved. */
async function playTurn(callNarrator, direction = null, entering = [], release = false) {
  const scene = state.scene;
  const seat = callNarrator ? NARRATOR_SEAT : currentSeat(scene);
  const returning = entering.filter((character) => hasLeft(scene, character));
  const author = seat === NARRATOR_SEAT ? null : seat;
  byId("progress").textContent = returning.length ? t("cast.returning") : state.nearThreshold ? t("turn.compacting")
    : author ? t("turns.playing", { name: npcLabel(scene, author) }) : t("turn.replying");
  await analyzeBeforeReturning(scene, returning);
  const updated = await narrate(`/api/sessions/${encodeURIComponent(scene.id)}/turns/play`, {
    expected_message_count: scene.messages.length, narrator: callNarrator, character_intros: entering,
    direction: direction || undefined, release,
  }, scene.messages, { discardOnStop: Boolean(entering.length), author }).catch((error) => {
    renderScene();
    throw error;
  });
  if (!updated) {
    renderScene();
    return null;
  }
  showReplyScene(updated, scene, entering[0]);
  return updated;
}

// The automatic play under way: its scene, the rounds left and those asked for.
let autoplay = null;
const autoplayField = byId("turn-autoplay-turns");

/** Play the turns of the seats not played, round after round, for the given number of rounds; on the turn of the
 * seat played it waits for the player and goes on once they have played. */
function autoplayScene(rounds) {
  autoplay = { scene: state.scene.id, rounds, asked: rounds };
  continueAutoplay();
}

function endAutoplay() {
  if (autoplay) autoplayField.value = autoplay.asked;
  autoplay = null;
}

/** Count a round when the turn goes back to the start of the order, and end the play when none is left. */
function countRound(previous, updated) {
  if (!autoplay || updated.turn_index > previous.turn_index) return;
  autoplay.rounds -= 1;
  autoplayField.value = autoplay.rounds;
  if (autoplay.rounds <= 0) endAutoplay();
}

function continueAutoplay() {
  return perform("", async () => {
    try {
      while (autoplay) {
        const scene = state.scene;
        const seat = currentSeat(scene);
        // The narrator never leaves: with nobody else in the scene there is nothing left to play.
        if (scene?.id !== autoplay.scene || seat === null || !scene.turn_order.some((other) => other !== NARRATOR_SEAT)) {
          endAutoplay();
        } else if (userWrites(scene, seat)) {
          return;
        } else {
          const updated = await playTurn(false);
          if (!updated || state.stopRequested) endAutoplay();
          else countRound(scene, updated);
        }
      }
    } catch (error) {
      endAutoplay();
      throw error;
    }
  });
}

/** After the player's turn, go on with the automatic play under way, if the turn moved. */
function resumeAutoplay(previous) {
  const scene = state.scene;
  if (!autoplay || scene === previous || scene?.id !== autoplay.scene) return;
  countRound(previous, scene);
  if (autoplay) void continueAutoplay();
}

function moveSceneTurn(action, progress = "") {
  const scene = state.scene;
  return perform(progress, async () => {
    const updated = await api(`/api/sessions/${encodeURIComponent(scene.id)}/turns/move`, {
      expected_message_count: scene.messages.length, action,
    });
    showScene(updated, { collapseTools: false });
  });
}

byId("turn").addEventListener("submit", (event) => {
  event.preventDefault();
  sendPlayerTurn();
});
byId("pass-turn").addEventListener("click", () => sendPlayerTurn("pass"));
byId("out-of-game").addEventListener("click", () => sendPlayerTurn("out_of_game"));
byId("release-played").addEventListener("click", () => {
  const scene = state.scene;
  void playSceneTurn(false, null, [], true).then(() => resumeAutoplay(scene));
});

const portraits = setupPortraits();
const turns = setupTurns({
  label: npcLabel,
  avatar,
  onPlay: playSceneTurn,
  onAutoplay: autoplayScene,
  onMove: moveSceneTurn,
  onWrite: (content) => writeTurn(state.scene, content),
  onOutOfGame: (field) => askOutOfGame(state.scene, field),
  onImage: () => {
    if (state.scene && byId("stop").hidden && !byId("messages").querySelector(".message-editor")) renderScene();
  },
});
byId("composer-portrait").addEventListener("click", openPlayedPortraits);
byId("location-image").addEventListener("click", openLocationImages);
const refreshContext = (sceneId) => {
  if (state.scene?.id !== sceneId) return;
  loadContextUsage(state.scene);
  review.refresh();
};
const showMemories = setupMemories(refreshContext);
const showWorld = setupWorld(refreshContext);
const review = setupReview((sceneId) => {
  if (state.scene?.id !== sceneId) return;
  showSelectedMemories(state.scene, { refresh: true });
  showWorld(state.scene, { refresh: true });
  loadContextUsage(state.scene);
  void loadLastTurn(state.scene);
});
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
const showModels = setupSettings((profile, contextLimit) => {
  if (state.library) {
    state.library.model = profile.model;
    state.library.num_ctx = contextLimit;
  }
  renderConnection(profile, contextLimit);
  if (state.scene) loadContextUsage(state.scene);
  if (!state.library) load();
});
setupLanguage();
setupGeneralSwitches();
setupHelpTips(byId("options-dialog"));
for (const dialog of document.querySelectorAll("dialog")) setupButtonTips(dialog);
setupButtonTips(document.body);
setupOptions({ showModels, showSaves });
load();
