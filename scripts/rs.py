"""
RS 評級（相對強度，1～99）：每天收盤後算好，存進每檔股票的 K 線檔，網頁直接畫，不用等。

算法（A 標準版，見 README「RS 評級」與專案的 RS 公式比較報告）：
  RS 分數 = 0.4 × 近 60 日報酬 + 0.2 × 近 120 日報酬 + 0.2 × 近 180 日報酬 + 0.2 × 近 240 日報酬
  （還原收盤價；「近 N 日報酬」＝今天收盤 ÷ N 個交易日前收盤 − 1）
  每天把所有符合資格的股票（上市＋上櫃一起）依分數排名，換算成 1～99：最強的是 99、最弱的是 1。
資格：上市櫃滿 240 個交易日（才有 240 日前的價格）；興櫃時期不算。
停牌：計算「N 日前」的價格時，那天如果在停牌中，就用那天之前最後一個成交價；
      停牌中的股票最多沿用 10 個交易日的最後價格繼續參與排名，停牌更久就暫停排名，復牌當天恢復。
"""
import numpy as np

PERIODS = (60, 120, 180, 240)
WEIGHTS = (0.4, 0.2, 0.2, 0.2)
MIN_AGE = 240
FFILL_LIMIT = 10
MIN_COUNT = 50          # 當天有分數的股票太少就不排名


def _ffill(a, limit):
    out = a.copy()
    last = np.full(out.shape[1], np.nan)
    age = np.zeros(out.shape[1])
    for t in range(out.shape[0]):
        row = out[t]
        ok = ~np.isnan(row)
        last[ok] = row[ok]
        age[ok] = 0
        fill = ~ok & (age < limit) & ~np.isnan(last)
        row[fill] = last[fill]
        age[~ok] += 1
    return out


def compute(data, stocks, cal, start):
    """回傳 {代號: {日期: RS 評級}}（只算 start 之後的日子）以及每天有評級的股票數。
    data[代號] = [(日期, 開, 高, 低, 收, 還原收盤, 量), ...]"""
    cal_idx = {d: i for i, d in enumerate(cal)}
    listed = {s[0]: (s[4] if len(s) > 4 else "") for s in stocks}
    codes = [c for c in data if data[c]]
    T, N = len(cal), len(codes)
    C = np.full((T, N), np.nan)
    for j, code in enumerate(codes):
        lst = listed.get(code, "")
        for r in data[code]:
            i = cal_idx.get(r[0])
            if i is not None and r[0] >= lst:
                C[i, j] = r[5]
    trading = ~np.isnan(_ffill(C, FFILL_LIMIT))   # 有成交，或停牌未超過 10 個交易日
    C = _ffill(C, 10 ** 9)                         # 算 N 日前報酬用：停牌期間沿用最後成交價
    age = np.cumsum(~np.isnan(C), axis=0)          # 上市櫃後第幾個交易日
    score = np.zeros((T, N))
    with np.errstate(invalid="ignore", divide="ignore"):
        for w, n in zip(WEIGHTS, PERIODS):
            r = np.full((T, N), np.nan)
            r[n:] = C[n:] / C[:-n] - 1
            score += w * r
    elig = trading & (age > MIN_AGE) & np.isfinite(score)
    t0 = next((i for i, d in enumerate(cal) if d >= start), T)
    rating = np.zeros((T, N), dtype=np.int16)   # 0＝沒有評級
    counts = {}
    for t in range(t0, T):
        idx = np.nonzero(elig[t])[0]
        k = len(idx)
        if k < MIN_COUNT:
            continue
        rank = np.argsort(np.argsort(score[t, idx], kind="mergesort"), kind="mergesort")
        rating[t, idx] = (np.floor(rank / (k - 1) * 98) + 1).astype(np.int16)
        counts[cal[t]] = k
    out = {}
    for j, code in enumerate(codes):
        col = rating[:, j]
        out[code] = {cal[t]: int(col[t]) for t in np.nonzero(col)[0]}
    return out, counts


def self_check(data, cal, rs_map, listed):
    """獨立驗算最新一天：只取最近 241 個交易日都有成交的股票，直接用自己的價格算分數，
    檢查「分數比較高的評級不會比較低」。回傳 (檢查檔數, 順序不一致的檔數)。"""
    last = cal[-1]
    want = cal[-241:]
    sc = {}
    for code, rows in data.items():
        if len(rows) <= 241 or rows[-1][0] != last or rows[-241][0] < listed.get(code, ""):
            continue
        if [r[0] for r in rows[-241:]] != want:
            continue
        a = [r[5] for r in rows]
        sc[code] = sum(w * (a[-1] / a[-1 - n] - 1) for w, n in zip(WEIGHTS, PERIODS))
    order = sorted(sc, key=lambda c: sc[c])
    got = [rs_map.get(c, {}).get(last, 0) for c in order]
    bad = sum(1 for x, y in zip(got, got[1:]) if x > y)
    return len(order), bad
