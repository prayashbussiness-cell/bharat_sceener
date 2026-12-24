// Momentum_vs_MeanReversion_Filter panel: Momentum top 25, Mean Reversion best 20, technical + strength + risk + trade-plan
// columns (information only), regime banner with breadth/VIX, orders list, backtest and forward scorecard.
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = (x, d = 1) => (x === null || x === undefined || isNaN(x) ? '—' : Number(x).toFixed(d));
  const inr = (x, d = 2) => (x === null || x === undefined || isNaN(x) ? '—' : '₹' + Number(x).toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d }));
  const pc = (x, d = 1) => (x === null || x === undefined || isNaN(x) ? '<span class="mv-na">—</span>' : `<span class="${x >= 0 ? 'pos' : 'neg'}">${x >= 0 ? '+' : ''}${Number(x).toFixed(d)}%</span>`);
  const HZ = ['1M', '2M', '3M', '4M', '5M', '6M', '1Y', '2Y', '3Y'];
  const MON = ['M-6', 'M-5', 'M-4', 'M-3', 'M-2', 'M-1'];
  const NA = '<span class="mv-na">—</span>';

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
  .mv-root.hide-tech .g-tech,.mv-root.hide-strength .g-strength,.mv-root.hide-risk .g-risk,.mv-root.hide-plan .g-plan{display:none}
  .mv-na{color:var(--paper-dim)} .mv-sm{font-size:10.5px;color:var(--paper-dim)}
  .mv-head{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin:26px 0 2px}
  .mv-head h3{margin:0;font:500 20px 'Fraunces',serif}
  .mv-sub{color:var(--paper-dim);font-size:12.5px;max-width:100ch;margin:2px 0 6px}
  .mv-tools{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0}
  .mv-btn{background:transparent;border:1px solid var(--hair);color:var(--paper-dim);padding:5px 12px;border-radius:var(--radius);cursor:pointer;font:12px 'Work Sans',sans-serif}
  .mv-btn.on{background:var(--marigold);color:var(--ink);border-color:var(--marigold)}
  .mv-pill{font-size:11px;border:1px solid var(--hair);border-radius:10px;padding:1px 8px;color:var(--paper-dim);display:inline-block;margin:1px 2px 1px 0}
  .mv-pill.ok{color:var(--jade);border-color:var(--jade)} .mv-pill.no{color:var(--rose);border-color:var(--rose)} .mv-pill.am{color:var(--marigold);border-color:var(--marigold)}
  .mv-regime{display:flex;gap:16px;align-items:center;border:1px solid var(--hair);border-radius:var(--radius);padding:12px 16px;margin:12px 0;background:var(--ink-raised);flex-wrap:wrap}
  .mv-regime .st{font:600 22px 'Fraunces',serif}
  .mv-in{background:var(--ink-raised);border:1px solid var(--hair);color:var(--paper);font:12px 'IBM Plex Mono',monospace;padding:5px 8px;border-radius:var(--radius);width:110px}
  .mv-card{border:1px solid var(--hair);border-radius:var(--radius);padding:12px 16px;margin:10px 0;background:var(--ink-raised);font-size:12.5px}
  .mv-card h4{margin:0 0 6px;font:500 13px 'Work Sans',sans-serif;color:var(--marigold)}
  table.mv2{border-collapse:collapse;font-size:12px;margin:6px 0} table.mv2 td,table.mv2 th{padding:4px 12px 4px 0;text-align:left;border-bottom:1px solid var(--hair)}
  table.mv2 td.n,table.mv2 th.n{text-align:right;font-family:'IBM Plex Mono',monospace}
  details.mv-d{margin:14px 0;border-top:1px solid var(--hair);padding-top:8px} details.mv-d>summary{cursor:pointer;font:500 15px 'Fraunces',serif}
  `;
  document.head.appendChild(css);

  const nav = document.querySelector('.section-nav');
  if (nav) nav.insertAdjacentHTML('afterbegin', '<a href="#panel-mvmr">Momentum vs Mean Reversion</a>');

  const panel = document.createElement('section');
  panel.className = 'panel mv-root hide-risk hide-plan'; panel.id = 'panel-mvmr';
  panel.innerHTML = `
    <div class="panel-head"><div class="panel-title">Momentum_vs_MeanReversion_Filter
      <span class="panel-tag" style="color:var(--jade);border-color:var(--jade);">Nifty 250 only</span></div></div>
    <div class="controls">
      <button class="run" id="run-mvmr">Run both strategies</button>
      <div class="status-line"><span class="dot" id="dot-mvmr"></span><span id="statusText-mvmr">Not run yet</span></div>
    </div>
    <div class="mv-tools">
      <label class="mv-sub" style="margin:0"><input type="checkbox" id="mv-qg"> only Business-Quality + Financial-Health passers (both tables)</label>
      <label class="mv-sub" style="margin:0"><input type="checkbox" id="mv-cf"> mean reversion: only confirmed reversals</label>
      <label class="mv-sub" style="margin:0">max stocks per sector in Momentum
        <select id="mv-cap" class="mv-in" style="width:70px"><option value="0">off</option><option>2</option><option>3</option><option selected>4</option><option>5</option></select></label>
    </div>
    <div class="progress-track" id="progress-mvmr"><div class="progress-fill" id="progressFill-mvmr"></div></div>
    <p class="mv-sub">Two separate strategies on the same 250 stocks. <b>Momentum</b> ranks the 12-1 month return (last 12 months, skipping the latest month) and lists the top 25.
      <b>Mean Reversion</b> finds oversold stocks (1-month loser, 20-day z-score ≤ −2, RSI(14) ≤ 30, no news-gap crash) and lists the best 20.
      Supertrend, RSI, MACD, weekly 50 EMA, strength, risk and trade-plan columns are <u>information only</u>, never criteria.</p>
    <div class="banner" id="mv-banner" style="display:none"></div>
    <div id="mv-regime"></div>
    <div class="mv-tools"><span class="mv-sub" style="margin:0">Returns:</span>
      <button class="mv-btn on" data-v="cum">Cumulative (1M … 3Y)</button><button class="mv-btn" data-v="mon">Month-by-month</button>
      <span class="mv-sub" style="margin:0 6px 0 14px">Columns:</span>
      <button class="mv-btn on" data-g="tech">Technical</button><button class="mv-btn on" data-g="strength">Strength</button>
      <button class="mv-btn" data-g="risk">Risk &amp; volume</button><button class="mv-btn" data-g="plan">Trade plan</button>
      <span class="mv-sub" id="mv-meta" style="margin:0 0 0 12px"></span></div>
    <div class="mv-tools" id="mv-planner"><span class="mv-sub" style="margin:0">Trade planner:</span>
      <label class="mv-sub" style="margin:0">Capital ₹ <input id="pl-cap" class="mv-in" value="500000"></label>
      <label class="mv-sub" style="margin:0">Risk per trade % <input id="pl-risk" class="mv-in" style="width:60px" value="1"></label>
      <label class="mv-sub" style="margin:0">Max position % <input id="pl-max" class="mv-in" style="width:60px" value="10"></label></div>
    <div id="mv-mom"><div class="empty">No results yet. Click “Run both strategies”.</div></div>
    <div id="mv-orders"></div>
    <div id="mv-mr"></div>
    <details class="mv-d" id="mv-sectors"><summary>Sector strength (median 6M return of Nifty 250 members)</summary><div id="mv-sectors-body"></div></details>
    <details class="mv-d" id="mv-bt"><summary>Backtest: how would these rules have done? (about 3 years, cached prices)</summary>
      <div class="mv-tools"><label class="mv-sub" style="margin:0">Cost per side (bps) <input id="bt-cost" class="mv-in" style="width:70px" value="30"></label>
        <button class="mv-btn" id="bt-run">Run backtest</button><span class="mv-sub" id="bt-status" style="margin:0"></span></div><div id="bt-body"></div></details>
    <details class="mv-d" id="mv-sc"><summary>Forward scorecard: how past picks performed since each run</summary>
      <div class="mv-tools"><button class="mv-btn" id="sc-load">Load scorecard</button><span class="mv-sub" id="sc-status" style="margin:0"></span></div><div id="sc-body"></div></details>
    <div class="mv-sub" id="mv-sys" style="margin-top:12px"></div>
    <p class="mv-sub" style="margin-top:8px">Screening output from Yahoo data (about 15 minutes delayed), not investment advice. Returns are price returns adjusted for splits and dividends; 2Y/3Y show “—” when a stock has less history.
      Rules are not guaranteed to work: see the backtest section for what the data shows and its limits.</p>`;
  ($('panels') || document.body).appendChild(panel);

  let DATA = null, VIEW = 'cum', timer = null, BTIMER = null;
  const PL = () => ({ cap: parseFloat($('pl-cap').value) || 0, risk: parseFloat($('pl-risk').value) || 0, max: parseFloat($('pl-max').value) || 100 });
  try { const s = JSON.parse(localStorage.getItem('mv_plan') || 'null'); if (s) { $('pl-cap').value = s.cap; $('pl-risk').value = s.risk; $('pl-max').value = s.max; } } catch (e) {}

  // ---------- cell builders ----------
  const stockCell = (r) => `<td class="stock l"><b>${esc(r.symbol)}</b><div class="mv-na" style="font-size:11px">${esc(r.name)}</div><div class="mv-sm">${esc(r.sector)}</div></td>`;
  const retCells = (r) => (VIEW === 'cum' ? HZ.map((k) => `<td>${pc(r.returns[k])}</td>`) : MON.map((k) => `<td>${pc(r.monthly[k])}</td>`)).join('');
  const retHead = () => (VIEW === 'cum' ? HZ : MON.map((k) => k.replace('M-', 'Month −'))).map((k) => `<th>${k}</th>`).join('');
  const sup = (t) => { const s = t && t.supertrend; return s ? `<span class="${s.dir === 'green' ? 'pos' : 'neg'}"><b>${s.dir === 'green' ? '▲ Green' : '▼ Red'}</b></span> <span class="mv-sm">${inr(s.line, 0)} · ${s.days_in_trend}d</span>` : NA; };
  const rsiCell = (t) => { const v = t && t.rsi; if (!v) return NA; const c = v.value >= 70 ? 'color:var(--marigold)' : v.value <= 30 ? 'color:var(--jade)' : ''; return `<span style="${c}">${num(v.value)}</span>`; };
  const macd = (t) => { const m = t && t.macd; return m ? `<span class="${m.color === 'green' ? 'pos' : 'neg'}"><b>${m.color === 'green' ? 'Green' : 'Red'}</b> ${m.rising ? '↑' : '↓'}</span> <span class="mv-sm">${num(m.hist, 2)}</span>` : NA; };
  const ema = (t) => { const e = t && t.ema_w50; if (!e) return `<span class="mv-na" title="needs about 55 weeks of history">—</span>`; const c = e.above ? 'pos' : 'neg';
    return `<span class="${c}"><b>${inr(e.value, 0)}</b></span> <span class="${c}">${e.gap_pct >= 0 ? '+' : ''}${num(e.gap_pct)}%</span> <span class="mv-sm">(${e.gap_abs >= 0 ? '+' : '−'}₹${Math.abs(e.gap_abs).toLocaleString('en-IN', { maximumFractionDigits: 0 })})</span>`; };
  const flags = (r) => (r.risk_flags && r.risk_flags.length ? r.risk_flags.map((f) => `<span class="mv-pill ${f.sev === 'high' ? 'no' : 'am'}" title="${esc(f.text)}">${esc(f.text)}</span>`).join('') : '<span class="mv-na">none</span>');
  const deliv = (r) => (r.delivery ? `${num(r.delivery.today)}% <span class="mv-sm">avg ${num(r.delivery.avg5)}%</span>` : NA);
  const volx = (r) => (r.volume && r.volume.vol_x != null ? `${num(r.volume.vol_x, 2)}×` : NA);
  const udr = (r) => (r.volume && r.volume.ud_ratio != null ? num(r.volume.ud_ratio, 2) : NA);
  const qual = (q) => (q ? `<span class="mv-pill ${q === 'Pass T1+T2' ? 'ok' : q === 'Fails T1' ? 'no' : 'am'}">${esc(q)}</span>` : NA);
  const secRank = (r) => (r.sector_rank ? `${r.sector_rank}/${r.sector_count}` : NA);
  const G = (g, h) => h.replace('<th', `<th class="g-${g}"`).replace('class="g-' + g + '" class="', 'class="g-' + g + ' ');
  const th = (cls, txt, l) => `<th class="${cls}${l ? ' l' : ''}">${txt}</th>`;
  const td = (cls, html, l) => `<td class="${cls}${l ? ' l' : ''}">${html}</td>`;

  function momTable(m) {
    const P = PL(), n = m.rows.length, expo = Math.min(1, (DATA.regime && DATA.regime.suggested_exposure) || 1);
    const rows = m.rows.map((r) => {
      const alloc = n ? (P.cap * expo) / n : 0, qty = r.price ? Math.floor(alloc / r.price) : 0, pl = r.plan || {};
      return `<tr><td class="l">${r.rank}</td>${stockCell(r)}<td>${inr(r.price)}</td><td>${pc(r.day_change_pct, 2)}</td>${retCells(r)}
      <td><b>${pc(r.signal_12_1)}</b></td><td>${num(r.percentile, 0)}</td>
      <td class="l"><span class="mv-pill ${r.in_top_bucket ? 'ok' : ''}">${r.in_top_bucket ? 'top 10%' : 'outside'}</span></td>
      <td class="l"><span class="mv-pill ${r.status === 'NEW' ? 'ok' : r.status === 'HOLD' ? 'am' : ''}">${esc(r.status)}</span></td>
      ${td('g-tech l', sup(r.tech), 1)}${td('g-tech', rsiCell(r.tech))}${td('g-tech l', macd(r.tech), 1)}${td('g-tech l', ema(r.tech), 1)}
      ${td('g-strength', `${r.pos_months}/${r.months_n}`)}${td('g-strength', num(r.ret_per_vol, 2))}${td('g-strength', pc(r.below_52w_high))}
      ${td('g-strength', pc(r.rs_6m_nifty))}${td('g-strength', pc(r.rs_6m_sector))}${td('g-strength', secRank(r))}${td('g-strength l', qual(r.quality), 1)}
      ${td('g-risk', num(r.vol_12m) + '%')}${td('g-risk', num(r.max_dd_12m) + '%')}${td('g-risk', volx(r))}${td('g-risk', udr(r))}${td('g-risk', deliv(r))}${td('g-risk', num(r.turnover_cr))}${td('g-risk l', flags(r), 1)}
      ${td('g-plan', num(pl.atr_pct) + '%')}${td('g-plan', inr(pl.atr_stop))}${td('g-plan', inr(pl.risk_per_share_atr))}${td('g-plan', String(qty))}${td('g-plan', inr(qty * r.price, 0))}</tr>`;
    }).join('');
    return `<div class="mv-wrap"><table class="mv" id="tbl-mom"><tr><th class="l">#</th><th class="l stock">Stock</th><th>Price</th><th>Day</th>${retHead()}
      <th>12-1 signal</th><th>Pctl</th><th class="l">Bucket</th><th class="l">vs last month</th>
      ${th('g-tech', 'Supertrend (D)', 1)}${th('g-tech', 'RSI(14) D')}${th('g-tech', 'MACD hist (D)', 1)}${th('g-tech', 'Weekly 50 EMA · gap', 1)}
      ${th('g-strength', 'Up months')}${th('g-strength', 'Return/vol')}${th('g-strength', 'vs 52W high')}${th('g-strength', 'RS vs Nifty 6M')}${th('g-strength', 'RS vs sector 6M')}${th('g-strength', 'Sector rank')}${th('g-strength', 'Quality', 1)}
      ${th('g-risk', 'Vol 12M')}${th('g-risk', 'Max DD 12M')}${th('g-risk', 'Vol ×20d')}${th('g-risk', 'Up/down vol')}${th('g-risk', 'Delivery %')}${th('g-risk', 'Traded ₹cr')}${th('g-risk', 'Risk flags', 1)}
      ${th('g-plan', 'ATR %')}${th('g-plan', 'ATR stop')}${th('g-plan', 'Risk/share')}${th('g-plan', 'Equal-wt qty')}${th('g-plan', 'Position')}</tr>${rows}</table></div>`;
  }

  function mrTable(m) {
    const P = PL();
    const sig = (r) => `<span class="mv-pill ${r.full_signal ? 'ok' : r.signals_met >= 2 ? 'am' : ''}">${r.signals_met}/3${r.full_signal ? ' ✔ full' : ''}</span>`;
    const rows = m.rows.map((r) => {
      const pl = r.plan || {}, rps = pl.risk_per_share_stop;
      let qty = rps ? Math.floor((P.cap * P.risk / 100) / rps) : 0;
      qty = Math.min(qty, r.price ? Math.floor((P.cap * P.max / 100) / r.price) : 0);
      return `<tr><td class="l">${r.rank}</td>${stockCell(r)}<td>${inr(r.price)}</td><td>${pc(r.day_change_pct, 2)}</td>${retCells(r)}
      <td><b>${num(r.score)}</b></td><td class="l">${sig(r)}</td>
      <td class="l"><span class="mv-pill ${r.confirmed ? 'ok' : ''}" title="close above yesterday's high, or RSI turning up">${r.confirmed ? '✔ confirmed' : 'waiting'}</span></td>
      <td>${rsiCell(r.tech)}</td><td>${num(r.z20, 2)}</td><td>${num(r.pctb, 2)}</td>
      <td>${inr(r.target_price)} <span class="pos">(${r.upside_to_target >= 0 ? '+' : ''}${num(r.upside_to_target)}%)</span></td><td>${inr(r.stop_price)}</td><td>${r.rr_ratio ? num(r.rr_ratio, 1) + ' : 1' : '—'}</td><td>${esc(r.time_stop)}</td>
      ${td('g-tech l', sup(r.tech), 1)}${td('g-tech l', macd(r.tech), 1)}${td('g-tech l', ema(r.tech), 1)}
      ${td('g-strength l', qual(r.quality), 1)}${td('g-strength', secRank(r))}${td('g-strength', pc(r.tech && r.tech.high52 ? r.tech.high52.below_pct : null))}${td('g-strength', pc(r.rs_6m_nifty))}
      ${td('g-risk', pc(r.worst_day_21d))}${td('g-risk', volx(r))}${td('g-risk', udr(r))}${td('g-risk', deliv(r))}${td('g-risk l', flags(r), 1)}
      ${td('g-plan', inr(pl.atr_stop))}${td('g-plan', inr(rps))}${td('g-plan', String(qty))}${td('g-plan', inr(qty * r.price, 0))}${td('g-plan', P.cap ? num((qty * r.price) / P.cap * 100) + '%' : '—')}</tr>`;
    }).join('');
    return `<div class="mv-wrap"><table class="mv" id="tbl-mr"><tr><th class="l">#</th><th class="l stock">Stock</th><th>Price</th><th>Day</th>${retHead()}
      <th>Score</th><th class="l">Signals met</th><th class="l">Reversal</th><th>RSI(14) D</th><th>Z-score 20d</th><th>%B</th><th>Target (20d avg)</th><th>Loss stop</th><th>Reward:risk</th><th>Time stop</th>
      ${th('g-tech', 'Supertrend (D)', 1)}${th('g-tech', 'MACD hist (D)', 1)}${th('g-tech', 'Weekly 50 EMA · gap', 1)}
      ${th('g-strength', 'Quality', 1)}${th('g-strength', 'Sector rank')}${th('g-strength', 'vs 52W high')}${th('g-strength', 'RS vs Nifty 6M')}
      ${th('g-risk', 'Worst day 21d')}${th('g-risk', 'Vol ×20d')}${th('g-risk', 'Up/down vol')}${th('g-risk', 'Delivery %')}${th('g-risk', 'Risk flags', 1)}
      ${th('g-plan', 'ATR stop')}${th('g-plan', 'Risk/share')}${th('g-plan', 'Qty (risk-sized)')}${th('g-plan', 'Position')}${th('g-plan', '% of capital')}</tr>${rows}</table></div>`;
  }

  function csv(tbl, name) {
    const lines = [...document.querySelectorAll('#' + tbl + ' tr')].map((tr) => [...tr.children].filter((c) => c.offsetParent !== null || true).map((c) => '"' + c.innerText.replace(/\n/g, ' ').replace(/"/g, '""') + '"').join(','));
    const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/csv' })); a.download = name; a.click();
  }

  function ordersBox(m) {
    const P = PL(), n = m.rows.length, expo = Math.min(1, (DATA.regime && DATA.regime.suggested_exposure) || 1);
    const per = n ? (P.cap * expo) / n : 0;
    const buys = m.rows.filter((r) => m.first_run || r.status === 'NEW').map((r) => ({ sym: r.symbol, qty: Math.floor(per / r.price), px: r.price }));
    const holds = m.rows.filter((r) => r.status === 'HOLD').length;
    const sells = m.exited || [];
    if (!P.cap) return '';
    return `<div class="mv-card"><h4>Monthly rebalance orders (assumes you hold last month's list, equal weight, exposure ${Math.round(expo * 100)}% of ₹${P.cap.toLocaleString('en-IN')})</h4>
      <div><b class="pos">BUY</b> ${m.first_run ? '(first run: the whole list is new) ' : ''}${buys.length ? buys.map((b) => `${esc(b.sym)} × ${b.qty} @ ${inr(b.px)}`).join(' · ') : 'none'}</div>
      <div><b class="neg">SELL</b> ${sells.length ? sells.map(esc).join(', ') + ' <span class="mv-sm">(quantity = what you hold)</span>' : 'none'}</div>
      <div><b>HOLD</b> ${holds} stocks <span class="mv-sm">· per-stock budget ${inr(per, 0)} · <a href="#" id="csv-orders" style="color:var(--marigold)">download orders CSV</a></span></div></div>`;
  }

  function render() {
    if (!DATA) return;
    const mo = DATA.momentum, mr = DATA.meanrev, rg = DATA.regime, cf = DATA.config;
    $('mv-meta').textContent = `Prices as of ${DATA.data_as_of} · ${DATA.with_prices}/${DATA.universe_size} stocks`;
    const col = { GREEN: 'var(--jade)', AMBER: 'var(--marigold)', RED: 'var(--rose)' }[rg.state] || 'var(--paper-dim)', br = rg.breadth || {};
    $('mv-regime').innerHTML = `<div class="mv-regime"><div class="st" style="color:${col}">${esc(rg.state)}</div>
      <div style="flex:1;min-width:280px"><div style="font-size:13px"><b>Momentum crash-risk banner</b> (${esc(rg.index_used || 'no index')}) — ${esc(rg.action || rg.note || '')}</div>
      ${rg.vol_6m_pct !== undefined ? `<div class="mv-sub" style="margin:3px 0 0">Index 6M volatility ${num(rg.vol_6m_pct)}% (3-yr median ${num(rg.vol_3y_median_pct)}%) · 12M drawdown ${num(rg.drawdown_12m_pct)}% · last 20 days ${num(rg.index_20d_return_pct)}% · above 200-day average: ${rg.index_above_200dma ? 'yes' : 'no'}</div>
      <div class="mv-sub" style="margin:3px 0 0">Breadth: <b>${num(br.above_200_pct)}%</b> of stocks above 200-day, <b>${num(br.above_50_pct)}%</b> above 50-day, ${num(br.up_1m_pct)}% up over 1 month · India VIX <b>${rg.vix == null ? 'n/a' : num(rg.vix)}</b>
      · list volatility ${num(rg.momentum_book_vol_pct)}% → suggested exposure <b>${rg.suggested_exposure == null ? '—' : Math.round(rg.suggested_exposure * 100) + '%'}</b> (target ${num(rg.target_vol_pct, 0)}% vol)</div>` : ''}</div></div>`;
    const sc = mo.sector_counts || {}, scs = Object.entries(sc).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${esc(k)} ${v}`).join(' · ');
    $('mv-mom').innerHTML = `<div class="mv-head"><h3>Strategy 1 · Momentum (12-1 rule) — top ${mo.rows.length}</h3><button class="mv-btn" id="csv-mom">Download CSV</button></div>
      <div class="mv-sub">Ranked by the return from 12 months ago to 1 month ago. ${mo.eligible} stocks eligible; top bucket = top ${cf.mom_bucket_pct}% (${mo.bucket_n} stocks). Excluded: ${mo.ineligible.history} short history, ${mo.ineligible.liquidity} below ₹${cf.min_turnover_cr} cr average daily traded value.
      ${mo.first_run ? 'First run: NEW/HOLD labels start from next month.' : ''} ${cf.sector_cap ? `Sector cap ${cf.sector_cap}: skipped ${(mo.skipped_cap || []).length} stock(s).` : ''} ${cf.quality_gate ? `Quality gate on: skipped ${mo.skipped_quality}.` : ''}<br>Sector mix: ${scs || '—'}</div>
      ${mo.rows.length ? momTable(mo) : '<div class="empty">No eligible stocks.</div>'}
      ${mo.exited && mo.exited.length ? `<div class="mv-sub">Exited the list since last month: <b>${mo.exited.map(esc).join(', ')}</b></div>` : ''}`;
    $('mv-orders').innerHTML = ordersBox(mo);
    $('mv-mr').innerHTML = `<div class="mv-head"><h3>Strategy 2 · Mean Reversion — best ${mr.rows.length}</h3><button class="mv-btn" id="csv-mr">Download CSV</button></div>
      <div class="mv-sub">Oversold snap-back candidates: 1-month return in the bottom ${cf.mr_bucket_pct}%, z-score ≤ ${cf.mr_z_max}, RSI(14) ≤ ${cf.mr_rsi_max}. <b>${mr.full_signal}</b> stock(s) meet all three now; the rest are the closest (see “Signals met”).
      “Reversal” = today closed above yesterday's high or RSI turned up: a sign the fall may be pausing. Target = 20-day average, loss stop ${cf.stop_pct}% below, time stop ${cf.time_stop_days} sessions.
      News-gap crashes excluded: ${mr.excluded_gap.length ? mr.excluded_gap.map(esc).join(', ') : 'none'}. ${cf.confirm_only ? `Unconfirmed skipped: ${mr.skipped_unconfirmed}.` : ''}</div>
      ${mr.rows.length ? mrTable(mr) : '<div class="empty">No eligible stocks.</div>'}`;
    const b = $('mv-banner'), dh = DATA.data_health || {}, notes = [];
    if (DATA.skipped_no_data.length) notes.push(`${DATA.skipped_no_data.length} stock(s) had no price data and were skipped`);
    if (dh.stale_n) notes.push(`${dh.stale_n} stock(s) have stale prices (${(dh.stale || []).slice(0, 5).map(esc).join(', ')})`);
    if (dh.suspicious_n) notes.push(`${dh.suspicious_n} stock(s) show a ≥40% one-day jump, possibly an unadjusted split/bonus (${(dh.suspicious_jumps || []).slice(0, 5).map(esc).join(', ')})`);
    const ex = DATA.extras_status || {};
    if (!ex.delivery) notes.push('delivery % unavailable (NSE file not reachable)');
    if (!ex.events_news) notes.push('results dates / news flags unavailable from Yahoo');
    if (DATA.alerts && DATA.alerts.messages && DATA.alerts.messages.length) notes.push('alerts: ' + DATA.alerts.messages.join(' | '));
    if (notes.length) { b.style.display = ''; b.innerHTML = 'Data notes: ' + notes.join(' · '); } else b.style.display = 'none';
    $('mv-sectors-body').innerHTML = `<table class="mv2"><tr><th>Rank</th><th>Sector (NSE industry)</th><th class="n">Median 6M return</th><th class="n">Stocks</th></tr>${(DATA.sectors || []).map((s) => `<tr><td>${s.rank}</td><td>${esc(s.sector)}</td><td class="n">${pc(s.median_6m)}</td><td class="n">${s.n}</td></tr>`).join('')}</table>`;
    const c1 = $('csv-mom'), c2 = $('csv-mr'), c3 = $('csv-orders');
    if (c1) c1.onclick = () => csv('tbl-mom', 'momentum_top25.csv');
    if (c2) c2.onclick = () => csv('tbl-mr', 'mean_reversion_top20.csv');
    if (c3) c3.onclick = (e) => { e.preventDefault(); const P = PL(), per = (P.cap * Math.min(1, rg.suggested_exposure || 1)) / (mo.rows.length || 1);
      const L = ['action,symbol,quantity,ref_price'].concat(mo.rows.filter((r) => mo.first_run || r.status === 'NEW').map((r) => `BUY,${r.symbol},${Math.floor(per / r.price)},${r.price}`),
        (mo.exited || []).map((s) => `SELL,${s},all,`));
      const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([L.join('\n')], { type: 'text/csv' })); a.download = 'rebalance_orders.csv'; a.click(); };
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
    const q = new URLSearchParams({ quality_gate: $('mv-qg').checked, confirm_only: $('mv-cf').checked, sector_cap: $('mv-cap').value });
    await fetch('/api/mvmr/run?' + q, { method: 'POST' });
    clearInterval(timer); timer = setInterval(poll, 2000);
  }

  // ---------- backtest ----------
  function curveSvg(c) {
    if (!c || !c.dates || !c.dates.length) return '';
    const names = Object.keys(c).filter((k) => k !== 'dates'), pal = { strategy: '#e3a73a', universe_equal_weight: '#3fa889', nifty50: '#a9a396' };
    const all = names.flatMap((n) => c[n]), lo = Math.min(...all), hi = Math.max(...all), W = 680, H = 230, L = 46, R = 140, T = 10, B = 24;
    const x = (i) => L + (i * (W - L - R)) / Math.max(1, c.dates.length - 1), y = (v) => T + (H - T - B) * (1 - (v - lo) / ((hi - lo) || 1));
    let g = [lo, (lo + hi) / 2, hi].map((v) => `<text x="${L - 5}" y="${y(v) + 4}" fill="#a9a396" font-size="10" text-anchor="end">${v.toFixed(0)}</text><line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="#2a2f3a"/>`).join('');
    g += [0, Math.floor(c.dates.length / 2), c.dates.length - 1].map((i) => `<text x="${x(i)}" y="${H - 6}" fill="#a9a396" font-size="10" text-anchor="middle">${esc(c.dates[i])}</text>`).join('');
    names.forEach((n) => { g += `<polyline fill="none" stroke="${pal[n] || '#999'}" stroke-width="${n === 'strategy' ? 2.5 : 1.5}" points="${c[n].map((v, i) => x(i) + ',' + y(v)).join(' ')}"/><text x="${W - R + 6}" y="${y(c[n][c[n].length - 1]) + 4}" fill="${pal[n] || '#999'}" font-size="11">${esc(n.replace(/_/g, ' '))} ${c[n][c[n].length - 1].toFixed(0)}</text>`; });
    return `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px;background:var(--ink);border:1px solid var(--hair);border-radius:3px">${g}</svg><div class="mv-sm">Growth of 100 (after costs for the strategy; the benchmarks have no costs).</div>`;
  }
  const mrow = (n, m) => (m && m.cagr_pct !== undefined ? `<tr><td>${n}</td><td class="n">${pc(m.total_return_pct)}</td><td class="n">${pc(m.cagr_pct)}</td><td class="n">${num(m.vol_pct)}%</td><td class="n">${num(m.sharpe_rf0, 2)}</td><td class="n">${num(m.max_drawdown_pct)}%</td></tr>` : '');
  const mhead = '<tr><th></th><th class="n">Total return</th><th class="n">CAGR</th><th class="n">Volatility</th><th class="n">Sharpe (rf 0)</th><th class="n">Max drawdown</th></tr>';

  function renderBt(b) {
    const m = b.momentum, r = b.meanrev;
    let h = `<div class="mv-card"><h4>Assumptions and limits (read first)</h4><ul style="margin:0;padding-left:18px">${b.assumptions.map((a) => `<li>${esc(a)}</li>`).join('')}</ul></div>`;
    if (m && !m.error) {
      h += `<div class="mv-card"><h4>Momentum (monthly, top 25) · ${esc(m.from)} → ${esc(m.to)} · ${m.months} months</h4>
        <table class="mv2">${mhead}${mrow('Momentum top 25 (after costs)', m.strategy_net)}${mrow('Momentum (before costs)', m.strategy_gross)}${mrow('Equal-weight Nifty 250', m.equal_weight_universe)}${mrow('Nifty 50', m.nifty50)}</table>
        <div class="mv-sub">Beat the equal-weight universe in <b>${num(m.hit_rate_vs_universe_pct)}%</b> of months · average monthly turnover ${num(m.avg_monthly_turnover_pct)}% · best month ${pc(m.best_month_pct)} · worst month ${pc(m.worst_month_pct)}</div>${curveSvg(m.curve)}
        <table class="mv2"><tr><th>Variation</th><th class="n">CAGR</th><th class="n">Max drawdown</th><th class="n">Sharpe</th><th class="n">Turnover/month</th></tr>${(m.sensitivity || []).map((s) => `<tr><td>Top ${s.top_n}${s.skip_last_month ? '' : ', NO skip of the last month (12-0)'}</td><td class="n">${pc(s.cagr_pct)}</td><td class="n">${num(s.max_drawdown_pct)}%</td><td class="n">${num(s.sharpe_rf0, 2)}</td><td class="n">${num(s.avg_turnover_pct)}%</td></tr>`).join('')}</table></div>`;
    } else if (m) h += `<div class="mv-card">Momentum: ${esc(m.error)}</div>`;
    if (r && !r.error) {
      const t = r.trade_stats || {}, ex = t.exits || {};
      h += `<div class="mv-card"><h4>Mean reversion (daily, up to ${r.max_positions} positions) · ${esc(r.from)} → ${esc(r.to)}</h4>
        <table class="mv2">${mhead}${mrow('Mean reversion (after costs)', r.portfolio)}${mrow('Equal-weight Nifty 250', r.equal_weight_universe)}${mrow('Nifty 50', r.nifty50)}</table>
        <div class="mv-sub">${t.trades || 0} trades · win rate <b>${num(t.win_rate_pct)}%</b> · average trade ${pc(t.avg_trade_pct, 2)} (win ${pc(t.avg_win_pct, 2)}, loss ${pc(t.avg_loss_pct, 2)}) · profit factor ${num(t.profit_factor, 2)} · average hold ${num(t.avg_days_held)} days ·
        exits: target ${ex.target || 0}, RSI>50 ${ex['rsi>50'] || 0}, stop ${ex.stop || 0}, time ${ex.time || 0}</div>${curveSvg(r.curve)}
        <table class="mv2"><tr><th>RSI max</th><th>Z max</th><th class="n">Trades</th><th class="n">Win rate</th><th class="n">Avg trade</th><th class="n">CAGR</th><th class="n">Max DD</th></tr>${(r.sensitivity || []).map((s) => `<tr><td>${s.rsi_max}</td><td>${s.z_max}</td><td class="n">${s.trades}</td><td class="n">${num(s.win_rate_pct)}%</td><td class="n">${pc(s.avg_trade_pct, 2)}</td><td class="n">${pc(s.cagr_pct)}</td><td class="n">${num(s.max_drawdown_pct)}%</td></tr>`).join('')}</table>
        <div class="mv-sm">If results swing a lot between neighbouring settings, the rule is fragile: do not trust one lucky combination.</div></div>`;
    } else if (r) h += `<div class="mv-card">Mean reversion: ${esc(r.error)}</div>`;
    $('bt-body').innerHTML = h;
  }
  async function btPoll() {
    const s = await (await fetch('/api/mvmr/backtest/status')).json();
    if (s.status === 'running') { $('bt-status').textContent = 'Running backtest…'; return; }
    clearInterval(BTIMER); $('bt-run').disabled = false;
    if (s.status === 'error') { $('bt-status').textContent = 'Failed: ' + s.error; return; }
    $('bt-status').textContent = 'Done';
    const r = await fetch('/api/mvmr/backtest/results'); if (r.ok) renderBt(await r.json());
  }
  async function btRun() {
    $('bt-run').disabled = true; $('bt-status').textContent = 'Starting…';
    const res = await fetch('/api/mvmr/backtest/run?cost_bps=' + encodeURIComponent($('bt-cost').value || 30), { method: 'POST' });
    if (!res.ok) { $('bt-status').textContent = 'Bad cost value'; $('bt-run').disabled = false; return; }
    clearInterval(BTIMER); BTIMER = setInterval(btPoll, 2500);
  }

  // ---------- scorecard ----------
  async function loadScorecard() {
    $('sc-status').textContent = 'Loading…';
    try {
      const j = await (await fetch('/api/mvmr/scorecard')).json();
      $('sc-status').textContent = `Stored in: ${j.storage || '—'}`;
      $('sc-body').innerHTML = j.runs && j.runs.length ? `<table class="mv2"><tr><th>Run date</th><th>List</th><th class="n">Picks</th><th class="n">Days</th><th class="n">Avg return</th><th class="n">Median</th><th class="n">Hit rate</th><th class="n">After 5d</th><th class="n">After 21d</th><th class="n">Nifty 50</th><th class="n">Excess</th></tr>
        ${j.runs.map((s) => `<tr><td>${esc(s.run_date)}</td><td>${esc(s.label)}</td><td class="n">${s.priced}/${s.picks}</td><td class="n">${s.days_since ?? '—'}</td><td class="n">${pc(s.avg_return_pct, 2)}</td><td class="n">${pc(s.median_return_pct, 2)}</td><td class="n">${num(s.hit_rate_pct)}%</td><td class="n">${pc(s.after_5d_avg_pct, 2)}</td><td class="n">${pc(s.after_21d_avg_pct, 2)}</td><td class="n">${pc(s.nifty_return_pct, 2)}</td><td class="n">${pc(s.excess_pct, 2)}</td></tr>`).join('')}</table><div class="mv-sm">${esc(j.note || '')}</div>`
        : `<div class="mv-sub">${esc(j.note || 'No runs logged yet.')}</div>`;
    } catch (e) { $('sc-status').textContent = 'Failed to load'; }
  }

  async function sysInfo() {
    try {
      const c = await (await fetch('/api/mvmr/config')).json();
      $('mv-sys').innerHTML = `Storage: <b>${esc(c.storage)}</b> · Alerts: <b>${c.alert_channels && c.alert_channels.length ? esc(c.alert_channels.join(' + ')) : 'not configured'}</b> ${c.alert_channels && c.alert_channels.length ? '<a href="#" id="al-test" style="color:var(--marigold)">send test alert</a>' : ''} · Auto-run: <b>${c.schedule ? esc(c.schedule) + ' IST (weekdays)' : 'off'}</b>`;
      const t = $('al-test'); if (t) t.onclick = async (e) => { e.preventDefault(); const r = await fetch('/api/mvmr/alerts/test', { method: 'POST' }); t.textContent = r.ok ? 'sent ✔' : 'failed'; };
    } catch (e) {}
  }

  $('run-mvmr').addEventListener('click', start);
  $('bt-run').addEventListener('click', btRun);
  $('sc-load').addEventListener('click', loadScorecard);
  panel.querySelectorAll('.mv-tools [data-v]').forEach((b) => b.addEventListener('click', () => {
    VIEW = b.dataset.v; panel.querySelectorAll('.mv-tools [data-v]').forEach((x) => x.classList.toggle('on', x === b)); render();
  }));
  panel.querySelectorAll('.mv-tools [data-g]').forEach((b) => b.addEventListener('click', () => {
    const on = !b.classList.contains('on'); b.classList.toggle('on', on); panel.classList.toggle('hide-' + b.dataset.g, !on);
  }));
  ['pl-cap', 'pl-risk', 'pl-max'].forEach((id) => $(id).addEventListener('input', () => { try { localStorage.setItem('mv_plan', JSON.stringify(PL())); } catch (e) {} render(); }));
  loadCached(); poll(); sysInfo();
})();
