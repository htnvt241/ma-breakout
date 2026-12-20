"""產生本機測試用的假資料（不連網）。用法：python scripts/make_mock.py /tmp/mock"""
import json
import os
import sys
from datetime import date, timedelta

import numpy as np

out = sys.argv[1]
os.makedirs(os.path.join(out, "px"), exist_ok=True)
rng = np.random.default_rng(7)
end = date.fromisoformat(os.environ.get("MOCK_TODAY", "2026-11-19"))
days, d = [], date(2014, 1, 1)
while d <= end:
    if d.weekday() < 5 and not (d.month == 2 and 8 <= d.day <= 14):
        days.append(d.isoformat())
    d += timedelta(days=1)

inds = ["半導體", "光電", "電子零組件", "資訊服務", "航運", "生技醫療", "鋼鐵", "食品", "其他", "觀光餐旅"]
names = "台積 聯發 鴻海 一詮 乙盛 九暘 九豪 九齊 八方雲集 八貫 力士 力成 力旺 力肯 力特 力智 三竹 三星 三洋電 三商 大立光 中鋼 統一 長榮 陽明 萬海 廣達 緯創 英業達 仁寶".split()


def walk(n, drift, vol):
    r = rng.normal(drift, vol, n)
    # 一段一段的趨勢，比較容易出現均線發散
    for _ in range(6):
        s = rng.integers(0, n - 60)
        r[s:s + 40] += rng.uniform(0.004, 0.012)
    r = np.clip(r, -0.095, 0.095)
    return 50 * np.exp(np.cumsum(r))


def write(sym, ds, c, div_every=250):
    n = len(ds)
    o = c * (1 + rng.normal(0, 0.006, n))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.008, n)))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.008, n)))
    v = rng.integers(50, 20000, n) * 1000
    # 還原收盤：每 div_every 天配息 3%，越早的日子調整越多
    f = np.ones(n)
    for k in range(n - 1, 0, -div_every):
        f[:k] *= 0.97
    rows = [[ds[i], round(o[i], 2), round(h[i], 2), round(l[i], 2), round(c[i], 2),
             round(c[i] * f[i], 4), int(v[i])] for i in range(n)]
    with open(os.path.join(out, "px", sym + ".json"), "w") as fh:
        json.dump(rows, fh)


write("0050.TW", days, walk(len(days), 0.0004, 0.01))

# 大盤指數：Yahoo（故意少一天、錯一天）＋官方最近 4 個月（證交所新格式、櫃買舊格式）
os.makedirs(os.path.join(out, "official_idx"), exist_ok=True)
for sym, key, base in (("%5ETWII", "TWII", 18000), ("%5ETWOII", "TWOII", 220)):
    c = walk(len(days), 0.0003, 0.011) / 50 * base
    # 做一段明顯的下跌，讓空方訊號出現
    c[-260:-200] *= np.linspace(1, 0.78, 60)
    c[-200:] *= 0.78
    o = c * (1 + rng.normal(0, 0.004, len(c)))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.004, len(c))))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.004, len(c))))
    rows = [[days[i], round(o[i], 2), round(h[i], 2), round(l[i], 2), round(c[i], 2), round(c[i], 2), 0]
            for i in range(len(days))]
    off_rows = {d: r for d, r in ((r[0], r) for r in rows)}
    y_rows = [r[:] for r in rows if r[0] != days[-15]]          # Yahoo 少一天
    for r in y_rows:
        if r[0] == days[-30]:
            r[1:6] = [round(v * 1.05, 2) for v in r[1:6]]     # Yahoo 錯一天
    with open(os.path.join(out, "px", sym + ".json"), "w") as fh:
        json.dump(y_rows, fh)
    for ym in sorted({d[:7] for d in days})[-4:]:
        mrows = [off_rows[d] for d in days if d[:7] == ym]
        if key == "TWII":
            js = {"stat": "OK", "fields": ["日期", "開盤指數", "最高指數", "最低指數", "收盤指數"],
                  "data": [[f"{int(r[0][:4]) - 1911}/{r[0][5:7]}/{r[0][8:]}"] + [f"{v:,.2f}" for v in r[1:5]] for r in mrows]}
        else:
            js = {"aaData": [[f"{int(r[0][:4]) - 1911}/{r[0][5:7]}/{r[0][8:]}"] + [f"{v:.2f}" for v in r[1:5]] + ["0"] for r in mrows]}
        with open(os.path.join(out, "official_idx", f"{key}_{ym}.json"), "w", encoding="utf-8") as fh:
            json.dump(js, fh, ensure_ascii=False)
stocks = []
for i in range(300):
    code = str(1101 + i * 7)
    market = i % 3 == 0
    name = names[i % len(names)] + ("" if i < len(names) else str(i // len(names)))
    tib = int(not market and i % 25 == 1)   # 部分上市股標成創新板
    stocks.append([code, name, int(market), inds[i % len(inds)], "", tib])
    ds = days
    if i % 50 == 5:          # 新上市
        ds = days[len(days) - 300:]
    c = walk(len(ds), 0.0002, 0.022)
    if i % 40 == 3:          # 注入錯誤跳動（資料檢查要抓到）
        c[-2:] *= 1.3
    if i % 60 == 7:          # 停牌一段時間
        ds = ds[:-200] + ds[-150:]
        c = np.concatenate([c[:-200], c[-150:]])
    if i == 299:             # 抓不到資料
        continue
    write(code + (".TWO" if market else ".TW"), ds, c)

# 產業輪動用的假主題名單（含一檔沒有價格的、一檔名稱不同的，資料檢查要抓到）
tnames = "3D感測 5G手機 IC載板 散熱零組件 晶圓代工 CoWoS概念 矽光概念 BBU概念 人形機器人 生成式AI 貨櫃航運 金控 房地產 飯店 不鏽鋼 PC概念 記憶體模組 被動元件(C/R) 軍工概念 量子電腦".split()
with open(os.path.join(out, "themes.csv"), "w", encoding="utf-8") as fh:
    fh.write("主題,XQ代碼,代號,名稱,取得日期\n")
    for k, t in enumerate(tnames):
        size = [2, 3, 5, 8, 12, 20, 25][k % 7]
        pick = rng.choice(299, size=size, replace=False)
        for i in pick:
            nm = stocks[i][1] + ("-創" if k == 3 and i == pick[0] else "")
            fh.write(f"{t},J{(k + 1) * 10:06d},{stocks[i][0]},{nm},2026-12-20\n")
        if k == 4:
            fh.write(f"{t},J{(k + 1) * 10:06d},911622,泰聚亨-DR,2026-12-20\n")
        if k == 6:
            fh.write(f"{t},J{(k + 1) * 10:06d},{stocks[10][0]},舊名稱,2026-12-20\n")

with open(os.path.join(out, "stocks.json"), "w", encoding="utf-8") as fh:
    json.dump(stocks, fh, ensure_ascii=False)
print("mock ok", len(days), "days")
