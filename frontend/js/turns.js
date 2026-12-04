"use strict";

/**
 * Scenes in turns: who plays now, the characters' thumbnails beside their turns, and the turn panel that takes the
 * place of the input box on the turn of the narrator or of a character the player does not play.
 */
const NARRATOR_SEAT = "@narrator";

/** Who plays now: the narrator or a character's id; null in a closed scene. */
function currentSeat(scene) {
  if (!scene?.turn_order || scene.closed) return null;
  return scene.turn_order[scene.turn_index];
}

/** Whether the player writes this seat's turn in the input box: the seat of whom they play. */
function userWrites(scene, seat) {
  return seat !== null && seat === scene.played;
}

/** The narrator's picture, beside its turns and in the side column. */
const NARRATOR_IMAGE = "/static/assets/narrator.jpg";

/** The narrator as a choice of whom to play, beside the characters. */
function narratorEntry() {
  return { id: NARRATOR_SEAT, name: t("stage.narrator"), thumbnail: NARRATOR_IMAGE };
}

/**
 * label(scene, id) gives the name of a character of the scene, and avatar(thumbnail, name) a round portrait;
 * onImage runs when a portrait arrives, to draw it again.
 */
function setupTurns({ label, avatar, onPlay, onMove, onImage }) {
  const panel = byId("turn-panel");
  // The gallery of each character by campaign and id, or null without one; a pending request holds a promise.
  const galleries = new Map();

  function gallery(scene, id) {
    const key = `${scene.campaign}/${id}`;
    if (!galleries.has(key)) {
      galleries.set(key, api(castGalleryPath(scene.world, scene.campaign, "characters", id)).catch(() => null).then((loaded) => {
        galleries.set(key, loaded);
        if (loaded?.primary) onImage();
      }));
    }
    const value = galleries.get(key);
    return value instanceof Promise ? null : value;
  }

  /** Forget the gallery of a character, after its images changed. */
  function forget(scene, id) {
    galleries.delete(`${scene.campaign}/${id}`);
  }

  function thumbnail(scene, id) {
    const primary = gallery(scene, id)?.primary;
    return primary ? `${castGalleryPath(scene.world, scene.campaign, "characters", id)}/${encodeURIComponent(primary)}/thumbnail` : null;
  }

  function portrait(scene, id) {
    const loaded = gallery(scene, id);
    return loaded?.images.find(({ name }) => name === loaded.primary)?.url ?? null;
  }

  /** The speaker line of a character's turn: its thumbnail and name. */
  function authorAvatar(scene, character) {
    return avatar(thumbnail(scene, character), label(scene, character));
  }

  /** The picture and name of the narrator or of the character played on their turn, where a character's panel
   * would be. */
  function renderPortrait(scene, seat) {
    const figure = byId("turn-portrait");
    // On the turn of another character the side column shows the character's whole panel instead.
    figure.hidden = seat !== NARRATOR_SEAT && !userWrites(scene, seat);
    if (figure.hidden) return;
    const [image, name] = seat === NARRATOR_SEAT ? [NARRATOR_IMAGE, t("stage.narrator")]
      : [portrait(scene, seat), label(scene, seat)];
    const element = byId("turn-portrait-image");
    if (image && element.getAttribute("src") !== image) element.src = image;
    element.hidden = !image;
    element.alt = image ? t("portraits.image_of", { name }) : "";
    byId("turn-portrait-name").textContent = t("turns.whose_turn", { name });
  }

  /** Show the panel on the turn of the narrator or of a character the player does not play; return whether it
   * takes the place of the input box. */
  function render(scene) {
    const seat = currentSeat(scene);
    renderPortrait(scene, seat);
    const shown = seat !== null && !userWrites(scene, seat);
    panel.hidden = !shown;
    if (!shown) return false;
    const who = byId("turn-panel-who");
    if (seat === NARRATOR_SEAT) {
      who.replaceChildren(avatar(NARRATOR_IMAGE, t("stage.narrator")), t("turns.whose_turn", { name: t("stage.narrator") }));
    } else {
      const name = label(scene, seat);
      who.replaceChildren(authorAvatar(scene, seat), t("turns.whose_turn", { name }));
    }
    // Whoever plays the narrator takes the turn without a reply of the narrator's model.
    const narratorPlayed = scene.played === NARRATOR_SEAT;
    byId("turn-narrator").hidden = seat === NARRATOR_SEAT || narratorPlayed;
    // Only the narrator is left once every character has left the scene.
    byId("turn-everyone-left").hidden = scene.turn_order.some((other) => other !== NARRATOR_SEAT);
    // A direction written for one seat does not carry over to the next.
    if (seat !== directionSeat) closeDirection();
    directionSeat = seat;
    directionField.placeholder = t(seat === NARRATOR_SEAT ? "turns.direction_placeholder" : "turns.direction_placeholder_character");
    // The character played, out of the scene, takes the turn to enter it.
    byId("turn-take").hidden = !scene.played;
    const outside = scene.played && !narratorPlayed
      && (!scene.characters.includes(scene.played) || hasLeft(scene, scene.played));
    byId("turn-take").textContent = t(outside ? "turns.enter_scene" : "turns.take_turn");
    return true;
  }

  function setDisabled(disabled) {
    for (const id of ["turn-start", "turn-skip", "turn-narrator", "turn-take", "turn-direction", "turn-end-scene"]) {
      byId(id).disabled = disabled;
    }
  }

  let directionSeat = null;
  const directionForm = byId("turn-direction-form");
  const directionField = byId("turn-direction-text");
  function closeDirection() {
    directionForm.hidden = true;
    directionField.value = "";
  }

  byId("turn-direction").addEventListener("click", () => {
    directionForm.hidden = false;
    directionField.focus();
    directionForm.scrollIntoView({ block: "nearest" });
  });
  byId("turn-direction-cancel").addEventListener("click", closeDirection);
  // Enter sends the direction, as it sends the player's message; Shift+Enter starts a new line.
  directionField.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey || event.altKey || event.isComposing) return;
    event.preventDefault();
    if (!event.repeat && !byId("turn-direction").disabled) directionForm.requestSubmit();
  });
  directionForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const direction = directionField.value.trim();
    if (!direction) return;
    closeDirection();
    onPlay(false, direction);
  });
  byId("turn-start").addEventListener("click", () => onPlay(false));
  byId("turn-narrator").addEventListener("click", () => onPlay(true));
  byId("turn-skip").addEventListener("click", () => onMove("skip"));
  byId("turn-end-scene").addEventListener("click", () => byId("end-scene").click());
  byId("turn-take").addEventListener("click", () => onMove("take"));
  // While the panel is shown, Enter starts the narrator's or the NPC's turn, as it sends the player's, and Space skips it.
  const shortcuts = { Enter: "turn-start", " ": "turn-skip" };
  document.addEventListener("keydown", (event) => {
    const id = shortcuts[event.key];
    if (!id || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey || event.isComposing) return;
    const target = event.target;
    // A focused control or field keeps its own key, and an open window keeps the keyboard.
    if (panel.hidden || target.closest?.("button, a, input, textarea, select, summary, [contenteditable]")
        || document.querySelector("dialog[open]")) return;
    event.preventDefault();
    const button = byId(id);
    if (!event.repeat && !button.hidden && !button.disabled) button.click();
  });

  return { render, setDisabled, authorAvatar, forget };
}
