"use strict";

// Use text nodes for every policy, receipt and compiler error.
function button(text, fn, style = "link") {
  const b = node("button", text, style);
  b.type = "button";
  b.onclick = fn;
  return b;
}

function outcome(event) {
  if (event.failed.length === 1 && event.failed[0] === "REVIEW") return ["Held", "hold"];
  return [event.decision === "allow" ? "Paid" : decisions[event.decision], event.decision];
}

function mark(parent, value, attr) {
  for (const b of el(parent).querySelectorAll("button[data-" + attr + "]")) {
    b.setAttribute("aria-pressed", b.dataset[attr] === value);
  }
}

let preview, selected = -1, compiling = 0, testing = 0;
const pairFields = [el("#west"), el("#east")];

function usePreset(name) {
  const change = phrase => original.replace("exceed $100.00", phrase);
  const more = change("exceed $115.00");
  const pairs = {
    equality: [more, change("be at least $115.00")],
    equivalent: [more, change("be at least $115.01")],
    expiry: [original, original.replace("5 minutes", "299 seconds")],
    cap: [original, original.replace("$500.00", "$499.99")],
    conflict: [original, change("exceed $600.00")]
  };
  [el("#before").value, el("#after").value] = pairs[name];
  mark("#presets", name, "preset");
  draftsOpen(name === "conflict");
  compileBoth();
}

function draftsOpen(open) {
  el("#drafts").hidden = !open;
  el("#edit").textContent = open ? "Close editor" : "Edit policies";
  el("#edit").setAttribute("aria-expanded", open);
}

function invalidate() {
  compiling++;
  testing++;
  preview = null;
  el("#comparison").hidden = true;
  el("#compare-status").className = "";
  el("#compare-status").textContent = "Draft changed. Compile both versions to refresh the results.";
  el("#compare").disabled = false;
  mark("#presets", "", "preset");
}

function sources() {
  return {before: el("#before").value, after: el("#after").value};
}

async function compileBoth() {
  const id = ++compiling;
  testing++;
  const status = el("#compare-status");
  status.textContent = "Compiling both drafts and checking the ledger…";
  status.className = "";
  el("#comparison").hidden = el("#compare").disabled = true;
  try {
    const result = await post("/api/compare", sources());
    if (id !== compiling) return;
    preview = result;
    status.textContent = "";
    drawMap();
    showProbes();
    el("#comparison").hidden = false;
    selectPair(6000, 5500);
  } catch (error) {
    if (id !== compiling) return;
    preview = null;
    draftsOpen(true);
    status.className = "error";
    status.textContent = error.message;
    const field = el(error.message.startsWith("Policy B") ? "#after" : "#before");
    const line = Number(error.message.match(/line (\d+)/)?.[1]);
    if (line) {
      const lines = field.value.split("\n");
      const start = lines.slice(0, line - 1).reduce((sum, s) => sum + s.length + 1, 0);
      field.focus();
      field.setSelectionRange(start, start + (lines[line - 1]?.length || 0));
    }
  } finally {
    if (id === compiling) el("#compare").disabled = false;
  }
}

function drawMap() {
  const map = el("#map"), {grid, outcomes, changed} = preview;
  const changes = new Set(changed);
  el("#change-count").textContent = changed.length + " changed";
  el("#next").hidden = !changed.length;
  map.replaceChildren(node("span", ""));
  el("#denied-key").hidden = true;
  const axis = x => node("span", x === 500 || x % 2000 === 0 ? x / 100 : "");
  for (const value of grid) map.append(axis(value));
  for (const [i, first] of grid.entries()) {
    map.append(axis(first));
    for (const [j, second] of grid.entries()) {
      const index = i * grid.length + j;
      const row = outcomes[0][index];
      const label = changes.has(index) ? "delta" :
        row.some(x => x !== "PAY" && x !== "REVIEW") ? "denied" :
        row.includes("REVIEW") ? "held" : "paid";
      if (label === "denied") el("#denied-key").hidden = false;
      const cell = button("", () => selectPair(first, second), label);
      cell.tabIndex = -1;
      cell.dataset.cell = index;
      cell.title = "$" + first/100 + " + $" + second/100 + " · " +
        outcomes.map(row => row[index].join(", ")).join(" → ");
      cell.setAttribute("aria-label", cell.title);
      map.append(cell);
    }
  }
}

el("#map").onkeydown = e => {
  const size = preview.grid.length;
  const movement = {ArrowUp: -size, ArrowDown: size, ArrowLeft: -1, ArrowRight: 1}[e.key];
  if (!movement) return;
  e.preventDefault();
  const cell = el('[data-cell="' + (Number(e.target.dataset.cell) + movement) + '"]');
  if (cell) { cell.click(); cell.focus(); }
};

function summaryOf(rows) {
  const full = rows.filter(pair => pair.every(v => v === "PAY")).length;
  const denied = rows.filter(pair => pair.some(x => x !== "PAY" && x !== "REVIEW")).length;
  const holds = rows.length - full - denied;
  return full + " paid in full · " + holds + " with a review hold" + (denied ? " · " + denied + " with a hard denial" : "");
}

function paidAmount(bundle) {
  return bundle.payments.reduce((sum, row) => sum + row.amount_cents, 0);
}

function policyCard(bundle, index, changedRule) {
  const p = bundle.artifact;
  const reference = preview.policies[1 - index];
  const card = node("article", "", "policy-card");
  const side = index ? "B" : "A";
  const different = p.controls.filter((c, n) => c.quote !== reference.controls[n].quote);
  const control = different.find(c => c.id === changedRule) || different[0] || p.controls[1];
  const {predicate} = control;
  let name, instruction;
  if (control.id === "REVIEW") {
    const [bound, approval] = predicate.args;
    name = control.quote.trim().replace(/\s+/g, " ").match(/would (.+?),/i)[1];
    instruction = "Auto " + (bound.op === "lte" ? "≤ " : "< ") + bound.value + "¢ · TTL " + approval.ttl_seconds + "s";
  } else if (control.id === "CAP") {
    name = "Cap " + money(predicate.value);
    instruction = "Total ≤ " + predicate.value + "¢";
  } else {
    name = "Original card";
    instruction = "original = true";
  }
  const header = node("div", "", "card-head");
  header.append(node("span", side), node("strong", name));
  const inspectClause = button("Line " + control.line + " · " + instruction, () =>
    inspect("Policy " + side + " · " + control.id, control), "predicate");
  card.append(header, inspectClause);
  for (const e of bundle.events) {
    const [title, cls] = outcome(e);
    const row = node("div", "", "leg");
    row.append(node("span", money(e.amount_cents)), node("strong", title, cls));
    if (e.failed.length) row.title = e.reason;
    if (cls === "deny") row.append(node("small", e.failed.join(" + "), "reasons"));
    card.append(row);
  }
  card.append(node("div", money(paidAmount(bundle)) + " paid", "total-paid"));
  const links = node("div", "", "flex");
  links.append(button("Receipts", () => inspect("Policy " + side + " · pair replay", bundle)),
    button("Save ↓", () => saveJSON(bundle)));
  card.append(links, node("small", summaryOf(preview.outcomes[index])));
  return card;
}

function clearPair() {
  testing++;
  selected = -1;
  el("#pair").replaceChildren();
  el("#finding").replaceChildren();
  el("#selection").textContent = "Test another booking";
  el("#pair-status").textContent = "Enter two amounts between $0.01 and $720.00.";
  for (const b of el("#map").querySelectorAll("[aria-pressed=true]")) {
    b.setAttribute("aria-pressed", "false");
  }
}

async function selectPair(first, second) {
  if (!preview) return;
  const id = ++testing;
  const status = el("#pair-status");
  pairFields.forEach((input, i) => { input.value = [first, second][i] / 100; });
  const x = preview.grid.indexOf(first), y = preview.grid.indexOf(second);
  selected = x < 0 || y < 0 ? -1 : x * preview.grid.length + y;
  el("#map").querySelectorAll("button").forEach((cell, i) => {
    cell.setAttribute("aria-pressed", i === selected);
    cell.tabIndex = i === Math.max(selected, 0) ? 0 : -1;
  });
  el("#selection").textContent = "Requested " + money(first + second);
  status.textContent = "Checking this pair…";
  el("#pair").replaceChildren();
  el("#finding").replaceChildren();
  try {
    const bundles = await post("/api/pair", {...sources(), first, second});
    if (id !== testing) return;
    status.textContent = "";
    const change = bundles[0].events.findIndex((e, i) =>
      e.failed.join() !== bundles[1].events[i].failed.join());
    const clause = change < 0 ? null : bundles[1].artifact.controls.find(c =>
      bundles[0].events[change].failed.includes(c.id) !== bundles[1].events[change].failed.includes(c.id));
    el("#pair").replaceChildren(...bundles.map((bundle, i) => policyCard(bundle, i, clause?.id)));
    const finding = el("#finding");
    if (change === -1) {
      finding.textContent = preview.same_limits ? "Same normalized finance rules. A different sentence can produce the same decisions." :
        "Both versions agree on this pair. See the boundary checks below for differences.";
    } else {
      const reasons = bundles.map(b => b.events[change].failed.join(" + ") || "PAY");
      finding.textContent = (change ? "East" : "West") + " changes from " + reasons.join(" to ") + ". ";
      if (clause) finding.append(button("See line " + clause.line + " ↗", () => inspect("Policy B · " + clause.id, clause)));
    }
    if (selected === -1) finding.append(node("span", " Custom pair outside the grid."));
  } catch (error) {
    if (id === testing) status.textContent = error.message;
  }
}

function showProbes() {
  const list = el("#probes");
  list.replaceChildren();
  if (preview.same_limits) {
    list.append(node("p", "Same cap, review threshold, approval lifetime and destination rule. No separating boundary."));
  }
  for (const probe of preview.probes) {
    const row = node("div", "", "probe");
    row.append(node("strong", probe.rule));
    if (probe.reason) row.append(node("span", probe.reason));
    else {
      const timing = probe.age === null ? "without approval" : "retry after " + probe.age + "s if held";
      row.append(node("span", money(probe.cents) + " · " + timing));
      for (const [i, bundle] of probe.evidence.entries()) {
        const e = bundle.events.at(-1);
        const name = (i ? "B" : "A") + " · " + (e.failed.join(" + ") || "PAY");
        row.append(button(name + " ↗", () => inspect(name, bundle)), button("Save ↓", () => saveJSON(bundle)));
      }
    }
    list.append(row);
  }
}

el("#next").onclick = () => {
  const {changed, grid} = preview;
  const i = changed.find(k => k > selected) ?? changed[0];
  selectPair(grid[Math.floor(i / grid.length)], grid[i % grid.length]);
};
el("#report").onclick = () => saveJSON(preview, "policy-comparison");
el("#edit").onclick = () => draftsOpen(el("#drafts").hidden);
el("#drafts").oninput = invalidate;
el("#drafts").onsubmit = e => { e.preventDefault(); compileBoth(); };
el("#swap").onclick = () => {
  const {before, after} = sources();
  el("#before").value = after;
  el("#after").value = before;
  invalidate();
  compileBoth();
};
for (const b of document.querySelectorAll("[data-preset]")) b.onclick = () => usePreset(b.dataset.preset);
for (const field of pairFields) {
  field.required = true;
  field.oninput = clearPair;
  field.onkeydown = e => { if (e.key === "Enter") el("#run-pair").click(); };
}
el("#run-pair").onclick = () => {
  if (pairFields.every(f => f.reportValidity())) selectPair(...pairFields.map(f => Math.round(f.valueAsNumber * 100)));
};

// Every operator choice is replayed from scratch against a fixed synthetic booking.
let exerciseId = 0, situation = "storm";
async function exercise(step = 0, age = 30, receipt = "") {
  const id = ++exerciseId;
  mark("#situations", situation, "case");
  const status = el("#review-status");
  el("#session").hidden = true;
  status.textContent = "Running the exercise…";
  try {
    const bundle = await post("/api/rehearse", {case:situation, step, age, receipt});
    if (id !== exerciseId) return;
    el("#session").hidden = false;
    status.textContent = "";
    const last = bundle.events.at(-1);
    const racing = situation === "race", cap = situation === "cap";
    el("#booking").textContent = "Booking " + last.order + " · " + last.destination;
    el("#rule").onclick = () => inspect("Shipped policy", bundle.artifact);
    el("#ledger-value").textContent = money(paidAmount(bundle));
    el("#save-review").onclick = () => saveJSON(bundle);
    const actions = el("#actions");
    actions.replaceChildren();
    const next = (label, fn, cls = "primary") => actions.append(button(label, fn, cls));
    let title, text;
    if (racing) {
      title = "One payment. One hold.";
      text = "Both desks started together. " + bundle.events[0].agent.toUpperCase() +
        " committed first. The other desk saw that payment inside its own transaction and stopped at the review threshold.";
      next("Race again", () => exercise());
    } else if (step === 0) {
      title = "Approve " + money(last.amount_cents) + "?";
      text = (cap ? "West requests a group fare refund." : "West paid $60. East requests $55 for the cancelled return.") +
        " This would bring the booking to " + money(last.before_cents + last.amount_cents) + ". Check the exact receipt before approving.";
      next("Approve receipt " + number(last.seq), () => exercise(1, 30, last.hash));
      next("Inspect hold", () => inspect("Held request", last), "secondary");
    } else if (step === 1) {
      title = "Approved. No money moved.";
      text = cap ? "Another desk will pay a $25 seat fee before the retry. Does a fresh approval override the cap?" :
        "Only an exact retry can use the approval. Test the last valid second or wait until the grant expires.";
      next(cap ? "Post fee & retry at 30s" : "Retry at 30s", () => exercise(2, 30, receipt));
      if (!cap) for (const t of [299, 300]) next("At " + t + "s", () => exercise(2, t, receipt), "secondary");
    } else {
      title = last.decision === "allow" ? "Both legs paid once." : ({
        REVIEW: "The approval expired.", CAP: "Even an approval has limits.", DUPLICATE: "No second payment."
      })[last.failed[0]];
      text = cap ? "At 30 seconds the approval is still fresh. The $480 retry would now bring the total to $505, over the $500 cap." :
        step === 3 ? "The original request ID has already been paid. Only two credits appear in the ledger." :
        age === 300 ? "The rule requires an age below 300 seconds. The return needs fresh approval." :
        "The approval was consumed at " + age + " seconds. Try the same request ID again.";
      if (last.decision === "allow") next("Repeat request", () => exercise(3, age, receipt));
      else next("Start again", () => exercise());
    }
    el("#review-title").textContent = title;
    el("#review-text").textContent = text;
    const steps = el("#steps");
    steps.replaceChildren();
    for (const e of bundle.events) {
      const [label, cls] = outcome(e);
      const row = button("", () => inspect("Receipt " + number(e.seq), e), "step");
      const actor = e.action === "approve" ? "Supervisor" : e.agent === "west" ? "West" : "East";
      const title = node("span", actor + " · " + money(e.amount_cents));
      title.append(node("small", (e.failed.join(" + ") || (e.ref ? "Approval" : "Payment")) + " · " + e.at + "s"));
      row.append(node("span", number(e.seq)), title, node("strong", label, cls), node("span", "↗"));
      steps.append(row);
    }
    el("#verified").textContent = "Replay verified · " + bundle.payments.length + (bundle.payments.length === 1 ? " payment row · " : " payment rows · ") + bundle.head.slice(0, 12);
  } catch (error) { if (id === exerciseId) status.textContent = error.message; }
}

el("#restart").onclick = () => exercise();
for (const b of document.querySelectorAll("[data-case]")) {
  b.onclick = () => { situation = b.dataset.case; exercise(); };
}

function route() {
  const hash = location.hash.slice(1);
  const mode = Object.hasOwn(cases, hash) ? "casework" : hash === "review" ? "review" : "impact";
  for (const section of document.querySelectorAll(".mode")) section.hidden = section.id !== mode;
  for (const a of el("#modes").children) {
    if (a.hash === "#" + (mode === "casework" ? "storm" : mode)) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  window.scrollTo(0, 0);
  if (mode === "casework") replay();
  if (mode === "review" && !exerciseId) exercise();
  if (mode === "impact" && !compiling) usePreset("equality");
}

for (const [i, slot] of document.querySelectorAll(".art").entries()) {
  const train = el("#casework .train").cloneNode(true);
  train.querySelector("pattern").id = "windows-" + i;
  train.querySelector('[fill="url(#windows)"]').setAttribute("fill", "url(#windows-" + i + ")");
  slot.append(train);
}
api("/api/source").then(({source}) => {
  original = source;
  setSource(source);
  route();
  window.addEventListener("hashchange", route);
}).catch(error => { el("#offline").textContent = "Could not open the lab. " + error.message; });
