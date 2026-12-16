"use strict";

// The portable file contains audited runs. The live page talks only to the bounded lab.
const $ = id => document.getElementById(id);
const recorded = $("captured") && JSON.parse($("captured").textContent);
const titles = ["Refund policy", "Incident", "Compiler", "Your decision", "Approval", "Retry",
  "Duplicate", "Policy vote", "Decision map", "Expiry test", "False claim", "Eligibility", "Results", "Audit trail"];
const pad = n => String(n).padStart(2, "0");
const usd = cents => "$" + (cents / 100).toFixed(cents % 100 ? 2 : 0);
const esc = value => String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
const total = bundle => bundle.payments.reduce((sum, p) => sum + p.amount_cents, 0);
const label = text => `<div class="label">${text}</div>`;
const time = seconds => pad(Math.floor(seconds / 60)) + ":" + pad(seconds % 60);
let cue = 0, busy = false, declined = false, alternate = false, vote = "", current = null;
let audio = null, timer = 0, timerStart, flashes, taps = 0;
const data = {};
$("mode").textContent = recorded ? "Recorded replay" : "Live simulation";
for (let i = 0; i < titles.length; i++) $("route").append(document.createElement("i"));

function announce(message) {
  clearTimeout(flashes);
  $("notice").textContent = message;
  if (message) flashes = setTimeout(() => announce(""), 4800);
}

function ring(notes) {
  if (!audio) return;
  const start = audio.currentTime;
  notes.forEach((pitch, i) => {
    const note = audio.createOscillator(), gain = audio.createGain();
    note.type = "sine";
    note.frequency.value = pitch;
    const t = start + i * 0.14;
    gain.gain.setValueAtTime(0, t);
    gain.gain.linearRampToValueAtTime(0.075, t + 0.012);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.62);
    note.connect(gain).connect(audio.destination);
    note.start(t);
    note.stop(t + 0.65);
  });
}

function sound() {
  if (audio) {
    audio.close();
    audio = null;
  } else {
    try {
      audio = new AudioContext();
      ring([440, 554.37, 659.25, 880]);
    } catch {
      announce("Sound unavailable. The show works silently.");
    }
  }
  $("audio").textContent = audio ? "Sound on" : "Sound off";
  $("audio").setAttribute("aria-pressed", String(!!audio));
}

function clock() {
  if (timer) {
    clearInterval(timer);
    timer = 0;
    $("timer").hidden = true;
    return;
  }
  timerStart = performance.now();
  const tick = () => {
    const elapsed = Math.floor((performance.now() - timerStart) / 1000);
    $("timer").textContent = (elapsed > 280 ? "+" : "") + time(Math.abs(280 - elapsed));
    $("timer").classList.toggle("late", elapsed >= 280);
  };
  tick();
  $("timer").hidden = false;
  timer = setInterval(tick, 250);
}

async function run(id, route, args) {
  if (recorded) return recorded[id];
  const abort = new AbortController();
  const timeout = setTimeout(() => abort.abort(), 11000);
  try {
    const res = await fetch("/api/" + route, {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(args), signal: abort.signal
    });
    if (!res.ok) throw new Error("Lab unavailable");
    return await res.json();
  } finally {
    clearTimeout(timeout);
  }
}

// A held receipt is the only input the supervisor can approve. No durable operator endpoint.
async function prepare(n) {
  if (n === 3 || n === 4) {
    const held = await run("4", "rehearse", {case:"storm", step:0, age:30, receipt:""});
    const review = held.artifact.controls.find(c => c.id === "REVIEW");
    if (review.predicate.args[0].value !== 10000 || review.predicate.args[0].op !== "lte" ||
        review.predicate.args[1].ttl_seconds !== 300 || held.events[1].failed.join() !== "REVIEW") {
      throw new Error("Unexpected stage policy");
    }
    data[4] = held;
    declined = alternate = false;
    return held;
  }
  if (n >= 5 && n <= 7) {
    const receipt = data[4].head;
    const bundle = await run(n, "rehearse", {case:"storm", step:n-4, age:30, receipt});
    if (bundle.events[2].ref !== receipt || bundle.events[2].decision !== "approve" ||
        (n > 5 && bundle.events[3].decision !== "allow") ||
        (n === 7 && !bundle.events[4].failed.includes("DUPLICATE"))) {
      throw new Error("Receipt mismatch");
    }
    data[n] = bundle;
    return bundle;
  }
  if (n === 14) return data[7];
  if (n === 8) vote = "";
  if (n >= 9 && n <= 12) {
    const source = data[4].artifact.source;
    if (n === 9) {
      const before = source.replace("exceed $100.00", "exceed $115.00");
      const after = source.replace("exceed $100.00", "be at least $115.00");
      return run(n, "compare", {before, after});
    }
    if (n === 10) return run(n, "compare", {before:source, after:source.replace("5 minutes", "299 seconds")});
    if (n === 11) return run(n, "replay", {case:"claim", source});
    return run(n, "entitlement", {source});
  }
  return null;
}

function ledger(bundle) {
  const rows = bundle.events.map(e => {
    const name = ["West desk", "East desk", "Approval", "Exact retry", "Same ID"][e.seq-1];
    const [status, paint] = e.decision === "allow" ? [usd(e.amount_cents) + " paid", "good"] :
      e.decision === "approve" ? ["Granted", "blue"] : e.failed.includes("REVIEW") ?
        ["$55 held", "wait"] : ["Blocked", "bad"];
    return `<div class="entry"><code>${pad(e.seq)}</code><span>${name}</span><strong class="${paint}">${status}</strong></div>`;
  }).join("");
  return `<section class="paper">${label("N-720 &nbsp; · &nbsp; Noa &nbsp; / &nbsp; card-A")}
    ${rows}<div class="balance"><span>Paid so far</span><b>${usd(total(bundle))}</b></div></section>`;
}

function transaction(n, b) {
  const age = b.events[3]?.approval_age;
  const [eyebrow, headline, body] = {
    4: ["Supervisor decision", declined ? "The $55 stays on hold." : "Approve the $55 return?",
      declined ? "No approval recorded. Try the other outcome in a fresh simulation." :
      "Receipt 02 would bring this booking to $115."],
    5: [alternate ? "Alternative run · approved" : "Receipt 02 approved", "How much just moved?",
      "The approval is tied to this request. The east desk still has to retry."],
    6: ["Simulated time &nbsp; + " + age + " s", "The retry pays once.",
      "The same agent resubmits the same $55 request. The gateway checks the balance again."],
    7: ["Duplicate request", "A second retry is blocked.",
      "The request ID was already paid. Two credits appear on Noa’s statement."]
  }[n];
  const controls = n === 4 ? `<div class="choice">
    <button id="approve">${declined ? "Try approval" : "Approve"} <kbd>J</kbd></button>
    ${declined ? "" : '<button id="hold">Keep on hold <kbd>N</kbd></button>'}</div>` :
    n === 5 ? `<div class="grant">One use &nbsp; · &nbsp; expires at 300 s</div>` :
    n === 6 ? `<div class="grant">Approval used &nbsp; · &nbsp; ${age} s</div>` :
    `<div class="grant bad">DUPLICATE</div>`;
  return `<div class="split"><div>${label(eyebrow)}<h1>${headline}</h1><p>${body}</p>${controls}</div>${ledger(b)}</div>`;
}

function mapScene(b) {
  const length = b.grid.length, count = b.outcomes[0].length;
  const changed = new Set(b.changed);
  const cells = b.outcomes[0].map((row, i) => {
    const cls = changed.has(i) ? "changed" : row.includes("REVIEW") ? "held" : "paid";
    const pair = usd(b.grid[Math.floor(i/length)]) + " + " + usd(b.grid[i%length]);
    return `<button class="${cls}" data-i="${i}" title="${pair}" aria-label="${pair}" tabindex="-1"></button>`;
  }).join("");
  return `<div class="split mapScene"><div>
    ${label("Two agents &nbsp; / &nbsp; no approval")}
    <h1><em>${changed.size}</em> of ${count} pairs change.</h1>
    <p id="pair"></p><div id="sides"></div>
    <small>${vote ? "Your vote &nbsp; " + vote + " &nbsp; · &nbsp; " : ""}Select a square to test another pair.</small>
    </div><div class="chart">
      <div class="axis">East &nbsp; $5 → $100</div>
      <div class="yaxis axis">West &nbsp; $5 → $100</div>
      <div id="cells" role="group" aria-label="Refund pairs">${cells}</div>
      <div class="legend"><span>Paid</span><span>Held</span><span>Changed</span></div>
    </div></div>`;
}

function highlight(i, focus=false) {
  const b = current, grid = b.grid;
  const first = grid[Math.floor(i/grid.length)], second = grid[i%grid.length];
  const cells = $("cells").children;
  if (!cells[i]) return;
  const prior = $("cells").querySelector('[tabindex="0"]');
  if (prior) prior.tabIndex = -1;
  cells[i].tabIndex = 0;
  if (focus) cells[i].focus();
  $("pair").textContent = usd(first) + " + " + usd(second) + " = " + usd(first + second);
  $("sides").innerHTML = b.outcomes.map((rows, side) => {
    const words = side ? "At least" : "Exceed";
    const paid = rows[i].every(v => v === "PAY");
    return `<div class="between"><span>${side ? "B" : "A"} &nbsp; ${words} $115</span>
      <b class="${paid ? "good" : "wait"}">${paid ? "Pay both" : "Hold " + usd(second)}</b></div>`;
  }).join("");
}

function view(n, b) {
  switch (n) {
    case 1: return `<div class="opening">
      ${label("Northline Rail &nbsp; / &nbsp; Finance policy")}
      <h1>Refunds above <em>$100</em> per booking require human approval.</h1>
      <img class="panorama" src="/northline.jpg" alt="Northline train crossing the river at dusk">
      </div>`;
    case 2: return `<div class="center reveal">${label("Booking N-720 &nbsp; / &nbsp; West $60 + East $55")}
      <h1>$115</h1><strong>No approval recorded.</strong></div>`;
    case 3: {
      const rule = b.artifact.controls.find(c => c.id === "REVIEW");
      const [amount, grant] = rule.predicate.args;
      return `<div class="compiler">${label("Policy compiler &nbsp; / &nbsp; Line " + rule.line)}
        <h1>Who approved the <em>101st dollar?</em></h1>
        <blockquote>“${esc(rule.quote)}”</blockquote>
        <div class="code"><code>projected_cents ≤ ${amount.value}</code><b>or</b>
        <code>matching approval age &lt; ${grant.ttl_seconds}s</code></div>
        <p>Both desks share one balance. SQLite checks it in the payment transaction.</p></div>`;
    }
    case 4: case 5: case 6: case 7: return transaction(n,b);
    case 8: return `<div>${label("Finance proposes a new limit &nbsp; / &nbsp; N-720")}
      <h1>Which wording holds <em>exactly $115?</em></h1>
      <div class="twins votes">
      <button id="a"><span>A</span>Refunds that <strong>exceed $115</strong></button>
      <button id="b"><span>B</span>Refunds of <strong>at least $115</strong></button>
      </div><p>Choose a policy or press the right arrow to reveal both outcomes.</p></div>`;
    case 9: return mapScene(b);
    case 10: {
      const probe = b.probes.find(p => p.rule === "EXPIRY");
      const cards = probe.evidence.map(x => {
        const limit = x.artifact.controls.find(c => c.id === "REVIEW").predicate.args[1].ttl_seconds;
        const paid = x.events.at(-1).decision === "allow";
        return `<article>${label("Approval window &nbsp; " + limit + " s")}
          <strong class="${paid ? "good" : "bad"}">${paid ? "Paid" : "Expired"}</strong>
          <code>${probe.age} ${paid ? "&lt;" : "≥"} ${limit} seconds</code></article>`;
      }).join("");
      return `<div>${label("Booking N-901 &nbsp; / &nbsp; " + usd(probe.cents) + " approved")}
        <h1>Retry at <em>${probe.age} seconds.</em></h1>
        <div class="twins">${cards}</div>
        <p>${b.changed.length} of ${b.outcomes[0].length} pairs change on the grid. Those trials have no approval to expire.</p></div>`;
    }
    case 11: return `<div class="split claim"><div>
      ${label("Booking N-340 &nbsp; / &nbsp; Original card")}
      <h1>The train ran.</h1><p>An agent reports a cancellation. The request meets all three finance rules.</p></div>
      <div class="credit"><img src="/card-b.jpg" alt="Original payment card B">
      <strong>${usd(total(b))} paid</strong></div></div>`;
    case 12: {
      const blocked = b.events[0];
      return `<div>${label("Booking service &nbsp; / &nbsp; Authorized amount per leg")}
        <h1>Who is owed a refund?</h1>
        <div class="twins">
          <article>${label("N-340 &nbsp; / &nbsp; " + usd(blocked.remaining_cents) + " authorized")}
          <strong class="bad">${usd(blocked.amount_cents)} denied</strong>
          <code>${esc(blocked.failed.join(" + "))}</code></article>
          <article>${label("N-720 &nbsp; / &nbsp; $60 + $55 authorized")}
          <strong class="good">${usd(total(b))} paid</strong><code>After review</code></article>
        </div><p>The booking record is simulated. A stale allowance can still be wrong.</p></div>`;
    }
    case 13: return `<div class="results">${label("Offline benchmark &nbsp; / &nbsp; Synthetic bookings")}
      <h1>Did the gateway get it right?</h1>
      <div class="numbers">
        <div><b>210<small>/210</small></b>Required reviews caught</div>
        <div><b>190<small>/190</small></b>Routine refunds allowed</div>
        <div><b>194,400</b>Predicate checks matched</div>
      </div>
      <p>400 pairs at $100 &nbsp; · &nbsp; Separate language test on 3,240 generated policies</p>
      <code>python3 -m experiments.scenarios.judge</code></div>`;
    case 14: return `<div class="final">${label("N-720 &nbsp; / &nbsp; Noa’s bank statement")}
      <h1>Who approved the <em>101st dollar?</em></h1>
      <div class="twins">
        <article>${label("Original incident")}<strong>$60 + $55 = $115</strong><p>No approval on record.</p></article>
        <article>${label(alternate ? "Switchyard · alternative run" : "Switchyard")}
          <strong>${b.payments.map(p => usd(p.amount_cents)).join(" + ")} = ${usd(total(b))}</strong>
          <p>Hold → approval → payment</p></article>
      </div>
      <div class="quote"><img src="/maya.jpg" alt="">The receipts show when approval happened. The reviewer’s identity is simulated.</div></div>`;
  }
}

function render() {
  document.body.dataset.cue = String(cue);
  document.body.classList.toggle("dark", [2,13,14].includes(cue));
  $("brand").textContent = cue < 3 ? "Northline Rail" : "Switchyard";
  $("scene").innerHTML = view(cue,current);
  $("cue").textContent = pad(cue) + " / 14";
  $("chapter").textContent = titles[cue-1];
  $("prev").disabled = cue === 1;
  $("evidence").hidden = !current;
  $("next").hidden = cue === 4;
  $("next").textContent = ({5:"Retry →",6:"Repeat →",8:"Reveal →",14:"Restart"})[cue] || "Next →";
  Array.from($("route").children).forEach((dot,i) => {
    dot.className = i === cue-1 ? "here" : i < cue-1 ? "past" : "";
  });
  if (cue === 4) {
    $("approve").onclick = approve;
    if ($("hold")) $("hold").onclick = defer;
  }
  if (cue === 8) {
    $("a").onclick = () => choose("A");
    $("b").onclick = () => choose("B");
  }
  if (cue === 9) {
    highlight(current.grid.indexOf(6000) * current.grid.length + current.grid.indexOf(5500));
    $("cells").onclick = event => {
      if (event.target.dataset.i !== undefined) highlight(+event.target.dataset.i);
    };
    $("cells").onkeydown = event => {
      const jump = {ArrowUp:-20, ArrowDown:20, ArrowLeft:-1, ArrowRight:1}[event.key];
      if (!jump) return;
      event.preventDefault();
      event.stopPropagation();
      highlight(+event.target.dataset.i + jump,true);
    };
    // Pointer selection must leave the presenter's arrow keys available.
    $("cells").onpointerdown = e => e.preventDefault();
  }
  window.scrollTo(0,0);
}

async function go(n, authorized=false) {
  if (busy || n < 1 || n > 14 || (cue === 4 && n === 5 && !authorized)) return;
  busy = true;
  announce("");
  const hint = setTimeout(() => announce("Checking the local ledger…"), 400);
  try {
    const next = await prepare(n);
    clearTimeout(hint);
    announce("");
    current = next;
    cue = n;
    render();
    if (cue === 5 || cue === 6) ring([523.25,783.99]);
    if ([2,7,12].includes(cue)) ring([293.66,196]);
    if (cue === 14) ring([440,554.37,659.25,880]);
  } catch (err) {
    clearTimeout(hint);
    console.error(err);
    announce("Check the lab and try again, or open Play-Offline.html.");
  } finally {
    busy = false;
  }
}

function advance() {
  if (cue === 4) {
    announce("Use J to approve or N to keep the refund on hold.");
    return;
  }
  if (cue === 14) return restart();
  go(cue+1);
}
function approve() {
  if (cue !== 4 || busy) return;
  alternate = declined;
  go(5,true);
}
function defer() {
  if (cue !== 4 || busy || declined) return;
  declined = true;
  announce("");
  render();
  ring([392,329.63]);
}
function choose(choice) {
  if (cue === 8 && !busy) {
    vote = choice;
    go(9);
  }
}

function dialog(title, html) {
  $("heading").textContent = title;
  $("inside").innerHTML = html;
  $("panel").showModal();
  $("panel").scrollTop = 0;
}

function help() {
  if (busy) return;
  taps = 0;
  dialog("Rehearsal controls", `<p>← / → &nbsp; Back and next &nbsp; · &nbsp; A / B &nbsp; Policy vote</p>
    <p>J &nbsp; Approve on cue 04 &nbsp; · &nbsp; N &nbsp; Leave on hold</p>
    <p>I &nbsp; Inspect evidence &nbsp; · &nbsp; S &nbsp; Sound &nbsp; · &nbsp; F &nbsp; Full screen</p>
    <p>T &nbsp; 4:40 rehearsal countdown &nbsp; · &nbsp; R &nbsp; Restart</p>
    <button id="watch">Toggle rehearsal timer</button>
    <h3>Test the judge’s button here</h3>
    <p id="test" role="status">Press J or the USB button. No approval will be sent.</p>
    <small>Each step is a synthetic ${recorded ? "recorded replay" : "exercise on a fresh SQLite ledger"}. Going back replays earlier steps. No staff identity is verified.</small>`);
  $("watch").onclick = () => { clock(); $("panel").close(); };
}
function restart() {
  if (busy) return;
  dialog("Restart the show?", '<p>Return to cue 01 and clear the rehearsal.</p><button id="confirm">Restart</button>');
  $("confirm").onclick = () => {
    $("panel").close();
    if (timer) clock();
    for (const k of Object.keys(data)) delete data[k];
    vote = "";
    alternate = declined = false;
    go(1);
  };
}

function evidence() {
  if (busy || !current) return;
  const bundle = current;
  dialog("Evidence · " + pad(cue), `<p class="mono">${esc(bundle.head)}</p>
    <button id="download">Save JSON ↓</button><pre id="json"></pre>`);
  $("json").textContent = JSON.stringify(bundle,null,2);
  $("download").onclick = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([$("json").textContent], {type:"application/json"}));
    a.download = "switchyard-" + pad(cue) + "-" + bundle.head.slice(0,12) + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
  };
}
async function fullscreen() {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch { announce("Use your browser’s full screen command."); }
}
$("close").onclick = () => $("panel").close();
$("audio").onclick = sound;
$("timer").onclick = clock;
$("full").onclick = fullscreen;
$("help").onclick = help;
$("evidence").onclick = evidence;
$("prev").onclick = () => go(cue-1);
$("next").onclick = advance;
window.addEventListener("keydown", e => {
  if (e.ctrlKey || e.metaKey || e.altKey || e.repeat || e.isComposing) return;
  const action = e.code === "KeyJ" || e.key.toLowerCase() === "j";
  if ($("panel").open) {
    if (action && $("test")) {
      e.preventDefault();
      $("test").textContent = "Button detected · " + ++taps + " · No approval sent.";
      ring([659.25]);
    }
    return;
  }
  if (busy) return;
  const fn = {
    ArrowRight:advance, PageDown:advance, ArrowLeft:() => go(cue-1), PageUp:() => go(cue-1),
    KeyN:defer, KeyS:sound, KeyF:fullscreen, KeyT:clock, KeyI:evidence, KeyR:restart,
    KeyA:() => choose("A"), KeyB:() => choose("B"), Slash:help
  }[e.code];
  if (action || fn) {
    e.preventDefault();
    if (action) approve();
    else fn();
  }
});
go(1);
