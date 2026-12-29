'use strict';

const graphs = new Map();

function clearCharts() {
  for (const chart of graphs.values()) chart.destroy();
  graphs.clear();
}

function drawTsmcTrend() {
  const node = liveNode('chips_packaging');
  drawTrend('#tsmc-chart', node?.tsmc?.monthly.map(row => row.ym), node?.trend_series, {
    title:'营收同比', color:'lilac', format:yoyText, xTick:s => s.slice(5)+'月', yTick:v => v+'%'
  });
}

function drawDownstreamTrends() {
  for (const [id,item] of downstream) {
    const sdk = id === 'D1';
    drawTrend(`#${id}-chart`, item.week_ends, item.trend_series, {
      title:sdk ? '周下载量 · 次' : '周新增 CVE · 条', color:sdk ? 'accent' : 'blue',
      format:num, xTick:s => s.slice(5).replace('-', '/'),
      yTick:v => sdk ? v.toLocaleString('zh-CN',{notation:'compact',maximumFractionDigits:2}) : num(v)
    });
  }
}

function drawMarketTrends() {
  for (const [key,trend] of Object.entries(marketTrends)) {
    const id = `#history-${key}`;
    const rows = trendRows(key);
    const [field,title,format] = trend.fields[trend.selected || 0];
    const labels = rows.map(r => r.date);
    const values = rows.map(r => r[field]);
    if ($(id)) $(id).setAttribute('aria-label', `${key} · ${title} · ${rows.length} 天快照`);
    drawTrend(id, labels, values, {
      title, format, key, rows, field, color:'blue', xTick:s => s.slice(5).replace('-', '/'), yTick:format,
      precision:format === num && trend.id !== 'U4' ? 0 : undefined,
      afterLabel:ctx => {
        const row = rows[ctx.dataIndex];
        if (row.ercot_report_date) return '披露日 · '+row.ercot_report_date;
        if (row.best_rank) return '最高排名 · #'+row.best_rank;
        return row.top_model ? `周榜第一 · ${row.top_model}` : '';
      }
    });
  }
}

function drawCharts() {
  if (!$('#metric-drawer').open) return;
  drawTsmcTrend();
  drawDownstreamTrends();
  drawSupplyTrends();
  drawMarketTrends();
}

const ranges = new Map();
const dayMs = 86400000;
function adjacent(a,b,days) {
  if (days) return Date.parse(b)-Date.parse(a) === days*dayMs;
  const month = s => Number(s.slice(0,4))*12+Number(s.slice(5,7));
  return month(b)-month(a) === 1;
}
function sameScope(key,a,b) {
  const field = {hiring:'counts',vscode:'plugins',api_pricing:'prices',agent_mcp_velocity:'packages'}[key];
  if (field) {
    const sample = r => Object.keys(r[field] || {}).sort().join(',');
    return !!sample(a) && sample(a) === sample(b);
  }
  if (key === 'vast_ai') return !!a.snapshot && !!b.snapshot &&
    Object.hasOwn(a,'h100_rented_count') === Object.hasOwn(b,'h100_rented_count');
  return true;
}
function trendPoints(id,labels,values,options) {
  const cadence = id.startsWith('#history-') ? 1 : /^#D[12]-chart$/.test(id) ? 7 : 0;
  const rows = options.rows, points = [];
  if (!labels || labels.length !== values.length) return [];
  const currentMonth = new Date().toISOString().slice(0,7);
  for (let i=0;i<labels.length;i++) {
    const date = labels[i], time = Date.parse(date);
    if (!Number.isFinite(time) || i && time <= Date.parse(labels[i-1])) return [];
    const scope = i && rows && !sameScope(options.key,rows[i-1],rows[i]);
    const partial = date.length === 7 && date >= currentMonth ||
      options.key === 'hiring' && Object.keys(rows[i].counts || {}).length < 4 ||
      options.key === 'agent_mcp_velocity' && Object.keys(rows[i].packages || {}).length < 5;
    const prev = points.at(-1);
    if (prev && !adjacent(prev.date,date,cadence)) {
      // 只补空刻度，缺口处没有读数，也不跨越缺口绘线。
      let cursor = new Date(prev.time);
      for (let n=0;n<3660;n++) {
        if (cadence) cursor.setUTCDate(cursor.getUTCDate()+cadence);
        else cursor.setUTCMonth(cursor.getUTCMonth()+1);
        if (cursor.getTime() >= time) break;
        points.push({date:cursor.toISOString().slice(0,date.length),time:cursor.getTime(),value:null});
      }
    }
    const value = Number.isFinite(values[i]) ? values[i] : null;
    const comparable = !!prev && prev.value != null && value != null && !partial && !prev.partial &&
      !scope && adjacent(prev.date,date,cadence);
    points.push({date,time,value,scope,partial,comparable,index:i});
  }
  return points;
}
function trendWindow(points,range) {
  const last = points.at(-1)?.time;
  const selected = points.filter(p => last-p.time <= range*dayMs);
  const valid = points.filter(p => p.value != null);
  if (valid.length < 2 || valid.at(-1).time-valid[0].time < range*dayMs ||
      selected.filter(p => p.value != null).length < 2) return [];
  return selected;
}
function pointLabel(points,i,options) {
  const p = points[i];
  if (p.value == null) return '缺失';
  const {title,field,format,afterLabel} = options;
  const unit = {total_weekly_downloads:'次',total_pr:'个',total_jobs:'岗',seats:'席',total_installs:'次',
    openai_hits_7d:'次',anthropic_hits_7d:'次',total_models:'款',available_count:'张'}[field] || '';
  const value = title+' '+format(p.value)+unit;
  let change = p.partial ? '部分样本或未完月' : p.scope ? '口径变化' : '无可比前值';
  if (i && p.comparable) {
    const d = +(p.value-points[i-1].value).toFixed(5);
    const amount = /占比|营收同比/.test(title) ? num(Math.abs(d))+' 个百分点' : format(Math.abs(d))+unit;
    change = '较 '+points[i-1].date+' '+(d < 0 ? '−' : d > 0 ? '+' : '')+amount;
  }
  return [value,change,afterLabel?.({dataIndex:p.index})].filter(Boolean).join(' · ');
}
function drawBackup(plot,points,options) {
  const box = plot.querySelector('.backup');
  const values = points.map(p => p.value).filter(Number.isFinite);
  const low = Math.min(...values), span = Math.max(...values)-low || 1;
  const x = i => 2+i*696/Math.max(1,points.length-1);
  const y = p => 152-(p.value-low)*142/span;
  const paths = points.map((p,i) => {
    if (p.value == null) return '';
    const line = i && p.comparable ? `<line x1="${x(i-1)}" y1="${y(points[i-1])}" x2="${x(i)}" y2="${y(p)}" stroke="currentColor" stroke-width="2"/>` : '';
    return line+`<circle cx="${x(i)}" cy="${y(p)}" r="3" fill="currentColor"/>`;
  }).join('');
  const read = i => points[i].date+' · '+pointLabel(points,i,options);
  box.innerHTML = `<svg viewBox="0 0 700 162" preserveAspectRatio="none">${paths}</svg><span></span>`;
  const label = box.querySelector('span');
  label.textContent = read(points.length-1);
  box.onpointermove = e => {
    const rect = box.getBoundingClientRect();
    const i = Math.round((e.clientX-rect.left)/rect.width*(points.length-1));
    if (points[i]) label.textContent = read(i);
  };
  box.onpointerleave = () => label.textContent = read(points.length-1);
}
function drawTrend(id,labels,values,options) {
  const canvas = $(id);
  if (!canvas || !canvas.parentElement.getClientRects().length) return;
  const plot = canvas.parentElement;
  const all = trendPoints(id,labels,values || [],options);
  let range = ranges.get(id);
  if (!range || !trendWindow(all,range).length) range = 0;
  const points = range ? trendWindow(all,range) : all;
  const {title,xTick,yTick} = options;
  const signature = JSON.stringify([title,points,range,document.documentElement.dataset.theme,!!window.Chart,options.rows]);
  if (canvas.signature === signature && (graphs.has(id) || !window.Chart)) return;
  canvas.signature = signature;
  graphs.get(id)?.destroy();
  graphs.delete(id);
  plot.classList.remove('drawn');
  let bar = plot.previousElementSibling;
  if (!bar?.classList.contains('range-bar')) {
    bar = document.createElement('div');
    bar.className = 'range-bar';
    plot.before(bar);
  }
  const notes = [];
  const gaps = points.filter(p => p.value == null);
  if (gaps.length) notes.push('缺失 '+gaps.length+' 期');
  if (points.some(p => p.scope)) notes.push('样本或口径变化');
  if (points.some(p => p.partial)) notes.push('部分样本或未完月');
  if (options.key === 'hiring' && all.length !== indicators.get('M5')?.trend_series.length) notes.push('已排除不同厂商组合');
  bar.innerHTML = `<span title="${html(gaps.map(p => p.date).join('、'))}">${html(notes.join(' · ') || '按最近观测日回看')}</span>`+
    [7,30,90,0].map(n => {
      const disabled = n && !trendWindow(all,n).length;
      return `<button data-days="${n}" aria-pressed="${n === range}" ${disabled ? 'disabled title="历史跨度或有效样本不足"' : ''}>${n ? n+'D' : 'ALL'}</button>`;
    }).join('');
  bar.onclick = e => {
    if (!e.target.dataset.days || e.target.disabled) return;
    ranges.set(id,Number(e.target.dataset.days));
    drawTrend(id,labels,values,options);
    bar.querySelector('[aria-pressed=true]').focus({preventScroll:true});
  };
  if (!points.some(p => p.value != null)) {
    plot.querySelector('.backup').textContent = '缺少可绘制的日期与读数';
    return;
  }
  if (!window.Chart) return drawBackup(plot,points,options);
  plot.classList.add('drawn');
  const css = getComputedStyle(plot);
  const color = key => css.getPropertyValue('--'+key).trim();
  const stroke = color(options.color);
  const ticks = {color:color('muted'),font:{size:10},maxRotation:0};
  const chart = new Chart(canvas,{
    type:'line',
    data:{labels:points.map(p => p.date),datasets:[{
      label:title,data:points.map(p => p.value),borderColor:stroke,borderWidth:2,
      segment:{borderColor:ctx => points[ctx.p1DataIndex].comparable ? stroke : 'transparent'},
      pointBackgroundColor:stroke,pointBorderColor:color('panel'),pointBorderWidth:1,
      pointRadius:3,pointHoverRadius:5,spanGaps:false,fill:false,tension:0
    }]},
    options:{
      responsive:true,maintainAspectRatio:false,animation:false,
      interaction:{mode:'index',intersect:false},
      plugins:{legend:{display:false},tooltip:{callbacks:{
        label:ctx => pointLabel(points,ctx.dataIndex,options).split(' · ')
      }}},
      scales:{
        x:{border:{display:false},grid:{display:false},ticks:{...ticks,callback:i => xTick(points[i].date)}},
        y:{beginAtZero:!!options.beginAtZero,border:{display:false},grid:{color:color('rule')},
          ticks:{...ticks,maxTicksLimit:4,precision:options.precision,callback:yTick}}
      }
    }
  });
  graphs.set(id,chart);
}
