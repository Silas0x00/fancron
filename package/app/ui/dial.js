/* SPDX-License-Identifier: MIT */
/* fancron 时段表盘
   24 小时环形双柄选择器：一次同时调一条规则的「开始 → 结束」。
   版式与交互参考 dinggao「苹果液态玻璃睡眠环双柄表盘」；
   玻璃材质用 CSS（backdrop-filter + 多层高光阴影）实现，不使用 WebGL2，
   避免在 NAS 上引入 GPU 负载与 iframe 兼容风险。 */
'use strict';

(function () {
  const BOX = 300;          // 逻辑边长
  const C = BOX / 2;        // 圆心
  const R_RING = 118;       // 环轨中心半径
  const RING_W = 26;        // 环轨宽度
  const R_ORB = 19.5;       // 手柄半径
  const DAY = 1440;         // 一天的分钟数
  const STEP = 5;           // 拖动吸附（分钟）
  const MIN_DUR = 15;       // 短于这个时长就吸附成「全天」
  const MAX_DUR = DAY - MIN_DUR;
  const TAU = Math.PI * 2;
  const RING_LEN = TAU * R_RING;
  const SVG_NS = 'http://www.w3.org/2000/svg';

  const reduceMotion = window.matchMedia
    ? window.matchMedia('(prefers-reduced-motion: reduce)')
    : { matches: false };

  /* ------------------------------------------------------------------ 工具 */

  const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
  const norm = m => ((m % DAY) + DAY) % DAY;
  const lerp = (a, b, t) => a + (b - a) * t;
  const damp = (cur, tgt, k, dt) => cur + (tgt - cur) * (1 - Math.exp(-k * dt));

  function parseTime(text) {
    const m = /^\s*(\d{1,2})\s*:\s*(\d{2})\s*$/.exec(text || '');
    if (!m) return null;
    const hour = Number(m[1]);
    const minute = Number(m[2]);
    if (hour > 23 || minute > 59) return null;
    return hour * 60 + minute;
  }

  function formatTime(min) {
    const v = norm(Math.round(min));
    return String(Math.floor(v / 60)).padStart(2, '0') + ':' + String(v % 60).padStart(2, '0');
  }

  function angleOf(min) { return -Math.PI / 2 + (norm(min) / DAY) * TAU; }

  function polar(r, ang) { return [C + Math.cos(ang) * r, C + Math.sin(ang) * r]; }

  function arcPath(r, a0, a1) {
    const p0 = polar(r, a0);
    const p1 = polar(r, a1);
    const large = Math.abs(a1 - a0) > Math.PI ? 1 : 0;
    return 'M' + p0[0].toFixed(2) + ' ' + p0[1].toFixed(2) +
           'A' + r + ' ' + r + ' 0 ' + large + ' 1 ' + p1[0].toFixed(2) + ' ' + p1[1].toFixed(2);
  }

  function svg(tag, attrs, style) {
    const el = document.createElementNS(SVG_NS, tag);
    Object.keys(attrs || {}).forEach(key => el.setAttribute(key, attrs[key]));
    if (style) el.setAttribute('style', style);
    return el;
  }

  /* 环上颜色按「绝对时刻」取：夜里靛蓝 → 拂晓天青 → 正午琥珀 → 入夜靛蓝。
     这样一段弧的颜色只取决于它落在一天里的哪个位置，和规则本身无关。 */
  const RAMP = [
    [0, 88, 86, 214],
    [4, 0, 122, 255],
    [6, 90, 200, 250],
    [7.5, 255, 184, 77],
    [12, 255, 149, 0],
    [16.5, 255, 184, 77],
    [18, 90, 200, 250],
    [20, 0, 122, 255],
    [24, 88, 86, 214],
  ];

  function rampAt(hour) {
    const h = ((hour % 24) + 24) % 24;
    for (let i = 0; i < RAMP.length - 1; i++) {
      const a = RAMP[i];
      const b = RAMP[i + 1];
      if (h <= b[0]) {
        const t = (h - a[0]) / (b[0] - a[0]);
        return [Math.round(lerp(a[1], b[1], t)), Math.round(lerp(a[2], b[2], t)), Math.round(lerp(a[3], b[3], t))];
      }
    }
    return [88, 86, 214];
  }

  const rgb = c => 'rgb(' + c[0] + ',' + c[1] + ',' + c[2] + ')';

  /* ------------------------------------------------------------------ 状态 */

  let els = null;
  let onDone = null;
  let returnFocus = null;
  let active = 'start';
  let dragging = null;
  let raf = 0;
  let last = 0;
  let mode = 1;            // 弹层内选中的档位：1 静音 / 2 均衡
  let others = [];         // 其他时段：实时做重叠校验，也在表盘上标出占用弧段
  let lastIssue = null;    // 上一次的冲突提示，没变就不重写 DOM

  const MODE_LABEL = { 1: '静音', 2: '均衡' };

  // start 为连续分钟（可超过一天），end = start + dur；dur 为 0 表示「全天」
  const tgt = { start: 1320, dur: 600 };
  const cur = { start: 1320, dur: 600, shown: 600 };

  /* ------------------------------------------------------------------ 搭 DOM */

  function buildRing(host) {
    const ring = svg('svg', { class: 'dial-ring', viewBox: '0 0 ' + BOX + ' ' + BOX, 'aria-hidden': 'true' });

    ring.appendChild(svg('circle', {
      cx: C, cy: C, r: R_RING, fill: 'none', 'stroke-width': RING_W,
    }, 'stroke:var(--dial-track)'));
    ring.appendChild(svg('circle', {
      cx: C, cy: C, r: R_RING + RING_W / 2, fill: 'none', 'stroke-width': 1.2,
    }, 'stroke:var(--dial-lip)'));
    ring.appendChild(svg('circle', {
      cx: C, cy: C, r: R_RING - RING_W / 2, fill: 'none', 'stroke-width': 1.1,
    }, 'stroke:var(--dial-inner)'));

    // 空轨道上的刻痕：每 30 分钟一道，整点加粗
    const notches = svg('g', { 'stroke-linecap': 'round' }, 'stroke:var(--dial-notch)');
    for (let i = 0; i < 48; i++) {
      const a = -Math.PI / 2 + (i / 48) * TAU;
      const major = i % 2 === 0;
      const p0 = polar(R_RING - (major ? 4.5 : 2.5), a);
      const p1 = polar(R_RING + (major ? 4.5 : 2.5), a);
      notches.appendChild(svg('line', {
        x1: p0[0].toFixed(2), y1: p0[1].toFixed(2),
        x2: p1[0].toFixed(2), y2: p1[1].toFixed(2),
        'stroke-width': major ? 1.4 : 1,
        opacity: major ? 0.3 : 0.16,
      }));
    }
    ring.appendChild(notches);

    // 遮罩：只露出「开始 → 结束」这一段弧
    const defs = svg('defs');
    const mask = svg('mask', {
      id: 'dial-arc-mask', maskUnits: 'userSpaceOnUse',
      x: 0, y: 0, width: BOX, height: BOX,
    });
    const maskCircle = svg('circle', {
      cx: C, cy: C, r: R_RING, fill: 'none', stroke: '#fff', 'stroke-width': RING_W,
      transform: 'rotate(-90 ' + C + ' ' + C + ')',
    });
    mask.appendChild(maskCircle);
    defs.appendChild(mask);
    ring.appendChild(defs);

    const masked = svg('g', { mask: 'url(#dial-arc-mask)' });

    const SEGS = 96;
    for (let s = 0; s < SEGS; s++) {
      const a0 = -Math.PI / 2 + (s / SEGS) * TAU;
      const a1 = -Math.PI / 2 + ((s + 1.08) / SEGS) * TAU;
      masked.appendChild(svg('path', {
        d: arcPath(R_RING, a0, a1), fill: 'none',
        stroke: rgb(rampAt(((s + 0.5) / SEGS) * 24)),
        'stroke-width': RING_W - 3,
      }));
    }

    // 弧内的白色刻痕：每 15 分钟一道，整点加粗
    const arcNotches = svg('g', { stroke: '#fff', 'stroke-linecap': 'round' });
    for (let q = 0; q < 96; q++) {
      const a = -Math.PI / 2 + (q / 96) * TAU;
      const isHour = q % 4 === 0;
      const p0 = polar(R_RING - 6.5, a);
      const p1 = polar(R_RING + 6.5, a);
      arcNotches.appendChild(svg('line', {
        x1: p0[0].toFixed(2), y1: p0[1].toFixed(2),
        x2: p1[0].toFixed(2), y2: p1[1].toFixed(2),
        'stroke-width': isHour ? 1.6 : 1.1,
        opacity: isHour ? 0.44 : 0.22,
      }));
    }
    masked.appendChild(arcNotches);
    ring.appendChild(masked);

    // 其他时段占用的弧段：在表盘上压一层淡灰，拖手柄时能避开
    const busy = svg('g', { class: 'dial-busy', 'aria-hidden': 'true' });
    ring.appendChild(busy);

    host.appendChild(ring);
    return { maskCircle: maskCircle, busy: busy };
  }

  function buildTicks(host) {
    const SIZE = 200;
    const M = SIZE / 2;
    const ticks = svg('svg', { class: 'dial-ticks', viewBox: '0 0 ' + SIZE + ' ' + SIZE, 'aria-hidden': 'true' });

    const at = (r, a) => [M + Math.cos(a) * r, M + Math.sin(a) * r];

    for (let i = 0; i < 48; i++) {
      const a = -Math.PI / 2 + (i / 48) * TAU;
      if (i % 2 === 0) {
        const cardinal = i % 12 === 0;
        const p0 = at(cardinal ? 80.3 : 83.2, a);
        const p1 = at(89, a);
        ticks.appendChild(svg('line', {
          x1: p0[0].toFixed(2), y1: p0[1].toFixed(2),
          x2: p1[0].toFixed(2), y2: p1[1].toFixed(2),
          'stroke-width': cardinal ? 1.8 : 1.15,
          'stroke-linecap': 'round',
        }, 'stroke:' + (cardinal ? 'var(--ink-2)' : 'var(--ink-3)')));
      } else {
        const p = at(86.1, a);
        ticks.appendChild(svg('circle', {
          cx: p[0].toFixed(2), cy: p[1].toFixed(2), r: 0.9, opacity: 0.4,
        }, 'fill:var(--ink-3)'));
      }
    }

    // 方位字标：0 点在顶，顺时针一圈 24 小时
    [['00', -90], ['06', 0], ['12', 90], ['18', 180]].forEach(item => {
      const p = at(71, (item[1] * Math.PI) / 180);
      const text = svg('text', {
        x: p[0].toFixed(2), y: (p[1] + 0.5).toFixed(2),
        'text-anchor': 'middle', 'dominant-baseline': 'central',
        'font-size': 10.5, 'font-weight': 600,
      }, 'fill:var(--ink-3)');
      text.textContent = item[0];
      ticks.appendChild(text);
    });

    host.appendChild(ticks);
  }

  function build() {
    const sheet = document.getElementById('dial-sheet');
    const scrim = document.getElementById('dial-scrim');
    const dial = document.getElementById('dial');

    const face = document.createElement('div');
    face.className = 'dial-face';
    buildTicks(face);

    const body = document.createElement('div');
    body.className = 'dial-body';

    const eyebrow = document.createElement('span');
    eyebrow.className = 'dial-eyebrow';
    eyebrow.id = 'dial-gear';

    const readout = document.createElement('p');
    readout.className = 'dial-readout';
    readout.id = 'dial-readout';
    const parts = ['h', 'hu', 'm', 'mu'].map(key => {
      const el = document.createElement(key.length === 1 ? 'b' : 'i');
      el.id = 'dial-' + key;
      readout.appendChild(el);
      return el;
    });

    const pills = document.createElement('div');
    pills.className = 'dial-pills';
    const makePill = (which, label) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'dial-pill';
      btn.dataset.handle = which;
      const dot = document.createElement('span');
      dot.className = 'dial-pill-dot';
      const text = document.createElement('span');
      text.className = 'dial-pill-text';
      btn.append(dot, text);
      btn.addEventListener('click', () => setActive(which));
      btn.addEventListener('focus', () => setActive(which, true));
      btn.setAttribute('aria-label', label + '，用左右方向键微调');
      return { btn: btn, dot: dot, text: text };
    };
    const pillStart = makePill('start', '开始时间');
    const arrow = document.createElement('span');
    arrow.className = 'dial-arrow';
    arrow.setAttribute('aria-hidden', 'true');
    arrow.textContent = '→';
    const pillEnd = makePill('end', '结束时间');
    pills.append(pillStart.btn, arrow, pillEnd.btn);

    body.append(eyebrow, readout, pills);
    face.appendChild(body);

    const makeHandle = (which, label) => {
      const anchor = document.createElement('div');
      anchor.className = 'dial-handle';
      anchor.dataset.handle = which;
      const orb = document.createElement('span');
      orb.className = 'dial-orb';
      orb.textContent = label;
      anchor.appendChild(orb);
      return anchor;
    };
    const handleStart = makeHandle('start', '开始');
    const handleEnd = makeHandle('end', '结束');

    dial.appendChild(face);
    dial.appendChild(handleStart);
    dial.appendChild(handleEnd);

    const ringParts = buildRing(dial);
    // 环轨要在表盘下面：把它插到最前面
    dial.insertBefore(dial.querySelector('.dial-ring'), dial.firstChild);

    els = {
      sheet: sheet, scrim: scrim, dial: dial,
      maskCircle: ringParts.maskCircle, busy: ringParts.busy,
      handleStart: handleStart, handleEnd: handleEnd,
      pillStart: pillStart, pillEnd: pillEnd,
      eyebrow: eyebrow,
      h: parts[0], hu: parts[1], m: parts[2], mu: parts[3],
      readout: readout,
      live: document.getElementById('dial-live'),
      title: document.getElementById('dial-title'),
      done: document.getElementById('dial-done'),
      error: document.getElementById('dial-error'),
      modeSeg: document.getElementById('dial-mode-seg'),
      btnAllDay: document.getElementById('dial-allday'),
    };

    bind();
  }

  function bind() {
    els.dial.addEventListener('pointerdown', onPointerDown);
    els.dial.addEventListener('pointermove', onPointerMove);
    els.dial.addEventListener('pointerup', onPointerUp);
    els.dial.addEventListener('pointercancel', onPointerUp);

    document.getElementById('dial-cancel').addEventListener('click', () => close(false));
    document.getElementById('dial-done').addEventListener('click', () => close(true));
    els.scrim.addEventListener('click', () => close(false));
    els.btnAllDay.addEventListener('click', () => {
      if (tgt.dur === 0) {
        tgt.dur = 600;              // 从全天退回一个默认时段
      } else {
        tgt.dur = 0;
      }
      kick();
      announce();
    });

    if (els.modeSeg) {
      Array.prototype.slice.call(els.modeSeg.querySelectorAll('button')).forEach(button => {
        button.addEventListener('click', () => {
          mode = Number(button.dataset.mode) === 2 ? 2 : 1;
          paintMode();
        });
      });
    }

    els.sheet.addEventListener('keydown', onKeyDown);
    window.addEventListener('resize', onResize);
  }

  /* ------------------------------------------------------------------ 交互 */

  function localPoint(event) {
    const rect = els.dial.getBoundingClientRect();
    const k = BOX / (rect.width || BOX);
    return { x: (event.clientX - rect.left) * k, y: (event.clientY - rect.top) * k };
  }

  function hitHandle(p) {
    const s = polar(R_RING, angleOf(cur.start));
    const e = polar(R_RING, angleOf(cur.start + cur.dur));
    const ds = Math.hypot(p.x - s[0], p.y - s[1]);
    const de = Math.hypot(p.x - e[0], p.y - e[1]);
    if (ds <= 26 || de <= 26) return ds <= de ? 'start' : 'end';
    // 点在环轨上：交给离得近的那个手柄
    if (Math.abs(Math.hypot(p.x - C, p.y - C) - R_RING) <= 20) return ds <= de ? 'start' : 'end';
    return null;
  }

  function angleToMin(ang, ref) {
    const raw = norm(((ang + Math.PI / 2) / TAU) * DAY);
    return raw + Math.round((ref - raw) / DAY) * DAY;
  }

  // 拖动时的软磁吸：靠近整 5 分钟时先拉过去一部分，松手再硬吸附
  function magnet(min) {
    const snapped = Math.round(min / STEP) * STEP;
    return snapped + (min - snapped) * 0.35;
  }

  function resolveDur(raw) {
    if (raw > MAX_DUR) return MAX_DUR;
    if (raw < MIN_DUR) return 0;
    if (tgt.dur === 0 && raw < MIN_DUR * 2) return 0;   // 全天有滞回，免得来回跳
    return raw;
  }

  function dragTo(p) {
    const ang = Math.atan2(p.y - C, p.x - C);
    if (dragging === 'start') {
      const endCont = tgt.start + tgt.dur;
      const cand = magnet(angleToMin(ang, tgt.start));
      const dur = resolveDur(norm(norm(endCont) - norm(cand)));
      tgt.start = endCont - dur;      // 结束点不动
      tgt.dur = dur;
    } else {
      const cand = magnet(angleToMin(ang, tgt.start + tgt.dur));
      tgt.dur = resolveDur(norm(norm(cand) - norm(tgt.start)));
    }
    kick();
  }

  function onPointerDown(event) {
    if (event.button != null && event.button > 0) return;
    const p = localPoint(event);
    const which = hitHandle(p);
    if (!which) return;
    event.preventDefault();
    dragging = which;
    setActive(which);
    els.dial.classList.add('is-dragging');
    try { els.dial.setPointerCapture(event.pointerId); } catch (err) { /* 合成事件没有可捕获的指针 */ }
    dragTo(p);
  }

  function onPointerMove(event) {
    if (!dragging) return;
    dragTo(localPoint(event));
  }

  function onPointerUp(event) {
    if (!dragging) return;
    const which = dragging;
    dragging = null;
    els.dial.classList.remove('is-dragging');
    try { els.dial.releasePointerCapture(event.pointerId); } catch (err) { /* 同上 */ }
    snapHandle(which);
    kick();
    announce();
  }

  // 松手时只把被拖的那一端吸附到整 5 分钟，另一端保持用户原来的值
  function snapHandle(which) {
    if (tgt.dur === 0) return;
    if (which === 'start') {
      const endCont = tgt.start + tgt.dur;
      const snapped = Math.round(tgt.start / STEP) * STEP;
      tgt.start = snapped;
      tgt.dur = endCont - snapped;
    } else {
      const endCont = tgt.start + tgt.dur;
      const snappedEnd = Math.round(endCont / STEP) * STEP;
      tgt.dur = Math.max(0, snappedEnd - tgt.start);
    }
  }

  function nudge(which, delta) {
    if (tgt.dur === 0) {
      // 从全天里走出来：朝「弧变短」的方向给最短时段，反方向给最长时段
      const endCont = tgt.start + tgt.dur;
      const shorter = which === 'start' ? delta < 0 : delta > 0;
      tgt.dur = shorter ? MIN_DUR : MAX_DUR;
      if (which === 'start') tgt.start = endCont - tgt.dur;
      kick();
      announce();
      return;
    }
    if (which === 'start') {
      const endCont = tgt.start + tgt.dur;
      const raw = norm(norm(endCont) - norm(tgt.start + delta));
      const dur = raw > MAX_DUR ? MAX_DUR : (raw < MIN_DUR ? 0 : raw);
      tgt.start = endCont - dur;
      tgt.dur = dur;
    } else {
      const raw = norm(tgt.dur + delta);
      tgt.dur = raw > MAX_DUR ? MAX_DUR : (raw < MIN_DUR ? 0 : raw);
    }
    kick();
    announce();
  }

  function onKeyDown(event) {
    if (event.key === 'Escape') {
      event.preventDefault();
      close(false);
      return;
    }
    if (event.key === 'Tab') {
      trapFocus(event);
      return;
    }
    const step = event.shiftKey ? 1 : STEP;
    let delta = 0;
    if (event.key === 'ArrowLeft') delta = -step;
    else if (event.key === 'ArrowRight') delta = step;
    else if (event.key === 'PageDown') delta = -60;
    else if (event.key === 'PageUp') delta = 60;
    if (!delta) return;
    event.preventDefault();
    nudge(active, delta);
  }

  function trapFocus(event) {
    const nodes = Array.prototype.slice.call(
      els.sheet.querySelectorAll('button:not([disabled])')
    ).filter(node => node.offsetParent !== null);
    if (!nodes.length) return;
    const first = nodes[0];
    const lastNode = nodes[nodes.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      lastNode.focus();
    } else if (!event.shiftKey && document.activeElement === lastNode) {
      event.preventDefault();
      first.focus();
    }
  }

  function onResize() {
    if (!els || els.sheet.hidden) return;
    size();
    render();
  }

  function setActive(which, keepFocus) {
    active = which;
    els.handleStart.classList.toggle('is-active', which === 'start');
    els.handleEnd.classList.toggle('is-active', which === 'end');
    els.pillStart.btn.classList.toggle('is-active', which === 'start');
    els.pillEnd.btn.classList.toggle('is-active', which === 'end');
    if (!keepFocus) {
      const target = which === 'start' ? els.pillStart.btn : els.pillEnd.btn;
      if (document.activeElement !== target) target.focus({ preventScroll: true });
    }
  }

  /* ------------------------------------------------------------------ 渲染 */

  function place(anchor, ang) {
    const x = Math.cos(ang) * R_RING;
    const y = Math.sin(ang) * R_RING;
    anchor.style.transform = 'translate(calc(var(--u) * ' + x.toFixed(2) + '), calc(var(--u) * ' + y.toFixed(2) + '))';
  }

  function render() {
    const startAbs = cur.start;
    const endAbs = cur.start + cur.dur;

    // 弧：全天时整圈亮，否则只亮「开始 → 结束」。
    // 虚线不能跨过路径末端，所以跨 0 点时要拆成「尾部一段 + 头部一段」。
    const s = (norm(startAbs) / DAY) * RING_LEN;
    const len = (clamp(cur.shown, 0, DAY) / DAY) * RING_LEN;
    const big = (RING_LEN * 2).toFixed(2);
    const pattern = (s + len <= RING_LEN + 0.01)
      ? '0 ' + s.toFixed(2) + ' ' + len.toFixed(2) + ' ' + big
      : (s + len - RING_LEN).toFixed(2) + ' ' + Math.max(0, RING_LEN - len).toFixed(2) + ' ' +
        (RING_LEN - s).toFixed(2) + ' ' + big;
    els.maskCircle.setAttribute('stroke-dasharray', pattern);
    els.maskCircle.setAttribute('stroke-dashoffset', '0');

    place(els.handleStart, angleOf(startAbs));
    place(els.handleEnd, angleOf(endAbs));

    els.pillStart.text.textContent = formatTime(startAbs);
    els.pillEnd.text.textContent = formatTime(endAbs);
    els.pillStart.dot.style.background = rgb(rampAt(norm(startAbs) / 60));
    els.pillEnd.dot.style.background = rgb(rampAt(norm(endAbs) / 60));

    const dur = Math.round(tgt.dur);
    const allDay = dur === 0;
    els.btnAllDay.setAttribute('aria-pressed', allDay ? 'true' : 'false');
    els.btnAllDay.classList.toggle('is-on', allDay);
    els.readout.classList.toggle('is-all', allDay);

    if (allDay) {
      els.h.textContent = '全天';
      els.hu.hidden = true;
      els.hu.textContent = '';
      els.m.hidden = true;
      els.m.textContent = '';
      els.mu.textContent = '生效';
      els.mu.hidden = false;
    } else if (dur >= 60) {
      els.h.textContent = String(Math.floor(dur / 60));
      els.hu.textContent = '小时';
      els.hu.hidden = false;
      els.m.textContent = String(dur % 60);
      els.m.hidden = false;
      els.mu.textContent = '分';
      els.mu.hidden = false;
    } else {
      els.h.textContent = String(dur);
      els.hu.textContent = '分钟';
      els.hu.hidden = false;
      els.m.hidden = true;
      els.m.textContent = '';
      els.mu.hidden = true;
      els.mu.textContent = '';
    }

    validate();
  }

  /* ------------------------------------------------------------ 校验与档位 */

  function ruleIntervalsOf(rule) {
    const s = parseTime(rule && rule.start);
    const e = parseTime(rule && rule.end);
    if (s === null || e === null) return [];
    if (s === e) return [[0, DAY]];
    if (s < e) return [[s, e]];
    return [[s, DAY], [0, e]];
  }

  function candidateIntervals() {
    if (tgt.dur === 0 || tgt.dur >= DAY) return [[0, DAY]];
    const startMin = norm(tgt.start);
    const endAbs = startMin + tgt.dur;
    if (endAbs <= DAY) return [[startMin, endAbs]];
    return [[startMin, DAY], [0, endAbs - DAY]];
  }

  function spanText(rule) {
    const s = parseTime(rule.start);
    const e = parseTime(rule.end);
    if (s === null || e === null) return '';
    if (s === e) return '全天';
    const tail = e < s ? '次日 ' + formatTime(e) : formatTime(e);
    return formatTime(s) + '–' + tail;
  }

  function clockText(min) {
    return min === DAY ? '24:00' : formatTime(min);
  }

  /* 实时检查当前区间与其它时段是否重叠；有冲突时禁用「完成/添加」。
     计时用 tgt（用户最终会提交的值）而不是动画中的 cur，拖动手一停结论就对。 */
  function validate() {
    if (!els) return '';
    const mine = candidateIntervals();
    let message = '';
    let count = 0;
    others.forEach(rule => {
      if (!rule || rule.invalid) return;
      const theirs = ruleIntervalsOf(rule);
      if (!theirs.length) return;
      const overlaps = [];
      mine.forEach(([a, b]) => {
        theirs.forEach(([c, d]) => {
          const low = Math.max(a, c);
          const high = Math.min(b, d);
          if (low < high) overlaps.push(clockText(low) + '–' + clockText(high));
        });
      });
      if (!overlaps.length) return;
      count += 1;
      if (!message) {
        const label = MODE_LABEL[Number(rule.mode)] || '';
        message = '与 ' + (spanText(rule) || '已有时段') +
          (label ? '（' + label + '）' : '') + '重叠 ' + overlaps.join('、') + '，请调整时间';
      }
    });
    if (message && count > 1) message += '（另有 ' + (count - 1) + ' 个时段也重叠）';
    if (message === lastIssue) return message;
    lastIssue = message;
    if (els.error) {
      els.error.hidden = !message;
      els.error.textContent = message;
    }
    if (els.done) els.done.disabled = !!message;
    els.dial.classList.toggle('is-invalid', !!message);
    return message;
  }

  function paintMode() {
    if (!els) return;
    const index = mode === 2 ? 1 : 0;
    if (els.modeSeg) {
      els.modeSeg.style.setProperty('--i', String(index));
      Array.prototype.slice.call(els.modeSeg.querySelectorAll('button')).forEach(button => {
        const on = Number(button.dataset.mode) === mode;
        button.classList.toggle('is-on', on);
        button.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
    }
    if (els.eyebrow) els.eyebrow.textContent = MODE_LABEL[mode] || '';
  }

  /* 把其他时段占用的弧段淡淡画在环轨上，一眼看出哪些时间已经有安排 */
  function paintBusy() {
    if (!els || !els.busy) return;
    while (els.busy.firstChild) els.busy.removeChild(els.busy.firstChild);
    others.forEach(rule => {
      if (!rule || rule.invalid) return;
      ruleIntervalsOf(rule).forEach(([low, high]) => {
        if (high <= low) return;
        if (high - low >= DAY) {
          els.busy.appendChild(svg('circle', {
            cx: C, cy: C, r: R_RING, fill: 'none',
            stroke: 'rgba(15,23,42,0.16)', 'stroke-width': RING_W - 3,
          }));
          return;
        }
        // 结束角用「开始角 + 跨度」算，不能直接 angleOf(high)：
        // high = 1440 会被 norm 回 0 点，弧会反向画成几乎一整圈
        const a0 = angleOf(low);
        const a1 = a0 + ((high - low) / DAY) * TAU;
        els.busy.appendChild(svg('path', {
          d: arcPath(R_RING, a0, a1), fill: 'none',
          stroke: 'rgba(15,23,42,0.16)', 'stroke-width': RING_W - 3,
        }));
      });
    });
  }

  function announce() {
    if (!els || !els.live) return;
    const dur = Math.round(tgt.dur);
    const text = dur === 0
      ? '全天生效'
      : (dur >= 60 ? Math.floor(dur / 60) + ' 小时 ' + (dur % 60) + ' 分' : dur + ' 分钟');
    els.live.textContent = '开始 ' + formatTime(tgt.start) + '，结束 ' +
      formatTime(tgt.start + tgt.dur) + '，' + text;
  }

  function size() {
    const w = els.sheet.clientWidth - 32;
    const h = window.innerHeight - 190;
    const u = clamp(Math.min(w, h) / BOX, 0.7, 1.15);
    els.dial.style.setProperty('--u', u.toFixed(4) + 'px');
  }

  function kick() {
    if (raf || !els || els.sheet.hidden) return;
    last = 0;
    raf = requestAnimationFrame(step);
  }

  function step(now) {
    raf = 0;
    if (!last) last = now;
    const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
    last = now;

    const shownTgt = tgt.dur === 0 ? DAY : tgt.dur;
    if (reduceMotion.matches) {
      cur.start = tgt.start;
      cur.dur = tgt.dur;
      cur.shown = shownTgt;
    } else {
      const k = dragging ? 26 : 15;
      cur.start = damp(cur.start, tgt.start, k, dt);
      cur.dur = damp(cur.dur, tgt.dur, k, dt);
      cur.shown = damp(cur.shown, shownTgt, k, dt);
    }
    render();

    const settled = !dragging &&
      Math.abs(cur.start - tgt.start) < 0.05 &&
      Math.abs(cur.dur - tgt.dur) < 0.05 &&
      Math.abs(cur.shown - shownTgt) < 0.5;
    if (!settled) {
      raf = requestAnimationFrame(step);
    } else {
      cur.start = tgt.start;
      cur.dur = tgt.dur;
      cur.shown = shownTgt;
      render();
    }
  }

  /* ------------------------------------------------------------------ 开关 */

  function open(options) {
    if (!els) build();
    const opts = options || {};
    onDone = opts.onDone || null;
    returnFocus = document.activeElement;
    mode = Number(opts.mode) === 2 ? 2 : 1;
    others = Array.isArray(opts.others) ? opts.others : [];

    const startText = opts.start != null ? opts.start : (opts.rule && opts.rule.start);
    const endText = opts.end != null ? opts.end : (opts.rule && opts.rule.end);
    const s = parseTime(startText);
    const e = parseTime(endText);
    const start = s === null ? 22 * 60 : s;
    const dur = (s === null || e === null) ? 600 : norm(e - s);

    tgt.start = cur.start = start;
    tgt.dur = cur.dur = dur;
    cur.shown = dur === 0 ? DAY : dur;
    dragging = null;
    lastIssue = null;          // 强制下次校验重写提示与按钮禁用态

    if (els.title) els.title.textContent = opts.title || '调整时段';
    if (els.done) els.done.textContent = opts.confirmLabel || '完成';
    paintMode();
    paintBusy();

    els.sheet.hidden = false;
    els.scrim.hidden = false;
    document.body.classList.add('is-locked');
    size();
    render();
    announce();
    setActive(opts.field === 'end' ? 'end' : 'start');

    requestAnimationFrame(() => {
      els.sheet.classList.add('is-open');
      els.scrim.classList.add('is-open');
    });
  }

  function close(commit) {
    if (!els || els.sheet.hidden) return;
    if (commit && validate()) return;   // 冲突时按钮已禁用，这里再兜一层
    if (commit && onDone) {
      onDone({
        start: formatTime(tgt.start),
        end: formatTime(tgt.start + tgt.dur),
        mode: mode,
      });
    }
    onDone = null;
    els.sheet.classList.remove('is-open');
    els.scrim.classList.remove('is-open');
    document.body.classList.remove('is-locked');
    if (raf) { cancelAnimationFrame(raf); raf = 0; }

    const sheet = els.sheet;
    const scrim = els.scrim;
    setTimeout(() => {
      if (!sheet.classList.contains('is-open')) {
        sheet.hidden = true;
        scrim.hidden = true;
      }
    }, 240);

    if (returnFocus && document.body.contains(returnFocus)) {
      returnFocus.focus({ preventScroll: true });
    }
    returnFocus = null;
  }

  window.FancronDial = { open: open, close: close };
})();
