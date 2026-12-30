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
      el(
        "small",
        r.category +
          " · " +
          installation(r) +
          " · " +
          r.type +
          " · " +
          (r.tokens ?? "—") +
          " tokens",
      ),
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
      matches(r) &&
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
  filters();
  refreshUsage();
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
// dashboard
setInterval(() => {
  if (!dialog.open && !document.hidden) load();
}, 30000);
let usage,
  version = 0;
const facets = ["category", "publisher", "family"];
function choices(node, options) {
  const old = node.value;
  node.replaceChildren(...options.map(([key, text]) => new Option(text, key)));
  if ([...node.options].some((o) => o.value === old)) node.value = old;
}
function filters() {
  for (const id of facets)
    choices($("#" + id), [
      ["", "Όλα"],
      ...[...new Set(state.models.map((r) => r[id]))].sort().map((x) => [x, x]),
    ]);
  if (!$("#caps").children.length)
    for (const cap of [
      "chat",
      "coding",
      "reasoning",
      "tools",
      "structured",
      "json",
      "ocr",
      "vision",
      "embeddings",
    ]) {
      const box = el("input");
      box.type = "checkbox";
      box.value = cap;
      $("#caps").append(el("label", box, cap));
    }
}
function installed(r) {
  return usage?.models.some(
    (m) => m.installed && m.provider === "deepinfra" && m.upstream === r.id,
  );
}
function installation(r) {
  return usage?.stale !== false
    ? "LiteLLM: άγνωστο"
    : installed(r)
      ? "✓ LiteLLM"
      : "Εκτός LiteLLM";
}
function matches(r) {
  const scope = $("#installed").value,
    max = $("#ceiling").value;
  return (
    facets.every((id) => !$("#" + id).value || $("#" + id).value === r[id]) &&
    (!scope ||
      (!usage?.stale && usage && installed(r) === (scope === "yes"))) &&
    (!max || (r.cost != null && +r.cost <= +max)) &&
    [...document.querySelectorAll("#caps :checked")].every((c) =>
      r.caps.includes(c.value),
    )
  );
}
$("#facets").oninput = $("#caps").oninput = render;
$("#reset").onclick = () => {
  for (const node of document.querySelectorAll(
    "#explore nav input,#explore nav select",
  ))
    if (node.type === "checkbox") node.checked = false;
    else node.value = "";
  render();
};
for (const b of document.querySelectorAll("#tabs button"))
  b.onclick = () => {
    for (const item of document.querySelectorAll("#tabs button")) {
      item.setAttribute("aria-pressed", item === b);
      $("#" + item.dataset.page).hidden = item !== b;
    }
    $("#period").hidden = b.dataset.page === "explore";
  };
const usd = (v) => (v == null ? "—" : money(v) + " USD");
function cards(values) {
  return el(
    "aside",
    ...Object.entries(values).map(([name, value]) =>
      el("div", el("small", name), value),
    ),
  );
}
function chart(id, title, series) {
  const entries = Object.entries(series),
    known = entries.map(([, m]) => m.spend).filter((v) => v != null),
    peak = known.length ? Math.max(...known) : null,
    step = 600 / entries.length;
  const svg = (tag, attrs) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  };
  const plot = svg("svg", {
    id,
    viewBox: "0 0 600 160",
    role: "img",
    "aria-label": title,
  });
  const legend = el("p", "Μέγιστο · " + (peak == null ? "Άγνωστο" : usd(peak)));
  const details = el(
    "details",
    el("summary", entries[0][0] + " → " + entries.at(-1)[0]),
  );
  entries.forEach(([key, m], i) => {
    const missing = m.spend == null,
      h = missing ? 0 : Math.max(1, (150 * m.spend) / (peak || 1)),
      bar = missing
        ? svg("text", {
            x: (i + 0.5) * step,
            y: 145,
            "text-anchor": "middle",
            fill: "#914300",
            tabindex: 0,
          })
        : svg("rect", {
            x: i * step + step * 0.1,
            y: 155 - h,
            width: step * 0.8,
            height: h,
            rx: Math.min(5, step / 4),
            tabindex: 0,
          });
    if (missing) bar.textContent = "?";
    const text = `${key} · ${missing ? "Άγνωστο" : usd(m.spend)} · ${m.requests} κλήσεις`;
    bar.setAttribute("aria-label", text);
    bar.onfocus =
      bar.onpointerenter =
      bar.onclick =
        () => (legend.textContent = text);
    plot.append(bar);
    details.append(el("p", text));
  });
  return el(
    "article",
    el("h3", title),
    legend,
    plot,
    ...(known.length < entries.length
      ? [el("small", "? Άγνωστο ποσό · εκτός μέγιστου")]
      : []),
    details,
  );
}
function overview() {
  const m = usage.total,
    charts = el(
      "div",
      chart("daily", "Ημερήσια δαπάνη", usage.daily),
      chart("monthly", "Ανά μήνα", usage.monthly),
    );
  charts.className = "charts";
  $("#overview").replaceChildren(
    el("h1", "Χρήση LiteLLM"),
    cards({
      "Καταγεγραμμένη δαπάνη": usd(m.spend),
      Κλήσεις: money(m.requests),
      Αποτυχίες: money(m.failed),
      "Είσοδος / έξοδος": money(m.incoming) + " / " + money(m.outgoing),
    }),
    charts,
    el("h2", "Ανά πάροχο"),
    cards(
      Object.fromEntries(
        Object.entries(usage.providers).map(([k, v]) => [
          k,
          usd(v.spend) + " · " + money(v.requests) + " κλήσεις",
        ]),
      ),
    ),
    el(
      "p",
      "Εντός περιόδου UTC, μαζί με σήμερα. Μόνο διαθέσιμες καταγραφές inference. Η δαπάνη δεν είναι λογαριασμός ή κόστος συνδρομής. — Άγνωστο.",
    ),
  );
}
function routes() {
  const rows = usage.models.filter(
    (m) =>
      (!$("#provider").value || m.provider === $("#provider").value) &&
      (!$("#scope").value || m.installed === ($("#scope").value === "yes")),
  );
  const pair = (m, a, b) => money(m[a]) + " / " + money(m[b]);
  $("#routes").replaceChildren(
    el("h2", rows.length + " διαδρομές"),
    ...rows.map((m) =>
      el(
        "article",
        el(
          "small",
          m.provider +
            " · " +
            (m.installed ? "Ρυθμισμένο" : "Μόνο ιστορικό") +
            " · " +
            (m.mode || "—"),
        ),
        el("h3", m.alias || "—"),
        el("p", m.upstream || "—"),
        cards({
          Δαπάνη: usd(m.spend),
          "Εκτίμηση 30 ημ.": usd(m.projection),
          "Κλήσεις / αποτυχίες": pair(m, "requests", "failed"),
          "Tokens εισ. / εξ.": pair(m, "incoming", "outgoing"),
          "Μέση διάρκεια (ms)": money(m.latency),
          "USD / 1M εισ. / εξ.": pair(m, "input", "output"),
          "Κατάλογος DeepInfra": pair(m, "list_input", "list_output"),
          "Δ ρύθμισης − καταλόγου": pair(m, "delta_input", "delta_output"),
        }),
        el("small", "Τελευταία χρήση UTC · " + (m.last || "—")),
      ),
    ),
  );
}
function saving() {
  const root = $("#saving"),
    src = el("select"),
    dst = el("select"),
    result = el("div"),
    items = usage.savings,
    previous = $("#saving select")?.value,
    prior = $("#saving select:last-of-type")?.value;
  root.replaceChildren(
    el("h1", "Σύγκριση DeepInfra"),
    el(
      "p",
      "Τρέχουσες τιμές chat στον ίδιο όγκο tokens. Συμβατές δηλωμένες δυνατότητες και όριο. Δεν εγγυάται ίδια ποιότητα ή χαμηλότερο λογαριασμό.",
    ),
  );
  if (!items.length)
    return root.append(
      el("article", "Δεν υπάρχουν πρόσφατα, συγκρίσιμα δεδομένα."),
    );
  choices(
    src,
    [...new Set(items.map((i) => i.index))].map((i) => [
      i,
      usage.models[i].alias + " · " + usage.models[i].upstream,
    ]),
  );
  if (items.some((i) => String(i.index) === previous)) src.value = previous;
  dst.onchange = () => {
    const i = items.find(
        (i) => i.index === +src.value && i.target === dst.value,
      ),
      m = usage.models[i.index];
    result.replaceChildren(
      el("p", `${money(m.incoming)} εισ. / ${money(m.outgoing)} εξ.`),
      cards({
        Τρέχον: usd(i.base),
        Εναλλακτικό: usd(i.cost),
        "Διαφορά (+ όφελος)": usd(i.difference),
      }),
    );
  };
  src.onchange = () => {
    choices(
      dst,
      items
        .filter((i) => i.index === +src.value)
        .map((i) => [i.target, i.target]),
    );
    if ([...dst.options].some((o) => o.value === prior)) dst.value = prior;
    dst.onchange();
  };
  src.onchange();
  root.append(el("nav", "Από", src, "Σε", dst), result);
}
async function refreshUsage() {
  const current = ++version;
  const data = await api("usage?days=" + $("#days").value).catch(() => null);
  if (current !== version) return;
  usage = data;
  const missing = "Χωρίς δεδομένα χρήσης · Ο κατάλογος παραμένει διαθέσιμος.";
  $("#fresh").textContent = data?.generated
    ? (data.stale ? "Παλιό στιγμιότυπο · " : "Ενημέρωση · ") +
      date(data.generated)
    : missing;
  if (!data?.total) {
    for (const id of ["overview", "routes", "saving"])
      $("#" + id).replaceChildren(el("p", missing));
  } else {
    choices($("#provider"), [
      ["", "Όλοι"],
      ...[...new Set(data.models.map((m) => m.provider))].map((p) => [p, p]),
    ]);
    overview();
    routes();
    saving();
  }
  render();
}
$("#scope").onchange = $("#provider").onchange = () => {
  if (usage?.total) routes();
};
$("#days").onchange = refreshUsage;
load();
