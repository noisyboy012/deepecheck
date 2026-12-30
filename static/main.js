const $ = (q) => document.querySelector(q),
  dialog = $("dialog"),
  panel = $("#details"),
  selected = new Set();
let state, timer;
function el(tag, ...items) {
  const e = document.createElement(tag);
  e.append(...items);
  return e;
}
function button(label, action) {
  const b = el("button", label);
  b.onclick = action;
  return b;
}
function toast(message) {
  $("output").textContent = message;
  clearTimeout(timer);
  timer = setTimeout(() => ($("output").textContent = ""), 3200);
}
function show(title, ...items) {
  panel.replaceChildren(el("h2", title), ...items);
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}
const date = (t) => (t ? new Date(t * 1000).toLocaleString("el-GR") : "—"),
  money = (v) =>
    v == null
      ? "—"
      : Number(v).toLocaleString("el-GR", { maximumSignificantDigits: 12 }),
  pretty = (data) => JSON.stringify(data, null, 2);
async function api(path, data) {
  const r = await fetch(
    "/api/" + path,
    data
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRF": state.csrf },
          body: JSON.stringify(data),
        }
      : {},
  );
  if (!r.ok) throw Error(r.status);
  return r.json();
}
window.onunhandledrejection = () =>
  toast("Αποτυχία ενέργειας. Ανανεώστε τη σελίδα.");
function copy(label, value) {
  return button(label, async () => {
    await navigator.clipboard.writeText(value);
    toast("Αντιγράφηκε · " + label);
  });
}
function describe(r) {
  const d = el(
    "div",
    el("h3", r.id),
    el(
      "p",
      `${r.type} · ${r.tokens ?? "—"} tokens · ${r.caps.join(", ")} · MMLU ${money(r.mmlu)}`,
    ),
    el("strong", `${money(r.cost)} USD / ${r.unit}`),
    el(
      "p",
      `Είσοδος ${money(r.input)} · Έξοδος ${money(r.output)} · ${statusText(r)}`,
    ),
  );
  if (+r.discount)
    d.append(
      `Έκπτωση ${money(+r.discount * 100)}% · Αρχική ${money(r.base)} · Λήξη ${date(r.end)}`,
    );
  if (Object.keys(r.special).length)
    d.append(
      el(
        "details",
        el("summary", "Ειδικές χρεώσεις · στοιχεία παρόχου"),
        el("pre", pretty(r.special)),
      ),
    );
  d.append(button("Ιστορικό", () => historyFor(r.id)));
  return d;
}
function statusText(r) {
  return r.replacement
    ? "Αντικατάσταση: " + r.replacement
    : r.deprecated
      ? "Υπό κατάργηση"
      : r.active
        ? "Ενεργό"
        : "Ανενεργό";
}
function row(r) {
  const box = el("input");
  box.type = "checkbox";
  box.checked = selected.has(r.id);
  box.setAttribute("aria-label", "Σύγκριση " + r.id);
  box.onchange = () => {
    if (box.checked) selected.add(r.id);
    else selected.delete(r.id);
    updateCompare();
  };
  const name = button(r.id, () => show("Στοιχεία", describe(r)));
  name.className = "name";
  const cost = el("td", money(r.cost), el("small", r.unit));
  if (+r.discount)
    cost.append(el("del", money(r.base)), el("small", "έως " + date(r.end)));
  const status = el("em", statusText(r));
  if (!r.active) status.className = "warn";
  const actions = el("td", copy("ID", r.id));
  if (r.mode)
    actions.append(copy("OpenAI", "openai/" + r.id), copy("YAML", r.yaml));
  return el(
    "tr",
    el(
      "td",
      box,
      name,
      el("small", r.type + " · " + (r.tokens ?? "—") + " tokens"),
    ),
    el("td", money(r.input)),
    el("td", money(r.output)),
    cost,
    el("td", status),
    actions,
  );
}
function updateCompare() {
  $("#compare").textContent = `Σύγκριση (${selected.size})`;
}
function render() {
  if (!state) return;
  const q = $("#query").value.toLowerCase(),
    kind = $("#kind").value,
    task = $("#task").value;
  const rows = state.models.filter(
    (r) =>
      r.id.toLowerCase().includes(q) &&
      (!kind || kind === r.type) &&
      (!task || r.caps.includes(task)) &&
      (r.tokens || 0) >= +$("#minimum").value,
  );
  $("#count").textContent = `${rows.length} αποτελέσματα · USD ανά κατηγορία`;
  $("tbody").replaceChildren(...rows.map(row));
  updateCompare();
}
async function load() {
  const s = await api("state");
  state = s;
  for (const [id, options] of [
    ["#kind", new Set(s.models.map((r) => r.type))],
    ["#task", s.tasks],
  ])
    for (const v of options)
      if (!Array.from($(id).options).some((o) => o.value === v))
        $(id).add(new Option(v, v));
  $("#schedule").textContent =
    `Τιμές: ${s.minutes === 60 ? "ανά ώρα" : s.minutes === 1440 ? "ανά ημέρα" : s.minutes + "′"} | Διαθεσιμότητα: 5′ | Είσοδος: ${s.mix}%`;
  const card = (title, text) => el("div", el("small", title), text);
  $("#stats").replaceChildren(
    card("Μοντέλα", s.models.length),
    card("Τελευταία επιτυχία", date(s.last)),
    card("Επόμενος έλεγχος", date(s.next)),
    card(
      "Hermes",
      s.connected ? `Ρυθμισμένο · ${s.pending} σε αναμονή` : "Μη συνδεδεμένο",
    ),
  );
  const alerts = $("#alerts");
  alerts.replaceChildren(
    s.stale ? "Μη ενημερωμένα δεδομένα · αποτυχίες: " + s.failures + " " : "",
  );
  if (s.review)
    alerts.append(
      button("Έλεγχος μεγάλης αλλαγής", () =>
        show(
          "ID που λείπουν",
          el("pre", s.review.lost.join("\n")),
          button("Αποδοχή αλλαγής", () => change("accept?key=" + s.review.key)),
        ),
      ),
    );
  if (Object.keys(s.missing).length)
    alerts.append(
      button("Απουσίες", () =>
        show(
          "Απουσίες",
          ...Object.entries(s.missing).map(([id, t]) =>
            el(
              "p",
              id + " · " + (t ? "επανέλεγχος " + date(t) : "επιβεβαιωμένη"),
            ),
          ),
        ),
      ),
    );
  render();
}
async function change(path, data = {}) {
  await api(path, data);
  dialog.close();
  await load();
  toast(state.stale ? "Προσοχή: παλαιά δεδομένα" : "Ενημερώθηκε");
}
async function historyFor(model = "", offset = 0) {
  const events = await api(
    "history?model=" + encodeURIComponent(model) + "&offset=" + offset,
  );
  show(
    "Ιστορικό · " + (model || "365 ημέρες"),
    ...events.map((e) =>
      el(
        "details",
        el(
          "summary",
          date(e.time) + " · " + state.labels[e.kind] + " " + e.model,
        ),
        el("pre", pretty(e)),
      ),
    ),
    events.length ? "" : "Καμία αλλαγή",
    offset ? button("Προηγούμενα", () => historyFor(model, offset - 100)) : "",
    events.length === 100
      ? button("Παλαιότερα", () => historyFor(model, offset + 100))
      : "",
  );
}
$("#settings").onclick = () => {
  const field = (val, min, max) =>
    Object.assign(el("input"), {
      type: "number",
      value: val,
      min,
      max,
      required: true,
    });
  const mix = field(state.mix, 0, 100),
    minutes = field(state.minutes, 5, 5256000);
  show(
    "Ρυθμίσεις",
    el("label", "Ποσοστό εισόδου (%) ", mix),
    el("label", "Περίοδος τιμών (λεπτά) ", minutes),
    button("Ωριαία", () => (minutes.value = 60)),
    button("Ημερήσια", () => (minutes.value = 1440)),
    button(
      "Αποθήκευση",
      () =>
        mix.reportValidity() &&
        minutes.reportValidity() &&
        change("settings", { mix: +mix.value, minutes: +minutes.value }),
    ),
  );
};
$("#compare").onclick = () => {
  const rows = state.models.filter((r) => selected.has(r.id));
  show(
    "Σύγκριση",
    rows.length
      ? "Συγκρίνετε μόνο ίδιο τύπο και μονάδα."
      : "Επιλέξτε μοντέλα από τον πίνακα.",
    ...rows.map(describe),
    button("Καθαρισμός", () => {
      selected.clear();
      render();
      dialog.close();
    }),
  );
};
$("#pick").onclick = async () => {
  const task = $("#task").value || "chat";
  const { data } = await api(
    `recommend?task=${task}&minimum=${+$("#minimum").value}`,
  );
  if (!data) return show(task, "Δεν υπάρχουν επαρκή στοιχεία.");
  show(
    "Πρόταση · " + task,
    data.reason,
    describe(data.best),
    "Δεν τεκμαίρεται ισοδύναμη ποιότητα.",
  );
  if (data.better)
    panel.append(
      el("h3", `MMLU +${money(data.gain)} · +${money(data.extra)} USD`),
      describe(data.better),
    );
};
$("#log").onclick = () => historyFor();
$("#refresh").onclick = async (e) => {
  const b = e.target;
  b.disabled = true;
  try {
    await change("refresh");
  } finally {
    b.disabled = false;
  }
};
for (const id of ["#query", "#kind", "#task", "#minimum"])
  $(id).oninput = render;
load();
setInterval(() => {
  if (!dialog.open && !document.hidden) load();
}, 30000);
