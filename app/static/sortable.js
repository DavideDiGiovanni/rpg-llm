"use strict";

/**
 * Let the player reorder the items of a list by dragging their handle, with mouse or touch,
 * or with the up and down arrows while the handle has focus. Items carry their id in data-id.
 */
function makeSortable(list, onReorder) {
  let dragged = null;
  let before = "";

  const order = () => [...list.children].map((item) => item.dataset.id);

  function finish() {
    if (!dragged) return;
    dragged.classList.remove("dragging");
    dragged = null;
    if (order().join() !== before) onReorder(order());
  }

  list.addEventListener("pointerdown", (event) => {
    const handle = event.target.closest(".drag-handle");
    const item = handle?.closest("li");
    if (item?.parentElement !== list || event.button !== 0) return;
    event.preventDefault();
    dragged = item;
    before = order().join();
    dragged.classList.add("dragging");
    handle.setPointerCapture(event.pointerId);
  });

  list.addEventListener("pointermove", (event) => {
    if (!dragged) return;
    const next = [...list.children].find((item) => {
      if (item === dragged) return false;
      const box = item.getBoundingClientRect();
      return event.clientY < box.top + box.height / 2;
    });
    if (next !== dragged.nextElementSibling) list.insertBefore(dragged, next ?? null);
  });

  list.addEventListener("pointerup", finish);
  list.addEventListener("pointercancel", finish);

  list.addEventListener("keydown", (event) => {
    const handle = event.target.closest(".drag-handle");
    const item = handle?.closest("li");
    if (item?.parentElement !== list || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
    event.preventDefault();
    const target = event.key === "ArrowUp" ? item.previousElementSibling : item.nextElementSibling?.nextElementSibling;
    if (event.key === "ArrowUp" && !target) return;
    if (event.key === "ArrowDown" && !item.nextElementSibling) return;
    list.insertBefore(item, target ?? null);
    handle.focus();
    onReorder(order());
  });
}
