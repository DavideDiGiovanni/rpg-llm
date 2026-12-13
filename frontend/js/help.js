"use strict";

// Help tooltips: a ? mark beside each field with data-help="<i18n key>", explained on hover or focus.

/** Show or hide every help mark, as chosen in Options → General. */
function showHelpTips(enabled) {
  document.documentElement.classList.toggle("help-tips-off", !enabled);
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
    const texts = [t(mark.dataset.help), lockedNote(mark)].filter(Boolean);
    tooltip.replaceChildren(...texts.map((text) => Object.assign(document.createElement("p"), { textContent: text })));
    tooltip.hidden = false;
    const margin = 8;
    const anchor = mark.getBoundingClientRect();
    const below = anchor.bottom + 6;
    const fitsBelow = below + tooltip.offsetHeight <= innerHeight - margin;
    tooltip.style.top = `${fitsBelow ? below : Math.max(margin, anchor.top - 6 - tooltip.offsetHeight)}px`;
    tooltip.style.left = `${Math.max(margin, Math.min(anchor.left, innerWidth - margin - tooltip.offsetWidth))}px`;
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
