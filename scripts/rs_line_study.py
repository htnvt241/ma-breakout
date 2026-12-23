"""
RS 線、RS 評級用在「均線發散突破首次訊號」的研究：一次性分析，只在手動觸發（勾選 rs_study）時執行，不影響網站。

問題：訊號當天，RS 評級與 RS 線（個股 ÷ 大盤）的哪些狀態能分辨訊號好壞？
  - 創 60／90／120／150／200／250 日新高（圓點）和訊號差幾天、有沒有比較好
  - RS 線離一年高點多遠、最近 5／10／20 天有沒有贏大盤、股價是否突破前高
  - 訊號之後才出現圓點，從圓點那天買有沒有用
報酬：訊號日收盤起算，減同期 0050（還原）。只看當日成交金額 ≥ 1,000 萬的訊號。
t 值：每個月「這組平均 − 當月全部訊號平均」，再看各月平均是否明顯不等於 0（同月訊號互相關聯，不能一筆一筆算）。
"""
from datetime import date

import numpy as np

import index_data as IDX
import rs as RS
import signals as S

PERIODS = (("2015-01-01", "2021-12-31"), ("2022-01-01", "2024-12-31"), ("2025-01-01", "2099-12-31"))
NS = (60, 90, 120, 150, 200, 250)


def index_rows(key, start, cal, http_get, fetch_yahoo, cache, log):
    off = IDX.IndexOfficial(http_get, log, cache)
    if key == "TWOII":     # Yahoo 沒有櫃買指數，缺的月份向櫃買中心補抓
        off.update(key, IDX.month_list(start, cal[-1]), set())
    try:
        y = fetch_yahoo(IDX.INDEXES[key]["yahoo"], date.fromisoformat(start))
    except Exception:  # noqa: BLE001
        y = None
    rows, chk = IDX.merge(key, y, off.rows(key), cal, start, cal[-1])
    log(f"[RS線] {key}：{len(rows)} 天，缺 {len(chk['missing'])} 天，單日 >8% {chk['big']}")
    return {r[0]: r[4] for r in rows}


def new_high(L, n):
    """比前 n 個交易日都高（至少要有 min(n,120) 天資料），和網頁的圓點同一個定義。"""
    T = len(L)
    out = np.zeros(T, bool)
    x = np.where(np.isnan(L), -np.inf, L)
    for t in range(1, T):
        lo = max(0, t - n)
        w = x[lo:t]
        if x[t] > 0 and np.isfinite(w).sum() >= min(n, 120) and x[t] > w.max():
            out[t] = True
    return out


def run(data, stocks, cal, bench_adj, http_get, fetch_yahoo, idx_cache, log):
    T = len(cal)
    ci = {d: i for i, d in enumerate(cal)}

    def ff(a):
        last = np.nan
        for i in range(len(a)):
            if np.isnan(a[i]):
                a[i] = last
            else:
                last = a[i]
        return a

    ix = {}
    for k in ("TWII", "TWOII"):
        m = index_rows(k, cal[0], cal, http_get, fetch_yahoo, idx_cache, log)
        ix[k] = ff(np.array([m.get(d, np.nan) for d in cal]))
    b = ff(np.array([bench_adj.get(d, np.nan) for d in cal]))
    ratings, _ = RS.compute(data, stocks, cal, "2015-01-01")
    ev, LT, WN = [], [], []
    for s in stocks:
        code, market, listed = s[0], s[2], (s[4] if len(s) > 4 else "")
        rows = data.get(code)
        if not rows or len(rows) < 260:
            continue
        a = np.full(T, np.nan)
        for r in rows:
            i = ci.get(r[0])
            if i is not None and r[0] >= listed:
                a[i] = r[5]
        a = ff(a)
        adj = np.array([r[5] for r in rows])
        res = S.compute_stock(adj)
        ks = [k for k in np.nonzero(res["sig"] & (res["type"] == S.TYPE_FIRST))[0]
              if rows[k][0] >= "2015-01-01" and rows[k][0] >= listed and rows[k][0] in ci
              and rows[k][4] * rows[k][6] >= 1e7]
        if not ks:
            continue
        L = a / ix["TWOII" if market else "TWII"]
        nh = {n: new_high(L, n) for n in NS}
        rt = ratings.get(code, {})
        for k in ks:
            d = rows[k][0]
            i = ci[d]
            R = rt.get(d, 0)
            if not R or i < 250 or np.isnan(L[i]):
                continue
            e = {"d": d, "i": i, "R": R}
            for h in (20, 60):
                e[f"x{h}"] = (a[i + h] / a[i] - b[i + h] / b[i]) if i + h < T else np.nan
            e["dist"] = L[i] / np.nanmax(L[i - 250:i + 1]) - 1
            e["dist120"] = L[i] / np.nanmax(L[i - 120:i + 1]) - 1
            for h in (5, 10, 20):
                e[f"c{h}"] = L[i] / L[i - h] - 1
            for n in (20, 60, 120, 250):
                e[f"p{n}"] = a[i] >= np.nanmax(a[i - n:i])
            for n in NS:
                e[f"nh{n}"] = nh[n][i]
                w = [j for j in range(-5, 11) if 0 <= i + j < T and nh[n][i + j]]
                e[f"lag{n}"] = w[0] if w else None
            # 訊號日不是圓點，之後 1～10 天第一次出現圓點（250 日）：從圓點那天收盤起算
            e["late"] = None
            if not nh[250][i]:
                for j in range(1, 11):
                    if i + j < T and nh[250][i + j]:
                        q = i + j
                        e["late"] = tuple((a[q + h] / a[q] - b[q + h] / b[q]) if q + h < T else np.nan for h in (20, 60))
                        break
            # 「後來轉強」：訊號日還沒有 200 日圓點，之後第 1～10 天第一次出現（q）；報酬從 q 的收盤起算
            if not nh[200][i]:
                # 訊號後 1～10 天，每一天的狀態（給 rule_report 比較「只看第一次圓點」和「第一次全部達標」）
                w = []
                for j in range(1, 11):
                    q = i + j
                    if q >= T:
                        break
                    if nh[200][q]:
                        w.append((cal[q], j, rt.get(cal[q], 0), bool(a[q] >= np.nanmax(a[max(0, q - 250):q])), a[q] / a[i] - 1,
                                  *((a[q + h] / a[q] - b[q + h] / b[q]) if q + h < T else np.nan for h in (20, 60)),
                                  a[q] / a[q - 1] - 1))
                if w:
                    WN.append((code, d, w))
                q = next((i + j for j in range(1, 11) if i + j < T and nh[200][i + j]), None)
                if q is not None:
                    amt_q = next((r[4] * r[6] for r in rows if r[0] == cal[q]), 0)
                    LT.append({"d": cal[q], "days": q - i, "gain": a[q] / a[i] - 1, "R": rt.get(cal[q], 0), "R0": R,
                               "dist0": e["dist"], "chg": a[q] / a[q - 1] - 1, "amt": amt_q,
                               "p250": bool(a[q] >= np.nanmax(a[max(0, q - 250):q])),
                               "ext20": a[q] / np.nanmean(a[q - 19:q + 1]) - 1,
                               **{f"x{h}": (a[q + h] / a[q] - b[q + h] / b[q]) if q + h < T else np.nan for h in (20, 60)}})
            ev.append(e)
    N = len(ev)
    col = {k: np.array([e[k] for e in ev]) for k in ev[0] if not k.startswith("lag") and k != "late"}
    ym = np.array([int(e["d"][:4]) * 12 + int(e["d"][5:7]) for e in ev])
    months = sorted(set(ym))
    out = []
    days = len({e["d"] for e in ev})

    def tval(sel, key):
        df = []
        x = col[key]
        for m in months:
            al = (ym == m) & ~np.isnan(x)
            g = al & sel
            if g.sum() >= 3:
                df.append(x[g].mean() - x[al].mean())
        df = np.array(df)
        return df.mean() / (df.std(ddof=1) / np.sqrt(len(df))) if len(df) > 5 and df.std() > 0 else np.nan

    def line(name, sel):
        x = col["x20"][sel]
        x = x[~np.isnan(x)]
        if len(x) < 30:
            out.append(f"{name}|{int(sel.sum())}|too few")
            return
        c = [name, str(int(sel.sum())), f"{sel.sum() / days:.1f}", f"{x.mean() * 100:.2f}", f"{np.median(x) * 100:.2f}",
             f"{(x > 0).mean() * 100:.1f}", f"{np.nanmean(col['x60'][sel]) * 100:.2f}"]
        for p0, p1 in PERIODS:
            g = sel & (col["d"] >= p0) & (col["d"] <= p1)
            c.append("/".join(f"{np.nanmean(col[k][g]) * 100:.2f}" if g.sum() >= 30 else "-" for k in ("x20", "x60")))
        c.append(f"{tval(sel, 'x20'):.1f}/{tval(sel, 'x60'):.1f}")
        out.append("|".join(c))

    R, D = col["R"], col["dist"]
    out.append(f"signals {N} days {days} from {ev[0]['d']} ; cols: n|per day|x20 mean|median|win%|x60|2015-21|2022-24|2025-26|t")
    line("all", np.ones(N, bool))
    for lo, hi in ((90, 100), (80, 90), (70, 80), (50, 70), (0, 50)):
        line(f"R {lo}-{hi}", (R >= lo) & (R < hi))
    for n in NS:
        line(f"nh{n}", col[f"nh{n}"])
    for lo, hi in ((-.05, 1), (-.10, -.05), (-.15, -.10), (-.20, -.15), (-.30, -.20), (-9, -.30)):
        line(f"dist {lo}~{hi}", (D >= lo) & (D < hi))
    for th in (.03, .05, .08, .10, .12, .15, .20, .25, .30):
        line(f"dist>=-{th}", D >= -th)
        line(f"dist<-{th}", D < -th)
    for th in (.05, .10, .15):
        line(f"dist120>=-{th}", col["dist120"] >= -th)
        line(f"dist120<-{th}", col["dist120"] < -th)
    for c in ("c5", "c10", "c20"):
        line(f"{c}>0", col[c] > 0)
        line(f"{c}<=0", col[c] <= 0)
    for th in (.03, .05, .10, .15, .20):
        line(f"c5>={th}", col["c5"] >= th)
    for n in (20, 60, 120, 250):
        line(f"price high {n}", col[f"p{n}"])
        line(f"not price high {n}", ~col[f"p{n}"])
    for rl, rh in ((90, 100), (80, 90), (70, 80), (0, 70)):
        for lo, hi in ((-.10, 1), (-.20, -.10), (-9, -.20)):
            line(f"R{rl}-{rh} & dist {lo}~{hi}", (R >= rl) & (R < rh) & (D >= lo) & (D < hi))
    for r in (70, 80, 90):
        for th in (.10, .15, .20):
            line(f"R>={r} & dist>=-{th}", (R >= r) & (D >= -th))
    line("bad: R<50 or dist<-.2", (R < 50) | (D < -.2))
    # 「強」的評級門檻逐一比較（都要 RS 線離一年高點 20% 以內）
    nr = D >= -.2
    for r in (80, 82, 84, 85, 86, 87, 88, 89, 90, 91, 92, 93, 94, 95):
        line(f"STRONG R>={r}", nr & (R >= r))
    for lo, hi in ((80, 82), (82, 84), (84, 86), (86, 88), (88, 90), (90, 92), (92, 94), (94, 96), (96, 98), (98, 100)):
        line(f"SBAND {lo}-{hi - 1}", nr & (R >= lo) & (R < hi))
    for r in (88, 90):
        line(f"NORMAL if strong>={r}", nr & (R >= 50) & (R < r))
    line("p60 & R>=80 & dist>=-.1", col["p60"] & (R >= 80) & (D >= -.1))
    line("p60 & bad", col["p60"] & ((R < 50) | (D < -.2)))
    for n in NS:
        g = [e[f"lag{n}"] for e in ev]
        same = np.mean(col[f"nh{n}"]) * 100
        be = np.mean([x is not None and x < 0 for x in g]) * 100
        d0 = np.mean([x == 0 for x in g]) * 100
        a5 = np.mean([x is not None and 0 < x <= 5 for x in g]) * 100
        a10 = np.mean([x is not None and x > 5 for x in g]) * 100
        out.append(f"lag{n}: same day {same:.1f}% | first dot in -5~+10: before {be:.1f} same {d0:.1f} +1~5 {a5:.1f} +6~10 {a10:.1f} none {100 - be - d0 - a5 - a10:.1f}")
    for nm, p0, p1 in (("late all", "2015", "2099"), ("late 2015-21", "2015", "2022"), ("late 2022-24", "2022", "2025"), ("late 2025-26", "2025", "2099")):
        v = np.array([e["late"] for e in ev if e["late"] and p0 <= e["d"] < p1], float)
        x = v[:, 0][~np.isnan(v[:, 0])]
        out.append(f"{nm}: n {len(v)} x20 {x.mean() * 100:.2f} med {np.median(x) * 100:.2f} win {(x > 0).mean() * 100:.1f} x60 {np.nanmean(v[:, 1]) * 100:.2f}")
    late_report(LT, cal, out)
    rule_report(WN, cal, out)
    log("===RS_LINE_BEGIN===")
    for x in out:
        log("RSL " + x)
    log("===RS_LINE_END===")


def late_report(LT, cal, out):
    """「後來轉強」名單：哪些條件能減少檔數又不變差。"""
    F = {k: np.array([e[k] for e in LT]) for k in LT[0]}
    nd = sum(1 for d in cal if d >= "2015-01-05")
    ym = np.array([int(d[:4]) * 12 + int(d[5:7]) for d in F["d"]])

    def tv(sel, k):
        x, df = F[k], []
        for m in sorted(set(ym)):
            al = (ym == m) & ~np.isnan(x)
            g = al & sel
            if g.sum() >= 2 and al.sum() > g.sum():
                df.append(x[g].mean() - x[al].mean())
        df = np.array(df)
        return df.mean() / (df.std(ddof=1) / np.sqrt(len(df))) if len(df) > 5 else np.nan

    def row(nm, sel):
        x = F["x20"][sel]
        x = x[~np.isnan(x)]
        if len(x) < 30:
            out.append(f"L {nm}|{int(sel.sum())}|too few")
            return
        cnt = {}
        for d in F["d"][sel]:
            cnt[d] = cnt.get(d, 0) + 1
        v = sorted(list(cnt.values()) + [0] * (nd - len(cnt)))
        c = [f"L {nm}", str(int(sel.sum())), f"{sel.sum() / nd:.2f}/d", f"p90 {v[int(nd * .9)]} max {v[-1]}", f"{x.mean() * 100:.2f}",
             f"med {np.median(x) * 100:.2f}", f"win {(x > 0).mean() * 100:.1f}", f"x60 {np.nanmean(F['x60'][sel]) * 100:.2f}"]
        for p0, p1 in PERIODS:
            g = sel & (F["d"] >= p0) & (F["d"] <= p1)
            c.append("/".join(f"{np.nanmean(F[k][g]) * 100:.2f}" if g.sum() >= 30 else "-" for k in ("x20", "x60")))
        c.append(f"t {tv(sel, 'x20'):.1f}/{tv(sel, 'x60'):.1f}")
        out.append("|".join(c))

    al = np.ones(len(LT), bool)
    row("all", al)
    G = F["gain"]
    for lo, hi in ((-1, .03), (.03, .06), (.06, .10), (.10, .15), (.15, .20), (.20, .30), (.30, 9)):
        row(f"gain {lo}~{hi}", (G >= lo) & (G < hi))
    for th in (.05, .08, .10, .12, .15, .20, .30):
        row(f"gain<{th}", G < th)
    for lo, hi in ((90, 100), (80, 90), (70, 80), (0, 70)):
        row(f"R today {lo}-{hi}", (F["R"] >= lo) & (F["R"] < hi))
        row(f"R signal {lo}-{hi}", (F["R0"] >= lo) & (F["R0"] < hi))
    row("price 250 high", F["p250"])
    row("not price 250 high", ~F["p250"])
    for lo, hi in ((1, 2), (3, 5), (6, 10)):
        row(f"days {lo}-{hi}", (F["days"] >= lo) & (F["days"] <= hi))
    for lo, hi in ((-1, .03), (.03, .06), (.06, .09), (.09, 1)):
        row(f"chg {lo}~{hi}", (F["chg"] >= lo) & (F["chg"] < hi))
    for lo, hi in ((-.05, 1), (-.1, -.05), (-.2, -.1), (-9, -.2)):
        row(f"dist0 {lo}~{hi}", (F["dist0"] >= lo) & (F["dist0"] < hi))
    for th in (3e7, 5e7, 1e8, 3e8):
        row(f"amt>={th / 1e4:.0f}w", F["amt"] >= th)
    for lo, hi in ((-1, .05), (.05, .1), (.1, .15), (.15, .25), (.25, 9)):
        row(f"ext20 {lo}~{hi}", (F["ext20"] >= lo) & (F["ext20"] < hi))
    for r in (80, 85, 90, 95):
        row(f"R>={r}", F["R"] >= r)
        for g in (.10, .15, .20, .30):
            row(f"R>={r} & gain<{g}", (F["R"] >= r) & (G < g))
        row(f"R>={r} & p250", (F["R"] >= r) & F["p250"])
        for g in (.15, .20):
            row(f"R>={r} & p250 & gain<{g}", (F["R"] >= r) & F["p250"] & (G < g))
    for am in (3e7, 5e7, 1e8):
        for r in (85, 90):
            row(f"R>={r} & amt>={am / 1e4:.0f}w", (F["R"] >= r) & (F["amt"] >= am))
            row(f"R>={r} & gain<.2 & amt>={am / 1e4:.0f}w", (F["R"] >= r) & (G < .2) & (F["amt"] >= am))


def rule_report(WN, cal, out):
    """上榜規則比較。舊＝只檢查訊號後第一次圓點那天；新＝1～10 天內第一次「圓點＋評級達標＋收盤創 250 日新高」全部成立那天。
    同一個訊號兩種規則都最多列一次。多出來＝新規則有、舊規則沒有的。"""
    nd = sum(1 for d in cal if d >= "2015-01-05")

    def row(nm, L):
        x = np.array([(e[5], e[6]) for e in L], float).reshape(-1, 2)
        d = np.array([e[0] for e in L])
        ok = ~np.isnan(x[:, 0])
        if ok.sum() < 30:
            out.append(f"W {nm}|{len(L)}|too few")
            return
        cnt = {}
        for v in d:
            cnt[v] = cnt.get(v, 0) + 1
        v = sorted(list(cnt.values()) + [0] * (nd - len(cnt)))
        mm = {}
        for dd, y in zip(d[ok], x[ok, 0]):
            mm.setdefault(dd[:7], []).append(y)
        mv = np.array([np.mean(z) for z in mm.values()])
        c = [f"W {nm}", str(len(L)), f"{len(L) / nd:.2f}/d", f"p90 {v[int(nd * .9)]} p99 {v[int(nd * .99)]} max {v[-1]}", f"{x[ok, 0].mean() * 100:.2f}",
             f"med {np.median(x[ok, 0]) * 100:.2f}", f"win {(x[ok, 0] > 0).mean() * 100:.1f}", f"x60 {np.nanmean(x[:, 1]) * 100:.2f}"]
        for p0, p1 in PERIODS:
            g = (d >= p0) & (d <= p1)
            c.append("/".join(f"{np.nanmean(x[g, k]) * 100:.2f}" if (g & ok).sum() >= 30 else "-" for k in (0, 1)) + f" n{int(g.sum())}")
        c.append(f"t0 {mv.mean() / (mv.std(ddof=1) / np.sqrt(len(mv))):.1f}")
        out.append("|".join(c))

    for r in (0, 70, 80, 85, 88, 90, 95):
        old, new, extra = [], [], []
        for _, _, w in WN:
            f = w[0] if w[0][2] >= r and w[0][2] and w[0][3] else None
            n = next((e for e in w if e[2] >= r and e[2] and e[3]), None)
            if f:
                old.append(f)
            if n:
                new.append(n)
                if not f:
                    extra.append(n)
        row(f"R>={r} old", old)
        row(f"R>={r} new", new)
        row(f"R>={r} extra", extra)
        row(f"R>={r} extra limit-up", [e for e in extra if e[7] >= .09])
    for lo, hi in ((0, 70), (70, 80), (80, 85), (85, 90), (90, 95), (95, 100)):
        row(f"band {lo}-{hi} first dot+p250", [w[0] for _, _, w in WN if lo <= w[0][2] < hi and w[0][2] and w[0][3]])
        # 新規則：第一次圓點＋創高那天的評級落在這個區間
        z = [next((e for e in w if e[3] and e[2]), None) for _, _, w in WN]
        row(f"band {lo}-{hi} first dot&p250 day", [e for e in z if e and lo <= e[2] < hi])
    z = [w for c, d, w in WN if c == "2330" and d == "2025-12-29"]
    out.append(f"W 2330 2025-12-29: {[(e[0], e[2], e[3]) for e in z[0]] if z else None}")
