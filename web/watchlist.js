'use strict';

const stages = {
  YC_Standard:'YC 标准轮', Seed:'种子轮', Series_A:'A 轮', 'Series_B+':'B 轮及以上',
  Acquired:'已收购', Dead:'已停运'
};
const pricing = {
  Waitlist:'等候名单', Book_Demo_Only:'仅预约演示', Public_Pricing_Page:'公开定价',
  Self_Serve_PayPerUse:'自助按量付费'
};
const verticals = {
  Equipment:'设备', Manufacturing:'制造', Construction:'建筑',
  Logistics:'物流', Energy:'能源', Infra:'基础设施'
};
const roles = {Vertical_Agent:'垂直 Agent', PLG_Benchmark:'PLG 对照'};
const publicPrice = s => ['Public_Pricing_Page', 'Self_Serve_PayPerUse'].includes(s.pricing_type);
const reachedA = s => ['Series_A', 'Series_B+'].includes(s.funding_stage);

// null 表示证据不足。已知岗位数足以判定满分或零分时，无需再等总岗数。
function scoreParts(s) {
  const jobs = s.open_roles_delivery_gtm;
  const total = s.open_roles_total;
  const growth = s.headcount_qoq_pct;
  const logos = s.logo_wall_count;
  let hiring = null;
  if (jobs === 0) hiring = 0;
  else if (jobs >= 3) hiring = 35;
  else if (jobs != null && total > 0) hiring = jobs / total >= 0.4 ? 35 : 20;
  let funding = null;
  if (reachedA(s)) funding = 25;
  else if (s.funding_stage === 'Seed') {
    if (s.funding_total_usd != null) funding = s.funding_total_usd > 400 ? 15 : 0;
  } else if (s.funding_stage === 'YC_Standard') funding = 5;
  else if (['Dead', 'Acquired'].includes(s.funding_stage)) funding = 0;
  let expansion = null;
  if (growth != null) expansion = growth >= 20 ? 20 : growth >= 5 ? 12 : 0;
  let transparency = null;
  if (s.pricing_type === 'Waitlist') transparency = 0;
  else if (logos != null && publicPrice(s)) transparency = logos >= 3 ? 20 : 0;
  else if (logos != null && s.pricing_type === 'Book_Demo_Only') transparency = logos > 0 ? 12 : 0;
  return [hiring, funding, expansion, transparency];
}

function calculateQScore(snapshot) {
  const parts = scoreParts(snapshot);
  return parts.includes(null) ? null : parts.reduce((sum, score) => sum + score, 0);
}

function median(scores) {
  if (!scores.length) return null;
  const sorted = [...scores].sort((a,b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function band(score) {
  if (score == null) return ['muted', '待录入'];
  if (score > 65) return ['healthy', '健康扩张'];
  if (score >= 45) return ['mixed', '分化拉锯'];
  return ['weak', '买单疲软'];
}

function aggregate(rows) {
  const agents = rows.filter(r => r.role_type === 'Vertical_Agent');
  const scores = agents.map(r => r.q_score).filter(Number.isFinite);
  function sum(field) {
    const values = agents.map(r => r[field]).filter(Number.isFinite);
    return {value:values.length ? values.reduce((a,b) => a+b, 0) : null, count:values.length};
  }
  function rate(field, test) {
    const known = agents.filter(r => r[field] != null);
    const hits = known.filter(test).length;
    return {value:known.length ? hits / known.length * 100 : null, count:known.length, hits};
  }
  return {
    size:agents.length, score:median(scores), scored:scores.length,
    funding:sum('funding_total_usd'), jobs:sum('open_roles_delivery_gtm'),
    advanced:rate('funding_stage', reachedA), priced:rate('pricing_type', publicPrice)
  };
}

const $ = selector => document.querySelector(selector);
const html = value => String(value).replaceAll('&','&amp;').replaceAll('<','&lt;')
  .replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;');
const icon = id => `<svg class="icon" aria-hidden="true"><use href="icons.svg#${id}"/></svg>`;
const fmt = (n, suffix = '') => n == null ? '—' : n.toLocaleString('zh-CN',{maximumFractionDigits:2}) + suffix;
const label = q => q.replace('Q', ' Q');
const key = (id,q) => `${id}:${q}`;
const storageKey = 'ai-scout.watchlist.v1';
const form = $('#editor');
const fields = form.elements;
const filters = ['vertical', 'role_type', 'pricing_type'];
let companies, baseline, local, snapshots, quarters, chart;

function options(select, items, prompt) {
  select.replaceChildren();
  if (prompt) select.add(new Option(prompt, ''));
  for (const [value, name] of Object.entries(items)) select.add(new Option(name, value));
}

function rowsFor(q) {
  return companies.map(c => ({...c, ...snapshots.get(key(c.company_id, q))}));
}

function renderKPIs(a) {
  const [tone, status] = band(a.score);
  const card = (color, symbol, title, value, note) => `
    <article class="panel kpi ${color}">
      <div class="kpi-label">${icon(symbol)}${title}</div>
      <div class="figure">${value}</div>
      <p class="kpi-note">${note}</p>
    </article>`;
  const coverage = count => `已覆盖 ${count} / ${a.size} 家`;
  const ratio = (r, text) => r.count ? `${r.hits} / ${r.count} 家${text}` : '暂无已核实样本';
  $('#watch-kpis').innerHTML = [
    card('mint', 'activity', 'Watchlist 总指数',
      `${fmt(a.score)}<strong class="${tone}">${status}</strong>`, `季度中位数 · ${a.scored} / ${a.size} 家已评分`),
    card('sky', 'case', '交付 / 销售在招', `${fmt(a.jobs.value)}<small>个岗位</small>`, coverage(a.jobs.count)),
    card('gold', 'trend', 'A 轮晋级比例', fmt(a.advanced.value, '%'), ratio(a.advanced,'达 A 轮及以上')),
    card('upstream', 'layers', '定价公开比例', fmt(a.priced.value, '%'), ratio(a.priced,'公开或自助定价'))
  ].join('');
}

function renderTrend() {
  // 相隔多个季度时保留缺口，不把未观察的季度连成连续走势。
  if (!$('#watchlist').open || $('#watchlist').closest('[hidden]')) return;
  const series = [];
  const ordinal = q => Number(q.slice(0,4)) * 4 + Number(q.at(-1));
  quarters.forEach((q,i) => {
    if (i && ordinal(q) - ordinal(quarters[i-1]) > 1) series.push({q:'…', ...aggregate([])});
    series.push({q, ...aggregate(rowsFor(q))});
  });
  const hasData = series.some(s => s.funding.count || s.jobs.count);
  const table = $('#series');
  chart?.destroy();
  chart = null;
  $('#empty').hidden = hasData;
  $('#plot').hidden = !hasData || !window.Chart;
  table.hidden = !hasData;
  if (!hasData) return;
  const cell = metric => `${fmt(metric.value)} <span class="muted">（${metric.count} 家）</span>`;
  $('#series tbody').innerHTML = series.filter(s => s.size).map(s =>
    `<tr><td>${label(s.q)}</td><td>${cell(s.funding)}</td><td>${cell(s.jobs)}</td></tr>`).join('');
  if (!window.Chart) {
    table.open = true;
    return;
  }
  const style = getComputedStyle(document.documentElement);
  const color = name => style.getPropertyValue('--'+name).trim();
  const axis = (position, text, unit, integer) => ({
    position, beginAtZero:true, title:{display:true, text, color:color(unit)},
    grid:{drawOnChartArea:!integer, color:color('grid')},
    ticks:{color:color('muted'), maxTicksLimit:6, precision:integer ? 0 : undefined}
  });
  chart = new Chart($('#trend'), {
    type:'bar',
    data:{
      labels:series.map(s => label(s.q)),
      datasets:[
        {type:'line', label:'交付 / 销售岗（个）', yAxisID:'jobs', data:series.map(s => s.jobs.value),
          borderColor:color('positive'), backgroundColor:color('positive'), borderWidth:2.5, pointRadius:4, spanGaps:false},
        {label:'融资（万美元）', yAxisID:'funding', data:series.map(s => s.funding.value),
          backgroundColor:color('blue')+'aa', maxBarThickness:60, borderRadius:5}
      ]
    },
    options:{
      responsive:true, maintainAspectRatio:false, animation:false,
      interaction:{mode:'index', intersect:false},
      plugins:{legend:{display:false}, tooltip:{callbacks:{
        afterLabel:ctx => `覆盖 ${series[ctx.dataIndex][ctx.dataset.yAxisID].count} 家`
      }}},
      scales:{
        x:{grid:{display:false},ticks:{color:color('muted')}},
        funding:axis('left','万美元','blue',false), jobs:axis('right','个岗位','positive',true)
      }
    }
  });
}

function breakdown(s) {
  const parts = scoreParts(s);
  const names = ['交付与商业化招聘', '资本晋级与存活', '团队扩张', '定价与客户证言'];
  const max = [35,25,20,20];
  const missing = [s.open_roles_delivery_gtm == null ? '交付岗位数' : '总岗位数',
    s.funding_stage ? '融资额' : '融资阶段', '团队环比', s.pricing_type ? '客户数' : '定价方式'];
  return `
    <p>${html(roles[s.role_type])} · 对接系统　${html(s.core_legacy_sys)}</p>
    <div class="breakdown">${names.map((name,i) => `<div>${name}
      <b>${fmt(parts[i])} <small>/ ${max[i]}${parts[i] == null ? ' · 待补' + missing[i] : ''}</small></b>
    </div>`).join('')}</div>
    <p class="muted">距批次 ${fmt(s.months_since_batch,' 个月')}　团队 ${fmt(s.headcount_total,' 人')}　算法 / 后端在招 ${fmt(s.open_roles_eng_ai,' 岗')}　展示客户 ${fmt(s.logo_wall_count,' 家')}</p>
    <p class="notes">信号备注　${html(s.signal_notes || '暂无记录')}</p>`;
}

function renderTable() {
  const q = $('#quarter').value;
  const rows = rowsFor(q).filter(s => filters.every(field => {
    const value = $('#'+field).value;
    return !value || (s[field] ?? 'unknown') === value;
  }));
  $('#count').textContent = `${rows.length} / ${companies.length} 家`;
  $('#no-match').hidden = !!rows.length;
  $('#companies tbody').innerHTML = rows.map((s,i) => {
    const isLocal = local.has(key(s.company_id, q));
    const benchmark = s.role_type === 'PLG_Benchmark';
    const [tone] = band(s.q_score);
    return `<tr class="company">
      <td><button class="expand" aria-expanded="false" aria-controls="row-${i}">
        ${icon('right')}<span>${html(s.name)} ${benchmark ? '<em>PLG 对照</em>' : ''}
        <small>${html(s.yc_batch || '批次待补')}${isLocal ? ' · 本机' : ''}</small></span></button></td>
      <td data-label="行业">${html(verticals[s.vertical])}</td>
      <td data-label="融资阶段">${stages[s.funding_stage] || '—'}</td>
      <td data-label="融资（万美元）">${fmt(s.funding_total_usd)}</td>
      <td data-label="交付 / 总岗">${fmt(s.open_roles_delivery_gtm)} / ${fmt(s.open_roles_total)}</td>
      <td data-label="团队环比">${fmt(s.headcount_qoq_pct,'%')}</td>
      <td data-label="定价方式">${pricing[s.pricing_type] || '—'}</td>
      <td data-label="Q Score"><b class="${tone}">${fmt(s.q_score)}</b></td>
      <td><button class="edit" data-id="${html(s.company_id)}">${isLocal || s.q_score != null ? '编辑' : '录入'}</button></td>
    </tr><tr class="detail" id="row-${i}" hidden><td colspan="9">${breakdown(s)}</td></tr>`;
  }).join('');
}

function showQuarter() {
  renderKPIs(aggregate(rowsFor($('#quarter').value)));
  renderTable();
}

function render(preferred) {
  snapshots = new Map([...baseline,...local]);
  quarters = [...new Set([...snapshots.values()].map(s => s.snapshot_qtr))].sort();
  options($('#quarter'), Object.fromEntries(quarters.map(q => [q,label(q)])));
  $('#quarter').value = quarters.includes(preferred) ? preferred : quarters.at(-1);
  $('#storage-note').textContent = `本机记录 ${local.size} 条 · 同公司同季度优先显示本机记录。导出包含全部季度，替换 output/quarterly_snapshots.json 后可跨浏览器使用。`;
  showQuarter();
  renderTrend();
}

const numericFields = [...form.querySelectorAll('input[type=number]')];
const quarterPattern = /^\d{4}Q[1-4]$/;

function validate(s) {
  if (!companies.some(c => c.company_id === s.company_id) || !quarterPattern.test(s.snapshot_qtr)) {
    throw new Error('请检查公司编号和季度，季度格式如 2026Q4。');
  }
  if ((s.funding_stage != null && !Object.hasOwn(stages, s.funding_stage)) ||
      (s.pricing_type != null && !Object.hasOwn(pricing, s.pricing_type))) {
    throw new Error('融资阶段或定价方式无效。');
  }
  for (const field of numericFields) {
    const n = s[field.name];
    if (n != null && (!Number.isFinite(n) || n < Number(field.min) ||
        (field.step !== 'any' && !Number.isSafeInteger(n)))) {
      throw new Error(`请核对字段 ${field.name}。`);
    }
  }
  if (s.open_roles_total != null && (s.open_roles_delivery_gtm > s.open_roles_total ||
      s.open_roles_eng_ai > s.open_roles_total)) {
    throw new Error('单类在招岗位数不能超过在招总岗数。');
  }
}

function indexSnapshots(records) {
  const map = new Map();
  for (const s of records) {
    validate(s);
    const id = key(s.company_id, s.snapshot_qtr);
    if (map.has(id)) throw new Error(`重复的季度快照 ${id}`);
    map.set(id, {...s, q_score:calculateQScore(s)});
  }
  return map;
}

function readLocal() {
  return indexSnapshots(JSON.parse(localStorage.getItem(storageKey) || '[]'));
}

let editing, dirty;
function fillEditor(id, q) {
  const k = key(id,q);
  const s = snapshots.get(k);
  form.reset();
  fields.company_id.value = id;
  fields.snapshot_qtr.value = q;
  for (const input of form.querySelectorAll('[name]')) {
    if (s && input.name in s) input.value = s[input.name] ?? '';
  }
  editing = {id,q};
  dirty = false;
  $('#restore').hidden = !local.has(k);
  $('#snapshot-error').textContent = '';
}

function openEditor(id) {
  fillEditor(id, $('#quarter').value);
  $('#snapshot-dialog').showModal();
}

function switchRecord() {
  const id = fields.company_id.value;
  const q = fields.snapshot_qtr.value.trim().toUpperCase();
  fields.snapshot_qtr.value = q;
  if (!quarterPattern.test(q) || (editing.id === id && editing.q === q)) return;
  if (dirty && !confirm('切换记录会放弃当前未保存的修改，继续吗？')) {
    fields.company_id.value = editing.id;
    fields.snapshot_qtr.value = editing.q;
    return;
  }
  fillEditor(id,q);
}

function persist(record) {
  const k = key(editing.id, editing.q);
  try {
    const next = readLocal();
    if (record) next.set(k,record);
    else next.delete(k);
    localStorage.setItem(storageKey, JSON.stringify([...next.values()]));
    local = next;
  } catch {
    $('#snapshot-error').textContent = '未能保存，请检查浏览器存储权限或可用空间。';
    return;
  }
  $('#snapshot-dialog').close();
  render(editing.q);
  const company = companies.find(c => c.company_id === editing.id);
  toast(`${company.name} · ${editing.q} ${record ? '已保存到本机' : '已撤销本机记录'}`);
}

function save(event) {
  event.preventDefault();
  if (editing.id !== fields.company_id.value || editing.q !== fields.snapshot_qtr.value) {
    switchRecord();
    return;
  }
  const record = Object.fromEntries(new FormData(form));
  for (const field of numericFields) record[field.name] = field.value === '' ? null : field.valueAsNumber;
  record.funding_stage ||= null;
  record.pricing_type ||= null;
  record.signal_notes = record.signal_notes.trim();
  try {
    validate(record);
    if (!record.signal_notes && !record.funding_stage && !record.pricing_type &&
        numericFields.every(field => record[field.name] == null)) throw new Error('请至少录入一项已核实信息。');
  } catch (error) {
    $('#snapshot-error').textContent = error.message;
    return;
  }
  record.q_score = calculateQScore(record);
  persist(record);
}

function exportSnapshots() {
  const data = JSON.stringify([...snapshots.values()], null, 2) + '\n';
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([data], {type:'application/json'}));
  link.download = 'quarterly_snapshots.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function bindControls() {
  options($('#vertical'), verticals, '全部行业');
  options($('#role_type'), roles, '全部样本');
  options($('#pricing_type'), {...pricing, unknown:'待核实'}, '全部定价方式');
  options(fields.company_id, Object.fromEntries(companies.map(c => [c.company_id,c.name])));
  options(fields.funding_stage, stages, '待核实');
  options(fields.pricing_type, pricing, '待核实');
  $('#quarter').onchange = showQuarter;
  filters.forEach(id => { $('#'+id).onchange = renderTable; });
  $('#reset').onclick = () => {
    filters.forEach(id => { $('#'+id).value = ''; });
    renderTable();
  };
  $('#companies tbody').onclick = event => {
    const tr = event.target.closest('.company');
    if (!tr) return;
    const edit = event.target.closest('.edit');
    if (edit) return openEditor(edit.dataset.id);
    const detail = tr.nextElementSibling;
    detail.hidden = !detail.hidden;
    tr.querySelector('.expand').setAttribute('aria-expanded', String(!detail.hidden));
  };
  $('#add').disabled = false;
  $('#add').onclick = $('#first').onclick = () => openEditor($('.company .edit')?.dataset.id || companies[0].company_id);
  $('#cancel').onclick = $('#close').onclick = () => $('#snapshot-dialog').close();
  fields.company_id.onchange = fields.snapshot_qtr.onchange = switchRecord;
  form.oninput = event => {
    if (!['company_id','snapshot_qtr'].includes(event.target.name)) dirty = true;
  };
  form.onsubmit = save;
  $('#restore').onclick = () => {
    if (confirm(`撤销 ${editing.q} 的这条本机记录并恢复项目文件中的数据？`)) persist(null);
  };
  $('#export').onclick = exportSnapshots;
  const watchlist = $('#watchlist');
  watchlist.addEventListener('toggle', renderTrend);
  document.addEventListener('scout-theme', renderTrend);
  $('#chart-lib').addEventListener('load', renderTrend);
}

async function initialize() {
  async function load(name) {
    const response = await fetch(`../output/${name}.json`, {cache:'no-store'});
    if (!response.ok) throw new Error(`${name}.json 读取失败（${response.status}）`);
    return response.json();
  }
  try {
    const [base, records] = await Promise.all([load('companies'),load('quarterly_snapshots')]);
    companies = base;
    if (!companies.length || companies.length !== new Set(companies.map(c => c.company_id)).size ||
        companies.some(c => !c.company_id || !c.name || !Object.hasOwn(roles,c.role_type) || !Object.hasOwn(verticals,c.vertical))) {
      throw new Error('请核对公司编号、名称、行业与样本类型。');
    }
    baseline = indexSnapshots(records);
    if (!baseline.size) throw new Error('季度快照文件为空。');
    try {
      local = readLocal();
      $('#watch-msg').hidden = true;
    } catch {
      local = new Map();
      $('#watch-msg').textContent = '本机记录暂时无法读取，当前只显示项目数据。请检查浏览器存储权限或本机记录格式。';
    }
    const n = companies.filter(c => c.role_type === 'Vertical_Agent').length;
    $('#watch-size').textContent = `${n} 家垂直应用 · ${companies.length - n} 家 PLG 对照`;
    $('#scope').textContent = `统计 ${n} 家垂直 Agent，另有 ${companies.length - n} 家 PLG 对照。融资、招聘与定价是商业化线索，实际付费仍需客户证据。`;
    bindControls();
    $('#watch-body').hidden = false;
    const now = new Date();
    render(`${now.getFullYear()}Q${Math.floor(now.getMonth()/3)+1}`);
  } catch (error) {
    $('#watch-msg').hidden = false;
    $('#watch-msg').textContent = `Watchlist 加载失败。${error.message} 请检查项目数据及本机记录。`;
  }
}

initialize();
