'use strict';

// 摘要与详情使用同一轮加载的快照。多厂商指标按原顺序并列，不把报价或同比相加。
function compactReading(item) {
  const {id,status} = item;
  const node = framework.get(alertSectors.get(id)?.key);
  if (status === 'benchmark') return {
    level:'reference', value:'基准追踪', note:node?.watch_points ? node.watch_points.length+' 条观察要点 · 待季报核验' : '基准配置暂不可用'
  };
  if (status === 'pending') return {level:'pending-light', value:'待接入', note:'采集计划 · '+item.automation_level};

  const missing = {level:'unknown',value:'—',note:'等待有效快照'};
  // 异动榜已将同一指标的厂商按预警等级排序。
  const alert = alertRows.find(row => row.id === id);
  const level = alert?.level || 'unknown';
  const read = (source, value, note, series, title) => ({
    level, value, note, series, title, saved:!!source.stale
  });
  const history = (key, source, value, note, latest) => {
    const rows = trendRows(key);
    const [field,title] = marketTrends[key].fields[0];
    // 采集器先写最新快照，整轮结束才写历史。新值不能搭配旧归档的涨跌幅。
    if (!rows.length || rows.at(-1)[field] !== (latest ?? source[field]))
      return read(source,value,note+' · 待归档');
    if (rows.length === 1) note += ' · 1 天快照';
    const comparable = rows.every((r,i) => !i || adjacent(rows[i-1].date,r.date,1) && sameScope(key,rows[i-1],r));
    return read(source,value,note,comparable ? rows.map(r => r[field]) : null,title);
  };
  const r = downstream.get(id) || readings.get(id);
  if (id === 'D16' && r?.fetched_at && r.lower_bound) return read(r,r.value,coverageNote(id,r));
  if (id === 'D12' && Number.isInteger(r?.total_weekly_downloads)) return history(batchKeys[id],r,r.value,r.summary_note);
  if (id === 'U11' && r?.fetched_at) return read(r,r.value,r.summary_note);
  if (id === 'D7' && Number.isInteger(r?.total_pr)) return history(batchKeys[id],r,r.value,r.summary_note);
  if ((batchKeys[id] || id === 'D11' || id === 'U10') && r?.fetched_at)
    return read(r,r.value,r.summary_note,r.trend_series,monthlyLabels[id]);
  if (id === 'D1' && r?.trend_series?.length)
    return read(r,num(r.total_weekly_downloads)+' 次','近 7 天 · 周环比 '+pct(r.wow_pct),r.trend_series,'周下载量');
  if (id === 'D2' && r?.trend_series?.length)
    return read(r,num(r.last_30d_count)+' 条','近 30 天 · 7 天新增 '+num(r.last_7d_count)+' 条',r.trend_series,'每周新增 CVE');
  if (id === 'D3' && r?.fetched_at)
    return history('app_store',r,r.seats+' 席',r.best_rank ? '最高第 '+r.best_rank+' 名' : '暂无上榜应用');
  if (id === 'D4' && r?.fetched_at)
    return history('vscode',r,num(r.total_installs)+' 次',Object.keys(r.plugins).length+' 款插件');
  if (id === 'M1') {
    const sites = marketData.status_pages.filter(site => Number.isInteger(site.api_load_hits_7d));
    if (!sites.length) return missing;
    return read({stale:marketData.stale || sites.some(site => site.stale)},
      sites.map(site => num(site.api_load_hits_7d)).join(' / ')+' 次',
      sites.map(site => site.vendor).join(' / ')+' · 7 天负载命中');
  }
  if (id === 'M2' || id === 'M3') {
    const router = id === 'M2', key = router ? 'openrouter' : 'vast_ai';
    const row = marketData[key];
    const value = router ? row?.high_price_pct : row?.h100?.median_dph_usd;
    if (!Number.isFinite(value)) return missing;
    return history(key,{stale:marketData.stale || row.stale},router ? share(value) : '$'+value.toFixed(2)+'/hr',
      router ? '高价占比 · 在架 '+countText(row.total_models)+' 款' : 'H100 中位价 · 可租 '+countText(row.h100.available_count)+' 张',value);
  }
  if (id === 'M5' && r?.fetched_at)
    return history('hiring',r,num(r.total_jobs)+' 岗','覆盖 '+Object.keys(r.counts).length+'/4 家');
  if (id === 'M6' && r?.fetched_at)
    return history('api_pricing',r,quote(r.input_mean_usd),'输入均价 / 百万 tokens');
  if (id === 'U1' && node?.tsmc?.monthly.length) {
    const last = node.tsmc.monthly.at(-1);
    return read({stale:node.tsmc.error},yoyText(last.yoy_pct),'营收同比 · 环比 '+pct(last.mom_pct),node.trend_series,'营收同比');
  }
  if (revenueCodes[id]) {
    const rows = supplyRows(id).map(([,row]) => row);
    if (!rows.length) return missing;
    if (id === 'U8') return read({stale:rows.some(row => row.stale)},
      rows.filter(row => row.yoy_pct > 0).length+'/'+rows.length+' 家','月营收同比增长 · 设备与 ASIC');
    const names = rows.map(row => row.name).join(' / ');
    return read({stale:rows.some(row => row.stale)},rows.map(row => yoyText(row.yoy_pct)).join(' / '),
      names+' · 营收同比',rows.length === 1 ? rows[0].trend_series : null,names+'月度营收');
  }
  const grid = r?.grids?.ERCOT;
  if (id === 'U4' && Number.isFinite(grid?.eligible_gw))
    return history('grid_queue',{stale:r.stale || grid.stale},grid.eligible_gw+' GW','ERCOT 资格通过',grid.eligible_gw);
  if (!r && alert?.reason && level !== 'unknown') return read({},alert.value,alert.reason);
  return missing;
}

function metricSpark({series,title}, id) {
  if (!series || series.length < 2 || !series.every(Number.isFinite)) return '';
  const source = downstream.get(id) || readings.get(id);
  const dates = source?.week_ends || source?.months || (id === 'U1' ?
    liveNode('chips_packaging')?.tsmc?.monthly.map(r => r.ym) : revenueCodes[id] ? supplyRows(id)[0]?.[1].months : null);
  if (dates && (dates.length !== series.length ||
      dates.some((date,i) => i && !adjacent(dates[i-1],date,source?.week_ends ? 7 : 0)) ||
      dates.at(-1) === new Date().toISOString().slice(0,7))) return '';
  // 只有两次归档时，显示两次快照间的变化，避免微小波动占满整条火花线。
  if (series.length === 2) {
    const [prev,last] = series;
    const delta = id === 'M2' ? signedValue(+(last-prev).toFixed(2))+' pp' :
      prev ? pct((last/prev-1)*100) : signedValue(last-prev);
    return `<span class="metric-delta" title="${html(title)} · ${prev} → ${last}">较前值 ${delta}</span>`;
  }
  const values = series.slice(-32);
  const low = Math.min(...values), range = Math.max(...values)-low;
  const points = values.map((v,i) => [3+i*98/(values.length-1),range ? 27-(v-low)*22/range : 16]);
  return `<svg class="metric-spark" viewBox="0 0 104 32" aria-hidden="true">
    <title>${html(title)} · ${values.join(' → ')}</title>
    <polyline points="${points.join(' ')}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/>
    <circle cx="101" cy="${points.at(-1)[1]}" r="3" fill="currentColor"/>
  </svg>`;
}

function timingBadge(item, compact = false) {
  const label = item.timing_label;
  return `<span class="timing-badge ${item.timing_type === 'leading' ? 'leading' : 'coincident'}"
    title="${html(item.timing_reason)}" aria-label="${html(label)}">${html(compact ? label.slice(0,2) : label)}</span>`;
}

function renderMatrix(items) {
  const matrix = $('#metric-matrix');
  for (const entry of [...matrix.children]) {
    if (!items.some(i => i.id === entry.dataset.id)) entry.remove();
  }
  // 每分钟刷新只更新按钮内容，保留筛选状态、焦点和抽屉关闭时的返回位置。
  for (const item of items) {
    let card = matrix.querySelector(`[data-metric="${item.id}"]`);
    if (!card) {
      card = document.createElement('button');
      card.className = 'metric-tile';
      card.dataset.metric = item.id;
      card.dataset.status = item.status;
      card.setAttribute('aria-haspopup','dialog');
      card.setAttribute('aria-controls','metric-drawer');
      const entry = document.createElement('div');
      entry.className = 'metric-entry';
      entry.dataset.id = item.id;
      const star = document.createElement('button');
      star.className = 'star';
      paintStar(star,item.id);
      entry.append(card,star);
      matrix.append(entry);
    }
    const reading = compactReading(item);
    const {level,saved,value} = reading;
    const note = (activeSector === favorites ? sectorName(alertSectors.get(item.id))+' · ' : '')+reading.note;
    const badge = saved ? '历史快照' : lampNames[level] || alertRows.find(r => r.id === item.id)?.value || '待更新';
    replaceCards(card,`<span class="metric-code">${html(item.id)}</span>
      <span class="metric-state"><i class="lamp ${level} ${saved ? 'saved' : ''}"></i>${badge}</span>
      <span class="metric-freq">${icon('calendar')}${html(item.frequency)}</span>
      <span class="metric-name" title="${html(item.name)}">${timingBadge(item,true)} ${html(item.name)}</span>
      <strong class="metric-value">${html(value)}</strong>
      ${saved || level === "unknown" ? "" : metricSpark(reading,item.id)}
      <span class="metric-note" title="${html(note)}">${html(note)}</span>
      <span class="metric-more">展开详情 ▾</span>`);
  }
  filterMatrix();
}

function filterMatrix() {
  const filter = currentFilter();
  const entries = [...$('#metric-matrix').children];
  const items = entries.map(el => indicators.get(el.dataset.id));
  for (const button of $('#metric-filters').children) {
    const key = button.dataset.status;
    button.setAttribute('aria-pressed',key === filter.status);
    button.querySelector('b').textContent = items.filter(i => matchesFilter(i,{...filter,status:key})).length;
  }
  for (const button of document.querySelectorAll('[data-filter]')) {
    const key = button.dataset.filter;
    button.setAttribute('aria-pressed',filter.timing === key || !!filter[key]);
  }
  entries.forEach((el,i) => el.hidden = !matchesFilter(items[i],filter));
  const n = entries.filter(el => !el.hidden).length;
  $('#match-count').textContent = `${n} / ${entries.length} 项${filter.issues ? ' · 含采集异常' : ''}`;
  const empty = $('#metrics-empty');
  empty.hidden = n > 0;
  empty.querySelector('span').textContent = entries.length ? '当前筛选下暂无指标' :
    activeSector === favorites ? '尚未关注指标，点击指标旁的 ☆ 添加' : '该行业暂无监测指标';
  empty.querySelector('button').textContent = entries.length ? '清空筛选' : '返回全景地图';
}

function setMetricView(view) {
  view = view === 'list' ? 'list' : 'grid';
  $('#metric-matrix').dataset.view = view;
  for (const button of $('#metric-view').children) button.setAttribute('aria-pressed',button.dataset.view === view);
}

let closeTimer;
function drawerSequence() {
  const id = $('#metric-drawer').dataset.id;
  const ids = sectorItems(activeSector).map(r => r.id);
  return ids.includes(id) ? ids : [id,...ids];
}
function updateStepper() {
  const ids = drawerSequence();
  $('#position').title = activeSector === favorites ? '全部关注指标' : '本行业全部指标，含筛选外项目';
  $('#position').textContent = (ids.indexOf($('#metric-drawer').dataset.id)+1)+' / '+ids.length;
  $('#previous').disabled = $('#next').disabled = ids.length < 2;
}
function stepMetric(offset) {
  const ids = drawerSequence();
  const n = ids.indexOf($('#metric-drawer').dataset.id);
  if (ids.length > 1) openMetric(ids[(n+ids.length+offset)%ids.length]);
}
function updateQualityNote() {
  const id = $('#metric-drawer').dataset.id;
  const quality = [...new Set(alertRows.filter(r => r.id === id && r.level === 'unknown').map(r => r.value))];
  const note = $('#data-note');
  note.hidden = !quality.length;
  note.textContent = quality.join(' · ')+'，请核对样本与采集时间，不作当前业务判断。';
}
function openMetric(id, logic) {
  const item = indicators.get(id);
  if (!item) return;
  const trigger = $(`#metric-matrix [data-metric="${id}"]`);
  if (!trigger) return;
  const drawer = $('#metric-drawer');
  clearTimeout(closeTimer);
  drawer.classList.remove('leaving');
  if (drawer.dataset.id !== id) clearCharts();
  drawer.dataset.id = id;
  updateStepper();
  updateQualityNote();
  paintStar($('#drawer-star'),id);
  $('#manual-link').hidden = true;
  if (location.hash.startsWith('#metric/')) history.replaceState(null,'','#metric/'+id);
  $('#timing-note').textContent = item.timing_reason;
  const market = ['M1','M2','M3'].includes(id);
  $('#drawer-context').innerHTML = `${html(sectorName(alertSectors.get(id)))} / ${html(item.frequency)} ${timingBadge(item)}`;
  $('#drawer-title').innerHTML = `<span class="metric-code">${html(id)}</span>${html(item.name)}`;
  $('#market-detail').hidden = !market;
  $('#market').dataset.market = id;
  $('#market h3').textContent = {M1:'厂商系统状态',M2:'在架模型与周榜',M3:'现货报价与可租库存'}[id] || '';
  $('#detail-grid').hidden = market;
  for (const card of document.querySelectorAll('#detail-grid > article'))
    card.hidden = card.id !== (id === 'U1' ? 'tsmc' : 'alt-'+id);
  const node = framework.get(alertSectors.get(id)?.key);
  const registry = $('#registry-detail');
  registry.replaceChildren();
  if (item.status === 'pending') registry.innerHTML = candidateCard(item);
  else if (item.status === 'benchmark' && node) registry.innerHTML = benchmarkCard(node);
  else if (!market && !$('#alt-'+id) && id !== 'U1') registry.innerHTML = indicatorLogic(id);
  else if (!market && !$('#detail-grid > article:not([hidden])')?.childElementCount)
    registry.innerHTML = '<p class="status-warning">暂无详情数据</p>'+indicatorLogic(id);
  for (const card of document.querySelectorAll('#status-cards .status-card'))
    card.classList.toggle('located',!!logic && !!card.querySelector('#logic-'+logic));
  if (!drawer.open) {
    trigger.focus({preventScroll:true});
    drawer.showModal();
  } else if (!document.activeElement.closest('.drawer-head')) $('#drawer-close').focus({preventScroll:true});
  drawer.scrollTop = 0;
  drawCharts();
}

function closeMetric(immediate = false) {
  const drawer = $('#metric-drawer');
  clearTimeout(closeTimer);
  function finish() {
    drawer.classList.remove('leaving');
    drawer.close();
    clearCharts();
    if (!immediate && location.hash.startsWith('#metric/')) history.replaceState(null,'','#sector/'+activeSector.key);
    if (!immediate) {
      const entry = $('#metric-matrix [data-metric="'+drawer.dataset.id+'"]');
      (entry && !entry.parentElement.hidden ? entry : $('#back-map')).focus({preventScroll:true});
    }
  }
  if (immediate || matchMedia('(prefers-reduced-motion: reduce)').matches) finish();
  else {
    drawer.classList.add('leaving');
    closeTimer = setTimeout(finish,180);
  }
}

function bindZoom() {
  function apply(patch) {
    Object.assign(currentFilter(),patch);
    filterMatrix();
    if (!persist('matrix.v1',preferences)) toast('筛选设置仅本次有效');
  }
  $('#metric-filters').onclick = e => {
    const button = e.target.closest('button');
    if (button) apply({status:button.dataset.status});
  };
  $('#refine').onclick = e => {
    const key = e.target.dataset.filter;
    if (e.target.id === 'clear-filters') apply(baseFilter());
    else if (key === 'issues' || key === 'stars') apply({[key]:!currentFilter()[key]});
    else if (key) apply({timing:currentFilter().timing === key ? '' : key});
  };
  $('#metric-view').onclick = event => {
    const button = event.target.closest('button');
    if (!button) return;
    preferences.view = button.dataset.view;
    setMetricView(preferences.view);
    persist('matrix.v1',preferences);
  };
  $('#metric-matrix').onclick = event => {
    const card = event.target.closest('.metric-tile');
    if (card) openMetric(card.dataset.metric);
    else if (event.target.dataset.star) toggleStar(event.target.dataset.star);
  };
  $('#metrics-empty button').onclick = () => {
    if ($('#metric-matrix').childElementCount) {
      apply(baseFilter());
      $('#metric-filters button').focus();
    } else navigate('#overview');
  };
  const drawer = $('#metric-drawer');
  $('#previous').onclick = () => stepMetric(-1);
  $('#next').onclick = () => stepMetric(1);
  $('#drawer-star').onclick = () => toggleStar(drawer.dataset.id);
  $('#copy-link').onclick = async () => {
    const url = new URL(location.href);
    url.hash = 'metric/'+drawer.dataset.id;
    try {
      await navigator.clipboard.writeText(url.href);
      toast('已复制指标链接');
    } catch {
      const field = $('#manual-link');
      field.value = url.href;
      field.hidden = false;
      field.select();
      toast('请按 ⌘ C 或 Ctrl C 复制');
    }
  };
  drawer.onkeydown = e => {
    if (e.altKey || e.ctrlKey || e.metaKey || e.target.closest('input,select,textarea,[contenteditable]')) return;
    if (['ArrowLeft','ArrowRight'].includes(e.key)) {
      e.preventDefault();
      stepMetric(e.key === 'ArrowLeft' ? -1 : 1);
    }
  };
  $('#drawer-close').onclick = () => closeMetric();
  drawer.oncancel = event => { event.preventDefault(); closeMetric(); };
  drawer.onclick = event => {
    if (event.target === drawer && event.clientX < drawer.getBoundingClientRect().left) closeMetric();
  };
}
