"use strict";

/** The text of a key in the interface language, with {name} placeholders filled from params. */
function t(key, params = {}) {
  const template = window.I18N?.messages?.[key] ?? key;
  return template.replace(/\{(\w+)\}/g, (placeholder, name) => (name in params ? String(params[name]) : placeholder));
}

const I18N_ATTRIBUTES = ["aria-label", "title", "placeholder", "alt"];

/** Fill the elements marked with data-i18n (text) and data-i18n-<attribute> under root. */
function translatePage(root = document) {
  for (const node of root.querySelectorAll("[data-i18n]")) node.textContent = t(node.dataset.i18n);
  for (const attribute of I18N_ATTRIBUTES) {
    for (const node of root.querySelectorAll(`[data-i18n-${attribute}]`)) {
      node.setAttribute(attribute, t(node.getAttribute(`data-i18n-${attribute}`)));
    }
  }
}

document.documentElement.lang = window.I18N?.language ?? "en";
translatePage();
document.documentElement.classList.add("translated");
