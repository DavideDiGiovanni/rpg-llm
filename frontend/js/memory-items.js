"use strict";

// The memories and profile of a character as panel items, shared by the scene's character panel and the Memories tab
// of the Campaign window. Each caller gives the actions of an item.

/** The version in force for each profile section: who the character is now first, then people by name. */
function profileInForce(profile) {
  const inForce = new Map();
  for (const version of profile) {
    if (version.status !== "approved") continue;
    const bond = version.bond || inForce.get(version.person)?.bond || null;
    inForce.set(version.person, { ...version, bond });
  }
  return [...inForce.values()].sort((a, b) => (a.person !== null) - (b.person !== null)
    || (a.person ?? "").localeCompare(b.person ?? "", locale));
}

/** A profile section; the memories it cites that no longer exist are left out of its note. */
/** The mark of an item in the prompt of the character's next turn: "in", "out" or none. */
function promptLabel(mark) {
  return mark ? ` · ${t(mark === "in" ? "memories.in_prompt" : "memories.out_of_prompt")}` : "";
}

function profileItem(version, entries, actions, promptMark = null) {
  const memories = entries.filter((entry) => version.memories.includes(entry.id)).map((entry) => entry.text);
  return panelItem({
    title: version.bond ? `${version.person} (${version.bond})` : version.person,
    text: version.text,
    note: (version.origin === "manual" ? t("common.written_by_hand")
      : memories.length ? t("memories.motivated_by", { memories: memories.join("; ") }) : t("memories.proposed_by_model"))
      + promptLabel(promptMark),
    actions,
  });
}

function collapsibleNote(label, children) {
  const details = document.createElement("details");
  details.className = "memory-evidence memory-citations";
  const title = document.createElement("summary");
  title.textContent = label;
  details.append(title, ...children);
  return details;
}

function citationLines(evidence) {
  return evidence.map(({ message_number, quote }) => {
    const reference = document.createElement("p");
    const citation = document.createElement("q");
    citation.textContent = quote;
    reference.append(`${t("common.message", { number: message_number })} · `, citation);
    return reference;
  });
}

function mergedSources(entries, entry) {
  const sources = entries.filter(({ id }) => entry.merged_from.includes(id));
  return collapsibleNote(t("memories.original_memories"), sources.flatMap((source) => {
    const original = document.createElement("p");
    original.textContent = source.text;
    return [original, ...citationLines(source.evidence)];
  }));
}

/**
 * Where a memory comes from. sceneId is the scene the memories are seen from, or null outside a scene, where a
 * memory of a scene names it.
 */
function memoryOrigin(entry, sceneId) {
  if (entry.origin === "offscreen") {
    return [t("common.offscreen"), recordedDayLabel(entry)].filter(Boolean).join(" · ");
  }
  if (entry.origin === "merge") return t("memories.merge_of", { count: entry.merged_from.length });
  const references = entry.message_numbers;
  if (!references.length) {
    const scene = entry.session && entry.session !== sceneId ? sceneLabel(entry.session) : "";
    return [t("common.written_by_hand"), scene, recordedDayLabel(entry)].filter(Boolean).join(" · ");
  }
  const excerpt = references.length === 1
    ? t("common.message", { number: references[0] })
    : t("memories.messages", { numbers: references.join(", ") });
  const otherScene = sceneId === null ? sceneLabel(entry.session) : "";
  const place = entry.session === sceneId ? excerpt
    : otherScene ? t("memories.in_scene", { scene: otherScene, excerpt: excerpt.toLowerCase() })
      : t("memories.other_scene", { excerpt: excerpt.toLowerCase() });
  return entry.origin === "manual" ? `${t("memories.origin_manual")} · ${place}` : place;
}

/** A memory in force or archived, with its note, its citations or merged sources, and the given actions. */
function memoryItem(entry, { entries, faded, sceneId, actions, promptMark = null }) {
  const fadedMark = faded.includes(entry.id) ? ` · ${t("memories.faded")}` : "";
  const marks = entry.edited_by_hand || entry.proposed_text ? ` · ${t("memories.edited_by_hand")}` : "";
  return panelItem({
    text: entry.text,
    note: `${entry.source} · ${intensityLabel(entry)}${fadedMark}${promptLabel(promptMark)} · ${memoryOrigin(entry, sceneId)}${marks}`,
    extra: entry.origin === "merge" ? mergedSources(entries, entry)
      : entry.evidence?.length ? collapsibleNote(t("common.citations"), citationLines(entry.evidence)) : null,
    actions,
  });
}
