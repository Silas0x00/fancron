/* SPDX-License-Identifier: MIT */
/* 温度数字模块的自测（由 tools/selftest.py 调用）。
   零依赖：自己造一个极简 DOM，把 app.js 里的温度逻辑跑起来。
       node tools/selftest_temp.js
*/
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.resolve(__dirname, '..');
const APP = path.join(ROOT, 'package', 'app', 'ui', 'app.js');

const FAILURES = [];

function check(cond, message) {
  if (cond) {
    console.log('  ok   ' + message);
  } else {
    console.log('  FAIL ' + message);
    FAILURES.push(message);
  }
}

/* ------------------------------------------------------------ 极简 DOM --- */

function makeEl(tag) {
  const el = {
    tagName: tag,
    className: '',
    children: [],
    offsetWidth: 1,
    hidden: false,
    clientWidth: 300,
    clientHeight: 66,
    attrs: {},
    setAttribute(k, v) {
      this.attrs[k] = String(v);
      if (k === 'hidden') this.hidden = true;
    },
    removeAttribute(k) {
      delete this.attrs[k];
      if (k === 'hidden') this.hidden = false;
    },
    getAttribute(k) { return this.attrs[k] === undefined ? null : this.attrs[k]; },
    style: {
      _vars: {},
      setProperty(k, v) { this._vars[k] = v; },
      getPropertyValue(k) { return this._vars[k] || ''; },
    },
    classList: {
      _set: [],
      add(c) { if (this._set.indexOf(c) < 0) this._set.push(c); },
      remove(c) { const i = this._set.indexOf(c); if (i >= 0) this._set.splice(i, 1); },
      contains(c) { return this._set.indexOf(c) >= 0; },
    },
    appendChild(child) { this.children.push(child); child.parentNode = el; return child; },
  };
  let text = '';
  Object.defineProperty(el, 'textContent', {
    get() { return text; },
    set(v) { text = String(v); el.children.length = 0; },
  });
  return el;
}

const nodes = {
  'cpu-temp': makeEl('span'),
  'cpu-temp-num': makeEl('span'),
  'chart': makeEl('div'),
  'chart-empty': makeEl('div'),
  'chart-svg': makeEl('svg'),
  'chart-meta': makeEl('span'),
  'chart-line': makeEl('path'),
  'chart-area': makeEl('path'),
  'chart-dot': makeEl('circle'),
  'fan-stat': makeEl('div'),
  'fan-rpm-num': makeEl('span'),
};

let reduceMotion = false;
let nowMs = 1000;
let rafQueue = [];

const document = {
  getElementById(id) { return nodes[id] || null; },
  createElement(tag) { return makeEl(tag); },
  querySelectorAll() { return []; },
  addEventListener() {},
};

function requestAnimationFrame(cb) {
  rafQueue.push(cb);
  return rafQueue.length;
}
function cancelAnimationFrame(id) {
  if (rafQueue[id - 1]) rafQueue[id - 1] = null;
}
function pump(frames, dtMs) {
  for (let i = 0; i < frames; i++) {
    nowMs += dtMs;
    const queue = rafQueue;
    rafQueue = [];
    for (const cb of queue) if (cb) cb(nowMs);
  }
}

const sandbox = {
  window: {
    matchMedia() { return { matches: reduceMotion }; },
    addEventListener() {},
  },
  document,
  performance: { now() { return nowMs; } },
  requestAnimationFrame,
  cancelAnimationFrame,
  setTimeout,
  clearTimeout,
  console,
};
vm.createContext(sandbox);
vm.runInContext(
  fs.readFileSync(APP, 'utf8') +
  '\n;globalThis.__t = { tempState, setTemp, nextTempTarget, TEMP_DEAD, ruleIntervals, findConflicts, largestFreeGap, repairConflictingRules, timeRangeText, chartState, chartPoints, chartSegments, renderChart, renderFanSpeed };',
  sandbox
);
const T = sandbox.__t;

function digits() {
  return T.tempState.cells.map((c) => c.shown).join('');
}
function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/* ---------------------------------------------------------------- 用例 --- */

async function main() {
  console.log('时段冲突检测与空档/修复');
  check(JSON.stringify(T.ruleIntervals({ start: '22:00', end: '08:00' })) ===
        JSON.stringify([[1320, 1440], [0, 480]]), '跨零点规则拆成两段');
  check(JSON.stringify(T.ruleIntervals({ start: '00:00', end: '00:00' })) ===
        JSON.stringify([[0, 1440]]), '起止相同按全天算');

  const night = [{ start: '22:00', end: '08:00', mode: 1 },
                 { start: '07:00', end: '09:00', mode: 2 }];
  const found = T.findConflicts(night);
  check(found.length === 1 && found[0].first === 0 && found[0].second === 1 &&
        found[0].start === '07:00' && found[0].end === '08:00',
        '跨零点重叠区间写清楚：07:00-08:00');
  check(T.findConflicts([{ start: '22:00', end: '08:00', mode: 1 },
                         { start: '08:00', end: '22:00', mode: 2 }]).length === 0,
        '首尾相接不算重叠');
  check(T.findConflicts([{ start: '25:00', end: '08:00', mode: 1, invalid: '时间不对' },
                         { start: '07:00', end: '09:00', mode: 2 }]).length === 0,
        '非法规则不参与冲突判断');

  check(JSON.stringify(T.largestFreeGap([{ start: '22:00', end: '08:00', mode: 1 }])) ===
        JSON.stringify([480, 1320]), '默认规则下最大空档是 08:00–22:00');
  check(T.largestFreeGap([{ start: '00:00', end: '00:00', mode: 2 }]) === null,
        '全天被占满时没有空档');
  check(JSON.stringify(T.largestFreeGap([
    { start: '22:00', end: '08:00', mode: 1 },
    { start: '12:00', end: '13:00', mode: 2 },
  ])) === JSON.stringify([780, 1320]), '多段空档取最长的一段（13:00–22:00）');
  check(JSON.stringify(T.largestFreeGap([])) === JSON.stringify([0, 1440]),
        '没有规则时整天空着');

  const repaired = T.repairConflictingRules(night);
  check(repaired.length === 2 && repaired[1].start === '08:00' && repaired[1].end === '09:00',
        '自动裁剪：保留靠前时段，后面只留不重叠的部分');
  const split = T.repairConflictingRules([
    { start: '12:00', end: '14:00', mode: 1 },
    { start: '08:00', end: '22:00', mode: 2 },
  ]);
  check(split.length === 3 &&
        split[1].start === '08:00' && split[1].end === '12:00' &&
        split[2].start === '14:00' && split[2].end === '22:00',
        '自动裁剪：被中间挖空的时段拆成前后两段');
  check(T.findConflicts(T.repairConflictingRules(night)).length === 0 &&
        T.findConflicts(split).length === 0, '修复结果不再有重叠');
  check(T.timeRangeText({ start: '22:00', end: '08:00' }) === '22:00–次日 08:00' &&
        T.timeRangeText({ start: '08:00', end: '08:00' }) === '全天' &&
        T.timeRangeText({ start: '08:00', end: '22:00' }) === '08:00–22:00',
        '时段文字：普通 / 跨零点标次日 / 全天');

  console.log('温度数字：平滑与死区');
  check(T.nextTempTarget(44.62, 44.6) === 44.6, '死区内的读数不动显示值');
  check(T.nextTempTarget(44.66, 44.6) === 44.7, '越过死区才更新显示值');
  check(T.nextTempTarget(44.54, 44.6) === 44.5, '向下越过死区同样更新');
  check(T.nextTempTarget(44.6, 44.6) === 44.6, '没有变化就还是原值');

  console.log('温度数字：直接展示');
  T.setTemp(44.62);
  check(T.tempState.target === 44.6, `首次取值按一位小数落位：${T.tempState.target}`);
  check(nodes['cpu-temp-num'].textContent === '44.6',
        `直接以普通文本展示：${nodes['cpu-temp-num'].textContent}`);
  check(rafQueue.length === 0, '不启动任何逐帧动画');

  for (let i = 0; i < 8; i++) T.setTemp(44.64 + (i % 2 ? 0.01 : -0.01));
  check(T.tempState.target === 44.6, `小幅噪声不会把最后一位翻来翻去：${T.tempState.target}`);
  check(nodes['cpu-temp-num'].textContent === '44.6',
        `噪声期间数字不动：${nodes['cpu-temp-num'].textContent}`);

  T.setTemp(44.7);
  check(T.tempState.target === 44.7, `0.1 级变化会更新显示值：${T.tempState.target}`);
  check(nodes['cpu-temp-num'].textContent === '44.7', '0.1 级变化立刻落到文本');
  check(rafQueue.length === 0, '小变化同样不产生动画帧');

  T.setTemp(46.0);
  check(T.tempState.target === 46.0, `明显变化立刻跟上，不被平滑拖住：${T.tempState.target}`);
  check(nodes['cpu-temp-num'].textContent === '46.0',
        `直接显示新值，没有滚动中间态：${nodes['cpu-temp-num'].textContent}`);
  check(rafQueue.length === 0, '大变化也不启动动画');

  T.setTemp(44.0);
  check(nodes['cpu-temp-num'].textContent === '44.0',
        `降温后直接显示新值：${nodes['cpu-temp-num'].textContent}`);

  console.log('温度数字：取不到读数');
  T.setTemp(null);
  check(nodes['cpu-temp-num'].textContent === '—', '没有读数时显示破折号，不是空白');
  check(nodes['cpu-temp'].classList.contains('is-empty'), '没有读数时把单位藏起来');

  T.setTemp(51.25);
  check(T.tempState.target === 51.3, `恢复读数后重新按一位小数落位：${T.tempState.target}`);
  check(nodes['cpu-temp-num'].textContent === '51.3',
        `恢复读数后正确显示：${nodes['cpu-temp-num'].textContent}`);

  console.log('温度曲线：缺口断线');
  const t0 = Date.parse('2026-12-20T10:00:00');
  const segs = T.chartSegments([
    { t: t0, v: 40 }, { t: t0 + 20000, v: 41 },
    { t: t0 + 40 * 60000, v: 42 }, { t: t0 + 40 * 60000 + 20000, v: 43 },
  ]);
  check(segs.length === 2 && segs[0].length === 2 && segs[1].length === 2,
        '超过 90 秒的缺口把曲线切成两段，不跨缺口连线');
  check(T.chartSegments([
    { t: t0, v: 40 }, { t: t0 + 20000, v: 41 }, { t: t0 + 40000, v: 42 },
  ]).length === 1, '连续采样连成一段');

  console.log('温度曲线：三种占位状态');
  function resetChart(status, sensor, samples) {
    T.chartState.status = status;
    T.chartState.sensor = sensor;
    T.chartState.samples = samples;
    T.renderChart();
  }
  resetChart('ok', false, []);
  check(!nodes['chart-empty'].hidden &&
        nodes['chart-empty'].textContent.indexOf('传感器') >= 0 &&
        nodes['chart-svg'].hidden,
        '传感器不可用：显示占位文案，曲线隐藏而不是整块消失');
  resetChart('ok', true, []);
  check(nodes['chart-empty'].textContent.indexOf('积累') >= 0,
        '数据积累中（0 条）：显示积累文案');
  resetChart('ok', true, [{ t: new Date(t0).toISOString(), cpu: 41.2 }]);
  check(nodes['chart-empty'].textContent.indexOf('1 条') >= 0,
        '数据积累中（1 条）：说明已记录条数');
  resetChart('error', true, []);
  check(nodes['chart-empty'].textContent.indexOf('取不到') >= 0,
        '接口失败：显示稍后重试文案');

  console.log('温度曲线：正常绘制与缺口分段');
  resetChart('ok', true, [
    { t: new Date(t0).toISOString(), cpu: 40 },
    { t: new Date(t0 + 20000).toISOString(), cpu: 41 },
    { t: new Date(t0 + 40 * 60000).toISOString(), cpu: 42 },
  ]);
  check(nodes['chart-empty'].hidden && !nodes['chart-svg'].hidden,
        '有 2 条以上记录时显示曲线');
  const lineD = nodes['chart-line'].getAttribute('d');
  check((lineD.match(/M/g) || []).length === 2,
        '缺口两侧各自起笔（两个 M），没有跨缺口连线');
  check(/最高 42\.0°/.test(nodes['chart-meta'].textContent),
        `图头写明最高/最低：${nodes['chart-meta'].textContent}`);

  T.chartState.status = 'error';
  T.renderChart();
  check(!nodes['chart-svg'].hidden &&
        /暂时取不到/.test(nodes['chart-meta'].textContent),
        '接口失败但已有记录：保留旧曲线并标注暂时取不到');

  resetChart('ok', true, []);
  check(nodes['chart-empty'].textContent.indexOf('积累') >= 0,
        '恢复接口后重新回到积累占位');

  console.log('风扇转速');
  T.renderFanSpeed(1260);
  check(!nodes['fan-stat'].hidden && nodes['fan-rpm-num'].textContent === '1260',
        '读到转速时显示数值');
  T.renderFanSpeed(null);
  check(nodes['fan-stat'].hidden, '读不到转速时隐藏这一格，不显示假数据');

  console.log();
  if (FAILURES.length) {
    console.log('%d 项未通过' % FAILURES.length);
    process.exit(1);
  }
  console.log('全部通过');
  process.exit(0);
}

main().catch((err) => {
  console.log(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
