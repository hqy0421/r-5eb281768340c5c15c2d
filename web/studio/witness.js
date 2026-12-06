import {
  button, descriptor, dialogTitle, field, label, node, select, statistic, status, table, values,
} from "./widgets.js";

function kindName(reading) {
  if (!reading) return "Missing";
  if (reading.kind === "witness") return "Mid-process witness";
  if (reading.kind === "tile") return "Finished tile";
  return "Reference";
}

function readingCard(title, reading, missingText) {
  const card = node("article", null, { class: "studio-cell witness-card" });
  card.dataset.kind = reading ? reading.kind : "empty";
  card.append(node("h4", title));
  if (!reading) {
    card.append(node("p", missingText));
    return card;
  }
  card.append(node("strong", reading.id), node("p", descriptor(reading)), node("p", values(reading.color)));
  return card;
}

function linkForm(api, side, group, readings, notice, reload) {
  const form = node("form", null, { class: "studio-form" });
  const options = readings
    .filter(item => item.kind === side)
    .map(item => [item.id, item.id + " · " + descriptor(item)]);
  const chosen = select(options);
  const submit = node("button", side === "witness" ? "Link witness reading" : "Link finished tile",
    { type: "submit" });
  form.append(label(side === "witness" ? "Witness (held back)" : "Finished tile", chosen), submit);
  if (!options.length) {
    chosen.disabled = true;
    submit.disabled = true;
    form.append(node("small", side === "witness"
      ? "Record a witness reading in the Archive first."
      : "Record a finished tile reading in the Archive first."));
  }
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const [batch, slot] = chosen.value.split(":");
    try {
      await api(side === "witness" ? "/api/witness-groups/witness" : "/api/witness-groups/final",
        { group: group.code, batch, slot });
      status(notice, "Reading linked to " + group.code + ".");
      await reload(group.code);
    } catch (error) {
      status(notice, error.message, true);
    }
  });
  return form;
}

function detailPanel(api, group, workbench, notice, reload) {
  const section = node("section", null, { class: "studio-note" });
  const heading = node("div", null, { class: "studio-heading" });
  heading.append(node("h3", group.code + " · " + group.label));
  section.append(heading, node("p", "Witness held at step A " + group.held_step +
    " (second layer not yet applied)."));

  const pair = node("div", null, { class: "witness-pair" });
  pair.append(
    readingCard("Mid-process witness", group.witness, "Missing · no witness linked yet"),
    readingCard("Finished tile", group.final, "Missing · no finished tile linked yet"),
  );
  section.append(pair);

  const missing = [];
  if (!group.witness) missing.push("the mid-process witness");
  if (!group.final) missing.push("the finished tile");
  const state = node("p", null, { class: "witness-state" });
  state.textContent = missing.length
    ? "This group is still waiting for " + missing.join(" and ") + "."
    : "Both sides are in: the finished tile can now be judged against its witness.";
  state.dataset.bad = String(Boolean(missing.length));
  section.append(state);

  if (missing.length) {
    if (!group.witness) section.append(linkForm(api, "witness", group, workbench.history, notice, reload));
    if (!group.final) section.append(linkForm(api, "final", group, workbench.history, notice, reload));
  }
  return section;
}

export function witnessDialog(dialog, api) {
  const notice = node("p", null, { role: "status" });
  const stats = node("div", null, { class: "studio-stats" });
  const register = node("form", null, { class: "studio-form" });
  const code = field("text", "", {
    required: true, pattern: "[a-z0-9][a-z0-9-]{0,31}", placeholder: "linen-run-07",
  });
  const name = field("text", "", { required: true, maxlength: 80, placeholder: "Linen group 7" });
  const heldStep = field("number", "3", { required: true, min: 0, max: 12 });
  register.append(
    label("Group code", code), label("Label", name), label("Witness held at step A", heldStep),
    node("button", "Register group early", { type: "submit" }),
  );

  const list = node("div");
  const panel = node("div");
  dialogTitle(dialog, "Witness groups",
    "Pair each mid-process witness (held before the second layer) with the finished tile from the same group. Groups can be registered before either reading arrives.");
  dialog.append(notice, stats, register, list, panel);

  let groups = [];
  let workbench = null;

  function openGroup(groupCode) {
    const group = groups.find(item => item.code === groupCode);
    if (group) panel.replaceChildren(detailPanel(api, group, workbench, notice, reload));
  }

  function draw() {
    stats.replaceChildren(
      statistic("Groups", groups.length),
      statistic("Complete", groups.filter(item => item.complete).length),
      statistic("Awaiting a reading", groups.filter(item => !item.complete).length),
    );
    if (!groups.length) {
      list.replaceChildren(node("p", "No witness groups registered yet."));
      return;
    }
    list.replaceChildren(table(
      ["Group", "Label", "Held step", "Mid-process witness", "Finished tile", "Status"],
      groups.map(group => [
        button(group.code, () => openGroup(group.code)),
        group.label,
        "A " + group.held_step,
        kindName(group.witness),
        kindName(group.final),
        group.complete ? "Complete" : "Missing " + group.missing.map(side =>
          side === "witness" ? "witness" : "finished tile").join(" + "),
      ]),
    ));
  }

  async function reload(focusCode) {
    const [index, bench] = await Promise.all([
      api("/api/witness-groups"), api("/api/workbench"),
    ]);
    groups = index.groups;
    workbench = bench;
    draw();
    if (focusCode) openGroup(focusCode);
  }

  register.addEventListener("submit", async event => {
    event.preventDefault();
    try {
      const registered = code.value;
      await api("/api/witness-groups", {
        code: registered, label: name.value, held_step: Number(heldStep.value),
      });
      register.reset();
      heldStep.value = "3";
      status(notice, "Group " + registered + " registered; readings can be linked when they arrive.");
      await reload(registered);
    } catch (error) {
      status(notice, error.message, true);
    }
  });

  reload().catch(error => status(notice, error.message, true));
}
