// A synthetic payment stream checked with the platform's two fraud rules, run in the browser.
// The rules and thresholds match src/fraud_detector.py and src/config.py:
//   HIGH_AMOUNT  amount over $5,000
//   VELOCITY     5 or more earlier payments from the same account within 300 seconds
// demo-ui calls mount(element, ctx); examples call onExample({ scenario }).
// Everything is generated from a fixed seed, so the stream is the same on every visit.

const HIGH_AMOUNT = 5000;
const VELOCITY_COUNT = 5;
const VELOCITY_WINDOW = 300;
const MERCHANTS = ['Grocer', 'Transit', 'Coffee', 'Pharmacy', 'Fuel', 'Bookshop', 'Streaming', 'Hardware'];
const RULES = {
  amount: { id: 'HIGH_AMOUNT', name: 'High amount', why: (tx) => `${money(tx.amount)} is over the $5,000 threshold, so the amount rule flagged it (severity high).` },
  velocity: { id: 'VELOCITY', name: 'Velocity', why: (tx, acc, n) => `${acc.id} had ${n} payments in the 5 minutes before this one, and the rule allows at most ${VELOCITY_COUNT - 1} (severity medium).` },
};

function rng(seed) { return () => { seed = (seed * 1664525 + 1013904223) % 4294967296; return seed / 4294967296; }; }
function money(v) { return `$${v.toLocaleString('en-CA', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`; }

export function mount(el, ctx) {
  const { h } = ctx;
  const opts = ctx.config.modes.sim.options || {};
  const rand = rng(opts.seed || 7);
  const ACCOUNTS = Array.from({ length: 200 }, (_, i) => ({ id: `AC-${1001 + i}`, avg: Math.round(15 + rand() * 260) }));
  let clock = 0;
  let seq = 0;
  let speed = 1;
  let timer = 0;
  let running = true;
  const recent = new Map(ACCOUNTS.map((a) => [a.id, []]));
  const stats = { processed: 0, flagged: 0 };
  const queue = [];

  const m = { processed: h('b', {}, '0'), flagged: h('b', {}, '0'), rate: h('b', {}, '0%') };
  const metric = (node, label) => h('div', { class: 'du-metric' }, node, h('span', {}, label));
  const rows = h('tbody');
  const alerts = h('ol', { class: 'du-alerts' });
  const empty = h('p', { class: 'du-form__hint' }, 'No alerts yet. Inject a pattern from the examples on the left.');
  const playBtn = h('button', { class: 'du-btn', type: 'button', onclick: () => toggle() }, 'Pause');
  const speedBtn = h('button', { class: 'du-btn', type: 'button', onclick: () => { speed = speed === 4 ? 1 : speed * 2; speedBtn.textContent = `${speed}×`; restart(); } }, '1×');

  el.append(h('div', { class: 'du-result', style: 'border-top:0' },
    h('div', { class: 'du-form__row' }, playBtn, speedBtn, h('span', { class: 'du-form__hint' }, 'Synthetic payments, generated here from a fixed seed.')),
    h('div', { class: 'du-metrics' }, metric(m.processed, 'payments checked'), metric(m.flagged, 'alerts raised'), metric(m.rate, 'flagged')),
    // Alerts beside the feed when the stage is wide; stacked (alerts first) when it isn't.
    h('div', { style: 'display:grid;grid-template-columns:repeat(auto-fit,minmax(min(380px,100%),1fr));gap:16px;align-items:start' },
      h('div', {}, h('div', { class: 'du-label du-block-label' }, 'Alerts'), empty, alerts),
      h('div', {}, h('div', { class: 'du-label du-block-label' }, 'Latest payments'),
        h('div', { class: 'du-table-wrap' }, h('table', { class: 'du-table' },
          h('thead', {}, h('tr', {}, ['Time', 'Account', 'Merchant', 'Amount', 'Status'].map((t) => h('th', { scope: 'col' }, t)))), rows))))));

  function payment(over = {}) {
    const acc = over.account ? ACCOUNTS.find((a) => a.id === over.account) : ACCOUNTS[Math.floor(rand() * ACCOUNTS.length)];
    const amount = Math.max(2, Math.round(acc.avg * (0.4 + rand() * 1.3) * 100) / 100);
    return { id: `TX-${String(++seq).padStart(5, '0')}`, account: acc.id, merchant: MERCHANTS[Math.floor(rand() * MERCHANTS.length)], amount, ...over };
  }

  function check(tx) {
    const acc = ACCOUNTS.find((a) => a.id === tx.account);
    const hits = [];
    if (tx.amount > HIGH_AMOUNT) hits.push(RULES.amount.id);
    const earlier = recent.get(acc.id).filter((t) => clock - t <= VELOCITY_WINDOW);
    if (earlier.length >= VELOCITY_COUNT) hits.push(RULES.velocity.id);
    recent.set(acc.id, [...earlier, clock]);
    return { acc, hits, n: earlier.length };
  }

  function step() {
    clock += 1.6;
    const tx = queue.length ? queue.shift() : payment();
    const { acc, hits, n } = check(tx);
    stats.processed += 1;
    const time = `${String(Math.floor(clock / 60) % 60).padStart(2, '0')}:${String(Math.floor(clock % 60)).padStart(2, '0')}`;
    rows.prepend(h('tr', {}, [time, tx.account, tx.merchant, money(tx.amount)].map((v) => h('td', {}, v)),
      h('td', {}, hits.length ? h('span', { class: 'du-badge', 'data-tone': 'bad' }, 'Flagged') : 'OK')));
    while (rows.children.length > 8) rows.lastChild.remove();
    if (hits.length) raise(tx, acc, hits, n, time);
    m.processed.textContent = stats.processed.toLocaleString();
    m.flagged.textContent = stats.flagged.toLocaleString();
    m.rate.textContent = `${((100 * stats.flagged) / stats.processed).toFixed(1)}%`;
  }

  function raise(tx, acc, hits, n, time) {
    stats.flagged += 1;
    empty.hidden = true;
    const rules = Object.values(RULES).filter((r) => hits.includes(r.id));
    const why = h('span', { hidden: true }, rules.map((r) => `${r.id}: ${r.why(tx, acc, n)}`).join(' '));
    const btn = h('button', { class: 'du-btn', type: 'button', style: 'justify-self:start;margin-top:6px', onclick: () => { why.hidden = !why.hidden; btn.textContent = why.hidden ? 'Explain' : 'Hide'; } }, 'Explain');
    alerts.prepend(h('li', {},
      h('b', {}, `${time} · ${tx.id} · ${acc.id} · ${money(tx.amount)} · ${rules.map((r) => r.name).join(' + ')}`), why, btn));
    while (alerts.children.length > 6) alerts.lastChild.remove();
    if (tx.injected) { ctx.ended(); btn.click(); }
  }

  function restart() { clearInterval(timer); if (running) timer = setInterval(step, (opts.tickMs || 450) / speed); }
  function toggle() { running = !running; playBtn.textContent = running ? 'Pause' : 'Play'; restart(); }
  restart();

  return {
    onExample(ex) {
      if (!running) toggle();
      if (ex.scenario === 'reset') { queue.length = 0; ctx.note('Normal traffic. Alerts should be rare.'); }
      if (ex.scenario === 'burst') {
        for (let i = 0; i < 6; i += 1) queue.push(payment({ account: 'AC-1003', merchant: 'Online store', amount: 1 + i * 0.25, injected: i === 5 }));
        ctx.note('Injected six tiny payments on AC-1003. Watch the velocity rule.');
      }
      if (ex.scenario === 'large') {
        queue.push(payment({ account: 'AC-1002', merchant: 'Electronics', amount: 8450, injected: true }));
        ctx.note('Injected one $8,450 payment on AC-1002.');
      }
    },
    destroy() { clearInterval(timer); },
  };
}
