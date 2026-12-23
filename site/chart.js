// K 線圖（自製 canvas，不依賴外部套件）
// 功能：K 棒、5 條均線、成交量、訊號標記、訊號收盤虛線、十字游標、滾輪縮放、拖曳平移、雙擊還原
// 同一個元件也用來畫上方的大盤圖（不畫成交量、不畫日期軸），兩張圖的縮放平移與十字線互相連動。
(function () {
  const AXIS_W = 64, VOL_RATIO = 0.2, GAP = 8;
  const FONT = '11px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';

  function niceStep(range, count) {
    const raw = range / count, p = Math.pow(10, Math.floor(Math.log10(raw)));
    const m = raw / p;
    return (m < 1.5 ? 1 : m < 3 ? 2 : m < 7 ? 5 : 10) * p;
  }

  class KChart {
    // opts: volume（預設 true）、xAxis（預設 true）、topPad（上方留給文字的高度）、
    //       onHover(i)、onView(spacing, right)（使用者縮放／平移時通知，用來連動另一張圖）
    constructor(el, opts = {}) {
      this.el = el;
      this.opts = Object.assign({ volume: true, xAxis: true, topPad: 8 }, opts);
      this.axisH = this.opts.xAxis ? 24 : 0;
      this.cv = document.createElement('canvas');
      this.cv.className = 'kchart-canvas';
      el.appendChild(this.cv);
      this.ctx = this.cv.getContext('2d');
      this.bars = [];
      this.marks = [];
      this.mouse = null;
      this.extHover = null;
      this._bind();
      if (window.ResizeObserver) new ResizeObserver(() => this.resize()).observe(el);
      this.resize();
    }

    setData(d) {
      // d: {bars:[{t,o,h,l,c,v} 或 {t, miss:true}], ma:{5:[],...}, maColors:{}, sigIdx, otherIdx:[],
      //     marks:[{i, k:'bullA'|'bullT'|'bearA'|'bearT'}], vline, priceLine, from, maAlpha}
      Object.assign(this, { bars: d.bars, ma: d.ma, maColors: d.maColors, sigIdx: d.sigIdx,
        otherIdx: new Set(d.otherIdx || []), marks: d.marks || [], vline: d.vline,
        priceLine: d.priceLine, from: d.from || 0, maAlpha: d.maAlpha || 1 });
      if (d.view && d.view.spacing != null) this.setView(d.view.spacing, d.view.right);   // 沿用另一張圖目前的範圍
      else this.resetView();
    }

    clear() { this.bars = []; this.draw(); }

    resetView() {
      const n = this.bars.length;
      if (!n) return;
      const pw = this.plotW();
      const count = Math.max(20, n - this.from + 3);
      this.spacing = Math.min(24, Math.max(4, pw / count));
      // 放得下就畫到最新一天；放不下（很久以前的訊號）就從訊號前 60 天開始往右畫，可拖曳看後面
      this.right = count * this.spacing <= pw ? n - 1 + 3 : this.from + pw / this.spacing - 1;
      this.draw();
      this._emitView();
    }

    // 另一張圖縮放／平移時呼叫（不再回頭通知，避免來回觸發）
    setView(spacing, right) {
      if (spacing == null) return;
      this.spacing = spacing; this.right = right;
      this.draw();
    }

    // 另一張圖的十字線位置（只畫直線）
    setHoverIdx(i) {
      if (i === this.extHover) return;
      this.extHover = i;
      this.draw();
    }

    _emitView() { if (this.opts.onView) this.opts.onView(this.spacing, this.right); }

    plotW() { return Math.max(50, this.w - AXIS_W); }

    resize() {
      const r = this.el.getBoundingClientRect();
      this.w = Math.max(200, r.width);
      this.h = Math.max(80, r.height);
      const dpr = window.devicePixelRatio || 1;
      this.cv.width = Math.round(this.w * dpr);
      this.cv.height = Math.round(this.h * dpr);
      this.cv.style.width = this.w + 'px';
      this.cv.style.height = this.h + 'px';
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      this.draw();
    }

    x(i) { return this.plotW() - (this.right - i) * this.spacing - this.spacing / 2; }

    idxAt(px) { return Math.round(this.right - (this.plotW() - px - this.spacing / 2) / this.spacing); }

    clampView() {
      const n = this.bars.length, vis = this.plotW() / this.spacing;
      this.right = Math.min(n - 1 + vis * 0.7, Math.max(Math.min(n - 1, vis * 0.3), this.right));
    }

    _bind() {
      const cv = this.cv;
      let drag = null, pinch = null;
      cv.addEventListener('mousemove', e => {
        const r = cv.getBoundingClientRect();
        const mx = e.clientX - r.left, my = e.clientY - r.top;
        if (drag) {
          this.right = drag.right - (mx - drag.x) / this.spacing;
          this.clampView();
          this._emitView();
        }
        this.mouse = { x: mx, y: my };
        this.draw();
      });
      cv.addEventListener('mouseleave', () => { this.mouse = null; drag = null; this.draw(); });
      cv.addEventListener('mousedown', e => {
        const r = cv.getBoundingClientRect();
        drag = { x: e.clientX - r.left, right: this.right };
        cv.style.cursor = 'grabbing';
      });
      window.addEventListener('mouseup', () => { drag = null; cv.style.cursor = ''; });
      cv.addEventListener('dblclick', () => this.resetView());
      cv.addEventListener('wheel', e => {
        if (!this.bars.length) return;
        e.preventDefault();
        const r = cv.getBoundingClientRect();
        const mx = Math.min(this.plotW(), e.clientX - r.left);
        const anchor = this.right - (this.plotW() - mx - this.spacing / 2) / this.spacing;
        const f = e.deltaY < 0 ? 1.12 : 1 / 1.12;
        this.spacing = Math.min(40, Math.max(1, this.spacing * f));
        this.right = anchor + (this.plotW() - mx - this.spacing / 2) / this.spacing;
        this.clampView();
        this._emitView();
        this.draw();
      }, { passive: false });
      cv.addEventListener('touchstart', e => {
        if (e.touches.length === 1) drag = { x: e.touches[0].clientX, right: this.right };
        if (e.touches.length === 2) {
          pinch = { d: Math.abs(e.touches[0].clientX - e.touches[1].clientX), s: this.spacing };
          drag = null;
        }
      }, { passive: true });
      cv.addEventListener('touchmove', e => {
        if (drag && e.touches.length === 1) {
          e.preventDefault();
          this.right = drag.right - (e.touches[0].clientX - drag.x) / this.spacing;
        } else if (pinch && e.touches.length === 2) {
          e.preventDefault();
          const d = Math.abs(e.touches[0].clientX - e.touches[1].clientX);
          this.spacing = Math.min(40, Math.max(1, pinch.s * d / Math.max(10, pinch.d)));
        }
        this.clampView();
        this._emitView();
        this.draw();
      }, { passive: false });
      cv.addEventListener('touchend', () => { drag = null; pinch = null; });
    }

    colors() {
      const s = getComputedStyle(this.el);
      const g = k => s.getPropertyValue(k).trim();
      return { up: g('--up'), down: g('--down'), grid: g('--grid'), text: g('--muted'),
        bg: g('--panel'), cross: g('--cross'), accent: g('--accent'), signal: g('--signal'),
        bear: g('--signal-bear'), bearEdge: g('--signal-bear-edge') };
    }

    draw() {
      if (this._raf) return;
      this._raf = requestAnimationFrame(() => { this._raf = null; this._draw(); });
    }

    _draw() {
      const ctx = this.ctx, W = this.w, H = this.h, n = this.bars.length, AXIS_H = this.axisH;
      ctx.clearRect(0, 0, W, H);
      if (!n || this.spacing == null) return;
      const C = this.colors(), pw = this.plotW(), top = this.opts.topPad, vol = this.opts.volume;
      const priceH = vol ? (H - AXIS_H) * (1 - VOL_RATIO) - GAP : H - AXIS_H - 4;
      const volTop = priceH + GAP, volH = H - AXIS_H - volTop;
      const lo = Math.max(0, Math.ceil(this.right - pw / this.spacing)), hi = Math.min(n - 1, Math.floor(this.right));
      if (hi < lo) return;
      const ok = b => b && !b.miss;

      let pmin = Infinity, pmax = -Infinity, vmax = 0;
      for (let i = lo; i <= hi; i++) {
        const b = this.bars[i];
        if (!ok(b)) continue;
        if (b.l < pmin) pmin = b.l;
        if (b.h > pmax) pmax = b.h;
        if (b.v > vmax) vmax = b.v;
        for (const k of [5, 10, 20, 60, 120]) {
          const m = this.ma[k][i];
          if (m != null) { if (m < pmin) pmin = m; if (m > pmax) pmax = m; }
        }
      }
      if (!isFinite(pmin)) { this._drawEmpty(C, pw, H); return; }
      if (this.priceLine && this.sigIdx >= lo && this.sigIdx <= hi) {
        pmin = Math.min(pmin, this.priceLine); pmax = Math.max(pmax, this.priceLine);
      }
      const pad = (pmax - pmin) * 0.08 || pmax * 0.02 || 1;
      pmin -= pad * 1.6;   // 下方多留一點給訊號箭頭
      pmax += pad * 1.6;   // 上方也留空間（大盤圖的空方箭頭畫在 K 棒上方）
      const y = p => top + (pmax - p) / (pmax - pmin) * (priceH - top);
      const yv = v => volTop + volH - (vmax ? v / vmax * volH : 0);

      ctx.font = FONT;
      ctx.lineWidth = 1;

      // 價格格線
      const step = niceStep(pmax - pmin, Math.max(2, Math.round(priceH / 70)));
      ctx.fillStyle = C.text; ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
      const dec = Math.max(0, -Math.floor(Math.log10(step) + 1e-9));
      for (let p = Math.ceil(pmin / step) * step; p <= pmax; p += step) {
        const yy = Math.round(y(p)) + 0.5;
        if (yy < 6 || yy > priceH) continue;
        ctx.strokeStyle = C.grid; ctx.beginPath(); ctx.moveTo(0, yy); ctx.lineTo(pw, yy); ctx.stroke();
        ctx.fillText(p.toFixed(dec), pw + 8, yy);
      }

      // 日期格線（大盤圖不寫日期文字，只畫同樣位置的格線，和下方個股圖對齊）
      ctx.textAlign = 'center'; ctx.textBaseline = 'top';
      const minGap = 54, every = Math.max(1, Math.ceil(minGap / this.spacing));
      let lastX = -1e9, lastI = -1e9;
      for (let i = lo; i <= hi; i++) {
        const t = this.bars[i].t, prev = i > 0 ? this.bars[i - 1].t : null;
        const monthStart = !prev || prev.slice(0, 7) !== t.slice(0, 7);
        const xx = this.x(i);
        let label = null;
        if (monthStart && xx - lastX >= minGap * 0.8) {
          const m = +t.slice(5, 7);
          label = m === 1 ? t.slice(0, 4) : m + '月';
        } else if (!monthStart && i - lastI >= every && xx - lastX >= minGap) {
          let nearMonth = false;
          for (let j = i + 1; j <= Math.min(hi, i + Math.ceil(every / 2)); j++) {
            if (this.bars[j].t.slice(0, 7) !== t.slice(0, 7)) { nearMonth = true; break; }
          }
          if (!nearMonth) label = (+t.slice(8, 10)) + '日';
        }
        if (label && xx < 18) label = null;
        if (label) {
          ctx.strokeStyle = C.grid; ctx.beginPath();
          ctx.moveTo(Math.round(xx) + 0.5, 0); ctx.lineTo(Math.round(xx) + 0.5, H - AXIS_H); ctx.stroke();
          if (AXIS_H) {
            ctx.fillStyle = monthStart ? C.cross : C.text;
            ctx.font = (monthStart ? 'bold ' : '') + FONT;
            ctx.fillText(label, xx, H - AXIS_H + 6);
          }
          lastX = xx; lastI = i;
        }
      }
      ctx.font = FONT;

      ctx.save();
      ctx.beginPath(); ctx.rect(0, 0, pw, H - AXIS_H); ctx.clip();

      // 選取訊號日的直虛線（大盤圖用來對照個股的訊號日）
      if (this.vline != null && this.vline >= lo && this.vline <= hi) {
        const xx = Math.round(this.x(this.vline)) + 0.5;
        ctx.strokeStyle = C.signal; ctx.globalAlpha = 0.45; ctx.setLineDash([3, 4]);
        ctx.beginPath(); ctx.moveTo(xx, 0); ctx.lineTo(xx, H - AXIS_H); ctx.stroke();
        ctx.setLineDash([]); ctx.globalAlpha = 1;
      }

      // 成交量
      const bw = Math.max(1, this.spacing * 0.7);
      if (vol) {
        for (let i = lo; i <= hi; i++) {
          const b = this.bars[i];
          if (!ok(b)) continue;
          ctx.fillStyle = b.c >= b.o ? C.up : C.down;
          ctx.globalAlpha = 0.45;
          const yy = yv(b.v);
          ctx.fillRect(this.x(i) - bw / 2, yy, bw, volTop + volH - yy);
        }
        ctx.globalAlpha = 1;
      }

      // K 棒
      for (let i = lo; i <= hi; i++) {
        const b = this.bars[i];
        if (!ok(b)) continue;
        const up = b.c >= b.o, xx = Math.round(this.x(i)) + 0.5;
        ctx.strokeStyle = ctx.fillStyle = up ? C.up : C.down;
        ctx.beginPath(); ctx.moveTo(xx, y(b.h)); ctx.lineTo(xx, y(b.l)); ctx.stroke();
        const tp = y(Math.max(b.o, b.c)), bt = y(Math.min(b.o, b.c));
        ctx.fillRect(xx - bw / 2, tp, bw, Math.max(1, bt - tp));
      }

      // 均線
      ctx.globalAlpha = this.maAlpha;
      for (const k of [120, 60, 20, 10, 5]) {
        const arr = this.ma[k];
        ctx.strokeStyle = this.maColors[k]; ctx.lineWidth = this.maAlpha < 1 ? 1 : 1.3; ctx.beginPath();
        let started = false;
        for (let i = Math.max(0, lo - 1); i <= Math.min(n - 1, hi + 1); i++) {
          if (arr[i] == null) { started = false; continue; }
          const xx = this.x(i), yy = y(arr[i]);
          if (!started) { ctx.moveTo(xx, yy); started = true; } else ctx.lineTo(xx, yy);
        }
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
      ctx.lineWidth = 1;

      // 訊號收盤虛線
      if (this.priceLine) {
        const yy = Math.round(y(this.priceLine)) + 0.5;
        if (yy > 0 && yy < priceH) {
          ctx.strokeStyle = C.text; ctx.setLineDash([2, 3]);
          ctx.beginPath(); ctx.moveTo(0, yy); ctx.lineTo(pw, yy); ctx.stroke();
          ctx.setLineDash([]);
        }
      }

      // 標記形狀：dir=1 箭頭朝上（畫在 K 棒下方）、dir=-1 朝下（畫在 K 棒上方）
      const arrow = (xx, yy, dir) => {
        ctx.beginPath(); ctx.moveTo(xx, yy); ctx.lineTo(xx - 7, yy + 10 * dir); ctx.lineTo(xx - 2.5, yy + 10 * dir);
        ctx.lineTo(xx - 2.5, yy + 18 * dir); ctx.lineTo(xx + 2.5, yy + 18 * dir); ctx.lineTo(xx + 2.5, yy + 10 * dir);
        ctx.lineTo(xx + 7, yy + 10 * dir); ctx.closePath();
      };
      const tri = (xx, yy, dir) => {
        ctx.beginPath(); ctx.moveTo(xx, yy); ctx.lineTo(xx - 4, yy + 7 * dir); ctx.lineTo(xx + 4, yy + 7 * dir); ctx.closePath();
      };

      // 個股：其他訊號日（亮黃色小三角）、選取的訊號日（亮黃色箭頭）
      ctx.fillStyle = C.signal;
      for (const i of this.otherIdx) {
        if (i < lo || i > hi || i === this.sigIdx || !ok(this.bars[i])) continue;
        tri(this.x(i), y(this.bars[i].l) + 6, 1); ctx.fill();
      }
      if (this.sigIdx != null && this.sigIdx >= lo && this.sigIdx <= hi && ok(this.bars[this.sigIdx])) {
        const xx = this.x(this.sigIdx), yy = y(this.bars[this.sigIdx].l) + 6;
        ctx.fillStyle = C.signal;
        arrow(xx, yy, 1); ctx.fill();
        ctx.textAlign = 'center'; ctx.textBaseline = 'top';
        ctx.fillText('訊號', xx, yy + 21);
      }

      // 大盤：多方（亮黃，K 棒下方朝上）、空方（螢光綠＋深色外框，K 棒上方朝下）
      for (const m of this.marks) {
        if (m.i < lo || m.i > hi || !ok(this.bars[m.i])) continue;
        const b = this.bars[m.i], xx = this.x(m.i), bull = m.k[1] === 'u';
        const yy = bull ? y(b.l) + 6 : y(b.h) - 6;
        (m.k.endsWith('A') ? arrow : tri)(xx, yy, bull ? 1 : -1);
        ctx.fillStyle = bull ? C.signal : C.bear; ctx.fill();
        if (!bull) { ctx.strokeStyle = C.bearEdge; ctx.lineWidth = 1; ctx.stroke(); }
      }

      // 十字游標（自己的滑鼠：十字；另一張圖的滑鼠：只畫直線）
      let hover = null, vx = null;
      if (this.mouse && this.mouse.x < pw && this.mouse.y < H - AXIS_H) {
        hover = Math.min(hi, Math.max(lo, this.idxAt(this.mouse.x)));
        vx = hover;
      } else if (this.extHover != null && this.extHover >= lo && this.extHover <= hi) {
        vx = this.extHover;
      }
      if (vx != null) {
        const xx = Math.round(this.x(vx)) + 0.5;
        ctx.strokeStyle = C.cross; ctx.setLineDash([4, 4]); ctx.globalAlpha = 0.6;
        ctx.beginPath(); ctx.moveTo(xx, 0); ctx.lineTo(xx, H - AXIS_H);
        if (hover != null) { const yy = Math.round(this.mouse.y) + 0.5; ctx.moveTo(0, yy); ctx.lineTo(pw, yy); }
        ctx.stroke();
        ctx.setLineDash([]); ctx.globalAlpha = 1;
      }
      ctx.restore();

      // 右側價格標籤
      const dp = pmax >= 1000 ? 0 : 2;
      const tag = (p, bg, fg) => {
        const yy = y(p);
        if (yy < 0 || yy > priceH) return;
        ctx.fillStyle = bg; ctx.fillRect(pw + 1, yy - 9, AXIS_W - 2, 18);
        ctx.fillStyle = fg; ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
        ctx.fillText(p.toFixed(dp), pw + 6, yy);
      };
      let li = n - 1;
      while (li > 0 && !ok(this.bars[li])) li--;
      const last = this.bars[li];
      if (hi >= li && ok(last)) tag(last.c, last.c >= last.o ? C.up : C.down, '#fff');
      if (this.priceLine) tag(this.priceLine, C.accent, '#fff');
      if (hover != null) {
        const p = pmax - (this.mouse.y - top) / (priceH - top) * (pmax - pmin);
        if (this.mouse.y <= priceH) tag(p, C.cross, C.bg);
        if (AXIS_H) {
          const xx = this.x(hover), t = this.bars[hover].t;
          ctx.fillStyle = C.cross; ctx.fillRect(xx - 40, H - AXIS_H + 2, 80, 18);
          ctx.fillStyle = C.bg; ctx.textAlign = 'center'; ctx.textBaseline = 'top';
          ctx.fillText(t, xx, H - AXIS_H + 5);
        }
      }
      if (this.opts.onHover && hover !== this._lastHover) {
        this._lastHover = hover;
        this.opts.onHover(hover);
      }
    }

    _drawEmpty(C, pw, H) {
      const ctx = this.ctx;
      ctx.fillStyle = C.text; ctx.font = FONT; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText('這段期間沒有資料', pw / 2, H / 2);
    }
  }

  // RS 區塊：RS 評級（1～99，右側刻度）＋ RS 線（個股 ÷ 大盤，自動縮放、不標刻度）
  // 沿用 KChart 的縮放、平移、十字線與連動，只換畫法。
  class RSChart extends KChart {
    setData(d) {
      // d: {bars（只用日期與長度）, rs:[1～99 或 null], line:[數值或 null], nh:[是否創新高], dist:[RS 線離一年高點多遠，0～−1 或 null], from, view}
      Object.assign(this, { bars: d.bars, rs: d.rs, line: d.line, nh: d.nh || [], dist: d.dist || [], vline: d.vline ?? null, from: d.from || 0 });
      if (d.view && d.view.spacing != null) this.setView(d.view.spacing, d.view.right);
      else this.resetView();
    }

    _draw() {
      const ctx = this.ctx, W = this.w, H = this.h, n = this.bars.length;
      ctx.clearRect(0, 0, W, H);
      if (!n || this.spacing == null) return;
      const C = this.colors(), pw = this.plotW(), top = this.opts.topPad, bot = H - 6;
      const s = getComputedStyle(this.el), css = k => s.getPropertyValue(k).trim();
      const cRS = css('--rs'), cRSdim = css('--rs-dim'), cLine = css('--rsline'), cMid = css('--rsline-mid'), cFar = css('--rsline-far');
      const lo = Math.max(0, Math.ceil(this.right - pw / this.spacing)), hi = Math.min(n - 1, Math.floor(this.right));
      if (hi < lo) return;
      const y = v => top + (99 - v) / 98 * (bot - top);
      ctx.font = FONT; ctx.lineWidth = 1;

      // 80～99 淡色底、70/80/90 參考線
      ctx.fillStyle = C.accent; ctx.globalAlpha = 0.07;
      ctx.fillRect(0, y(99), pw, y(80) - y(99));
      ctx.globalAlpha = 1;
      ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
      for (const v of [1, 50, 70, 80, 90, 99]) {
        const yy = Math.round(y(v)) + 0.5;
        ctx.strokeStyle = C.grid;
        if (v >= 70 && v <= 90) { ctx.setLineDash([3, 3]); ctx.strokeStyle = C.text; ctx.globalAlpha = 0.5; }
        ctx.beginPath(); ctx.moveTo(0, yy); ctx.lineTo(pw, yy); ctx.stroke();
        ctx.setLineDash([]); ctx.globalAlpha = 1;
        ctx.fillStyle = C.text; ctx.fillText(String(v), pw + 8, yy);
      }

      ctx.save();
      ctx.beginPath(); ctx.rect(0, 0, pw, H); ctx.clip();
      // 一段一段畫，每段用「這段終點那天」的狀態決定顏色和粗細；顏色相同的連續段合成一筆
      const path = (arr, yf, style) => {
        let cur = null;
        ctx.lineJoin = 'round'; ctx.lineCap = 'round';
        for (let i = Math.max(1, lo); i <= Math.min(n - 1, hi + 1); i++) {
          if (arr[i] == null || arr[i - 1] == null) { if (cur) ctx.stroke(); cur = null; continue; }
          const [c, w] = style(i), key = c + w;
          if (key !== cur) {
            if (cur) ctx.stroke();
            ctx.strokeStyle = c; ctx.lineWidth = w; ctx.beginPath(); ctx.moveTo(this.x(i - 1), yf(arr[i - 1])); cur = key;
          }
          ctx.lineTo(this.x(i), yf(arr[i]));
        }
        if (cur) ctx.stroke();
        ctx.lineJoin = 'miter'; ctx.lineCap = 'butt';
      };
      // 訊號日的直虛線（和大盤圖相同）
      if (this.vline != null && this.vline >= lo && this.vline <= hi) {
        const xx = Math.round(this.x(this.vline)) + 0.5;
        ctx.strokeStyle = css('--signal'); ctx.globalAlpha = 0.55; ctx.setLineDash([3, 4]);
        ctx.beginPath(); ctx.moveTo(xx, top); ctx.lineTo(xx, H); ctx.stroke(); ctx.setLineDash([]); ctx.globalAlpha = 1;
      }
      // RS 線（依畫面上看得到的範圍自動縮放）
      let lmin = Infinity, lmax = -Infinity;
      for (let i = lo; i <= hi; i++) {
        const v = this.line[i];
        if (v != null) { if (v < lmin) lmin = v; if (v > lmax) lmax = v; }
      }
      if (isFinite(lmin)) {
        const pad = (lmax - lmin) * 0.08 || lmax * 0.02 || 1;
        const a = lmin - pad, b = lmax + pad;
        const yl = v => top + (b - v) / (b - a) * (bot - top);
        path(this.line, yl, i => {
          const d = this.dist[i];
          return d == null || d < -0.2 ? [cFar, 1.2] : d < -0.1 ? [cMid, 1.3] : [cLine, 2.2];
        });
        ctx.fillStyle = cLine;
        for (let i = lo; i <= hi; i++) {
          if (!this.nh[i] || this.line[i] == null) continue;
          ctx.beginPath(); ctx.arc(this.x(i), yl(this.line[i]), 2.6, 0, Math.PI * 2); ctx.fill();
        }
      }
      // RS 評級
      path(this.rs, y, i => this.rs[i] >= 90 ? [cRS, 3.4] : [cRSdim, 1.6]);
      ctx.lineWidth = 1;

      // 十字線
      let hover = null, vx = null;
      if (this.mouse && this.mouse.x < pw) { hover = Math.min(hi, Math.max(lo, this.idxAt(this.mouse.x))); vx = hover; }
      else if (this.extHover != null && this.extHover >= lo && this.extHover <= hi) vx = this.extHover;
      if (vx != null) {
        const xx = Math.round(this.x(vx)) + 0.5;
        ctx.strokeStyle = C.cross; ctx.setLineDash([4, 4]); ctx.globalAlpha = 0.6;
        ctx.beginPath(); ctx.moveTo(xx, 0); ctx.lineTo(xx, H);
        if (hover != null) { const yy = Math.round(this.mouse.y) + 0.5; ctx.moveTo(0, yy); ctx.lineTo(pw, yy); }
        ctx.stroke(); ctx.setLineDash([]); ctx.globalAlpha = 1;
      }
      ctx.restore();

      // 最新評級標籤
      let li = n - 1;
      while (li > 0 && this.rs[li] == null) li--;
      if (this.rs[li] != null && hi >= li) {
        const yy = y(this.rs[li]);
        ctx.fillStyle = cRS; ctx.fillRect(pw + 1, yy - 9, AXIS_W - 2, 18);
        ctx.fillStyle = '#fff'; ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
        ctx.fillText(String(this.rs[li]), pw + 6, yy);
      }
      if (this.opts.onHover && hover !== this._lastHover) {
        this._lastHover = hover;
        this.opts.onHover(hover);
      }
    }
  }

  window.KChart = KChart;
  window.RSChart = RSChart;
})();
