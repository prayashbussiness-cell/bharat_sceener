// Business Quality -> Financial Health -> Valuation screener panel (Nifty 250 only).
// Talks to /api/bqfv/*; independent of the other panels.
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = (x, d = 1) => (x === null || x === undefined || isNaN(x) ? '—' : Number(x).toFixed(d));
  const pc = (x, d = 1) => (x === null || x === undefined || isNaN(x) ? '—' : (x >= 0 ? '+' : '') + Number(x).toFixed(d) + '%');
  const fmtVal = (r) => {
    const v = r.value;
    if (v === null || v === undefined) return '—';
    if (typeof v === 'boolean') return v ? 'Yes' : 'No';
    if (v === 999) return 'n/m';
    if (r.unit === '%') return (v * 100).toFixed(1) + '%';
    if (r.unit === 'x') return v.toFixed(2) + 'x';
    return v.toFixed(2);
  };
  const fmtThr = (r) => {
    if (r.op === 'bool') return 'Yes';
    const sym = r.op === 'gt' ? '>' : '<';
    return sym + ' ' + (r.unit === '%' ? (r.thr * 100).toFixed(r.thr < 0.3 && (r.thr * 100) % 1 ? 2 : 0) + '%' : r.thr + (r.unit === 'x' ? 'x' : ''));
  };
  const money = (x) => (x === null || x === undefined ? '—' : '₹' + Number(x).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
  const chg = (x) => (x === null || x === undefined || isNaN(x) ? '<span class="bq-muted">—</span>' : `<span class="${x >= 0 ? 'pos' : 'neg'}">${x >= 0 ? '+' : ''}${Number(x).toFixed(2)}%</span>`);
  const ICON = { pass: '<span style="color:var(--jade)">✔ pass</span>', fail: '<span style="color:var(--rose)">✘ fail</span>',
    na: '<span style="color:var(--paper-dim)">n/a</span>', skip: '<span style="color:var(--paper-dim)">skipped</span>' };
  const scoreColor = (s) => (s >= 70 ? 'var(--jade)' : s >= 50 ? 'var(--marigold)' : 'var(--rose)');

  const css = document.createElement('style');
  css.textContent = `
  .bq-tabs{display:flex;gap:8px;flex-wrap:wrap;margin:18px 0 8px}
  .bq-tab{background:transparent;border:1px solid var(--hair);color:var(--paper-dim);padding:7px 14px;border-radius:var(--radius);cursor:pointer;font:13px 'Work Sans',sans-serif}
  .bq-tab.on{color:var(--ink);background:var(--marigold);border-color:var(--marigold)}
  .bq-funnel{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0;font-size:13px;color:var(--paper-dim)}
  .bq-funnel b{color:var(--paper)}
  table.bq{width:100%;border-collapse:collapse;font-size:12.5px;margin:8px 0 18px}
  table.bq th{font-weight:500;text-align:left;color:var(--paper-dim);border-bottom:1px solid var(--hair);padding:6px 8px;white-space:nowrap}
  table.bq td{padding:6px 8px;border-bottom:1px solid var(--hair);vertical-align:top}
  table.bq td.n,table.bq th.n{text-align:right;font-family:'IBM Plex Mono',monospace}
  table.bq tr.main{cursor:pointer} table.bq tr.main:hover{background:var(--ink-raised)}
  .bq-wrap{overflow-x:auto}
  .bq-bar{display:inline-block;height:6px;border-radius:3px;vertical-align:middle;margin-right:6px}
  .bq-pill{font-size:11px;border:1px solid var(--hair);border-radius:10px;padding:1px 8px;color:var(--paper-dim)}
  .bq-pill.ok{color:var(--jade);border-color:var(--jade)} .bq-pill.no{color:var(--rose);border-color:var(--rose)}
  .bq-detail{background:var(--ink-raised)} .bq-detail td{padding:10px 14px}
  .bq-verdict{display:flex;gap:18px;align-items:center;border:1px solid var(--hair);border-radius:var(--radius);padding:16px 20px;margin:14px 0;background:var(--ink-raised)}
  .bq-verdict .big{font:600 44px 'Fraunces',serif;line-height:1}
  .bq-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px;margin:12px 0}
  .bq-card{border:1px solid var(--hair);border-radius:var(--radius);padding:14px 16px;background:var(--ink-raised)}
  .bq-card h4{margin:0 0 8px;font:500 13px 'Work Sans',sans-serif;color:var(--marigold)}
  .bq-card ul{margin:6px 0 0;padding-left:18px;font-size:12.5px} .bq-card li{margin:3px 0}
  .bq-in{background:var(--ink-raised);border:1px solid var(--hair);color:var(--paper);font:13px 'IBM Plex Mono',monospace;padding:9px 12px;border-radius:var(--radius)}
  .bq-muted{color:var(--paper-dim);font-size:12.5px}
  .pos{color:var(--jade)} .neg{color:var(--rose)}
  `;
  document.head.appendChild(css);

  const nav = document.querySelector('.section-nav');
  if (nav) nav.insertAdjacentHTML('afterbegin', '<a href="#panel-bqfv">Quality · Health · Valuation</a>');

  const panel = document.createElement('section');
  panel.className = 'panel'; panel.id = 'panel-bqfv';
  panel.innerHTML = `
    <div class="panel-head"><div class="panel-title">Business Quality · Financial Health · Valuation
      <span class="panel-tag" style="color:var(--jade);border-color:var(--jade);">Nifty 250 only</span></div></div>
    <div class="controls">
      <button class="run" id="run-bqfv">Run 3-stage screen</button>
      <div class="status-line"><span class="dot" id="dot-bqfv"></span><span id="statusText-bqfv">Not run yet</span></div>
    </div>
    <div class="progress-track" id="progress-bqfv"><div class="progress-fill" id="progressFill-bqfv"></div></div>
    <p class="bq-muted" style="max-width:78ch">Stage 1 runs the PDF's Table 1 (7 ratios + sales growth) on every Nifty 250 stock. Stocks that pass go through
      Table 2 (15 advanced criteria + CFO quality, FCF growth, current ratio). Stocks that pass both are valued in Table 3 against sector peers.
      Every table is scored per stock (0–100) and sorted top to bottom. Thresholds are the PDF's starting points; banks/NBFCs skip the industrial-company ratios.</p>
    <div class="bq-funnel" id="bq-funnel"></div>
    <div class="banner" id="bq-banner" style="display:none"></div>
    <div class="bq-tabs" id="bq-tabs">
      <button class="bq-tab on" data-t="1">Table 1 · Business Quality</button>
      <button class="bq-tab" data-t="2">Table 2 · Financial Health</button>
      <button class="bq-tab" data-t="3">Table 3 · Valuation</button>
    </div>
    <label class="bq-muted"><input type="checkbox" id="bq-onlypass"> show only stocks that passed this stage</label>
    <span style="margin-left:14px"><button class="bq-tab" id="bq-refresh">Refresh live prices</button>
      <label class="bq-muted"><input type="checkbox" id="bq-auto"> auto every 60 s</label> <span class="bq-muted" id="bq-pxmeta"></span></span>
    <div id="bq-table" class="bq-wrap"><div class="empty">No results yet. Click “Run 3-stage screen”.</div></div>

    <h3 style="margin:26px 0 6px;font:500 20px 'Fraunces',serif">Stock deep-dive (Table 3 check)</h3>
    <p class="bq-muted" style="max-width:78ch">Type any Nifty 250 name or brand (e.g. <b>Manforce</b> → Mankind Pharma). It is compared with 2–3 competitors and its sector index
      over 1M–6M, with volume, news and a Yes/No verdict. Optional: your own competitors and index ticker.</p>
    <div class="pb-controls-extra">
      <input class="bq-in" id="bq-q" placeholder="Stock or brand, e.g. Manforce" value="Manforce" style="width:220px">
      <input class="bq-in" id="bq-peers" placeholder="Competitors (optional) e.g. CIPLA,SUNPHARMA" style="width:280px">
      <input class="bq-in" id="bq-index" placeholder="Index ticker (optional) e.g. ^CNXPHARMA" style="width:250px">
      <button class="run" id="bq-go">Analyse</button>
    </div>
    <div id="bq-out" style="margin-top:14px"></div>`;
  const host = $('panels'); (host || document.body).appendChild(panel);

  let DATA = null, TAB = '1', timer = null;

  function detailRows(rows) {
    return `<table class="bq"><tr><th>Criterion</th><th>Formula</th><th class="n">Value</th><th class="n">Rule</th><th class="n">Weight</th><th>Result</th></tr>` +
      rows.map((r) => `<tr><td>${esc(r.label)}</td><td class="bq-muted">${esc(r.formula)}</td><td class="n">${fmtVal(r)}</td>
      <td class="n">${r.status === 'skip' ? '—' : fmtThr(r)}</td><td class="n">${r.w}</td><td>${ICON[r.status] || ''} <span class="bq-muted">${esc(r.note || '')}</span></td></tr>`).join('') + '</table>';
  }

  function renderTable() {
    if (!DATA) return;
    const only = $('bq-onlypass').checked;
    let rows = DATA['table' + TAB];
    const isV = TAB === '3';
    if (only) rows = rows.filter((r) => (isV ? r.val_pass : r.pass));
    if (!rows.length) { $('bq-table').innerHTML = '<div class="empty">No stocks in this table' + (only ? ' passed this stage' : '') + '.</div>'; return; }
    const head = isV
      ? '<th>#</th><th>Stock</th><th>Sector</th><th class="n">Price ₹</th><th class="n">Day</th><th class="n">Composite</th><th class="n">Valuation</th><th class="n">T2</th><th class="n">T1</th><th class="n">P/E</th><th class="n">PEG</th><th class="n">EV/EBITDA</th><th class="n">P/B</th><th>Valuation</th>'
      : '<th>#</th><th>Stock</th><th>Sector</th><th class="n">Price ₹</th><th class="n">Day</th><th class="n">Score</th><th class="n">Passed</th><th class="n">Data</th><th>Stage</th><th>Failed criteria</th>';
    const body = rows.map((r, i) => {
      const s = isV ? r.composite : r.score;
      const bar = `<span class="bq-bar" style="width:${Math.max(4, s * 0.6)}px;background:${scoreColor(s)}"></span>`;
      const cells = isV
        ? `<td class="n">${bar}${num(r.composite)}</td><td class="n">${num(r.val_score)}</td><td class="n">${num(r.t2_score)}</td><td class="n">${num(r.t1_score)}</td>
           <td class="n">${num(r.pe)}</td><td class="n">${num(r.peg, 2)}</td><td class="n">${num(r.ev_ebitda)}</td><td class="n">${num(r.pb, 2)}</td>
           <td><span class="bq-pill ${r.val_pass ? 'ok' : 'no'}">${r.val_pass ? 'reasonable' : 'stretched'}</span></td>`
        : `<td class="n">${bar}${num(r.score)}</td><td class="n">${r.passed}/${r.evaluated}</td><td class="n">${Math.round(r.coverage * 100)}%</td>
           <td><span class="bq-pill ${r.pass ? 'ok' : 'no'}">${r.pass ? 'PASS' : 'out'}</span></td><td class="bq-muted">${esc((r.failed || []).slice(0, 4).join(', '))}${(r.failed || []).length > 4 ? '…' : ''}</td>`;
      return `<tr class="main" data-i="${i}"><td>${i + 1}</td><td><b>${esc(r.symbol)}</b><div class="bq-muted">${esc(r.name)}</div></td><td class="bq-muted">${esc(r.nse_industry || r.sector)}</td><td class="n" data-px="${esc(r.symbol)}">${money(r.price)}</td><td class="n" data-chg="${esc(r.symbol)}">${chg(r.day_change_pct)}</td>${cells}</tr>
        <tr class="bq-detail" id="bqd-${TAB}-${i}" style="display:none"><td colspan="16">${detailRows(r.rows)}
        <button class="bq-tab" data-dive="${esc(r.symbol)}">Deep-dive ${esc(r.symbol)} →</button></td></tr>`;
    }).join('');
    $('bq-table').innerHTML = `<table class="bq"><tr>${head}</tr>${body}</table>`;
    $('bq-table').querySelectorAll('tr.main').forEach((tr) => tr.addEventListener('click', () => {
      const d = $(`bqd-${TAB}-${tr.dataset.i}`); d.style.display = d.style.display === 'none' ? '' : 'none';
    }));
    $('bq-table').querySelectorAll('[data-dive]').forEach((b) => b.addEventListener('click', (e) => {
      e.stopPropagation(); $('bq-q').value = b.dataset.dive; analyse();
    }));
  }

  let lastPx = 0, pxTimer = null;
  async function refreshPrices(force) {
    if (!DATA) return;
    if (!force && Date.now() - lastPx < 30000) return;
    const only = $('bq-onlypass').checked, isV = TAB === '3';
    const rows = DATA['table' + TAB].filter((r) => !only || (isV ? r.val_pass : r.pass));
    const syms = [...new Set(rows.map((r) => r.symbol))];
    if (!syms.length) return;
    $('bq-pxmeta').textContent = 'updating prices…';
    try {
      const j = await (await fetch('/api/bqfv/prices?symbols=' + encodeURIComponent(syms.join(',')))).json();
      lastPx = Date.now();
      rows.forEach((r) => { const q = j.prices && j.prices[r.symbol]; if (q) { r.price = q.price; r.day_change_pct = q.change_pct; r.price_date = q.date; } });
      document.querySelectorAll('#bq-table [data-px]').forEach((td) => { const q = j.prices[td.dataset.px]; if (q) td.innerHTML = money(q.price); });
      document.querySelectorAll('#bq-table [data-chg]').forEach((td) => { const q = j.prices[td.dataset.chg]; if (q) td.innerHTML = chg(q.change_pct); });
      const d = Object.values(j.prices || {}).map((q) => q.date).sort().pop();
      $('bq-pxmeta').textContent = `Price date ${d || '—'} · refreshed ${new Date().toLocaleTimeString()} · Yahoo, ~15 min delayed`;
    } catch (e) { $('bq-pxmeta').textContent = 'price refresh failed'; }
  }

  function renderMeta() {
    const c = DATA.counts;
    $('bq-funnel').innerHTML = `<span>Scanned <b>${DATA.scanned}</b> of ${DATA.universe_size} Nifty 250 stocks</span> →
      <span>Table 1 passed <b>${c.table1_passed}</b></span> →
      <span>Table 2 passed <b>${c.table2_passed}</b> of ${c.table2_evaluated}</span> →
      <span>Table 3 valuation ok <b>${c.table3_valuation_ok}</b> of ${c.table3_valuation_ready}</span>
      <span>· ${esc((DATA.generated_at || '').slice(0, 16).replace('T', ' '))} UTC</span>`;
    const b = $('bq-banner');
    if (DATA.errors && DATA.errors.length) { b.style.display = ''; b.textContent = `${DATA.errors.length} stock(s) had no usable Yahoo data and were skipped.`; } else b.style.display = 'none';
  }

  async function loadCached() {
    try { const r = await fetch('/api/bqfv/results'); if (r.ok) { DATA = await r.json(); renderMeta(); renderTable(); } } catch (e) {}
  }

  async function poll() {
    const s = await (await fetch('/api/bqfv/status')).json();
    const dot = $('dot-bqfv'), txt = $('statusText-bqfv'), btn = $('run-bqfv'), tr = $('progress-bqfv'), fill = $('progressFill-bqfv');
    if (s.status === 'running') {
      dot.className = 'dot running'; txt.textContent = s.progress || 'Running…'; btn.disabled = true;
      tr.classList.add('show'); fill.style.width = Math.max(2, s.progress_pct || 2) + '%';
    } else {
      btn.disabled = false; clearInterval(timer);
      if (s.status === 'done') { dot.className = 'dot done'; txt.textContent = 'Last run complete'; fill.style.width = '100%'; setTimeout(() => tr.classList.remove('show'), 600); loadCached(); }
      else if (s.status === 'error') { dot.className = 'dot error'; txt.textContent = 'Failed: ' + (s.error || 'unknown'); tr.classList.remove('show'); }
    }
  }
  async function start() {
    $('run-bqfv').disabled = true; $('statusText-bqfv').textContent = 'Starting…'; $('dot-bqfv').className = 'dot running';
    $('progress-bqfv').classList.add('show'); $('progressFill-bqfv').style.width = '2%';
    await fetch('/api/bqfv/run', { method: 'POST' });
    clearInterval(timer); timer = setInterval(poll, 2000);
  }

  // ---------------- deep dive ----------------
  function chart(a) {
    const P = a.performance, keys = ['1M', '2M', '3M', '4M', '5M', '6M'];
    const series = [{ n: a.symbol, c: '#e3a73a', v: P.stock.cumulative, w: 3 }];
    const pal = ['#3fa889', '#6fa8dc', '#b58ad6'];
    Object.entries(P.peers).forEach(([k, v], i) => series.push({ n: k, c: pal[i % 3], v: v.cumulative, w: 1.5 }));
    if (P.index) series.push({ n: P.index_name, c: '#ede8de', v: P.index.cumulative, w: 2, d: '5 4' });
    if (P.broad) series.push({ n: P.broad_name, c: '#a9a396', v: P.broad.cumulative, w: 1.5, d: '2 4' });
    const all = series.flatMap((s) => keys.map((k) => s.v[k]).filter((x) => x != null));
    const lo = Math.min(0, ...all), hi = Math.max(0, ...all), W = 640, H = 260, L = 44, Rr = 120, T = 12, B = 26;
    const x = (i) => L + (i * (W - L - Rr)) / 5, y = (v) => T + (H - T - B) * (1 - (v - lo) / ((hi - lo) || 1));
    let g = `<line x1="${L}" x2="${W - Rr}" y1="${y(0)}" y2="${y(0)}" stroke="#2a2f3a"/>`;
    keys.forEach((k, i) => (g += `<text x="${x(i)}" y="${H - 6}" fill="#a9a396" font-size="11" text-anchor="middle">${k}</text>`));
    [lo, 0, hi].forEach((v) => (g += `<text x="${L - 6}" y="${y(v) + 4}" fill="#a9a396" font-size="10" text-anchor="end">${v.toFixed(0)}%</text>`));
    series.forEach((s) => {
      const pts = keys.map((k, i) => (s.v[k] == null ? null : [x(i), y(s.v[k])])).filter(Boolean);
      g += `<polyline fill="none" stroke="${s.c}" stroke-width="${s.w}" ${s.d ? `stroke-dasharray="${s.d}"` : ''} points="${pts.map((p) => p.join(',')).join(' ')}"/>`;
      const last = pts[pts.length - 1]; if (last) g += `<text x="${last[0] + 6}" y="${last[1] + 4}" fill="${s.c}" font-size="11">${esc(s.n)} ${pc(s.v['6M'], 0)}</text>`;
    });
    return `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px;background:var(--ink-raised);border:1px solid var(--hair);border-radius:3px">${g}</svg>`;
  }

  function perfTable(a) {
    const P = a.performance, mk = ['M-6', 'M-5', 'M-4', 'M-3', 'M-2', 'M-1'], ck = ['1M', '2M', '3M', '4M', '5M', '6M'];
    const cell = (v) => `<td class="n ${v == null ? '' : v >= 0 ? 'pos' : 'neg'}">${pc(v)}</td>`;
    const row = (n, p, b) => `<tr${b ? ' style="background:var(--ink-raised)"' : ''}><td>${b ? '<b>' + esc(n) + '</b>' : esc(n)}</td>${mk.map((k) => cell(p.monthly[k])).join('')}<td class="bq-muted">|</td>${ck.map((k) => cell(p.cumulative[k])).join('')}</tr>`;
    let r = row(a.symbol + ' (stock)', P.stock, true);
    Object.entries(P.peers).forEach(([k, v]) => (r += row(k + ' (competitor)', v)));
    if (P.index) r += row((P.index_name || 'Sector index') + ' (' + P.index_ticker + ')', P.index);
    if (P.broad) r += row(P.broad_name, P.broad);
    return `<div class="bq-wrap"><table class="bq"><tr><th></th>${mk.map((k) => `<th class="n">${k.replace('M-', 'Month −')}</th>`).join('')}<th></th>${ck.map((k) => `<th class="n">${k}</th>`).join('')}</tr>${r}</table></div>
      <div class="bq-muted">Left block = month-by-month move (Month −6 is the oldest, Month −1 the latest). Right block = cumulative return from that many months ago to now. As of ${esc(P.stock.as_of)}.</div>`;
  }

  function riskTable(a) {
    const R = a.risk, rows = [[a.symbol, R.stock]].concat(Object.entries(R.peers));
    if (a.performance.index) rows.push([a.performance.index_name, R.index]);
    if (a.performance.broad) rows.push([a.performance.broad_name, R.broad]);
    return `<table class="bq"><tr><th></th><th class="n">6M return</th><th class="n">Volatility (ann.)</th><th class="n">Max drawdown</th><th class="n">Return per risk</th></tr>` +
      rows.map(([n, r]) => `<tr><td>${esc(n)}</td><td class="n">${pc(r.ret_6m_pct)}</td><td class="n">${num(r.vol_pct)}%</td><td class="n">${num(r.max_drawdown_pct)}%</td><td class="n">${num(r.return_per_risk, 2)}</td></tr>`).join('') + '</table>';
  }

  function techCard(tc) {
    if (!tc) return '';
    const col = (ok) => (ok ? 'pos' : 'neg');
    const st = tc.supertrend, rs = tc.rsi, mc = tc.macd, we = tc.ema_w50, at = tc.atr, hi = tc.high52;
    const cell = (label, html) => `<div><div class="bq-muted">${label}</div><div style="font-size:14px">${html}</div></div>`;
    return `<div class="bq-card" style="margin:12px 0"><h4>Technical snapshot (daily candles; information only, not a criterion)</h4>
      <div style="display:flex;gap:26px;flex-wrap:wrap">
      ${cell('Supertrend (10, 3)', st ? `<span class="${col(st.dir === 'green')}"><b>${st.dir === 'green' ? '▲ Green' : '▼ Red'}</b></span> <span class="bq-muted">line ${money(st.line)} · ${st.days_in_trend} days</span>` : '—')}
      ${cell('RSI(14)', rs ? `<b>${num(rs.value)}</b> <span class="bq-muted">${esc(rs.zone)}</span>` : '—')}
      ${cell('MACD histogram', mc ? `<span class="${col(mc.color === 'green')}"><b>${mc.color === 'green' ? 'Green' : 'Red'}</b></span> <span class="bq-muted">${esc(mc.state)}</span>` : '—')}
      ${cell('Weekly 50 EMA', we ? `<span class="${col(we.above)}"><b>${money(we.value)}</b> &nbsp;${we.gap_pct >= 0 ? '+' : ''}${num(we.gap_pct)}% (${we.gap_abs >= 0 ? '+' : '−'}₹${Math.abs(we.gap_abs).toLocaleString('en-IN', { maximumFractionDigits: 0 })})</span>` : '<span class="bq-muted">needs about 55 weeks of history</span>')}
      ${cell('ATR(14)', at ? `${money(at.value)} <span class="bq-muted">${num(at.pct)}% of price</span>` : '—')}
      ${cell('52-week high', hi ? `${money(hi.value)} <span class="bq-muted">${num(hi.below_pct)}% below</span>` : '—')}
      </div></div>`;
  }

  function render(a) {
    const v = a.verdict, yes = v.answer === 'YES', col = yes ? 'var(--jade)' : 'var(--rose)';
    const st = a.stage, sv = a.stock_vs_index, vol = a.volume, nw = a.news;
    const stageCard = (t, n, s) => `<div class="bq-card"><h4>${n}</h4><div style="font:600 28px 'Fraunces',serif;color:${scoreColor(s.score)}">${num(s.score)}</div>
      <div class="bq-muted">${s.passed !== undefined ? `${s.passed}/${s.evaluated} criteria passed (needs ${s.need}) · ` : ''}<span class="bq-pill ${s.pass ? 'ok' : 'no'}">${s.pass ? 'PASS' : 'does not pass'}</span></div>
      ${(s.failed || []).length ? `<div class="bq-muted" style="margin-top:6px">Failed: ${esc(s.failed.join(', '))}</div>` : ''}</div>`;
    const scan = a.in_scan ? `Last scan: Table 1 ${a.in_scan.in_table1 ? '✔' : '✘'} · Table 2 ${a.in_scan.in_table2 ? '✔' : '✘'} · Table 3 ${a.in_scan.in_table3 ? '✔' : '✘'}` : 'Run the 3-stage screen to also see where it sits in the three tables.';
    $('bq-out').innerHTML = `
      ${a.resolve_note ? `<div class="bq-muted" style="margin-bottom:6px">ℹ ${esc(a.resolve_note)}</div>` : ''}
      <div class="bq-verdict" style="border-color:${col}">
        <div class="big" style="color:${col}">${v.answer}</div>
        <div><div style="font:500 18px 'Fraunces',serif">${esc(a.name)} <span class="bq-muted">(${esc(a.symbol)} · ${esc(a.sector)} · ₹${num(a.price, 2)} ${chg(a.day_change_pct)})</span></div>
        <div class="bq-muted">Fundamentals ${v.fundamentals_ok ? 'all three stages pass' : 'not all stages pass'} · market-confirmation checks ${esc(v.market_checks)} · ${esc(scan)}</div>
        ${v.blockers.length ? `<div class="neg" style="margin-top:6px;font-size:13px">Blocking: ${esc(v.blockers.join('; '))}</div>` : ''}</div></div>
      ${sv ? `<div class="bq-card" style="margin-bottom:12px"><h4>Stock or index? → <span style="color:var(--paper)">${esc(sv.pick)}</span></h4><div style="font-size:13px">${esc(sv.why)}</div></div>` : ''}
      <div class="bq-grid">${stageCard(1, 'Stage 1 · Business Quality', st.t1)}${stageCard(2, 'Stage 2 · Financial Health', st.t2)}${stageCard(3, 'Stage 3 · Valuation vs sector', st.t3)}</div>
      ${techCard(a.technicals)}
      <h4 style="margin:18px 0 4px">Market movement vs competitors and index</h4>
      <div class="bq-muted">Competitors: ${esc(a.peers.join(', ') || 'none found')} — ${esc(a.peers_how)}. Index used: ${esc(a.performance.index_name || 'none available (using Nifty 50/500)')}.</div>
      ${perfTable(a)}${chart(a)}${riskTable(a)}
      <div class="bq-grid">
        <div class="bq-card"><h4>Recent volume</h4>${vol && vol.avg20 ? `<ul>
          <li>Last day: ${Number(vol.last_volume).toLocaleString()} shares (${num(vol.last_vs_avg20, 2)}× the 20-day average)</li>
          <li>Averages — 5d ${Number(vol.avg5).toLocaleString()} · 20d ${Number(vol.avg20).toLocaleString()} · 90d ${Number(vol.avg90).toLocaleString()}</li>
          <li>20d vs 90d: <b>${num(vol.ratio_20_vs_90, 2)}×</b> · up-day/down-day volume: <b>${num(vol.up_down_volume_ratio, 2)}</b> → ${esc(vol.tone)}</li>
          <li>Heaviest day in last 20: ${esc(vol.peak_day.date)} (${Number(vol.peak_day.volume).toLocaleString()} shares, price ${pc(vol.peak_day.price_change_pct, 2)})</li></ul>` : '<div class="bq-muted">No volume data.</div>'}</div>
        <div class="bq-card"><h4>Recent news (${esc(nw.net)} tone)</h4>${nw.items.length ? `<ul>${nw.items.map((n) => `<li><span class="${n.tone === 'positive' ? 'pos' : n.tone === 'negative' ? 'neg' : 'bq-muted'}">●</span> ${n.url ? `<a href="${esc(n.url)}" target="_blank" rel="noopener" style="color:var(--paper)">${esc(n.title)}</a>` : esc(n.title)} <span class="bq-muted">${esc(n.source || '')} ${esc(n.date)}</span></li>`).join('')}</ul>` : '<div class="bq-muted">Yahoo returned no recent headlines for this stock.</div>'}
          <div class="bq-muted" style="margin-top:6px">${esc(nw.note)}</div></div>
      </div>
      <div class="bq-grid">
        <div class="bq-card"><h4>Why YES / what supports it</h4><ul>${v.reasons_for.map((x) => `<li class="pos">${esc(x)}</li>`).join('') || '<li class="bq-muted">Nothing passed.</li>'}</ul></div>
        <div class="bq-card"><h4>What argues against</h4><ul>${v.reasons_against.map((x) => `<li class="neg">${esc(x)}</li>`).join('') || '<li class="bq-muted">No failed checks.</li>'}</ul></div>
      </div>
      <details><summary class="bq-muted" style="cursor:pointer">Full criteria behind each stage</summary>
        <h4>Table 1</h4>${detailRows(st.t1.rows)}<h4>Table 2</h4>${detailRows(st.t2.rows)}
        <h4>Table 3 · Valuation</h4><table class="bq"><tr><th>Metric</th><th class="n">Value</th><th class="n">Reference</th><th class="n">Weight</th><th>Result</th></tr>
        ${st.t3.rows.map((r) => `<tr><td>${esc(r.label)}</td><td class="n">${num(r.value, 2)}</td><td class="n">${r.key === 'peg' ? '< 2' : num(r.ref, 2) + ' (' + esc(r.ref_scope || '') + ')'}</td><td class="n">${r.w}</td><td>${ICON[r.status]} <span class="bq-muted">${esc(r.note || '')}</span></td></tr>`).join('')}</table></details>
      <p class="bq-muted" style="margin-top:12px">${a.notes.map(esc).join(' ')}</p>`;
  }

  async function analyse() {
    const q = $('bq-q').value.trim(); if (!q) return;
    const out = $('bq-out'); out.innerHTML = '<div class="bq-muted">Fetching fundamentals, prices, volume and news… (10–30 s)</div>';
    const p = new URLSearchParams(); if ($('bq-peers').value.trim()) p.set('peers', $('bq-peers').value.trim()); if ($('bq-index').value.trim()) p.set('index', $('bq-index').value.trim());
    try {
      const r = await fetch('/api/bqfv/analyze/' + encodeURIComponent(q) + (p.toString() ? '?' + p : ''));
      const j = await r.json();
      if (!r.ok) { out.innerHTML = `<div class="neg">${esc(j.detail || 'Analysis failed')}</div>`; return; }
      render(j);
    } catch (e) { out.innerHTML = '<div class="neg">Analysis failed (network).</div>'; }
  }

  $('run-bqfv').addEventListener('click', start);
  $('bq-go').addEventListener('click', analyse);
  $('bq-q').addEventListener('keydown', (e) => { if (e.key === 'Enter') analyse(); });
  $('bq-onlypass').addEventListener('change', renderTable);
  $('bq-tabs').querySelectorAll('.bq-tab').forEach((b) => b.addEventListener('click', () => {
    TAB = b.dataset.t; $('bq-tabs').querySelectorAll('.bq-tab').forEach((x) => x.classList.toggle('on', x === b)); renderTable(); refreshPrices(false);
  }));
  $('bq-refresh').addEventListener('click', () => refreshPrices(true));
  $('bq-auto').addEventListener('change', (e) => { clearInterval(pxTimer); if (e.target.checked) pxTimer = setInterval(() => refreshPrices(true), 60000); });
  loadCached().then(() => refreshPrices(true)); poll();
})();
