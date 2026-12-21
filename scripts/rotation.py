"""產業輪動圖：族群指數、成交金額、量增家數（純計算，不連網）。

族群指數的算法和 XQ「台股精選主題」相同（2026-12-20 用 38 個主題的當日漲幅驗證過）：
- 每天：當天有成交的成分股，漲跌幅（還原收盤價）簡單平均＝族群當天漲跌幅；沒成交的不算。
- 指數：從第一天 100 點開始，每天乘上（1＋當天平均漲跌幅）。
比較對象：
- 全市場等權平均：股票池全部股票用同樣算法算出來的指數。
- 加權指數：證交所加權指數收盤（網頁可切換）。
量：
- 族群成交金額＝成分股成交金額（收盤價 × 成交股數）加總。
- 量增家數＝個股「近 5 日平均成交金額 ÷ 近 60 日平均」≥ 1.5 倍的成分股家數。
相對強弱、動能、四個象限在網頁上即時計算（可切換計算週期、比較對象），見 site/rotation.js。
"""
import csv
import os

import numpy as np

OUT_DAYS = 900          # 輸出最近幾個交易日（240 日週期需要約 540 天暖機＋一年回放）
VOL_SHORT, VOL_LONG = 5, 60
VOL_UP = 1.5            # 個股量比門檻（量增家數）
JUMP = 0.4              # 個股單日漲跌超過 ±40%（例如長期停牌後恢復交易、減資後價格沒調整）不算進族群漲跌


def load_themes(path):
    """讀名單 CSV（主題,XQ代碼,代號,名稱,取得日期）→ [{code,name,members:[(代號,名稱)],date}]，依 XQ 代碼排序。"""
    themes = {}
    with open(path, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            t = themes.setdefault(r["XQ代碼"], {"code": r["XQ代碼"], "name": r["主題"], "members": [], "date": r["取得日期"]})
            t["members"].append((r["代號"].strip(), r["名稱"].strip()))
            t["date"] = max(t["date"], r["取得日期"])
    return [themes[k] for k in sorted(themes)]


def stock_series(rows, cal_idx, listed, n_cal, jumps=None, code=""):
    """一檔股票在交易日曆上的：當天漲跌幅（沒成交、上市櫃前、單日超過 ±40%＝NaN）、成交金額（沒成交＝0）、是否已上市櫃。"""
    ret = np.full(n_cal, np.nan)
    amt = np.zeros(n_cal)
    has = np.zeros(n_cal, dtype=bool)     # 已經上市櫃、有資料（之後停牌也算「應該要有」）
    prev_adj = None
    first = None
    for d, o, h, l, c, adj, v in rows:
        k = cal_idx.get(d)
        if k is None or (listed and d < listed):
            continue
        if first is None:
            first = k
        if v and v > 0 and c > 0:
            amt[k] = c * v
            if prev_adj:
                r = adj / prev_adj - 1
                if abs(r) > JUMP:
                    if jumps is not None:
                        jumps.append({"code": code, "date": d, "pct": round(r * 100, 1)})
                else:
                    ret[k] = r
            prev_adj = adj
    if first is not None:
        has[first:] = True
    return ret, amt, has


def rolling_mean(a, n):
    out = np.full(len(a), np.nan)
    if len(a) >= n:
        c = np.cumsum(np.insert(a, 0, 0.0))
        out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def chain(ret):
    """每天漲跌幅 → 從 100 點開始累乘的指數（第一天＝100）。"""
    r = np.nan_to_num(ret, nan=0.0)
    r[0] = 0.0
    return 100 * np.cumprod(1 + r)


def compute(data, stocks, cal, twii_rows, themes_path, log=print):
    """回傳 (網頁資料 dict, 檢查結果 dict)。
    data：{代號: [(日期, 開, 高, 低, 收, 還原收, 成交股數)]}；cal：交易日曆；twii_rows：[(日期, 開, 高, 低, 收)]。"""
    themes = load_themes(themes_path)
    cal = list(cal)
    k0 = max(0, len(cal) - OUT_DAYS)
    cal = cal[k0:]
    n = len(cal)
    cal_idx = {d: i for i, d in enumerate(cal)}
    info = {s[0]: s for s in stocks}

    # 各股序列（只算股票池裡有價格的）
    ser, jumps = {}, []
    for code, rows in data.items():
        listed = info[code][4] if code in info and len(info[code]) > 4 else ""
        ser[code] = stock_series(rows, cal_idx, listed, n, jumps, code)

    # 全市場等權平均
    rets = np.vstack([s[0] for s in ser.values()])
    cnt = np.sum(~np.isnan(rets), axis=0)
    with np.errstate(invalid="ignore"):
        ew_ret = np.where(cnt > 0, np.nansum(rets, axis=0) / np.maximum(cnt, 1), np.nan)
    ew = chain(ew_ret)

    # 加權指數（缺的日子沿用前一天）
    tw = {r[0]: r[4] for r in (twii_rows or [])}
    twii, last = [], None
    for d in cal:
        last = tw.get(d, last)
        twii.append(last)
    twii_ok = sum(1 for v in twii if v) >= 0.9 * n
    if not twii_ok:
        log(f"⚠️ 產業輪動：加權指數只有 {sum(1 for v in twii if v)}/{n} 天，網頁上不提供加權指數比較")
    first_tw = next((v for v in twii if v), None)
    twii = [v or first_tw for v in twii] if twii_ok else None

    # 個股量增（近 5 日平均成交金額 ÷ 近 60 日平均 ≥ 1.5）
    volup = {}
    for code, (ret, amt, has) in ser.items():
        s, l = rolling_mean(amt, VOL_SHORT), rolling_mean(amt, VOL_LONG)
        with np.errstate(invalid="ignore", divide="ignore"):
            volup[code] = (l > 0) & (s / l >= VOL_UP)

    out_themes, missing, renamed, empty = [], [], [], []
    for t in themes:
        mem = [c for c, _ in t["members"] if c in ser]
        for c, nm in t["members"]:
            if c not in ser:
                missing.append({"theme": t["name"], "code": c, "name": nm})
            elif c in info and nm.replace("-創", "") != info[c][1]:
                renamed.append({"theme": t["name"], "code": c, "name": nm, "now": info[c][1]})
        if not mem:
            empty.append(t["name"])
            r = np.full(n, np.nan)
            amt = np.zeros(n)
            vu = np.zeros(n, dtype=int)
            nn = np.zeros(n, dtype=int)
        else:
            m = np.vstack([ser[c][0] for c in mem])
            k = np.sum(~np.isnan(m), axis=0)
            with np.errstate(invalid="ignore"):
                r = np.where(k > 0, np.nansum(m, axis=0) / np.maximum(k, 1), np.nan)
            amt = np.sum([ser[c][1] for c in mem], axis=0)
            vu = np.sum([volup[c] for c in mem], axis=0)
            nn = np.sum([ser[c][2] for c in mem], axis=0)
        idx = chain(r)
        out_themes.append({
            "code": t["code"], "name": t["name"].replace("mini -LED", "mini-LED"), "date": t["date"],
            "members": [c for c, _ in t["members"]],
            "idx": [round(float(v), 3) for v in idx],
            "amt": [int(round(v / 1e6)) for v in amt],       # 百萬元
            "vu": [int(v) for v in vu],                      # 量增家數
            "n": [int(v) for v in nn],                       # 有資料的成分股家數
            "r": [None if np.isnan(v) else round(float(v), 5) for v in r[-1:]],   # 最新一天漲跌幅（核對用）
        })

    # 自我檢查：最新一天的族群漲跌幅，用另一種寫法（直接逐檔讀原始資料）獨立重算
    last_d, prev_bad = cal[-1], 0
    for t, ot in zip(themes, out_themes):
        rs = []
        for c, _ in t["members"]:
            rows = data.get(c)
            if not rows or rows[-1][0] != last_d or not rows[-1][6] or len(rows) < 2:
                continue
            listed = info[c][4] if c in info and len(info[c]) > 4 else ""
            if listed and rows[-2][0] < listed:
                continue
            j = len(rows) - 2
            while j >= 0 and not rows[j][6]:
                j -= 1
            if j >= 0 and abs(rows[-1][5] / rows[j][5] - 1) <= JUMP:
                rs.append(rows[-1][5] / rows[j][5] - 1)
        a = sum(rs) / len(rs) if rs else None
        b = ot["r"][0]
        if (a is None) != (b is None) or (a is not None and abs(a - b) > 1e-4):
            prev_bad += 1

    n_mem = sum(len(t["members"]) for t in themes)
    log(f"產業輪動：{len(themes)} 個主題、{n_mem} 筆成分股（不重複 {len({c for t in themes for c, _ in t['members']})} 檔），"
        f"{n} 個交易日（{cal[0]} ~ {cal[-1]}）；沒有價格資料 {len(missing)} 筆、名稱不同 {len(renamed)} 筆、"
        f"整個主題沒有資料 {len(empty)} 個；單日 ±40% 以上不計 {len(jumps)} 筆；自我檢查不一致 {prev_bad} 個主題")
    for t in out_themes[:5]:
        log(f"  {t['name']}：最新一天 {t['r'][0]:+.2%}，量增 {t['vu'][-1]}/{t['n'][-1]} 檔" if t["r"][0] is not None
            else f"  {t['name']}：最新一天沒有成交")
    for t in out_themes:
        t.pop("r")

    web = {
        "dates": [int(d.replace("-", "")) for d in cal],
        "bench": {"ew": [round(float(v), 3) for v in ew], "twii": [round(float(v), 2) for v in twii] if twii else None},
        "ew_n": [int(v) for v in cnt],
        "vol": {"short": VOL_SHORT, "long": VOL_LONG, "up": VOL_UP},
        "themes": out_themes,
    }
    check = {"themes": len(themes), "rows": n_mem, "missing": missing, "renamed": renamed,
             "empty": empty, "self_bad": prev_bad, "twii": bool(twii), "last": cal[-1],
             "jumps": [dict(j, name=info[j["code"]][1] if j["code"] in info else "") for j in jumps]}
    return web, check


# ---------------------------------------------------------------- 訊號清單用：每天每個主題的「120 日強度排名」
RANK_N = 120   # 和網頁產業輪動圖的 ◆ 相同：120 日週期、和全市場等權平均比


def _ema(a, n):
    k = 2 / (n + 1)
    out = np.empty(len(a))
    out[0] = a[0]
    for i in range(1, len(a)):
        out[i] = a[i] * k + out[i - 1] * (1 - k)
    return out


def _roll_z(a, n):
    """100 + (今天 − 過去 n 日平均) ÷ 過去 n 日標準差（樣本標準差）；和 site/rotation.js 的 rollZ(center=true) 相同。"""
    out = np.full(len(a), np.nan)
    if len(a) < n:
        return out
    w = np.lib.stride_tricks.sliding_window_view(a, n)
    ok = np.all(np.isfinite(w), axis=1)
    m = w.mean(axis=1)
    sd = w.std(axis=1, ddof=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        z = np.where(sd > 0, 100 + (a[n - 1:] - m) / sd, 100.0)
    out[n - 1:] = np.where(ok, z, np.nan)
    return out


def strength_x(idx, bench, n=RANK_N):
    """橫軸「相對強弱」：主題指數 ÷ 比較對象 → n 日指數平滑 → 和自己過去 n 日比的標準分數。"""
    return _roll_z(_ema(np.asarray(idx, float) / np.asarray(bench, float), n), n)


def rank_matrix(idx_list, n_list, bench):
    """每天把有成分股資料（n > 0）、相對強弱算得出來的主題由強到弱排名；0＝當天沒有排名。"""
    X = np.vstack([strength_x(ix, bench) for ix in idx_list])
    NN = np.vstack(n_list)
    ok = np.isfinite(X) & (NN > 0)
    key = np.where(ok, -X, np.inf)
    rk = np.argsort(np.argsort(key, axis=0, kind="stable"), axis=0, kind="stable") + 1
    return np.where(ok, rk, 0).astype(np.int16)


def rank_history(data, stocks, cal, themes_path, log=print):
    """用完整歷史（不只網頁的 900 天）算每個主題每天的 120 日強度排名，給訊號清單的「主題強度排名」欄用。

    回傳 (主題名稱 list, 排名矩陣 [主題, 交易日]（0＝沒有排名）, {代號: [主題序號...]})。"""
    themes = load_themes(themes_path)
    cal = list(cal)
    n = len(cal)
    cal_idx = {d: i for i, d in enumerate(cal)}
    info = {s[0]: s for s in stocks}
    ser = {}
    for code, rows in data.items():
        listed = info[code][4] if code in info and len(info[code]) > 4 else ""
        ser[code] = stock_series(rows, cal_idx, listed, n)
    rets = np.vstack([s[0] for s in ser.values()])
    cnt = np.sum(~np.isnan(rets), axis=0)
    with np.errstate(invalid="ignore"):
        ew = chain(np.where(cnt > 0, np.nansum(rets, axis=0) / np.maximum(cnt, 1), np.nan))
    idx_list, n_list, mem_of = [], [], {}
    for g, t in enumerate(themes):
        mem = [c for c, _ in t["members"] if c in ser]
        for c, _ in t["members"]:
            mem_of.setdefault(c, []).append(g)
        if mem:
            m = np.vstack([ser[c][0] for c in mem])
            k = np.sum(~np.isnan(m), axis=0)
            with np.errstate(invalid="ignore"):
                r = np.where(k > 0, np.nansum(m, axis=0) / np.maximum(k, 1), np.nan)
            nn = np.sum([ser[c][2] for c in mem], axis=0)
        else:
            r, nn = np.full(n, np.nan), np.zeros(n, dtype=int)
        idx_list.append(chain(r))
        n_list.append(nn)
    rank = rank_matrix(idx_list, n_list, ew)
    names = [t["name"].replace("mini -LED", "mini-LED") for t in themes]
    log(f"主題強度排名：{len(names)} 個主題、{n} 個交易日（{cal[0]} ~ {cal[-1]}），最新一天有排名 {int((rank[:, -1] > 0).sum())} 個")
    return names, rank, mem_of


def rank_check(rank, web, names):
    """自我檢查：訊號清單用的排名（完整歷史）和網頁產業輪動圖（rot.json 的 900 天）在最新一天是否一致。"""
    bench = np.array(web["bench"]["ew"], float)
    web_rank = rank_matrix([np.array(t["idx"], float) for t in web["themes"]],
                           [np.array(t["n"]) for t in web["themes"]], bench)[:, -1]
    full = rank[:, -1]
    diff = [names[g] for g in range(len(names)) if int(full[g]) != int(web_rank[g])]
    top_a = {g for g in range(len(names)) if 0 < full[g] <= 20}
    top_b = {g for g in range(len(names)) if 0 < web_rank[g] <= 20}
    return {"rank_diff": len(diff), "rank_diff_names": diff[:10], "top20_diff": len(top_a ^ top_b)}
