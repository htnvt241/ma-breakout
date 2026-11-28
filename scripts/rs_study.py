"""
RS（相對強度評級）公式比較研究：一次性分析，只在手動觸發（RS_STUDY=1）時執行，不影響網站。

比較的版本（全部用還原收盤價、上市＋上櫃合併排名、換算成 1～99）：
  A 標準版：0.4×近60日 + 0.2×近120日 + 0.2×近180日 + 0.2×近240日 報酬
  B 跳過最近一個月：同 A，但每段都算到 20 個交易日前為止（避開台股的短期反轉）
  C 半年版：0.4×近30日 + 0.2×近60日 + 0.2×近90日 + 0.2×近120日
  D 縮短版：0.4×近20日 + 0.2×近60日 + 0.2×近120日 + 0.2×近240日
為了公平，四個版本都只排名「上市櫃滿 260 個交易日」的股票（同一批股票）。

檢查項目：
  1. 依 RS 分 10 組，看之後 20、60 個交易日的平均報酬（每 5 個交易日取樣一次，每次取樣等權平均）
  2. 每年分開看：RS ≥ 80 這組減全部股票平均（20 日）
  3. 排名穩定度：RS 每天平均跳動幾分；今天前 10% 的股票，20 天後還在前 10% 的比例
  4. 套在均線發散突破「首次」訊號上：依訊號日的 RS 分組，看 +20 日報酬、勝率、減同期 0050
"""
import numpy as np

import signals as S

VARIANTS = {
    "A 標準版 60/120/180/240": ((60, 120, 180, 240), 0),
    "B 跳過最近20日": ((60, 120, 180, 240), 20),
    "C 半年版 30/60/90/120": ((30, 60, 90, 120), 0),
    "D 縮短版 20/60/120/240": ((20, 60, 120, 240), 0),
}
W = (0.4, 0.2, 0.2, 0.2)
MIN_AGE = 260
STEP = 5


def ffill(a, limit=10):
    out = a.copy()
    n = out.shape[0]
    last = np.full(out.shape[1], np.nan)
    age = np.zeros(out.shape[1])
    for t in range(n):
        row = out[t]
        ok = ~np.isnan(row)
        last[ok] = row[ok]
        age[ok] = 0
        fill = ~ok & (age < limit) & ~np.isnan(last)
        row[fill] = last[fill]
        age[~ok] += 1
        out[t] = row
    return out


def ratings(score, elig):
    """每天依分數排名換算成 1～99。"""
    R = np.full(score.shape, np.nan)
    for t in range(score.shape[0]):
        m = elig[t] & ~np.isnan(score[t])
        k = m.sum()
        if k < 50:
            continue
        idx = np.nonzero(m)[0]
        order = np.argsort(np.argsort(score[t, idx], kind="mergesort"), kind="mergesort")
        R[t, idx] = np.floor(order / max(1, k - 1) * 98) + 1
    return R


def fmt(x, d=2):
    return "—" if x is None or not np.isfinite(x) else f"{x * 100:+.{d}f}%"


def run(data, stocks, cal, bench_adj, log):
    cal_idx = {d: i for i, d in enumerate(cal)}
    codes = [s[0] for s in stocks if s[0] in data]
    listed = {s[0]: (s[4] if len(s) > 4 else "") for s in stocks}
    T, N = len(cal), len(codes)
    C = np.full((T, N), np.nan)
    AMT = np.full((T, N), np.nan)
    for j, code in enumerate(codes):
        for r in data[code]:
            i = cal_idx.get(r[0])
            if i is not None and r[0] >= listed.get(code, ""):
                C[i, j] = r[5]
                AMT[i, j] = r[4] * r[6]
    C = ffill(C)
    have = ~np.isnan(C)
    age = np.cumsum(have, axis=0)
    elig = have & (age >= MIN_AGE)
    amt20 = np.full((T, N), np.nan)
    a0 = np.nan_to_num(AMT)
    cs = np.cumsum(a0, axis=0)
    amt20[20:] = (cs[20:] - cs[:-20]) / 20
    liquid = amt20 >= 1e7

    def ret_end(n, skip):
        """C[t-skip] / C[t-skip-n] - 1"""
        out = np.full((T, N), np.nan)
        out[n + skip:] = C[n:T - skip] / C[:T - n - skip] - 1
        return out

    F = {}
    for h in (20, 60):
        f = np.full((T, N), np.nan)
        f[:T - h] = C[h:] / C[:T - h] - 1
        F[h] = f
    start = next(i for i, d in enumerate(cal) if d >= "2015-01-01")
    evals = [t for t in range(max(start, MIN_AGE), T - 60, STEP)]

    # 均線發散突破首次訊號
    sig_t, sig_j = [], []
    for j, code in enumerate(codes):
        rows = data[code]
        ds = [r[0] for r in rows]
        adj = np.array([r[5] for r in rows])
        res = S.compute_stock(adj)
        for k in np.nonzero(res["sig"] & (res["type"] == S.TYPE_FIRST))[0]:
            d = ds[k]
            if d < "2015-01-01" or d < listed.get(code, "") or d not in cal_idx:
                continue
            sig_t.append(cal_idx[d]); sig_j.append(j)
    sig_t, sig_j = np.array(sig_t), np.array(sig_j)
    # 檢查：用每檔自己的交易日算 +20 日（和網站清單相同算法），和對齊日曆後的算法比較
    own = []
    for j, code in enumerate(codes):
        rows = data[code]
        adj = np.array([r[5] for r in rows])
        res = S.compute_stock(adj)
        for k in np.nonzero(res["sig"] & (res["type"] == S.TYPE_FIRST))[0]:
            d = rows[k][0]
            if d < "2015-01-01" or d < listed.get(code, "") or k + 20 >= len(rows):
                continue
            own.append((d, adj[k + 20] / adj[k] - 1, rows[k][4], rows[k][6]))
    ow = np.array([x[1] for x in own])
    o22 = np.array([x[1] for x in own if x[0] >= "2022-01-01"])
    zero = np.mean(np.abs(ow) < 1e-9)
    log(f"[檢查] 首次訊號 +20日（自己的交易日）：{len(ow)} 筆，平均 {ow.mean():.4f}，中位數 {np.median(ow):.5f}，"
        f"勝率 {np.mean(ow > 0):.3f}，剛好 0 的比例 {zero:.3f}；2022 起 {len(o22)} 筆 平均 {o22.mean():.4f} 中位數 {np.median(o22):.5f} 勝率 {np.mean(o22 > 0):.3f}")
    zs = [x for x in own if abs(x[1]) < 1e-9][:15]
    log("[檢查] 剛好 0 的例子：" + "；".join(f"{x[0]} 收{x[2]:.2f} 量{x[3]:.0f}" for x in zs))
    bench = np.array([bench_adj.get(d, np.nan) for d in cal])
    bench = ffill(bench[:, None])[:, 0]
    b20 = np.full(T, np.nan)
    b20[:T - 20] = bench[20:] / bench[:T - 20] - 1

    lines = ["# RS 公式比較報告", "",
             f"資料：{cal[start]} ～ {cal[-1]}，股票 {N} 檔（目前上市櫃，有倖存者偏差），"
             f"每 {STEP} 個交易日取樣一次，共 {len(evals)} 次；只排名上市櫃滿 {MIN_AGE} 個交易日的股票。", ""]
    summary = {}
    for name, (ns, skip) in VARIANTS.items():
        score = sum(w * ret_end(n, skip) for w, n in zip(W, ns))
        R = ratings(score, elig)
        dec = {h: [[] for _ in range(10)] for h in (20, 60)}
        spread = {h: [] for h in (20, 60)}
        yr = {}
        grp_rows = {g: [] for g in ("≥90", "80–89", "70–79", "<70")}
        for t in evals:
            r, m = R[t], ~np.isnan(R[t])
            for h in (20, 60):
                f = F[h][t]
                mm = m & ~np.isnan(f)
                if mm.sum() < 100:
                    continue
                d = np.minimum(9, ((r[mm] - 1) // 9.9).astype(int))
                means = [f[mm][d == k].mean() if (d == k).any() else np.nan for k in range(10)]
                for k in range(10):
                    dec[h][k].append(means[k])
                spread[h].append(means[9] - means[0])
                if h == 20:
                    allm = f[mm].mean()
                    hi = f[mm][r[mm] >= 80]
                    yr.setdefault(cal[t][:4], []).append(hi.mean() - allm if len(hi) else np.nan)
                    rr = r[mm]
                    for g, sel in (("≥90", rr >= 90), ("80–89", (rr >= 80) & (rr < 90)),
                                   ("70–79", (rr >= 70) & (rr < 80)), ("<70", rr < 70)):
                        if sel.any():
                            grp_rows[g].append(f[mm][sel].mean() - allm)
        # 穩定度
        dchg = np.nanmean(np.abs(np.diff(R[evals[0]:], axis=0)))
        keep = []
        for t in evals:
            if t + 20 >= T:
                continue
            top = R[t] >= 90
            if top.sum() < 10:
                continue
            keep.append(np.nanmean(R[t + 20][top] >= 90))
        # 訊號
        rs_sig = R[sig_t, sig_j]
        f20 = F[20][sig_t, sig_j]
        ex = f20 - b20[sig_t]
        liq = liquid[sig_t, sig_j]
        sig_lines = []
        for g, sel in (("全部有 RS 的訊號", ~np.isnan(rs_sig)), ("RS ≥ 90", rs_sig >= 90), ("RS 80–89", (rs_sig >= 80) & (rs_sig < 90)),
                       ("RS 70–79", (rs_sig >= 70) & (rs_sig < 80)), ("RS < 70", rs_sig < 70),
                       ("RS ≥ 70 且成交額 ≥ 1000 萬", (rs_sig >= 70) & liq), ("RS < 70 且成交額 ≥ 1000 萬", (rs_sig < 70) & liq)):
            s2 = sel & ~np.isnan(f20)
            if s2.sum() == 0:
                continue
            x, e = f20[s2], ex[s2]
            sig_lines.append(f"| {g} | {s2.sum():,} | {fmt(x.mean())} | {fmt(np.median(x))} | {np.mean(x > 0) * 100:.1f}% | {fmt(np.nanmean(e))} |")
        yrs = {y: np.nanmean(v) for y, v in sorted(yr.items())}
        pos_years = sum(1 for v in yrs.values() if v > 0)
        summary[name] = {"spread20": np.nanmean(spread[20]), "spread60": np.nanmean(spread[60]),
                         "pos20": np.mean(np.array(spread[20]) > 0), "years": f"{pos_years}/{len(yrs)}",
                         "chg": dchg, "keep": np.mean(keep)}
        lines += [f"## {name}", "",
                  "依 RS 分 10 組，之後的平均報酬（第 1 組＝RS 最弱的 10%，第 10 組＝最強的 10%）：", "",
                  "| 組別 | " + " | ".join(str(k + 1) for k in range(10)) + " |",
                  "|---|" + "---|" * 10,
                  "| +20日 | " + " | ".join(fmt(np.nanmean(dec[20][k])) for k in range(10)) + " |",
                  "| +60日 | " + " | ".join(fmt(np.nanmean(dec[60][k])) for k in range(10)) + " |", "",
                  f"- 最強組減最弱組：+20日 {fmt(summary[name]['spread20'])}（{summary[name]['pos20'] * 100:.0f}% 的取樣日為正），+60日 {fmt(summary[name]['spread60'])}",
                  f"- RS 各區間減全部平均（+20日）：" + "、".join(f"{g} {fmt(np.nanmean(v))}" for g, v in grp_rows.items()),
                  f"- 每年「RS ≥ 80 減全部平均」（+20日）：" + "、".join(f"{y} {fmt(v)}" for y, v in yrs.items()) + f"（正的年份 {pos_years}/{len(yrs)}）",
                  f"- 穩定度：RS 每天平均跳動 {dchg:.1f} 分；前 10%（RS ≥ 90）的股票 20 天後還在前 10% 的比例 {np.mean(keep) * 100:.0f}%", "",
                  "套在均線發散突破「首次」訊號（依訊號日的 RS 分組，+20 日報酬）：", "",
                  "| 分組 | 訊號數 | 平均 | 中位數 | 勝率 | 減同期 0050 |", "|---|---|---|---|---|---|"] + sig_lines + [""]
    lines += ["## 總表", "", "| 版本 | 最強減最弱 +20日 | +60日 | 正的取樣日 | RS≥80 正的年份 | 每天跳動 | 前10% 20天後留存 |",
              "|---|---|---|---|---|---|---|"]
    for name, s in summary.items():
        lines.append(f"| {name} | {fmt(s['spread20'])} | {fmt(s['spread60'])} | {s['pos20'] * 100:.0f}% | {s['years']} | {s['chg']:.1f} | {s['keep'] * 100:.0f}% |")
    text = "\n".join(lines)
    log("===RS_STUDY_BEGIN===")
    for ln in lines:
        log(ln)
    log("===RS_STUDY_END===")
    return text
