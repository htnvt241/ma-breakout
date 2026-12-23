"""
「後來轉強」名單：訊號日 RS 線還沒創新高、幾天後才創新高的股票（純計算，不連網）。

規則（門檻來自 2015～2026 回測，見 README「後來轉強名單：上榜規則與 RS 評級門檻」）：
  1. 前 1～10 個交易日內出過「首次訊號」，訊號日成交金額 ≥ 1,000 萬，而且訊號日 RS 線沒有創 200 日新高
  2. 今天 RS 線創 200 日新高（和網頁上的圓點同一個定義）
  3. 今天 RS 評級 ≥ 88
  4. 今天收盤（還原）也創 250 個交易日新高
  2～4 在訊號後「第一次全部符合」的那天上榜 → 同一個訊號最多只列一次
不用「已經漲太多就不列」：回測顯示設漲幅上限會變差。名單會列出已漲多少，讓使用者自己判斷。
"""
import numpy as np

import signals as S

WINDOW = 10
DOT_N, HIGH_N, MIN_BARS = 200, 250, 120
MIN_RS = 88
MIN_AMT = 1e7
FIELDS = ["d", "s", "sd", "n", "g", "rs", "c", "amt", "r20", "rn", "ths", "thd"]   # ths／thd＝訊號日／上榜日的主題排名，由 build_data 補上


def is_dot(line, i, n=DOT_N):
    """RS 線創 n 日新高：比前 n 個交易日都高，至少要有 120 天資料。"""
    v = line[i]
    if np.isnan(v):
        return False
    w = line[max(0, i - n):i]
    w = w[~np.isnan(w)]
    return len(w) >= MIN_BARS and v > w.max()


def for_stock(rows, res, listed, index_close, ratings, start):
    """一檔股票的名單。rows＝[(日期, 開, 高, 低, 收, 還原收盤, 量)]；index_close＝{日期: 所屬大盤指數收盤}。
    回傳 [[日期, 訊號日, 隔幾天, 從訊號日漲幅, 評級, 收盤, 成交金額（萬）, 之後 20 日, 至今], ...]"""
    dates = [r[0] for r in rows]
    adj = np.array([r[5] for r in rows])
    line = adj / np.array([index_close.get(d, np.nan) for d in dates])
    out = []
    for i in np.nonzero(res["sig"] & (res["type"] == S.TYPE_FIRST))[0]:
        if dates[i] < start or dates[i] < listed or rows[i][4] * rows[i][6] < MIN_AMT or is_dot(line, i):
            continue
        for q in range(i + 1, min(i + WINDOW, len(rows) - 1) + 1):
            if not is_dot(line, q):
                continue
            r = ratings.get(dates[q], 0)
            if r < MIN_RS or adj[q] < adj[max(0, q - HIGH_N):q].max():
                continue
            out.append([dates[q], dates[i], int(q - i), round(float(adj[q] / adj[i] - 1), 4), int(r),
                        round(float(rows[q][4]), 2), int(round(rows[q][4] * rows[q][6] / 1e4)),
                        round(float(adj[q + 20] / adj[q] - 1), 4) if q + 20 < len(rows) else None,
                        round(float(adj[-1] / adj[q] - 1), 4) if q + 1 < len(rows) else None])
            break      # 第一次全部符合的那天就上榜，之後不再重複列
    return out
