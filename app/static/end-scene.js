"use strict";

/**
 * The end of scene and the passing of time in the middle of a scene: update memories and world,
 * review every proposal, propose the profile, let story time pass, review what the NPCs did off screen
 * and, at the end of a scene, open the next one.
 */
function setupEndScene({ library, choose, onCampaign, onTimePassed, onOpened, onDone }) {
  const dialog = byId("end-scene-dialog");
  const status = byId("end-status");
  const veil = byId("end-busy");
  const error = byId("end-error");
  const close = dialog.querySelector(".modal-header button");
  const content = dialog.querySelector(".modal-content");
  const days = byId("end-days");
  const moment = byId("end-moment");
  const modes = {
    end: { title: t("scene.end_scene"), steps: ["update", "review", "profile", "time", "offscreen", "next"],
      question: t("end_scene.question_end"), action: t("end_scene.close_scene") },
    skip: { title: t("scene.pass_time"), steps: ["update", "review", "time", "offscreen"],
      question: t("end_scene.question_skip"), action: t("end_scene.pass_time_action") },
  };
  let scene = null;
  let mode = modes.end;
  let busy = false;
  let offscreenRequest = null;
  // The note reaches the next scene through the off-screen actions once they are applied.
  let noteInActions = false;
  let nextPlayer = null;
  let nextLocation = null;
  let defaultLocationRequest = 0;
  let profileCandidates = [];
  const nextCast = setupCastPicker(byId("end-scene-cast"), choose, campaign);

  function show(step) {
    for (const section of dialog.querySelectorAll("section[data-step]")) section.hidden = section.dataset.step !== step;
    for (const item of byId("end-steps").children) {
      item.hidden = !mode.steps.includes(item.dataset.step);
      item.toggleAttribute("aria-current", item.dataset.step === step);
      item.classList.toggle("done", mode.steps.indexOf(item.dataset.step) < mode.steps.indexOf(step));
    }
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

  /** A character of the scene's world with the given id. */
  function worldEntry(kind, id) {
    const entries = library().worlds.find(({ id: world }) => world === scene.world)?.[kind] ?? [];
    return entries.find((entry) => entry.id === id) ?? { id, name: id };
  }

  /** Fill a step's list with the pending proposals that match, grouped by owner, and return them. */
  async function loadProposals(list, empty, matches) {
    const review = await pendingProposals(scene);
    const proposals = review.proposals.filter(matches);
    const reload = () => loadProposals(list, empty, matches);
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
    byId(empty).hidden = Boolean(proposals.length);
    return { proposals, profileCandidates: review.profileCandidates };
  }

  const isProfile = (proposal) => proposal.kind === "profile";

  /** Every pending proposal, except the profile ones when the window has a Profile step of their own. */
  async function loadReview() {
    const { proposals } = await loadProposals(
      "end-review-list", "end-review-empty", (proposal) => !(mode.steps.includes("profile") && isProfile(proposal)),
    );
    byId("end-approve-all").hidden = !proposals.length || collectingData();
    return proposals;
  }

  async function loadProfile() {
    ({ profileCandidates } = await loadProposals("end-profile-list", "end-profile-empty", isProfile));
    byId("end-propose-profile").hidden = !profileCandidates.length;
    byId("end-profile-ineligible").hidden = !sceneCharacters(scene).length || Boolean(profileCandidates.length);
  }

  function afterReview() {
    if (mode.steps.includes("profile")) {
      void run(t("end_scene.loading_profile"), async () => {
        await loadProfile();
        show("profile");
      });
    } else {
      showTime();
    }
  }

  function showTime() {
    const current = campaign();
    byId("end-current-date").textContent = current?.date ? t("end_scene.now", { date: storyDateLabel(current.date) }) : "";
    byId("end-offscreen").checked = current?.offscreen ?? true;
    byId("end-time-question").textContent = mode.question;
    byId("end-close-scene").textContent = mode.action;
    // Some time always passes; after the night only a later day is left.
    const next = MOMENTS[MOMENTS.indexOf(current?.date?.moment) + 1];
    const sameDay = dialog.querySelector("input[name=end-time][value=stesso_giorno]");
    sameDay.disabled = !next;
    dialog.querySelector(`input[name=end-time][value=${next ? "stesso_giorno" : "giorni"}]`).checked = true;
    updateTimeFields();
    show("time");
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
    preview.hidden = !current || (laterDay && !days.validity.valid);
    if (preview.hidden) return;
    const dayIndex = storyDayIndex(current) + (laterDay ? advance.days : 0);
    preview.textContent = t("end_scene.new_date", { date: storyDateLabel(storyDateAt(dayIndex, advance.moment)) });
  }

  function updateTimeFields() {
    const sameDay = timeAdvance().kind === "stesso_giorno";
    const currentMoment = MOMENTS.indexOf(campaign()?.date?.moment);
    byId("end-days-field").hidden = sameDay;
    for (const option of moment.options) option.disabled = sameDay && MOMENTS.indexOf(option.value) <= currentMoment;
    moment.value = sameDay ? MOMENTS[currentMoment + 1] : "mattina";
    updateTimePreview();
  }

  function afterTime() {
    if (mode.steps.includes("next")) showNext();
    else dialog.close();
  }

  function showPick(prefix, entry) {
    byId(`${prefix}-name`).textContent = entry.name;
    const thumb = byId(`${prefix}-thumb`);
    if (!thumb) return;
    thumb.hidden = !entry.thumbnail;
    if (entry.thumbnail) thumb.src = entry.thumbnail;
  }

  function setNextLocation(place) {
    nextLocation = place;
    byId("end-location-name").hidden = !place;
    showPick("end-location", place ?? { name: "" });
    byId("end-open-next").disabled = !place;
  }

  function setNextPlayer(hero) {
    nextPlayer = hero.id;
    showPick("end-player", hero);
  }

  function showNext() {
    const request = ++defaultLocationRequest;
    setNextLocation(null);
    nextCast.set(sceneCharacters(scene).map((character) => worldEntry("characters", character)));
    setNextPlayer(worldEntry("players", scene.player));
    show("next");
    if (scene.location) {
      void api(campaignLibraryPath(scene.campaign, "locations", scene.location)).then((place) => {
        if (request === defaultLocationRequest && dialog.open && !nextLocation && place.selectable) {
          setNextLocation(place);
        }
      }).catch(() => {});
    }
  }

  function offscreenItem({ chi, testo, noto_a, situazione }) {
    const item = document.createElement("li");
    item.className = "memory-entry offscreen-action";
    const heading = document.createElement("label");
    heading.className = "profile-title offscreen-heading";
    const ignore = document.createElement("input");
    ignore.type = "checkbox";
    ignore.className = "offscreen-ignore";
    ignore.addEventListener("change", () => item.classList.toggle("ignored", ignore.checked));
    heading.append(chi, " · ", ignore, ` ${t("end_scene.ignore")}`);
    const text = document.createElement("textarea");
    text.className = "offscreen-text";
    text.rows = 2;
    text.maxLength = 500;
    text.value = testo;
    text.setAttribute("aria-label", t("end_scene.what_they_do", { name: chi }));
    const known = document.createElement("select");
    known.className = "offscreen-known";
    known.setAttribute("aria-label", t("end_scene.who_knows"));
    known.replaceChildren(...Object.entries(KNOWN_BY).map(([value, label]) => new Option(label, value)));
    known.value = noto_a;
    const situationLabel = document.createElement("label");
    situationLabel.className = "memory-evidence";
    situationLabel.textContent = t("end_scene.situation");
    const situation = document.createElement("textarea");
    situation.className = "offscreen-situation";
    situation.rows = 2;
    situation.maxLength = 800;
    situation.value = situazione;
    situationLabel.append(situation);
    item.dataset.who = chi;
    item.append(heading, text, known, situationLabel);
    return item;
  }

  function proposeOffscreen() {
    void run(t("end_scene.imagining"), async () => {
      const plan = await api(`/api/sessions/${encodeURIComponent(scene.id)}/offscreen`, offscreenRequest);
      byId("end-offscreen-list").replaceChildren(...plan.azioni.map(offscreenItem));
      byId("end-offscreen-empty").hidden = Boolean(plan.azioni.length);
      byId("end-offscreen-confirm").hidden = !plan.azioni.length;
      byId("end-offscreen-ignore").textContent = t(plan.azioni.length ? "end_scene.dismiss_all" : "common.next");
    });
  }

  function showOffscreen(since, note) {
    offscreenRequest = { since, note };
    byId("end-offscreen-list").replaceChildren();
    byId("end-offscreen-empty").hidden = true;
    byId("end-offscreen-confirm").hidden = true;
    show("offscreen");
    proposeOffscreen();
  }

  byId("end-update").addEventListener("click", () => run(t("end_scene.processing_memories"), async () => {
    await updateScene(scene);
    // At the end of a scene the server also reorganizes large memory archives.
    if (mode.steps.includes("next")) {
      for (const character of sceneCharacters(scene)) {
        await api(sceneMemories(scene.id, character, "reorganize/analyze"), { automatic: true });
      }
    }
    await loadReview();
    show("review");
  }));
  byId("end-skip-update").addEventListener("click", () => run(t("end_scene.loading_proposals"), async () => {
    await loadReview();
    show("review");
  }));
  byId("end-approve-all").addEventListener("click", () => run(t("common.approving"), async () => {
    try {
      for (const proposal of await loadReview()) await decideProposal(proposal, "approved");
    } finally {
      await loadReview();
    }
  }));
  byId("end-to-profile").addEventListener("click", afterReview);
  byId("end-propose-profile").addEventListener("click", () => run(t("end_scene.proposing_profile"), async () => {
    try {
      await analyzeReviewPaths(profileCandidates.map((character) => sceneMemories(scene.id, character, "profile/analyze")));
    } finally {
      await loadProfile();
    }
  }));
  // New names in the relations just approved are linked to their person; the proposals wait in the pending proposals box.
  byId("end-to-time").addEventListener("click", () => run(t("end_scene.linking_names"), async () => {
    try {
      await api(`${aliasesPath(scene.campaign)}/link`, { all: false });
    } finally {
      showTime();
    }
  }));
  for (const radio of dialog.querySelectorAll("input[name=end-time]")) radio.addEventListener("change", updateTimeFields);
  days.addEventListener("input", updateTimePreview);
  moment.addEventListener("change", updateTimePreview);
  byId("end-offscreen").addEventListener("change", (event) => {
    const enabled = event.currentTarget.checked;
    void run(t("common.saving"), async () => {
      onCampaign(await api(`/api/campaigns/${encodeURIComponent(scene.campaign)}/offscreen`, { enabled }, "PUT"));
    });
  });
  byId("end-close-scene").addEventListener("click", () => {
    const advance = timeAdvance();
    if (advance.kind === "giorni" && !days.reportValidity()) return;
    void run(t("end_scene.time_passes"), async () => {
      const since = campaign()?.date;
      const note = byId("end-note").value.trim();
      const ended = mode.steps.includes("next")
        ? await api(`/api/sessions/${encodeURIComponent(scene.id)}/end`, advance)
        : await api(`/api/sessions/${encodeURIComponent(scene.id)}/time`, { ...advance, note });
      scene = ended.session;
      onTimePassed(ended.session, ended.campaign);
      if (ended.campaign.offscreen && since) {
        // The proposal needs the dialog idle: it runs once this action is over.
        setTimeout(() => showOffscreen(since, note));
      } else {
        afterTime();
      }
    });
  });
  byId("end-offscreen-retry").addEventListener("click", proposeOffscreen);
  byId("end-offscreen-ignore").addEventListener("click", afterTime);
  byId("end-offscreen-confirm").addEventListener("click", () => {
    const actions = [...byId("end-offscreen-list").children].filter((item) => !item.classList.contains("ignored"));
    const azioni = actions.map((item) => ({
      chi: item.dataset.who,
      testo: item.querySelector(".offscreen-text").value.trim(),
      noto_a: item.querySelector(".offscreen-known").value,
      situazione: item.querySelector(".offscreen-situation").value.trim(),
    }));
    if (azioni.some(({ testo }) => testo.length < 8)) {
      showError(t("end_scene.action_too_short"));
      return;
    }
    void run(t("end_scene.applying_offscreen"), async () => {
      if (azioni.length) {
        await api(`/api/sessions/${encodeURIComponent(scene.id)}/offscreen/apply`, { azioni });
        noteInActions = true;
      }
      afterTime();
    });
  });
  byId("end-open-next").addEventListener("click", () => run(t("scenes.preparing_opening"), async () => {
    const next = await api("/api/sessions", {
      campaign: scene.campaign,
      player: nextPlayer,
      ...locationSelection(nextLocation),
      characters: nextCast.ids(),
      time_note: noteInActions ? "" : byId("end-note").value.trim(),
    });
    dialog.close();
    onOpened(next);
  }, { preparingScene: true }));
  byId("end-choose-player").addEventListener("click", () => choose("players", campaign(), setNextPlayer));
  byId("end-choose-location").addEventListener("click", () => choose("locations", campaign(), setNextLocation));
  byId("end-not-now").addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", (event) => {
    if (close.disabled) event.preventDefault();
  });
  dialog.addEventListener("close", () => onDone(scene));

  return (current, kind = "end") => {
    defaultLocationRequest += 1;
    scene = current;
    mode = modes[kind];
    byId("end-scene-title").textContent = mode.title;
    error.hidden = true;
    showVeil("");
    byId("end-note").value = "";
    noteInActions = false;
    show("update");
    dialog.showModal();
  };
}
