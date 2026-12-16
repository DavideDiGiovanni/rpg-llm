"use strict";

/**
 * The end of scene and the passing of time in the middle of a scene: update memories and world and review every
 * proposal, turn new characters into NPCs with their memories, propose the profile, let story time pass, review what the NPCs did off screen
 * and, at the end of a scene, open the next one.
 */
function setupEndScene({ library, choose, onCampaign, onTimePassed, onOpened, onCastChanged, onDone }) {
  const dialog = byId("end-scene-dialog");
  const status = byId("end-status");
  const veil = byId("end-busy");
  const error = byId("end-error");
  const close = dialog.querySelector(".modal-header button");
  const content = dialog.querySelector(".modal-content");
  const days = byId("end-days");
  const moment = byId("end-moment");
  const offscreenToggle = byId("end-offscreen");
  const offscreenList = byId("end-offscreen-list");
  const noteField = byId("end-note");
  const stepList = byId("end-steps");
  const modes = {
    end: { title: t("scene.end_scene"), steps: ["review", "npcs", "profile", "time", "offscreen", "next"],
      question: t("end_scene.question_end") },
    skip: { title: t("scene.pass_time"), steps: ["review", "time", "offscreen"],
      question: t("end_scene.question_skip") },
    campaign: { title: t("scene.pass_time"), steps: ["time"], question: t("end_scene.question_skip") },
  };
  let scene = null;
  let mode = modes.end;
  let busy = false;
  let draft = null;
  let draftKey = "";
  let nextStepRequest = 0;
  let profileCandidates = [];
  let reviewProposals = [];
  // The cards drafted for the new NPCs, by subject, and the NPCs created during this window.
  let npcDrafts = new Map();
  let createdNpcs = new Set();
  const nextCast = setupCastPicker(byId("end-scene-cast"), choose, campaign, {
    excluded: () => (draft?.next?.played ? [draft.next.played] : []), onChange: saveNextCast,
  });

  function persist() {
    try {
      sessionStorage.setItem(draftKey, JSON.stringify(draft));
    } catch { /* The wizard is usable without browser storage. */ }
  }

  function savedDraft() {
    try {
      return JSON.parse(sessionStorage.getItem(draftKey));
    } catch {
      return null;
    }
  }

  function clearDraft() {
    try {
      sessionStorage.removeItem(draftKey);
    } catch { /* The wizard is usable without browser storage. */ }
  }

  // Off-screen actions need some time to pass.
  function meanwhile(time = draft.time) {
    return time.enabled && time.advance.kind !== "nessuno";
  }

  function canVisit(step) {
    if (!mode.steps.includes(step)) return false;
    if (step === "offscreen") return meanwhile() && draft.time.valid;
    if (step === "next") return draft.time.valid && (!meanwhile() || draft.reviewed);
    return true;
  }

  function updateSteps() {
    for (const item of stepList.children) {
      const step = item.dataset.step;
      item.hidden = !mode.steps.includes(step) || (step === "offscreen" && !meanwhile());
      const button = item.querySelector("button");
      button.disabled = !canVisit(step);
      if (step === draft.step) button.setAttribute("aria-current", "step");
      else button.removeAttribute("aria-current");
    }
  }

  function show(step) {
    draft.step = step;
    for (const section of dialog.querySelectorAll("section[data-step]")) section.hidden = section.dataset.step !== step;
    updateSteps();
    persist();
  }

  function campaign() {
    return library().campaigns.find(({ id }) => id === scene.campaign);
  }

  /** Cover the window below its header while the server works, so it can show it is busy. */
  function showVeil(message) {
    const header = dialog.querySelector(".modal-header").offsetHeight;
    veil.style.top = `${dialog.scrollTop + header}px`;
    veil.style.height = `${dialog.clientHeight - header}px`;
    dialog.style.overflow = message ? "hidden" : "";
    status.textContent = message;
    veil.hidden = !message;
  }

  async function run(message, action, { preparingScene = false } = {}) {
    if (busy) return;
    busy = true;
    veil.classList.toggle("scene-preparation-veil", preparingScene);
    showVeil(message);
    error.hidden = true;
    // Closing the window mid-request would lose the request's next step, so Close and Esc wait too.
    content.inert = true;
    close.disabled = true;
    try {
      await action();
    } catch (failure) {
      showError(failure instanceof ApiError ? failure.message : t("end_scene.failed"));
    } finally {
      showVeil("");
      busy = false;
      content.inert = false;
      close.disabled = false;
    }
  }

  function showError(message) {
    error.textContent = message;
    error.hidden = false;
  }

  /** The locations ("locations") or characters ("characters") of the scene's campaign. */
  function worldEntries(kind) {
    return library()[kind === "locations" ? "places" : "cast"]?.[scene.campaign] ?? [];
  }

  /** An entry of the scene's world with the given id. */
  function worldEntry(kind, id) {
    return worldEntries(kind).find((entry) => entry.id === id) ?? { id, name: id };
  }

  /** Fill a step's list with the pending proposals that match, grouped by owner, and return them. */
  async function loadProposals(list, empty, matches, reload) {
    const review = await pendingProposals(scene);
    const proposals = review.proposals.filter(matches);
    byId(list).replaceChildren(...proposalGroups(
      proposals,
      (proposal, decision, reason) => run(t("common.saving"), async () => {
        try {
          await decideProposal(proposal, decision, reason);
        } finally {
          await reload();
        }
      }),
      (group) => run(t("common.approving"), async () => {
        try {
          for (const proposal of group) await decideProposal(proposal, "approved");
        } finally {
          await reload();
        }
      }),
      reload,
    ));
    if (empty) byId(empty).hidden = Boolean(proposals.length);
    return { proposals, profileCandidates: review.profileCandidates };
  }

  const isProfile = (proposal) => proposal.kind === "profile";

  /** Every pending proposal, except the profile ones when the window has a Profile step of their own. */
  async function loadReview() {
    const { proposals } = await loadProposals(
      "end-review-list", "end-review-empty", (proposal) => !(mode.steps.includes("profile") && isProfile(proposal)),
      loadReview,
    );
    reviewProposals = proposals;
    byId("end-approve-all").hidden = !proposals.length || collectingData();
    markUpdated(reviewProposals.length > 0);
  }

  /** The one button of the Review step asks for the first update, then for a new one once the scene was analyzed. */
  function markUpdated(proposed) {
    if (proposed && !draft.updated) {
      draft.updated = true;
      persist();
    }
    byId("end-update").textContent = t(draft.updated ? "end_scene.propose_again" : "end_scene.update");
    byId("end-update").dataset.help = draft.updated ? "tip.again" : "tip.end_update";
  }

  /** The first proposal is made on entering the step: from then on the button proposes again. */
  function labelProfileButton(proposed) {
    const again = draft.profileUpdated || proposed;
    byId("end-propose-profile").textContent = t(again ? "end_scene.propose_again" : "common.propose_profile");
    byId("end-propose-profile").dataset.help = again ? "tip.again" : "tip.end_profile";
  }

  /** Load the profile step; the first time, update how each character is now and propose its relationships. */
  async function enterProfile() {
    await loadProfile();
    if (draft.profileUpdated || !profileCandidates.length) return;
    draft.profileUpdated = true;
    persist();
    showVeil(t("end_scene.proposing_profile"));
    try {
      await analyzeProfiles(false);
    } finally {
      await loadProfile();
    }
  }

  const analyzeProfiles = (again) => analyzeReviewPaths(profileCandidates.map((character) =>
    `${sceneMemories(scene.id, character, "profile/analyze")}${again ? "&again=true" : ""}`));

  async function loadProfile() {
    let proposals;
    ({ proposals, profileCandidates } = await loadProposals("end-profile-list", "end-profile-empty", isProfile, loadProfile));
    byId("end-propose-profile").hidden = !profileCandidates.length;
    labelProfileButton(proposals.length > 0);
    byId("end-profile-ineligible").hidden = !sceneCharacters(scene).length || Boolean(profileCandidates.length);
  }

  /** A list of the scene's story messages, for choosing where a new NPC enters or leaves. */
  function messageSelect(label, chosen, choosable, stays = false) {
    const select = document.createElement("select");
    if (stays) select.append(new Option(t("end_scene.npc_stays"), ""));
    for (const [index, message] of scene.messages.entries()) {
      if (!storyMessage(message) || !choosable(message)) continue;
      const excerpt = message.content.replaceAll("*", "").replace(/\s+/g, " ").trim().slice(0, 80);
      select.append(new Option(`${t("common.message", { number: index + 1 })} · ${excerpt}`, String(index)));
    }
    select.value = chosen === null ? "" : String(chosen);
    const field = document.createElement("label");
    field.append(label, select);
    return { field, select };
  }

  /** A labeled text box, or a one-line field when rows is 0. */
  function draftField(label, value, rows = 0) {
    const control = document.createElement(rows ? "textarea" : "input");
    if (rows) control.rows = rows;
    control.maxLength = 4000;
    control.value = value;
    const field = document.createElement("label");
    field.append(label, control);
    return { field, control };
  }

  /** The draft card in the fields of the World window; where else it is known and its relations show as text. */
  function npcDraftForm(candidate, npc) {
    const form = document.createElement("div");
    form.className = "npc-draft";
    const card = npc.form;
    const homeEntry = card.public.fame.find((entry) => !entry.everywhere && entry.place === card.public.home);
    const otherFame = card.public.fame.filter((entry) => entry !== homeEntry);
    const fields = {
      name: draftField(t("editor.npc_name"), card.name),
      intro: draftField(t("editor.intro"), card.intro, 2),
      appearance: draftField(t("editor.appearance"), card.appearance, 4),
      personality: draftField(t("editor.personality"), card.personality, 5),
      strengths: draftField(t("editor.strengths"), card.strengths, 2),
      weakness: draftField(t("editor.weakness"), card.weakness, 2),
      speech: draftField(t("editor.speech"), card.speech, 2),
      ambition: draftField(t("card.ambition"), card.ambition, 2),
      fears: draftField(t("card.fears"), card.fears, 2),
    };
    // One goal or commitment per line.
    const lists = {
      goals: draftField(t("card.goals"), card.goals.join("\n"), 3),
      commitments: draftField(t("card.commitments"), card.commitments.join("\n"), 3),
    };
    const home = document.createElement("select");
    home.append(new Option(t("editor.elsewhere"), ""),
      ...worldEntries("locations").map((location) => new Option(location.name, location.id)));
    home.value = card.public.home ?? "";
    const homeLabel = document.createElement("label");
    homeLabel.append(t("editor.home"), home);
    const homeText = draftField(t("end_scene.npc_home_text"), homeEntry?.text ?? "", 2);
    const more = [
      ...otherFame.map((entry) => `${entry.everywhere ? t("editor.everywhere") : worldEntry("locations", entry.place).name}: ${entry.text}`),
      ...card.relations.map((row) => {
        const name = row.name || (row.target ? worldEntry(row.target.kind, row.target.id).name : "");
        return `${name}${row.bond ? `, ${row.bond}` : ""}${row.text ? `: ${row.text}` : ""}`;
      }),
    ];
    const moreList = document.createElement("ul");
    moreList.replaceChildren(...more.map((line) => {
      const item = document.createElement("li");
      item.textContent = line;
      return item;
    }));
    const moreNotice = document.createElement("p");
    moreNotice.className = "notice";
    moreNotice.textContent = t("end_scene.npc_more");
    const moreBlock = document.createElement("div");
    moreBlock.hidden = !more.length;
    moreBlock.append(moreNotice, moreList);
    const readForm = () => {
      const values = Object.fromEntries(Object.entries(fields).map(([key, { control }]) => [key, control.value]));
      for (const [key, { control }] of Object.entries(lists)) {
        values[key] = control.value.split("\n").map((line) => line.trim()).filter(Boolean);
      }
      const fame = homeText.control.value.trim() && home.value
        ? [{ place: home.value, everywhere: false, text: homeText.control.value }, ...otherFame] : otherFame;
      return { ...card, ...values, public: { home: home.value || null, fame } };
    };
    const aliasLabel = document.createElement("label");
    const aliases = document.createElement("textarea");
    aliases.rows = 3;
    aliases.value = npc.aliases.join("\n");
    aliasLabel.append(t("end_scene.npc_aliases"), aliases);
    const start = messageSelect(t("end_scene.npc_start"), npc.start, () => true);
    const exit = messageSelect(t("end_scene.npc_exit"), npc.exit, ({ role }) => role === "assistant", true);
    const actions = document.createElement("div");
    actions.className = "memory-actions";
    const confirm = document.createElement("button");
    confirm.type = "button";
    confirm.className = "primary";
    confirm.textContent = t("common.confirm");
    confirm.addEventListener("click", () => createNpc(candidate, {
      form: readForm(),
      aliases: aliases.value.split("\n").map((alias) => alias.trim()).filter(Boolean),
      start: Number(start.select.value),
      exit: exit.select.value === "" ? null : Number(exit.select.value),
    }));
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "secondary";
    cancel.textContent = t("common.cancel");
    cancel.addEventListener("click", () => {
      npcDrafts.delete(candidate.subject);
      void run(t("end_scene.loading_npcs"), loadNpcs);
    });
    actions.append(confirm, cancel);
    form.append(...[...Object.values(fields), ...Object.values(lists)].map(({ field }) => field), homeLabel, homeText.field, moreBlock,
      aliasLabel, start.field, exit.field, actions);
    return form;
  }

  function npcItem(candidate) {
    const item = document.createElement("li");
    item.className = "memory-entry";
    const heading = document.createElement("strong");
    heading.className = "profile-title";
    heading.textContent = candidate.subject;
    const situation = document.createElement("p");
    situation.textContent = candidate.situation;
    item.append(heading, situation);
    const npc = npcDrafts.get(candidate.subject);
    if (npc) {
      item.append(npcDraftForm(candidate, npc));
      return item;
    }
    const actions = document.createElement("div");
    actions.className = "memory-actions";
    const create = document.createElement("button");
    create.type = "button";
    create.className = "primary";
    create.textContent = t("end_scene.create_npc");
    create.addEventListener("click", () => run(t("end_scene.drafting_npc", { name: candidate.subject }), async () => {
      npcDrafts.set(candidate.subject, await api(sceneApi(scene.id, "npcs/draft"), { subject: candidate.subject }));
      await loadNpcs();
    }));
    const setAside = (label, path) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "secondary";
      button.textContent = t(label);
      button.addEventListener("click", () => run(t("common.saving"), async () => {
        await ensureOk(await fetchApp(sceneApi(scene.id, path), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ subject: candidate.subject }),
        }));
        await loadNpcs();
      }));
      return button;
    };
    actions.append(create, setAside("end_scene.keep_extra", "npcs/dismiss"), setAside("common.dismiss", "npcs/discard"));
    item.append(actions);
    return item;
  }

  /** The new NPCs to create, then the memory proposals of those created here; return whether the step has anything to
   * show: candidates that wait, or a world state that misses the last turns and so may miss some. */
  async function loadNpcs() {
    const [candidates, world] = await Promise.all([api(sceneApi(scene.id, "npcs")), api(sceneApi(scene.id, "world"))]);
    byId("end-npcs-outdated").hidden = !world.outdated;
    byId("end-npcs-list").replaceChildren(...candidates.map(npcItem));
    byId("end-npcs-empty").hidden = world.outdated || Boolean(candidates.length) || Boolean(createdNpcs.size);
    if (createdNpcs.size) {
      await loadProposals("end-npcs-memories", null, (proposal) => createdNpcs.has(proposal.group.key), loadNpcs);
    } else {
      byId("end-npcs-memories").replaceChildren();
    }
    return world.outdated || Boolean(candidates.length);
  }

  function createNpc(candidate, fields) {
    void run(t("end_scene.creating_npc", { name: candidate.subject }), async () => {
      const created = await api(sceneApi(scene.id, "npcs"), {
        subject: candidate.subject, ...fields, expected_message_count: scene.messages.length,
      });
      scene = created.session;
      draft.updatedAt = scene.updated_at ?? null;
      npcDrafts.delete(candidate.subject);
      createdNpcs.add(`npc:${created.character}`);
      persist();
      await onCastChanged(scene);
      try {
        await analyzeReviewPaths([sceneMemories(scene.id, created.character, "analyze")]);
      } finally {
        await loadNpcs();
      }
    });
  }

  function visit(step, { restore = false } = {}) {
    if (busy || !canVisit(step)) return;
    error.hidden = true;
    show(step);
    if (step === "review") {
      void run(t("end_scene.loading_proposals"), loadReview);
    } else if (step === "npcs") {
      void run(t("end_scene.loading_npcs"), loadNpcs);
    } else if (step === "profile") {
      void run(t("end_scene.loading_profile"), enterProfile);
    } else if (step === "offscreen") {
      renderOffscreen();
      if (draft.plan === null && !restore) proposeOffscreen();
    } else if (step === "next") {
      showNext();
    }
  }

  function setupTime() {
    const current = campaign();
    byId("end-current-date").textContent = current?.date ? t("end_scene.now", { date: storyDateLabel(current.date) }) : "";
    const hasScene = mode !== modes.campaign;
    const time = draft.time;
    offscreenToggle.closest("label").hidden = !hasScene;
    offscreenToggle.checked = hasScene && (time?.enabled ?? current.offscreen ?? true);
    noteField.value = time?.note ?? "";
    byId("end-time-question").textContent = mode.question;
    // Only a scene that ends may keep the time; after the night, time passing means a later day.
    const next = MOMENTS[MOMENTS.indexOf(current?.date?.moment) + 1];
    const sameDay = dialog.querySelector("input[name=end-time][value=stesso_giorno]");
    sameDay.disabled = !next;
    const noTime = dialog.querySelector("input[name=end-time][value=nessuno]");
    noTime.disabled = noTime.closest("label").hidden = mode !== modes.end;
    const kind = time && !(time.advance.kind === "nessuno" && noTime.disabled)
      ? time.advance.kind : (next ? "stesso_giorno" : "giorni");
    dialog.querySelector(`input[name=end-time][value=${kind}]`).checked = true;
    days.value = time?.days ?? "1";
    updateTimeFields(time?.advance.moment);
  }

  function timeAdvance() {
    const kind = dialog.querySelector("input[name=end-time]:checked").value;
    return { kind, days: kind === "giorni" ? days.valueAsNumber : 1, moment: moment.value };
  }

  function updateTimePreview() {
    const current = campaign()?.date;
    const advance = timeAdvance();
    const laterDay = advance.kind === "giorni";
    const preview = byId("end-next-date");
    preview.hidden = !current || advance.kind === "nessuno" || (laterDay && !days.validity.valid);
    if (preview.hidden) return;
    const dayIndex = storyDayIndex(current) + (laterDay ? advance.days : 0);
    preview.textContent = t("end_scene.new_date", { date: storyDateLabel(storyDateAt(dayIndex, advance.moment)) });
  }

  function updateTimeFields(chosenMoment) {
    const { kind } = timeAdvance();
    const sameDay = kind === "stesso_giorno";
    const passes = kind !== "nessuno";
    const hasScene = mode !== modes.campaign;
    const currentMoment = MOMENTS.indexOf(campaign()?.date?.moment);
    byId("end-days-field").hidden = kind !== "giorni";
    byId("end-moment-field").hidden = !passes;
    offscreenToggle.closest("label").hidden = !hasScene || !passes;
    byId("end-note-label").hidden = noteField.hidden = !hasScene || !passes;
    for (const option of moment.options) option.disabled = sameDay && MOMENTS.indexOf(option.value) <= currentMoment;
    moment.value = chosenMoment ?? (sameDay ? MOMENTS[currentMoment + 1] : "mattina");
    recordTime();
  }

  function recordTime() {
    const advance = timeAdvance();
    const current = { advance, days: days.value, note: noteField.value, enabled: offscreenToggle.checked,
      valid: advance.kind !== "giorni" || days.validity.valid };
    const previous = draft.time;
    if (previous && (previous.enabled !== current.enabled || previous.note !== current.note
      || JSON.stringify(previous.advance) !== JSON.stringify(current.advance))) {
      draft.plan = null;
      draft.settled = [];
      draft.dismissed = [];
      draft.reviewed = false;
    }
    draft.time = current;
    byId("end-close-scene").textContent = t(mode === modes.end || meanwhile(current) ? "common.next" : "end_scene.pass_time_action");
    updateTimePreview();
    updateSteps();
    persist();
  }

  function showPick(prefix, entry) {
    byId(`${prefix}-name`).textContent = entry.name;
    const thumb = byId(`${prefix}-thumb`);
    if (!thumb) return;
    thumb.hidden = !entry.thumbnail;
    if (entry.thumbnail) thumb.src = entry.thumbnail;
  }

  function setNextLocation(place) {
    draft.next.location = place;
    byId("end-location-name").hidden = !place;
    showPick("end-location", place ?? { name: "" });
    byId("end-open-next").disabled = !place;
    persist();
  }

  /** Whom the player plays in the next scene, a character or nobody; the campaign keeps it from then on. */
  function setNextPlayed(character) {
    draft.next.played = character?.id ?? null;
    showPick("end-player", character ?? { name: "" });
    byId("end-player-value").hidden = !character;
    byId("end-player-action").textContent = t(character ? "scenes.change_player" : "common.choose_your_character");
    byId("end-play-nobody").hidden = !character;
    byId("end-next-player-row").hidden = !character || character.id === NARRATOR_SEAT;
    // The character played is never among those to meet.
    if (character) nextCast.remove(character.id);
    persist();
    showProvisionalNotice();
  }

  function saveNextCast() {
    if (!draft?.next) return;
    draft.next.cast = nextCast.ids();
    persist();
    showProvisionalNotice();
  }

  /** With Save and continue, who goes on into the next scene plays its first turns with provisional memories. */
  function showProvisionalNotice() {
    const notice = byId("end-next-provisional");
    const closing = new Set(sceneCharacters(scene));
    const going = [...new Set([...(draft.next?.cast ?? []), draft.next?.played])].filter((id) => closing.has(id));
    notice.textContent = draft.deferred && going.length
      ? t("end_scene.provisional_notice", { names: going.map((id) => npcLabel(scene, id)).join(", ") }) : "";
    notice.hidden = !notice.textContent;
  }

  function showNext() {
    const request = ++nextStepRequest;
    draft.next ??= {
      location: null, played: scene.played, cast: sceneCharacters(scene).filter((id) => id !== scene.played),
    };
    setNextLocation(draft.next.location);
    nextCast.set(draft.next.cast.map((character) => worldEntry("characters", character)));
    const played = draft.next.played;
    setNextPlayed(played === NARRATOR_SEAT ? narratorEntry() : played ? worldEntry("characters", played) : null);
    // The library's entries have no thumbnails: the campaign's characters bring them.
    void api(campaignLibraryPath(scene.campaign, "characters")).then((characters) => {
      if (request !== nextStepRequest || !dialog.open || draft.step !== "next") return;
      const found = new Map(characters.map((character) => [character.id, character]));
      nextCast.set(nextCast.ids().map((id) => found.get(id) ?? worldEntry("characters", id)));
      if (found.has(draft.next.played)) setNextPlayed(found.get(draft.next.played));
    }).catch(() => {});
    if (scene.location && !draft.next.location) {
      void api(campaignLibraryPath(scene.campaign, "locations", scene.location)).then((place) => {
        if (request === nextStepRequest && dialog.open && draft.step === "next" && !draft.next.location && place.selectable) {
          setNextLocation(place);
        }
      }).catch(() => {});
    }
  }

  function offscreenItem(action) {
    const { who, text: actionText, known_by: knownBy, situation: actionSituation, ignored } = action;
    const item = document.createElement("li");
    item.className = "memory-entry offscreen-action";
    const heading = document.createElement("label");
    heading.className = "profile-title offscreen-heading";
    const ignore = document.createElement("input");
    ignore.type = "checkbox";
    ignore.className = "offscreen-ignore";
    ignore.checked = Boolean(ignored);
    item.classList.toggle("ignored", ignore.checked);
    ignore.addEventListener("change", () => {
      item.classList.toggle("ignored", ignore.checked);
      changeOffscreen(action, "ignored", ignore.checked);
    });
    heading.append(who, " · ", ignore, ` ${t("end_scene.ignore")}`);
    const text = document.createElement("textarea");
    text.className = "offscreen-text";
    text.rows = 2;
    text.maxLength = 500;
    text.value = actionText;
    text.addEventListener("input", () => {
      fitText(text);
      changeOffscreen(action, "text", text.value);
      // The proposed memories tell the action as it was: a rewritten action is remembered as written.
      if (action.memory) changeOffscreen(action, "memory", "");
      if ((action.participants ?? []).some(({ memory }) => memory)) {
        changeOffscreen(action, "participants", action.participants.map((person) => ({ ...person, memory: "" })));
      }
    });
    text.setAttribute("aria-label", t("end_scene.what_they_do", { name: who }));
    const known = document.createElement("select");
    known.className = "offscreen-known";
    known.setAttribute("aria-label", t("end_scene.who_knows"));
    known.replaceChildren(...Object.entries(KNOWN_BY).map(([value, label]) => new Option(label, value)));
    known.value = knownBy;
    known.addEventListener("change", () => changeOffscreen(action, "known_by", known.value));
    const situationLabel = document.createElement("label");
    situationLabel.className = "memory-evidence";
    situationLabel.textContent = t("end_scene.situation");
    const situation = document.createElement("textarea");
    situation.className = "offscreen-situation";
    situation.rows = 2;
    situation.maxLength = 800;
    situation.value = actionSituation;
    situation.addEventListener("input", () => {
      fitText(situation);
      changeOffscreen(action, "situation", situation.value);
    });
    situationLabel.append(situation);
    item.append(heading, ...actionNotes(action), text, known, situationLabel);
    return item;
  }

  /** What the action follows, with what became of it, and who took part. */
  function actionNotes({ follows = [], participants = [] }) {
    const notes = [];
    if (follows.length) {
      notes.push(t("end_scene.follows", { items: follows.map(followText).join("; ") }));
    }
    if (participants.length) {
      notes.push(t("end_scene.with", { names: participants.map(({ who }) => who).join(", ") }));
    }
    return notes.map((note) => {
      const line = document.createElement("p");
      line.className = "memory-evidence offscreen-follows";
      line.textContent = note;
      return line;
    });
  }

  function followText({ text, outcome }) {
    const question = text || t("end_scene.the_scene");
    return outcome === "advanced" ? question : `${question} (${t(`card_history.${outcome}`)})`;
  }

  /** A goal, commitment or request the time settled without an action, kept unless ignored. */
  function settledItem(follow) {
    const item = document.createElement("li");
    item.className = "memory-entry offscreen-action offscreen-settled";
    const heading = document.createElement("label");
    heading.className = "profile-title offscreen-heading";
    const ignore = document.createElement("input");
    ignore.type = "checkbox";
    ignore.checked = Boolean(follow.ignored);
    item.classList.toggle("ignored", ignore.checked);
    ignore.addEventListener("change", () => {
      item.classList.toggle("ignored", ignore.checked);
      changeOffscreen(follow, "ignored", ignore.checked);
    });
    heading.append(follow.who || t("end_scene.settled"), " · ", ignore, ` ${t("end_scene.ignore")}`);
    const line = document.createElement("p");
    line.className = "offscreen-follows";
    line.textContent = t("end_scene.settled_item", { item: followText(follow) });
    item.append(heading, line);
    return item;
  }

  function changeOffscreen(action, field, value) {
    action[field] = value;
    draft.reviewed = false;
    updateSteps();
    persist();
  }

  /** Grow a text box to show its whole text, so a long action reads without scrolling. */
  function fitText(area) {
    area.style.height = "auto";
    area.style.height = `${area.scrollHeight + 2}px`;
  }

  function renderOffscreen() {
    const actions = draft.plan ?? [];
    const settled = draft.settled ?? [];
    offscreenList.replaceChildren(...actions.map(offscreenItem), ...settled.map(settledItem));
    for (const area of offscreenList.querySelectorAll("textarea")) fitText(area);
    const nothing = !actions.length && !settled.length;
    byId("end-offscreen-empty").hidden = draft.plan === null || !nothing;
    byId("end-offscreen-confirm").hidden = nothing;
    byId("end-offscreen-ignore").textContent = t(draft.plan !== null && nothing ? "common.next" : "end_scene.dismiss_all");
  }

  function proposeOffscreen() {
    void run(t("end_scene.imagining"), async () => {
      // The actions dismissed so far did not happen: the new proposal leaves them out, and so do the others.
      const dismissed = (draft.plan ?? []).filter(({ ignored }) => ignored).map(({ text }) => text.trim());
      draft.dismissed = [...new Set([...(draft.dismissed ?? []), ...dismissed])].filter(Boolean).slice(-20);
      const plan = await api(sceneApi(scene.id, "offscreen"), {
        since: draft.since, note: draft.time.note.trim(), advance: draft.time.advance, dismissed: draft.dismissed,
      });
      draft.plan = plan.actions;
      draft.settled = plan.settled ?? [];
      draft.reviewed = false;
      renderOffscreen();
      updateSteps();
      persist();
    });
  }

  function acceptedActions() {
    return meanwhile() && draft.reviewed ? (draft.plan ?? []).filter(({ ignored }) => !ignored)
      .map(({ ignored, ...action }) => ({ ...action, text: action.text.trim(), situation: action.situation.trim() })) : [];
  }

  function acceptedSettled() {
    return meanwhile() && draft.reviewed ? (draft.settled ?? []).filter(({ ignored }) => !ignored)
      .map(({ ignored, ...follow }) => follow) : [];
  }

  function finish(nextScene = null) {
    const opening = Boolean(nextScene);
    void run(t(opening ? "scenes.preparing_opening" : "end_scene.time_passes"), async () => {
      const advance = { ...draft.time.advance, since: draft.since };
      if (mode === modes.campaign) {
        onCampaign(await api(`/api/campaigns/${encodeURIComponent(scene.campaign)}/time`, advance));
      } else {
        const request = { ...advance, expected_updated_at: draft.updatedAt, actions: acceptedActions(), settled: acceptedSettled(),
          note: draft.time.advance.kind === "nessuno" ? "" : draft.time.note.trim() };
        if (opening) request.next_scene = nextScene;
        if (mode === modes.end && draft.deferred) request.defer_analysis = true;
        const result = await api(sceneApi(scene.id, mode === modes.end ? "end" : "time"), request);
        scene = result.session;
        onTimePassed(result.session, result.campaign);
        if (result.next_session) onOpened(result.next_session);
      }
      clearDraft();
      dialog.close();
    }, { preparingScene: opening });
  }

  function reviewOffscreen(ignoreAll) {
    if (!ignoreAll && draft.plan.some(({ ignored, text }) => !ignored && text.trim().length < 8)) {
      showError(t("end_scene.action_too_short"));
      return;
    }
    if (ignoreAll) {
      draft.plan = (draft.plan ?? []).map((action) => ({ ...action, ignored: true }));
      draft.settled = (draft.settled ?? []).map((follow) => ({ ...follow, ignored: true }));
      renderOffscreen();
    }
    draft.reviewed = true;
    updateSteps();
    persist();
    if (mode === modes.end) visit("next");
    else finish();
  }

  /** Update the memories and the world from the scene; again first drops the pending proposals, to propose them anew. */
  const update = (again) => run(t("end_scene.processing_memories"), async () => {
    draft.deferred = false;
    draft.updated = true;
    persist();
    if (again) await api(`/api/sessions/${encodeURIComponent(scene.id)}/analyses/reset`, {});
    await updateScene(scene);
    // At the end of a scene the server also reorganizes large memory archives.
    if (mode.steps.includes("next")) {
      for (const character of sceneCharacters(scene)) {
        await api(sceneMemories(scene.id, character, "reorganize/analyze"), { automatic: true });
      }
    }
    await loadReview();
  });
  byId("end-update").addEventListener("click", () => update(Boolean(draft.updated)));
  // The analyses of the scene wait in the queue: straight to the time, past the new NPCs and the profile.
  byId("end-save-continue").addEventListener("click", () => {
    draft.deferred = true;
    persist();
    visit("time");
  });
  byId("end-approve-all").addEventListener("click", () => run(t("common.approving"), async () => {
    try {
      for (const proposal of reviewProposals) await decideProposal(proposal, "approved");
    } finally {
      await loadReview();
    }
  }));
  // Without characters to create, the step of the new NPCs is skipped.
  byId("end-to-profile").addEventListener("click", () => {
    if (mode !== modes.end) {
      visit("time");
      return;
    }
    void run(t("end_scene.loading_npcs"), async () => {
      const waiting = await loadNpcs();
      show(waiting || createdNpcs.size ? "npcs" : "profile");
      if (!waiting && !createdNpcs.size) await enterProfile();
    });
  });
  byId("end-npcs-review").addEventListener("click", () => visit("review"));
  byId("end-npcs-next").addEventListener("click", () => visit("profile"));
  const proposeProfile = (again) => run(t("end_scene.proposing_profile"), async () => {
    try {
      await analyzeProfiles(again);
    } finally {
      await loadProfile();
    }
  });
  byId("end-propose-profile").addEventListener("click", () => proposeProfile(Boolean(draft.profileUpdated)));
  // New names in the relations just approved are linked to their person; the proposals wait in the pending proposals box.
  byId("end-to-time").addEventListener("click", () => run(t("end_scene.linking_names"), async () => {
    await api(`${aliasesPath(scene.campaign)}/link`, { all: false });
    show("time");
  }));
  for (const item of stepList.children) item.querySelector("button").addEventListener("click", () => visit(item.dataset.step));
  for (const radio of dialog.querySelectorAll("input[name=end-time]")) radio.addEventListener("change", () => updateTimeFields());
  days.addEventListener("input", recordTime);
  moment.addEventListener("change", recordTime);
  noteField.addEventListener("input", recordTime);
  offscreenToggle.addEventListener("change", () => {
    const enabled = offscreenToggle.checked;
    void run(t("common.saving"), async () => {
      try {
        onCampaign(await api(`/api/campaigns/${encodeURIComponent(scene.campaign)}/offscreen`, { enabled }, "PUT"));
      } catch (failure) {
        offscreenToggle.checked = draft.time.enabled;
        throw failure;
      }
      recordTime();
    });
  });
  byId("end-close-scene").addEventListener("click", () => {
    if (draft.time.advance.kind === "giorni" && !days.reportValidity()) return;
    if (meanwhile()) visit("offscreen");
    else if (mode === modes.end) visit("next");
    else finish();
  });
  byId("end-offscreen-retry").addEventListener("click", proposeOffscreen);
  byId("end-offscreen-ignore").addEventListener("click", () => reviewOffscreen(true));
  byId("end-offscreen-confirm").addEventListener("click", () => reviewOffscreen(false));
  byId("end-open-next").addEventListener("click", () => {
    const { location, played, cast } = draft.next;
    finish({
      campaign: scene.campaign,
      played,
      ...locationSelection(location),
      characters: cast,
      time_note: acceptedActions().length ? "" : draft.time.note.trim(),
      played_present: byId("end-next-player").checked,
    });
  });
  byId("end-choose-player").addEventListener("click", () => choose("played", campaign(), setNextPlayed));
  byId("end-play-nobody").addEventListener("click", () => setNextPlayed(null));
  byId("end-choose-location").addEventListener("click", () => choose("locations", campaign(), setNextLocation));
  byId("end-not-now").addEventListener("click", () => finish());
  dialog.addEventListener("cancel", (event) => {
    if (close.disabled) event.preventDefault();
  });
  dialog.addEventListener("close", () => onDone(scene));

  return (current, kind = "end") => {
    nextStepRequest += 1;
    scene = current;
    mode = modes[kind];
    reviewProposals = [];
    npcDrafts = new Map();
    createdNpcs = new Set();
    draftKey = `gdr.scene-time.${kind}.${scene.id ?? scene.campaign}`;
    const since = campaign().date;
    const updatedAt = scene.updated_at ?? null;
    const saved = savedDraft();
    draft = saved?.updatedAt === updatedAt && saved?.since && JSON.stringify(saved.since) === JSON.stringify(since)
      ? saved : { step: mode.steps[0], since, updatedAt, time: null, plan: null, reviewed: false, next: null };
    byId("end-scene-title").textContent = mode.title;
    markUpdated(false);
    labelProfileButton(false);
    for (const id of ["end-save-continue", "end-save-continue-hint"]) byId(id).hidden = mode !== modes.end;
    error.hidden = true;
    showVeil("");
    setupTime();
    // Drafts saved before Update and Review were one step may still name the old Update step.
    if (draft.step === "update") draft.step = "review";
    const step = canVisit(draft.step) ? draft.step : "time";
    show(step);
    dialog.showModal();
    visit(step, { restore: true });
  };
}
