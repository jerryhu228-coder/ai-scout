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
      title:sdk ? '周下载量' : '周新增 CVE', color:sdk ? 'accent' : 'blue',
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
      title, format, color:'blue', xTick:s => s.slice(5).replace('-', '/'), yTick:format,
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

function drawTrend(id, labels, values, options) {
  graphs.get(id)?.destroy();
  graphs.delete(id);
  const canvas = $(id);
  if (!canvas || !canvas.parentElement.getClientRects().length || !values?.length) return;
  const {title, format, xTick, yTick} = options;
  const plot = canvas.parentElement;
  if (!window.Chart) {
    const low = Math.min(...values), span = Math.max(1, Math.max(...values) - low);
    const points = values.map((v,i) => `${i * 100 / Math.max(1,values.length-1)},${44 - (v-low)*40 / span}`);
    plot.querySelector('.backup').innerHTML = `<svg viewBox="0 0 100 48" preserveAspectRatio="none">
      <polyline points="${points.join(' ')}" fill="none" stroke="currentColor" stroke-width="2"
        vector-effect="non-scaling-stroke"/></svg>
      <span>${html(labels[0])} · ${format(values[0])}</span><span>${html(labels.at(-1))} · ${format(values.at(-1))}</span>`;
    return;
  }
  plot.classList.add('drawn');
  const css = getComputedStyle(plot);
  const color = key => css.getPropertyValue('--' + key).trim();
  const stroke = color(options.color);
  const ticks = {color:color('muted'), font:{size:10}, maxRotation:0};
  const chart = new Chart(canvas, {
    type:'line',
    data:{labels, datasets:[{
      label:title, data:values.slice(), borderColor:stroke, borderWidth:2,
      pointBackgroundColor:stroke, pointBorderColor:color('panel'), pointBorderWidth:1,
      pointRadius:values.map((_,i) => i === values.length-1 ? 4 : 2.5),
      fill:'start', backgroundColor:stroke + '18', tension:0
    }]},
    options:{
      responsive:true, maintainAspectRatio:false, animation:false,
      interaction:{mode:'index',intersect:false},
      plugins:{legend:{display:false}, tooltip:{callbacks:{
        label:ctx => `${title} ${format(ctx.parsed.y)}`,
        afterLabel:options.afterLabel || (() => '')
      }}},
      scales:{
        x:{border:{display:false}, grid:{display:false}, ticks:{...ticks, callback:i => xTick(labels[i])}},
        y:{beginAtZero:!!options.beginAtZero,border:{display:false}, grid:{color:color('rule')},
          ticks:{...ticks, maxTicksLimit:4, precision:options.precision, callback:yTick}}
      }
    }
  });
  graphs.set(id, chart);
}

function drawCharts() {
  if (!$('#metric-drawer').open) return;
  drawTsmcTrend();
  drawDownstreamTrends();
  drawSupplyTrends();
  drawMarketTrends();
}
