"""
大盤指數（加權指數、櫃買指數）的日 K：給網頁上方的「大盤 K 線圖」用。

資料來源與優先順序
1. 官方每月歷史行情（證交所「發行量加權股價指數歷史資料」、櫃買中心「櫃買指數歷史資料」）為主：
   一次抓一個月，抓過的月份存在網站的 data/index_official.json，下次沿用不重抓；
   最近兩個月每次都重抓（當月每天都有新資料）。每次最多抓 MAX_MONTHS 個月，沒抓完的下次繼續。
2. Yahoo Finance（^TWII、^TWOII）補官方還沒抓到的日子。
   官方和 Yahoo 同一天的收盤差超過 0.3%，以官方為準，並記在資料檢查裡。

安全機制
- 官方資料解析出來的日期必須都在那個月、開高低收都要合理，否則整個月不用。
- 如果某個指數有超過兩成的日子官方和 Yahoo 差超過 1%（多半是官方網站改版、欄位讀錯），
  這次就完全不用官方資料，只用 Yahoo，並在資料檢查顯示原因。
- 指數資料抓不到不會擋住網站發布：沿用前一版網站的指數檔；前一版也沒有，網頁上會顯示「暫時無法取得」。
"""
import json
import os
import re
import time
from datetime import date

INDEXES = {
    "TWII": {"name": "加權指數", "yahoo": "%5ETWII"},
    "TWOII": {"name": "櫃買指數", "yahoo": "%5ETWOII"},
}
MAX_MONTHS = 100         # 每次每個指數最多抓幾個月的官方資料（第一次約 90 個月，之後每次只抓最近 2 個月）
CACHE_VERSION = 1


def _num(x):
    s = re.sub(r"<[^>]+>", "", str(x)).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _date(x):
    """'115/11/27'（民國）或 '2026/11/27'、'2026-11-27' → '2026-11-27'。"""
    s = re.sub(r"<[^>]+>", "", str(x)).strip()
    m = re.fullmatch(r"(\d{2,4})[/-](\d{1,2})[/-](\d{1,2})", s)
    if not m:
        return None
    y = int(m.group(1))
    if y < 1911:
        y += 1911
    try:
        return date(y, int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def parse_month(js, ym):
    """從官方回應裡找出「日期, 開, 高, 低, 收」的列。兩個網站的欄位順序都是 日期、開盤、最高、最低、收盤。
    回傳 [[日期, 開, 高, 低, 收], ...]；格式不對回傳 None。"""
    if not isinstance(js, dict):
        return None
    cands = []
    for k in ("data", "aaData"):
        if isinstance(js.get(k), list):
            cands.append(js[k])
    for t in js.get("tables") or []:
        if isinstance(t, dict) and isinstance(t.get("data"), list):
            cands.append(t["data"])
    for rows in cands:
        out = []
        for r in rows:
            if not isinstance(r, list) or len(r) < 5:
                continue
            d = _date(r[0])
            nums = [_num(v) for v in r[1:5]]
            if not d or None in nums:
                continue
            o, h, l, c = nums
            out.append([d, o, h, l, c])
        if out:
            return out if valid_month(out, ym) else None
    return []   # 有回應但沒有資料（例如這個月還沒開始交易）


def valid_month(rows, ym):
    for d, o, h, l, c in rows:
        if d[:7] != ym or min(o, h, l, c) <= 0:
            return False
        if h < max(o, c) * 0.999 or l > min(o, c) * 1.001:
            return False
    return True


class IndexOfficial:
    def __init__(self, http_get, log, cache=None, mock_dir=None):
        self.http_get, self.log, self.mock = http_get, log, mock_dir
        cache = cache or {}
        self.months = cache.get("months", {}) if cache.get("v") == CACHE_VERSION else {}
        self.fetched, self.failed = 0, []
        self._last = 0.0

    def _wait(self, gap):
        dt = time.time() - self._last
        if dt < gap:
            time.sleep(gap - dt)
        self._last = time.time()

    def _get(self, key, ym):
        y, m = ym.split("-")
        if self.mock:
            p = os.path.join(self.mock, "official_idx", f"{key}_{ym}.json")
            if not os.path.exists(p):
                return []
            with open(p, encoding="utf-8") as f:
                return parse_month(json.load(f), ym)
        if key == "TWII":
            self._wait(3.5)
            r = self.http_get(f"https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date={y}{m}01&response=json",
                              timeout=40, tries=2)
            return parse_month(r.json() if r is not None else {}, ym)
        self._wait(2.5)
        try:
            r = self.http_get(f"https://www.tpex.org.tw/www/zh-tw/indexInfo/inxh?date={y}/{m}/01&response=json",
                              timeout=40, tries=2)
            res = parse_month(r.json() if r is not None else {}, ym)
            if res:
                return res
        except Exception:  # noqa: BLE001  新網址失敗就試舊網址（民國年）
            pass
        r = self.http_get("https://www.tpex.org.tw/web/stock/iNdex_info/inxh/Inx_result.php?"
                          f"l=zh-tw&d={int(y) - 1911}/{m}&o=json", timeout=40, tries=2)
        return parse_month(r.json() if r is not None else {}, ym)

    def update(self, key, months, refresh):
        """抓還沒有的月份（refresh 裡的月份一律重抓）。"""
        have = self.months.setdefault(key, {})
        todo = [ym for ym in sorted(months, reverse=True) if ym in refresh or ym not in have][:MAX_MONTHS]
        fails = 0
        for ym in todo:
            if fails >= 3:   # 連續失敗 3 次：官方網站可能有狀況，這次先不抓了，免得拖慢整個更新
                self.failed.append(f"{key} 其餘 {len(todo) - todo.index(ym)} 個月（連續失敗，下次再試）")
                break
            try:
                rows = self._get(key, ym)
            except Exception as e:  # noqa: BLE001
                rows = None
                self.log(f"  {INDEXES[key]['name']}官方資料 {ym} 抓取失敗：{e}")
            if rows is None:
                self.failed.append(f"{key} {ym}")
                fails += 1
                continue
            fails = 0
            self.fetched += 1
            if rows or ym not in refresh:
                have[ym] = rows
        return todo

    def rows(self, key):
        out = {}
        for ym, rows in self.months.get(key, {}).items():
            for r in rows:
                out[r[0]] = r[1:]
        return out

    def cache(self, keep_from):
        return {"v": CACHE_VERSION,
                "months": {k: {ym: v for ym, v in sorted(ms.items()) if ym >= keep_from[:7]}
                           for k, ms in self.months.items()}}


def month_list(start, end):
    y, m = int(start[:4]), int(start[5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= end[:7]:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def merge(key, yahoo_rows, official, cal, start, last_date):
    """合併成 [(日期, 開, 高, 低, 收)]，並回傳檢查結果。
    yahoo_rows：fetch_yahoo 的結果（日期, 開, 高, 低, 收, 還原, 量）；official：{日期: [開,高,低,收]}。"""
    y = {r[0]: (r[1], r[2], r[3], r[4]) for r in (yahoo_rows or []) if start <= r[0] <= last_date}
    off = {d: tuple(v) for d, v in official.items() if start <= d <= last_date}
    both = [d for d in y if d in off]
    bad1 = [d for d in both if abs(y[d][3] / off[d][3] - 1) > 0.01]
    chk = {"name": INDEXES[key]["name"], "yahoo_days": len(y), "official_days": len(off), "use_official": True}
    if both and len(bad1) > 0.2 * len(both):
        chk["use_official"] = False
        chk["note"] = (f"官方資料和 Yahoo 有 {len(bad1)}/{len(both)} 天收盤差超過 1%，"
                       "可能是官方網站格式改了，這次只用 Yahoo")
        off = {}
    diff = [{"date": d, "yahoo": round(y[d][3], 2), "official": round(off[d][3], 2)}
            for d in sorted(both) if d in off and abs(y[d][3] / off[d][3] - 1) > 0.003]
    merged = dict(y)
    merged.update(off)
    chk["fixed"] = diff[-50:]
    chk["fixed_total"] = len(diff)
    chk["filled"] = sorted(d for d in off if d not in y)[-50:]
    chk["filled_total"] = sum(1 for d in off if d not in y)
    calset = [d for d in cal if d >= start]
    chk["missing"] = [d for d in calset if d not in merged]
    rows = [(d,) + tuple(merged[d]) for d in sorted(merged)]
    big = []
    for i in range(1, len(rows)):
        r = rows[i][4] / rows[i - 1][4] - 1
        if abs(r) > 0.08:   # 指數單日漲跌超過 8% 非常罕見，列出來讓人看
            big.append({"date": rows[i][0], "ret": round(r, 4)})
    chk["big"] = big
    chk["first"] = rows[0][0] if rows else None
    chk["last"] = rows[-1][0] if rows else None
    return rows, chk


def encode(rows, bull, bear, k0, name):
    """網頁用的指數檔：d0/dd 同個股 K 線檔；bull/bear＝[[第幾筆, 類型, 連續天數(, 原因)], ...]。
    空方多一欄「原因」：0＝均線排列成立、1＝只靠跌深 12% 成立（見 signals.compute_bear）。"""
    from datetime import date as _d
    rows = rows[k0:]
    ds = [_d.fromisoformat(r[0]) for r in rows]

    def sig(res):
        out = []
        for t in range(k0, k0 + len(rows)):
            if res["sig"][t]:
                e = [int(t - k0), int(res["type"][t]), int(res["streak"][t])]
                if "reason" in res:
                    e.append(int(res["reason"][t]))
                out.append(e)
        return out
    return {
        "name": name,
        "d0": int(rows[0][0].replace("-", "")),
        "dd": [0] + [(ds[i] - ds[i - 1]).days for i in range(1, len(ds))],
        "o": [round(r[1], 2) for r in rows],
        "h": [round(r[2], 2) for r in rows],
        "l": [round(r[3], 2) for r in rows],
        "c": [round(r[4], 2) for r in rows],
        "bull": sig(bull),
        "bear": sig(bear),
    }
