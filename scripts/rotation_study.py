"""產業輪動圖「★轉強」訊號有效性分析（手動觸發的一次性研究，不影響網站內容）。

在 GitHub Actions 裡用完整的價格資料（2014 年起）跑，結果寫到網站的 data/rot_study.json。
算法和 2026-12-21 在瀏覽器做的第一次分析（只有 2020-12 起的資料）完全相同，
這次多看 2018～2021，並重算 2022～2026 對照第一次的數字。

- 族群指數：同 scripts/rotation.py（當天有成交的成分股漲跌幅等權平均、累乘）；
  單日漲跌超過 ±40% 的個股資料不計（長期停牌後恢復交易等）。
- 比較對象：全市場等權平均；另列 0050（還原、含息）。
- 相對強弱、動能：同 site/rotation.js（EMA → 滾動標準分數；動能＝差值 ÷ 標準差）。
- 訊號日收盤確認、隔天收盤進場；成本 0.47%（手續費 6 折＋證交稅）。
"""
import csv
import math
from collections import defaultdict

import numpy as np

MOMP = {20: 5, 40: 10, 60: 15, 90: 22, 120: 30, 150: 38, 180: 45, 240: 60}   # 動能回看天數＝週期的 1/4
PERIODS = (20, 40, 60, 90, 120, 150, 180, 240)
COST = 0.0047
JUMP = 0.4
SEGMENTS = [("2018-2021", "2018-01-01", "2021-12-31"), ("2022-2026", "2022-01-01", "2099-12-31"),
            ("2022-2024", "2022-01-01", "2024-12-31"), ("2025-2026", "2025-01-01", "2099-12-31"),
            ("2018-2026", "2018-01-01", "2099-12-31")]


# ---------------------------------------------------------------- 基本工具
def rolling_mean(a, n):
    out = np.full(len(a), np.nan)
    if len(a) >= n:
        c = np.cumsum(np.insert(a, 0, 0.0))
        out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def ema(a, n):
    k = 2 / (n + 1)
    out = np.empty(len(a))
    out[0] = a[0]
    for i in range(1, len(a)):
        out[i] = a[i] * k + out[i - 1] * (1 - k)
    return out


def roll_z(a, n, center):
    """100 ＋（a − 過去 n 日平均）÷ 過去 n 日標準差（center=False 時分子不減平均）。視窗內有 NaN 就是 NaN。"""
    L = len(a)
    out = np.full(L, np.nan)
    ok = np.isfinite(a)
    b = np.where(ok, a - 100.0 if center else a, 0.0)          # 減 100 降低數值誤差
    c1 = np.cumsum(np.insert(b, 0, 0.0))
    c2 = np.cumsum(np.insert(b * b, 0, 0.0))
    cnt = np.cumsum(np.insert(ok.astype(float), 0, 0.0))
    if L < n:
        return out
    s1 = c1[n:] - c1[:-n]
    s2 = c2[n:] - c2[:-n]
    k = cnt[n:] - cnt[:-n]
    m = s1 / n
    var = np.maximum(0.0, (s2 - n * m * m) / (n - 1))
    sd = np.sqrt(var)
    cur = b[n - 1:]
    val = np.where(sd > 1e-12, 100 + ((cur - m) if center else cur) / np.where(sd > 1e-12, sd, 1), 100.0)
    out[n - 1:] = np.where(k == n, val, np.nan)
    return out


def rrg(idx, bench, n):
    rs = idx / bench
    x = roll_z(ema(rs, n), n, True)
    m = MOMP[n]
    chg = np.full(len(x), np.nan)
    chg[m:] = x[m:] - x[:-m]
    y = roll_z(chg, n, False)
    return x, y


def chain(r):
    r = np.nan_to_num(r, nan=0.0).copy()
    r[0] = 0.0
    return 100 * np.cumprod(1 + r)


# ---------------------------------------------------------------- 資料
def build(data, stocks, cal, bench_adj, themes_csv, sub_csv, log):
    n = len(cal)
    ci = {d: i for i, d in enumerate(cal)}
    info = {s[0]: s for s in stocks}
    S = {}
    dropped = 0
    for code, rows in data.items():
        listed = info[code][4] if code in info and len(info[code]) > 4 else ""
        ret = np.full(n, np.nan)
        amt = np.zeros(n)
        adj = np.full(n, np.nan)
        first, prev = -1, None
        for d, o, h, l, c, a, v in rows:
            k = ci.get(d)
            if k is None or (listed and d < listed):
                continue
            if first < 0:
                first = k
            adj[k] = a
            if v and v > 0 and c > 0:
                amt[k] = c * v
                if prev:
                    r = a / prev - 1
                    if abs(r) > JUMP:
                        dropped += 1
                    else:
                        ret[k] = r
                prev = a
        if first >= 0:
            a5, a60 = rolling_mean(amt, 5), rolling_mean(amt, 60)
            with np.errstate(invalid="ignore", divide="ignore"):
                vu = ((a60 > 0) & (a5 / a60 >= 1.5)).astype(int)
            S[code] = {"ret": ret, "amt": amt, "adj": adj, "first": first, "vu": vu}
    R = np.vstack([s["ret"] for s in S.values()])
    k = np.sum(~np.isnan(R), axis=0)
    with np.errstate(invalid="ignore"):
        ew = chain(np.where(k > 0, np.nansum(R, axis=0) / np.maximum(k, 1), 0.0))
    e50, last = np.full(n, np.nan), None
    for i, d in enumerate(cal):
        last = bench_adj.get(d, last)
        e50[i] = last if last else np.nan

    def group(code, name, members):
        mem = [c for c in members if c in S]
        if not mem:
            return None
        m = np.vstack([S[c]["ret"] for c in mem])
        kk = np.sum(~np.isnan(m), axis=0)
        with np.errstate(invalid="ignore"):
            r = np.where(kk > 0, np.nansum(m, axis=0) / np.maximum(kk, 1), np.nan)
        nn = np.zeros(n, dtype=int)
        for c in mem:
            nn[S[c]["first"]:] += 1
        return {"code": code, "name": name, "mem": mem, "idx": chain(r),
                "amt": np.sum([S[c]["amt"] for c in mem], axis=0),
                "vu": np.sum([S[c]["vu"] for c in mem], axis=0), "n": nn}

    th = defaultdict(list)
    names = {}
    with open(themes_csv, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            th[r["XQ代碼"]].append(r["代號"].strip())
            names[r["XQ代碼"]] = r["主題"]
    themes = [g for g in (group(c, names[c], th[c]) for c in sorted(th)) if g]
    subs = []
    try:
        with open(sub_csv, encoding="cp950", errors="replace") as fh:
            rd = csv.reader(fh)
            next(rd)
            sg = defaultdict(list)
            for row in rd:
                if len(row) >= 4:
                    sg[row[3]].append(row[0].replace(".TW", "").strip())
        subs = [g for g in (group(k, k, v) for k, v in sg.items() if len(v) >= 5) if g]
    except Exception as e:  # noqa: BLE001
        log(f"  細產業名單讀取失敗：{e}")
    log(f"產業輪動分析：交易日 {n}（{cal[0]} ~ {cal[-1]}），股票 {len(S)} 檔，主題 {len(themes)} 個，細產業 {len(subs)} 群，"
        f"排除單日 ±40% 以上漲跌 {dropped} 筆")
    return S, ew, e50, themes, subs


# ---------------------------------------------------------------- 分析
class Study:
    def __init__(self, cal, S, ew, e50, gs):
        self.cal, self.S, self.B, self.E50, self.gs = cal, S, ew, e50, gs
        self.N = len(cal)
        self.R = {p: [rrg(g["idx"], ew, p) for g in gs] for p in PERIODS}
        self.cache = {}

    def cached(self, key, fn):
        if key not in self.cache:
            self.cache[key] = fn()
        return self.cache[key]

    def span(self, a, b):
        i0 = next((i for i, d in enumerate(self.cal) if d >= a), self.N)
        i1 = max((i for i, d in enumerate(self.cal) if d <= b), default=-1)
        return i0, i1

    # 事件研究
    def onsets(self, cond, min_n=3):
        ev = []
        for gi, g in enumerate(self.gs):
            prev = False
            for t in range(self.N):
                c = g["n"][t] >= min_n and cond(gi, t)
                if c and not prev:
                    ev.append((gi, t))
                prev = c
        return ev

    def all_days(self, min_n=3):
        x = self.R[120]
        return [(gi, t) for gi, g in enumerate(self.gs) for t in range(self.N)
                if g["n"][t] >= min_n and np.isfinite(x[gi][0][t]) and np.isfinite(x[gi][1][t])]

    def fwd(self, ev, h, t0, t1, ent=1):
        """ent=1：訊號隔天收盤進場（實際做得到）；ent=0：訊號當天收盤進場（偏樂觀，收盤前就要先下單）。"""
        ex, by_m, by_y = [], defaultdict(list), defaultdict(list)
        for gi, t in ev:
            if t < t0 or t > t1 or t + ent + h >= self.N:
                continue
            g = self.gs[gi]["idx"]
            a, b = t + ent, t + ent + h
            x = (g[b] / g[a] - 1) - (self.B[b] / self.B[a] - 1)
            ex.append(x)
            by_m[self.cal[t][:7]].append(x)
            by_y[self.cal[t][:4]].append(x)
        if not ex:
            return {"n": 0}
        mm = [float(np.mean(v)) for v in by_m.values()]
        sd = float(np.std(mm, ddof=1)) if len(mm) > 1 else float("nan")
        return {"n": len(ex), "ex": r2(np.mean(ex) * 100), "med": r2(np.median(ex) * 100),
                "hit": r1(np.mean(np.array(ex) > 0) * 100),
                "t": r2(np.mean(mm) / (sd / math.sqrt(len(mm)))) if sd and sd > 0 else None,
                "yr": {y: [len(v), r2(np.mean(v) * 100)] for y, v in sorted(by_y.items())}}

    # 每週排名：最強 1/5 減最弱 1/5
    def xs(self, f, h, t0, t1, step=5, min_n=3, ladder=False, ent=1):
        sp, tops, qs = [], [], []
        for t in range(t0, t1 + 1, step):
            if t + ent + h >= self.N:
                break
            v = []
            for gi, g in enumerate(self.gs):
                if g["n"][t] < min_n:
                    continue
                fv = f(gi, t)
                if fv is None or not np.isfinite(fv):
                    continue
                a, b = t + ent, t + ent + h
                v.append((fv, (g["idx"][b] / g["idx"][a]) - (self.B[b] / self.B[a])))
            if len(v) < 20:
                continue
            v.sort(key=lambda z: z[0])
            q = len(v) // 5
            top = np.mean([z[1] for z in v[-q:]])
            bot = np.mean([z[1] for z in v[:q]])
            sp.append(top - bot)
            tops.append(top)
            if ladder:
                qs.append([np.mean([z[1] for z in v[k * q:(k + 1) * q if k < 4 else len(v)]]) for k in range(5)])
        if len(sp) < 3:
            return None
        eff = len(sp) / max(1, h / step)
        out = {"spread": r2(np.mean(sp) * 100), "t": r2(np.mean(sp) / (np.std(sp, ddof=1) / math.sqrt(eff))),
               "top": r2(np.mean(tops) * 100)}
        if ladder:
            out["q"] = [r2(np.mean([z[k] for z in qs]) * 100) for k in range(5)]   # 最弱 1/5 → 最強 1/5
        return out

    # 投資組合：每 step 天挑分數最高的 K 個主題（等權），隔天收盤進場
    def port(self, score, K, t0, t1, step=5, cost=COST, min_n=3, gs=None, filt=None):
        gs = gs or self.gs
        prev, rets, dates = set(), [], []
        t = t0
        while t + 1 + step <= t1:
            c = []
            for gi, g in enumerate(gs):
                if g["n"][t] < min_n:
                    continue
                s = score(gi, t)
                if s is None or not np.isfinite(s):
                    continue
                c.append((s, gi))
            c.sort(key=lambda z: -z[0])
            pick = [gi for _, gi in c[:K]]
            if filt:
                pick = [gi for gi in pick if filt(gi, t)]
            cur = set(pick)
            if pick:
                r = float(np.mean([gs[gi]["idx"][t + 1 + step] / gs[gi]["idx"][t + 1] - 1 for gi in pick]))
            else:
                r = self.B[t + 1 + step] / self.B[t + 1] - 1      # 沒有主題可買：當天拿全市場等權當作持有現金以外的替代
            chg = len(cur - prev)
            rets.append(r - (chg / len(cur) if cur else 0) * cost)
            dates.append(self.cal[t + 1])
            prev = cur
            t += step
        return rets, dates

    def port_liq(self, score, K, t0, t1, step=5, min_amt=1e7):
        """可交易版：每個主題只買前 20 日平均成交金額 ≥ min_amt 的成分股，用個股還原價算報酬。"""
        prev, rets, dates, ns = set(), [], [], []
        t = t0
        while t + 1 + step <= t1:
            c = sorted(((score(gi, t), gi) for gi, g in enumerate(self.gs)
                        if g["n"][t] >= 3 and np.isfinite(score(gi, t))), key=lambda z: -z[0])
            pick = [gi for _, gi in c[:K]]
            w = defaultdict(float)
            for gi in pick:
                mem = [m for m in self.gs[gi]["mem"]
                       if t >= 19 and self.S[m]["amt"][t - 19:t + 1].mean() >= min_amt and np.isfinite(self.S[m]["adj"][t + 1])]
                for m in mem:
                    w[m] += 1 / len(mem) / len(pick)
            r, ws = 0.0, 0.0
            for m, wt in w.items():
                a = self.S[m]["adj"]
                k = t + 1 + step
                while k > t + 1 and not np.isfinite(a[k]):
                    k -= 1
                r += wt * (a[k] / a[t + 1] - 1)
                ws += wt
            r = r / ws if ws else 0.0
            cur = set(w)
            rets.append(r - (len(cur - prev) / len(cur) if cur else 0) * COST)
            dates.append(self.cal[t + 1])
            ns.append(len(cur))
            prev = cur
            t += step
        return rets, dates, (round(float(np.mean(ns))) if ns else 0)

    def bench_rets(self, S, t0, t1, step=5):
        rets, dates = [], []
        t = t0
        while t + 1 + step <= t1:
            rets.append(S[t + 1 + step] / S[t + 1] - 1)
            dates.append(self.cal[t + 1])
            t += step
        return rets, dates


def perf(rets, dates, t0, t1):
    if not rets:
        return None
    yrs = (t1 - t0) / 245
    eq, pk, mdd = 1.0, 1.0, 0.0
    by_y = defaultdict(lambda: 1.0)
    for r, d in zip(rets, dates):
        eq *= 1 + r
        pk = max(pk, eq)
        mdd = min(mdd, eq / pk - 1)
        by_y[d[:4]] *= 1 + r
    return {"cagr": r1((eq ** (1 / yrs) - 1) * 100), "mdd": r1(mdd * 100),
            "yr": {y: r1((v - 1) * 100) for y, v in sorted(by_y.items())}}


def r1(v):
    return None if v is None or not np.isfinite(v) else round(float(v), 1)


def r2(v):
    return None if v is None or not np.isfinite(v) else round(float(v), 2)


def segment(st, sub_st, t0, t1):
    gs, B = st.gs, st.B
    R20, R60, R120 = st.R[20], st.R[60], st.R[120]
    out = {"from": st.cal[t0], "to": st.cal[t1]}

    def star(R, w=11):
        return lambda gi, t: t >= w and R[gi][0][t] >= 100 and R[gi][1][t] >= 100 and R[gi][0][t - w] < 100

    def avg(a, t, k):
        return a[t - k + 1:t + 1].mean() if t - k + 1 >= 0 else np.nan

    def vr(gi, t):
        a, b = avg(gs[gi]["amt"], t, 5), avg(gs[gi]["amt"], t, 60)
        return a / b if b > 0 else np.nan

    def vu(gi, t):
        return gs[gi]["vu"][t] / gs[gi]["n"][t] if gs[gi]["n"][t] else np.nan

    def hot(gi, t):
        return vr(gi, t) >= 1.5 or (vu(gi, t) >= 0.33 and gs[gi]["vu"][t] >= 1)

    def rel(gi, t, k):
        g = gs[gi]["idx"]
        return (g[t] / g[t - k]) / (B[t] / B[t - k]) - 1 if t - k >= 0 else np.nan

    # 1. 事件研究
    s60 = star(R60)
    rules = {
        "star60(現行)": s60,
        "star20": star(R20),
        "star120": star(R120),
        "star60+量放大": lambda gi, t: s60(gi, t) and hot(gi, t),
        "star60+x120>100": lambda gi, t: s60(gi, t) and R120[gi][0][t] >= 100,
        "進入改善60": lambda gi, t: R60[gi][0][t] < 100 and R60[gi][1][t] >= 100,
        "x120上穿101": lambda gi, t: R120[gi][0][t] >= 101,
        "領先120": lambda gi, t: R120[gi][0][t] >= 100 and R120[gi][1][t] >= 100,
    }
    alld = st.cached("all", st.all_days)
    ev = {"隨機主題日（基準）": {h: st.fwd(alld, h, t0, t1) for h in (5, 10, 20, 40, 60)}}
    for k, f in rules.items():
        e = st.cached(k, lambda f=f: st.onsets(f))
        ev[k] = {h: st.fwd(e, h, t0, t1) for h in ((5, 10, 20, 40, 60) if k == "star60(現行)" else (20, 60))}
    out["events"] = ev

    # 2. 排名預測力
    feats = {
        "x20": lambda gi, t: R20[gi][0][t], "y20": lambda gi, t: R20[gi][1][t],
        "x60": lambda gi, t: R60[gi][0][t], "y60": lambda gi, t: R60[gi][1][t],
        "x120": lambda gi, t: R120[gi][0][t], "y120": lambda gi, t: R120[gi][1][t],
        "r20": lambda gi, t: rel(gi, t, 20), "r60": lambda gi, t: rel(gi, t, 60),
        "r120": lambda gi, t: rel(gi, t, 120), "r250": lambda gi, t: rel(gi, t, 250),
        "vr": vr, "vu": vu,
        "d60": lambda gi, t: math.hypot(R60[gi][0][t] - 100, R60[gi][1][t] - 100),
        "sp60": lambda gi, t: ((R60[gi][0][t] - R60[gi][0][t - 9]) + (R60[gi][1][t] - R60[gi][1][t - 9])) / math.sqrt(2) / 9 if t >= 9 else np.nan,
    }
    out["xs20"] = {k: st.xs(f, 20, t0, t1) for k, f in feats.items()}
    out["xs60"] = {k: st.xs(feats[k], 60, t0, t1) for k in ("x60", "y60", "x120", "y120", "r120", "r250")}

    # 3. 投資組合
    P = {}
    P["0050"] = perf(*st.bench_rets(st.E50, t0, t1), t0, t1)
    P["全市場等權"] = perf(*st.bench_rets(B, t0, t1), t0, t1)
    P["全部主題平均"] = perf(*st.port(lambda gi, t: 0, 999, t0, t1, cost=0), t0, t1)

    def star_now(gi, t):
        x, y = R60[gi]
        if not (x[t] >= 100 and y[t] >= 100):
            return None
        for k in range(12):
            tt = t - k
            if tt >= 11 and x[tt] >= 100 and y[tt] >= 100 and x[tt - 11] < 100:
                return 1.0
        return None
    P["現行★轉強（持有有★的主題）"] = perf(*st.port(star_now, 999, t0, t1), t0, t1)
    x120 = lambda gi, t: R120[gi][0][t]  # noqa: E731
    for K in (5, 10, 20):
        P[f"x120 前{K}"] = perf(*st.port(x120, K, t0, t1), t0, t1)
    P["x60 前20"] = perf(*st.port(lambda gi, t: R60[gi][0][t], 20, t0, t1), t0, t1)
    P["r120 前20"] = perf(*st.port(lambda gi, t: rel(gi, t, 120), 20, t0, t1), t0, t1)
    P["x120 前20 成本加倍"] = perf(*st.port(x120, 20, t0, t1, cost=2 * COST), t0, t1)
    P["x120 前20 每月換"] = perf(*st.port(x120, 20, t0, t1, step=20), t0, t1)
    P["x120 前20 只用5檔以上主題"] = perf(*st.port(x120, 20, t0, t1, min_n=5), t0, t1)
    P["x120 前20 中只留動能≥100"] = perf(*st.port(x120, 20, t0, t1, filt=lambda gi, t: R120[gi][1][t] >= 100), t0, t1)
    P["x120 前20 中只留動能<100"] = perf(*st.port(x120, 20, t0, t1, filt=lambda gi, t: R120[gi][1][t] < 100), t0, t1)
    old = [i for i, g in enumerate(gs) if g["code"] < "J001450"]
    oldset = set(old)
    P["x120 前20 排除8個新題材"] = perf(*st.port(lambda gi, t: R120[gi][0][t] if gi in oldset else None, 20, t0, t1), t0, t1)
    for K, ma in ((20, 1e7), (5, 1e7), (20, 5e7)):
        rr, dd, ns = st.port_liq(x120, K, t0, t1, min_amt=ma)
        p = perf(rr, dd, t0, t1)
        if p:
            p["avg_stocks"] = ns
        P[f"x120 前{K} 可交易（成交額≥{int(ma / 1e4)}萬）"] = p
    if sub_st:
        sx = lambda gi, t: sub_st.R[120][gi][0][t]  # noqa: E731
        P["細產業 x120 前20"] = perf(*sub_st.port(sx, 20, t0, t1), t0, t1)
        P["細產業 x120 前10"] = perf(*sub_st.port(sx, 10, t0, t1), t0, t1)
        P["細產業 全部平均"] = perf(*sub_st.port(lambda gi, t: 0, 999, t0, t1, cost=0), t0, t1)
    out["portfolio"] = P

    # 4. 統計：每週超額報酬的 t 值、前後兩半
    rr, dd = st.port(x120, 20, t0, t1)
    b50, _ = st.bench_rets(st.E50, t0, t1)
    bew, _ = st.bench_rets(B, t0, t1)
    e50 = np.array(rr) - np.array(b50)
    eew = np.array(rr) - np.array(bew)
    half = len(rr) // 2

    def cg(x):
        e = float(np.prod(1 + np.array(x)))
        return r1((e ** (52 / len(x)) - 1) * 100) if x else None
    out["stats"] = {"weeks": len(rr),
                    "ann_ex_0050": r1(e50.mean() * 52 * 100), "t_0050": r2(e50.mean() / (e50.std(ddof=1) / math.sqrt(len(e50)))),
                    "week_win_0050": r1((e50 > 0).mean() * 100),
                    "ann_ex_ew": r1(eew.mean() * 52 * 100), "t_ew": r2(eew.mean() / (eew.std(ddof=1) / math.sqrt(len(eew)))),
                    "half_date": dd[half] if rr else None,
                    "half1": [cg(rr[:half]), cg(b50[:half])], "half2": [cg(rr[half:]), cg(b50[half:])]}
    out["universe"] = {"stocks_at_start": int(sum(1 for s in st.S.values() if s["first"] <= t0)),
                       "themes_with_3plus": int(sum(1 for g in gs if g["n"][t0] >= 3)),
                       "theme_members_at_start": int(sum(g["n"][t0] for g in gs))}
    return out


def round3(st, t0, t1):
    """第三輪（2026-12-21）：(A) 計算週期掃描；(B) 縱軸「動能」細看；(C) ★轉強的短線（1～10 天）。"""
    gs, B, R = st.gs, st.B, st.R
    out = {}
    # (A) 計算週期掃描：橫軸（相對強弱）排名的預測力、前 20 名組合
    A = {}
    for p in PERIODS:
        fx = lambda gi, t, p=p: R[p][gi][0][t]  # noqa: E731
        rr, dd = st.port(fx, 20, t0, t1)
        b50, _ = st.bench_rets(st.E50, t0, t1)
        e50 = np.array(rr) - np.array(b50)
        A[p] = {"xs20": st.xs(fx, 20, t0, t1, ladder=True), "xs60": st.xs(fx, 60, t0, t1),
                "top20": perf(rr, dd, t0, t1), "top10": perf(*st.port(fx, 10, t0, t1), t0, t1),
                "t_0050": r2(e50.mean() / (e50.std(ddof=1) / math.sqrt(len(e50)))) if len(e50) > 2 else None}
    out["periods"] = A
    # (B) 縱軸動能：各週期、各持有天數的排名預測力（含五等分），以及「只看比大盤強的主題」時動能有沒有用
    Bv = {}
    for p in (20, 60, 120):
        fy = lambda gi, t, p=p: R[p][gi][1][t]  # noqa: E731
        d = {f"h{h}": st.xs(fy, h, t0, t1, ladder=(h in (5, 20))) for h in (3, 5, 10, 20, 60)}
        d["h5_當天進場"] = st.xs(fy, 5, t0, t1, ent=0)
        # 只在 x ≥ 100（比大盤強）的主題裡比動能高低
        fyc = lambda gi, t, p=p: R[p][gi][1][t] if R[p][gi][0][t] >= 100 else None  # noqa: E731
        d["h20_只看x≥100"] = st.xs(fyc, 20, t0, t1)
        # 動能的變化（最近 5 天動能升多少）
        fdy = lambda gi, t, p=p: R[p][gi][1][t] - R[p][gi][1][t - 5] if t >= 5 else None  # noqa: E731
        d["動能5日變化_h10"] = st.xs(fdy, 10, t0, t1)
        Bv[p] = d
    # 在 120 日前 20 名裡，用 60 日動能再挑：動能前一半 vs 後一半
    x120 = lambda gi, t: R[120][gi][0][t]  # noqa: E731
    for p in (20, 60, 120):
        def filt_hi(gi, t, p=p):
            return R[p][gi][1][t] >= 100
        def filt_lo(gi, t, p=p):
            return R[p][gi][1][t] < 100
        Bv[f"前20名中_動能{p}≥100"] = perf(*st.port(x120, 20, t0, t1, filt=filt_hi), t0, t1)
        Bv[f"前20名中_動能{p}<100"] = perf(*st.port(x120, 20, t0, t1, filt=filt_lo), t0, t1)
    out["y"] = Bv
    # (C) ★轉強短線：1、2、3、5、10 天；當天收盤進場（樂觀）與隔天收盤進場（實際）
    C = {}
    alld = st.cached("all", st.all_days)
    C["隨機主題日"] = {f"h{h}": [st.fwd(alld, h, t0, t1, ent=0).get("ex"), st.fwd(alld, h, t0, t1, ent=1).get("ex")] for h in (1, 2, 3, 5, 10)}
    rk = {}
    def is_top(gi, t):
        if t not in rk:
            v = sorted(((R[120][g][0][t], g) for g in range(len(gs)) if gs[g]["n"][t] >= 3 and np.isfinite(R[120][g][0][t])), reverse=True)
            rk[t] = {g for _, g in v[:20]}
        return gi in rk[t]
    for p in (20, 60, 120):
        f = lambda gi, t, p=p: t >= 11 and R[p][gi][0][t] >= 100 and R[p][gi][1][t] >= 100 and R[p][gi][0][t - 11] < 100  # noqa: E731
        e = st.cached(f"r3star{p}", lambda f=f: st.onsets(f))
        C[f"★{p}"] = {f"h{h}": [st.fwd(e, h, t0, t1, ent=0), st.fwd(e, h, t0, t1, ent=1)] for h in (1, 2, 3, 5, 10)}
    f60 = lambda gi, t: t >= 11 and R[60][gi][0][t] >= 100 and R[60][gi][1][t] >= 100 and R[60][gi][0][t - 11] < 100 and is_top(gi, t)  # noqa: E731
    e = st.cached("r3star60top", lambda: st.onsets(f60))
    C["★60且在120日前20名"] = {f"h{h}": [st.fwd(e, h, t0, t1, ent=0), st.fwd(e, h, t0, t1, ent=1)] for h in (1, 3, 5, 10, 20)}
    out["star_short"] = C
    return out


ROUNDS = {"5"}   # 這次要跑哪幾輪（前三輪的結論已記在 README，要重跑時把 "1-3" 加回來）


def run(data, stocks, cal, bench_adj, themes_csv, sub_csv, log):
    S, ew, e50, themes, subs = build(data, stocks, cal, bench_adj, themes_csv, sub_csv, log)
    st = Study(cal, S, ew, e50, themes)
    res = {"cal": [cal[0], cal[-1]], "segments": {}}
    # themes/xq_subindustry.csv 的細產業經用戶查證不可信（2026-12-21），不再用於分析
    sub_st = None
    if "4" in ROUNDS:
        res["round4"] = round4(st, data, stocks, log, sub_st)
    if "5" in ROUNDS:
        res["round5"] = round5(st, data, stocks, log)
    if "1-3" not in ROUNDS:
        return res
    for name, a, b in SEGMENTS:
        t0, t1 = st.span(a, b)
        if t1 - t0 < 60:
            continue
        res["segments"][name] = segment(st, sub_st, t0, t1)
        if name in ("2018-2021", "2022-2026", "2018-2026"):
            res["segments"][name]["round3"] = round3(st, t0, t1)
            r3 = res["segments"][name]["round3"]
            log(f"  [{name}] 第三輪：週期掃描 前20名年化 " + "、".join(f"{p}日 {r3['periods'][p]['top20']['cagr']}%" for p in PERIODS))
        seg = res["segments"][name]
        s = seg["events"]["star60(現行)"][20]
        bse = seg["events"]["隨機主題日（基準）"][20]
        p = seg["portfolio"]
        log(f"  [{name}] ★轉強 20 天超額 {s.get('ex')}%（{s.get('n')} 次，勝率 {s.get('hit')}%）vs 隨機主題日 {bse.get('ex')}%；"
            f"x120 排名預測力 {seg['xs20']['x120']}；"
            f"x120 前20 年化 {p['x120 前20']['cagr']}% vs 0050 {p['0050']['cagr']}%、主題平均 {p['全部主題平均']['cagr']}%、"
            f"★轉強組合 {p['現行★轉強（持有有★的主題）']['cagr']}%；對 0050 t {seg['stats']['t_0050']}、對等權 t {seg['stats']['t_ew']}")
    return res


# ---------------------------------------------------------------- 第四輪（2026-12-21）：均線發散突破訊號 × 強勢主題
SEG4 = [("2018-2021", "2018-01-01", "2021-12-31"), ("2020-2023", "2020-01-01", "2023-12-31"),
        ("2022-2026", "2022-01-01", "2099-12-31"), ("2018-2026", "2018-01-01", "2099-12-31")]
LIMIT_UP = 0.095      # 進場那天收盤漲 ≥ 9.5%（大多是漲停）視為買不到，排除
MIN_AMT = 1e7         # 前 20 日平均成交金額 ≥ 1,000 萬（和交易模擬預設一樣）


def round4(st, data, stocks, log, sub_st=None):
    """均線發散突破的訊號，如果股票屬於「120 日強度排名前 20 名」的主題，事後表現是不是比較好？

    規則：訊號隔天收盤買（那天收盤漲 ≥ 9.5% 視為買不到），持有 5／10／20／60 個交易日；
    和全市場等權平均、0050 比；主題排名用訊號當天收盤後就知道的資料（沒有偷看未來）。
    """
    import signals as SG
    cal, N, gs, S = st.cal, st.N, st.gs, st.S
    ci = {d: i for i, d in enumerate(cal)}
    info = {s[0]: s for s in stocks}
    # 每個主題每天的 120 日排名、縱軸
    G = len(gs)
    X = np.vstack([st.R[120][g][0] for g in range(G)])
    Y = np.vstack([st.R[120][g][1] for g in range(G)])
    NN = np.vstack([g["n"] for g in gs])
    ok = np.isfinite(X) & (NN >= 3)
    key = np.where(ok, -X, np.inf)
    rank = np.argsort(np.argsort(key, axis=0), axis=0) + 1
    rank = np.where(ok, rank, 10 ** 6)
    mem_of = defaultdict(list)
    for g in range(G):
        for c in gs[g]["mem"]:
            mem_of[c].append(g)

    # XQ 細產業（每檔股票一個細產業；只用 5 檔以上的細產業）的 120 日排名：補「不屬於任何主題」的股票
    def group_rank(sst):
        gg = sst.gs
        Xs = np.vstack([sst.R[120][g][0] for g in range(len(gg))])
        Ns = np.vstack([g["n"] for g in gg])
        oks = np.isfinite(Xs) & (Ns >= 3)
        rk = np.argsort(np.argsort(np.where(oks, -Xs, np.inf), axis=0), axis=0) + 1
        return np.where(oks, rk, 10 ** 6)
    sub_rank, sub_of = None, {}
    if sub_st is not None:
        sub_rank = group_rank(sub_st)
        for g, grp in enumerate(sub_st.gs):
            for c in grp["mem"]:
                sub_of[c] = g
    # 每檔股票：還原價（對齊交易日）、20 日均額、訊號
    ev = []          # (code, t, type, best_rank, best_is_ur, liquid)
    px = {}
    for code, rows in data.items():
        if code not in S or not rows or len(rows) < 130:
            continue
        listed = info[code][4] if code in info and len(info[code]) > 4 else ""
        adj = np.array([r[5] for r in rows], dtype=float)
        res = SG.compute_stock(adj)
        px[code] = S[code]["adj"]
        a20 = rolling_mean(S[code]["amt"], 20)
        for k in np.nonzero(res["sig"])[0]:
            d = rows[k][0]
            if d < "2018-01-01" or (listed and d < listed) or d not in ci:
                continue
            t = ci[d]
            gl = mem_of.get(code, [])
            if gl:
                rr = [(rank[g, t], g) for g in gl]
                br, bg = min(rr)
                ur = bool(br <= 20 and Y[bg, t] >= 100)
                ur_any = any(rank[g, t] <= 20 and Y[g, t] >= 100 for g in gl)
            else:
                br, ur, ur_any = None, False, False
            sg = sub_of.get(code)
            sr = int(sub_rank[sg, t]) if sg is not None and sub_rank[sg, t] < 10 ** 6 else None
            ev.append((code, t, int(res["type"][k]), br, ur_any, bool(a20[t] >= MIN_AMT), sr))
    log(f"  第四輪：訊號 {len(ev)} 筆（2018 起，含連續）")

    def ret(code, a, b):
        p = px[code]
        if b >= N or not np.isfinite(p[a]):
            return None
        j = b
        while j > a and not np.isfinite(p[j]):
            j -= 1
        return p[j] / p[a] - 1

    def entry_ok(code, t):
        a = t + 1
        if a >= N:
            return False
        p = px[code]
        if not np.isfinite(p[a]):
            return False
        j = t
        while j >= 0 and not np.isfinite(p[j]):
            j -= 1
        return j >= 0 and p[a] / p[j] - 1 < LIMIT_UP

    groups = {
        "全部訊號": lambda e: True,
        "屬於前20名主題": lambda e: e[3] is not None and e[3] <= 20,
        "屬於前10名主題": lambda e: e[3] is not None and e[3] <= 10,
        "屬於前5名主題": lambda e: e[3] is not None and e[3] <= 5,
        "前20名且在右上": lambda e: e[4],
        "有主題但不在前20名": lambda e: e[3] is not None and e[3] > 20,
        "主題排名21~50": lambda e: e[3] is not None and 21 <= e[3] <= 50,
        "主題排名51~100": lambda e: e[3] is not None and 51 <= e[3] <= 100,
        "主題排名100以後": lambda e: e[3] is not None and e[3] > 100,
        "不屬於任何主題": lambda e: e[3] is None,
        "屬於前20名細產業": lambda e: e[6] is not None and e[6] <= 20,
        "主題或細產業前20名": lambda e: (e[3] is not None and e[3] <= 20) or (e[6] is not None and e[6] <= 20),
        "無主題_細產業前20名": lambda e: e[3] is None and e[6] is not None and e[6] <= 20,
        "無主題_細產業不在前20名": lambda e: e[3] is None and not (e[6] is not None and e[6] <= 20),
    }

    def evstats(sel, h, t0, t1):
        xs, x50, raw, by_m, by_y = [], [], [], defaultdict(list), defaultdict(list)
        for e in sel:
            code, t = e[0], e[1]
            if t < t0 or t > t1 or t + 1 + h >= N or not entry_ok(code, t):
                continue
            a, b = t + 1, t + 1 + h
            r = ret(code, a, b)
            if r is None:
                continue
            r -= COST
            x = r - (st.B[b] / st.B[a] - 1)
            raw.append(r); xs.append(x)
            if np.isfinite(st.E50[a]) and np.isfinite(st.E50[b]):
                x50.append(r - (st.E50[b] / st.E50[a] - 1))
            by_m[cal[t][:7]].append(x); by_y[cal[t][:4]].append(x)
        if len(xs) < 5:
            return {"n": len(xs)}
        mm = [float(np.mean(v)) for v in by_m.values()]
        sd = float(np.std(mm, ddof=1)) if len(mm) > 1 else 0
        return {"n": len(xs), "raw": r2(np.mean(raw) * 100), "ex": r2(np.mean(xs) * 100), "med": r2(np.median(xs) * 100),
                "ex50": r2(np.mean(x50) * 100) if x50 else None, "hit": r1(np.mean(np.array(xs) > 0) * 100),
                "t": r2(np.mean(mm) / (sd / math.sqrt(len(mm)))) if sd > 0 else None,
                "yr": {y: [len(v), r2(np.mean(v) * 100)] for y, v in sorted(by_y.items())}}

    # 比較用：前 20 名主題的「全部成分股」（不管有沒有訊號），每週取樣一次
    def theme_members_baseline(h, t0, t1, top=20):
        xs = []
        for t in range(t0, t1 + 1, 5):
            if t + 1 + h >= N:
                break
            top_g = [g for g in range(G) if rank[g, t] <= top]
            seen = set()
            for g in top_g:
                for c in gs[g]["mem"]:
                    if c in seen or c not in px:
                        continue
                    seen.add(c)
                    r = ret(c, t + 1, t + 1 + h)
                    if r is None:
                        continue
                    xs.append(r - COST - (st.B[t + 1 + h] / st.B[t + 1] - 1))
        return {"n": len(xs), "ex": r2(np.mean(xs) * 100) if xs else None}

    # 「每日分批」組合：每天買進當天的訊號（等權），持有 H 天；所有持股每天等權，沒有持股時放現金
    codes = list(px)
    cidx = {c: i for i, c in enumerate(codes)}
    RM = np.nan_to_num(np.vstack([S[c]["ret"] for c in codes]).astype(np.float32))   # 每天漲跌（沒交易＝0）

    def portfolio(sel, H, t0, t1):
        diff = np.zeros((len(codes), N + 1), dtype=np.int32)
        ent = np.zeros(N + 1)
        for e in sel:
            if t0 <= e[1] <= t1 and e[1] + 1 < N and entry_ok(e[0], e[1]):
                a = e[1] + 1                      # 這天收盤買進，持有 a+1 ~ a+H
                ci_ = cidx[e[0]]
                diff[ci_, a + 1] += 1
                diff[ci_, min(N, a + H + 1)] -= 1
                ent[a + 1] += 1
        cnt = np.cumsum(diff[:, :N], axis=1)
        n = cnt.sum(axis=0).astype(float)
        sr = (cnt * RM).sum(axis=0)
        with np.errstate(invalid="ignore", divide="ignore"):
            dly = np.where(n > 0, (sr - COST * ent[:N]) / np.maximum(n, 1), 0.0)
        lo, hi = t0 + 1, min(t1, N - 1)
        if hi <= lo:
            return None
        daily = dly[lo:hi + 1]
        dates = cal[lo:hi + 1]
        v = np.cumprod(1 + daily)
        yrs = len(daily) / 245
        yr = {}
        for y in sorted({d[:4] for d in dates}):
            ii = [k for k, d in enumerate(dates) if d[:4] == y]
            v0 = v[ii[0] - 1] if ii[0] > 0 else 1.0
            yr[y] = r1((v[ii[-1]] / v0 - 1) * 100)
        mdd = float(np.min(v / np.maximum.accumulate(v) - 1))
        return {"cagr": r1((v[-1] ** (1 / yrs) - 1) * 100), "mdd": r1(mdd * 100), "yr": yr,
                "avg_hold": r1(float(n[lo:hi + 1].mean()))}

    def bench_perf(arr, t0, t1):
        a, b = t0, min(t1, N - 1)
        v = arr[a:b + 1] / arr[a]
        yrs = (b - a) / 245
        mdd = float(np.min(v / np.maximum.accumulate(v) - 1))
        yr = {}
        for y in sorted({cal[i][:4] for i in range(a, b + 1)}):
            ii = [i for i in range(a, b + 1) if cal[i][:4] == y]
            yr[y] = r1((arr[ii[-1]] / arr[max(a, ii[0] - 1)] - 1) * 100)
        return {"cagr": r1(((v[-1]) ** (1 / yrs) - 1) * 100), "mdd": r1(mdd * 100), "yr": yr}

    out = {"rules": "訊號隔天收盤買（當天收盤漲≥9.5%視為買不到）；報酬已扣一次買賣成本 0.47%；ex＝減全市場等權同期漲幅；ex50＝減 0050；"
                    "流動性＝訊號當天前 20 日平均成交金額 ≥ 1,000 萬；主題排名＝訊號當天的 120 日強度排名（和網站 ◆ 相同）"}
    for name, a, b in SEG4:
        t0, t1 = st.span(a, b)
        seg = {}
        for liq in (False, True):
            base = [e for e in ev if (e[5] or not liq)]
            for typ in ("全部", "首次"):
                pool = [e for e in base if typ == "全部" or e[2] == SG.TYPE_FIRST]
                key = f"{'成交額≥1000萬' if liq else '不限成交額'}_{typ}"
                seg[key] = {gname: {f"h{h}": evstats([e for e in pool if f(e)], h, t0, t1) for h in (5, 10, 20, 60, 120)}
                            for gname, f in groups.items()}
        seg["比較_前20名主題全部成分股"] = {f"h{h}": theme_members_baseline(h, t0, t1) for h in (5, 10, 20, 60, 120)}
        liqev = [e for e in ev if e[5]]
        PG = ("全部訊號", "屬於前20名主題", "主題排名21~50", "有主題但不在前20名", "不屬於任何主題",
              "屬於前20名細產業", "主題或細產業前20名", "無主題_細產業前20名", "無主題_細產業不在前20名")
        for typ in ("全部", "首次"):
            pool = [e for e in liqev if typ == "全部" or e[2] == SG.TYPE_FIRST]
            for H in (20, 60, 120):
                seg[f"組合_{typ}_持有{H}天_成交額≥1000萬"] = {g: portfolio([e for e in pool if groups[g](e)], H, t0, t1) for g in PG}
        seg["組合_每日分批20天_成交額≥1000萬"] = seg["組合_全部_持有20天_成交額≥1000萬"]
        seg["組合_0050"] = bench_perf(st.E50, t0, t1)
        seg["組合_全市場等權"] = bench_perf(st.B, t0, t1)
        out[name] = seg
        g = seg["成交額≥1000萬_全部"]
        log(f"  [{name}] 第四輪 20 天超額（成交額≥1000萬）：全部 {g['全部訊號']['h20'].get('ex')}%（{g['全部訊號']['h20'].get('n')} 筆）、"
            f"前20名主題 {g['屬於前20名主題']['h20'].get('ex')}%（{g['屬於前20名主題']['h20'].get('n')} 筆）、"
            f"不在前20 {g['有主題但不在前20名']['h20'].get('ex')}%、無主題 {g['不屬於任何主題']['h20'].get('ex')}%；"
            f"組合年化 全部 {(seg['組合_每日分批20天_成交額≥1000萬']['全部訊號'] or {}).get('cagr')}%、"
            f"前20名主題 {(seg['組合_每日分批20天_成交額≥1000萬']['屬於前20名主題'] or {}).get('cagr')}%、0050 {seg['組合_0050']['cagr']}%")
        for H in (20, 60, 120):
            pf = seg[f"組合_首次_持有{H}天_成交額≥1000萬"]
            log(f"    首次・持有{H}天 年化：" + "、".join(f"{g} {(pf[g] or {}).get('cagr')}%" for g in PG))
    return out


# ---------------------------------------------------------------- 沒有對應到任何精選主題的股票（給用戶到 XQ 核對）
def unmapped(data, stocks, themes_csv, http_get, log):
    """列出不在任何 XQ 精選主題裡的股票：代號、名稱、市場、產業、最新股價、資本額、市值、20 日均成交。

    資本額、發行股數來自證交所／櫃買中心 OpenAPI 的公司基本資料；抓不到就留空。
    """
    have = set()
    with open(themes_csv, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            have.add(r["代號"].strip())
    basic = {}
    for url in ("https://openapi.twse.com.tw/v1/opendata/t187ap03_L",
                "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"):
        try:
            rows = http_get(url, timeout=60).json()
            if not rows:
                continue
            ks = list(rows[0].keys())
            kc = next(k for k in ks if "代號" in k or "Code" in k)
            kcap = next((k for k in ks if "資本額" in k or "Capital" in k), None)
            ksh = next((k for k in ks if "股數" in k or "IssueShares" in k or "Shares" in k), None)
            for r in rows:
                def num(k):
                    try:
                        return float(str(r.get(k, "")).replace(",", "")) if k else None
                    except ValueError:
                        return None
                basic[str(r[kc]).strip()] = (num(kcap), num(ksh))
            log(f"  公司基本資料：{url.split('/')[2]} {len(rows)} 筆（欄位：{kc}／{kcap}／{ksh}）")
        except Exception as e:  # noqa: BLE001
            log(f"  公司基本資料抓取失敗 {url}：{e}")
    out = []
    for s in stocks:
        code, name, market, ind = s[:4]
        if code in have:
            continue
        rows = data.get(code) or []
        price = rows[-1][4] if rows else None
        last = rows[-1][0] if rows else ""
        amt = [r[4] * r[6] for r in rows[-20:] if r[6]]
        cap, sh = basic.get(code, (None, None))
        if not sh and cap:
            sh = cap / 10
        mcap = price * sh if price and sh else None
        out.append({"代號": code, "名稱": name, "市場": "上市" if market == 0 else "上櫃", "產業": ind, "最新股價": price, "資料日期": last,
                    "資本額(億)": round(cap / 1e8, 2) if cap else None,
                    "市值(億)": round(mcap / 1e8, 1) if mcap else None,
                    "20日均成交(億)": round(sum(amt) / len(amt) / 1e8, 2) if amt else None})
    out.sort(key=lambda r: -(r["市值(億)"] or 0))
    log(f"  沒有對應到精選主題的股票：{len(out)} 檔（全部 {len(stocks)} 檔）")
    return out


# ---------------------------------------------------------------- 第五輪（2026-12-22）：均線排列的長均線 100／120／150／200 日
LONG_MAS = (100, 120, 150, 200)


def signal_variant(adj, long_n):
    """和 signals.compute_stock 相同，只把條件 1 的 120MA 換成 long_n 日均線。long_n=120 必須和網站完全相同。"""
    import signals as SG
    c = np.asarray(adj, dtype=float)
    ma = {n: SG.moving_average(c, n) for n in (5, 10, 20, 60, long_n)}
    s5, s10, s20 = (SG.shift_ratio(ma[n], SG.SLOPE_K) for n in (5, 10, 20))
    pmax = SG.prior_max(c, SG.BREAK_N)
    with np.errstate(invalid="ignore"):
        sig = ((ma[20] > ma[60]) & (ma[60] > ma[long_n]) & (c > pmax)
               & (s5 > 0) & (s10 > 0) & (s20 > 0) & (s5 > s10) & (s5 > s20))
    typ, _ = SG.classify(sig)
    return sig, typ


def round5(st, data, stocks, log):
    """均線排列「20MA > 60MA > N 日線」的 N 換成 100／120／150／200，首次訊號的事後表現比較。"""
    import signals as SG
    cal, N, gs, S = st.cal, st.N, st.gs, st.S
    ci = {d: i for i, d in enumerate(cal)}
    info = {s[0]: s for s in stocks}
    G = len(gs)
    X = np.vstack([st.R[120][g][0] for g in range(G)])
    NN = np.vstack([g["n"] for g in gs])
    ok = np.isfinite(X) & (NN > 0)          # 和網站 ◆ 相同（有成分股資料就排名）
    rank = np.where(ok, np.argsort(np.argsort(np.where(ok, -X, np.inf), axis=0), axis=0) + 1, 10 ** 6)
    mem_of = defaultdict(list)
    for g in range(G):
        for c in gs[g]["mem"]:
            mem_of[c].append(g)
    codes = [c for c in data if c in S]
    cidx = {c: i for i, c in enumerate(codes)}
    px = {c: S[c]["adj"] for c in codes}
    RM = np.nan_to_num(np.vstack([S[c]["ret"] for c in codes]).astype(np.float32))
    a20 = {c: rolling_mean(S[c]["amt"], 20) for c in codes}

    def entry_ok(code, t):
        a = t + 1
        if a >= N or not np.isfinite(px[code][a]):
            return False
        p, j = px[code], t
        while j >= 0 and not np.isfinite(p[j]):
            j -= 1
        return j >= 0 and p[a] / p[j] - 1 < LIMIT_UP

    def fwd_ex(code, t, h):
        a, b = t + 1, t + 1 + h
        if b >= N:
            return None
        p, j = px[code], b
        while j > a and not np.isfinite(p[j]):
            j -= 1
        if not np.isfinite(p[a]):
            return None
        r = p[j] / p[a] - 1 - COST
        return r - (st.B[b] / st.B[a] - 1), r - (st.E50[b] / st.E50[a] - 1)

    def portfolio(sel, H, t0, t1):
        diff = np.zeros((len(codes), N + 1), dtype=np.int32)
        ent = np.zeros(N + 1)
        for code, t in sel:
            a = t + 1
            diff[cidx[code], a + 1] += 1
            diff[cidx[code], min(N, a + H + 1)] -= 1
            ent[a + 1] += 1
        cnt = np.cumsum(diff[:, :N], axis=1)
        n = cnt.sum(axis=0).astype(float)
        dly = np.where(n > 0, ((cnt * RM).sum(axis=0) - COST * ent[:N]) / np.maximum(n, 1), 0.0)
        daily = dly[t0 + 1:min(t1, N - 1) + 1]
        dates = cal[t0 + 1:min(t1, N - 1) + 1]
        v = np.cumprod(1 + daily)
        yr = {}
        for y in sorted({d[:4] for d in dates}):
            ii = [k for k, d in enumerate(dates) if d[:4] == y]
            v0 = v[ii[0] - 1] if ii[0] > 0 else 1.0
            yr[y] = r1((v[ii[-1]] / v0 - 1) * 100)
        return {"cagr": r1((v[-1] ** (245 / len(daily)) - 1) * 100),
                "mdd": r1(float(np.min(v / np.maximum.accumulate(v) - 1)) * 100), "yr": yr,
                "avg_hold": r1(float(n[t0 + 1:min(t1, N - 1) + 1].mean()))}

    out = {"rules": "只看首次訊號、成交額≥1000萬、隔天收盤買（收盤漲≥9.5%視為買不到）、扣成本0.47%；"
                    "前20名主題＝訊號當天120日強度排名（同網站◆）；組合＝每個訊號都買、等權"}
    for L in LONG_MAS:
        ev = []
        n_all = 0
        for code in codes:
            rows = data[code]
            if len(rows) < L + 10:
                continue
            listed = info[code][4] if code in info and len(info[code]) > 4 else ""
            sig, typ = signal_variant([r[5] for r in rows], L)
            if L == 120:   # 自我檢查：120 日版本必須和網站規則一模一樣
                ref = SG.compute_stock([r[5] for r in rows])
                assert np.array_equal(ref["sig"], sig) and np.array_equal(ref["type"], typ), code
            for k in np.nonzero(sig & (typ == SG.TYPE_FIRST))[0]:
                d = rows[k][0]
                if d < "2018-01-01" or (listed and d < listed) or d not in ci:
                    continue
                t = ci[d]
                n_all += 1
                if not a20[code][t] >= MIN_AMT or not entry_ok(code, t):
                    continue
                gl = mem_of.get(code, [])
                br = min(rank[g, t] for g in gl) if gl else 10 ** 6
                ev.append((code, t, bool(br <= 20)))
        res = {}
        for name, a, b in SEG4:
            t0, t1 = st.span(a, b)
            seg = {}
            for gname, f in (("全部首次", lambda e: True), ("前20名主題", lambda e: e[2])):
                sel = [(e[0], e[1]) for e in ev if f(e) and t0 <= e[1] <= t1]
                g = {"n": len(sel), "per_year": r1(len(sel) / max(1, (t1 - t0) / 245))}
                for H in (20, 60):
                    g[f"組合{H}"] = portfolio(sel, H, t0, t1)
                    xs = [fwd_ex(c, t, H) for c, t in sel]
                    xs = [x for x in xs if x]
                    if xs:
                        bm = defaultdict(list)
                        for (c, t), x in zip(sel, [fwd_ex(c, t, H) for c, t in sel]):
                            if x:
                                bm[cal[t][:7]].append(x[0])
                        mm = [float(np.mean(v)) for v in bm.values()]
                        sd = float(np.std(mm, ddof=1)) if len(mm) > 1 else 0
                        g[f"每筆{H}"] = {"ex": r2(np.mean([x[0] for x in xs]) * 100), "ex50": r2(np.mean([x[1] for x in xs]) * 100),
                                         "hit": r1(np.mean([x[0] > 0 for x in xs]) * 100),
                                         "t": r2(np.mean(mm) / (sd / math.sqrt(len(mm)))) if sd > 0 else None}
                seg[gname] = g
            seg["0050"] = st_bench(st.E50, t0, t1, cal)
            res[name] = seg
        out[str(L)] = res
        s9 = res["2018-2026"]
        log(f"  第五輪 {L}MA：首次訊號 {n_all} 筆；九年組合年化（持有20/60天）全部 {s9['全部首次']['組合20']['cagr']}/{s9['全部首次']['組合60']['cagr']}%、"
            f"前20名主題 {s9['前20名主題']['組合20']['cagr']}/{s9['前20名主題']['組合60']['cagr']}%")
    return out


def st_bench(arr, t0, t1, cal):
    b = min(t1, len(arr) - 1)
    v = arr[t0:b + 1] / arr[t0]
    return {"cagr": r1((v[-1] ** (245 / (b - t0)) - 1) * 100), "mdd": r1(float(np.min(v / np.maximum.accumulate(v) - 1)) * 100)}
