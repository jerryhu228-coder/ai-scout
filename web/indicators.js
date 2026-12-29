'use strict';

// D3、D4 用日归档，U2、U3 用公司披露的营收月份。两个时间轴分开处理。
const readings = new Map();
const supplyCodes = {U2:['3017','3324'], U3:['2383']};
const revenueCodes = {...supplyCodes, U8:['3131','3583','6187','3661'], D11:['2049','1597'], U10:['2408','6239'],
  U11:['2345','2368','3081','3163']};
const probeKeys = {
  D15:'sp500_dns_ai', D16:'sec_ai_8k', D17:'sec_cyber_105', M8:'peeringdb_bandwidth',
  M9:'reddit_ai_sentiment', M10:'sec_offbalance_leases', M11:'hf_open_models',
  U12:'va_deq_permits', U13:'grid_lmp_spread', U14:'us_power_imports'
};
const batchKeys = {...probeKeys, U7:'us_server_imports', U9:'fred_transformer_ppi', D7:'github_ai_commits', D8:'cisa_kev',
  D9:'fda_ai_devices', D10:'usaspending_ai', D12:'agent_mcp_velocity', D13:'quantum_qec', D14:'clinicaltrials_ai', M7:'sec_capex_ocf'};
const monthlyLabels = {U7:'两地进口合计 · 美元', U9:'变压器制造业 PPI', D8:'KEV 每月新增 · 条',
  D9:'按月新增 · 项', D10:'新签主合同累计承诺额 · 美元', D13:'纠错论文首次提交 · 篇', D14:'临床试验首次公示 · 项'};

function readIndicators(ids, data, error) {
  for (const id of ids) {
    const key = indicators.get(id)?.data_ref?.split('#/')[1];
    const item = data?.[key];
    const old = readings.get(id);
    if (revenueCodes[id]) {
      const companies = {};
      for (const code of revenueCodes[id]) {
        const row = item?.companies?.[code];
        const last = old?.companies?.[code];
        const series = row?.trend_series;
        const valid = row?.fetched_at && typeof row.source_url === 'string' && /^\d{4}-\d{2}$/.test(row.ym) &&
          [row.revenue_ntd,row.yoy_pct,row.mom_pct].every(Number.isFinite) &&
          Array.isArray(series) && series.length && series.every(Number.isFinite) &&
          Array.isArray(row.months) && row.months.length === series.length && row.months.at(-1) === row.ym;
        companies[code] = valid ? row : {...last, name:last?.name || row?.name || code,
          stale:!!last?.fetched_at, error:error?.message || row?.error || item?.error || item?.source_error || '月报数据不完整'};
      }
      readings.set(id,{...item,companies});
    } else {
      const valid = item?.fetched_at && (id === 'D3'
        ? Array.isArray(item.apps) && item.apps.length === item.seats && item.apps.every(a => Number.isInteger(a?.rank))
        : Number.isSafeInteger(item.total_installs) && item.plugins && Object.keys(item.plugins).length === 5 &&
          Object.values(item.plugins).every(p => Number.isSafeInteger(p?.installs) && Number.isFinite(p.rating)));
      readings.set(id, valid ? item : {...old, stale:!!old?.fetched_at,
        error:error?.message || item?.error || '缺少完整快照'});
    }
  }
}

async function loadSupply(file='upstream_supply_chain.json', ids=Object.keys(supplyCodes)) {
  try {
    readIndicators(ids, await metricFile(file));
  } catch (error) {
    readIndicators(ids, null, error);
  }
}

function readingHeading(id, level, text) {
  const glyph = {D3:'video', D4:'code', M5:'case', M6:'trend', U4:'activity', U2:'activity', U3:'flow'}[id];
  return `<div class="node-heading">
    <h3>${icon(glyph || 'activity')}${html(indicators.get(id)?.name || id)}</h3>
    <span class="load-flag ${level}"><i></i>${html(text)}</span>
  </div>`;
}

function appCard(id, item) {
  const store = id === 'D3';
  const ready = !!item.fetched_at;
  const level = !ready || item.stale ? 'unknown' : item.signal_level || 'unknown';
  const head = readingHeading(id,level,!ready ? '暂无数据' : item.stale ? '历史快照' :
    level === 'elevated' ? '无上榜应用' : '已更新');
  const warning = snapshotWarning(id,ready ? '沿用上次快照' : '抓取失败',item.error);
  const foot = indicatorLogic(id) + historyPanel(store ? 'app_store' : 'vscode');
  if (!ready) return head + warning + foot;
  const apps = item.apps;
  const plugins = Object.entries(item.plugins || {}).sort((a,b) => b[1].installs-a[1].installs);
  const stats = store ? [['上榜席位 / Top 100',item.seats],
    ['最佳排名 · '+(apps[0]?.name || '无上榜应用'),item.best_rank ? '#'+item.best_rank : '—']] :
    [['累计安装量',num(item.total_installs)],['跟踪插件',plugins.length+' 款']];
  const rows = store ? apps.map(a => `<tr><td><a class="accent" href="https://apps.apple.com/us/app/id${encodeURIComponent(a.app_id)}"
    target="_blank" rel="noopener noreferrer" title="${html(a.title)}">${html(a.name)} ↗</a></td><td>#${a.rank}</td></tr>`) :
    plugins.map(([key,p]) => `<tr><td><a class="accent" href="https://marketplace.visualstudio.com/items?itemName=${encodeURIComponent(key)}"
      target="_blank" rel="noopener noreferrer" title="${html(key)}">${html(p.name)} ↗</a></td>
      <td>${num(p.installs)}</td><td>${p.rating.toFixed(2)}</td></tr>`);
  return `${head}<div class="alt-source">${html(item.source)} · ${store ? '榜单更新于 ' : '采集于 '}${snapshotTime(store ? item.feed_updated_at : item.fetched_at)}</div>
    ${warning}<dl class="alt-stats">${stats.map(([k,v])=>`<div><dt>${html(k)}</dt><dd>${html(v)}</dd></div>`).join('')}</dl>
    ${rows.length ? `<table class="gpu-table"><thead><tr>${store ? '<th>美区畅销榜</th><th>排名</th>' :
      '<th>插件</th><th>安装量</th><th>评分 / 5</th>'}</tr></thead><tbody>${rows.join('')}</tbody></table>` : ''}
    ${store ? `<details class="node-info" id="app-sample"><summary>跟踪名单与榜单来源</summary>
      <p>${html(Object.values(item.sample || {}).join('、'))}</p><p><a class="accent" href="https://apps.apple.com/us/iphone/charts/36"
        target="_blank" rel="noopener noreferrer">Apple 美区 App Store 榜单 ↗</a></p></details>` : ''}
    ${foot}`;
}

function supplyRows(id) {
  return revenueCodes[id].map(code => [code,readings.get(id)?.companies[code]]).filter(([,r]) => r?.fetched_at);
}

function supplyCard(id, item) {
  const rows = supplyRows(id);
  const saved = rows.some(([,r]) => r.stale);
  const partial = rows.length < revenueCodes[id].length || saved;
  const level = ['high','elevated','normal'].find(l => rows.some(([,r]) => r.signal_level === l)) || 'unknown';
  const state = !rows.length ? '暂无数据' : rows.every(([,r]) => r.stale) ? '历史快照' :
    partial ? '部分更新' : {normal:'同比增长',elevated:'环比回落',high:'同比下降'}[level];
  const errors = Object.entries(item.companies).filter(([,r]) => r.error);
  const warning = snapshotWarning(id,partial ? '部分月报未更新' : '数据源切换与补充说明',
    errors.map(([code,r]) => code+' · '+r.error).join(' / '));
  const extra = item.lerobot || item.exports;
  const head = readingHeading(id,partial ? 'unknown' : level,state) + (extra ? `<p class="alt-source">${html(extra.stale ? '上次快照 · ' : '')}${html(extra.summary_note || extra.source_error)}</p>` : '');
  if (!rows.length) return head + warning + indicatorLogic(id);
  const amounts = rows.map(([code,r]) => `<tr>
    <td>${html(r.name)} ${code}${r.stale ? '（快照）' : ''}</td><td>${r.ym}</td>
    <td title="NT$${num(r.revenue_ntd)}">${(r.revenue_ntd/1e8).toFixed(2)}</td>
    <td>${pct(r.yoy_pct)}</td><td>${pct(r.mom_pct)}</td></tr>`);
  const plots = rows.map(([code,r]) => {
    const source = r.source_url.startsWith('https://api.finmindtrade.com/') ? 'FinMind' :
      r.source_url.includes('mopsfin.twse.com.tw') ? '公开资讯观测站' : r.source_url.includes('tpex.org.tw') ? '柜买中心' : '台湾证交所';
    const name = html(r.name);
    const line = r.months.length >= 2 ? `<div class="trend-plot"><canvas id="revenue-${code}" role="img"
      aria-label="${name}月营收，亿新台币 · ${html(r.months.map((m,i) => m+' '+r.trend_series[i]).join('，'))}"></canvas><div class="backup"></div></div>` :
      '<div class="history-note">已有 1 个月月报，满 2 个月自动成图</div>';
    const sourcePage = source === 'FinMind' ? 'https://finmind.github.io/tutor/TaiwanMarket/Fundamental/' :
      'https://mops.twse.com.tw/mops/#/web/t05st10_ifrs';
    const sourceLink = /^https:\/\/(?:api\.finmindtrade\.com|openapi\.twse\.com\.tw|www\.tpex\.org\.tw|mopsfin\.twse\.com\.tw)\//.test(r.source_url)
      ? pulseLink(sourcePage,source) : source;
    return `<div class="alt-caption">${name} · 营收（亿新台币）<span>${html(r.months[0])} 至 ${r.ym}</span></div>
      ${line}<div class="alt-source">${sourceLink}${r.history_url && source !== 'FinMind' ? ' · 历史补充 FinMind' : ''} · ${snapshotTime(r.fetched_at)}</div>`;
  });
  return `${head}<p class="alt-source">合并营收，单位为亿新台币，含非 AI 业务</p>
    <table class="gpu-table"><thead><tr><th>公司</th><th>月份</th><th>营收</th><th>同比</th><th>环比</th></tr></thead>
    <tbody>${amounts.join('')}</tbody></table>${warning}${indicatorLogic(id)}
    <div class="supply-plots">${plots.map(plot => '<div>'+plot+'</div>').join('')}</div>`;
}

const pulseKeys = {M5:'hiring', M6:'api_pricing', U4:'grid_queue', ...batchKeys};

async function loadPulseFile(file, ids) {
  let data, failure;
  try {
    data = await metricFile(file+'.json');
  } catch (e) { failure = e.message; }
  for (const id of ids) {
    const ref = indicators.get(id)?.data_ref?.split('#/')[1] || pulseKeys[id];
    const row = data?.[ref], last = readings.get(id);
    const valid = row?.fetched_at && (id === 'M5' ? row.vendors && row.counts && Number.isInteger(row.total_jobs) :
      id === 'M6' ? row.prices && [row.input_mean_usd,row.output_mean_usd,row.free_pct].every(Number.isFinite) :
      id === 'U4' ? row.grids?.ERCOT && row.grids?.PJM : row.value && row.summary_note);
    readings.set(id,valid ? row : {...(last || row),stale:!!last?.fetched_at,
      source_error:failure || row?.source_error || '未取得完整快照'});
  }
}

function pulseLink(url, label) {
  return /^https:\/\/(?:[\w.-]+)\//.test(url) ?
    `<a class="accent" href="${html(url)}" target="_blank" rel="noopener noreferrer">${html(label)} ↗</a>` : html(label);
}

function pulseStats(pairs) {
  return '<dl class="alt-stats">'+pairs.map(([k,v]) =>
    `<div><dt>${html(k)}</dt><dd>${html(v)}</dd></div>`).join('')+'</dl>';
}

const signedValue = n => (n > 0 ? '+' : '')+n;

// 招聘站名称沿用首个搜索词，展开后的关键词各自跳转到对应的网页。
function hiringPage(name, vendor, term = Object.keys(vendor.searches || {})[0]) {
  if (name === 'AWS')
    return 'https://www.amazon.jobs/en/search' + (term ? '?' + new URLSearchParams({base_query:term}) : '');
  if (name === 'Microsoft')
    return 'https://apply.careers.microsoft.com/careers' + (term ? '?' + new URLSearchParams({query:term}) : '');
  if (name === 'CoreWeave') return 'https://www.coreweave.com/careers';
  return vendor.searches?.[term] || vendor.source_url;
}

function hiringBody(item) {
  const firms = Object.keys(item.counts);
  const delta = item.coverage_changed ? '覆盖变化，暂停比较' : item.change == null ? '待比较' :
    signedValue(item.change)+(item.change_pct == null ? '' : ' · '+pct(item.change_pct));
  const stats = pulseStats([['在招基建岗 · 覆盖 '+firms.length+'/4 家',num(item.total_jobs)],
    [item.previous_day ? '较 '+item.previous_day : '较上次日快照',delta]]);
  const rows = Object.entries(item.vendors).map(([name,v]) => {
    const state = v.stale || (item.stale && v.fetched_at) ? '快照 · '+v.fetched_at.slice(0,10) :
      v.status !== 'ok' ? '暂不可用' : name === 'CoreWeave' ? '对照 · 不计入' : '计入合计';
    return `<tr><td>${pulseLink(hiringPage(name,v),name)}</td>
      <td>${countText(v.count)}</td><td>${html(state)}</td></tr>`;
  });
  const hits = Object.entries(item.vendors).filter(([,v]) => v.keyword_hits).map(([name,v]) =>
    `<p>${html(name)}${v.stale || item.stale ? '（快照）' : ''} · ${Object.entries(v.keyword_hits).map(([term,n]) =>
      pulseLink(hiringPage(name,v,term),term)+' '+countText(n)).join(' · ')}</p>`);
  return `${stats}<table class="gpu-table"><thead><tr><th>招聘站</th><th>去重岗位</th><th>统计范围</th></tr></thead>
    <tbody>${rows.join('')}</tbody></table>
    <details class="node-info" id="hiring-counts"><summary>关键词命中与去重口径</summary>
    <p>同一职位可命中多次。按职位编号去重，再筛选基建岗标题。合计和曲线仅比较同一组云厂商。</p>${hits.join('')}</details>`;
}

function pricingBody(item) {
  const stats = pulseStats([['输入均价',quote(item.input_mean_usd)],['输出均价',quote(item.output_mean_usd)]]);
  const rows = Object.entries(item.prices).map(([id,p]) => {
    const diff = item.changes?.[id];
    const cell = k => `<td>${quote(p[k])}${diff?.[k] ? ' ('+html(signedValue(diff[k]))+')' : ''}</td>`;
    return `<tr><td title="${html(id)}">${html(p.name)}</td>${cell('input_usd')}${cell('output_usd')}</tr>`;
  });
  const delta = item.direction ? `较 ${html(item.previous_day)} · ${html(item.direction)}，${item.changed_models} 款调价 ·
    降 ${item.price_cuts} 项 / 涨 ${item.price_hikes} 项` : '首次日快照 · 调价与免费数量变化待比较';
  const change = item.free_change == null ? '' : '（'+signedValue(item.free_change)+'）';
  return `<div class="alt-source">${pulseLink('https://openrouter.ai/models','OpenRouter')} · USD / 百万 tokens</div>${stats}
    <table class="gpu-table"><thead><tr><th>固定样本</th><th>输入</th><th>输出</th></tr></thead>
    <tbody>${rows.join('')}<tr><td>中位价</td><td>${quote(item.input_median_usd)}</td><td>${quote(item.output_median_usd)}</td></tr></tbody></table>
    <p class="alt-caption">免费模型 ${item.free_models} / ${item.total_models}${change}<span>${share(item.free_pct)}</span></p>
    <p class="alt-context">${delta}</p>`;
}

function gridBody(item) {
  const {ERCOT:e, PJM:p} = item.grids;
  const source = (row,name) => `<div class="alt-source">${pulseLink(row.source_url,name)} ·
    ${html(row.report_date || '暂无披露读数')}${row.stale || item.stale && row.fetched_at ? ' · 上次快照' : ''}</div>`;
  const stats = Number.isFinite(e.eligible_gw) ? pulseStats([['资格通过 · GW',e.eligible_gw],
    ['通过 / 参审项目',e.eligible_projects+' / '+e.submitted_projects]])+
    `<p class="alt-context">${html(e.summary_note || '参审总容量 '+e.submitted_gw+' GW')}。核验包含非数据中心项目。</p>` : '';
  const context = Number.isInteger(p.utilities) ?
    `<p class="alt-context">${p.utilities} 家公用事业公司申报 ${p.forecast_year} 年负荷预测调整。PJM 没有独立负荷并网队列，申报单位数不计入 ERCOT 容量。</p>` : '';
  return source(e,'ERCOT · Batch Zero')+stats+source(p,'PJM · 预测调整')+context;
}

function probeStats(r,id) {
  let detail = '';
  if (id === 'D15') {
    detail = pulseStats([['有效查询',r.queried_count+'/'+r.sample_size],['命中企业',r.value]])+
      (r.matches || []).map(m => `<p>${html(m.ticker)} · ${html(m.domain)} · ${html(m.vendors?.join(' / '))}</p>`).join('');
  } else if (id === 'D16' || id === 'D17') {
    detail = `<p class="alt-source">统计截至 ${html(r.window_end)}</p>`+pulseStats([['近 30 天',r.value],['已读 / 命中文档',r.documents_read+'/'+r.document_hits]])+
      (r.lower_bound ? '<p class="status-warning">仅为已读文档下限，不能外推至全部命中。</p>' : '')+
      (r.latest || []).map(f => `<p class="alt-source">${html(f.date)} · ${pulseLink(f.url,f.company)}</p>`).join('');
  } else if (id === 'M8') {
    detail = pulseStats([['公开互联带宽',r.value],['在用互联',countText(r.port_count)]])+
      (r.networks || []).map(n => `<p>${html(n.vendor)} · AS${html(n.asn)} · ${Number.isFinite(n.speed_mbps) ? num(n.speed_mbps)+' Mbps' : '无有效样本'}</p>`).join('');
  } else if (id === 'M10') {
    detail = Object.entries(r.vendors || {}).map(([ticker,v]) => `<p class="alt-source">
      ${pulseLink(v.excerpt_url || v.source_url,ticker)} · ${html(v.report_date)} · ${Number.isFinite(v.amount_usd_100m) ? num(v.amount_usd_100m) : '—'} 亿美元
      ${v.stale ? '（历史快照）' : ''}<br>${html(v.scope)} · 披露于 ${html(v.filed)}</p>`).join('');
  } else if (id === 'M11') {
    detail = pulseStats([['基座下载',r.value],['新微调模型',countText(r.recent_finetunes)],
      ['可比模型',countText(r.comparable_models)],['点赞变化',r.likes_change == null ? '不可比' : signedValue(r.likes_change)]]);
  } else detail = pulseStats([['最新读数',r.value]]);
  return `<p class="alt-caption">${html(r.summary_note)}</p>${detail}`;
}

function batchStats(r,id) {
  if (probeKeys[id]) return probeStats(r,id);
  if (id === 'D12') return pulseStats(Object.entries(r.packages).map(([name,p]) =>
    [name+' · 周下载'+(p.stale ? '（快照）' : ''),countText(p.weekly_downloads)+' / '+pct(p.wow_pct)]));
  if (id === 'D13') return pulseStats([['近 30 天',r.value],['较前 30 天',pct(r.change_30d_pct)]])+
    r.latest.map(p => `<p class="alt-source">${pulseLink(p.url,p.title)}</p>`).join('');
  if (id === 'D14') return pulseStats([['12 个月首次公示',r.value],[r.ym+' 新增',countText(r.trend_series.at(-1))]]);
  if (id === 'M7') return pulseStats(Object.entries(r.vendors).map(([name,v]) =>
    [name+' · '+(v.report_date || '待更新')+(v.stale ? '（快照）' : ''),v.fetched_at ?
      pct(v.capex_ocf_pct)+' / FCF '+(v.ttm_fcf_usd/1e8).toFixed(2)+' 亿美元' : '—']));
  if (id === 'D9') return pulseStats([[r.source,r.value],['非放射科占比',pct(r.non_radiology_pct)]]);
  if (id === 'D10') return pulseStats([['12 个月新签',num(r.contract_count)+' 笔'],['累计承诺额',r.value]]);
  if (id === 'D7') return pulseStats([['copilot_pr','Copilot PR'],['devin_pr','Devin PR'],['claude_commits','Claude 提交']]
    .map(([key,label]) => [label+' · 7 天'+(r.searches[key].stale ? '（快照）' : ''),countText(r.searches[key].count)]));
  if (id === 'D8') return pulseStats([['近 30 天新增',r.value],[r.ym+' 月内新增',num(r.trend_series.at(-1))+' 条']]);
  return pulseStats([[r.ym,r.value],['同比',pct(r.yoy_pct)],['环比',pct(r.mom_pct)]]);
}

function pulseCard(id,item) {
  const saved = item.stale, ready = !!item.fetched_at;
  const text = !ready ? '暂无数据' : saved ? '历史快照' : item.status === 'partial' ? '部分更新' :
    item.direction || (id === 'M5' && item.change < 0 ? '岗位减少' : '已更新');
  const head = readingHeading(id,saved || !ready || item.status === 'partial' ? 'unknown' : item.signal_level || 'unknown',text);
  const error = item.source_error;
  const warning = snapshotWarning(id,saved ? '沿用上次快照 · 查看原因' : '数据源状态与异常说明',
    !error || typeof error === 'string' ? error : Object.entries(error).map(([k,v]) => k+' · '+v).join(' / '));
  const body = ready ? (({M5:hiringBody,M6:pricingBody,U4:gridBody})[id] || batchStats)(item,id)+
    `<div class="alt-source">采集于 ${snapshotTime(item.fetched_at)}</div>` : '';
  const partial = id === 'M6' && item.partial_quotes?.prices ?
    `<details class="node-info" id="partial-prices"><summary>未计入均价的单项报价</summary>
      <p>${snapshotTime(item.partial_quotes.fetched_at)} · 输入 / 输出（USD / 百万 tokens）</p>
      ${Object.values(item.partial_quotes.prices).map(p =>
        `<p>${html(p.name)} · ${quote(p.input_usd)} / ${quote(p.output_usd)}</p>`).join('')}</details>` : '';
  const trend = monthlyLabels[id] ? (ready ? `<div class="alt-caption">${monthlyLabels[id]}</div>
    <div class="trend-plot"><canvas id="monthly-${id}" role="img"></canvas><div class="backup"></div></div>` : '') : marketTrends[pulseKeys[id]] ? historyPanel(pulseKeys[id]) : '';
  const source = probeKeys[id] && typeof item.source_url === 'string' ? '<p class="alt-source">'+pulseLink(item.source_url,'数据源')+'</p>' : '';
  return head+body+source+warning+partial+indicatorLogic(id)+trend;
}

function renderIndicators() {
  for (const [id,item] of readings) {
    const markup = pulseKeys[id] ? pulseCard(id,item) : revenueCodes[id] ? supplyCard(id,item) : appCard(id,item);
    replaceCards($('#alt-'+id), markup);
  }
}

function drawSupplyTrends() {
  for (const [id,title] of Object.entries(monthlyLabels)) {
    const r = readings.get(id);
    drawTrend('#monthly-'+id,r?.months,r?.trend_series,{title,color:'blue',xTick:m => m.slice(2),yTick:num,format:num});
  }
  for (const id of Object.keys(revenueCodes)) {
    for (const [code,r] of supplyRows(id)) {
      drawTrend('#revenue-'+code,r.months,r.trend_series,{
        title:r.name+' 月营收',color:'lilac',xTick:m => m.slice(5)+'月',yTick:num,
        format:v => v.toFixed(2)+' 亿新台币'
      });
    }
  }
}
