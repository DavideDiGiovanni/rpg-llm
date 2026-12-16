"use strict";

// Help tooltips: a ? mark beside each field with data-help="<i18n key>", explained on hover or focus.

/** Show or hide every help mark, as chosen in Options → General. */
function showHelpTips(enabled) {
  document.documentElement.classList.toggle("help-tips-off", !enabled);
}

/** Fill the tooltip with one paragraph per text and put it under the anchor, or above it when there is no room. */
function placeTooltip(tooltip, anchorElement, texts) {
  tooltip.replaceChildren(...texts.map((text) => Object.assign(document.createElement("p"), { textContent: text })));
  tooltip.hidden = false;
  const margin = 8;
  const anchor = anchorElement.getBoundingClientRect();
  const below = anchor.bottom + 6;
  const fitsBelow = below + tooltip.offsetHeight <= innerHeight - margin;
  tooltip.style.top = `${fitsBelow ? below : Math.max(margin, anchor.top - 6 - tooltip.offsetHeight)}px`;
  tooltip.style.left = `${Math.max(margin, Math.min(anchor.left, innerWidth - margin - tooltip.offsetWidth))}px`;
}

/**
 * Explain the technical buttons: a button with data-help="<i18n key>" shows its explanation on hover or keyboard
 * focus, when the help tooltips are on. root is a dialog, which holds its own tooltip, or the page for the buttons
 * outside every dialog. The key may change while the button stays, as its label does.
 */
function setupButtonTips(root) {
  const tooltip = document.createElement("div");
  tooltip.className = "help-tooltip";
  tooltip.id = `${root.id || "page"}-button-tooltip`;
  tooltip.setAttribute("role", "tooltip");
  tooltip.hidden = true;
  root.append(tooltip);
  const dialog = root.localName === "dialog" ? root : null;
  const HOVER_DELAY = 400;
  let timer = 0;

  function show(button) {
    if (document.documentElement.classList.contains("help-tips-off") || !button.dataset.help) return;
    button.setAttribute("aria-describedby", tooltip.id);
    placeTooltip(tooltip, button, [t(button.dataset.help)]);
  }

  function hide() {
    clearTimeout(timer);
    tooltip.hidden = true;
  }

  for (const button of root.querySelectorAll("button[data-help]")) {
    if (button.closest("dialog") !== dialog) continue;
    button.addEventListener("mouseenter", () => {
      clearTimeout(timer);
      timer = setTimeout(() => show(button), HOVER_DELAY);
    });
    button.addEventListener("focus", () => {
      if (button.matches(":focus-visible")) show(button);
    });
    for (const event of ["mouseleave", "blur", "click"]) button.addEventListener(event, hide);
  }
  root.addEventListener("scroll", hide, true);
  root.addEventListener("close", hide);
}

/**
 * Add the help marks under root, a dialog that also holds the one tooltip they share. A field inside an element with
 * data-help-locked, while that element is disabled, adds its explanation of how to unlock the field.
 */
function setupHelpTips(root) {
  const tooltip = document.createElement("div");
  tooltip.className = "help-tooltip";
  tooltip.id = `${root.id}-help-tooltip`;
  tooltip.setAttribute("role", "tooltip");
  tooltip.hidden = true;
  root.append(tooltip);

  function lockedNote(mark) {
    const lock = mark.closest("[data-help-locked]");
    return lock?.disabled ? t(lock.dataset.helpLocked) : "";
  }

  function show(mark) {
    placeTooltip(tooltip, mark, [t(mark.dataset.help), lockedNote(mark)].filter(Boolean));
  }

  function hide() {
    tooltip.hidden = true;
  }

  for (const field of root.querySelectorAll("[data-help]")) {
    const caption = field.querySelector(":scope > span");
    const mark = document.createElement("span");
    mark.className = "help-mark";
    mark.tabIndex = 0;
    mark.setAttribute("role", "button");
    mark.textContent = "?";
    mark.setAttribute("aria-label", t("options.help"));
    mark.setAttribute("aria-describedby", tooltip.id);
    mark.dataset.help = field.dataset.help;
    mark.addEventListener("mouseenter", () => show(mark));
    mark.addEventListener("focus", () => show(mark));
    mark.addEventListener("mouseleave", () => {
      if (document.activeElement !== mark) hide();
    });
    mark.addEventListener("blur", hide);
    // A click on the mark must not reach the field's control through its label.
    mark.addEventListener("click", (event) => event.preventDefault());
    const row = document.createElement("span");
    row.className = "field-label";
    caption.replaceWith(row);
    row.append(caption, mark);
  }
  root.addEventListener("scroll", hide, true);
  root.addEventListener("close", hide);
}
