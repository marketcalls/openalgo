// Every-interval runner for /trading, driven from Claude in Chrome.
//
// Paste this whole file into javascript_tool on an open /trading tab after
// filling SAMPLES and INTERVALS below. javascript_tool is cut off at 45s, so
// the run starts from a timer and its results are polled:
//
//   JSON.stringify({done: window.__qaDone, r: window.__qaResults})
//
// Each case loads /trading?symbol=..&exchange=.. in a same-origin iframe with
// the interval set through local storage (the symbol must come from the URL:
// a saved layout overwrites the stored symbol on reload). It reads the first
// pane (data-chart-pane="p0", the one the URL symbol and the p0 interval key
// drive; a saved multi-pane layout keeps its other panes) and that pane's
// state overlay (ChartStateOverlay, data-chart-state = loading | empty |
// error). It records "ok" once the pane has drawn with no overlay and stays
// that way, else the overlay's first two lines, else "timeout". Read-only: it
// never clicks a trading control.
//
// The iframe saves its symbol, interval and layout to the same local storage
// as the trader's own chart, so every oa-trading-* key is snapshotted before
// the run. Afterwards call window.__qaRestore() and reload the tab: it removes
// the iframe, removes the keys the run added and puts changed keys back.

// The samples the probe prints. Leave an exchange out only if the probe listed
// it as untested.
const SAMPLES = [
  ['RELIANCE', 'NSE'],
  ['RELIANCE', 'BSE'],
  ['NIFTY', 'NSE_INDEX'],
  ['SENSEX', 'BSE_INDEX'],
  // Add the probe's derivative samples, with live expiries, for example
  // NIFTY29DEC26FUT on NFO, SENSEX31DEC26FUT on BFO, USDINR29DEC26FUT on CDS
  // and CRUDEOIL18DEC26FUT on MCX.
];
// The intervals the timeframe menu offers for this broker: the probe's native
// plus built lists. These 17 are TradeSmart's. Q and Y are the menu's codes for
// a quarter and a year.
const INTERVALS = ['1m', '2m', '3m', '5m', '10m', '15m', '30m', '45m',
  '1h', '2h', '3h', '4h', 'D', 'W', 'M', 'Q', 'Y'];

if (!window.__qaSnapshot) {
  window.__qaSnapshot = {};
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    if (k.startsWith('oa-trading-')) window.__qaSnapshot[k] = localStorage.getItem(k);
  }
}

window.__qaRestore = () => {
  document.getElementById('__qa')?.remove();
  // Without a snapshot there is nothing to compare with: deleting keys then
  // would wipe the trader's saved layout.
  if (!window.__qaSnapshot) return 'nothing to restore';
  const snap = window.__qaSnapshot;
  const keys = [];
  for (let i = 0; i < localStorage.length; i++) keys.push(localStorage.key(i));
  for (const k of keys) {
    if (k.startsWith('oa-trading-') && !(k in snap)) localStorage.removeItem(k);
  }
  for (const [k, v] of Object.entries(snap)) localStorage.setItem(k, v);
  delete window.__qaSnapshot;
  return 'restored: reload the tab to show the trader\'s chart';
};

window.__qaRun = async (sym, ex, ivs) => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const pane = (d) => d.querySelector('[data-chart-pane="p0"]');
  const failure = (d) => {
    const o = pane(d)?.querySelector('[data-chart-state="error"],[data-chart-state="empty"]');
    return o ? o.innerText.split('\n').filter(Boolean).slice(0, 2).join(' / ') : null;
  };
  // Drawn: the first pane has a canvas and no state overlay, and the page names the symbol.
  const drawn = (d) => {
    const p = pane(d);
    return p && !p.querySelector('[data-chart-state]') && p.querySelector('canvas')
      && d.body.innerText.includes(sym);
  };
  let f = document.getElementById('__qa');
  if (!f) {
    f = document.createElement('iframe');
    f.id = '__qa';
    f.style.cssText = 'position:fixed;left:0;top:0;width:1400px;height:700px;z-index:99999;background:#fff';
    document.body.appendChild(f);
  }
  const out = {};
  for (const iv of ivs) {
    localStorage.setItem('oa-trading-p0-interval', iv);
    f.src = 'about:blank';
    await sleep(200);
    f.src = `/trading?symbol=${encodeURIComponent(sym)}&exchange=${encodeURIComponent(ex)}`;
    await sleep(1500);
    let res = 'timeout';
    for (let i = 0; i < 40; i++) {
      const d = f.contentDocument;
      if (!d || !d.body) { await sleep(500); continue; }
      const fail = failure(d);
      if (fail) { res = fail; break; }
      if (drawn(d)) {
        // The loading card appears only once a load has lasted, and a refusal
        // can arrive after the first draw: the chart must still be drawn 2.5s later.
        await sleep(2500);
        const late = failure(d);
        if (late) { res = late; break; }
        if (drawn(d)) { res = 'ok'; break; }
      }
      await sleep(500);
    }
    out[iv] = res;
  }
  return out;
};

window.__qaResults = {};
window.__qaDone = false;
setTimeout(async () => {
  for (const [s, e] of SAMPLES) {
    window.__qaResults[`${e}:${s}`] = 'running';
    window.__qaResults[`${e}:${s}`] = await window.__qaRun(s, e, INTERVALS);
  }
  window.__qaDone = true;
}, 1000);
'scheduled';
