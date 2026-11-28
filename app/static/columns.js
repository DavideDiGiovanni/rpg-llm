"use strict";

/**
 * On wide screens the player can hide the side columns and drag their edge towards the chat to resize them.
 * The browser remembers widths and hidden columns.
 */
function setupColumns() {
  const layout = document.querySelector(".layout");
  const wide = matchMedia("(min-width: 60.01rem)");
  const columns = {
    scenes: { aside: byId("scene-tools").closest("aside"), resizer: byId("resize-scenes"), grow: "ArrowRight" },
    character: { aside: byId("character-sidebar"), resizer: byId("resize-character"), grow: "ArrowLeft" },
  };
  const saved = readSaved();

  function readSaved() {
    try {
      return JSON.parse(localStorage.getItem("gdr.columns")) ?? {};
    } catch {
      return {};
    }
  }

  function save() {
    try {
      localStorage.setItem("gdr.columns", JSON.stringify(saved));
    } catch {
      // The columns keep their size until the page is reloaded.
    }
  }

  /** The width range of a column: the chat always keeps at least 26 rem. */
  function limits(name) {
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
    const others = Object.entries(columns)
      .filter(([other]) => other !== name)
      .reduce((sum, [, column]) => sum + column.aside.getBoundingClientRect().width, 0);
    return [12 * rem, Math.max(12 * rem, Math.min(32 * rem, layout.clientWidth - others - 26 * rem))];
  }

  function apply() {
    for (const [name, column] of Object.entries(columns)) {
      const choice = saved[name] ?? {};
      const hidden = wide.matches && Boolean(choice.hidden);
      layout.classList.toggle(`hide-${name}`, hidden);
      byId(`toggle-${name}`).setAttribute("aria-pressed", String(!hidden));
      if (hidden) layout.style.setProperty(`--${name}-width`, "0px");
      else if (wide.matches && choice.width) layout.style.setProperty(`--${name}-width`, `${choice.width}px`);
      else layout.style.removeProperty(`--${name}-width`);
    }
  }

  function resize(name, width) {
    const [smallest, largest] = limits(name);
    saved[name] = { ...saved[name], width: Math.round(Math.min(largest, Math.max(smallest, width))) };
    columns[name].resizer.setAttribute("aria-valuenow", saved[name].width);
    apply();
  }

  for (const [name, column] of Object.entries(columns)) {
    const direction = column.grow === "ArrowRight" ? 1 : -1;
    let start = null;

    byId(`toggle-${name}`).addEventListener("click", () => {
      saved[name] = { ...saved[name], hidden: !saved[name]?.hidden };
      save();
      apply();
    });
    column.resizer.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      start = { x: event.clientX, width: column.aside.getBoundingClientRect().width };
      column.resizer.setPointerCapture(event.pointerId);
      column.resizer.classList.add("dragging");
    });
    column.resizer.addEventListener("pointermove", (event) => {
      if (start) resize(name, start.width + direction * (event.clientX - start.x));
    });
    for (const type of ["pointerup", "pointercancel"]) {
      column.resizer.addEventListener(type, () => {
        if (!start) return;
        start = null;
        column.resizer.classList.remove("dragging");
        save();
      });
    }
    column.resizer.addEventListener("keydown", (event) => {
      if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
      event.preventDefault();
      const step = event.key === column.grow ? 16 : -16;
      resize(name, column.aside.getBoundingClientRect().width + step);
      save();
    });
  }
  wide.addEventListener("change", apply);
  apply();
}
