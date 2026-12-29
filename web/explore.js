'use strict';

// 与季度观察表、手动信号分开存储。禁用存储时仍允许本次会话使用。
function preference(key) {
  try { return JSON.parse(localStorage.getItem('ai-scout.'+key)); } catch { return null; }
}
function persist(key,value) {
  try { localStorage.setItem('ai-scout.'+key,JSON.stringify(value)); return true; }
  catch { return false; }
}
const savedStars = preference('stars.v1');
const stars = new Set(Array.isArray(savedStars) ? savedStars : []);
const savedMatrix = preference('matrix.v1');
const preferences = savedMatrix && typeof savedMatrix === 'object' ? savedMatrix : {};
const baseFilter = () => ({status:'all',timing:'',issues:false,stars:false});
function currentFilter() {
  const key = activeSector === favorites ? 'collection' : 'industry';
  if (!preferences[key] || typeof preferences[key] !== 'object') preferences[key] = baseFilter();
  return preferences[key];
}
function isIssue(id) {
  return alertRows.some(r => r.id === id && r.level !== 'normal');
}
function matchesFilter(item,f) {
  return (!f.status || f.status === 'all' || item.status === f.status) &&
    (!f.timing || item.timing_type === f.timing) && (!f.stars || stars.has(item.id)) &&
    (!f.issues || isIssue(item.id));
}
function paintStar(button,id) {
  const selected = stars.has(id);
  button.dataset.star = id;
  button.title = (selected ? '取消收藏 ' : '收藏 ')+id;
  button.setAttribute('aria-label',button.title);
  button.setAttribute('aria-pressed',selected);
  button.textContent = selected ? '★' : '☆';
}
function toggleStar(id) {
  if (stars.has(id)) stars.delete(id);
  else stars.add(id);
  const saved = persist('stars.v1',[...stars]);
  $('#star-count').textContent = stars.size;
  for (const button of document.querySelectorAll('[data-star="'+id+'"]')) paintStar(button,id);
  if (activeSector === favorites) {
    favorites.ids = [...stars];
    $('#sector-summary').textContent = stars.size+' 项指标';
    renderMatrix(sectorItems(favorites));
  } else filterMatrix();
  if ($('#metric-drawer').open) updateStepper();
  toast((stars.has(id) ? '已关注 ' : '已取消关注 ')+id+(saved ? '' : ' · 仅本次有效'));
}

const aliases = {
  D1:'OpenAI Anthropic npm',D2:'cybersecurity NVD 漏洞',D4:'Microsoft 微软 Copilot',
  D7:'Copilot Devin Claude',D12:'MCP agent', D17:'cybersecurity SEC',
  M1:'OpenAI Anthropic Claude', M2:'OpenRouter', M3:'H100 H200 B200 NVIDIA 英伟达 GPU',
  M8:'OpenAI Anthropic xAI CoreWeave', M11:'Hugging Face',
  U1:'TSMC TSM 台积电 Taiwan Semiconductor',U6:'HBM',U10:'HBM',U4:'ERCOT PJM'
};
const normalize = s => String(s).toLowerCase().replace(/[\s._/-]/g,'');
function searchMetrics(query) {
  const words = query.trim().toLowerCase().split(/\s+/).map(normalize);
  return [...indicators.values()].filter(item => alertSectors.has(item.id)).map(item => {
    const {id,name,source,alt_edge,core_contradiction} = item;
    const s = alertSectors.get(id);
    const row = downstream.get(id) || readings.get(id);
    const terms = [id,name,aliases[id],sectorName(s),s.key,layerNames[item.layer],item.timing_label,
      source,alt_edge,core_contradiction,...Object.keys(row?.vendors || {}),
      ...Object.values(row?.companies || {}).map(c => c.name),
      ...Object.keys(row?.plugins || {}),...Object.keys(row?.packages || {})];
    for (const group of [row?.models,row?.apps,row?.latest,row?.networks,row?.matches]) {
      if (Array.isArray(group)) {
        for (const r of group) terms.push(r?.id,r?.company,r?.name,r?.vendor,r?.ticker,r?.domain);
      }
    }
    if (id === 'M2') terms.push(...Object.keys(marketData?.openrouter?.vendor_counts || {}));
    if (['M5','M7','M10'].includes(id)) terms.push('Microsoft 微软 MSFT Alphabet Google 谷歌 GOOGL Amazon AWS AMZN 亚马逊 Meta');
    const fields = terms.filter(Boolean).map(normalize);
    const score = words.reduce((sum,w) => {
      const index = fields.findIndex(v => v.includes(w));
      return sum + (index < 0 ? Infinity : w === fields[0] ? -1 : index);
    },0);
    return {item,score};
  }).filter(r => Number.isFinite(r.score)).sort((a,b) => a.score-b.score).map(r => r.item);
}
function bindFinder() {
  const dialog = $('#finder'), input = $('#query'), results = $('#results');
  let index = 0;
  function select(i) {
    const n = results.children.length;
    if (!n) { input.removeAttribute('aria-activedescendant'); return; }
    index = (i+n)%n;
    for (const el of results.children) el.setAttribute('aria-selected',el === results.children[index]);
    const el = results.children[index];
    input.setAttribute('aria-activedescendant',el.id);
    el.scrollIntoView({block:'nearest',behavior:'instant'});
  }
  function update() {
    const rows = searchMetrics(input.value);
    $('#hits').textContent = rows.length+' 项匹配';
    results.innerHTML = rows.map(({id,name}) => `<button tabindex="-1" id="hit-${id}" role="option" data-hit="${id}">
      <b>${id}</b><span>${html(name)}</span><small>${html(sectorName(alertSectors.get(id)))}</small></button>`).join('');
    select(0);
  }
  function choose(id) {
    if (!id) return;
    dialog.close();
    const sector = alertSectors.get(id);
    if (sector !== activeSector) navigate('#sector/'+sector.key);
    openMetric(id);
  }
  function launch() {
    if ($('#feed').open || $('#snapshot-dialog').open) return;
    $('#sector-hint').hidden = true;
    if (!dialog.open) dialog.showModal();
    input.value = '';
    input.focus();
    update();
  }
  $('#find').disabled = false;
  $('#find').onclick = launch;
  $('#exit-search').onclick = () => dialog.close();
  input.oninput = update;
  dialog.onclick = e => {
    const hit = e.target.closest('[data-hit]');
    if (hit) choose(hit.dataset.hit);
    else if (e.target === dialog) dialog.close();
  };
  document.addEventListener('keydown',e => {
    if (e.isComposing) return;
    if (dialog.open && e.key === 'Escape') {
      e.preventDefault();
      dialog.close();
    } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      launch();
    } else if (dialog.open && ['ArrowDown','ArrowUp','Enter'].includes(e.key) && e.target === input) {
      e.preventDefault();
      if (e.key === 'Enter') choose(results.children[index]?.dataset.hit);
      else select(index+(e.key === 'ArrowDown' ? 1 : -1));
    }
  });
}
function bindExplore() {
  for (const id of stars) if (!indicators.has(id) || !alertSectors.has(id)) stars.delete(id);
  $('#star-count').textContent = stars.size;
  const hint = $('#sector-hint');
  const hide = () => hint.hidden = true;
  for (const s of sectors) {
    const tile = $('.tile[data-sector="'+s.key+'"]');
    function show() {
      const rows = sectorItems(s);
      const leading = rows.filter(i => i.timing_type === 'leading').length;
      const issues = rows.filter(i => isIssue(i.id)).length;
      const driver = s.driver || framework.get(s.key)?.core_driver || rows[0]?.core_contradiction;
      hint.innerHTML = `<b>${html(sectorName(s))}</b><p>${html(driver)}</p>前瞻 ${leading}　同步 ${rows.length-leading}　异常 ${issues}（含采集）`;
      hint.hidden = false;
      const box = tile.getBoundingClientRect();
      hint.style.left = Math.max(8,Math.min(innerWidth-hint.offsetWidth-8,box.left))+'px';
      hint.style.top = (box.bottom+hint.offsetHeight+12 < innerHeight ? box.bottom+8 : Math.max(8,box.top-hint.offsetHeight-8))+'px';
    }
    tile.onpointerenter = e => { if (e.pointerType !== 'touch') show(); };
    tile.onfocus = () => { if (tile.matches(':focus-visible')) show(); };
    tile.onpointerleave = tile.onblur = hide;
  }
  window.addEventListener('scroll',hide,{passive:true});
  window.addEventListener('resize',hide);
  document.addEventListener('keydown',e => { if (e.key === 'Escape') hide(); });
  bindFinder();
}
