// 均線發散突破：網頁主程式
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const PAGE = 60;
  const TYPE = ['首次', '再次', '連續'];
  const MA_COLORS = () => {
    const s = getComputedStyle(document.documentElement);
    const o = {};
    for (const k of [5, 10, 20, 60, 120]) o[k] = s.getPropertyValue('--ma' + k).trim();
    return o;
  };
  const collator = new Intl.Collator('zh-Hant-TW-u-co-stroke');

  let META, STOCKS, SIGS, BENCH = null, THEMES = [];
  let view = [];          // 篩選＋排序後的訊號
  let sel = 0, page = 0, tableH = 0;
  let sortKey = 'd', sortDir = -1;
  const pxCache = new Map();
  let chart, curPx = null, curSig = null;
  // 大盤圖
  const IDX_NAME = { TWII: '加權指數', TWOII: '櫃買指數' };
  const idxCache = new Map();
  let ichart, rchart, curIdx = null, curRS = null;      // curIdx：目前大盤圖的資料（已對齊個股日期）
  let idxMode = 'auto';
  try { idxMode = localStorage.getItem('idxMode') || 'auto'; } catch (e) {}
  // 整體統計：平常收合，記住上次是展開還是收合
  try { if (localStorage.getItem('statsOpen') === '1') $('stats').open = true; } catch (e) {}
  // 捲到接近頁面最底時收合，網頁變短會讓畫面往上跳；先把頁面高度撐到目前看到的位置，展開時再拿掉
  $('stats').querySelector('summary').addEventListener('click', () => {
    document.documentElement.style.minHeight = $('stats').open ? Math.ceil(scrollY + innerHeight) + 'px' : '';
  });
  $('stats').addEventListener('toggle', () => {
    try { localStorage.setItem('statsOpen', $('stats').open ? '1' : '0'); } catch (e) {}
  });

  // ---------- 格式
  const pct = (x, d = 1) => {
    if (x == null) return '—';
    const v = (x * 100).toFixed(d);
    return +v === 0 ? (0).toFixed(d) + '%' : (x > 0 ? '+' : '') + v + '%';
  };
  const cls = (x, d = 1) => x == null || +(x * 100).toFixed(d) === 0 ? '' : x > 0 ? 'up' : 'down';
  const pctSpan = (x, d = 1) => `<span class="${cls(x, d)}">${pct(x, d)}</span>`;
  const amtFmt = wan => wan >= 1e4 ? (wan / 1e4).toFixed(1) + ' 億' : Math.round(wan).toLocaleString() + ' 萬';
  const num = (x, d = 2) => x == null ? '—' : (+x).toFixed(d);
  const dShort = d => d.replace(/-/g, '/');

  // ---------- 表格欄位
  const COLS = [
    { k: 'd', t: '訊號日', l: 1, f: s => dShort(s.d) },
    { k: 'code', t: '代號', l: 1, f: s => `<b>${s.code}</b>` },
    { k: 'name', t: '公司', l: 1, cls: 'name', f: s => s.name + (s.tib ? ' <span class="tib" title="創新板（上市）">創</span>' : ''), cmp: (a, b) => collator.compare(a.name, b.name) },
    { k: 'ind', t: '產業', l: 1, cls: 'ind', f: s => s.ind, cmp: (a, b) => collator.compare(a.ind, b.ind) },
    { k: 'rk', t: '主題強度<br>排名', c: 1, cls: 'rk', f: rkCell, val: s => s.rk },
    { k: 'th', t: '主題', l: 1, cls: 'th', f: thCell, val: s => s.th1 },
    { k: 't', t: '類型', l: 1, f: badge, val: s => s.t * 100 + s.k },
    { k: 'c', t: '收盤', f: s => String(+s.c.toFixed(2)) },
    { k: 'chg', t: '當日漲幅', f: s => pctSpan(s.chg) },
    { k: 'amt', t: '成交額', f: s => amtFmt(s.amt) },
    { k: 'r5', t: '+5日', f: s => pctSpan(s.r5) },
    { k: 'r10', t: '+10日', f: s => pctSpan(s.r10) },
    { k: 'r20', t: '+20日', f: s => pctSpan(s.r20) },
    { k: 'rn', t: '至今報酬', f: s => pctSpan(s.rn) },
    { k: 'hi', t: '至今最高', f: s => pctSpan(s.hi) },
    { k: 'lo', t: '至今最低', f: s => pctSpan(s.lo) },
  ];
  // 主題強度排名：訊號當天、股票所屬主題中最好的 120 日強度名次（和產業輪動圖的 ◆ 相同）；前 20 名加 ◆
  const RANK_TOP = 20;
  const thTip = th => th.map(([g, r]) => `${THEMES[g]}　${r ? (r <= RANK_TOP ? '◆ ' : '第 ') + r + (r <= RANK_TOP ? '' : ' 名') : '沒有排名'}`).join('\n');
  function rkCell(s) {
    if (!s.rk) return '<span class="muted">—</span>';
    return s.rk <= RANK_TOP ? `<span class="hl">◆ ${s.rk}</span>` : `<span class="muted">${s.rk}</span>`;
  }
  function thCell(s) {
    if (!s.th.length) return '<span class="muted">—</span>';
    return `<span title="${thTip(s.th)}">${THEMES[s.th[0][0]]}${s.th.length > 1 ? `<span class="muted"> +${s.th.length - 1}</span>` : ''}</span>`;
  }
  function badge(s) {
    if (s.t === 2) return `<span class="badge cont">連續 ${s.k} 天</span>`;
    return `<span class="badge ${s.t === 1 ? 'again' : ''}">${TYPE[s.t]}</span>`;
  }

  // ---------- 載入
  async function getJSON(p) {
    const r = await fetch(p, { cache: 'no-cache' });
    if (!r.ok) throw new Error(p + ' ' + r.status);
    return r.json();
  }

  async function init() {
    try {
      [META, STOCKS, SIGS] = await Promise.all(['data/meta.json', 'data/stocks.json', 'data/signals.json'].map(getJSON));
    } catch (e) {
      $('lastDate').textContent = '資料載入失敗';
      $('metaText').textContent = String(e);
      return;
    }
    const F = SIGS.fields, list = STOCKS.list;
    THEMES = SIGS.themes || [];
    SIGS = SIGS.rows.map(r => {
      const o = {};
      F.forEach((f, i) => { o[f] = r[i]; });
      const st = list[o.s];
      o.code = st[0]; o.name = st[1]; o.market = st[2]; o.ind = st[3]; o.tib = st[5] ? 1 : 0;
      o.th = o.th || [];
      o.rk = o.th.length && o.th[0][1] ? o.th[0][1] : null;           // 沒有主題或沒有排名＝空值（排序時永遠在最後）
      o.th1 = o.th.length ? THEMES[o.th[0][0]] : null;
      return o;
    });
    const bd = META.bench;
    BENCH = new Map(bd.d.map((d, i) => [ymd(d), bd.c[i]]));

    $('lastDate').textContent = '資料收盤日 ' + META.last_date;
    $('metaText').textContent =
      `${META.sig_start} 起共 ${META.signals.toLocaleString()} 筆訊號（首次 ${META.first.toLocaleString()} 筆）、` +
      `${META.stocks_with_signal.toLocaleString()} 檔個股；股票池 ${META.pool.toLocaleString()} 檔。` +
      `最新一日 ${META.latest_all} 檔符合（首次 ${META.latest_first} 檔）。頁面產生 ${META.generated}（台北時間）。`;

    $('fFrom').value = $('fFrom').min = $('fTo').min = META.sig_start;
    $('fTo').value = $('fFrom').max = $('fTo').max = META.last_date;

    // 三張圖（大盤、個股、RS）連動：縮放／平移時把畫面範圍同步給其他圖；滑鼠位置也同步（其他圖畫直線）
    const charts = [];
    const sync = src => ({
      onHover: i => { legend(i); charts.forEach(c => c !== src.c && c.setHoverIdx(i)); },
      onView: (sp, r) => charts.forEach(c => c !== src.c && c.setView(sp, r)),
    });
    const mk = (Cls, el, o) => { const src = {}; src.c = new Cls(el, Object.assign(o, sync(src))); charts.push(src.c); return src.c; };
    chart = mk(KChart, $('chart'), { topPad: 38 });
    ichart = mk(KChart, $('ichart'), { volume: false, xAxis: false, topPad: 38 });
    rchart = mk(RSChart, $('rchart'), { volume: false, xAxis: false, topPad: 24 });
    bindUI();
    refresh(true);
    loadLate();
  }

  const ymd = n => { const s = String(n); return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`; };

  // ---------- 篩選與排序
  function filterOK(s) {
    const from = $('fFrom').value || '0000', to = $('fTo').value || '9999';
    if (s.d < from || s.d > to) return false;
    const ty = $('fType').value;
    if (ty === 'first' && s.t !== 0) return false;
    if (ty === 'again' && s.t === 2) return false;
    if (ty === 'cont' && s.k < Math.max(2, +$('fN').value || 2)) return false;
    if ($('fTheme').value === 'top' && !(s.rk && s.rk <= RANK_TOP)) return false;
    const mk = $('fMarket').value;
    if (mk === 'tib' ? !s.tib : (mk !== '' && s.market !== +mk)) return false;
    const q = $('fQ').value.trim();
    if (q && !s.code.startsWith(q) && !s.name.includes(q)) return false;
    return true;
  }

  function sorter() {
    const col = COLS.find(c => c.k === sortKey);
    const val = col.val || (s => s[sortKey]);
    const base = col.cmp || ((a, b) => {
      const x = val(a), y = val(b);
      return x < y ? -1 : x > y ? 1 : 0;
    });
    return (a, b) => {
      const x = col.cmp ? 0 : val(a), y = col.cmp ? 0 : val(b);
      if (!col.cmp && (x == null) !== (y == null)) return x == null ? 1 : -1;   // 空值永遠排最後
      const r = base(a, b) * sortDir;
      if (r) return r;
      return a.d < b.d ? 1 : a.d > b.d ? -1 : (a.code < b.code ? -1 : a.code > b.code ? 1 : 0);
    };
  }

  function refresh(keepSel) {
    const prev = view[sel];
    view = SIGS.filter(filterOK).sort(sorter());
    let i = keepSel && prev ? view.indexOf(prev) : -1;
    sel = i >= 0 ? i : 0;
    page = Math.floor(sel / PAGE);
    $('listCount').textContent = view.length.toLocaleString() + ' 筆';
    buildJump();
    renderStats();
    renderHead();
    renderBody();
    select(sel);
  }

  function typeLabel() {
    const ty = $('fType').value;
    return ty === 'first' ? '首次' : ty === 'again' ? '首次＋再次' : ty === 'all' ? '全部' : `連續 ${$('fN').value}+`;
  }

  function buildJump() {
    const cnt = new Map();
    for (const s of view) cnt.set(s.d, (cnt.get(s.d) || 0) + 1);
    const days = [...cnt.keys()].sort().reverse();
    const lab = typeLabel();
    $('fJump').innerHTML = '<option value="">選擇日期</option>' +
      days.map(d => `<option value="${d}">${d}（${lab} ${cnt.get(d)} 檔）</option>`).join('');
  }

  // ---------- 整體統計
  function renderStats() {
    const H = [5, 10, 20];
    const rows = H.map(h => {
      const xs = [], bs = [];
      for (const s of view) {
        const r = s['r' + h];
        if (r == null) continue;
        xs.push(r);
        if (s['b' + h] != null) bs.push(s['b' + h]);
      }
      xs.sort((a, b) => a - b);
      const n = xs.length;
      const mean = n ? xs.reduce((a, b) => a + b, 0) / n : null;
      const med = n ? (n % 2 ? xs[(n - 1) / 2] : (xs[n / 2 - 1] + xs[n / 2]) / 2) : null;
      const win = n ? xs.filter(x => x > 0).length / n : null;
      const bm = bs.length ? bs.reduce((a, b) => a + b, 0) / bs.length : null;
      return { n, mean, med, win, bm, ex: mean != null && bm != null ? mean - bm : null };
    });
    const stocks = new Set(view.map(s => s.code)).size;
    const cell = (f) => rows.map(f).join('');
    // 收合時也看得到的兩個數字，放在標題那一行
    $('stN').textContent = view.length.toLocaleString();
    $('stS').textContent = stocks.toLocaleString();
    $('statsBody').innerHTML = `
      <div>
        <table>
          <tr><th></th><th>+5日</th><th>+10日</th><th>+20日</th></tr>
          <tr><td>樣本數</td>${cell(r => `<td>${r.n.toLocaleString()}</td>`)}</tr>
          <tr><td>平均報酬</td>${cell(r => `<td>${pctSpan(r.mean, 2)}</td>`)}</tr>
          <tr><td>中位數</td>${cell(r => `<td>${pctSpan(r.med, 2)}</td>`)}</tr>
          <tr><td>勝率（報酬 &gt; 0）</td>${cell(r => `<td>${r.win == null ? '—' : (r.win * 100).toFixed(1) + '%'}</td>`)}</tr>
          <tr><td>同期 0050 平均</td>${cell(r => `<td>${pctSpan(r.bm, 2)}</td>`)}</tr>
          <tr><td>超額（平均 − 0050）</td>${cell(r => `<td><b>${pctSpan(r.ex, 2)}</b></td>`)}</tr>
        </table>
      </div>
      <div class="note">樣本數只計入已走完該天數的訊號。超額為正，代表這些訊號平均跑贏同期大盤。</div>`;
  }

  // ---------- 表格
  function renderHead() {
    $('thead').innerHTML = COLS.map(c => {
      const on = c.k === sortKey;
      return `<th data-k="${c.k}" class="${c.l ? 'l' : c.c ? 'c' : ''} ${on ? 'sorted' : ''}">${c.t}${on ? (sortDir > 0 ? ' ▲' : ' ▼') : ''}</th>`;
    }).join('');
  }

  function renderBody() {
    const pages = Math.max(1, Math.ceil(view.length / PAGE));
    page = Math.min(Math.max(0, page), pages - 1);
    const rows = view.slice(page * PAGE, page * PAGE + PAGE);
    $('tbody').innerHTML = rows.length ? rows.map((s, j) => {
      const i = page * PAGE + j;
      return `<tr data-i="${i}" class="${i === sel ? 'sel' : ''}">` +
        COLS.map(c => `<td class="${c.l ? 'l' : ''} ${c.cls || ''}">${c.f(s)}</td>`).join('') + '</tr>';
    }).join('') : `<tr><td colspan="${COLS.length}" class="l muted" style="padding:20px">沒有符合條件的訊號</td></tr>`;
    // 換頁時表格高度不變（最後一頁筆數較少也一樣），畫面才不會跳
    const wrap = document.querySelector('.table-wrap');
    if (rows.length === PAGE) tableH = Math.max(tableH, wrap.offsetHeight);
    wrap.style.minHeight = pages > 1 && tableH ? tableH + 'px' : '';
    $('pgText').textContent = `第 ${page + 1} / ${pages} 頁`;
    $('pgPrev').disabled = page <= 0;
    $('pgNext').disabled = page >= pages - 1;
  }

  // ---------- 選取與 K 線圖
  function select(i) {
    if (!view.length) {
      $('chartCard').classList.add('hidden');
      return;
    }
    sel = Math.min(Math.max(0, i), view.length - 1);
    const p = Math.floor(sel / PAGE);
    if (p !== page) { page = p; renderBody(); }
    document.querySelectorAll('#tbody tr.sel').forEach(tr => tr.classList.remove('sel'));
    const tr = document.querySelector(`#tbody tr[data-i="${sel}"]`);
    if (tr) tr.classList.add('sel');   // 只標示，不捲動畫面
    $('navPos').textContent = `訊號清單 ${sel + 1} / ${view.length}`;
    $('prevBtn').disabled = sel <= 0;
    $('nextBtn').disabled = sel >= view.length - 1;
    showChart(view[sel]);
    markLate();
  }

  async function loadPx(code) {
    if (pxCache.has(code)) return pxCache.get(code);
    const js = await getJSON(`data/px/${code}.json`);
    const d0 = ymd(js.d0);
    let t = new Date(d0 + 'T00:00:00Z').getTime();
    const bars = js.dd.map((dd, i) => {
      t += dd * 86400000;
      return { t: new Date(t).toISOString().slice(0, 10), o: js.o[i], h: js.h[i], l: js.l[i], c: js.c[i], v: js.v[i] };
    });
    const c = bars.map(b => b.c);
    const px = { bars, ma: calcMA(c), idx: new Map(bars.map((b, i) => [b.t, i])),
      rs: js.rs ? js.rs.map(v => v || null) : bars.map(() => null) };
    pxCache.set(code, px);
    if (pxCache.size > 40) pxCache.delete(pxCache.keys().next().value);
    return px;
  }

  function decodeDays(d0n, dd) {
    let t = new Date(ymd(d0n) + 'T00:00:00Z').getTime();
    return dd.map(x => { t += x * 86400000; return new Date(t).toISOString().slice(0, 10); });
  }

  function calcMA(c) {
    const ma = {};
    for (const n of [5, 10, 20, 60, 120]) {
      const a = new Array(c.length).fill(null);
      let sum = 0;
      for (let i = 0; i < c.length; i++) {
        sum += c[i];
        if (i >= n) sum -= c[i - n];
        if (i >= n - 1) a[i] = sum / n;
      }
      ma[n] = a;
    }
    return ma;
  }

  // ---------- 大盤 K 線圖
  async function loadIdx(key) {
    if (idxCache.has(key)) return idxCache.get(key);
    const p = getJSON(`data/idx/${key}.json`).then(js => {
      const ts = decodeDays(js.d0, js.dd);
      const bars = ts.map((t, i) => ({ t, o: js.o[i], h: js.h[i], l: js.l[i], c: js.c[i] }));
      // 每天的訊號（給左上角文字用）：第幾筆 → [類型, 連續天數, 原因]
      const sigAt = list => new Map((list || []).map(([j, t, n, r]) => [j, [t, n, r]]));
      return { bars, ma: calcMA(js.c), pos: new Map(ts.map((t, i) => [t, i])), bull: js.bull, bear: js.bear,
        bullAt: sigAt(js.bull), bearAt: sigAt(js.bear) };
    });
    idxCache.set(key, p);
    p.catch(() => idxCache.delete(key));
    return p;
  }

  const idxKey = s => idxMode === 'auto' ? (s.market ? 'TWOII' : 'TWII') : idxMode;

  function paintSwitch(key) {
    document.querySelectorAll('#iSwitch button').forEach(b => {
      b.classList.toggle('on', b.dataset.m === idxMode);
      b.classList.toggle('eff', idxMode === 'auto' && b.dataset.m === key);
    });
  }

  async function showIdx(s, px, si) {
    const key = idxKey(s);
    paintSwitch(key);
    let ix;
    try { ix = await loadIdx(key); } catch (e) {
      if (curSig !== s) return;
      curIdx = null; ichart.clear();
      $('iLegend').innerHTML = `<span class="iname">${IDX_NAME[key]}</span><span class="muted">資料暫時無法取得</span>`;
      $('iMA').innerHTML = '';
      return;
    }
    if (curSig !== s || curPx !== px) return;
    // 以個股的交易日為準對齊：大盤圖的第 i 根就是個股圖的第 i 根（個股停牌的日子，大盤那天不畫）
    const map = px.bars.map(b => ix.pos.get(b.t));
    const bars = px.bars.map((b, i) => map[i] == null ? { t: b.t, miss: true } : ix.bars[map[i]]);
    const ma = {};
    for (const k of [5, 10, 20, 60, 120]) ma[k] = map.map(j => j == null ? null : ix.ma[k][j]);
    const back = new Map();
    map.forEach((j, i) => { if (j != null) back.set(j, i); });
    const marks = [];
    for (const [list, side] of [[ix.bull, 'bull'], [ix.bear, 'bear']]) {
      for (const [j, t] of list) {
        const i = back.get(j);
        if (i == null || t === 2) continue;           // 連續 N 天不另外標
        marks.push({ i, k: side + (t === 0 ? 'A' : 'T') });
      }
    }
    curIdx = { key, bars, ma, src: ix, map };
    ichart.setData({ bars, ma, maColors: MA_COLORS(), marks, vline: si, maAlpha: 0.55,
      from: Math.max(0, (si ?? px.bars.length - 1) - 60), view: { spacing: chart.spacing, right: chart.right } });
    idxLegend(null);
  }

  // 大盤這天有訊號就在左上角加一段文字；空方會註明靠哪一條成立（均線排列／跌深 12%）
  function idxSigText(j) {
    const kind = ([t, n]) => t === 0 ? '首次' : t === 1 ? '再次' : `連續 ${n} 天`;
    let out = '';
    const u = curIdx.src.bullAt.get(j);
    if (u) out += `<span class="sigu">▲ 多方訊號・${kind(u)}</span>`;
    const d = curIdx.src.bearAt.get(j);
    if (d) {
      const why = d[2] === 0 ? '（均線排列）' : d[2] === 1 ? '（跌深 12%）' : '';
      out += `<span class="sigd">▼ 空方訊號・${kind(d)}${why}</span>`;
    }
    return out;
  }

  function idxLegend(i) {
    if (!curIdx) return;
    const name = `<span class="iname">${IDX_NAME[curIdx.key]}</span>`;
    const n = curIdx.bars.length;
    if (i == null) { i = n - 1; while (i > 0 && curIdx.bars[i].miss) i--; }
    const b = curIdx.bars[i];
    if (!b || b.miss) {
      $('iLegend').innerHTML = `${name}<b>${b ? b.t : ''}</b><span class="muted">這天沒有指數資料</span>`;
      $('iMA').innerHTML = '';
      return;
    }
    const j = curIdx.map[i], p = j > 0 ? curIdx.src.bars[j - 1].c : null;
    const ch = p ? b.c / p - 1 : null;
    $('iLegend').innerHTML = `${name}<b>${b.t}</b><span>開 ${num(b.o)}</span><span>高 ${num(b.h)}</span><span>低 ${num(b.l)}</span>` +
      `<span>收 <b class="${cls(ch)}">${num(b.c)}</b> ${pctSpan(ch, 2)}</span>` + idxSigText(j);
    $('iMA').innerHTML = [5, 10, 20, 60, 120].map(k =>
      `<span style="color:var(--ma${k})">${k}MA ${num(curIdx.ma[k][i])}</span>`).join('');
  }

  async function showChart(s) {
    $('chartCard').classList.remove('hidden');
    curSig = s;
    $('cTitle').textContent = `${s.code} ${s.name}`;
    $('cTag').textContent = `${s.market ? '上櫃' : (s.tib ? '上市・創新板' : '上市')} ・ ${s.ind}`;
    $('cFacts').innerHTML =
      `<span>訊號日 <b>${s.d}</b></span><span>收盤 <b>${num(s.c)}</b></span><span>成交額 <b>${amtFmt(s.amt)}</b></span>` +
      `<span>${badge(s)}</span><span>+5日 ${pctSpan(s.r5)}</span><span>+10日 ${pctSpan(s.r10)}</span><span>+20日 ${pctSpan(s.r20)}</span>` +
      `<span>至今報酬 <b>${pctSpan(s.rn)}</b></span><span>至今最高 <b>${pctSpan(s.hi)}</b></span><span>至今最低 <b>${pctSpan(s.lo)}</b></span>`;
    let px;
    try { px = await loadPx(s.code); } catch (e) {
      $('cLegend').textContent = 'K 線資料載入失敗：' + e.message;
      return;
    }
    if (curSig !== s) return;   // 使用者已經換到別檔
    curPx = px;
    curIdx = null; curRS = null;
    const si = px.idx.get(s.d);
    const others = SIGS.filter(x => x.code === s.code && x !== s && filterOK(x));
    const other = others.map(x => px.idx.get(x.d)).filter(i => i != null);
    sigAt = new Map([s, ...others].map(x => [x.d, x]));       // 圖上有黃色標記的訊號日 → 那筆訊號
    chart.setData({
      bars: px.bars, ma: px.ma, maColors: MA_COLORS(), sigIdx: si, otherIdx: other,
      priceLine: si != null ? px.bars[si].c : null, from: Math.max(0, (si ?? px.bars.length - 1) - 60),
    });
    if (si != null && Math.abs(px.bars[si].c / s.c - 1) > 0.005) {
      $('cFacts').children[1].innerHTML = `收盤 <b>${num(s.c)}</b> <span class="muted">（還原 ${num(px.bars[si].c)}）</span>`;
    }
    legend(null);
    showIdx(s, px, si);
    showRS(s, px, si, other);
  }

  // ---------- RS 區塊
  // RS 線＝個股還原收盤 ÷ 所屬大盤指數（上市÷加權、上櫃÷櫃買；不跟著大盤圖的切換按鈕變），第一天換算成 100
  async function showRS(s, px, si, other) {
    const key = s.market ? 'TWOII' : 'TWII';
    let ix = null;
    try { ix = await loadIdx(key); } catch (e) { /* 指數抓不到：只畫 RS 評級 */ }
    if (curSig !== s || curPx !== px) return;
    const raw = px.bars.map(b => { const j = ix ? ix.pos.get(b.t) : null; return j == null ? null : b.c / ix.bars[j].c; });
    const base = raw.find(v => v != null);
    const line = raw.map(v => v == null ? null : v / base * 100);
    // 前 n 個交易日（不含當天，至少要有 120 天資料）RS 線的最高點；資料不夠＝null
    const priorMax = (i, n) => {
      let m = -Infinity, cnt = 0;
      for (let k = Math.max(0, i - n); k < i; k++) if (line[k] != null) { cnt++; if (line[k] > m) m = line[k]; }
      return cnt >= 120 ? m : null;
    };
    // 圓點：創 200 日新高。離一年高點：和近 250 個交易日（含當天）最高點的距離
    const nh = line.map((v, i) => { const m = v == null ? null : priorMax(i, RS_DOT); return m != null && v > m; });
    const dist = line.map((v, i) => { const m = v == null ? null : priorMax(i, 250); return m == null ? null : v / Math.max(m, v) - 1; });
    curRS = { key, line, nh, dist, si, sigs: new Set([si, ...other]) };    // sigs＝圖上有黃色三角形的所有訊號日
    rchart.setData({ bars: px.bars, rs: px.rs, line, nh, dist, vline: si, from: Math.max(0, (si ?? px.bars.length - 1) - 60),
      view: { spacing: chart.spacing, right: chart.right } });
    rsLegend(null);
  }

  // 訊號日的 RS 判斷（門檻來自 2015～2026 首次訊號回測，見 README「RS 兩條線怎麼用在首次訊號上」）
  // 強：評級 ≥ 90 且 RS 線離一年高點 20% 以內；弱：評級 < 50 或離一年高點超過 20%；其餘普通
  const RS_DOT = 200;
  function rsVerdict(r, d) {
    if (r == null || d == null) return null;
    if (r < 50 || d < -0.2) return ['w', '弱'];
    return r >= 90 ? ['s', '強'] : ['m', '普通'];
  }

  function rsLegend(i) {
    if (!curPx) return;
    const si = curRS && curRS.si != null ? curRS.si : (curSig ? curPx.idx.get(curSig.d) : null);
    if (i == null) i = si ?? curPx.bars.length - 1;      // 滑鼠不在圖上時，固定顯示訊號日
    const r = curPx.rs[i], L = curRS ? curRS.line[i] : null;
    const lab = r == null ? '<span class="muted">—（上市櫃未滿 240 個交易日）</span>' : `<b style="color:var(--rs)">${r}</b>`;
    const isSig = curRS ? curRS.sigs.has(i) : i === si;       // 選取的或其他訊號日都給判斷
    const D = curRS ? curRS.dist[i] : null, v = isSig && curRS ? rsVerdict(r, D) : null;
    let h = `<b>${isSig ? '訊號日 ' : ''}${curPx.bars[i].t}</b>` +
      (v ? `<span class="rsv ${v[0]}">${v[1]}</span>` : '') +
      `<span><b style="color:var(--rs)">RS 評級</b> ${lab}</span>`;
    if (curRS && L != null) {
      h += D == null ? '<span class="muted">RS 線資料未滿 120 天</span>'
        : `<span>RS 線離一年高點 <b>${D > -0.0005 ? '0%（就在高點）' : '−' + (-D * 100).toFixed(1) + '%'}</b></span>`;
      if (curRS.nh[i]) h += '<span>● 創 200 日新高</span>';
      if (isSig && !curRS.nh[i]) {       // 訊號日沒圓點：之後 10 天內哪天才出現
        for (let k = 1; k <= 10 && i + k < curPx.bars.length; k++) if (curRS.nh[i + k]) {
          h += `<span class="muted">● ${curPx.bars[i + k].t.slice(5).replace('-', '/')} 才創 200 日新高</span>`; break;
        }
      }
      h += `<span class="muted">（÷${IDX_NAME[curRS.key]}）</span>`;
    }
    $('rLegend').innerHTML = h;
  }

  // ---------- 「後來轉強」名單（後台算好，見 scripts/late.py）
  let LATE = null, lateH = 0;
  async function loadLate() {
    let js;
    try { js = await getJSON('data/late.json'); } catch (e) { return; }      // 沒有這個檔就不顯示這一區
    const list = STOCKS.list;
    LATE = new Map();
    for (const r of js.rows) {
      const o = {};
      js.fields.forEach((f, i) => { o[f] = r[i]; });
      const st = list[o.s];
      o.code = st[0]; o.name = st[1]; o.ind = st[3];
      if (!LATE.has(o.d)) LATE.set(o.d, []);
      LATE.get(o.d).push(o);
    }
    const days = js.days.slice().reverse();
    // 最近 20 個交易日全部列出（0 檔也列），更早的只列有股票的日子
    $('lDay').innerHTML = days.filter((d, i) => i < 20 || LATE.has(d))
      .map((d, i) => `<option value="${d}">${d}（${(LATE.get(d) || []).length} 檔）${i === 0 ? ' 最新' : ''}</option>`).join('');
    $('lDay').addEventListener('change', renderLate);
    $('lBody').addEventListener('click', e => {
      const tr = e.target.closest('tr[data-c]');
      if (!tr) return;
      const s = SIGS.find(x => x.code === tr.dataset.c && x.d === tr.dataset.d);
      if (!s) return;
      const i = view.indexOf(s);
      if (i >= 0) select(i);
      else { showChart(s); $('navPos').textContent = '後來轉強名單'; }       // 被目前的篩選條件擋住：只換圖，不動清單
      markLate();
    });
    $('lateBox').classList.remove('hidden');
    $('lInfo').dataset.warn = js.missing.length || js.errors ? '⚠️ 這次有部分股票算不出來（大盤指數資料缺少或計算失敗），名單可能不完整。' : '';
    renderLate();
  }
  // 主題排名：取所屬主題中最好的名次；滑鼠停在上面會列出每個主題
  const lateRk = th => th && th.length ? `<span title="${thTip(th)}">${rkCell({ rk: th[0][1] })}</span>` : rkCell({});
  function renderLate() {
    const rows = LATE.get($('lDay').value) || [];
    $('lBody').innerHTML = rows.length ? rows.map(o => `<tr data-c="${o.code}" data-d="${o.sd}"><td class="l"><b>${o.code}</b></td><td class="l">${o.name}</td>` +
      `<td class="l muted">${o.ind}</td><td class="l">${dShort(o.sd)}</td><td>${o.n}</td><td class="rk">${lateRk(o.ths)}</td><td class="rk">${lateRk(o.thd)}</td><td>${pctSpan(o.g)}</td><td><b style="color:var(--rs)">${o.rs}</b></td>` +
      `<td>${String(o.c)}</td><td>${amtFmt(o.amt)}</td><td>${pctSpan(o.r20)}</td><td>${pctSpan(o.rn)}</td></tr>`).join('')
      : '<tr class="none"><td colspan="13" class="l muted">這一天沒有符合的股票（平均每天約 1 檔，沒有是正常的）</td></tr>';
    $('lInfo').textContent = $('lInfo').dataset.warn || '點一列就會在上方顯示 K 線圖';
    lateH = Math.max(lateH, $('lWrap').offsetHeight);      // 只變高不變矮，換日期時下面的清單不會跳
    $('lWrap').style.minHeight = lateH + 'px';
    markLate();
  }
  function markLate() {
    document.querySelectorAll('#lBody tr[data-c]').forEach(tr =>
      tr.classList.toggle('sel', !!curSig && tr.dataset.c === curSig.code && tr.dataset.d === curSig.d));
  }

  // 訊號日才顯示：所屬主題中排名最前的那個，例如「◆12: 矽智財概念股」；沒有主題顯示「-」
  let sigAt = new Map();
  function themeNote(d) {
    const s = sigAt.get(d);
    if (!s) return '';
    if (!s.rk) return '<span class="muted">-</span>';
    const t = `${s.rk}: ${THEMES[s.th[0][0]]}`;
    return s.rk <= RANK_TOP ? `<span class="hl">◆${t}</span>` : `<span>${t}</span>`;
  }

  function legend(i) {
    idxLegend(i);
    rsLegend(i);
    if (!curPx) return;
    const n = curPx.bars.length;
    if (i == null) i = n - 1;
    const b = curPx.bars[i], p = i > 0 ? curPx.bars[i - 1].c : null;
    const ch = p ? b.c / p - 1 : null;
    $('cLegend').innerHTML = `<b>${b.t}</b><span>開 ${num(b.o)}</span><span>高 ${num(b.h)}</span><span>低 ${num(b.l)}</span>` +
      `<span>收 <b class="${cls(ch)}">${num(b.c)}</b> ${pctSpan(ch, 2)}</span><span>量 ${b.v.toLocaleString()} 張</span>`;
    $('cMA').innerHTML = [5, 10, 20, 60, 120].map(k =>
      `<span style="color:var(--ma${k})">${k}MA ${num(curPx.ma[k][i])}</span>`).join('') + themeNote(b.t);
  }

  // ---------- 事件
  function bindUI() {
    ['fFrom', 'fTo', 'fMarket', 'fTheme'].forEach(id => $(id).addEventListener('change', () => refresh(true)));
    $('fType').addEventListener('change', () => {
      $('fNWrap').classList.toggle('hidden', $('fType').value !== 'cont');
      refresh(true);
    });
    $('fN').addEventListener('input', () => refresh(true));
    let qt;
    $('fQ').addEventListener('input', () => { clearTimeout(qt); qt = setTimeout(() => refresh(false), 200); });
    $('fJump').addEventListener('change', () => {
      const d = $('fJump').value;
      if (!d) return;
      const i = view.findIndex(s => s.d === d);
      if (i >= 0) select(i);
    });
    $('thead').addEventListener('click', e => {
      const th = e.target.closest('th');
      if (!th) return;
      const k = th.dataset.k;
      if (k === sortKey) sortDir = -sortDir;
      else { sortKey = k; sortDir = ['d', 'r5', 'r10', 'r20', 'rn', 'hi', 'chg', 'amt', 't'].includes(k) ? -1 : 1; }
      refresh(false);   // 換排序就回到第一筆
    });
    $('tbody').addEventListener('click', e => {
      const tr = e.target.closest('tr[data-i]');
      if (tr) select(+tr.dataset.i);
    });
    $('iSwitch').addEventListener('click', e => {
      const b = e.target.closest('button');
      if (!b || !curSig) return;
      idxMode = b.dataset.m;
      try { localStorage.setItem('idxMode', idxMode); } catch (err) {}
      if (curPx) showIdx(curSig, curPx, curPx.idx.get(curSig.d));
    });
    $('prevBtn').onclick = () => select(sel - 1);
    $('nextBtn').onclick = () => select(sel + 1);
    $('pgPrev').onclick = () => { page--; renderBody(); };
    $('pgNext').onclick = () => { page++; renderBody(); };
    document.addEventListener('keydown', e => {
      if (/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName) && document.activeElement.type !== 'checkbox') return;
      if (e.key === 'ArrowLeft') { e.preventDefault(); select(sel - 1); }
      if (e.key === 'ArrowRight') { e.preventDefault(); select(sel + 1); }
    });
    $('theme').onclick = () => {
      const light = document.documentElement.dataset.theme !== 'light';
      if (light) document.documentElement.dataset.theme = 'light'; else delete document.documentElement.dataset.theme;
      try { localStorage.setItem('theme', light ? 'light' : 'dark'); } catch (e) {}
      $('themeLabel').textContent = light ? '日間' : '夜間';
      if (curSig) showChart(curSig);
    };
    if (document.documentElement.dataset.theme === 'light') $('themeLabel').textContent = '日間';
    $('checkBox').addEventListener('toggle', loadCheck, { once: true });
  }

  async function loadCheck() {
    let c;
    try { c = await getJSON('data/check.json'); } catch (e) { $('checkBody').textContent = '讀取失敗'; return; }
    const esc = s => String(s).replace(/[&<>]/g, m => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[m]));
    const big = [...c.big].sort((a, b) => a.date < b.date ? 1 : -1);
    let h = `<p>檢查時間 ${c.generated}。抓到新資料 ${c.fresh} / ${c.total} 檔`;
    h += c.reused.length ? `；沿用前一版資料 ${c.reused.length} 檔（${c.reused.slice(0, 30).join('、')}${c.reused.length > 30 ? '…' : ''}）` : '';
    h += c.nodata.length ? `；完全抓不到 ${c.nodata.length} 檔（${c.nodata.slice(0, 30).join('、')}${c.nodata.length > 30 ? '…' : ''}）` : '';
    h += '。</p>';
    h += `<p><b>單日漲跌超過 ±10.5%（台股漲跌幅上限 10%，可能是資料錯誤）：${big.length} 筆</b>` +
      `<br><span>和前一筆資料之間缺了交易日時，上限按天數放寬（缺 1 天約 ±21%）；已排除新上市前 5 天、停牌 3 天以上恢復交易後的前 5 天（這些日子沒有漲跌幅限制）。</span></p>`;
    if (big.length) {
      h += '<table><tr><th>日期</th><th>代號</th><th>公司</th><th>漲跌</th><th>官方比對</th></tr>' +
        big.slice(0, 100).map(x => `<tr><td>${x.date}</td><td>${x.code}</td><td>${esc(x.name)}</td><td class="${cls(x.ret)}">${pct(x.ret)}</td><td class="muted">${{same: '官方漲跌相同（可能是沒有漲跌幅限制的日子）', diff: '和官方不同，但前一筆不是前一個交易日，無法自動修正', none: '官方當天沒有這檔的成交', noref: '官方當天不比價（除權息等）'}[x.off] || '尚未和官方比對'}</td></tr>`).join('') +
        '</table>';
      if (big.length > 100) h += `<p>（只列最近 100 筆）</p>`;
    }
    if (c.repairs && c.repairs.length) {
      const days = c.repairs.filter(x => x.kind === '補缺日'), fix = c.repairs.filter(x => x.kind === '修正價格');
      h += `<p><b>用官方資料（證交所、櫃買中心每日收盤行情）修正：</b>補回 Yahoo 整個市場都缺的交易日 ${days.length} 天` +
        (days.length ? `（${days.map(x => `${x.date} ${x.count} 檔`).join('、')}）` : '') + `；修正價格 ${fix.length} 筆。</p>`;
      if (fix.length) h += '<table><tr><th>日期</th><th>代號</th><th>公司</th><th>Yahoo 當日漲跌</th><th>官方當日漲跌</th><th>修正方式</th></tr>' +
        fix.slice(0, 100).map(x => `<tr><td>${x.date}</td><td>${x.code}</td><td>${esc(x.name)}</td><td>${pct(x.yahoo)}</td><td>${pct(x.official)}</td><td class="muted">${x.how || ''}</td></tr>`).join('') + '</table>';
      h += '<p class="muted">修正方式：「修正單日價格」＝只有那天 Yahoo 打錯（隔天就恢復）；「調整之前的還原價」＝從那天起 Yahoo 整段價格差一個比例（例如減資、配股沒調整好），所以把之前的還原價整段等比例調整，就像處理除權息一樣。</p>';
    }
    if (c.index) {
      h += '<p><b>大盤指數（上方大盤圖）：</b>以證交所、櫃買中心的官方每月歷史行情為主，Yahoo 補官方還沒抓到的日子。</p><ul>';
      for (const k of ['TWII', 'TWOII']) {
        const x = c.index[k];
        if (!x) continue;
        if (x.status !== 'ok') {
          h += `<li>${esc(x.name)}：這次產生失敗（${esc(x.note || '')}），${x.status === 'reused' ? '沿用前一版資料' : '網頁上暫時無法顯示'}。</li>`;
          continue;
        }
        h += `<li>${esc(x.name)}：資料到 ${x.last}；官方 ${x.official_days.toLocaleString()} 天、Yahoo ${x.yahoo_days.toLocaleString()} 天。` +
          `Yahoo 收盤和官方差超過 0.3% 改用官方 ${x.fixed_total} 天${x.fixed.length ? '（' + x.fixed.slice(-10).map(f => `${f.date} Yahoo ${f.yahoo} → 官方 ${f.official}`).join('、') + '）' : ''}；` +
          `Yahoo 缺、用官方補 ${x.filled_total} 天${x.filled.length ? '（' + x.filled.slice(-10).join('、') + '）' : ''}；` +
          `K 線圖期間缺少的交易日 ${x.missing.length} 天${x.missing.length ? '（' + x.missing.slice(-15).join('、') + '）' : ''}` +
          (x.big.length ? `；單日漲跌超過 8%：${x.big.map(b => `${b.date} ${pct(b.ret)}`).join('、')}` : '') +
          (x.note ? `；<b>${esc(x.note)}</b>` : '') + '。</li>';
      }
      h += '</ul>';
      if (c.index_official_failed && c.index_official_failed.length)
        h += `<p class="muted">指數官方資料這次抓失敗的月份：${c.index_official_failed.join('、')}（下次會再試）</p>`;
    }
    if (c.rs) h += `<p><b>RS 評級：</b>最新一天 ${c.rs.last_count.toLocaleString()} 檔有評級（上市櫃未滿 240 個交易日的沒有）。` +
      `自我檢查：用另一種算法獨立重算最新一天 ${(c.rs.check_n || 0).toLocaleString()} 檔的分數，排名順序不一致 <b>${c.rs.check_bad ?? '—'}</b> 處（應該是 0）。</p>`;
    if (c.official && c.official.pending && c.official.pending.length)
      h += `<p>還有 ${c.official.pending.length} 個日子的官方資料這次沒抓完，下次更新會繼續。</p>`;
    if (c.bench_missing && c.bench_missing.length) h += `<p>0050（大盤對照）在 Yahoo 缺少的交易日：${c.bench_missing.join('、')}（這幾天開始或結束的訊號，同期 0050 欄位會空白）</p>`;
    h += `<p>最新交易日沒有成交資料（可能停牌）：${c.stale.length} 檔${c.stale.length ? '（' + c.stale.slice(0, 40).map(x => `${x.code} ${esc(x.name)}`).join('、') + '）' : ''}</p>`;
    h += `<p>期間內有缺少交易日的股票（多半是停牌）：${c.gaps_total} 檔${c.gaps.length ? '，缺最多的：' + c.gaps.slice(0, 15).map(x => `${x.code} ${esc(x.name)} ${x.days} 天`).join('、') : ''}</p>`;
    $('checkBody').innerHTML = h;
  }

  init();
})();
