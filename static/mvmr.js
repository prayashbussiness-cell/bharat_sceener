// Momentum_vs_MeanReversion_Filter panel: two separate tables (Momentum top 25, Mean Reversion top 20).
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = (x, d = 1) => (x === null || x === undefined || isNaN(x) ? '—' : Number(x).toFixed(d));
  const money = (x) => (x === null || x === undefined ? '—' : '₹' + Number(x).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
  const pc = (x, d = 1) => (x === null || x === undefined || isNaN(x) ? '<span class="mv-na">—</span>' : `<span class="${x >= 0 ? 'pos' : 'neg'}">${x >= 0 ? '+' : ''}${Number(x).toFixed(d)}%</span>`);
  const HZ = ['1M', '2M', '3M', '4M', '5M', '6M', '1Y', '2Y', '3Y'];
  const MON = ['M-6', 'M-5', 'M-4', 'M-3', 'M-2', 'M-1'];

  const css = document.createElement('style');
  css.textContent = `
  .mv-wrap{overflow-x:auto;border:1px solid var(--hair);border-radius:var(--radius);margin:8px 0 6px}
  table.mv{border-collapse:collapse;font-size:12px;min-width:100%}
  table.mv th{position:sticky;top:0;background:var(--ink-raised);color:var(--paper-dim);font-weight:500;text-align:right;padding:7px 9px;border-bottom:1px solid var(--hair);white-space:nowrap}
  table.mv td{padding:6px 9px;border-bottom:1px solid var(--hair);text-align:right;white-space:nowrap;font-family:'IBM Plex Mono',monospace}
  table.mv th.l,table.mv td.l{text-align:left;font-family:'Work Sans',sans-serif}
  table.mv td.stock{position:sticky;left:0;background:var(--ink);min-width:150px}
  table.mv th.stock{position:sticky;left:0;z-index:2}
  table.mv tr:hover td{background:var(--ink-raised)}
  .mv-na{color:var(--paper-dim)}
  .mv-head{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin:26px 0 2px}
  .mv-head h3{margin:0;font:500 20px 'Fraunces',serif}
  .mv-sub{color:var(--paper-dim);font-size:12.5px;max-width:92ch;margin:2px 0 6px}
  .mv-tools{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:6px 0}
  .mv-btn{background:transparent;border:1px solid var(--hair);color:var(--paper-dim);padding:5px 12px;border-radius:var(--radius);cursor:pointer;font:12px 'Work Sans',sans-serif}
  .mv-btn.on{background:var(--marigold);color:var(--ink);border-color:var(--marigold)}
  .mv-pill{font-size:11px;border:1px solid var(--hair);border-radius:10px;padding:1px 8px;color:var(--paper-dim)}
  .mv-pill.ok{color:var(--jade);border-color:var(--jade)} .mv-pill.no{color:var(--rose);border-color:var(--rose)} .mv-pill.am{color:var(--marigold);border-color:var(--marigold)}
  .mv-regime{display:flex;gap:16px;align-items:center;border:1px solid var(--hair);border-radius:var(--radius);padding:12px 16px;margin:12px 0;background:var(--ink-raised);flex-wrap:wrap}
  .mv-regime .st{font:600 22px 'Fraunces',serif}
  `;
  document.head.appendChild(css);

  const nav = document.querySelector('.section-nav');
  if (nav) nav.insertAdjacentHTML('afterbegin', '<a href="#panel-mvmr">Momentum vs Mean Reversion</a>');

  const panel = document.createElement('section');
  panel.className = 'panel'; panel.id = 'panel-mvmr';
  panel.innerHTML = `
    <div class="panel-head"><div class="panel-title">Momentum_vs_MeanReversion_Filter
      <span class="panel-tag" style="color:var(--jade);border-color:var(--jade);">Nifty 250 only</span></div></div>
    <div class="controls">
      <button class="run" id="run-mvmr">Run both strategies</button>
      <label class="mv-sub" style="margin:0"><input type="checkbox" id="mv-qg"> Mean reversion: only stocks that passed Business Quality + Financial Health</label>
      <div class="status-line"><span class="dot" id="dot-mvmr"></span><span id="statusText-mvmr">Not run yet</span></div>
    </div>
    <div class="progress-track" id="progress-mvmr"><div class="progress-fill" id="progressFill-mvmr"></div></div>
    <p class="mv-sub">Two separate strategies on the same 250 stocks. <b>Momentum</b> ranks the 12-1 month return (last 12 months, skipping the latest month) and lists the top 25.
      <b>Mean Reversion</b> finds oversold stocks (1-month loser, 20-day z-score ≤ −2, RSI(14) ≤ 30, no news-gap crash) and lists the best 20. Each row shows the current price and 1M–6M, 1Y, 2Y, 3Y returns.</p>
    <div class="banner" id="mv-banner" style="display:none"></div>
    <div id="mv-regime"></div>
    <div class="mv-tools"><span class="mv-sub" style="margin:0">Returns view:</span>
      <button class="mv-btn on" data-v="cum">Cumulative (1M … 3Y)</button><button class="mv-btn" data-v="mon">Month-by-month moves</button>
      <span class="mv-sub" id="mv-meta" style="margin:0 0 0 12px"></span></div>
    <div id="mv-mom"><div class="empty">No results yet. Click “Run both strategies”.</div></div>
    <div id="mv-mr"></div>
    <p class="mv-sub" style="margin-top:14px">Screening output from Yahoo data, not investment advice. Returns are price returns adjusted for splits and dividends; 2Y/3Y show “—” when a stock has less history.
      Not backtested: see the design PDF for the rules and limits.</p>`;
  ($('panels') || document.body).appendChild(panel);

  let DATA = null, VIEW = 'cum', timer = null;

  function retCells(r) {
    return VIEW === 'cum' ? HZ.map((k) => `<td>${pc(r.returns[k])}</td>`).join('') : MON.map((k) => `<td>${pc(r.monthly[k])}</td>`).join('');
  }
  function retHead() { return (VIEW === 'cum' ? HZ : MON.map((k) => k.replace('M-', 'Month −'))).map((k) => `<th>${k}</th>`).join(''); }
  const stockCell = (r) => `<td class="stock l"><b>${esc(r.symbol)}</b><div class="mv-na" style="font-size:11px">${esc(r.name)}</div></td>`;

  function momTable(m) {
    const rows = m.rows.map((r) => `<tr><td class="l">${r.rank}</td>${stockCell(r)}<td>${money(r.price)}</td>${retCells(r)}
      <td><b>${pc(r.signal_12_1)}</b></td><td>${num(r.percentile, 0)}</td><td>${num(r.vol_12m)}%</td><td>${num(r.max_dd_12m)}%</td><td>${num(r.turnover_cr)}</td>
      <td class="l"><span class="mv-pill ${r.in_top_bucket ? 'ok' : ''}">${r.in_top_bucket ? 'top 10%' : 'outside'}</span></td>
      <td class="l"><span class="mv-pill ${r.status === 'NEW' ? 'ok' : r.status === 'HOLD' ? 'am' : ''}">${esc(r.status)}</span></td></tr>`).join('');
    return `<div class="mv-wrap"><table class="mv" id="tbl-mom"><tr><th class="l">#</th><th class="l stock">Stock</th><th>Price</th>${retHead()}
      <th>12-1 signal</th><th>Pctl</th><th>Vol 12M</th><th>Max DD 12M</th><th>Avg traded ₹cr</th><th class="l">Bucket</th><th class="l">vs last month</th></tr>${rows}</table></div>`;
  }
  function mrTable(m) {
    const sig = (r) => `<span class="mv-pill ${r.full_signal ? 'ok' : r.signals_met >= 2 ? 'am' : ''}">${r.signals_met}/3${r.full_signal ? ' ✔ full' : ''}</span>`;
    const rows = m.rows.map((r) => `<tr><td class="l">${r.rank}</td>${stockCell(r)}<td>${money(r.price)}</td>${retCells(r)}
      <td><b>${num(r.score)}</b></td><td>${num(r.rsi14)}</td><td>${num(r.z20, 2)}</td><td class="l">${sig(r)}</td>
      <td>${money(r.target_price)} <span class="pos">(${r.upside_to_target >= 0 ? '+' : ''}${num(r.upside_to_target)}%)</span></td><td>${money(r.stop_price)}</td><td>${esc(r.time_stop)}</td>
      <td>${pc(r.worst_day_21d)}</td><td class="l">${r.quality_gate ? esc(r.quality_gate) : '<span class="mv-na">—</span>'}</td></tr>`).join('');
    return `<div class="mv-wrap"><table class="mv" id="tbl-mr"><tr><th class="l">#</th><th class="l stock">Stock</th><th>Price</th>${retHead()}
      <th>Score</th><th>RSI(14)</th><th>Z-score 20d</th><th class="l">Signals met</th><th>Target (20d avg)</th><th>Loss stop</th><th>Time stop</th><th>Worst day 21d</th><th class="l">Quality gate</th></tr>${rows}</table></div>`;
  }

  function csv(tbl, name) {
    const lines = [...document.querySelectorAll('#' + tbl + ' tr')].map((tr) => [...tr.children].map((c) => '"' + c.innerText.replace(/\n/g, ' ').replace(/"/g, '""') + '"').join(','));
    const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/csv' })); a.download = name; a.click();
  }

  function render() {
    if (!DATA) return;
    const mo = DATA.momentum, mr = DATA.meanrev, rg = DATA.regime, cf = DATA.config;
    $('mv-meta').textContent = `Prices as of ${DATA.data_as_of} · ${DATA.with_prices}/${DATA.universe_size} stocks with data`;
    const col = { GREEN: 'var(--jade)', AMBER: 'var(--marigold)', RED: 'var(--rose)' }[rg.state] || 'var(--paper-dim)';
    $('mv-regime').innerHTML = `<div class="mv-regime"><div class="st" style="color:${col}">${esc(rg.state)}</div>
      <div style="flex:1;min-width:260px"><div style="font-size:13px"><b>Momentum crash-risk banner</b> (${esc(rg.index_used || 'no index')}) — ${esc(rg.action || rg.note || '')}</div>
      ${rg.vol_6m_pct !== undefined ? `<div class="mv-sub" style="margin:3px 0 0">Index 6M volatility ${num(rg.vol_6m_pct)}% (3-yr median ${num(rg.vol_3y_median_pct)}%) · 12M drawdown ${num(rg.drawdown_12m_pct)}% · last 20 days ${num(rg.index_20d_return_pct)}% · above 200-day average: ${rg.index_above_200dma ? 'yes' : 'no'}
      · momentum list volatility ${num(rg.momentum_book_vol_pct)}% → suggested exposure ${rg.suggested_exposure === null || rg.suggested_exposure === undefined ? '—' : Math.round(rg.suggested_exposure * 100) + '%'} (target ${num(rg.target_vol_pct, 0)}% vol)</div>` : ''}</div></div>`;
    $('mv-mom').innerHTML = `<div class="mv-head"><h3>Strategy 1 · Momentum (12-1 rule) — top ${mo.rows.length}</h3><button class="mv-btn" id="csv-mom">Download CSV</button></div>
      <div class="mv-sub">Ranked by the return from 12 months ago to 1 month ago. ${mo.eligible} stocks eligible; top bucket = top ${cf.mom_bucket_pct}% (${mo.bucket_n} stocks). Excluded: ${mo.ineligible.history} short history, ${mo.ineligible.liquidity} below ₹${cf.min_turnover_cr} cr average daily traded value.
      ${mo.first_run ? 'First run: NEW/HOLD labels start from next month.' : ''}</div>
      ${mo.rows.length ? momTable(mo) : '<div class="empty">No eligible stocks.</div>'}
      ${mo.exited && mo.exited.length ? `<div class="mv-sub">Exited the list since last month: <b>${mo.exited.map(esc).join(', ')}</b></div>` : ''}`;
    $('mv-mr').innerHTML = `<div class="mv-head"><h3>Strategy 2 · Mean Reversion — best ${mr.rows.length}</h3><button class="mv-btn" id="csv-mr">Download CSV</button></div>
      <div class="mv-sub">Oversold snap-back candidates: 1-month return in the bottom ${cf.mr_bucket_pct}%, z-score ≤ ${cf.mr_z_max}, RSI(14) ≤ ${cf.mr_rsi_max}. <b>${mr.full_signal}</b> stock(s) meet all three right now; the table fills the rest of the ${cf.mr_top_n} with the closest (shown by “Signals met”).
      Target = 20-day average, loss stop ${cf.stop_pct}% below price, time stop ${cf.time_stop_days} sessions. Excluded as news-gap crashes (≥${Math.abs(cf.gap_drop_pct)}% one-day fall on ≥${cf.gap_vol_mult}× volume): ${mr.excluded_gap.length ? mr.excluded_gap.map(esc).join(', ') : 'none'}.</div>
      ${mr.rows.length ? mrTable(mr) : '<div class="empty">No eligible stocks.</div>'}`;
    const b = $('mv-banner');
    if (DATA.skipped_no_data.length) { b.style.display = ''; b.textContent = `${DATA.skipped_no_data.length} stock(s) had no price data from Yahoo and were skipped.`; } else b.style.display = 'none';
    const c1 = $('csv-mom'), c2 = $('csv-mr');
    if (c1) c1.onclick = () => csv('tbl-mom', 'momentum_top25.csv');
    if (c2) c2.onclick = () => csv('tbl-mr', 'mean_reversion_top20.csv');
  }

  async function loadCached() { try { const r = await fetch('/api/mvmr/results'); if (r.ok) { DATA = await r.json(); render(); } } catch (e) {} }
  async function poll() {
    const s = await (await fetch('/api/mvmr/status')).json();
    const dot = $('dot-mvmr'), txt = $('statusText-mvmr'), btn = $('run-mvmr'), tr = $('progress-mvmr'), fill = $('progressFill-mvmr');
    if (s.status === 'running') { dot.className = 'dot running'; txt.textContent = s.progress || 'Running…'; btn.disabled = true; tr.classList.add('show'); fill.style.width = Math.max(2, s.progress_pct || 2) + '%'; }
    else {
      btn.disabled = false; clearInterval(timer);
      if (s.status === 'done') { dot.className = 'dot done'; txt.textContent = 'Last run complete'; fill.style.width = '100%'; setTimeout(() => tr.classList.remove('show'), 600); loadCached(); }
      else if (s.status === 'error') { dot.className = 'dot error'; txt.textContent = 'Failed: ' + (s.error || 'unknown'); tr.classList.remove('show'); }
    }
  }
  async function start() {
    $('run-mvmr').disabled = true; $('statusText-mvmr').textContent = 'Starting…'; $('dot-mvmr').className = 'dot running';
    $('progress-mvmr').classList.add('show'); $('progressFill-mvmr').style.width = '2%';
    await fetch('/api/mvmr/run' + ($('mv-qg').checked ? '?quality_gate=true' : ''), { method: 'POST' });
    clearInterval(timer); timer = setInterval(poll, 2000);
  }
  $('run-mvmr').addEventListener('click', start);
  panel.querySelectorAll('.mv-tools [data-v]').forEach((b) => b.addEventListener('click', () => {
    VIEW = b.dataset.v; panel.querySelectorAll('.mv-tools [data-v]').forEach((x) => x.classList.toggle('on', x === b)); render();
  }));
  loadCached(); poll();
})();
