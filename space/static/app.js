// Console v1: case queue (live via SSE), case evidence, health dot. No HTML is built from strings:
// every value from the API goes through textContent.
"use strict";

const $ = (id) => document.getElementById(id);
const seen = new Set();

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (cls) node.className = cls;
  return node;
}

function timeOf(iso) {
  const d = new Date(iso);
  return isNaN(d) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function row(c, isNew) {
  const tr = el("tr");
  tr.tabIndex = 0;
  if (isNew) tr.classList.add("new");
  const lane = el("td");
  lane.append(el("span", c.lane.toUpperCase(), `badge badge-${c.lane === "aml" ? "aml" : "fraud"}`));
  const rules = el("td");
  for (const r of c.rules) rules.append(el("span", r, "rule"));
  tr.append(lane, el("td", c.event_id, "mono"), el("td", Number(c.score).toFixed(3), "mono"),
            rules, el("td", c.top_driver || ""), el("td", timeOf(c.scored_at)));
  const open = () => showCase(c.event_id);
  tr.addEventListener("click", open);
  tr.addEventListener("keydown", (e) => { if (e.key === "Enter") open(); });
  return tr;
}

function addCase(c, isNew) {
  if (seen.has(c.event_id)) return;
  seen.add(c.event_id);
  const body = $("queue-body");
  if (isNew) body.prepend(row(c, true)); else body.append(row(c, false));
  while (body.rows.length > 200) body.deleteRow(-1);
  $("queue-empty").hidden = true;
  $("queue-count").textContent = `(${body.rows.length} shown)`;
}

async function loadQueue() {
  try {
    const res = await fetch("/api/cases?limit=50");
    if (!res.ok) throw new Error(res.status);
    const { cases } = await res.json();
    cases.forEach((c) => addCase(c, false));
    $("queue-empty").hidden = $("queue-body").rows.length > 0;
  } catch {
    $("queue-empty").textContent = "Case store unavailable right now; retrying.";
    $("queue-empty").hidden = false;
    setTimeout(loadQueue, 10000);
  }
}

async function showCase(id) {
  const res = await fetch(`/api/cases/${encodeURIComponent(id)}`);
  if (!res.ok) return;
  const a = await res.json();
  $("case-title").textContent = `Case ${a.event_id}`;
  const meta = $("case-meta");
  meta.replaceChildren();
  const pairs = [
    ["Lane", a.lane.toUpperCase()],
    ["Score", `${Number(a.score).toFixed(3)} (threshold ${Number(a.threshold).toFixed(3)})`],
    ["Rules fired", a.rules.join(", ")],
    ["Produced", a.produced_at], ["Scored", a.scored_at],
  ];
  for (const [k, v] of pairs) meta.append(el("dt", k), el("dd", v));
  const list = $("case-evidence");
  list.replaceChildren();
  for (const item of (a.evidence && a.evidence.items) || []) {
    const li = el("li");
    li.append(el("span", item.id, "eid"), el("span", item.text));
    list.append(li);
  }
  $("case").hidden = false;
  $("case").scrollIntoView({ behavior: "smooth", block: "start" });
}

async function refreshHealth() {
  let h = null;
  try {
    const res = await fetch("/api/health");
    h = await res.json();
  } catch { /* shown as down below */ }
  const dot = $("health-dot");
  const state = h ? h.status : "down";
  dot.className = `dot dot-${state}`;
  let text;
  if (!h) text = "Console unreachable";
  else if (state === "ok") {
    const hb = h.heartbeat;
    text = `Live · heartbeat ${Math.round(hb.age_s)} s ago · replay ${hb.position.toLocaleString()} / ${hb.total.toLocaleString()} · ${hb.msgs_per_s} msgs/s`;
  } else if (!h.postgres) text = "Case store unavailable";
  else if (!h.kafka) text = "Kafka unreachable; showing stored cases";
  else if (!h.heartbeat) text = "Waiting for the first heartbeat";
  else text = `Stream paused · last heartbeat ${Math.round(h.heartbeat.age_s)} s ago`;
  $("health-text").textContent = text;
}

function listen() {
  const es = new EventSource("/api/stream");
  es.addEventListener("case", (e) => {
    try { addCase(JSON.parse(e.data), true); } catch { /* ignore a malformed event */ }
  });
  // EventSource reconnects by itself; reload the queue after a reconnect to fill any gap.
  es.addEventListener("open", () => loadQueue());
}

loadQueue();
listen();
refreshHealth();
setInterval(refreshHealth, 5000);
