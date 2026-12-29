'use strict';

// 灯色沿用快照的 signal_level。行业和详情地址复用地图的归属表。
const alertLabels = {high:'红灯预警', elevated:'黄灯关注', normal:'绿灯正常', unknown:'采集异常'};
const alertLevels = Object.keys(alertLabels);
const alertSectors = new Map(sectors.flatMap(s => s.ids.map(id => [id,s])));
const layerNames = {downstream:'下游',midstream:'中游',upstream:'上游'};
let alertRows = [];
let showAllLive = false;

// 各来源只负责摘要格式。没有专用格式的新增指标仍按注册表和通用字段展示。
const alertSummaries = {
  sdk_downloads: r => ['核心 SDK 周下载量',num(r.total_weekly_downloads)+' 次','周环比 '+pct(r.wow_pct)],
  ai_cves: r => ['AI 相关 CVE','7 天新增 '+num(r.last_7d_count)+' 条','较前三周均值 '+pct(r.growth_pct)],
  app_store: r => ['美区畅销榜 AI 应用',r.seats+' 席',r.best_rank ? '最高第 '+r.best_rank+' 名' : '暂无上榜应用'],
  vscode: r => ['VS Code 编程助手',num(r.total_installs)+' 次安装',Object.keys(r.plugins).length+' 款插件'],
  status_pages: r => [r.vendor+' 7 天负载','7 天负载命中 '+countText(r.api_load_hits_7d)+' 次',
    {high:'高负荷预警',elevated:'负载升高',normal:'负载正常'}[r.signal_level]],
  openrouter: r => ['OpenRouter 在架结构','高价在架占比 '+share(r.high_price_pct),
    r.top_models?.[0] ? '周榜第一 '+r.top_models[0] : '周榜暂缺'],
  vast_ai: r => ['Vast.ai 现货报价','H100 中位价 $'+r.h100.median_dph_usd.toFixed(2)+'/hr',
    {high:'过剩 / 降价',elevated:'偏松',normal:'紧缺坚挺'}[r.signal_level]],
  hiring: r => {
    const firms = Object.keys(r.counts).length;
    const total = Object.keys(r.vendors).filter(k => k !== 'CoreWeave').length;
    return ['云厂商基建岗招聘',num(r.total_jobs)+' 个在招岗位',
      firms < total ? '仅覆盖 '+firms+'/'+total+' 家' : r.change == null ? '暂无可比快照' : '较上次 '+signedValue(r.change)+' 个'];
  },
  api_pricing: r => ['旗舰 API 定价','输入均价 '+quote(r.input_mean_usd)+' / 百万 tokens',
    r.direction ? r.direction+'，'+r.changed_models+' 款调价' : '免费模型 '+share(r.free_pct)],
  tsmc: r => ['台积电月度营收','同比 '+yoyText(r.monthly.at(-1).yoy_pct),r.signal_reason],
  grid_queue: r => {
    const {ERCOT:e,PJM:p} = r.grids;
    if (Number.isFinite(e.eligible_gw) && !e.stale)
      return ['北美电网大负荷接入','ERCOT 资格通过 '+e.eligible_gw+' GW','披露于 '+e.report_date];
    return ['北美电网大负荷接入','ERCOT 暂未更新',p.utilities ? 'PJM 预测调整申报 '+p.utilities+' 家' : '等候披露'];
  }
};

async function alertSource(item, file, path) {
  const cached = downstream.get(item.id) || readings.get(item.id);
  if (cached) return cached;
  if (file === 'upstream_metrics.json' && path === 'tsmc') return liveNode('chips_packaging')?.tsmc;
  const root = file === 'live_metrics.json' ? marketData : await metricFile(file);
  return path.split('/').reduce((obj,k) => obj?.[k.replaceAll('~1','/').replaceAll('~0','~')],root);
}

async function alertsFor(item) {
  const [file,path] = (item.data_ref || '').split('#/');
  const sector = alertSectors.get(item.id);
  const base = {id:item.id,name:item.name,layer:layerNames[item.layer],sector,logic:item.id};
  const missing = {...base,level:'unknown',value:'暂无有效读数'};
  let data;
  try { data = await alertSource(item,file,path); }
  catch { return [missing]; }
  if (!data) return [missing];
  const parts = Array.isArray(data) ? data : data.companies ? Object.values(data.companies) : [data];
  if (!parts.length) return [missing];
  return parts.map(r => {
    const title = r?.vendor || (data.companies && r?.name);
    const row = {...base,logic:r?.vendor || item.id,name:title ? title+' · '+item.name : item.name};
    const saved = r?.stale || data.stale || (file === 'live_metrics.json' && marketData?.stale) ||
      (path === 'tsmc' && r?.error && r.monthly?.length);
    const partial = r?.status === 'partial' || data.status === 'partial' || r?.lower_bound ||
      (item.id === 'M5' && Object.keys(r?.counts || {}).length < 4) ||
      (item.id === 'M3' && r?.h100 && !Number.isFinite(r.h100.rented_count));
    if (!r || saved || partial || r.status === 'unavailable' || !['normal','elevated','high'].includes(r.signal_level)) {
      const value = saved ? '历史快照' : partial ? '样本不足' : '暂无有效读数';
      const reason = !saved && partial ? coverageNote(item.id,r) : '';
      return {...row,level:'unknown',value,reason};
    }
    try {
      let summary;
      if (data.companies && Number.isFinite(r.yoy_pct))
        summary = [r.name+' 月度营收','同比 '+pct(r.yoy_pct),'环比 '+pct(r.mom_pct)];
      else summary = alertSummaries[path]?.(r);
      const [name,value,reason] = summary || [r.metric_name || row.name,r.value ?? r.current_value,
        r.signal_reason || r.summary_note];
      return {...row,level:r.signal_level,name,value:value ?? '查看详情',reason,...changeInfo(item.id,r)};
    } catch {
      return {...missing,name:row.name,logic:row.logic};
    }
  });
}

async function updateAlerts() {
  const live = [...indicators.values()].filter(item => item.status === 'live');
  alertRows = (await Promise.all(live.map(alertsFor))).flat()
    .sort((a,b) => alertLevels.indexOf(a.level)-alertLevels.indexOf(b.level));
  const split = alertRows.length > live.length ? ' · 按厂商拆分为 '+alertRows.length+' 个监测项' : '';
  $('#alert-scope').textContent = live.length+' 项 Live 指标'+split;
  $('#alert-counts').innerHTML = alertLevels.map(level => {
    const count = alertRows.filter(r => r.level === level).length;
    if (!count && level === 'unknown') return '';
    return `<span class="alert-${level}"><i></i>${alertLabels[level]} <b>${count}</b> 项</span>`;
  }).join('');
  renderAlertList();
}

function alertMarkup(row) {
  const {sector,level,layer,id,name,value,reason,logic} = row;
  const label = sector ? sectorName(sector) : '未关联行业';
  const link = sector ? `<a href="#metric/${html(id)}" data-metric="${html(id)}" data-logic="${html(logic)}"
    aria-label="查看详情 → ${html(name)}（${html(label)}）">查看详情 →</a>` : '';
  return `<li class="alert-row alert-${level}">
    <span class="alert-badge"><i></i>${alertLabels[level]}</span>
    <span class="alert-sector">${html(layer)} · ${html(label)}</span>
    <strong><span>${html(id)} · </span>${html(name)}</strong>
    <span class="alert-reading">${html(value)}${reason ? ' <span>· '+html(reason)+'</span>' : ''}${level === 'unknown' ? '' : '<small>'+html(row.delta || '无可比快照')+'</small>'}</span>
    ${link}</li>`;
}

function coverageNote(id,r) {
  if (id === 'D16' || id === 'D17') return `已读 ${r.documents_read}/${r.document_hits} 份 · 仅为下限`;
  if (id === 'M3') return '缺少已租卡样本';
  return r.summary_note || '仅部分样本可用';
}

// 只用实际存档中的业务灯色判断状态转移。缺档时不能证明异动持续。
function changeInfo(id,r) {
  const stamp = id === 'M1' ? marketData.status_pages_updated_at : r.updated_at || r.fetched_at;
  const day = Object.keys(archive).find(d => stamp && archive[d]?.[id]?.observed_at === stamp);
  const prior = day && Object.keys(archive).find(d => adjacent(d,day,1));
  const prev = archive[prior]?.[id];
  if (!prev || prev.status && prev.status !== 'ok') return {};
  const now = archive[day][id];
  if (id === 'M10' && now.vendors && Object.keys(now.vendors).length &&
      JSON.stringify(now.vendors) === JSON.stringify(prev.vendors)) return {delta:'较 '+prior+' 披露未变'};
  if (id === 'D17' && now.window_end && prev.window_end === now.window_end)
    return {delta:'同一统计截止日 '+now.window_end+' · 不重复比较'};
  if (id === 'D17' && prev.lower_bound === false && now.lower_bound === false &&
      adjacent(prev.window_end,now.window_end,1) && Number.isFinite(prev.count_30d) && Number.isFinite(now.count_30d))
    return {delta:`30 天披露较 ${prior} ${signedValue(now.count_30d-prev.count_30d)} 份`};
  if (id === 'M11' && r.prior_day === prior && r.comparable_models > 0 && Number.isFinite(r.likes_change))
    return {delta:`${r.comparable_models} 款可比模型点赞较 ${prior} ${signedValue(r.likes_change)}`};
  const old = id === 'M1' ? prev.snapshot?.find(v => v.vendor === r.vendor) : prev.snapshot;
  if (!old || old.stale || old.error || !['high','elevated','normal'].includes(old.signal_level)) return {};
  const key = {M1:r.vendor,M2:'openrouter',M3:'vast_ai'}[id];
  if (id === 'U1' && prev.ym && now.ym && adjacent(prev.ym,now.ym,0) &&
      [prev.yoy_pct,now.yoy_pct].every(Number.isFinite)) {
    return {phase:old.signal_level === 'normal' ? '新增异动' : '持续异动',
      delta:`同比较 ${prev.ym} ${signedValue(+(now.yoy_pct-prev.yoy_pct).toFixed(2))} 个百分点`};
  }
  if (!key || !marketTrends[key] || !sameScope(key,prev,now)) return {};
  const [field] = marketTrends[key].fields[0];
  if (![prev[field],now[field]].every(Number.isFinite)) return {};
  const unit = {M1:'次',M2:'个百分点',M3:'USD/hr'}[id];
  const delta = signedValue(+(now[field]-prev[field]).toFixed(id === 'M3' ? 4 : 2));
  return {phase:old.signal_level === 'normal' ? '新增异动' : '持续异动',delta:`较 ${prior} ${delta} ${unit}`};
}

function signalGroup(row) {
  if (row.level === 'unknown') return '采集异常 · 暂不作业务判断';
  if (row.level === 'normal') return '正常读数';
  return row.phase || '业务异动 · 无可比前次状态';
}
function renderAlertList() {
  const layer = $('#signal-layer').value, timing = $('#signal-timing').value, level = $('#signal-level').value;
  const visible = alertRows.filter(r => (showAllLive || r.level !== 'normal') &&
    (!layer || layer === r.layer) && (!timing || indicators.get(r.id)?.timing_type === timing) &&
    (!level || (level === 'business' ? ['high','elevated'].includes(r.level) : level === r.level)));
  const business = visible.filter(r => ['high','elevated'].includes(r.level)).length;
  $('#signal-total').textContent = `${visible.length} 个监测项 · ${business ? business+' 个业务异动' : '当前筛选无可确认业务异动'}`;
  const groups = ['新增异动','持续异动','业务异动 · 无可比前次状态','采集异常 · 暂不作业务判断','正常读数'];
  const markup = groups.map(label => {
    const rows = visible.filter(row => signalGroup(row) === label);
    return rows.length ? `<li class="signal-heading">${label}　${rows.length}</li>`+rows.map(alertMarkup).join('') : '';
  }).join('');
  replaceCards($('#alert-list'),markup || '<li class="alert-empty">没有匹配的监测项，请调整筛选条件</li>');
}
function bindAlerts() {
  const filters = $('#alert-filter');
  const controls = [...document.querySelectorAll('#signal-controls select')];
  const settings = preference('signals-filter.v1');
  function sync() {
    for (const button of filters.children) button.setAttribute('aria-pressed',(button.dataset.mode === 'all') === showAllLive);
    persist('signals-filter.v1',[showAllLive,...controls.map(el => el.value)]);
    renderAlertList();
  }
  if (Array.isArray(settings)) {
    showAllLive = settings[0] === true;
    controls.forEach((el,i) => el.value = settings[i+1] || '');
    sync();
  }
  $('#signal-controls').onchange = sync;
  $('#reset-signals').onclick = () => {
    showAllLive = false;
    for (const el of controls) el.value = '';
    sync();
  };
  filters.onclick = event => {
    const button = event.target.closest('button[data-mode]');
    if (!button) return;
    showAllLive = button.dataset.mode === 'all';
    sync();
  };
  $('#alert-list').onclick = event => {
    const link = event.target.closest('.alert-row')?.querySelector('a[data-logic]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate('#sector/'+alertSectors.get(link.dataset.metric).key);
    openMetric(link.dataset.metric, link.dataset.logic);
  };
}
