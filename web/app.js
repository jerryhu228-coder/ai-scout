'use strict';

const $ = selector => document.querySelector(selector);
const html = value => String(value ?? '').replace(/[&<>"']/g,
  c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const icon = name => `<svg class="icon" aria-hidden="true"><use href="icons.svg#${name}"/></svg>`;
const pct = n => n == null ? '—' : `${n > 0 ? '+' : ''}${n.toFixed(2)}%`;
const num = n => n.toLocaleString('en-US');
const STORAGE = 'ai-scout.signals.v1';
const names = {
  Cybersecurity: '网络安全',
  Video_Multimodal: '视频与多模态',
  Coding_DevTools: '编程与开发工具',
  Agents_Workflow: '智能体与工作流',
  Bio_Healthcare: '生物医疗',
  Robotics_Embodied: '机器人与具身智能',
  Quantum: '量子计算',
  Legal_Finance_SaaS: '法律金融与 SaaS',
  Chips_HBM_Infra: '芯片与算力基建'
};
const label = key => names[key] || key;
const trackKeys = Object.keys(names);
let signals = [], toastTimeout;

const framework = new Map();
const liveNode = id => framework.get(id)?.status === 'live' ? framework.get(id) : null;
const indicators = new Map();

// 详情和异动榜共用一轮请求，同一份文件只加载一次。
const metricFiles = new Map();
function metricFile(name) {
  if (!/^[\w-]+\.json$/.test(name)) throw Error('指标文件名无效');
  if (!metricFiles.has(name)) {
    metricFiles.set(name,fetch('../output/'+name,{cache:'no-store'}).then(res => {
      if (!res.ok) throw Error('HTTP '+res.status);
      return res.json();
    }));
  }
  return metricFiles.get(name);
}

function indicatorTag(item) {
  return `<span class="indicator-tag" title="建议观察频率"><b>${html(item.id)}</b>${html(item.frequency)}</span>`;
}

function indicatorFields(item) {
  return `<dl class="indicator-fields">
    <dt>核心矛盾</dt><dd>${html(item.core_contradiction)}</dd>
    <dt>来源</dt><dd>${html(item.source)}</dd>
    <dt>另类点</dt><dd>${html(item.alt_edge)}</dd>
  </dl>`;
}

function indicatorLogic(id, key = id) {
  const item = indicators.get(id);
  if (!item || item.status === 'pending') return '';
  return `<details class="node-info indicator-logic" id="logic-${key}" data-indicator="${id}">
    <summary>指标逻辑${indicatorTag(item)}</summary>
    <p>${html(item.name)}</p>${indicatorFields(item)}
  </details>`;
}

function candidateCard(item) {
  return `<article class="panel node-card candidate" data-indicator="${html(item.id)}">
    <div class="candidate-meta">${indicatorTag(item)}${html(item.automation_level)}<span class="pending">待接入</span></div>
    <h3>指标逻辑</h3>
    ${indicatorFields(item)}
  </article>`;
}

async function loadRegistry() {
  try {
    const res = await fetch('../output/indicator_registry.json', {cache:'no-cache'});
    if (!res.ok) throw Error(`HTTP ${res.status}`);
    const rows = await res.json();
    const fields = ['id','name','frequency','source','core_contradiction','alt_edge','automation_level',
      'timing_type','timing_label','timing_reason'];
    if (!Array.isArray(rows) || !rows.length || rows.some(item =>
        !fields.every(k => typeof item?.[k] === 'string' && item[k].trim()) ||
        !['leading','coincident'].includes(item.timing_type) ||
        !['downstream','midstream','upstream'].includes(item.layer) ||
        !['live','benchmark','pending'].includes(item.status)) ||
        new Set(rows.map(item => item.id)).size !== rows.length) throw Error('指标配置不完整或编号重复');
    for (const item of rows) indicators.set(item.id, item);
  } catch (error) {
    const warning = $('#registry-warning');
    warning.textContent = `指标注册表不可用 · ${error.message}。仍显示原有因子与快照。`;
    warning.hidden = false;
  }
}

// 快照刷新时分别保留数据明细和指标逻辑的展开状态。
const lastMarkup = new WeakMap();
function replaceCards(container, markup) {
  if (lastMarkup.get(container) === markup) return;
  lastMarkup.set(container,markup);
  const expanded = [...container.querySelectorAll('details[open]')].map(el => el.id || el.querySelector('summary')?.textContent);
  const focused = document.activeElement?.dataset?.history;
  const drawer = $('#metric-drawer');
  const scroll = drawer.open ? drawer.scrollTop : null;
  container.innerHTML = markup;
  for (const panel of container.querySelectorAll('details')) {
    if (expanded.includes(panel.id || panel.querySelector('summary')?.textContent)) panel.open = true;
  }
  if (focused) container.querySelector('select[data-history="'+focused+'"]')?.focus({preventScroll:true});
  if (scroll !== null && drawer.scrollTop !== scroll) drawer.scrollTop = scroll;
}

const downstream = new Map();

function downstreamDetails(id, item) {
  if (id === 'D1') {
    const rows = Object.entries(item.packages).map(([name,p]) =>
      `<tr><td>${html(name)}</td><td>${countText(p.weekly_downloads)}</td><td>${pct(p.wow_pct)}</td></tr>`);
    return `<details class="node-info" id="sdk-packages">
      <summary>各包下载量与周环比</summary>
      <table class="gpu-table"><thead><tr><th>npm 包</th><th>近 7 天</th><th>周环比</th></tr></thead>
        <tbody>${rows.join('')}</tbody></table>
      <p>周环比超过 5% 或连续两周增长为加速，连续三周下降为降温预警，其余为平稳。</p>
    </details>`;
  }
  return `<details class="node-info" id="cve-latest">
    <summary>最新公告与统计口径</summary>
    <p>近 7 天新增中，高危或严重共 ${countText(item.high_critical_7d_count)} 条。</p>
    ${item.latest.map(row => `<p><a class="accent" href="https://nvd.nist.gov/vuln/detail/${encodeURIComponent(row.id)}"
      target="_blank" rel="noopener noreferrer">${html(row.id)} ↗</a> · ${html(row.published.slice(0,10))} · ${html(row.severity)}</p>
      <p lang="en">${html(row.summary)}</p>`).join('')}
    <p>高危和严重占比以近 30 天全部命中记录为分母，其中 ${countText(item.unrated_count)} 条暂未评级。折线仅含最近 28 天。</p>
    <p>近 7 天新增较前三周均值（${item.previous_3w_avg.toFixed(2)} 条）增长至少 ${html(item.acceleration_threshold_pct)}% 时提示网安需求催化。基数为零时不计算增速。</p>
  </details>`;
}

function snapshotWarning(id, label, error) {
  if (!error) return '';
  return `<details class="status-warning" id="warning-${id}"><summary>${label}</summary>${html(error)}</details>`;
}

function downstreamCard(id, item) {
  const sdk = id === 'D1';
  const title = indicators.get(id)?.name || (sdk ? 'AI 核心 SDK 周下载量（npm）' : 'AI 相关 CVE 周新增数');
  const labels = sdk ? {normal:'加速', elevated:'平稳', high:'降温预警'} :
    {normal:'平稳', elevated:'网安需求催化'};
  const ready = Boolean(item.trend_series?.length);
  const level = ready && !item.stale && Object.hasOwn(labels,item.signal_level) ? item.signal_level : 'unknown';
  const state = labels[level] || (ready ? '历史快照' : '暂无数据');
  const heading = `<div class="node-heading">
    <h3>${icon(sdk ? 'code' : 'shield')}${html(title)}</h3>
    <span class="load-flag ${level}"><i></i>${state}</span>
  </div>`;
  const warning = snapshotWarning(id, item.stale ? '更新失败，沿用上次快照' :
    ready ? '已切换备用来源' : '抓取失败', item.error);
  if (!ready) return heading + warning + indicatorLogic(id);
  const stats = sdk ? [
    ['近 7 天下载量', num(item.total_weekly_downloads)], ['周环比', pct(item.wow_pct)]
  ] : [
    ['近 7 天新增', num(item.last_7d_count)], ['近 30 天新增', num(item.last_30d_count)]
  ];
  const context = sdk ? `四包合计 · 前一周 ${num(item.trend_series.at(-2))} 次` :
    `30 天高危 / 严重 ${num(item.high_critical_count)} 条（${share(item.high_critical_pct)}）<span>周新增较前三周均值 ${pct(item.growth_pct)}</span>`;
  const trend = `近 ${item.trend_series.length} 周${sdk ? '下载量' : '新增 CVE'}`;
  return `${heading}
    <div class="alt-source" title="抓取于 ${snapshotTime(item.fetched_at)}">${html(item.source)} · 截至 ${html(item.end_date)} UTC</div>
    ${warning}
    <dl class="alt-stats">${stats.map(([k,v])=>`<div><dt>${k}</dt><dd>${v}</dd></div>`).join('')}</dl>
    <p class="alt-context">${context}</p>
    ${downstreamDetails(id,item)}
    ${indicatorLogic(id)}
    <div class="alt-caption">${trend}<span>按周截止日</span></div>
    <div class="trend-plot">
      <canvas id="${id}-chart" role="img" aria-label="${trend} · ${item.trend_series.map(num).join('，')}"></canvas>
      <div class="backup"></div>
    </div>`;
}

function checkDownstream(id, item) {
  const sdk = id === 'D1', n = sdk ? 8 : 4;
  const series = item?.trend_series;
  const count = v => Number.isSafeInteger(v) && v >= 0;
  if (!Array.isArray(series) || series.length !== n || !series.every(count) ||
      item.week_ends?.length !== n || !item.week_ends.every(s => /^\d{4}-\d{2}-\d{2}$/.test(s)) ||
      item.week_ends.at(-1) !== item.end_date ||
      (sdk ? series.at(-1) !== item.total_weekly_downloads || !item.packages :
        series.at(-1) !== item.last_7d_count || !count(item.last_30d_count) ||
        !count(item.high_critical_count) || !Array.isArray(item.latest))) {
    throw Error(item?.error || '下游快照缺少完整周数据');
  }
}

async function loadDownstream() {
  let data, error;
  try {
    data = await metricFile('downstream_metrics.json');
  } catch (e) { error = e; }
  readIndicators(['D3','D4'], data, error);
  for (const [id,fallback] of [['D1','sdk_downloads'],['D2','ai_cves']]) {
    const field = indicators.get(id)?.data_ref?.split('#/')[1] || fallback;
    const old = downstream.get(id);
    let item = data?.[field], markup;
    try {
      if (error) throw error;
      checkDownstream(id, item);
      if (JSON.stringify(old) === JSON.stringify(item)) continue;
      markup = downstreamCard(id, item);
    } catch (e) {
      item = {...old, stale:Boolean(old?.fetched_at), error:e.message};
      markup = downstreamCard(id, item);
    }
    downstream.set(id, item);
    replaceCards($(`#alt-${id}`), markup);
  }
}

function pendingCard(node) {
  const {id, group, name, segments, stage, core_driver, consensus_anchor, metric_summary} = node;
  const hardware = group === 'hardware';
  return `<article class="panel node-card" data-node="${html(id)}">
    <div class="node-heading">
      <h3>${node.icon ? icon(html(node.icon)) : ''}${html(name)}
        ${group === 'cloud' ? `<small>${html(segments)}</small>` : ''}</h3>
      <span class="pending">待接入</span>
    </div>
    ${hardware ? `<p class="segments-label">${html(segments)}</p><p class="driver">${html(core_driver)}</p>` : ''}
    <dl class="metric-fields">${metric_summary.map(metric =>
      `<div><dt>${html(metric)}</dt><dd>—</dd></div>`).join('')}</dl>
    <details class="node-info">
      <summary>观察要点</summary>
      ${hardware ? '' : `<p>${html(core_driver)}</p>`}
      <p>阶段 · ${html(stage)}</p><p>预期锚点 · ${html(consensus_anchor)}</p>
    </details>
  </article>`;
}

function tsmcCard(node, item) {
  const latest = item.monthly.at(-1);
  const labels = {normal:'景气高位', elevated:'动能趋缓', high:'下行预警'};
  const level = latest && !item.error && Object.hasOwn(labels, item.signal_level) ? item.signal_level : 'unknown';
  const state = labels[level] || (latest ? '历史快照' : '暂无数据');
  const heading = `<div class="node-heading">
    <h3>${icon('chip')}${html(node.name)}</h3>
    <span class="load-flag ${level}" title="${html(item.signal_reason)}"><i></i>${state}</span>
  </div>`;
  const warning = snapshotWarning('U1', latest ? '更新失败，沿用上次快照' : '抓取失败', item.error);
  if (!latest) return `${heading}<p class="segments-label">台积电 · 合并营收</p>${warning}`;
  const language = item.source_url?.includes('/chinese/') ? 'chinese' : 'english';
  const source = `https://investor.tsmc.com/${language}/monthly-revenue/${latest.ym.slice(0,4)}`;
  return `${heading}
    <div class="tsmc-source"><a href="${source}" target="_blank" rel="noopener noreferrer">台积电 TSMC ↗</a>
      <time datetime="${latest.ym}">${latest.ym}</time></div>
    <dl class="tsmc-values">
      <div><dt>${html(node.metric_summary[0])}</dt><dd>${latest.revenue_ntd_billion.toFixed(3)}</dd></div>
      <div><dt>${html(node.metric_summary[1])}</dt><dd class="${level}">${yoyText(latest.yoy_pct)}</dd></div>
    </dl>
    <div class="tsmc-caption">近 6 个月同比<span>最新环比 ${pct(latest.mom_pct)}</span></div>
    <div class="tsmc-trend trend-plot">
      <canvas id="tsmc-chart" role="img" aria-label="台积电月度营收同比趋势，数据见下方月度明细"></canvas>
      <div class="backup"></div>
    </div>
    ${warning}
    <details class="node-info" id="tsmc-monthly">
      <summary>月度明细与口径</summary>
      <table class="gpu-table">
        <thead><tr><th>月份</th><th>NT$B</th><th>同比</th><th>环比</th></tr></thead>
        <tbody>${item.monthly.map(r => `<tr><td>${r.ym}</td><td>${r.revenue_ntd_billion.toFixed(3)}</td>
          <td>${yoyText(r.yoy_pct)}</td><td>${pct(r.mom_pct)}</td></tr>`).join('')}</tbody>
      </table>
      <p>台积电全公司合并营收，含非 AI 业务。官网披露百万元及同比，环比由相邻两月营收计算。</p>
      <p>信号依据 · ${html(item.signal_reason)}</p>
      <p>${html(node.segments)} · ${html(node.core_driver)}</p>
      <p>预期锚点 · ${html(node.consensus_anchor)}</p>
      <p>抓取于 ${snapshotTime(item.fetched_at)}</p>
    </details>`;
}

const yoyText = n => `${n > 0 ? '+' : ''}${n.toFixed(1)}%`;

async function loadUpstream() {
  const node = liveNode('chips_packaging');
  const card = $('#tsmc');
  if (!node || !card) return;
  let item;
  try {
    const data = await metricFile('upstream_metrics.json');
    const t = newerObservation('U1',data.tsmc?.fetched_at)?.snapshot || data.tsmc;
    if (!Array.isArray(t?.monthly) || t.monthly.length !== 6 || !Array.isArray(t.trend_series) ||
        t.trend_series.length !== 6 || t.monthly.some((r,i) => !/^\d{4}-(0[1-9]|1[0-2])$/.test(r?.ym) ||
          !Number.isFinite(r.revenue_ntd_billion) || !Number.isFinite(r.yoy_pct) ||
          r.yoy_pct !== t.trend_series[i] || (r.mom_pct != null && !Number.isFinite(r.mom_pct)))) {
      throw Error(t?.error || '缺少完整的台积电六个月数据');
    }
    item = t;
  } catch (error) {
    item = {...(node.tsmc || archivedReadings.get('U1')?.snapshot || {monthly:[], trend_series:[]}), error:error.message};
  }
  if (JSON.stringify(node.tsmc) === JSON.stringify(item)) return;
  node.tsmc = item;
  node.trend_series = item.trend_series;
  replaceCards(card, tsmcCard(node, item) + indicatorLogic('U1'));
}

async function loadBenchmarks(nodes) {
  // 基准只补充标为 benchmark 的节点，独立于上游实测快照。
  try {
    const res = await fetch('../output/upstream_benchmarks.json', {cache:'no-cache'});
    if (!res.ok) return;
    const rows = await res.json();
    if (!Array.isArray(rows)) return;
    for (const node of nodes) {
      if (node.layer !== 'upstream' || node.status !== 'benchmark') continue;
      const row = rows.find(r => r?.id === node.id && r.status === 'benchmark');
      if (!row || !['name','status_label','cadence','proxy_source','core_driver','kill_switch']
          .every(k => typeof row[k] === 'string' && row[k].trim()) ||
          ![row.key_metrics,row.watch_points].every(list => Array.isArray(list) && list.length &&
            list.every(v => typeof v === 'string' && v.trim())) || !Array.isArray(row.trend_series)) continue;
      Object.assign(node, row, {metric_summary:row.key_metrics});
    }
  } catch {
    // 由各卡片单独显示配置读取失败，保留 TSMC 和其他层级。
  }
}

function benchmarkCard(node) {
  const {id, name, segments, status_label, core_driver, key_metrics, cadence, proxy_source,
    watch_points, kill_switch} = node;
  const logic = indicatorLogic({physical_infra:'U5', hbm:'U6'}[id]);
  const heading = `<div class="node-heading">
    <h3>${icon(html(node.icon))}${html(name)}</h3>
    <span class="benchmark-badge">${html(id === 'interconnect' ? '行业参考口径' : status_label || '基准追踪')}</span>
  </div><p class="segments-label">${html(segments)}</p>`;
  if (!key_metrics) {
    return `<article class="panel node-card benchmark" data-node="${html(id)}">${heading}
      <p class="status-warning">基准配置暂不可用，请检查 upstream_benchmarks.json。</p>${logic}</article>`;
  }
  return `<article class="panel node-card benchmark" data-node="${html(id)}">
    ${heading}
    <dl class="benchmark-basis">
      <dt>驱动假设</dt><dd>${html(core_driver)}</dd>
      <dt>更新频率</dt><dd>${html(cadence)}</dd>
      <dt>代理来源</dt><dd>${html(proxy_source)}</dd>
    </dl>
    <dl class="metric-fields" aria-label="追踪指标">${key_metrics.map(metric =>
      `<div><dt>${html(metric)}</dt><dd>—</dd></div>`).join('')}</dl>
    ${logic}
    <details class="node-info watch-points">
      <summary>观察要点</summary>
      <ul>${watch_points.map(point => `<li>${html(point)}</li>`).join('')}</ul>
    </details>
    <details class="node-info kill-switch">
      <summary>证伪红线（Kill Switch）</summary>
      <p>${html(kill_switch)}</p>
    </details>
    <div class="benchmark-trend" data-series="trend_series">
      <canvas id="${html(id)}-trend" hidden aria-label="${html(name)}历史趋势"></canvas>
      <span>${icon('chart')}历史趋势</span><span>待季报/月度更新</span>
    </div>
  </article>`;
}

async function loadFramework() {
  try {
    const res = await fetch('framework_template.json', {cache:'no-cache'});
    if (!res.ok) throw Error(`HTTP ${res.status}`);
    const nodes = await res.json();
    if (!Array.isArray(nodes) || !nodes.length || nodes.some(n => !n?.id || !n.name ||
        !['pending','live','benchmark'].includes(n.status) || !Array.isArray(n.metric_summary))) {
      throw Error('节点配置不完整');
    }
    await loadBenchmarks(nodes);
    for (const node of nodes) framework.set(node.id, node);
  } catch (error) {
    const warning = $('#template-warning');
    warning.textContent = `产业链模板不可用 · ${error.message}。市场快照仍可查看。`;
    warning.hidden = false;
  }
}

function sourceCell(r) {
  if (r.manual) {
    try {
      const link = new URL(r.source);
      if (['http:', 'https:'].includes(link.protocol))
        return `<a class="accent" href="${html(link.href)}" target="_blank" rel="noopener noreferrer">${html(link.hostname)} ↗</a>`;
    } catch { /* 来源也可以是纯文本。 */ }
  }
  return html(r.source);
}

function renderManualSignals() {
  $('.manual-panel').hidden = !signals.length;
  $('#manual-list').innerHTML = signals.map(r => `<li>
    <div><span class="manual-tag">${html(label(r.tracks[0]))}</span>${html(r.title)}
      <p class="sub">${html(r.pub_date)} · ${sourceCell(r)}</p>
      ${r.note ? `<p class="note">${html(r.note)}</p>` : ''}
    </div>
    <button class="remove" data-remove="${html(r.id)}">删除信号</button>
  </li>`).join('');
}

function toast(text) {
  clearTimeout(toastTimeout);
  ($('dialog[open]') || document.body).append($('#toast'));
  $('#toast').textContent = text;
  $('#toast').hidden = false;
  toastTimeout = setTimeout(() => $('#toast').hidden = true, 3200);
}

function readSignals() {
  const local = JSON.parse(localStorage.getItem(STORAGE) || '[]');
  return local.filter(r => r?.manual && Array.isArray(r.tracks) && Array.isArray(r.models));
}

function save(next) {
  localStorage.setItem(STORAGE, JSON.stringify(next));
  signals = next;
}

function submitSignal(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const fields = Object.fromEntries([...new FormData(form)].map(([k,v]) => [k, v.trim()]));
  if (!fields.title || !fields.source || !trackKeys.includes(fields.track)) {
    $('#form-error').textContent = '请填写标题、所属赛道和来源。';
    return;
  }
  const now = new Date();
  const pub_date = [now.getFullYear(), now.getMonth()+1, now.getDate()].map(v => String(v).padStart(2,'0')).join('-');
  const record = {
    id: `manual-${now.getTime()}`, manual: true, pub_date,
    quarter: `${now.getFullYear()}Q${1 + Math.floor(now.getMonth()/3)}`,
    title: fields.title, source: fields.source, note: fields.note, tracks: [fields.track], models: []
  };
  try { save([record, ...readSignals()]); }
  catch {
    $('#form-error').textContent = '浏览器未能保存信号，请检查本地存储权限或剩余空间。';
    return;
  }
  form.reset();
  $('#feed').close();
  renderManualSignals();
  navigate('#signals');
  $('.manual-panel').scrollIntoView({block:'nearest'});
  toast('已保存至本机信号中心');
}

function updateThemeIcon() {
  $('#theme').innerHTML = icon(document.documentElement.dataset.theme === 'light' ? 'moon' : 'sun');
}

function bindControls() {
  $('#theme').onclick = () => {
    const root = document.documentElement;
    root.dataset.theme = root.dataset.theme === 'light' ? 'dark' : 'light';
    try { localStorage.setItem('ai-scout.theme', root.dataset.theme); } catch {}
    updateThemeIcon();
    document.dispatchEvent(new Event('scout-theme'));
    drawCharts();
  };
  $('#feed-form').onsubmit = submitSignal;
  $('#feed-form select').innerHTML = trackKeys.map(k =>
    `<option value="${k}">${label(k)} · ${k}</option>`).join('');
  document.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    const d = button.dataset;
    if ('add' in d) {
      $('#form-error').textContent = '';
      const selected = activeSector?.key === 'early' ? 'Quantum' : activeSector?.key;
      if (trackKeys.includes(selected)) $('#feed-form select').value = selected;
      else if (activeSector?.layer === 'upstream') $('#feed-form select').value = 'Chips_HBM_Infra';
      $('#feed').showModal();
    } else if ('close' in d) {
      $('#feed').close();
    } else if (d.remove && confirm('删除这条手动信号？')) {
      try {
        save(readSignals().filter(r => r.id !== d.remove));
        renderManualSignals();
      } catch { toast('未能删除，请检查浏览器本地存储权限。'); }
    }
  });
  bindNavigation();
  bindAlerts();
  window.addEventListener('storage', event => {
    if (event.key !== STORAGE && event.key !== null) return;
    try { signals = readSignals(); }
    catch { toast('无法更新本地手动信号'); return; }
    renderManualSignals();
  });
  $('#chart-lib').addEventListener('load', () => drawCharts());
  updateThemeIcon();
}

const statusSites = {OpenAI:'https://status.openai.com', Anthropic:'https://status.anthropic.com'};

// 同一指标的多个数值沿用同一组日期。不同单位在卡片内切换，避免共用纵轴。
const marketTrends = {
  sec_cyber_105: {id:'D17', fields:[['count_30d','近 30 天重大网络安全事件披露 · 份',num]]},
  agent_mcp_velocity: {id:'D12', fields:[['total_weekly_downloads','五个框架周下载量',num]]},
  github_ai_commits: {id:'D7', fields:[['total_pr','Copilot 和 Devin 近 7 天新建 PR',num]]},
  hiring: {id:'M5', fields:[['total_jobs','同口径在招基建岗',num]]},
  api_pricing: {id:'M6', fields:[
    ['input_mean_usd','输入均价 / 百万 tokens',v => quote(v)],
    ['output_mean_usd','输出均价 / 百万 tokens',v => quote(v)],
    ['free_pct','免费模型占比',v => share(v)]
  ]},
  grid_queue: {id:'U4', fields:[['ercot_eligible_gw','ERCOT 资格通过容量 · GW',num]]},
  app_store: {id:'D3', fields:[['seats','AI 应用上榜数',num]]},
  vscode: {id:'D4', fields:[['total_installs','累计安装量',num]]},
  OpenAI: {id:'M1', fields:[['openai_hits_7d','7 天负载命中',num]]},
  Anthropic: {id:'M1', fields:[['anthropic_hits_7d','7 天负载命中',num]]},
  openrouter: {id:'M2', fields:[
    ['high_price_pct','高价模型占比',v => share(v)],
    ['total_models','在架模型总数',num]
  ]},
  vast_ai: {id:'M3', fields:[
    ['h100_median_dph_usd','H100 中位价 · USD/hr',v => quote(v)],
    ['b200_median_dph_usd','B200 中位价 · USD/hr',v => quote(v)],
    ['available_count','可租卡总数',num]
  ]}
};

// 按指标比较成功时间。主文件回退时采用同一次采集的整张卡。
const archivedReadings = new Map();
let archive = {};
function newerObservation(id, stamp) {
  const last = archivedReadings.get(id);
  return last && Date.parse(last.observed_at) > (Date.parse(stamp) || 0) ? last : null;
}

async function loadMarketHistory() {
  const warning = $('#history-warning');
  try {
    const res = await fetch('../output/history_snapshots.json', {cache:'no-store'});
    if (!res.ok) throw Error(`HTTP ${res.status}`);
    const days = await res.json();
    if (!days || typeof days !== 'object' || Array.isArray(days)) throw Error('归档格式错误');
    const dates = Object.keys(days).filter(day => /^\d{4}-\d{2}-\d{2}$/.test(day)).sort();
    for (const id of ['M1','M2','M3','U1']) {
      const day = dates.findLast(d => days[d]?.[id]?.snapshot);
      if (day) archivedReadings.set(id, days[day][id]);
    }
    for (const id of new Set(Object.values(marketTrends).map(t => t.id))) {
      const indicator = indicators.get(id);
      if (!indicator) continue;
      const fields = Object.values(marketTrends).filter(t => t.id === id).flatMap(t => t.fields);
      indicator.trend_series = dates.filter(day =>
        fields.every(([key]) => Number.isFinite(days[day]?.[id]?.[key])))
        .map(day => ({...days[day][id], date:day}));
    }
    archive = days;
    warning.hidden = true;
  } catch (error) {
    archive = {};
    warning.textContent = `历史快照暂时无法更新 · ${error.message}`;
    warning.hidden = false;
  }
}

function trendRows(key) {
  const {id} = marketTrends[key];
  const series = indicators.get(id)?.trend_series || [];
  if (id === 'D17') {
    // 每个 SEC 统计截止日保留最后一次完整读数。
    const unique = new Map();
    for (const r of series) {
      if (r.status === 'ok' && r.lower_bound === false && /^\d{4}-\d{2}-\d{2}$/.test(r.window_end))
        unique.set(r.window_end,{...r,date:r.window_end});
    }
    return [...unique.values()].sort((a,b) => a.date.localeCompare(b.date));
  }
  if (id !== 'M5') return series;
  const firms = r => Object.keys(r?.counts || {}).sort().join(',');
  const sample = firms(readings.get(id)) || firms(series.at(-1));
  return series.filter(row => firms(row) === sample);
}

function historyPanel(key) {
  const {id, fields, selected = 0} = marketTrends[key];
  const series = trendRows(key);
  if (series.length < 2) {
    const filtered = (indicators.get(id)?.trend_series?.length || 0) > series.length;
    const text = id === 'D17' && series.length ? '仅有一个统计截止日（'+series[0].date+'），不绘制重复采集趋势' :
      id === 'M5' && filtered ? '已排除不同厂商组合，同口径历史不足' : series.length ? `已记录 1 天快照（${series[0].date}），满 2 天自动成图` : '等待首次有效快照';
    return `<div class="history-note" data-series="trend_series">${icon('chart')}${text}</div>`;
  }
  const selector = fields.length === 1 ? fields[0][1] :
    `<select data-history="${key}" aria-label="${id} 历史曲线指标">${fields.map(([,title],i) =>
      `<option value="${i}" ${selected === i ? 'selected' : ''}>${title}</option>`).join('')}</select>`;
  return `<div class="market-history" data-series="trend_series">
    <div class="alt-caption">${selector}<span>${series.length} 天快照</span></div>
    <div class="trend-plot"><canvas id="history-${key}" role="img"></canvas><div class="backup"></div></div>
  </div>`;
}

function statusHistory(vendor) {
  const rows = trendRows(vendor);
  if (!rows.length) return '';
  const field = marketTrends[vendor].fields[0][0];
  return `<details class="node-info" id="incidents-${vendor}">
    <summary>历史事件与负载快照</summary>
    <table class="gpu-table">
      <thead><tr><th>快照日期</th><th>7 天命中</th><th>当日快照中的最近事件</th></tr></thead>
      <tbody>${rows.slice().reverse().map(row => {
        const latest = row.snapshot?.find(site => site.vendor === vendor)?.latest_incident;
        return `<tr><td>${html(row.date)}</td><td>${countText(row[field])}</td>
          <td>${latest ? html(latest.date+' · '+latest.title) : '—'}</td></tr>`;
      }).join('')}</tbody>
    </table>
    <p>每个归档日只保留最近一条事件，跨日可能重复。早期归档仅有命中次数。</p>
  </details>`;
}

function statusCard(vendor, item) {
  const node = liveNode(vendor);
  const system = item.current_status;
  const saved = marketData.stale || item.stale;
  const current = saved ? 'unknown' : {none:'normal', minor:'elevated', maintenance:'elevated',
    major:'high', critical:'high'}[system?.indicator] || 'unknown';
  const labels = {normal:'正常', elevated:'负载升高', high:'高负荷预警', unknown:'缺少数据'};
  const level = !saved && Object.hasOwn(labels, item.signal_level) ? item.signal_level : 'unknown';
  const latest = item.latest_incident;
  const site = statusSites[vendor];
  const extra = item.history_added_30d;
  const counts = [
    ['7 天事件', item.incidents_7d], ['30 天事件', item.incidents_30d],
    ['7 天负载命中', item.api_load_hits_7d], ['30 天负载命中', item.api_load_hits_30d]
  ];
  return `<article class="status-card" aria-label="${vendor} 状态页">
    <div class="status-head">
      <h3 title="${html(node?.core_driver)}"><a href="${site}" target="_blank" rel="noopener noreferrer">${html(node?.name || vendor)} <small>↗</small></a></h3>
      <span class="load-flag ${level}"><i></i>${saved ? '历史快照' : '7 天'+labels[level]}</span>
    </div>
    <div class="system-line" title="${html(system?.indicator || 'unknown')}">
      <i class="${current}"></i>${saved ? '快照状态' : '当前系统'} · ${html(system?.description || '状态未知')}
    </div>
    <dl class="status-counts">${counts.map(([name,value],i) =>
      `<div><dt>${name}</dt><dd class="${i===2 ? level : ''}">${Number.isInteger(value) ? num(value) : '—'}</dd></div>`).join('')}
    </dl>
    <div class="latest-heading">最近事件 <time>${html(latest?.date)}</time>
      ${extra > 0 ? `<a href="${site}/history" target="_blank" rel="noopener noreferrer">含历史补录 ${extra} 条 ↗</a>` : ''}
    </div>
    <p class="latest-title">${html(latest?.title || (item.incidents_30d == null ? '记录暂不可用' : '暂无事件'))}</p>
    ${item.coverage_warning ? `<p class="status-warning">${html(item.coverage_warning)}</p>` : ''}
    ${item.error ? `<p class="status-warning">抓取异常 · ${html(item.error)}</p>` : ''}
    ${statusHistory(vendor)}
    ${indicatorLogic('M1', vendor)}
    ${historyPanel(vendor)}
  </article>`;
}

function snapshotTime(stamp) {
  if (!stamp || !Number.isFinite(Date.parse(stamp))) return '时间未知';
  return new Date(stamp).toISOString().slice(0,19).replace('T',' ') + ' UTC';
}

const quote = n => Number.isFinite(n) ? '$' + n.toFixed(4) : '—';
const share = n => Number.isFinite(n) ? n.toFixed(2) + '%' : '—';
const countText = n => Number.isInteger(n) ? num(n) : '—';

function marketCard(key, item = {}) {
  const router = key === 'openrouter';
  const node = liveNode(key);
  const title = html(router ? 'OpenRouter 在架模型与用量周榜' : node?.name || 'Vast.ai 现货算力价差');
  const site = router ? 'https://openrouter.ai/rankings?view=week' : 'https://vast.ai/pricing';
  const saved = marketData.stale || item?.stale;
  const limited = !router && !Number.isFinite(item?.h100?.rented_count);
  const level = !saved && !limited && ['high','elevated','normal'].includes(item?.signal_level) ? item.signal_level : 'unknown';
  const labels = router ? {normal:'价格已更新'} : {high:'过剩 / 降价', elevated:'偏松', normal:'紧缺坚挺'};
  const h100 = item?.h100 || {};
  const stats = router ? [
    ['在架模型', countText(item?.total_models)], ['免费模型', countText(item?.free_models)],
    ['高价在架占比', share(item?.high_price_pct)], ['编程份额', share(item?.programming_share_pct)]
  ] : [
    ['可租卡总数', countText(item?.available_count)], ['H100 中位价', quote(h100.median_dph_usd)],
    ['H100 价差', quote(h100.spread_dph_usd)], ['空闲率', share(item?.idle_rate_pct)]
  ];
  const models = Array.isArray(item?.top_models) ? item.top_models : [];
  const gpuRows = Object.entries(item?.gpus || {});
  const details = router ? `
    <p class="latest-title">周榜第一 · ${html(models[0] || '—')} <small>${html(item?.ranking_as_of)}</small></p>
    <details id="openrouter-ranking"><summary>厂商在架数与模型周榜</summary>
      <p>${html(item?.summary_note)}</p>
      <p>${Object.entries(item?.vendor_counts || {}).map(([k,v]) => `${html(k)} ${countText(v)}`).join(' · ')}</p>
      ${models.map((name,i) => `<div>${i+1}. ${html(name)}</div>`).join('')}
    </details>` : `
    <p class="latest-title">H100 共 ${countText(h100.available_count)} 张 · 地板价 ${quote(h100.min_dph_usd)} <small>每卡每小时</small></p>
    <details id="vast-quotes"><summary>各型号可租卡数与报价</summary>
      <table class="gpu-table"><thead><tr><th>型号</th><th>卡数</th><th>最低价</th><th>中位价</th><th>价差</th></tr></thead>
      <tbody>${gpuRows.map(([name,r]) => `<tr><td>${html(name.replaceAll('_',' '))}</td><td>${countText(r?.available_count)}</td>
        <td>${quote(r?.min_dph_usd)}</td><td>${quote(r?.median_dph_usd)}</td><td>${quote(r?.spread_dph_usd)}</td></tr>`).join('')}</tbody></table>
      <p>${html(item?.summary_note)}</p>
    </details>`;
  return `<article class="status-card market-card" id="${key}" aria-label="${title}">
    <div class="status-head">
      <h3 title="${html(node?.core_driver)}"><a href="${site}" target="_blank" rel="noopener noreferrer">${title} <small>↗</small></a></h3>
      <span class="load-flag ${level}"><i></i>${saved ? '历史快照' : limited ? '样本不足' : labels[level] || '缺少数据'}</span>
    </div>
    <div class="system-line">${router ? '模型目录与周榜' : '按需挂牌价 · USD/GPU 小时'} · ${snapshotTime(item?.updated_at)}</div>
    <dl class="status-counts">${stats.map(([name,value],i) =>
      `<div><dt>${name}</dt><dd class="${i === (router ? 2 : 1) ? level : ''}">${value}</dd></div>`).join('')}</dl>
    <p class="alt-source">${router ? '高价占比按在架模型数计算，不代表调用量占比。' : limited ? 'Vast.ai 挂牌样本 · 缺少已租卡数据，无法判断整体供需。' : 'Vast.ai 挂牌样本'}</p>
    ${Number.isFinite(h100.median_dph_usd) || Number.isFinite(item?.high_price_pct) || models.length ? details : ''}
    ${item?.error || !item?.updated_at ? `<p class="status-warning">${html(item?.error || '暂无快照，请运行市场指标抓取脚本')}</p>` : ''}
    ${indicatorLogic(router ? 'M2' : 'M3')}
    ${historyPanel(key)}
  </article>`;
}

async function loadMetrics() {
  let data;
  const time = $('#metrics-updated');
  const statusTime = $('#status-updated');
  try {
    const value = await metricFile('live_metrics.json');
    for (const [id,key] of [['M1','status_pages'],['M2','openrouter'],['M3','vast_ai']]) {
      const stamp = id === 'M1' ? value.status_pages_updated_at : value[key]?.updated_at;
      const last = newerObservation(id,stamp);
      if (!last) continue;
      value[key] = last.snapshot;
      if (id === 'M1') value.status_pages_updated_at = last.observed_at;
      if (last.observed_at > value.updated_at) value.updated_at = last.observed_at;
    }
    const stamp = new Date(value.updated_at);
    if (!Number.isFinite(stamp.getTime())) throw Error('快照格式错误');
    // 刷新时按来源回退，不让一张缺失的卡片清空其他有效读数。
    const sites = Array.isArray(value.status_pages) ? value.status_pages : [];
    value.status_pages = Object.keys(statusSites).map(vendor => {
      const row = sites.find(r => r?.vendor === vendor);
      if (Number.isInteger(row?.api_load_hits_7d)) return row;
      const previous = marketData?.status_pages.find(r => r?.vendor === vendor);
      return {...previous,vendor,stale:true,error:row?.error || '状态页读数缺失'};
    });
    for (const key of ['openrouter','vast_ai']) {
      const ready = key === 'openrouter' ? value[key]?.top_models?.length || Number.isFinite(value[key]?.high_price_pct)
        : Number.isFinite(value[key]?.h100?.median_dph_usd);
      if (!ready && marketData?.[key])
        value[key] = {...marketData[key],stale:true,error:value[key]?.error || '更新失败，沿用上次快照'};
    }
    data = value;
    time.dateTime = value.updated_at;
    time.textContent = `快照合并于 ${snapshotTime(value.updated_at)}`;
    statusTime.dateTime = value.status_pages_updated_at || value.updated_at;
    statusTime.textContent = `状态页更新于 ${snapshotTime(statusTime.dateTime)}`;
  } catch (error) {
    data = {...(marketData || {
      status_pages:archivedReadings.get('M1')?.snapshot || [],
      openrouter:archivedReadings.get('M2')?.snapshot,
      vast_ai:archivedReadings.get('M3')?.snapshot
    }), stale:true};
    statusTime.removeAttribute('datetime');
    statusTime.textContent = '';
    time.removeAttribute('datetime');
    time.textContent = `快照不可用 · ${error.message}`;
  }
  marketData = data;
  replaceCards($('#status-cards'), Object.keys(statusSites).map(name =>
    statusCard(name, data?.status_pages.find(v => v?.vendor === name) || {})).join(''));
  replaceCards($('#slots'), ['openrouter','vast_ai'].map(k => marketCard(k, data?.[k])).join(''));
}

async function refreshMetrics() {
  metricFiles.clear();
  await loadMarketHistory();
  await Promise.all([loadDownstream(),loadUpstream(),loadSupply(),loadMetrics(),
    loadSupply('tw_cowos_asic.json',['U8']), ...Object.entries(batchKeys).map(([id,key]) => loadPulseFile(key,[id])),
    loadSupply('robotics_alt.json',['D11']),loadSupply('hbm_supply.json',['U10']),loadSupply('tw_interconnect_cluster.json',['U11']),
    loadPulseFile('hyperscaler_metrics',['M5','M6']),loadPulseFile('grid_queue_metrics',['U4'])]);
  renderIndicators();
  await updateAlerts();
  if (!$('main').hidden) {
    updatePulses();
    if (activeSector) renderMatrix(sectorItems(activeSector));
    if ($('#metric-drawer').open) { updateQualityNote(); drawCharts(); }
  }
}

async function initialize() {
  try {
    try { signals = readSignals(); }
    catch { toast('无法读取本地手动信号'); }
    renderManualSignals();
    await loadRegistry();
    await loadFramework();
    $('main').addEventListener('change', event => {
      const key = event.target.dataset.history;
      if (!key) return;
      marketTrends[key].selected = Number(event.target.value);
      drawMarketTrends();
    });
    await refreshMetrics();
    let refreshing = false;
    setInterval(async () => {
      if (refreshing) return;
      refreshing = true;
      try { await refreshMetrics(); }
      catch { toast('部分读数刷新失败，请核对快照时间'); }
      finally { refreshing = false; }
    },60_000);
    renderMap();
    bindControls();
    $('main').hidden = false;
    $('#load-msg').hidden = true;
    showView(location.hash);
  } catch (error) {
    $('main').hidden = true;
    $('#load-msg').hidden = false;
    $('#load-msg').innerHTML = `<h2>无法载入监控台</h2>
      <p>${html(error.message)}</p><p>请在终端运行以下命令，然后访问 <a class="accent" href="http://127.0.0.1:8000/web/">http://127.0.0.1:8000/web/</a></p>
      <code>cd ~/Documents/ai_scout &amp;&amp; python3 -m http.server 8000 --bind 127.0.0.1</code>`;
  }
}

initialize();
