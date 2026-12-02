"use strict";

// The words of the window for the portraits of a character and for the images of a location.
const GALLERY_WORDS = {
  portraits: {
    title: "common.portraits_of", primary: "portraits.primary", setPrimary: "portraits.set_primary",
    remove: "portraits.remove", list: "portraits.images", empty: "portraits.empty",
    loading: "portraits.loading", saving: "portraits.saving", removing: "portraits.removing",
  },
  location: {
    title: "location_images.title", primary: "location_images.primary", setPrimary: "location_images.set_primary",
    remove: "location_images.remove", list: "location_images.images", empty: "location_images.empty",
    loading: "location_images.loading", saving: "location_images.saving", removing: "location_images.removing",
  },
};

/**
 * The Portraits window: the gallery of the scene's NPC, opened from the side panel, of any other character or of
 * a location. Returns showScene(path, name) for the NPC of the open scene and open(path, name, onChange, words)
 * for the others, with words "location" for a location.
 */
function setupPortraits() {
  const dialog = byId("portraits-dialog");
  const trigger = byId("open-portraits");
  const thumbnail = byId("scene-portrait");
  const preview = byId("portrait-preview");
  const previewImage = byId("portrait-preview-image");
  const list = byId("portrait-list");
  const setPrimary = byId("set-primary");
  const removePortrait = byId("remove-portrait");
  const file = byId("portrait-file");
  const upload = byId("upload-portrait");
  const reload = byId("reload-portraits");
  let current;
  let sceneView;

  function view(path, characterName, onChange, words = "portraits") {
    return {
      path, characterName, onChange, words: GALLERY_WORDS[words],
      gallery: null, selected: null, busy: false, error: "", progress: "",
    };
  }

  function showImage(element, image) {
    if (image && element.getAttribute("src") !== image.url) element.src = image.url;
    if (!image) element.removeAttribute("src");
  }

  function renderSelection() {
    const image = current.gallery?.images.find(({ name }) => name === current.selected);
    const isPrimary = image != null && image.name === current.gallery.primary;
    showImage(previewImage, image);
    previewImage.alt = image ? t("portraits.image_of", { name: current.characterName }) : "";
    preview.hidden = !image;
    byId("portrait-preview-name").textContent = image?.name ?? "";
    byId("portrait-primary").hidden = !isPrimary;
    setPrimary.hidden = !image || isPrimary;
    setPrimary.disabled = current.busy;
    removePortrait.hidden = !image;
    removePortrait.disabled = current.busy;
    for (const button of list.querySelectorAll("button")) {
      button.setAttribute("aria-pressed", button.dataset.image === current.selected);
    }
  }

  function renderGallery() {
    const { gallery, busy, error, characterName, words } = current;
    const images = gallery?.images ?? [];
    byId("portraits-title").textContent = t(words.title, { name: characterName });
    byId("portrait-primary").textContent = t(words.primary);
    setPrimary.textContent = t(words.setPrimary);
    removePortrait.textContent = t(words.remove);
    list.setAttribute("aria-label", t(words.list));
    byId("portraits-empty").textContent = t(words.empty);
    byId("portraits-progress").textContent = current.progress;
    byId("portraits-error").textContent = error;
    byId("portraits-error").hidden = !error;
    byId("portraits-empty").hidden = !gallery || images.length > 0 || busy;
    upload.disabled = busy;
    reload.hidden = !error;
    reload.disabled = busy;
    list.hidden = images.length < 2;
    list.replaceChildren();
    if (images.length > 1) {
      for (const image of images) {
        const item = document.createElement("li");
        const button = document.createElement("button");
        const thumb = document.createElement("img");
        button.type = "button";
        button.dataset.image = image.name;
        button.setAttribute("aria-label", image.name);
        button.title = image.name;
        thumb.src = image.url;
        thumb.alt = "";
        thumb.loading = "lazy";
        button.append(thumb);
        button.addEventListener("click", () => {
          current.selected = image.name;
          renderSelection();
        });
        item.append(button);
        list.append(item);
      }
    }
    renderSelection();
  }

  async function changeGallery(progress, action, selectUploaded = false) {
    const target = current;
    if (!target || target.busy) return;
    target.busy = true;
    target.error = "";
    target.progress = progress;
    renderGallery();

    try {
      const path = target.path;
      const updated = await action(path);
      if (selectUploaded) {
        const known = new Set(target.gallery?.images.map(({ name }) => name));
        target.selected = updated.images.find(({ name }) => !known.has(name))?.name ?? target.selected;
      }
      if (!updated.images.some(({ name }) => name === target.selected)) target.selected = updated.primary;
      target.onChange(updated);
      target.gallery = updated;
    } catch (error) {
      target.error = error.message;
    } finally {
      target.busy = false;
      target.progress = "";
      if (target === current) renderGallery();
    }
  }

  function loadGallery() {
    return changeGallery(t(current.words.loading), (path) => api(path));
  }

  trigger.addEventListener("click", () => {
    current = sceneView;
    dialog.showModal();
    loadGallery();
  });
  reload.addEventListener("click", loadGallery);
  upload.addEventListener("click", () => file.click());
  file.addEventListener("change", () => {
    const image = file.files[0];
    file.value = "";
    if (!image) return;
    changeGallery(t("portraits.uploading"), (path) => requestJson(path, {
      method: "POST",
      headers: { "Content-Type": image.type || "application/octet-stream" },
      body: image,
    }), true);
  });
  setPrimary.addEventListener("click", () => {
    const name = current.selected;
    changeGallery(t(current.words.saving), (path) => api(`${path}/primary`, { name }, "PUT"));
  });
  removePortrait.addEventListener("click", () => {
    const name = current.selected;
    changeGallery(t(current.words.removing), (path) => requestJson(`${path}/${encodeURIComponent(name)}`, { method: "DELETE" }));
  });

  return {
    showScene(path, characterName) {
      if (sceneView?.path === path) return;
      const next = view(path, characterName, (gallery) => {
        if (sceneView !== next) return;
        const primary = gallery.images.find(({ name }) => name === gallery.primary);
        showImage(thumbnail, primary);
        thumbnail.hidden = !primary;
      });
      sceneView = next;
      thumbnail.hidden = true;
      showImage(thumbnail, null);
      current = sceneView;
      trigger.hidden = false;
      loadGallery();
    },
    open(path, characterName, onChange, words) {
      current = view(path, characterName, onChange, words);
      dialog.showModal();
      loadGallery();
    },
  };
}
