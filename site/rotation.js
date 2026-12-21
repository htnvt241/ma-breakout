// 產業輪動圖：讀 data/rot.json（族群指數、成交金額、量增家數，每天由 scripts/rotation.py 產生），
// 在網頁上即時計算相對強弱、動能（可切換比較對象、計算週期），畫成蝌蚪圖＋排行表。
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const MOMP = { 20: 5, 60: 15, 120: 30, 240: 60 };   // 動能回看天數
  const Q = { lead: '領先', weak: '轉弱', lag: '落後', impr: '改善' };
  const QORDER = ['lead', 'impr', 'lag', 'weak'];

  let D = null, L = 0, NAMES = {}, CHECK = null;
  const S = {
    bench: 'ew', period: 120, replay: 20, tail: 10, show: 'rs', N: 20, vr: 1.5, vu: 33, labels: true, fx: 'comet',
    pick: new Set(), pos: 0, playing: false, speed: 1, sel: null, sort: { key: 'x', dir: -1 }, open: new Set(),
  };
  const SAVE = ['bench', 'period', 'replay', 'tail', 'show', 'N', 'vr', 'vu', 'labels', 'speed', 'fx'];
  try {
    const sv = JSON.parse(localStorage.getItem('rot_settings') || '{}');
    // 設定版本 2（2026-12-21）：回測後預設改成 120 日週期、相對強弱前 20 名；舊版存的週期、顯示方式、N 不沿用
    const keep = sv.ver === 2 ? SAVE : SAVE.filter(k => !['period', 'show', 'N'].includes(k));
    for (const k of keep) if (k in sv) S[k] = sv[k];
    if (Array.isArray(sv.pick)) S.pick = new Set(sv.pick);
  } catch (e) {}
  function save() {
    try {
      const o = {}; for (const k of SAVE) o[k] = S[k];
      o.pick = [...S.pick]; o.ver = 2;
      localStorage.setItem('rot_settings', JSON.stringify(o));
    } catch (e) {}
  }

  // ---------- 計算 ----------
  const ymd = n => `${String(n).slice(0, 4)}-${String(n).slice(4, 6)}-${String(n).slice(6, 8)}`;
  function ema(a, n) {
    const k = 2 / (n + 1), out = new Float64Array(a.length);
    out[0] = a[0];
    for (let i = 1; i < a.length; i++) out[i] = a[i] * k + out[i - 1] * (1 - k);
    return out;
  }
  // 滾動標準分數：center=true → 100 + (a − 過去 n 日平均) ÷ 過去 n 日標準差；center=false → 100 + a ÷ 標準差
  function rollZ(a, n, center) {
    const L = a.length, out = new Float64Array(L).fill(NaN);
    for (let i = n - 1; i < L; i++) {
      let s = 0, ok = true;
      for (let j = i - n + 1; j <= i; j++) { if (!isFinite(a[j])) { ok = false; break; } s += a[j]; }
      if (!ok) continue;
      const m = s / n; let ss = 0;
      for (let j = i - n + 1; j <= i; j++) ss += (a[j] - m) * (a[j] - m);
      const sd = Math.sqrt(ss / (n - 1));
      out[i] = sd > 0 ? 100 + (center ? a[i] - m : a[i]) / sd : 100;
    }
    return out;
  }
  const cache = {};
  function rrg(t, bench = S.bench, period = S.period) {
    const key = `${bench}|${period}|${t.code}`;
    if (cache[key]) return cache[key];
    const b = D.bench[bench], n = period, m = MOMP[n];
    const rs = t.idx.map((v, i) => v / b[i]);
    const x = rollZ(ema(rs, n), n, true);
    const chg = new Float64Array(L).fill(NaN);
    for (let i = m; i < L; i++) if (isFinite(x[i]) && isFinite(x[i - m])) chg[i] = x[i] - x[i - m];
    const y = rollZ(chg, n, false);
    return (cache[key] = { x, y });
  }
  // 120 日強度排名：一律用 120 日週期、全市場等權平均比，和左側設定無關（回測有效的指標）
  const RANK_TOP = 20;
  const rankCache = {};
  function rank120(i) {
    if (rankCache[i]) return rankCache[i];
    const b = D.bench.ew, v = [];
    for (const t of D.themes) {
      if (!(t.n[i] > 0)) continue;
      const x = rrg(t, 'ew', 120).x[i];
      if (isFinite(x)) v.push([x, t.code]);
    }
    v.sort((a, b2) => b2[0] - a[0]);
    const m = new Map(v.map((a, k) => [a[1], k + 1]));
    return (rankCache[i] = { m, total: v.length });
  }
  const quad = (x, y) => x >= 100 ? (y >= 100 ? 'lead' : 'weak') : (y >= 100 ? 'impr' : 'lag');
  function avg(a, i, k) {
    if (i - k + 1 < 0) return NaN;
    let s = 0; for (let j = i - k + 1; j <= i; j++) s += a[j];
    return s / k;
  }
  function stats(t, i) {
    const g = rrg(t), x = g.x[i], y = g.y[i];
    const vs = D.vol.short, vl = D.vol.long;
    const a5 = avg(t.amt, i, vs), a60 = avg(t.amt, i, vl), a20 = avg(t.amt, i, 20);
    const vr = a60 > 0 ? a5 / a60 : NaN;
    const ret = k => i - k >= 0 ? t.idx[i] / t.idx[i - k] - 1 : NaN;
    const vu = t.vu[i], nn = t.n[i];
    const hot = (isFinite(vr) && vr >= S.vr) || (nn > 0 && vu >= 1 && vu / nn * 100 >= S.vu);
    let star = false;
    if (isFinite(x) && x >= 100 && y >= 100 && i - 11 >= 0 && isFinite(g.x[i - 11]) && g.x[i - 11] < 100) star = true;
    // 尾巴期間的軌跡：近期變化（相對強弱）、朝右上速度、直線度（算法同 mofi 排行表）
    const tw = [];
    for (let j = Math.max(0, i - S.tail + 1); j <= i; j++) if (isFinite(g.x[j]) && isFinite(g.y[j])) tw.push([g.x[j], g.y[j]]);
    let delta = NaN, speed = NaN, ang = NaN, straight = NaN;
    if (tw.length > 1) {
      const dx = x - tw[0][0], dy = y - tw[0][1];
      delta = dx;
      speed = (dx + dy) / Math.SQRT2 / (tw.length - 1);
      if (dx || dy) ang = Math.atan2(dy, dx) * 180 / Math.PI;
      let path = 0;
      for (let k = 1; k < tw.length; k++) path += Math.hypot(tw[k][0] - tw[k - 1][0], tw[k][1] - tw[k - 1][1]);
      straight = path > 0 ? Math.hypot(dx, dy) / path : NaN;
    }
    const dist = Math.hypot(x - 100, y - 100);
    const rk0 = rank120(i), rk = rk0.m.get(t.code) ?? NaN;
    return { rk, rkN: rk0.total, top: rk <= RANK_TOP, x, y, q: isFinite(x) && isFinite(y) ? quad(x, y) : null, vr, a20, r1: ret(1), r5: ret(5), r20: ret(20), vu, nn, hot, star, dist, delta, speed, ang, straight };
  }
  const startIdx = () => Math.max(0, L - S.replay);

  // 要顯示哪些主題：用最新一天決定，回放時固定
  function shown() {
    const last = L - 1;
    let list = D.themes.filter(t => t.n[last] > 0 && isFinite(rrg(t).x[last]) && isFinite(rrg(t).y[last]));
    if (S.show === 'pick') return list.filter(t => S.pick.has(t.code));
    if (S.show === 'amt') return list.map(t => [t, avg(t.amt, last, 20)]).sort((a, b) => b[1] - a[1]).slice(0, S.N).map(a => a[0]);
    if (S.show === 'rk') { const rk = rank120(last).m; return list.filter(t => rk.has(t.code)).sort((a, b) => rk.get(a.code) - rk.get(b.code)).slice(0, S.N); }
    if (S.show === 'rs') return list.map(t => [t, rrg(t).x[last]]).sort((a, b) => b[1] - a[1]).slice(0, S.N).map(a => a[0]);
    return list;
  }

  // ---------- 畫圖 ----------
  const cv = $('cv'), out = cv.getContext('2d');
  const base = document.createElement('canvas'), ctx = base.getContext('2d');   // 不動的部分先畫在這裡，再加上水波動畫
  let heads = [];   // 滑鼠判斷用：{t, px, py, r}
  let ripples = [], rafId = 0;     // ★剛轉強的頭：外圍一圈一圈往外擴散的水波
  function blit(now) {
    const dpr = window.devicePixelRatio || 1;
    out.setTransform(1, 0, 0, 1, 0, 0);
    out.clearRect(0, 0, cv.width, cv.height);
    out.drawImage(base, 0, 0);
    if (!ripples.length) return;
    out.setTransform(dpr, 0, 0, dpr, 0, 0);
    const t = (now || performance.now()) / 1600;
    for (const w of ripples) {
      out.globalAlpha = w.dim ? 0.25 : 1;
      out.strokeStyle = w.col; out.lineWidth = 1.2;
      out.beginPath(); out.arc(w.px, w.py, w.r + 3, 0, Math.PI * 2); out.stroke();     // 固定的一圈
      for (let k = 0; k < 2; k++) {
        const p = (t + k / 2 + w.seed) % 1;                    // 0 → 1：從頭往外擴散
        out.globalAlpha = (w.dim ? 0.25 : 1) * Math.pow(1 - p, 1.6) * 0.9;
        out.lineWidth = 0.8 + 1.8 * (1 - p);
        out.beginPath(); out.arc(w.px, w.py, w.r + 3 + p * (w.r * 1.1 + 16), 0, Math.PI * 2); out.stroke();
      }
    }
    out.globalAlpha = 1;
  }
  function animate(now) {
    blit(now);
    rafId = ripples.length ? requestAnimationFrame(animate) : 0;
  }
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  // 圖的大小：正方形，寬度不超過欄寬，高度讓圖和下方圖例剛好在第一個畫面內
  function fit() {
    const w = $('cwrap'), par = w.parentElement;
    const top = w.getBoundingClientRect().top + window.scrollY;
    const avail = window.innerHeight - top - 40;
    const cs = getComputedStyle(par), inner = par.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    const big = window.matchMedia('(min-width: 1900px)').matches;
    const h = Math.max(360, avail);
    w.style.height = `${h}px`;
    if (big) {
      // 寬螢幕：圖和排行表並排，圖的寬度讓出排行表需要的寬度（表格不用左右捲動）
      const need = ($('rt').scrollWidth || 1100) + 40;
      const room = window.innerWidth - 268 - 14 * 2 - 40 - 24 - need;
      w.style.width = `${Math.round(Math.max(720, Math.min(h * 1.2, room)))}px`;
    } else w.style.width = `${Math.max(320, Math.min(inner, h * 1.8))}px`;
  }
  function draw() {
    if (!D) return;
    const W = cv.clientWidth, H = cv.clientHeight, dpr = window.devicePixelRatio || 1;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
    if (base.width !== cv.width || base.height !== cv.height) { base.width = cv.width; base.height = cv.height; }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const dark = document.documentElement.dataset.theme !== 'light';
    ctx.clearRect(0, 0, W, H);
    const C = { text: css('--text'), muted: css('--muted'), grid: css('--grid'), border: css('--border'), glow: css('--glow'), panel: css('--panel') };
    const QC = { lead: css('--q-lead'), weak: css('--q-weak'), lag: css('--q-lag'), impr: css('--q-impr') };
    const QB = { lead: css('--q-lead-bg'), weak: css('--q-weak-bg'), lag: css('--q-lag-bg'), impr: css('--q-impr-bg') };
    const list = shown(), pos = S.pos, s0 = Math.max(0, startIdx() - S.tail);

    // 座標範圍：整個回放期間（含尾巴）都放得下，回放時不會跳動
    let h = 1.5;
    for (const t of list) {
      const g = rrg(t);
      for (let i = s0; i < L; i++) {
        if (isFinite(g.x[i])) h = Math.max(h, Math.abs(g.x[i] - 100));
        if (isFinite(g.y[i])) h = Math.max(h, Math.abs(g.y[i] - 100));
      }
    }
    h = Math.ceil(h * 1.06 * 2) / 2;
    const ml = 46, mr = 14, mt = 14, mb = 40, pw = W - ml - mr, ph = H - mt - mb;
    const X = v => ml + (v - (100 - h)) / (2 * h) * pw, Y = v => mt + ((100 + h) - v) / (2 * h) * ph;
    const cx = X(100), cy = Y(100);

    // 四個象限底色與名稱
    ctx.fillStyle = QB.impr; ctx.fillRect(ml, mt, cx - ml, cy - mt);
    ctx.fillStyle = QB.lead; ctx.fillRect(cx, mt, ml + pw - cx, cy - mt);
    ctx.fillStyle = QB.lag; ctx.fillRect(ml, cy, cx - ml, mt + ph - cy);
    ctx.fillStyle = QB.weak; ctx.fillRect(cx, cy, ml + pw - cx, mt + ph - cy);
    const big = Math.max(18, Math.min(W, H) * 0.07);
    ctx.textBaseline = 'middle'; ctx.textAlign = 'center';
    ctx.font = `700 ${big}px sans-serif`; ctx.globalAlpha = 0.10;
    [['impr', (ml + cx) / 2, (mt + cy) / 2], ['lead', (cx + ml + pw) / 2, (mt + cy) / 2], ['lag', (ml + cx) / 2, (cy + mt + ph) / 2], ['weak', (cx + ml + pw) / 2, (cy + mt + ph) / 2]]
      .forEach(([q, x, y]) => { ctx.fillStyle = QC[q]; ctx.fillText(Q[q], x, y); });
    ctx.globalAlpha = 1;
    ctx.font = '600 13px sans-serif'; ctx.textBaseline = 'top';
    ctx.fillStyle = QC.impr; ctx.textAlign = 'left'; ctx.fillText('改善  比大盤弱、但在轉強', ml + 8, mt + 6);
    ctx.fillStyle = QC.lead; ctx.textAlign = 'right'; ctx.fillText('領先  比大盤強、還在加強', ml + pw - 8, mt + 6);
    ctx.textBaseline = 'bottom';
    ctx.fillStyle = QC.lag; ctx.textAlign = 'left'; ctx.fillText('落後  比大盤弱、還在變弱', ml + 8, mt + ph - 6);
    ctx.fillStyle = QC.weak; ctx.textAlign = 'right'; ctx.fillText('轉弱  比大盤強、但在降溫', ml + pw - 8, mt + ph - 6);

    // 格線、刻度
    const step = h > 6 ? 2 : h > 3 ? 1 : 0.5;
    ctx.strokeStyle = C.grid; ctx.lineWidth = 1; ctx.fillStyle = C.muted; ctx.font = '11px ' + css('--mono');
    for (let v = 100 - Math.floor(h / step) * step; v <= 100 + h + 1e-9; v += step) {
      ctx.beginPath(); ctx.moveTo(X(v), mt); ctx.lineTo(X(v), mt + ph); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(ml, Y(v)); ctx.lineTo(ml + pw, Y(v)); ctx.stroke();
      const lab = Number.isInteger(v) ? String(v) : v.toFixed(1);
      ctx.textAlign = 'center'; ctx.textBaseline = 'top'; ctx.fillText(lab, X(v), mt + ph + 4);
      ctx.textAlign = 'right'; ctx.textBaseline = 'middle'; ctx.fillText(lab, ml - 5, Y(v));
    }
    ctx.strokeStyle = C.muted; ctx.setLineDash([5, 4]);
    ctx.beginPath(); ctx.moveTo(cx, mt); ctx.lineTo(cx, mt + ph); ctx.moveTo(ml, cy); ctx.lineTo(ml + pw, cy); ctx.stroke();
    ctx.setLineDash([]);
    ctx.strokeStyle = C.border; ctx.strokeRect(ml + .5, mt + .5, pw - 1, ph - 1);
    ctx.fillStyle = C.muted; ctx.font = '12.5px sans-serif'; ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    ctx.fillText('相對強弱 →（＞100 比大盤強）', ml + pw / 2, mt + ph + 20);
    ctx.save(); ctx.translate(13, mt + ph / 2); ctx.rotate(-Math.PI / 2); ctx.textBaseline = 'middle';
    ctx.fillText('動能 →（＞100 正在變強）', 0, 0); ctx.restore();
    // 日期浮水印
    ctx.globalAlpha = 0.22; ctx.fillStyle = C.text; ctx.font = `600 ${Math.max(16, big * 0.55)}px ${css('--mono')}`;
    ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    ctx.fillText(ymd(D.dates[pos]) + (S.playing ? ' ・ 回放中' : pos < L - 1 ? ' ・ 停在這天' : ''), ml + pw / 2, mt + 26);
    ctx.globalAlpha = 1;

    // 蝌蚪：頭的大小＝近 20 日平均成交金額（以最新一天、顯示中的主題最大值為基準）
    let amax = 1;
    for (const t of list) amax = Math.max(amax, avg(t.amt, L - 1, 20) || 0);
    const scale = Math.min(W, H) / 900;
    heads = []; ripples = [];
    const items = list.map(t => ({ t, st: stats(t, pos) })).filter(o => o.st.q);
    // 選取的主題最後畫（在最上層）
    items.sort((a, b) => (a.t.code === S.sel) - (b.t.code === S.sel));
    const boxes = [];
    for (const { t, st } of items) {
      const g = rrg(t), col = QC[st.q];
      const dim = S.sel && S.sel !== t.code;
      ctx.globalAlpha = dim ? 0.22 : 1;
      const [px, py] = [X(st.x), Y(st.y)];
      const r = (4 + 16 * Math.sqrt(Math.max(0, st.a20 || 0) / amax)) * Math.max(0.7, scale);
      const pts = [];
      for (let i = Math.max(0, pos - S.tail + 1); i <= pos; i++) if (isFinite(g.x[i]) && isFinite(g.y[i])) pts.push([X(g.x[i]), Y(g.y[i])]);
      if (S.fx === 'comet' && pts.length > 1) {
        // 彗星尾巴：沿著軌跡畫一串光點，越靠近頭越大越亮，越舊越細越淡
        let total = 0; const segs = [];
        for (let k = 1; k < pts.length; k++) { const len = Math.hypot(pts[k][0] - pts[k - 1][0], pts[k][1] - pts[k - 1][1]); segs.push(len); total += len; }
        const stepPx = Math.max(1.5, r / 4);
        let acc = 0;
        if (dark) ctx.globalCompositeOperation = 'lighter';
        ctx.fillStyle = col;
        for (let k = 1; k < pts.length; k++) {
          const n = Math.max(1, Math.ceil(segs[k - 1] / stepPx));
          for (let j = 0; j < n; j++) {
            const u = j / n, f = total > 0 ? (acc + segs[k - 1] * u) / total : 1;
            const qx = pts[k - 1][0] + (pts[k][0] - pts[k - 1][0]) * u, qy = pts[k - 1][1] + (pts[k][1] - pts[k - 1][1]) * u;
            ctx.globalAlpha = (dim ? 0.2 : 1) * (dark ? 0.04 + 0.16 * f : 0.05 + 0.22 * f);
            ctx.beginPath(); ctx.arc(qx, qy, Math.max(0.9, r * 0.85 * Math.pow(f, 1.2)), 0, Math.PI * 2); ctx.fill();
          }
          acc += segs[k - 1];
        }
        ctx.globalCompositeOperation = 'source-over';
        // 中心一條細亮線，讓軌跡看得清楚
        for (let k = 1; k < pts.length; k++) {
          const f = k / (pts.length - 1);
          ctx.strokeStyle = col; ctx.globalAlpha = (dim ? 0.2 : 1) * (0.2 + 0.6 * f); ctx.lineWidth = 0.8 + 1.4 * f;
          ctx.beginPath(); ctx.moveTo(pts[k - 1][0], pts[k - 1][1]); ctx.lineTo(pts[k][0], pts[k][1]); ctx.stroke();
        }
      } else {
        // 一般尾巴（越舊越淡越細）
        for (let k = 1; k < pts.length; k++) {
          const f = k / (pts.length - 1 || 1);
          ctx.strokeStyle = col; ctx.globalAlpha = (dim ? 0.22 : 1) * (0.15 + 0.75 * f);
          ctx.lineWidth = (1 + 3 * f) * Math.max(0.8, scale);
          ctx.beginPath(); ctx.moveTo(pts[k - 1][0], pts[k - 1][1]); ctx.lineTo(pts[k][0], pts[k][1]); ctx.stroke();
        }
      }
      ctx.globalAlpha = dim ? 0.22 : 1;
      if (st.hot) {
        ctx.strokeStyle = C.glow; ctx.lineWidth = 2.5; ctx.shadowColor = C.glow; ctx.shadowBlur = 10;
        ctx.beginPath(); ctx.arc(px, py, r + 3.5, 0, Math.PI * 2); ctx.stroke(); ctx.shadowBlur = 0;
      }
      // 頭：同色光暈
      if (S.fx === 'comet') { ctx.shadowColor = col; ctx.shadowBlur = dark ? 16 : 8; }
      ctx.fillStyle = col; ctx.beginPath(); ctx.arc(px, py, r, 0, Math.PI * 2); ctx.fill();
      ctx.shadowBlur = 0;
      ctx.strokeStyle = C.panel; ctx.lineWidth = 1; ctx.stroke();
      if (st.star) ripples.push({ px, py, r: st.hot ? r + 4 : r, col, dim, seed: (parseInt(t.code.slice(1), 10) % 7) / 7 });
      heads.push({ t, st, px, py, r, pts, col, dim });
      if (S.labels || S.sel === t.code) {
        const txt = `${st.top ? '◆' : ''}${t.name}(${st.nn})${st.star ? ' ★' : ''}`;
        ctx.font = `${S.sel === t.code ? 700 : 600} ${Math.round(12.5 * Math.max(0.9, scale))}px sans-serif`;
        const tw = ctx.measureText(txt).width, th = 15;
        const cand = [[px + r + 4, py - th / 2], [px - r - 4 - tw, py - th / 2], [px - tw / 2, py - r - 3 - th], [px - tw / 2, py + r + 3]];
        let spot = cand.find(([x, y]) => x >= ml && x + tw <= ml + pw && y >= mt && y + th <= mt + ph &&
          !boxes.some(b => x < b[0] + b[2] && x + tw > b[0] && y < b[1] + b[3] && y + th > b[1]));
        if (!spot && S.sel === t.code) spot = cand[0];
        if (spot) {
          boxes.push([spot[0], spot[1], tw, th]);
          ctx.textAlign = 'left'; ctx.textBaseline = 'top';
          ctx.lineWidth = 3; ctx.strokeStyle = C.panel; ctx.strokeText(txt, spot[0], spot[1] + 1);
          ctx.fillStyle = st.top ? css('--hl') : col; ctx.fillText(txt, spot[0], spot[1] + 1);
        }
      }
      ctx.globalAlpha = 1;
    }
    // 象限統計
    const cnt = { lead: 0, impr: 0, lag: 0, weak: 0 };
    items.forEach(o => cnt[o.st.q]++);
    $('qLegend').innerHTML = QORDER.map(q => `<span><i style="background:${QC[q]}"></i>${Q[q]} ${cnt[q]}</span>`).join('') +
      `<span><i style="background:transparent;border:2px solid ${C.glow}"></i>量放大</span>` +
      `<span style="color:${css('--hl')}">◆＝120 日強度前 ${RANK_TOP} 名（回測有效）</span>` +
      `<span><i style="background:transparent;border:1.5px dashed ${C.muted}"></i>水波＝★剛轉強（僅提示，回測沒有預測力）</span><span class="muted">頭越大＝近 20 日成交金額越多</span>`;
    if (ripples.length && !rafId) rafId = requestAnimationFrame(animate);
    else blit();
  }

  // ---------- 排行表 ----------
  const pct = (v, d = 1) => isFinite(v) ? `${v >= 0 ? '+' : ''}${(v * 100).toFixed(d)}%` : '—';
  const cls = v => !isFinite(v) || v === 0 ? '' : v > 0 ? 'up' : 'down';
  const COLS = [
    { k: 'name', t: '主題（檔數）', l: true }, { k: 'rk', t: '120日排名' }, { k: 'q', t: '階段', l: true }, { k: 'x', t: '相對強弱' }, { k: 'y', t: '動能' },
    { k: 'dist', t: '距中心' }, { k: 'delta', t: '近期變化' }, { k: 'speed', t: '朝右上速度' }, { k: 'straight', t: '直線度' }, { k: 'sig', t: '訊號' },
    { k: 'r1', t: '當日' }, { k: 'r5', t: '5日' }, { k: 'r20', t: '20日' }, { k: 'vr', t: '族群量比' }, { k: 'vus', t: '量增家數' },
    { k: 'a20', t: '20日均成交(億)' }, { k: 'mem', t: '成份', l: true, ns: true },
  ];
  function table() {
    const list = shown(), pos = S.pos;
    const rows = list.map(t => { const st = stats(t, pos); return { t, st, name: t.name, rk: st.rk, q: st.q ? QORDER.indexOf(st.q) : 9, x: st.x, y: st.y, r1: st.r1, r5: st.r5, r20: st.r20, vr: st.vr, vus: st.nn ? st.vu / st.nn : -1, a20: st.a20, dist: st.dist, delta: st.delta, speed: st.speed, straight: st.straight, sig: st.star ? 1 : 0 }; });
    const { key, dir } = S.sort;
    rows.sort((a, b) => {
      const va = a[key], vb = b[key];
      if (typeof va === 'string') return dir * va.localeCompare(vb, 'zh-Hant');
      if (key === 'rk') return dir * ((isFinite(va) ? va : 1e9) - (isFinite(vb) ? vb : 1e9));
      return dir * ((isFinite(va) ? va : -1e9) - (isFinite(vb) ? vb : -1e9));
    });
    $('rth').innerHTML = COLS.map(c => `<th class="${c.l ? 'l' : ''}" data-k="${c.ns ? '' : c.k}">${c.t}<span class="ar">${key === c.k ? (dir > 0 ? '▲' : '▼') : ''}</span></th>`).join('');
    const QC = { lead: 'var(--q-lead)', weak: 'var(--q-weak)', lag: 'var(--q-lag)', impr: 'var(--q-impr)' };
    let h = '';
    for (const r of rows) {
      const st = r.st, t = r.t;
      const qtag = st.q ? `<span class="qtag" style="color:${QC[st.q]};border:1px solid ${QC[st.q]}">${Q[st.q]}</span>` : '—';
      const vrh = isFinite(st.vr) ? `<span class="${st.vr >= S.vr ? 'hot' : ''}">${st.vr.toFixed(2)}</span>` : '—';
      const vuh = st.nn ? `<span class="${st.vu >= 1 && st.vu / st.nn * 100 >= S.vu ? 'hot' : ''}">${st.vu}/${st.nn}</span>` : '—';
      const f2 = v => isFinite(v) ? v.toFixed(2) : '—';
      const sgn = (v, d) => isFinite(v) ? `${v > 0 ? '+' : ''}${v.toFixed(d)}` : '—';
      const arrow = isFinite(st.ang) ? ['→', '↗', '↑', '↖', '←', '↙', '↓', '↘'][((Math.round(st.ang / 45) % 8) + 8) % 8] : '';
      h += `<tr class="main ${S.sel === t.code ? 'sel' : ''}${st.star ? ' sigrow' : ''}" data-c="${t.code}"><td class="l">${st.top ? '<span class="hlt">◆</span> ' : ''}${t.name}<span class="muted">（${st.nn}）</span></td>` +
        `<td class="${st.top ? 'hlt' : ''}">${isFinite(st.rk) ? st.rk : '—'}</td>` +
        `<td class="l">${qtag}</td><td>${f2(st.x)}</td><td>${f2(st.y)}</td>` +
        `<td>${f2(st.dist)}</td><td class="${st.delta > 0 ? 'pos' : st.delta < 0 ? 'neg' : ''}">${sgn(st.delta, 2)}</td>` +
        `<td class="${st.speed > 0 ? 'pos' : st.speed < 0 ? 'neg' : ''}">${sgn(st.speed, 3)} <span class="muted">${arrow}</span></td>` +
        `<td class="${st.straight >= 0.8 ? 'pos' : ''}">${f2(st.straight)}</td>` +
        `<td class="l">${st.star ? '<span class="star">★ 轉強</span>' : ''}</td>` +
        `<td class="${cls(st.r1)}">${pct(st.r1, 2)}</td><td class="${cls(st.r5)}">${pct(st.r5)}</td><td class="${cls(st.r20)}">${pct(st.r20)}</td>` +
        `<td>${vrh}</td><td>${vuh}</td><td>${isFinite(st.a20) ? (st.a20 / 100).toFixed(1) : '—'}</td>` +
        `<td class="l"><button class="mem" data-m="${t.code}">${S.open.has(t.code) ? '收起' : '成份'}</button></td></tr>`;
      if (S.open.has(t.code)) h += `<tr class="sub"><td colspan="${COLS.length}" id="sub_${t.code}">${memHTML(t)}</td></tr>`;
    }
    $('rtb').innerHTML = h || `<tr><td class="l" colspan="${COLS.length}">沒有符合的主題${S.show === 'pick' ? '（請到「主題清單」勾選）' : ''}</td></tr>`;
    const ns = rows.filter(r => r.sig).length;
    const nt = rows.filter(r => r.st.top).length;
    $('tCount').innerHTML = `${rows.length} 個主題・${ymd(D.dates[pos])}・<span class="hlt">◆ 120 日強度前 ${RANK_TOP} 名 ${nt} 個</span>${ns ? `・<span class="star">★ ${ns} 個剛轉強</span>` : ''}`;
  }

  // 成分股：點「成份」時才讀各股 K 線檔（data/px/代號.json）
  const PX = {};
  function loadPx(code) {
    if (PX[code]) return PX[code];
    return (PX[code] = fetch(`data/px/${code}.json`).then(r => r.ok ? r.json() : null).then(j => {
      if (!j) return null;
      const d = []; let t = new Date(Date.UTC(Math.floor(j.d0 / 1e4), Math.floor(j.d0 / 100) % 100 - 1, j.d0 % 100));
      const fx = Object.fromEntries(j.fx); let k = 1;
      const raw = [];
      for (let i = 0; i < j.c.length; i++) {
        t = new Date(t.getTime() + j.dd[i] * 864e5);
        d.push(t.getUTCFullYear() * 1e4 + (t.getUTCMonth() + 1) * 100 + t.getUTCDate());
        k = fx[i] ?? k; raw.push(j.c[i] * k);
      }
      return { d, c: j.c, raw, v: j.v };
    }).catch(() => null));
  }
  function memHTML(t) {
    const day = D.dates[S.pos];
    const ps = t.members.map(c => PX[c] && PX[c].done !== undefined ? PX[c].done : undefined);
    if (ps.some(p => p === undefined)) {
      Promise.all(t.members.map(c => loadPx(c).then(p => { PX[c].done = p; return p; }))).then(() => {
        const el = $('sub_' + t.code); if (el) el.innerHTML = memHTML(t);
      });
      return '<span class="muted">讀取成分股資料中…</span>';
    }
    const rows = t.members.map((c, k) => {
      const p = ps[k], nm = NAMES[c] || '';
      if (!p) return { c, nm, none: true };
      let i = p.d.length - 1; while (i >= 0 && p.d[i] > day) i--;
      if (i < 1) return { c, nm, none: true };
      const amt = q => p.raw[q] * p.v[q];
      const am = (q, n) => { if (q - n + 1 < 0) return NaN; let s = 0; for (let j = q - n + 1; j <= q; j++) s += amt(j); return s / n; };
      const a60 = am(i, D.vol.long);
      return { c, nm, close: p.raw[i], r1: p.c[i] / p.c[i - 1] - 1, r5: i >= 5 ? p.c[i] / p.c[i - 5] - 1 : NaN,
        r20: i >= 20 ? p.c[i] / p.c[i - 20] - 1 : NaN, vr: a60 > 0 ? am(i, D.vol.short) / a60 : NaN, stale: p.d[i] !== day, nov: !p.v[i] };
    }).sort((a, b) => (b.r5 ?? -9) - (a.r5 ?? -9));
    return `<table class="memt"><tr><th class="l">代號</th><th class="l">名稱</th><th>收盤</th><th>當日</th><th>5日</th><th>20日</th><th>個股量比</th><th class="l"></th></tr>` +
      rows.map(r => r.none ? `<tr><td class="l">${r.c}</td><td class="l">${r.nm}</td><td colspan="6" class="l muted">沒有價格資料（不算進族群指數）</td></tr>` :
        `<tr><td class="l">${r.c}</td><td class="l">${r.nm}</td><td>${r.close.toFixed(2)}</td><td class="${cls(r.r1)}">${pct(r.r1, 2)}</td>` +
        `<td class="${cls(r.r5)}">${pct(r.r5)}</td><td class="${cls(r.r20)}">${pct(r.r20)}</td>` +
        `<td><span class="${r.vr >= D.vol.up ? 'hot' : ''}">${isFinite(r.vr) ? r.vr.toFixed(2) : '—'}</span></td>` +
        `<td class="l muted">${r.stale ? '當天沒有資料' : r.nov ? '當天沒有成交（不算進當天漲跌）' : ''}</td></tr>`).join('') +
      `</table><div class="muted" style="margin-top:4px">依 5 日漲跌排序；個股量比 ≥ ${D.vol.up} 倍（黃字）算進「量增家數」。</div>`;
  }

  // ---------- 成分股視窗（點圖上的蝌蚪） ----------
  let mTheme = null, mRows = null;
  function openMembers(t) {
    mTheme = t; mRows = null;
    $('mTitle').textContent = t.name;
    $('mQ').value = '';
    $('mBack').classList.remove('hidden');
    fillMembers();
    const day = D.dates[S.pos];
    Promise.all(t.members.map(c => loadPx(c).then(p => { PX[c].done = p; return p; }))).then(ps => {
      if (mTheme !== t) return;
      mRows = t.members.map((c, k) => {
        const p = ps[k];
        let a20 = -1, r1 = NaN;
        if (p) {
          let i = p.d.length - 1; while (i >= 0 && p.d[i] > day) i--;
          if (i >= 0) {
            let s = 0, n = 0; for (let j = Math.max(0, i - 19); j <= i; j++) { s += p.raw[j] * p.v[j]; n++; }
            a20 = n ? s / n : -1;
            if (i >= 1) r1 = p.c[i] / p.c[i - 1] - 1;
          }
        }
        return { c, nm: NAMES[c] || '', a20, r1, none: !p };
      }).sort((a, b) => b.a20 - a.a20);
      fillMembers();
    });
  }
  function closeMembers() { $('mBack').classList.add('hidden'); mTheme = null; }
  function fillMembers() {
    const t = mTheme; if (!t) return;
    const q = $('mQ').value.trim().toLowerCase();
    const rows = (mRows || t.members.map(c => ({ c, nm: NAMES[c] || '', r1: NaN }))).filter(r => !q || r.c.includes(q) || r.nm.toLowerCase().includes(q));
    $('mSub').textContent = `成分股 ${t.members.length} 檔 ・ ${mRows ? `依近 20 日成交金額排序（${ymd(D.dates[S.pos])}）` : '讀取成交資料中…'} ・ 數字＝當日漲跌 ・ 僅供參考`;
    $('mGrid').innerHTML = rows.map(r => `<div class="mi${r.none ? ' none' : ''}" title="${r.none ? '沒有價格資料（不算進族群指數）' : ''}"><b>${r.c}</b> ${r.nm}` +
      (isFinite(r.r1) ? ` <small class="${cls(r.r1)}">${pct(r.r1, 1)}</small>` : r.none ? ' <small class="muted">無資料</small>' : '') + '</div>').join('') ||
      '<div class="muted">沒有符合的股票</div>';
  }

  // ---------- 主題清單（手動勾選） ----------
  function themeList() {
    const q = $('qList').value.trim().toLowerCase();
    const last = L - 1;
    const list = D.themes.filter(t => !q || t.name.toLowerCase().includes(q) || t.members.some(c => c.includes(q) || (NAMES[c] || '').includes(q)));
    $('themeList').innerHTML = list.map(t => `<label><input type="checkbox" data-c="${t.code}" ${S.pick.has(t.code) ? 'checked' : ''}>${t.name}<small>${t.n[last]} 檔</small></label>`).join('');
    $('pickCount').textContent = `已勾 ${S.pick.size} 個`;
  }

  // ---------- 介面 ----------
  function syncUI() {
    for (const [id, v] of [['segBench', S.bench], ['segPeriod', S.period], ['segReplay', S.replay], ['segSpeed', S.speed]])
      $(id).querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.v === String(v)));
    $('vPeriod').textContent = `${S.period} 日`;
    $('vReplay').textContent = `${S.replay} 個交易日`;
    $('rTail').value = S.tail; $('vTail').textContent = `${S.tail} 日`;
    $('segFx').querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.v === S.fx));
    $('selShow').value = S.show; $('rN').value = S.N; $('nN').value = S.N;
    $('rowN').classList.toggle('hidden', !(S.show === 'amt' || S.show === 'rs'));
    $('nVr').value = S.vr; $('nVu').value = S.vu; $('cLabels').checked = S.labels;
    const s = startIdx();
    $('selDate').innerHTML = '';
    for (let i = L - 1; i >= s; i--) $('selDate').add(new Option(ymd(D.dates[i]) + (i === L - 1 ? '（最新）' : ''), i));
    $('rPos').min = s; $('rPos').max = L - 1;
    syncPos();
  }
  function syncPos() {
    const s = startIdx();
    $('selDate').value = String(S.pos); $('rPos').value = S.pos;
    $('vPos').textContent = `${S.pos - s + 1}/${L - s} 日`;
    $('bPrev').disabled = S.pos <= s; $('bNext').disabled = S.pos >= L - 1;
    $('bPlay').textContent = S.playing ? '❚❚ 暫停' : '▶ PLAY';
  }
  function render() { syncPos(); draw(); table(); }
  function setPos(i) { S.pos = Math.max(startIdx(), Math.min(L - 1, i)); render(); }

  let timer = null;
  function stop() { S.playing = false; clearTimeout(timer); syncPos(); }
  function play() {
    // 從目前選的那一天往後播；已經在最新一天時，從回放範圍的第一天開始
    if (S.pos >= L - 1) S.pos = startIdx();
    S.playing = true; render();
    const tick = () => {
      if (!S.playing) return;
      if (S.pos >= L - 1) { stop(); return; }
      setPos(S.pos + 1);
      timer = setTimeout(tick, 450 / S.speed);
    };
    timer = setTimeout(tick, 450 / S.speed);
  }

  function bind() {
    document.querySelectorAll('.stabs button').forEach(b => b.onclick = () => {
      document.querySelectorAll('.stabs button').forEach(x => x.classList.toggle('on', x === b));
      $('paneCtl').classList.toggle('hidden', b.dataset.pane !== 'ctl');
      $('paneList').classList.toggle('hidden', b.dataset.pane !== 'list');
      if (b.dataset.pane === 'list') themeList();
    });
    const seg = (id, f) => $(id).addEventListener('click', e => { const b = e.target.closest('button'); if (b && !b.disabled && b.dataset.v) { f(b.dataset.v); save(); syncUI(); render(); } });
    seg('segBench', v => { S.bench = v; });
    seg('segPeriod', v => { S.period = +v; });
    seg('segReplay', v => { S.replay = +v; if (S.pos < startIdx()) S.pos = startIdx(); });
    seg('segSpeed', v => { S.speed = +v; });
    seg('segFx', v => { S.fx = v; });
    $('rTail').oninput = () => { S.tail = +$('rTail').value; $('vTail').textContent = `${S.tail} 日`; save(); draw(); };
    $('selShow').onchange = () => { S.show = $('selShow').value; save(); syncUI(); render(); };
    const setN = v => { S.N = Math.max(3, Math.min(200, Math.round(+v || 15))); $('rN').value = S.N; $('nN').value = S.N; save(); render(); };
    $('rN').oninput = () => setN($('rN').value); $('nN').onchange = () => setN($('nN').value);
    $('nVr').onchange = () => { S.vr = Math.max(1, +$('nVr').value || 1.5); save(); render(); };
    $('nVu').onchange = () => { S.vu = Math.max(1, Math.min(100, +$('nVu').value || 33)); save(); render(); };
    $('cLabels').onchange = () => { S.labels = $('cLabels').checked; save(); draw(); };
    $('selDate').onchange = () => { stop(); setPos(+$('selDate').value); };
    $('rPos').oninput = () => { stop(); setPos(+$('rPos').value); };
    $('bPrev').onclick = () => { stop(); setPos(S.pos - 1); };
    $('bNext').onclick = () => { stop(); setPos(S.pos + 1); };
    $('bPlay').onclick = () => S.playing ? stop() : play();
    $('bReset').onclick = () => { stop(); setPos(L - 1); };
    document.addEventListener('keydown', e => {
      if (/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName) && document.activeElement.type !== 'checkbox' && document.activeElement.type !== 'range') return;
      if (e.key === 'ArrowLeft') { e.preventDefault(); stop(); setPos(S.pos - 1); }
      if (e.key === 'ArrowRight') { e.preventDefault(); stop(); setPos(S.pos + 1); }
    });
    // 主題清單
    $('qList').oninput = themeList;
    $('themeList').onchange = e => {
      const c = e.target.dataset.c; if (!c) return;
      if (e.target.checked) S.pick.add(c); else S.pick.delete(c);
      S.show = 'pick'; save(); syncUI(); render(); $('pickCount').textContent = `已勾 ${S.pick.size} 個`;
    };
    $('btnAll').onclick = () => { $('themeList').querySelectorAll('input').forEach(i => S.pick.add(i.dataset.c)); S.show = 'pick'; save(); syncUI(); render(); themeList(); };
    $('btnNone').onclick = () => { S.pick.clear(); save(); render(); themeList(); };
    // 排行表：排序、選取、成份
    $('rth').onclick = e => {
      const th = e.target.closest('th'); if (!th || !th.dataset.k) return;
      const k = th.dataset.k;
      S.sort = { key: k, dir: S.sort.key === k ? -S.sort.dir : (k === 'name' || k === 'q' || k === 'rk' ? 1 : -1) };
      table();
    };
    $('rtb').onclick = e => {
      const b = e.target.closest('button.mem');
      if (b) { const c = b.dataset.m; if (S.open.has(c)) S.open.delete(c); else S.open.add(c); table(); return; }
      const tr = e.target.closest('tr.main'); if (!tr) return;
      S.sel = S.sel === tr.dataset.c ? null : tr.dataset.c; render();
    };
    // 圖：滑鼠提示、點選
    // 滑鼠在蝌蚪頭或尾巴上：先找頭，找不到再找尾巴（離軌跡 7px 以內）
    const segDist = (x, y, a, b) => {
      const dx = b[0] - a[0], dy = b[1] - a[1], L2 = dx * dx + dy * dy;
      const u = L2 ? Math.max(0, Math.min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / L2)) : 0;
      return Math.hypot(x - a[0] - u * dx, y - a[1] - u * dy);
    };
    const hit = e => {
      const r = cv.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
      let best = null, bd = 1e9;
      const live = heads.filter(h => !h.dim);
      for (const h of [...live].reverse()) { const d = Math.hypot(h.px - x, h.py - y); if (d <= h.r + 5 && d < bd) { bd = d; best = h; } }
      if (!best) {
        for (const h of live) {
          const p = h.pts || [];
          for (let k = 1; k < p.length; k++) { const d = segDist(x, y, p[k - 1], p[k]); if (d <= 7 && d < bd) { bd = d; best = h; } }
        }
      }
      return { best, x, y };
    };
    cv.onmousemove = e => {
      const { best, x, y } = hit(e), tip = $('tip');
      cv.style.cursor = best ? 'pointer' : 'crosshair';
      if (!best) { tip.classList.add('hidden'); return; }
      const st = best.st, t = best.t;
      const qcol = { lead: 'var(--q-lead)', weak: 'var(--q-weak)', lag: 'var(--q-lag)', impr: 'var(--q-impr)' }[st.q];
      tip.innerHTML = `<div class="tname">${t.name}</div>` +
        `<div class="tr"><span>XQ 代碼</span><b>${t.code}</b></div>` +
        `<div class="tr"><span>成分股</span><b>${st.nn} 檔</b></div>` +
        `<div class="tr"><span>120 日強度排名</span><b class="${st.top ? 'hlt' : ''}">${isFinite(st.rk) ? `第 ${st.rk} 名／${st.rkN}` : '—'}</b></div>` +
        `<div class="tr"><span>相對強弱</span><b>${st.x.toFixed(2)}</b></div>` +
        `<div class="tr"><span>動能</span><b>${st.y.toFixed(2)}</b></div>` +
        `<div class="tr"><span>當日／5日／20日</span><b><span class="${cls(st.r1)}">${pct(st.r1, 2)}</span>／<span class="${cls(st.r5)}">${pct(st.r5)}</span>／<span class="${cls(st.r20)}">${pct(st.r20)}</span></b></div>` +
        `<div class="tr"><span>族群量比</span><b>${isFinite(st.vr) ? st.vr.toFixed(2) + ' 倍' : '—'}</b></div>` +
        `<div class="tr"><span>量增家數</span><b>${st.vu}／${st.nn} 檔</b></div>` +
        `<div class="tr"><span>近 20 日均額</span><b>${isFinite(st.a20) ? (st.a20 / 100).toFixed(1) + ' 億' : '—'}</b></div>` +
        `<div class="tq" style="color:${qcol}">● ${Q[st.q]}</div>` +
        (st.top ? `<div class="tq hlt">◆ 120 日強度前 ${RANK_TOP} 名（回測有效）</div>` : '') +
        (st.star ? '<div class="tq star">★ 剛轉強進入領先（僅提示，回測沒有預測力）</div>' : '') +
        (st.hot ? '<div class="tq hot">◎ 量放大</div>' : '') +
        `<div class="tmore">▸ 點一下看成分股</div>`;
      tip.classList.remove('hidden');
      const W = cv.clientWidth, H = cv.clientHeight, tw = tip.offsetWidth, th = tip.offsetHeight;
      let lx = x + 16, ly = y + 12;
      if (lx + tw > W - 4) lx = x - tw - 16;
      if (ly + th > H - 4) ly = H - th - 4;
      tip.style.left = `${Math.max(4, lx)}px`; tip.style.top = `${Math.max(4, ly)}px`;
    };
    cv.onmouseleave = () => { $('tip').classList.add('hidden'); cv.style.cursor = 'crosshair'; };
    cv.onclick = e => { const { best } = hit(e); if (best) { $('tip').classList.add('hidden'); openMembers(best.t); } };
    // 成分股視窗
    $('mClose').onclick = closeMembers;
    $('mBack').onclick = e => { if (e.target === $('mBack')) closeMembers(); };
    $('mQ').oninput = () => fillMembers();
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('mBack').classList.contains('hidden')) closeMembers(); });
    // 日夜主題
    $('theme').onclick = () => {
      const light = document.documentElement.dataset.theme !== 'light';
      if (light) document.documentElement.dataset.theme = 'light'; else delete document.documentElement.dataset.theme;
      try { localStorage.setItem('theme', light ? 'light' : 'dark'); } catch (e) {}
      $('themeLabel').textContent = light ? '日間' : '夜間';
      draw();
    };
    if (document.documentElement.dataset.theme === 'light') $('themeLabel').textContent = '日間';
    window.addEventListener('resize', () => { fit(); draw(); });
    $('checkBox').addEventListener('toggle', loadCheck, { once: true });
  }

  async function loadCheck() {
    let c;
    try { c = (await (await fetch('data/check.json', { cache: 'no-cache' })).json()).rotation; } catch (e) { c = null; }
    const esc = s => String(s).replace(/[&<>]/g, m => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[m]));
    if (!c) { $('checkBody').textContent = '讀取失敗'; return; }
    if (c.status !== 'ok') { $('checkBody').innerHTML = `<p>這次產生失敗（${esc(c.note || '')}），${c.status === 'reused' ? '顯示的是前一版資料' : '暫時無法顯示'}。</p>`; return; }
    let h = `<p>名單：${c.themes} 個主題、${c.rows.toLocaleString()} 筆成分股（來源：XQ「台股精選主題」，檔案 themes/xq_themes.csv）。資料到 ${c.last}。</p>`;
    h += `<p>自我檢查：最新一天各主題的漲跌幅，用另一種寫法逐檔獨立重算，不一致 <b>${c.self_bad}</b> 個主題（應該是 0）。</p>`;
    h += `<p>名單裡有、但網站沒有價格資料（不算進族群指數）：${c.missing.length} 筆` +
      (c.missing.length ? '（' + c.missing.map(x => `${esc(x.theme)}：${x.code} ${esc(x.name)}`).join('、') + '）' : '') + '</p>';
    h += `<p>名單上的名稱和最新名稱不同（可能改名，只是提醒，不影響計算）：${c.renamed.length} 筆` +
      (c.renamed.length ? '（' + c.renamed.map(x => `${esc(x.theme)}：${x.code} 名單「${esc(x.name)}」→ 現在「${esc(x.now)}」`).join('、') + '）' : '') + '</p>';
    if (c.jumps) h += `<p>個股單日漲跌超過 ±40%、不算進族群漲跌（長期停牌後恢復交易、減資後價格沒調整等）：${c.jumps.length} 筆` +
      (c.jumps.length ? '（' + c.jumps.map(x => `${x.code} ${esc(x.name)} ${x.date} ${x.pct > 0 ? '+' : ''}${x.pct}%`).join('、') + '）' : '') + '</p>';
    if (c.empty.length) h += `<p><b>整個主題都沒有價格資料：${c.empty.map(esc).join('、')}</b></p>`;
    if (!c.twii) h += '<p>加權指數這次資料不足，暫時不能切換成「加權指數」比較。</p>';
    $('checkBody').innerHTML = h;
  }

  async function init() {
    try {
      const r = await fetch('data/rot.json', { cache: 'no-cache' });
      if (!r.ok) throw new Error(r.status);
      D = await r.json();
    } catch (e) { $('rMeta').textContent = '資料讀取失敗，請稍後再試。'; return; }
    L = D.dates.length;
    try { const st = await (await fetch('data/stocks.json')).json(); for (const s of st.list) NAMES[s[0]] = s[1]; } catch (e) {}
    if (!D.bench.twii) { S.bench = 'ew'; $('segBench').querySelector('[data-v=twii]').disabled = true; }
    if (![20, 60, 120, 240].includes(S.period)) S.period = 60;
    if (![20, 60, 120, 240].includes(S.replay)) S.replay = 20;
    S.pos = L - 1;
    const n = D.themes.length, rows = D.themes.reduce((s, t) => s + t.members.length, 0);
    $('rMeta').textContent = `資料日期 ${ymd(D.dates[L - 1])} ・ 台股精選主題 ${n} 個（${rows.toLocaleString()} 筆成分股，來源 XQ）・ 每個交易日自動更新`;
    bind(); syncUI(); fit(); render(); fit(); draw();   // 第二次 fit：排行表畫好後才知道它要多寬
  }
  window.__rot = { get D() { return D; }, get heads() { return heads; }, S, rrg, stats, shown };
  init();
})();
