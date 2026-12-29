'use strict';

// 只在视图层定义行业归属。编号、状态和计数来自指标注册表。
const layers = [
  {key:'downstream', title:'第一层｜下游·应用需求', icon:'layers', items:[
    {key:'Cybersecurity', ids:['D2','D8','D17']},
    {key:'Coding_DevTools', ids:['D1','D4','D7']},
    {key:'Agents_Workflow', ids:['D5','D6','D12'], watch:true},
    {key:'Video_Multimodal', ids:['D3'],
      driver:'观察 AI 应用在美区畅销榜的覆盖面与排名变化。样本横跨多模态创作和对话助手。'},
    {key:'Bio_Healthcare', ids:['D9','D14']},
    {key:'Robotics_Embodied', ids:['D11']},
    {key:'Legal_Finance_SaaS', ids:['D10','D15','D16']},
    {key:'early', title:'极早期观察池', ids:['D13'], watch:true,
      driver:'关注量子计算等低频赛道的技术验证和商业试用，等待可重复的客户证据。'}
  ]},
  {key:'midstream', title:'第二层｜中游·模型与云', icon:'flow', items:[
    {key:'models', title:'大模型厂商', ids:['M1','M2','M4','M9','M11'], nodes:['arr_sentiment'],
      driver:'对照 OpenAI、Anthropic 的负载事件与 OpenRouter 的高价在架模型占比，判断调用增长能否转化为付费需求。'},
    {key:'vast_ai', title:'二级算力云', ids:['M3'],
      driver:'结合 Vast.ai 的 H100、B200 现货报价与可租库存，观察短期算力供需。'},
    {key:'cloud', title:'超大规模云厂商', ids:['M5','M6','M7','M8','M10'], nodes:['MSFT','GOOGL','AMZN','META'],
      driver:'跟踪 MSFT、GOOGL、AMZN、META 的机房扩建、云业务收入与模型降价，核对投入能否带来持续增收。'}
  ]},
  {key:'upstream', title:'第三层｜上游·硬件与基建', icon:'chip', items:[
    {key:'chips_packaging', ids:['U1','U7','U8'],
      driver:'以台积电（TSMC）月度营收和同比斜率观察芯片出货与先进封装需求，结合非 AI 业务波动判断。'},
    {key:'hbm', ids:['U6','U10'], driver:'跟踪 HBM 代际切换、产能锁定与合约价差，验证高带宽存储的供给约束。'},
    {key:'interconnect', ids:['U3','U11'], driver:'观察光模块、PCB 与高速互连材料订单，判断集群扩建能否带动单卡互连用量上升。'},
    {key:'physical_infra', ids:['U2','U4','U5','U9','U12','U13','U14'], driver:'跟踪液冷交付、电网接入与电力设备交期，判断数据中心项目何时能实际投运。'}
  ]}
];
const sectors = layers.flatMap(layer => layer.items.map(item => ({...item, layer:layer.key})));
let activeSector = null;
let marketData;
let mapScroll = 0;
let lastTile;
const favorites = {key:'favorites',title:'我的关注',layer:'favorites',ids:[],
  driver:'跨行业收藏 · 用星标管理本机关注列表，打开详情后可用方向键切换。'};

function sectorName(sector) {
  return sector.title || framework.get(sector.key)?.name || label(sector.key);
}

function sectorItems(sector) {
  return sector.ids.map(id => indicators.get(id)).filter(Boolean);
}

function pulse(s) {
  const sdk = downstream.get('D1'), cve = downstream.get('D2');
  const tsmc = liveNode('chips_packaging')?.tsmc;
  const gpu = marketData?.vast_ai;
  const store = readings.get('D3'), extensions = readings.get('D4');
  const compact = n => n >= 1e8 ? (n / 1e8).toFixed(2)+' 亿' :
    n >= 1e4 ? (n / 1e4).toFixed(2)+' 万' : num(n);
  const result = (value, unit, source, id) => ({
    value, unit, level:!source.stale && source.status !== 'partial' &&
      !alertRows.some(r => r.id === id && r.level === 'unknown') && ['normal','high','elevated'].includes(source.signal_level) ? source.signal_level : 'unknown',
    saved:!!source.stale
  });
  if (s.key === 'Cybersecurity' && Number.isInteger(cve?.last_30d_count))
    return result(num(cve.last_30d_count),'条 AI 相关漏洞 / 30 天',cve);
  if (s.key === 'Video_Multimodal' && Number.isInteger(store?.seats))
    return result(store.seats,'席 · 美区畅销榜 Top 100',store);
  if (s.key === 'Coding_DevTools') {
    const hasSdk = Number.isInteger(sdk?.total_weekly_downloads);
    if (Number.isInteger(extensions?.total_installs) && (!extensions.stale || !hasSdk || sdk.stale))
      return result(compact(extensions.total_installs),'次插件安装',extensions);
    if (hasSdk) return result(compact(sdk.total_weekly_downloads),'次 SDK 下载 / 周',sdk);
  }
  if (s.key === 'cloud') {
    const jobs = readings.get('M5'), price = readings.get('M6');
    const hasPrice = Number.isFinite(price?.input_mean_usd);
    if (Number.isInteger(jobs?.total_jobs) && (!jobs.stale || !hasPrice || price.stale)) {
      const firms = Object.keys(jobs.counts);
      const scope = firms.length === 1 ? firms[0] : firms.length+' 家';
      return result(num(jobs.total_jobs),'个基建岗 · '+scope,jobs,'M5');
    }
    if (hasPrice) return result(quote(price.input_mean_usd),'旗舰输入均价 / 百万 tokens',price);
    return result('—','招聘与报价暂不可用',{});
  }
  if (s.key === 'physical_infra') {
    const queue = readings.get('U4');
    const grid = queue?.grids?.ERCOT;
    if (!supplyRows('U2').some(([,r]) => !r.stale) && Number.isFinite(grid?.eligible_gw))
      return result(grid.eligible_gw+' GW','ERCOT 资格通过',{...queue,stale:queue.stale || grid.stale});
  }
  for (const id of s.ids.filter(id => supplyCodes[id])) {
    const companies = supplyRows(id).map(([,r]) => r);
    const row = companies.find(r => !r.stale) || companies[0];
    if (row) {
      const live = companies.filter(r => !r.stale);
      const group = live.length ? live : companies;
      const level = ['high','elevated','normal'].find(l => group.some(r => r.signal_level === l));
      const main = group.find(r => r.signal_level === level) || row;
      return result(yoyText(main.yoy_pct),main.name+' 营收同比',main);
    }
  }
  if (s.key === 'chips_packaging' && tsmc?.monthly.length)
    return result(yoyText(tsmc.monthly.at(-1).yoy_pct),'TSMC 营收同比',{...tsmc,stale:!!tsmc.error});
  if (s.key === 'vast_ai' && Number.isFinite(gpu?.h100?.median_dph_usd))
    return result('$'+gpu.h100.median_dph_usd.toFixed(2)+'/hr','H100 中位价',{...gpu,stale:marketData.stale || gpu.stale},'M3');
  if (s.key === 'models') {
    const sites = Object.keys(statusSites).map(v => marketData?.status_pages?.find(r => r?.vendor === v))
      .filter(site => Number.isInteger(site?.api_load_hits_7d));
    const router = marketData?.openrouter;
    const routerSignal = {...router,stale:marketData?.stale || router?.stale};
    const site = sites.find(r => !r.error && !r.stale);
    if (site || sites.length && !router?.top_models?.[0]) {
      const primary = site || sites[0];
      const level = ['high','elevated','normal'].find(l => sites.some(r => r.signal_level === l));
      return result(primary.api_load_hits_7d,primary.vendor+' 限流故障 / 7 天',
        {signal_level:level,stale:marketData.stale || !site});
    }
    if (router?.top_models?.[0]) return result(router.top_models[0],'OpenRouter 周榜第一',routerSignal);
    if (Number.isFinite(router?.high_price_pct)) return result(share(router.high_price_pct),'高价模型占比',routerSignal);
  }
  const added = s.ids.find(id => ['D9','D10','D11','U10','D12','D13'].includes(id));
  const reading = readings.get(added);
  if (added === 'D12') {
    const downloads = reading?.total_weekly_downloads ?? reading?.weekly_subtotal;
    if (Number.isInteger(downloads)) return result(compact(downloads),reading.summary_note?.replace(/(\d+\/\d+)\s*包/, '$1 框架'),reading);
  }
  if (reading?.value) return result(reading.value,reading.summary_note,reading);
  if (sectorItems(s).some(item => item.status === 'live'))
    return {value:'—',unit:'等待有效快照',level:'unknown'};
  const baseline = sectorItems(s).some(item => item.status === 'benchmark');
  return baseline ? {value:'基准追踪',unit:'待季报核验',level:'reference'} :
    {value:'—',unit:'待接入',level:'pending-light'};
}

const lampNames = {normal:'正常', elevated:'关注', high:'预警', reference:'预期基准', 'pending-light':'待接入'};
function tileContent(s) {
  const p = pulse(s);
  const items = sectorItems(s);
  const n = status => items.filter(row => row.status === status).length;
  const count = [(n('live') || !n('benchmark')) ? n('live')+' Live' : '', n('benchmark') && n('benchmark')+' 基准',
    n('pending') && n('pending')+' 待接入'].filter(Boolean).join(' / ');
  const state = p.saved ? '历史快照' : lampNames[p.level] || '暂无数据';
  const badge = s.key === 'early' ? '<em>潜伏观察</em>' : '';
  return `<span class="tile-title"><i class="lamp ${p.level} ${p.saved ? 'saved' : ''}" role="img"
      aria-label="${state}"></i>${html(sectorName(s))}${badge}</span>
    <span class="metric-count">${count}</span>
    <span class="pulse"><strong>${html(p.value)}</strong>${html(p.unit)}${p.saved ? ' · 快照' : ''}</span>`;
}

function renderMap() {
  const items = [...indicators.values()];
  const n = status => items.filter(row => row.status === status).length;
  $('#map-stats').textContent = `${sectors.length} 个细分行业　·　${n('live')} 项 Live 指标　·　${n('benchmark')} 项预期基准　·　${n('pending')} 项待接入`;
  $('#sectors').innerHTML = layers.map(layer => {
    const [number,title] = layer.title.split('｜');
    return `<section id="${layer.key}" class="map-layer panel ${layer.key}" aria-labelledby="${layer.key}-title">
      <h2 id="${layer.key}-title">${icon(layer.icon)}<small>${number}</small><span>｜</span>${title}</h2>
      <div class="tiles">${sectors.filter(s => s.layer === layer.key).map(s => `<button class="tile" data-sector="${s.key}"
        aria-description="点击放大查看详情" aria-describedby="sector-hint">${tileContent(s)}</button>`).join('')}</div>
    </section>`;
  }).join('');
}

function updatePulses() {
  for (const s of sectors) {
    const tile = $(`.tile[data-sector="${s.key}"]`);
    if (tile) replaceCards(tile,tileContent(s));
  }
}

function showSector(s, openWatch) {
  const group = layers.find(layer => layer.key === s.layer);
  const node = framework.get(s.key);
  $('#zoom').className = s.layer;
  $('#crumb').textContent = group?.title || '跨行业 / 我的关注';
  $('#sector-title').textContent = sectorName(s);
  $('#driver').textContent = s.driver || node?.core_driver || '';
  const items = sectorItems(s);
  $('#sector-summary').textContent = items.length+' 项指标';
  setMetricView(preferences.view);
  $('#metric-matrix').replaceChildren();
  renderMatrix(items);


  // 模板中的研究节点和高速互连行业口径不在注册表内，单独保留，不计入指标数。
  const nodes = (s.nodes || []).map(id => framework.get(id)).filter(Boolean);
  const extra = $('#research-extra');
  const reference = node?.status === 'benchmark' && !items.some(item => item.status === 'benchmark');
  extra.hidden = !nodes.length && !reference;
  extra.open = false;
  extra.querySelector('summary').textContent = reference ? '行业参考口径' :
    nodes.map(n => n.name).join(' · ')+' 观察要点';
  $('#research-nodes').dataset.group = nodes[0]?.group || '';
  $('#research-nodes').innerHTML = reference ? benchmarkCard(node) : nodes.map(pendingCard).join('');
  $('#watchlist').hidden = !s.watch;
  $('#watchlist').open = openWatch;
}

function showView(hash, origin) {
  $('#sector-hint').hidden = true;
  if ($('#finder').open) $('#finder').close();
  if ($('#metric-drawer').open) closeMetric(true);
  const deep = hash.startsWith('#metric/') ? hash.slice(8) : '';
  favorites.ids = [...stars].filter(id => indicators.has(id));
  const openWatch = hash === '#watchlist';
  const sector = hash === '#favorites' ? favorites : alertSectors.get(deep) || sectors.find(s => hash === '#sector/'+s.key || (openWatch && s.key === 'Agents_Workflow'));
  const view = sector ? '#zoom' : hash === '#signals' ? '#signals' : '#overview';
  if (!$('#overview').hidden && view !== '#overview') mapScroll = window.scrollY;
  const backToMap = $('#overview').hidden && view === '#overview';
  activeSector = sector || null;
  for (const id of ['#overview','#signals','#zoom']) $(id).hidden = view !== id;
  for (const link of document.querySelectorAll('.top nav a')) {
    const selected = link.hash === (sector === favorites ? '#favorites' : sector ? '#overview' : view);
    link.classList.toggle('active',selected);
    if (selected) link.setAttribute('aria-current','page');
    else link.removeAttribute('aria-current');
  }
  clearCharts();
  if (sector) showSector(sector, openWatch);
  document.title = (sector ? sectorName(sector) : $('.top nav .active').textContent)+' · AI Scout';
  const returning = backToMap && !['#downstream','#midstream','#upstream'].includes(hash);
  window.scrollTo({top:returning ? mapScroll : 0, behavior:'instant'});
  const motion = !matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (sector) {
    $('#back-map').focus({preventScroll:true});
    if (deep) openMetric(deep);
    else if (openWatch) $('#watchlist').scrollIntoView({behavior:'instant'});
    else if (origin && motion) {
      const pivot = `${origin.x + origin.width/2}px ${origin.y + origin.height/2}px`;
      $('main').animate([{transform:'scale(.97)',transformOrigin:pivot,opacity:.55},
        {transform:'scale(1)',transformOrigin:pivot,opacity:1}],{duration:220,easing:'cubic-bezier(.18,.82,.25,1)'});
    }
  } else if (returning) {
    lastTile?.focus({preventScroll:true});
    if (motion) $('#overview').animate([{transform:'scale(1.015)',opacity:.5},{transform:'scale(1)',opacity:1}],{duration:210});
  } else if (['#downstream','#midstream','#upstream'].includes(hash)) {
    $(hash).scrollIntoView({behavior:'instant'});
  }
}

function navigate(hash, tile) {
  const origin = tile?.getBoundingClientRect();
  if (tile) lastTile = tile;
  if (hash !== location.hash) history.pushState(null,'',hash);
  showView(hash,origin);
}

function bindNavigation() {
  history.scrollRestoration = 'manual';
  $('.top').addEventListener('click',event => {
    const link = event.target.closest('a[href^="#"]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(link.hash);
  });
  $('#sectors').onclick = event => {
    const tile = event.target.closest('.tile');
    if (tile) navigate('#sector/'+tile.dataset.sector,tile);
  };
  $('#back-map').onclick = () => navigate('#overview');
  bindZoom();
  bindExplore();
  window.addEventListener('popstate',() => showView(location.hash));
  document.addEventListener('keydown',event => {
    if (!event.defaultPrevented && event.key === 'Escape' && activeSector && !$('dialog[open]') &&
        !event.target.closest('input,textarea,select')) navigate('#overview');
  });
}
