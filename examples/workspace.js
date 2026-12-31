"use strict";

const byId = id => document.getElementById(id);
const projects = new Map(JSON.parse(byId("previews").textContent).map(p => [p.project, p]));
const project = byId("project");
const view = byId("view");
const nav = byId("destinations");
const statusLine = byId("status");
const file = byId("file");
const dialog = byId("confirm");
let current, selected, pending;
let generation = 0;

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function button(label, action) {
  const node = element("button", label);
  node.onclick = action;
  return node;
}

function showQuestion(question) {
  if (!current?.reviews.includes(question)) return;
  selected = question;
  for (const [index, choice] of view.querySelectorAll(".questions button").entries()) {
    choice.setAttribute("aria-pressed", String(current.reviews[index] === selected));
  }
  const brief = JSON.stringify({
    schema: "question-v1", mode: "preview", project: current.project,
    access_revision: current.access_revision, evidence_revision: current.evidence_revision,
    review: question, operations: []
  }, null, 2);
  const content = element("pre", brief);
  content.id = "brief";
  content.style.whiteSpace = "pre-wrap";
  content.style.overflowWrap = "anywhere";
  const save = button("Download question JSON", () => {
    if (selected !== question || !save.isConnected) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([brief], {type: "application/json"}));
    link.download = "question.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  });
  save.id = "export";
  byId("detail").replaceChildren(element("h3", question.label),
    element("p", "This brief identifies the question. It contains no measurement or result."),
    save, content);
}

const descriptions = {
  library: "The project lists assets. This preview doesn’t open media.",
  studio: "The project supports a timeline. Playback requires a viewer.",
  scenarios: "The project supports scenarios. No simulation has run.",
  experiments: "The project supports comparisons. Check coverage before comparing scores.",
  research: "Return to Reviews to inspect your question before sharing its brief."
};

function title(section) {
  return section[0].toUpperCase() + section.slice(1);
}

function visit(section, focus = true) {
  for (const [index, control] of Array.from(nav.children).entries()) {
    if (current.sections[index] === section) control.setAttribute("aria-current", "page");
    else control.removeAttribute("aria-current");
  }
  const heading = element("h2", current.project + " · " + title(section));
  heading.tabIndex = -1;
  view.replaceChildren(heading);
  if (section === "reviews") {
    const questions = document.createElement("div");
    questions.className = "questions";
    for (const question of current.reviews) {
      const choice = button(question.label, () => showQuestion(question));
      choice.setAttribute("aria-pressed", "false");
      questions.append(choice);
    }
    const detail = document.createElement("div");
    detail.id = "detail";
    view.append(questions, detail);
    if (selected) {
      showQuestion(selected);
      questions.querySelector('[aria-pressed="true"]').focus();
      return;
    }
  } else if (section === "overview") {
    view.append(element("p", current.reviews.length
      ? "Open Reviews to choose a question and download its brief."
      : "No reviews yet. Ask the project owner to add a question and approve the updated file."));
  } else {
    view.append(element("p", descriptions[section]));
  }
  if (focus) heading.focus();
}

function clearPending() {
  generation++;
  pending = undefined;
  dialog.close();
  byId("prompt").textContent = "";
  if (document.activeElement === byId("resume")) byId("choose").focus();
  byId("resume").hidden = true;
}

function switchProject(name, focus = true) {
  clearPending();
  current = projects.get(name);
  selected = undefined;
  nav.replaceChildren();
  view.replaceChildren();
  project.value = current?.project ?? "";
  if (!projects.size) {
    project.disabled = true;
    byId("choose").disabled = true;
    file.disabled = true;
    statusLine.textContent = statusLine.dataset.empty;
    statusLine.focus();
    return;
  }
  if (!current) {
    statusLine.textContent = "Project unavailable. Choose another approved project.";
    project.focus();
    return;
  }
  statusLine.textContent = "Showing " + current.project + ".";
  for (const section of current.sections) {
    nav.append(button(title(section), () => visit(section)));
  }
  visit("overview", focus);
}

function confirmSwitch() {
  byId("prompt").textContent = "Open " + pending.project + "?";
  dialog.showModal();
}

byId("choose").onclick = () => file.click();
file.onchange = async () => {
  const sample = file.files[0];
  file.value = "";
  if (!sample) return;
  clearPending();
  const request = generation;
  statusLine.textContent = "Checking sample…";
  let match;
  try {
    const candidates = [...projects.values()].filter(p => p.size === sample.size);
    if (candidates.length) {
      const hash = await crypto.subtle.digest("SHA-256", await sample.arrayBuffer());
      const digest = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, "0")).join("");
      match = candidates.find(p => p.evidence_revision === digest);
    }
  } catch {
    // Treat unreadable and unapproved files alike.
  }
  if (request !== generation) return;
  if (!match) {
    statusLine.textContent = "Couldn’t open this file. Choose an approved sample.";
    return;
  }
  pending = match;
  statusLine.textContent = "Sample verified. Confirm the switch or keep working here.";
  byId("resume").hidden = false;
  confirmSwitch();
};

byId("resume").onclick = confirmSwitch;
byId("cancel").onclick = () => dialog.close();
byId("open").onclick = () => switchProject(pending.project);
project.onchange = () => switchProject(project.value);
document.addEventListener("kinelab:revoke", ({detail: name}) => {
  if (!projects.delete(name)) return;
  Array.from(project.options).find(option => option.value === name).remove();
  if (!projects.size || current?.project === name) switchProject(null);
  else {
    clearPending();
    statusLine.textContent = "Available projects changed.";
  }
});

byId("previews").remove();
byId("text-view").remove();
for (const name of projects.keys()) project.add(new Option(name, name));
byId("workspace").hidden = false;
switchProject(project.value, false);
