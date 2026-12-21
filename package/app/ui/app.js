/* SPDX-License-Identifier: MIT */
/* fancron Web 管理页
   立刻切换 = 动作按钮，点了立即生效；时段列表 = 直接编辑，改完自动保存并立即生效 */
'use strict';

const BASE = window.FANCRON_BASE || '/';
const API = BASE.replace(/\/+$/, '') + '/api/';
const DAY_MINUTES = 1440;

const MODE_NAMES = { 1: '静音', 2: '均衡', 3: '性能' };
const MODE_VALUES = [1, 2];

let cfg = null;
let state = null;
let lastSaved = null;       // 最近一次成功保存的配置，保存失败时回滚用
let saveChain = Promise.resolve();
let polling = false;
let toastTimer = 0;

/* ------------------------------------------------------------------ 工具 */

function $(id) { return document.getElementById(id); }
function $all(sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); }

function esc(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

async function api(path, options) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const res = await fetch(API + path, Object.assign({
      headers: { 'Content-Type': 'application/json' },
      cache: 'no-store',
      signal: controller.signal,
    }, options || {}));
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch (err) { data = null; }
    if (!res.ok || !data || data.ok === false) {
      throw new Error((data && data.error) || ('请求失败 HTTP ' + res.status));
    }
    return data;
  } finally {
    clearTimeout(timer);
  }
}

function toast(message, isError) {
  const el = $('toast');
  if (!message) { el.classList.remove('show', 'has-action'); el.textContent = ''; return; }
  clearTimeout(toastTimer);
  el.classList.remove('has-action');
  el.textContent = message;
  el.classList.toggle('err', !!isError);
  el.classList.add('show');
  toastTimer = setTimeout(() => el.classList.remove('show'), isError ? 4000 : 2200);
}

/* 带「撤销」按钮的浮层：删除时段不弹确认框，给一次反悔机会。 */
function toastUndo(message, onUndo) {
  const el = $('toast');
  clearTimeout(toastTimer);
  el.textContent = '';
  el.classList.remove('err');
  el.classList.add('show', 'has-action');
  const text = document.createElement('span');
  text.textContent = message;
  const undo = document.createElement('button');
  undo.type = 'button';
  undo.textContent = '撤销';
  undo.addEventListener('click', () => {
    el.classList.remove('show', 'has-action');
    onUndo();
  });
  el.append(text, undo);
  toastTimer = setTimeout(() => el.classList.remove('show', 'has-action'), 6000);
}

/* 顶栏右上角的状态：保存中 / 已生效 / 未生效，只做反馈不能点 */
function setSyncState(text, isError) {
  const el = $('sync-state');
  if (!el) return;
  el.textContent = text;
  el.classList.toggle('is-error', !!isError);
}

function setError(message) {
  const row = $('err-row');
  if (!message) {
    row.hidden = true;
    $('err-text').textContent = '';
    return;
  }
  $('err-text').textContent = message;
  row.hidden = false;
}

/* 错误条上有没有内容。切换失败时后端会把原因写进状态，
   页面上的错误条就是给这类失败用的 —— 不要再叠一个浮层。 */
function hasErrorBanner() {
  const row = $('err-row');
  return !!(row && !row.hidden);
}

/* 浮层只放得下一句话，长的错误一律交给错误条。 */
function brief(message) {
  const text = String(message || '').split('\n')[0].trim();
  return text.length > 32 ? text.slice(0, 32) + '…' : text;
}

/* -------------------------------------------------- 配置提交（即改即生效） */

function clone(value) { return JSON.parse(JSON.stringify(value)); }

/* 所有改动都走这里：排队串行提交，最后一次改动不会被前一次覆盖。
   成功只更新状态；失败回滚到最近一次生效的配置，避免「界面改了其实没生效」。 */
function commitConfig() {
  saveChain = saveChain.then(sendConfig, sendConfig);
  return saveChain;
}

async function sendConfig() {
  const sent = clone(cfg);
  setSyncState('保存中…');
  try {
    const result = await api('config', { method: 'POST', body: JSON.stringify(sent) });
    lastSaved = clone(result.config);
    // 保存期间用户又改了：保留界面上的新改动，等下一次提交把它带上
    if (JSON.stringify(cfg) === JSON.stringify(sent)) {
      cfg.version = result.config.version;
    }
    setSyncState('已生效');
    refresh();
  } catch (err) {
    if (JSON.stringify(cfg) === JSON.stringify(sent)) {
      cfg = clone(lastSaved);
      renderRules();
    }
    setSyncState('未生效', true);
    toast('保存失败：' + err.message, true);
  }
}

/* ------------------------------------------------------ 规则匹配（前端） */

function minutesOfDay(text) {
  const match = /^\s*(\d{1,2})\s*:\s*(\d{2})\s*$/.exec(text || '');
  if (!match) return null;
  const hour = Number(match[1]);
  const minute = Number(match[2]);
  if (hour > 23 || minute > 59) return null;
  return hour * 60 + minute;
}

function ruleMatches(rule, now) {
  const start = minutesOfDay(rule.start);
  const end = minutesOfDay(rule.end);
  if (start === null || end === null) return false;
  const current = now.getHours() * 60 + now.getMinutes();
  if (start === end) return true;
  if (start < end) return current >= start && current < end;
  return current >= start || current < end;
}

function currentRuleId() {
  if (!cfg || !cfg.rules) return -1;
  const now = new Date();
  for (let i = 0; i < cfg.rules.length; i++) {
    const rule = cfg.rules[i];
    if (rule.invalid) continue;
    if (ruleMatches(rule, now)) return i;
  }
  return -1;
}

/* -------------------------------------------------- 规则重叠与启用状态 */

/* 把规则展开成当天分钟区间，左闭右开。跨零点拆两段，起止相同按全天算。
   与后端 fancfg.rule_intervals 保持同一套算法，两边判断才一致。 */
function ruleIntervals(rule) {
  const start = minutesOfDay(rule.start);
  const end = minutesOfDay(rule.end);
  if (start === null || end === null) return [];
  if (start === end) return [[0, 1440]];
  if (start < end) return [[start, end]];
  return [[start, 1440], [0, end]];
}

function minutesText(value) {
  return String(Math.floor(value / 60)).padStart(2, '0') + ':' +
         String(value % 60).padStart(2, '0');
}

function validRuleIntervals(rules) {
  const out = [];
  (rules || []).forEach((rule, index) => {
    if (rule.invalid) return;
    const intervals = ruleIntervals(rule);
    if (intervals.length) out.push([index, intervals]);
  });
  return out;
}

/* 找出重叠的规则对，索引是 0 基的 rules 下标。
   重叠时段里 match_schedule 只认第一条，后面那条会被静默盖掉。 */
function findConflicts(rules) {
  const valid = validRuleIntervals(rules);
  const found = [];
  valid.forEach(([firstIndex, firstIntervals], position) => {
    valid.slice(position + 1).forEach(([secondIndex, secondIntervals]) => {
      firstIntervals.forEach(([aStart, aEnd]) => {
        secondIntervals.forEach(([bStart, bEnd]) => {
          const low = Math.max(aStart, bStart);
          const high = Math.min(aEnd, bEnd);
          if (low < high) {
            found.push({ first: firstIndex, second: secondIndex,
                         start: minutesText(low), end: minutesText(high) });
          }
        });
      });
    });
  });
  found.sort((a, b) => a.first - b.first || a.second - b.second ||
                       a.start.localeCompare(b.start));
  return found;
}

/* 时段区间文字：22:00–08:00 / 22:00–次日 08:00 / 全天。只用于提示文案。 */
function timeRangeText(rule) {
  const start = minutesOfDay(rule && rule.start);
  const end = minutesOfDay(rule && rule.end);
  if (start === null || end === null) return '';
  if (start === end) return '全天';
  const tail = end < start ? '次日 ' + minutesText(end) : minutesText(end);
  return minutesText(start) + '–' + tail;
}

/* 找出当天最大的一段空档 [开始, 结束)（分钟，结束可能是 1440）。
   都没有规则时返回 [0, 1440]；已被完全排满返回 null。
   新增时段默认填最大空档，用户不用先想一个不冲突的时间。 */
function largestFreeGap(rules) {
  const occupied = [];
  (rules || []).forEach(rule => {
    if (rule && rule.invalid) return;
    ruleIntervals(rule).forEach(([low, high]) => {
      if (high > low) occupied.push([low, high]);
    });
  });
  occupied.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  let cursor = 0;
  let best = null;
  occupied.forEach(([low, high]) => {
    if (low > cursor && (!best || low - cursor > best[1] - best[0])) best = [cursor, low];
    if (high > cursor) cursor = high;
  });
  if (cursor < DAY_MINUTES && (!best || DAY_MINUTES - cursor > best[1] - best[0])) {
    best = [cursor, DAY_MINUTES];
  }
  return best;
}

/* 老版本允许重叠配置；自动修复 = 按原顺序保留靠前时段，把后面时段里
   重叠的部分裁掉。中间被挖空的规则会拆成前后两段，不静默删数据。 */
function repairConflictingRules(rules) {
  const out = [];
  let occupied = [];
  (rules || []).forEach(rule => {
    if (!rule || rule.invalid) { out.push(rule); return; }
    const intervals = ruleIntervals(rule);
    if (!intervals.length) { out.push(rule); return; }
    let remaining = intervals.slice();
    let overlapped = false;
    occupied.forEach(([cutStart, cutEnd]) => {
      const pieces = [];
      remaining.forEach(([low, high]) => {
        if (cutEnd <= low || cutStart >= high) { pieces.push([low, high]); return; }
        overlapped = true;
        if (low < cutStart) pieces.push([low, cutStart]);
        if (cutEnd < high) pieces.push([cutEnd, high]);
      });
      remaining = pieces;
    });
    if (!overlapped) {
      // 没被裁到的规则原样保留（跨零点规则不会被无谓拆成两段）
      out.push({ start: rule.start, end: rule.end, mode: Number(rule.mode) });
    } else {
      remaining.forEach(([low, high]) => {
        if (high <= low) return;
        out.push({
          start: minutesText(low),
          end: high === 1440 ? '00:00' : minutesText(high),
          mode: Number(rule.mode),
        });
      });
    }
    occupied = occupied.concat(intervals);
  });
  return out;
}

/* ------------------------------------------------------------------ 温度曲线 */

/* 温度历史由后端记在 $TRIM_PKGVAR/temperature.jsonl（滚动保留 24 小时）。
   没有记录的时间段是「缺口」不是 0：曲线在缺口处断开，不跨缺口连线。
   曲线区永远不整块隐藏，没曲线时按三种情况给占位文案：
     传感器不可用 / 数据积累中 / 接口失败。 */

const CHART_GAP_MS = 90 * 1000;   // 采样间隔 20 秒；超过 90 秒没有记录就算缺口

const chartState = {
  samples: [],
  status: 'loading',   // loading | ok | error
  sensor: true,
};

async function refreshHistory() {
  try {
    const data = await api('history');
    chartState.samples = (data && Array.isArray(data.samples)) ? data.samples : [];
    chartState.sensor = !(data && data.sensor === false);
    chartState.status = 'ok';
  } catch (err) {
    chartState.status = 'error';
  }
  renderChart();
}

function chartPoints() {
  return chartState.samples
    .map(item => ({ t: Date.parse(item && item.t), v: item && item.cpu }))
    .filter(p => !isNaN(p.t) && typeof p.v === 'number' && isFinite(p.v))
    .sort((a, b) => a.t - b.t);
}

/* 按时间缺口切成若干段：缺口两侧各画各的，不连线。 */
function chartSegments(points) {
  const segments = [];
  let current = [];
  points.forEach(point => {
    if (current.length && point.t - current[current.length - 1].t > CHART_GAP_MS) {
      segments.push(current);
      current = [];
    }
    current.push(point);
  });
  if (current.length) segments.push(current);
  return segments;
}

function setChartPlaceholder(message) {
  const placeholder = $('chart-empty');
  const svg = $('chart-svg');
  const meta = $('chart-meta');
  if (placeholder) { placeholder.textContent = message; placeholder.hidden = false; }
  // SVG 元素没有 HTMLElement 的 hidden 属性，得直接改 hidden 特性
  if (svg) svg.setAttribute('hidden', '');
  if (meta) meta.textContent = '';
}

function chartPlaceholderText(pointCount) {
  if (chartState.status === 'error') return '温度记录暂时取不到，稍后自动重试';
  if (!chartState.sensor) return '未检测到 CPU 温度传感器，无法记录温度曲线';
  if (chartState.status === 'loading') return '正在读取温度记录…';
  if (pointCount === 1) return '正在积累数据（已记录 1 条），稍后显示温度曲线';
  return '正在积累数据，稍后显示温度曲线';
}

function renderChart() {
  const box = $('chart');
  const svg = $('chart-svg');
  if (!box || !svg) return;

  const points = chartPoints();
  if (points.length < 2) {
    setChartPlaceholder(chartPlaceholderText(points.length));
    return;
  }
  const placeholder = $('chart-empty');
  if (placeholder) placeholder.hidden = true;
  svg.removeAttribute('hidden');

  const w = Math.max(40, Math.round(svg.clientWidth || 300));
  const h = Math.max(30, Math.round(svg.clientHeight || 66));
  svg.setAttribute('viewBox', '0 0 ' + w + ' ' + h);

  const pad = 4;
  const t0 = points[0].t;
  const span = Math.max(1, points[points.length - 1].t - t0);
  let min = Infinity;
  let max = -Infinity;
  points.forEach(p => {
    if (p.v < min) min = p.v;
    if (p.v > max) max = p.v;
  });
  const lo = min - 1.5;
  const rng = Math.max(1, max - min + 3);
  const project = p => [
    pad + ((p.t - t0) / span) * (w - pad * 2),
    h - pad - ((p.v - lo) / rng) * (h - pad * 2),
  ];
  const baseline = (h - pad).toFixed(1);

  /* 每段单独一笔；孤立的一个点画一小截横线当点用（不往前连，也不往后连）。 */
  let line = '';
  let area = '';
  chartSegments(points).forEach(seg => {
    const xy = seg.map(project);
    if (xy.length === 1) {
      const p = xy[0];
      const left = Math.max(pad, p[0] - 1.2).toFixed(1);
      const right = Math.min(w - pad, p[0] + 1.2).toFixed(1);
      line += 'M' + left + ' ' + p[1].toFixed(1) + ' L' + right + ' ' + p[1].toFixed(1) + ' ';
      return;
    }
    const d = xy
      .map((p, i) => (i ? 'L' : 'M') + p[0].toFixed(1) + ' ' + p[1].toFixed(1))
      .join(' ');
    line += d + ' ';
    area += d +
      ' L' + xy[xy.length - 1][0].toFixed(1) + ' ' + baseline +
      ' L' + xy[0][0].toFixed(1) + ' ' + baseline + ' Z ';
  });
  $('chart-line').setAttribute('d', line.trim());
  $('chart-area').setAttribute('d', area.trim());
  const last = project(points[points.length - 1]);
  $('chart-dot').setAttribute('cx', last[0].toFixed(1));
  $('chart-dot').setAttribute('cy', last[1].toFixed(1));

  const mins = Math.max(1, Math.round(span / 60000));
  const spanText = mins < 90 ? ('最近 ' + mins + ' 分钟') : ('最近 ' + (mins / 60).toFixed(1) + ' 小时');
  $('chart-meta').textContent = chartState.status === 'error'
    ? (spanText + ' · 暂时取不到新记录')
    : (spanText + ' · 最高 ' + max.toFixed(1) + '° · 最低 ' + min.toFixed(1) + '°');
}

/* ------------------------------------------------------------------ 温度数字 */
/* 精度一律一位小数，普通文本直接展示，不做按位滚动或过渡动画。

   为什么保留平滑与死区：
     · 传感器原始值可能是 44.625 这种三位 —— 那不是变化，是噪声，显示出来
       会让人以为机器出了毛病；
     · 小幅变化先按 0.7 收敛（TEMP_EMA），差到 0.5 以上算真实变化直接跟
       （TEMP_STEP），再按 0.05 死区（TEMP_DEAD）决定要不要改显示值 ——
       免得在临界值上来回抖，把最后一位翻个不停；
     · 一位小数 + 等宽数字 = 宽度固定，0.1°C 的刻度刚好和曲线的波动对得上。
*/

const TEMP_PRECISION = 1;
const TEMP_EMA = 0.7;         // 小幅变化的平滑系数（把噪声吃掉）
const TEMP_STEP = 0.5;        // 差这么多算真实变化，直接跟，别拖着
const TEMP_DEAD = 0.05;       // 死区：差不到这个值就不动显示

const tempState = {
  smooth: null,   // 平滑后的读数
  target: null,   // 当前显示的值（一位小数）
};

/* 下一个要显示的值：死区 + 就近取整，避免在临界值上来回翻 */
function nextTempTarget(smooth, current) {
  const dev = smooth - current;
  if (Math.abs(dev) < TEMP_DEAD) return current;
  const cand = Math.round(smooth * 10) / 10;
  if (cand === current) return current + (dev > 0 ? 0.1 : -0.1);
  return cand;
}

function renderTempValue(value) {
  const host = $('cpu-temp-num');
  if (host) host.textContent = value.toFixed(TEMP_PRECISION);
}

function resetTemp() {
  tempState.smooth = null;
  tempState.target = null;
  const host = $('cpu-temp-num');
  if (host) host.textContent = '—';
  const wrap = $('cpu-temp');
  if (wrap) wrap.classList.add('is-empty');
}

function setTemp(raw) {
  if (raw == null || !isFinite(raw)) {
    resetTemp();
    return;
  }
  const wrap = $('cpu-temp');
  if (wrap) wrap.classList.remove('is-empty');

  if (tempState.smooth == null) {
    tempState.smooth = raw;
    tempState.target = Math.round(raw * 10) / 10;
    renderTempValue(tempState.target);      // 第一次直接落位，别从 0 爬上来
    return;
  }

  const dev = raw - tempState.smooth;
  if (Math.abs(dev) >= TEMP_STEP) {
    tempState.smooth = raw;                 // 明显变化：直接跟，别拖着
  } else {
    tempState.smooth += dev * TEMP_EMA;     // 小幅变化：把噪声平滑掉
  }
  const target = nextTempTarget(tempState.smooth, tempState.target);
  if (target === tempState.target) return;
  tempState.target = target;
  renderTempValue(target);
}

/* ------------------------------------------------------------------ 渲染 */

/* 风扇转速是 best-effort：后端读到 hwmon 的 fan*_input 才给数字，读不到是 null。
   读不到就把这一格藏起来，不占位、不显示假数据。 */
function renderFanSpeed(raw) {
  const stat = $('fan-stat');
  if (!stat) return;
  const rpm = (typeof raw === 'number' && isFinite(raw)) ? Math.round(raw) : null;
  stat.hidden = rpm === null;
  if (rpm === null) return;
  const host = $('fan-rpm-num');
  if (host) host.textContent = String(rpm);
}

function renderState(payload) {
  state = payload.state || {};
  const mode = state.mode;
  const manual = !!state.override_until;

  // 驱动环境光晕与转子转速：1 静音 / 2 均衡 / 0 未知
  document.body.dataset.mode = mode ? String(mode) : '0';

  $('cur-mode').textContent = mode ? (MODE_NAMES[mode] || String(mode)) : '未知';

  const pill = $('mode-pill');
  pill.classList.toggle('is-manual', manual);
  $('mode-pill-text').textContent = manual
    ? ('手动 · 到 ' + state.override_until)
    : '按计划';

  $('cur-reason').textContent = manual
    ? '到点自动回到计划'
    : (state.rule_label || state.reason || '—');

  $('next-switch').textContent = state.next_switch_at || '—';
  $('next-to').textContent = state.next_switch_at && state.next_switch_to
    ? (' → ' + state.next_switch_to)
    : '';
  setTemp(typeof state.cpu === 'number' ? state.cpu : null);
  renderFanSpeed(state.fan_rpm);

  const overrideRow = $('override-row');
  overrideRow.hidden = !manual;
  if (manual) $('override-until').textContent = state.override_until;

  setError(state.last_error || '');

  $all('#manual-modes button').forEach(button => {
    const current = Number(button.dataset.mode) === mode;
    button.classList.toggle('is-current', current);
    button.setAttribute('aria-pressed', current ? 'true' : 'false');
  });

  updateRuleStates();
}

function buildSeg(rule) {
  const seg = document.createElement('div');
  seg.className = 'seg';

  const thumb = document.createElement('span');
  thumb.className = 'seg-thumb';
  seg.appendChild(thumb);

  const paint = () => {
    const index = Math.max(0, MODE_VALUES.indexOf(Number(rule.mode)));
    seg.style.setProperty('--i', String(index));
    Array.prototype.slice.call(seg.querySelectorAll('button')).forEach((button, i) => {
      button.classList.toggle('is-on', i === index);
      button.setAttribute('aria-pressed', i === index ? 'true' : 'false');
    });
  };

  MODE_VALUES.forEach(value => {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = MODE_NAMES[value];
    button.addEventListener('click', () => {
      if (Number(rule.mode) === value) return;
      rule.mode = value;
      paint();
      commitConfig();
    });
    seg.appendChild(button);
  });

  paint();
  return seg;
}

/* 时间胶囊的显示：起止相同是「全天」只留一个按钮；跨零点结束时间标「次日」。 */
function paintTimeChips(row, rule) {
  const startChip = row.querySelector('.time-chip[data-field="start"]');
  const endChip = row.querySelector('.time-chip[data-field="end"]');
  const arrow = row.querySelector('.arrow');
  if (!startChip || !endChip) return;
  const start = minutesOfDay(rule.start);
  const end = minutesOfDay(rule.end);
  if (start !== null && end !== null && start === end) {
    startChip.textContent = '全天';
    startChip.setAttribute('aria-label', '时段：全天，点击调整');
    if (arrow) arrow.hidden = true;
    endChip.hidden = true;
    return;
  }
  if (arrow) arrow.hidden = false;
  endChip.hidden = false;
  startChip.textContent = rule.start || '--:--';
  startChip.setAttribute('aria-label', '开始时间 ' + (rule.start || ''));
  let endText = rule.end || '--:--';
  let endAria = endText;
  if (start !== null && end !== null && end < start) {
    endText = '次日 ' + endText;
    endAria = '次日 ' + endAria;
  }
  endChip.textContent = endText;
  endChip.setAttribute('aria-label', '结束时间 ' + endAria);
}

function buildTimeChip(row, rule, index, field) {
  const chip = document.createElement('button');
  chip.type = 'button';
  chip.className = 'time-chip';
  chip.dataset.field = field;
  chip.addEventListener('click', () => {
    if (!window.FancronDial) return;
    const others = (cfg.rules || []).filter((_, i) => i !== index);
    window.FancronDial.open({
      title: '调整时段',
      mode: Number(rule.mode),
      start: rule.start,
      end: rule.end,
      field: field,
      others: others,
      confirmLabel: '完成',
      onDone: value => {
        rule.start = value.start;
        rule.end = value.end;
        rule.mode = Number(value.mode);
        delete rule.invalid;
        renderRules();
        commitConfig();
      },
    });
  });
  return chip;
}

function ruleSortKey(rule) {
  const start = minutesOfDay(rule && rule.start);
  const end = minutesOfDay(rule && rule.end);
  return [start === null ? DAY_MINUTES : start, end === null ? DAY_MINUTES : end];
}

function renderRules() {
  const host = $('rules');
  host.textContent = '';
  if (!cfg) return;
  cfg.rules = cfg.rules || [];

  if (cfg.rules.length === 0) {
    const empty = document.createElement('p');
    empty.className = 'empty-hint';
    empty.textContent = '还没有时段。点下面「添加时段」，比如 22:00 → 08:00 静音。';
    host.appendChild(empty);
    updateRuleStates();
    return;
  }

  // 时段互不重叠，顺序不再有业务含义：按开始时间顺排更好扫读。
  const order = cfg.rules.map((rule, index) => ({ rule: rule, index: index }))
    .sort((a, b) => {
      const ka = ruleSortKey(a.rule);
      const kb = ruleSortKey(b.rule);
      return ka[0] - kb[0] || ka[1] - kb[1] || a.index - b.index;
    });

  order.forEach(({ rule, index }) => {
    const row = document.createElement('div');
    row.className = 'rule';
    row.setAttribute('role', 'listitem');
    row.dataset.index = String(index);

    const times = document.createElement('div');
    times.className = 'rule-times';
    const start = buildTimeChip(row, rule, index, 'start');
    const arrow = document.createElement('span');
    arrow.className = 'arrow';
    arrow.textContent = '→';
    arrow.setAttribute('aria-hidden', 'true');
    const end = buildTimeChip(row, rule, index, 'end');
    times.append(start, arrow, end);
    paintTimeChips(times, rule);

    const badge = document.createElement('span');
    badge.className = 'rule-badge';

    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'rule-del';
    remove.setAttribute('aria-label', '删除这个时段');
    remove.title = '删除这个时段';
    remove.innerHTML = '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">' +
      '<path d="M4 7h16M9 7V5h6v2M6.5 7l.8 12a1.5 1.5 0 001.5 1.4h6.4a1.5 1.5 0 001.5-1.4l.8-12"/>' +
      '</svg>';
    remove.addEventListener('click', () => {
      const removed = cfg.rules.splice(index, 1)[0];
      renderRules();
      commitConfig();
      toastUndo('已删除时段 ' + (timeRangeText(removed) || '') +
                (MODE_NAMES[Number(removed.mode)] ? ' ' + MODE_NAMES[Number(removed.mode)] : ''),
                () => {
        cfg.rules.splice(Math.min(index, cfg.rules.length), 0, removed);
        renderRules();
        commitConfig();
      });
    });

    const foot = document.createElement('div');
    foot.className = 'rule-foot';
    foot.append(buildSeg(rule), badge);

    row.append(times, remove, foot);
    host.appendChild(row);
  });

  updateRuleStates();
}

/* 历史遗留（0.2.0 及更早）允许保存重叠配置。新交互不再产生重叠，
   加载到旧数据时给一次修复入口：按靠前时段优先，裁掉后面时段的重叠部分。 */
function renderLegacyWarning(rules) {
  const box = $('legacy-warning');
  if (!box) return;
  const conflicts = findConflicts(rules);
  if (!conflicts.length) {
    box.hidden = true;
    return;
  }
  const text = $('legacy-text');
  if (text) {
    text.textContent = '有 ' + conflicts.length +
      ' 处旧版本遗留的时段重叠，重叠部分按靠前时段生效。可自动裁剪重叠部分，或手动调整。';
  }
  box.hidden = false;
}

/* 只改状态，不重建 DOM —— 轮询和编辑都不打断焦点、不产生布局跳动 */
function updateRuleStates() {
  const rules = cfg && cfg.rules ? cfg.rules : [];
  const active = currentRuleId();

  $all('#rules .rule').forEach(row => {
    const index = Number(row.dataset.index);
    const rule = rules[index];
    const isActive = index === active;
    const invalid = rule && rule.invalid;

    row.classList.toggle('is-active', isActive);
    row.classList.toggle('is-invalid', !!invalid);

    const badge = row.querySelector('.rule-badge');
    if (!badge) return;
    badge.textContent = invalid ? invalid : (isActive ? '现在生效' : '');
  });
  renderLegacyWarning(rules);
}

function renderLog(entries) {
  const host = $('log');
  if (!entries || !entries.length) {
    host.innerHTML = '<p class="hint">还没有切换记录。</p>';
    return;
  }
  host.innerHTML = entries.slice().reverse().map(line => {
    const parts = String(line).split(/\s{2,}/);
    if (parts.length >= 3) {
      const stamp = parts[0].split(' ');
      const time = (stamp[1] || parts[0]).slice(0, 5);
      const date = stamp.length > 1 ? stamp[0] : '';
      const meta = parts.slice(2).join(' · ');
      return '<div class="log-item"><span class="log-time">' + esc(time) + '</span>' +
        '<span class="log-body">' + esc(parts[1]) +
        '<span class="log-meta">' + esc(date + (meta ? ' · ' + meta : '')) + '</span>' +
        '</span></div>';
    }
    return '<div class="log-item"><span class="log-time"></span>' +
      '<span class="log-body">' + esc(line) + '</span></div>';
  }).join('');
}

/* ------------------------------------------------------------------ 动作 */

async function refresh() {
  if (polling) return;
  polling = true;
  try {
    const payload = await api('status');
    $('health').className = 'dot ok';
    if (cfg === null) {
      cfg = clone(payload.config);
      lastSaved = clone(payload.config);
      renderRules();
      setSyncState('已生效');
    }
    try {
      renderState(payload);
    } catch (err) {
      console.error('渲染失败', err);
    }
  } catch (err) {
    $('health').className = 'dot bad';
    setError('后端连接失败：' + err.message);
  } finally {
    polling = false;
  }
}

async function refreshLog() {
  try {
    const data = await api('log');
    renderLog(data.entries);
  } catch (err) { /* 记录拿不到不影响主流程 */ }
}

/* 切换档位：不弹浮层。
   成功时页面自己会变 —— 主卡的大字、按钮高亮、「手动 · 到 HH:MM」标记；
   失败时后端把原因写进状态，主卡下方的错误条会显示。
   再叠一个浮层只会挡住页面：错误信息一长，浮层能把半屏盖住。 */
async function setMode(mode) {
  try {
    await api('mode', { method: 'POST', body: JSON.stringify({ mode: mode }) });
    await refresh();
    await refreshLog();
  } catch (err) {
    await refresh();
    // 错误条没内容时（比如请求本身被拒）才补一句短的
    if (!hasErrorBanner()) toast(brief(err.message), true);
  }
}

async function setAuto() {
  try {
    await api('mode', { method: 'POST', body: JSON.stringify({ mode: 'auto' }) });
    await refresh();
  } catch (err) {
    await refresh();
    if (!hasErrorBanner()) toast(brief(err.message), true);
  }
}

/* 立刻切换 / 回到计划：点了立即生效；配置变更后自动解除手动设定。 */

/* ------------------------------------------------------------------ 启动 */

/* 新增时段：默认填当天最大空档，没有空档就说明原因而不是塞一条冲突规则。 */
function addRule() {
  if (!cfg || !window.FancronDial) return;
  cfg.rules = cfg.rules || [];
  let start = '22:00';
  let end = '08:00';
  if (cfg.rules.length) {
    const gap = largestFreeGap(cfg.rules);
    if (!gap) {
      toast('全天已排满，先调整或删除现有时段', true);
      return;
    }
    start = minutesText(gap[0]);
    end = gap[1] === DAY_MINUTES ? '00:00' : minutesText(gap[1]);
  }
  window.FancronDial.open({
    title: '新增时段',
    mode: 1,
    start: start,
    end: end,
    others: cfg.rules.slice(),
    confirmLabel: '添加',
    onDone: value => {
      cfg.rules.push({ start: value.start, end: value.end, mode: Number(value.mode) });
      renderRules();
      commitConfig();
    },
  });
}

document.addEventListener('DOMContentLoaded', () => {
  $('btn-auto').addEventListener('click', setAuto);
  $('btn-add-rule').addEventListener('click', addRule);
  const repair = $('btn-repair');
  if (repair) {
    repair.addEventListener('click', () => {
      if (!cfg) return;
      cfg.rules = repairConflictingRules(cfg.rules);
      renderRules();
      commitConfig();
    });
  }
  $all('#manual-modes button').forEach(button => {
    button.addEventListener('click', () => setMode(Number(button.dataset.mode)));
  });

  refresh();
  refreshLog();
  refreshHistory();
  setInterval(refresh, 5000);
  setInterval(refreshLog, 30000);
  setInterval(refreshHistory, 15000);

  let resizeTimer = 0;
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(renderChart, 160);
  });
});
