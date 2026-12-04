// Every-interval runner for /trading, driven from Claude in Chrome.
//
// Paste this whole file into javascript_tool on an open /trading tab. It
// defines window.__qaRun and schedules a background run over SAMPLES x
// INTERVALS; javascript_tool itself is cut off at 45s, so the run is started
// from a timer and its results are polled:
//
//   JSON.stringify({done: window.__qaDone, r: window.__qaResults})
//
// Each case loads /trading?symbol=..&exchange=.. in a same-origin iframe with
// the interval set through local storage (the symbol must come from the URL:
// a saved layout overwrites the stored symbol on reload), then waits until
// either a "Could not load" / "No data" alert shows or the chart has drawn,
// and records "ok" or the alert's first two lines. Read-only: it never clicks
// a trading control.
//
// Before running, set SAMPLES from the probe's "Visual check URLs". After the
// run, remove the iframe and put the trader's interval back:
//
//   document.getElementById('__qa')?.remove();
//   localStorage.setItem('oa-trading-p0-interval', window.__qaSavedInterval);

window.__qaSavedInterval = window.__qaSavedInterval || localStorage.getItem('oa-trading-p0-interval');

window.__qaRun = async (sym, ex, ivs) => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const alertText = (d) => {
    const dlg = d.querySelector('[role="alertdialog"],[role="alert"]');
    return dlg && /Could not load|No data/.test(dlg.innerText)
      ? dlg.innerText.split('\n').filter(Boolean).slice(0, 2).join(' / ')
      : null;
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
    f.src = `/trading?symbol=${encodeURIComponent(sym)}&exchange=${ex}`;
    await sleep(1500);
    let res = 'timeout';
    for (let i = 0; i < 40; i++) {
      const d = f.contentDocument;
      if (!d || !d.body) { await sleep(500); continue; }
      const early = alertText(d);
      if (early) { res = early; break; }
      const t = d.body.innerText;
      if (!/Loading chart/.test(t) && d.querySelector('canvas') && t.includes(sym)) {
        await sleep(2500); // a refusal can arrive after the first draw
        res = alertText(d) || 'ok';
        break;
      }
      await sleep(500);
    }
    out[iv] = res;
  }
  return out;
};

const INTERVALS = ['1m', '2m', '3m', '5m', '10m', '15m', '30m', '45m',
  '1h', '2h', '3h', '4h', 'D', 'W', 'M', '3M', '12M'];

// One per exchange in the broker's plugin.json; nearest live expiries.
const SAMPLES = [
  ['RELIANCE', 'NSE'], ['RELIANCE', 'BSE'], ['NIFTY', 'NSE_INDEX'], ['SENSEX', 'BSE_INDEX'],
  // ['NIFTY<DDMMMYY>FUT', 'NFO'], ['NIFTY<DDMMMYY><strike>CE', 'NFO'],
  // ['SENSEX<DDMMMYY>FUT', 'BFO'], ['USDINR<DDMMMYY>FUT', 'CDS'], ['CRUDEOIL<DDMMMYY>FUT', 'MCX'],
];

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
