'use strict';

// 灯色沿用快照的 signal_level。行业和详情地址复用地图的归属表。
const alertLabels = {high:'红灯预警', elevated:'黄灯关注', normal:'绿灯正常', unknown:'待更新'};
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
  openrouter: r => ['OpenRouter 调用结构','高价模型占比 '+share(r.high_price_pct),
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
    if (!r || r.stale || r.status === 'unavailable' || !alertLevels.includes(r.signal_level) ||
        r.signal_level === 'unknown' || (file === 'live_metrics.json' && marketData?.stale) ||
        (path === 'tsmc' && r.error)) {
      return {...row,level:'unknown',value:r?.stale ? '沿用历史快照' : '等待有效读数'};
    }
    try {
      let summary;
      if (data.companies && Number.isFinite(r.yoy_pct))
        summary = [r.name+' 月度营收','同比 '+pct(r.yoy_pct),'环比 '+pct(r.mom_pct)];
      else summary = alertSummaries[path]?.(r);
      const [name,value,reason] = summary || [r.metric_name || row.name,r.value ?? r.current_value,
        r.signal_reason || r.summary_note];
      return {...row,level:r.signal_level,name,value:value ?? '查看详情',reason};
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
  const link = sector ? `<a href="#sector/${html(sector.key)}" data-metric="${html(id)}" data-logic="${html(logic)}"
    aria-label="定位放大 → ${html(name)}（${html(label)}）">定位放大 →</a>` : '';
  return `<li class="alert-row alert-${level}">
    <span class="alert-badge"><i></i>${alertLabels[level]}</span>
    <span class="alert-sector">${html(layer)} · ${html(label)}</span>
    <strong><span>${html(id)} · </span>${html(name)}</strong>
    <span class="alert-reading">${html(value)}${reason ? ' <span>· '+html(reason)+'</span>' : ''}</span>
    ${link}</li>`;
}

function renderAlertList() {
  const visible = showAllLive ? alertRows : alertRows.filter(r => r.level === 'high' || r.level === 'elevated');
  const list = $('#alert-list');
  if (visible.length) {
    list.innerHTML = visible.map(alertMarkup).join('');
  } else if (alertRows.length && alertRows.every(r => r.level === 'normal')) {
    list.innerHTML = '<li class="alert-empty stable">全产业链运行平稳，当前无红/黄灯异动指标</li>';
  } else {
    list.innerHTML = '<li class="alert-empty">暂无可确认的异动，部分 Live 指标待更新</li>';
  }
}

function bindAlerts() {
  const filters = $('#alert-filter');
  filters.onclick = event => {
    const button = event.target.closest('button[data-mode]');
    if (!button) return;
    showAllLive = button.dataset.mode === 'all';
    for (const option of filters.querySelectorAll('button'))
      option.setAttribute('aria-pressed',String(option === button));
    renderAlertList();
  };
  $('#alert-list').onclick = event => {
    const link = event.target.closest('a[data-logic]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(link.hash);
    openMetric(link.dataset.metric, link.dataset.logic);
  };
}
