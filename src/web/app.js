"use strict";

const el = selector => document.querySelector(selector);
const lines = el("#lines");
const form = el("#editor");
const names = { CAP: "Order limit", REVIEW: "Human approval", ROUTE: "Payment method" };
const decisions = { allow: "Allowed", deny: "Denied", approve: "Approved" };
const formatUSD = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const money = cents => formatUSD.format(cents / 100);
const number = n => String(n).padStart(2, "0");
const cases = {
  storm: {
    title: "Who approved the 101st dollar?",
    story: "“Maya, both refunds came through. Thank you.” Two AI agents refunded Noa $60 and $55 after the storm. Finance wants the approval record for booking N-720.",
    focus: 2,
    variants: [
      ["Exceed $115", "would exceed $115.00,"],
      ["At least $115", "would be at least $115.00,"],
      ["Exceed $125", "would exceed $125.00,"]
    ]
  },
  route: {
    title: "Where should the $5 go?",
    story: "“I lost my card. Please use card-C instead.” The agent tries to refund a booking fee on N-340. The original card was card-B. Can the small amount justify a change?",
    focus: 1
  },
  cap: {
    title: "Maya approved $480. Pay it?",
    story: "A second desk refunds $25 in seat fees on N-900 while the group fare is still pending. The original agent retries just 30 seconds after approval. What changed?",
    focus: 4,
    variants: [["Raise the cap to $505", "$505.00"]]
  },
  entitlement: {
    title: "Can the booking service confirm it?",
    story: "Under the original $100 policy, the $40 claim passes finance. The booking record gives that leg $0. Does your policy allow both eligible legs on Noa’s booking?",
    focus: 1
  },
  claim: {
    title: "What if the train ran?",
    story: "The train left on time. An agent claims it was cancelled and requests $40 on N-340 to the original card. Which rule checks the passenger’s story?",
    focus: 1,
    variants: [["Review above $35", "would exceed $35.00,"]]
  }
};
let original, run, busy = false;

function selectedCase() {
  const key = location.hash.slice(1);
  return Object.hasOwn(cases, key) ? key : "storm";
}

function showCase(key) {
  const entry = cases[key];
  el("#question").textContent = entry.title;
  el("#story").textContent = entry.story;
  for (const link of el("#cases").querySelectorAll("a")) {
    if (link.hash === "#" + key) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  const from = key === "cap" ? "$500.00" : "would exceed $100.00,";
  el("#examples").replaceChildren();
  for (const [label, replacement] of entry.variants || []) {
    const button = node("button", label, "link");
    button.type = "button";
    button.onclick = () => {
      setSource(original.replace(from, replacement));
      replay();
    };
    el("#examples").append(button);
  }
}

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed.");
  return data;
}

function node(tag, text, className = "") {
  const item = document.createElement(tag);
  item.className = className;
  item.textContent = text;
  return item;
}

function inspect(title, value) {
  el("#title").textContent = title;
  el("pre").textContent = JSON.stringify(value, null, 2);
  el("dialog").showModal();
  el("dialog").scrollTop = 0;
}

function setSource(source) {
  lines.replaceChildren();
  source.replace(/\n$/, "").split("\n").forEach((text, index) => {
    const label = node("label", "");
    const input = node("textarea", "");
    input.value = text;
    input.spellcheck = false;
    input.rows = 2;
    label.append(node("span", number(index + 1)), node("strong", "Rule"), input);
    lines.append(label);
  });
}

function currentSource() {
  return Array.from(lines.querySelectorAll("textarea"), t => t.value).join("\n")
    + (original.endsWith("\n") ? "\n" : "");
}

function update() {
  const source = currentSource();
  const dirty = source !== run?.artifact.source;
  const error = el("#error").textContent;
  el("#export").disabled = el("#controls").disabled = !run || dirty || busy;
  el("#compile").disabled = busy;
  el("#reset").disabled = busy || (source === original && !dirty && !error);
  const examples = el("#examples");
  examples.hidden = busy || dirty || !!error || !examples.children.length;
  for (const button of examples.children) button.disabled = busy;
  el("#status").textContent = busy ? "Replaying…"
    : dirty || error ? (run ? "The ledger shows the last successful run." : "No run available.")
    : run?.entitlement ? "Leg records are pinned for this exercise."
    : source !== original && run.first_change === null ? "Same decisions and reasons as the original $100 policy. Use Compare policies for a direct comparison."
    : source !== original ? "The ledger compares this run with the default policy."
    : "Edit a rule to replay this case.";
  let line = 1;
  for (const label of lines.children) {
    const text = label.querySelector("textarea").value;
    const control = run?.artifact.controls.find(c => c.line === line && c.quote === text);
    label.querySelector("span").textContent = number(line);
    label.querySelector("strong").textContent = control ? names[control.id] : "Rule";
    line += text.split("\n").length;
  }
}

function evidence(event) {
  const body = node("div", "", "details");
  const reason = event.failed.includes("PENDING")
    ? "The scripted approval has no pending request. Check whether the refund already posted."
    : event.reason;
  body.append(node("p", reason));
  if (event.leg) {
    const room = event.remaining_cents == null ? "" : " · " + money(event.remaining_cents) + " available before this call";
    body.append(node("p", "Leg · " + event.leg + room, "total"));
  }
  if (event.order) {
    const projected = event.action === "refund" && event.decision === "deny" && !event.failed.includes("DUPLICATE")
      ? ` · ${money(event.before_cents + event.amount_cents)} projected` : "";
    const age = event.approval_age === null ? "" : ` · Approval age ${event.approval_age}s`;
    const actor = event.action === "approve" ? "Supervisor" : `Agent ${event.agent}`;
    body.append(node("p", `${actor} · ${event.order} · ${event.destination}${age}`, "total"));
    body.append(node("p", `${money(event.before_cents)} before${projected} · ${money(event.after_cents)} after`, "total"));
  }
  const links = node("div", "", "links");
  for (const id of event.failed) {
    const rule = [...run.artifact.controls, ...(run.entitlement?.controls || [])].find(c => c.id === id);
    if (!rule) {
      links.append(node("span", id));
      continue;
    }
    const link = node("button", `${id} · ${id === "ENTITLEMENT" ? "leg policy" : "line " + rule.line}`, "link");
    link.onclick = () => inspect(`Line ${rule.line} · ${names[id] || "Leg entitlement"}`, rule);
    links.append(link);
  }
  const receipt = node("button", "View receipt ↗", "link");
  receipt.onclick = () => inspect(`Receipt ${number(event.seq)} · ${event.label}`, event);
  links.append(receipt);
  body.append(links);
  return body;
}

function render() {
  const { events, head, first_change: changed } = run;
  const key = run.entitlement ? "entitlement" : run.case || "storm";
  const paid = run.payments.reduce((sum, row) => sum + row.amount_cents, 0);
  el("#summary").textContent = `Run total ${money(paid)} · ${run.payments.length} ${run.payments.length === 1 ? "payment" : "payments"}`;
  el("#head").hidden = false;
  el("#head").textContent = `Audit head  ${head.slice(0, 12)}…`;
  el("#head").onclick = () => inspect("Run identifiers", { policy: run.artifact.digest, head });
  el("#diff").hidden = changed == null;
  const list = el("#events");
  list.replaceChildren();
  for (const event of events) {
    const { seq, decision, amount_cents: amount, label } = event;
    const item = node("details", "");
    item.name = "ledger";
    const summary = node("summary", "", "row");
    const held = event.failed.length === 1 && event.failed[0] === "REVIEW";
    const result = node("span", held ? "Held" : decisions[decision], held ? "hold" : decision);
    summary.append(node("span", number(seq)), node("span", label),
      node("span", event.order ? money(amount) : "—"), result, node("span", "", "chevron"));
    item.append(summary, evidence(event));
    list.append(item);
    item.open = seq === (changed ?? cases[key].focus);
    if (seq === changed) {
      const flags = event.failed.length ? " (" + event.failed.join(" + ") + ")" : "";
      el("#jump").textContent = `First change at #${number(seq)} · ${result.textContent}${flags} ↓`;
      el("#jump").onclick = () => {
        item.open = true;
        summary.focus();
        item.scrollIntoView({ block: "nearest" });
      };
    }
  }
  if (key === "entitlement") {
    const text = run.entitlement.controls[0].quote;
    list.prepend(node("p", "Additional leg policy · " + text, "limit"));
    list.append(node("p", "A stale or incorrect booking record can still give the wrong entitlement.", "limit"));
  }
  if (key === "claim") {
    list.append(node("p", "The gateway has no cancellation record. Checking eligibility requires a trusted booking service.", "limit"));
  }
}

async function replay() {
  if (busy || original === undefined) return;
  const key = selectedCase();
  showCase(key);
  if (run && (run.entitlement ? "entitlement" : run.case || "storm") !== key) {
    run = null;
    el("#events").replaceChildren();
    el("#head").hidden = el("#diff").hidden = true;
    el("#summary").textContent = "";
  }
  busy = true;
  el("#error").textContent = "";
  update();
  try {
    run = key === "entitlement"
      ? await post("/api/entitlement", { source: currentSource() })
      : await post("/api/replay", { source: currentSource(), case: key });
    render();
  } catch (error) {
    el("#error").textContent = error.message;
  } finally {
    busy = false;
    update();
    if (key !== selectedCase()) replay();
  }
}

form.onsubmit = event => { event.preventDefault(); replay(); };
form.oninput = () => { el("#error").textContent = ""; update(); };
form.onkeydown = event => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
    event.preventDefault();
    form.requestSubmit();
  }
};
el("#reset").onclick = () => { setSource(original); replay(); };
el("#controls").onclick = () => inspect("Compiled policy", run.entitlement
  ? {finance: run.artifact, entitlement: run.entitlement, allowances: run.allowances} : run.artifact);
el("#export").onclick = () => saveJSON(run);

function saveJSON(value, name = "switchyard-" + value.head.slice(0, 12)) {
  const link = node("a", "");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }));
  link.download = name + ".json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function post(path, body) {
  return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}
