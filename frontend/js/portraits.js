"use strict";

/**
 * The Portraits window: the gallery of the scene's NPC, opened from the side panel, or of any other character.
 * Returns showScene(path, name) for the NPC of the open scene and open(path, name, onChange) for the others.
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

  function view(path, characterName, onChange) {
    return { path, characterName, onChange, gallery: null, selected: null, busy: false, error: "", progress: "" };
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
    const { gallery, busy, error, characterName } = current;
    const images = gallery?.images ?? [];
    byId("portraits-title").textContent = t("common.portraits_of", { name: characterName });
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
    return changeGallery(t("portraits.loading"), (path) => api(path));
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
    changeGallery(t("portraits.saving"), (path) => api(`${path}/primary`, { name }, "PUT"));
  });
  removePortrait.addEventListener("click", () => {
    const name = current.selected;
    changeGallery(t("portraits.removing"), (path) => requestJson(`${path}/${encodeURIComponent(name)}`, { method: "DELETE" }));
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
    open(path, characterName, onChange) {
      current = view(path, characterName, onChange);
      dialog.showModal();
      loadGallery();
    },
  };
}
