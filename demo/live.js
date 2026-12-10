// The live stage for the platform's own backend: a WebSocket that sends one JSON payment per
// message. It isn't hosted yet (the config's url is a placeholder), so the page uses sim.js.
// If the socket doesn't open in time or drops, ctx.fallback() moves the visitor to the simulation.

export function mount(el, ctx) {
  const live = ctx.config.modes.live;
  const rows = [];
  const view = ctx.h('div', { class: 'du-result', style: 'border-top:0' });
  el.append(view);
  let ws;
  try { ws = new WebSocket(live.url); } catch { ctx.fallback("The live stream address isn't valid"); return {}; }
  const timer = setTimeout(() => { ws.close(); ctx.fallback("The live stream didn't connect within 4 s"); }, live.connectMs || 4000);
  ws.addEventListener('open', () => clearTimeout(timer));
  ws.addEventListener('error', () => { clearTimeout(timer); ctx.fallback("The live stream isn't running"); });
  ws.addEventListener('message', (e) => {
    let tx;
    try { tx = JSON.parse(e.data); } catch { return; } // a malformed record is skipped, not fatal
    rows.unshift(tx);
    rows.length = Math.min(rows.length, 8);
    view.replaceChildren(...ctx.render([{ type: 'table', from: '' }], rows));
  });
  return { destroy() { clearTimeout(timer); ws.close(); } };
}
