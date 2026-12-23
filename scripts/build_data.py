"""
均線發散突破：每天由 GitHub Actions 執行，產生整個網站（_site/）。

流程
1. 抓股票清單（證交所 ISIN 公開資料：上市＋上櫃普通股，排除 TDR、ETF、特別股）
2. 抓每檔股票的日 K（Yahoo Finance，含還原收盤價），另抓 0050 當大盤比較基準
3. 抓失敗的股票：沿用前一次網站上的資料（標記為「沿用舊資料」）
4. 安全檢查不通過（例如大量股票抓失敗、資料日期比上一版還舊）→ 程式結束並回報錯誤，
   這一次就不發布，網站維持前一版。
5. 計算訊號、統計、資料檢查，寫出 _site/data/*.json

保留期間（每月滾動）
- 訊號只保留「本月 1 日往前 60 個月」以內，且不早於 2022-01-01。
- 價格另外多留 13 個月在起算日之前（給 120MA 暖機與 K 線圖畫訊號前 60 天用）。
- 網站每次都是整個重新產生、不存進 git 紀錄，所以超過期間的資料自然就不見了，
  而且只有在當次產生成功時才會換掉舊網站。

本機測試：設定環境變數 MOCK_DIR=資料夾，會改讀該資料夾的假資料，不連網（見 scripts/make_mock.py）。
"""
import concurrent.futures as cf
from collections import Counter
import html
import json
import os
import re
import shutil
import sys
import threading
import time
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import index_data as IDX  # noqa: E402
import rotation as ROT  # noqa: E402
import rs as RS  # noqa: E402
import late as LATE  # noqa: E402
import signals as S  # noqa: E402
import sim_data as SIM  # noqa: E402
from official import NO_DATA, Official, official_ret, weekdays  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE_SRC = os.path.join(ROOT, "site")
OUT = os.environ.get("OUT_DIR", os.path.join(ROOT, "_site"))
PREV_URL = os.environ.get("SITE_URL", "https://htnvt241.github.io/ma-breakout/").rstrip("/") + "/"
MOCK_DIR = os.environ.get("MOCK_DIR")

START_FLOOR = date(2022, 1, 1)   # 訊號清單最早從這天起算
SIM_START = "2015-01-01"         # 交易模擬從這天起（價格從 2014 年起抓，給 MA200 暖機）
FETCH_FLOOR = date(2014, 1, 1)
THEMES_CSV = (os.path.join(MOCK_DIR, "themes.csv") if MOCK_DIR and os.path.exists(os.path.join(MOCK_DIR, "themes.csv"))
              else os.path.join(ROOT, "themes", "xq_themes.csv"))   # 產業輪動：XQ「台股精選主題」成分股名單
KEEP_MONTHS = 60                 # 只保留 5 年
PX_BUFFER_MONTHS = 13            # 價格多留的暖機期間
MIN_FRESH_RATIO = 0.90           # 至少 90% 股票要抓到新資料才發布
FETCH_TIME_BUDGET = 40 * 60      # 抓資料最多 40 分鐘，超過的沿用舊資料
WORKERS = 6
OFFICIAL_BUDGET = 25 * 60       # 每次最多花 25 分鐘抓官方資料，沒抓完的下次繼續（抓過的會存起來）
BENCH = ("0050", "0050.TW")

TPE = timezone(timedelta(hours=8))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def log(*a):
    print(*a, flush=True)


def months_back(d, m):
    y, mo = d.year, d.month - m
    while mo <= 0:
        mo += 12
        y -= 1
    return date(y, mo, 1)


def window(today):
    sig_start = max(months_back(today, KEEP_MONTHS), START_FLOOR)
    px_start = months_back(sig_start, PX_BUFFER_MONTHS)
    return sig_start, px_start


# ---------------------------------------------------------------- 網路
_tls = threading.local()


def session():
    import requests
    if not hasattr(_tls, "s"):
        _tls.s = requests.Session()
        _tls.s.headers["User-Agent"] = UA
    return _tls.s


def http_get(url, timeout=60, tries=3):
    last = None
    for i in range(tries):
        try:
            r = session().get(url, timeout=timeout)
            if r.status_code == 404:
                return None
            if r.status_code == 429 or r.status_code >= 500:
                raise RuntimeError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(4 * (i + 1) ** 2)
    raise RuntimeError(f"{url}: {last}")


def get_prev(path):
    """讀前一版網站上的檔案（失敗回傳 None）。"""
    if MOCK_DIR:
        p = os.path.join(MOCK_DIR, "prev", path)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        return None
    try:
        r = http_get(PREV_URL + path + f"?t={int(time.time())}", timeout=30, tries=2)
        return r.json() if r is not None else None
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- 股票清單
class _Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell, self.in_td = [], None, "", False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag == "td" and self.row is not None:
            self.in_td, self.cell = True, ""

    def handle_endtag(self, tag):
        if tag == "td" and self.in_td:
            self.row.append(html.unescape(self.cell).strip())
            self.in_td = False
        elif tag == "tr" and self.row is not None:
            if self.row:
                self.rows.append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.in_td:
            self.cell += data


def parse_isin(text, market):
    """證交所 ISIN 頁：取「股票」區段＋「創新板」區段內 4 位數代號的普通股。
    創新板股票在 ISIN 頁是獨立的「創新板」區段（市場別「上市臺灣創新板」，名稱加註「-創」），
    算作上市股，名稱去掉「-創」，另外用第 6 欄 tib＝1 標記。"""
    p = _Table()
    p.feed(text)
    out, section = [], ""
    for row in p.rows:
        if len(row) == 1 or (len(row) >= 1 and all(not c for c in row[1:])):
            section = row[0].strip()
            continue
        tib = "創新板" in section
        if len(row) < 6 or not (section == "股票" or tib):
            continue
        m = re.match(r"^(\d{4})[\s　]+(.+)$", row[0])
        if not m:
            continue
        mk = row[3]
        if tib and not row[5].strip().startswith("ES"):   # 創新板區段只取普通股（CFI 代碼 ES 開頭）
            continue
        if market == 0 and not mk.startswith("上市"):
            continue
        if market == 1 and not mk.startswith("上櫃"):
            continue
        ind = row[4].strip() or "其他"
        if ind.endswith("工業") and len(ind) > 3:      # 水泥工業 → 水泥、鋼鐵工業 → 鋼鐵
            ind = ind[:-2]
        elif ind.endswith("業") and len(ind) > 2:     # 半導體業 → 半導體
            ind = ind[:-1]
        listed = row[2].strip().replace("/", "-") if re.match(r"^\d{4}/\d{2}/\d{2}$", row[2].strip()) else ""
        name = m.group(2).strip()
        if tib:
            name = re.sub(r"-?創$", "", name).rstrip("-")   # 巨鎧精密-創 → 巨鎧精密；發達-KY創 → 發達-KY
        out.append([m.group(1), name, market, ind, listed, 1 if tib else 0])
    return out


def fetch_stock_list():
    if MOCK_DIR:
        with open(os.path.join(MOCK_DIR, "stocks.json"), encoding="utf-8") as f:
            return json.load(f)
    def one(mode, market):
        r = http_get(f"https://isin.twse.com.tw/isin/C_public.jsp?strMode={mode}", timeout=120)
        part = parse_isin(r.content.decode("cp950", "replace"), market)
        n_tib = sum(1 for x in part if x[5])
        log(f"股票清單 {'上市' if market == 0 else '上櫃'}：{len(part)} 檔" + (f"（含創新板 {n_tib} 檔）" if market == 0 else ""))
        if len(part) < 300:
            raise RuntimeError(f"股票清單筆數異常（{len(part)}）")
        return part
    with cf.ThreadPoolExecutor(2) as ex:   # 兩頁同時抓
        out = sum(ex.map(lambda a: one(*a), ((2, 0), (4, 1))), [])
    out.sort(key=lambda x: x[0])
    return out


# ---------------------------------------------------------------- 價格
def parse_chart(js, px_start):
    res = js["chart"]["result"][0]
    ts = res.get("timestamp") or []
    off = res.get("meta", {}).get("gmtoffset", 28800) or 0
    q = res["indicators"]["quote"][0]
    adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or q.get("close")
    drop = None   # 盤中執行時 Yahoo 會給「今天到目前為止」的價格 → 去掉
    try:
        reg = res["meta"]["currentTradingPeriod"]["regular"]
        if time.time() < reg["end"] + 20 * 60:
            drop = (datetime.fromtimestamp(reg["end"], tz=timezone.utc) + timedelta(seconds=off)).date().isoformat()
    except (KeyError, TypeError):
        pass
    rows = {}
    start = px_start.isoformat()
    for i, t in enumerate(ts):
        try:
            o, h, l, c, v, a = (q["open"][i], q["high"][i], q["low"][i], q["close"][i],
                                q["volume"][i], adj[i])
        except (IndexError, KeyError, TypeError):
            continue
        if None in (o, h, l, c, a) or c <= 0 or a <= 0:
            continue
        v = v or 0
        if v == 0 and o == h == l == c:   # 沒有成交的日子（停牌、颱風假），資料源常重複前一天價格
            continue
        d = (datetime.fromtimestamp(t, tz=timezone.utc) + timedelta(seconds=off)).date().isoformat()
        if d < start or d == drop:
            continue
        rows[d] = (float(o), float(h), float(l), float(c), float(a), float(v))
    return [(d,) + rows[d] for d in sorted(rows)]


def fetch_yahoo(symbol, px_start):
    if MOCK_DIR:
        p = os.path.join(MOCK_DIR, "px", symbol + ".json")
        if not os.path.exists(p):
            return None
        with open(p, encoding="utf-8") as f:
            return [tuple(r) for r in json.load(f) if r[0] >= px_start.isoformat()]
    p1 = int(datetime(px_start.year, px_start.month, px_start.day, tzinfo=timezone.utc).timestamp()) - 86400 * 7
    p2 = int(time.time()) + 86400
    last = None
    for host in ("query2.finance.yahoo.com", "query1.finance.yahoo.com"):
        url = (f"https://{host}/v8/finance/chart/{symbol}?period1={p1}&period2={p2}"
               f"&interval=1d&events=div%2Csplit&includeAdjustedClose=true")
        try:
            r = http_get(url, timeout=40, tries=2)
            if r is None:
                return None
            js = r.json()
            if not js.get("chart", {}).get("result"):
                return None
            return parse_chart(js, px_start)
        except Exception as e:  # noqa: BLE001
            last = e
    raise RuntimeError(str(last))


def fetch_one(stock, px_start):
    code, market = stock[0], stock[2]
    suffixes = (".TW", ".TWO") if market == 0 else (".TWO", ".TW")
    for suf in suffixes:   # 轉上市／轉上櫃的股票，代號後綴可能還沒更新
        rows = fetch_yahoo(code + suf, px_start)
        if rows:
            return rows
    return None


def encode_px(rows, adj, f):
    """K 線檔（網頁畫圖用）。為了縮小檔案：
    d0＝第一天（YYYYMMDD），dd＝與前一筆相差幾天；o/h/l/c＝還原權值後的價格；v＝成交張數；
    fx＝[[從第幾筆開始, 實際價格÷還原價格], ...]（除權息才會變，所以只記變動點）。"""
    ds = [date.fromisoformat(r[0]) for r in rows]
    fx, last = [], None
    for i, x in enumerate(1 / f):
        if last is None or abs(x / last - 1) > 1e-3:
            fx.append([i, round(float(x), 6)])
            last = x
    p2 = lambda v: round(float(v), 2) if v >= 10 else round(float(v), 3)  # noqa: E731
    return {
        "d0": ymd_int(rows[0][0]),
        "dd": [0] + [(ds[i] - ds[i - 1]).days for i in range(1, len(ds))],
        "o": [p2(r[1] * f[i]) for i, r in enumerate(rows)],
        "h": [p2(r[2] * f[i]) for i, r in enumerate(rows)],
        "l": [p2(r[3] * f[i]) for i, r in enumerate(rows)],
        "c": [p2(a) for a in adj],
        "v": [int(round(r[6] / 1000)) for r in rows],
        "fx": fx,
    }


def prev_px_to_rows(js):
    """前一版網站的 K 線檔轉回 rows（只用在本次抓失敗時）。"""
    out, d = [], datetime.strptime(str(js["d0"]), "%Y%m%d").date()
    fx = dict((i, x) for i, x in js["fx"])
    k = 1.0
    for i, dd in enumerate(js["dd"]):
        d += timedelta(days=dd)
        k = fx.get(i, k)
        out.append((d.isoformat(), js["o"][i] * k, js["h"][i] * k, js["l"][i] * k,
                    js["c"][i] * k, js["c"][i], js["v"][i] * 1000))
    return out


# ---------------------------------------------------------------- 資料檢查
def check_stock(code, name, dates, adj, cal_idx, sig_start_s, fetch_first, listed=""):
    """回傳這檔股票的檢查結果（list of dict）。"""
    flags = []
    pos = [cal_idx.get(d) for d in dates]
    # 上市櫃日之前（Yahoo 會附上興櫃時期的交易，興櫃沒有漲跌幅限制）＋上市櫃後前 5 天不檢查
    first_listed = next((k for k, d in enumerate(dates) if d >= listed), len(dates)) if listed else 0
    for t in range(1, len(dates)):
        if pos[t] is None or pos[t - 1] is None:
            continue
        gap = pos[t] - pos[t - 1]
        # 新上市（資料第一天晚於抓取起點）前 5 天、停牌 3 天以上恢復交易的前 5 天，沒有漲跌幅限制
        listed_new = dates[0] > fetch_first
        if (listed_new and t < 5) or t < first_listed + 5 and listed and dates[0] < listed:
            continue
        recent_resume = any(pos[j] is None or pos[j - 1] is None or (pos[j] - pos[j - 1]) >= 3
                            for j in range(max(1, t - 4), t + 1))
        if recent_resume:
            continue
        ret = adj[t] / adj[t - 1] - 1
        # 中間缺了幾個交易日（Yahoo 漏資料或零成交），上限就按天數複利放寬：缺 1 天 → ±21%
        lim_up, lim_dn = 1.105 ** gap - 1, 1 - 0.895 ** gap
        if (ret > lim_up or ret < -lim_dn) and dates[t] >= sig_start_s:
            flags.append({"code": code, "name": name, "kind": "big", "date": dates[t],
                          "ret": round(ret, 4)})
    return flags


# ---------------------------------------------------------------- 主程式
def r4(x):
    return None if x is None or not np.isfinite(x) else round(float(x), 4)


def ymd_int(d):
    return int(d.replace("-", ""))


def build_calendar(data, last_date):
    cnt = Counter(d for rows in data.values() for d in {r[0] for r in rows})
    cal = sorted(d for d, k in cnt.items() if k >= 0.3 * max(1, len(data)) and d <= last_date)
    return cal


def pick_factor(rows, i, own):
    """還原係數（還原價÷實際價）：自己的係數在前後兩天之間就用自己的，否則用後一天的。"""
    prev = rows[i - 1][5] / rows[i - 1][4] if i > 0 else None
    nxt = rows[i + 1][5] / rows[i + 1][4] if i + 1 < len(rows) else None
    cands = [x for x in (prev, nxt) if x]
    if not cands:
        return own
    if min(cands) * 0.995 <= own <= max(cands) * 1.005:
        return own
    return nxt or prev


def scaled_row(prev, d, o, r):
    """用官方當天漲跌幅 r（收盤÷參考價）接在 Yahoo 前一筆 prev 後面，換算成 Yahoo 的價格尺度。"""
    f = prev[5] / prev[4]                 # 還原係數（還原價÷Yahoo 收盤）
    adj = prev[5] * r
    raw = adj / f
    k = raw / o[3]                        # 官方價格 → Yahoo 尺度
    vol = o[3] * o[4] / raw               # 讓「成交額＝收盤×量」和官方一致
    return (d, o[0] * k, o[1] * k, o[2] * k, raw, adj, vol)


def fix_kind(rows, i, r, cal_idx):
    """分辨錯誤種類：看隔天。
    single＝只有這一天錯（例如多打兩個 0，隔天就恢復）→ 換掉這一天後，隔天的漲跌會變正常；
    shift ＝從這天起 Yahoo 整段尺度不同（例如減資、配股沒調整好）→ 隔天本來就正常，要調整之前的價格。"""
    if i + 1 >= len(rows):
        return "single"
    gap = (cal_idx.get(rows[i + 1][0], 0) - cal_idx.get(rows[i][0], 0)) or 1
    up, dn = 1.105 ** gap, 0.895 ** gap
    new_d = rows[i - 1][5] * r
    nxt_single = rows[i + 1][5] / new_d       # 換掉這一天後，隔天的漲跌
    nxt_shift = rows[i + 1][5] / rows[i][5]   # 調整之前價格的話，隔天的漲跌（不變）
    ok = lambda x: dn <= x <= up              # noqa: E731
    if ok(nxt_single) and not ok(nxt_shift):
        return "single"
    if ok(nxt_shift) and not ok(nxt_single):
        return "shift"
    return "single" if abs(nxt_single - 1) < abs(nxt_shift - 1) else "shift"


def insert_row(rows, d, o):
    """把官方資料 o=[開,高,低,收,量,漲跌] 插進 rows（依日期排序）；已經有這天就不動。"""
    import bisect
    ds = [r[0] for r in rows]
    i = bisect.bisect_left(ds, d)
    if i < len(rows) and rows[i][0] == d:
        return False
    if i == 0 or i == len(rows):   # 不在這檔股票的資料期間內
        return False
    r = official_ret(o)
    if r is None:                  # 這天無法比較漲跌（除權息不比價等），不補
        return False
    rows.insert(i, scaled_row(rows[i - 1], d, o, r))
    return True


def skip_publish():
    """通知 GitHub Actions：這次不用發布（不算失敗）。"""
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as fh:
            fh.write("skip=true\n")
    if os.path.exists(OUT):
        shutil.rmtree(OUT)


def main():
    t0 = time.time()
    now = datetime.now(TPE)
    today = now.date()
    if MOCK_DIR and os.environ.get("MOCK_TODAY"):
        today = date.fromisoformat(os.environ["MOCK_TODAY"])
    sig_start, px_start = window(today)
    sig_start_s = sig_start.isoformat()
    fetch_start = min(px_start, FETCH_FLOOR)
    log(f"訊號清單起算日 {sig_start}，K 線圖起算日 {px_start}，交易模擬起算日 {SIM_START}（價格從 {fetch_start} 抓）")

    prev_meta = get_prev("data/meta.json")
    prev_check = get_prev("data/check.json") or {}

    # 1. 股票清單（證交所網站很慢，一天只抓一次，同一天的其他次執行沿用前一版網站的清單）
    prev_list = get_prev("data/stocks.json")
    today_s = today.isoformat()
    try:
        cached = (prev_list or {}).get("all") or []
        if prev_list and prev_list.get("list_date") == today_s and cached and len(cached[0]) >= 6 and not MOCK_DIR:
            stocks = prev_list.get("all") or prev_list["list"]
            list_date = today_s
            log(f"股票清單：沿用今天稍早抓的 {len(stocks)} 檔")
        else:
            stocks = fetch_stock_list()
            list_date = today_s
    except Exception as e:  # noqa: BLE001
        log(f"股票清單抓取失敗：{e}，改用前一版網站的清單")
        if not prev_list:
            sys.exit("❌ 股票清單抓不到，前一版也沒有，停止發布")
        stocks = prev_list.get("all") or prev_list["list"]
        list_date = prev_list.get("list_date", "")

    # 2. 大盤基準 0050
    bench = fetch_yahoo(BENCH[1], fetch_start)
    if not bench or len(bench) < 200:
        sys.exit("❌ 0050（大盤對照）抓不到，停止發布")

    # 3. 各股價格
    data, failed = {}, []
    with cf.ThreadPoolExecutor(WORKERS) as ex:
        futs = {}
        for s in stocks:
            futs[ex.submit(lambda st: None if time.time() - t0 > FETCH_TIME_BUDGET else fetch_one(st, fetch_start), s)] = s
        done = 0
        for fu in cf.as_completed(futs):
            s = futs[fu]
            done += 1
            try:
                rows = fu.result()
            except Exception as e:  # noqa: BLE001
                rows = None
                log(f"  {s[0]} 抓取失敗：{e}")
            if rows:
                data[s[0]] = rows
            else:
                failed.append(s)
            if done % 200 == 0:
                log(f"  已處理 {done}/{len(stocks)}（{time.time() - t0:.0f} 秒）")

    fresh = len(data)
    reused, nodata = [], []
    for s in failed:
        js = get_prev(f"data/px/{s[0]}.json")
        if js:
            data[s[0]] = [r for r in prev_px_to_rows(js) if r[0] >= fetch_start.isoformat()]
            reused.append(s[0])
        else:
            nodata.append(s[0])
    ratio = fresh / max(1, len(stocks))
    log(f"抓到新資料 {fresh}/{len(stocks)}（{ratio:.1%}），沿用舊資料 {len(reused)}，沒有資料 {len(nodata)}")
    if ratio < MIN_FRESH_RATIO:
        sys.exit(f"❌ 只有 {ratio:.1%} 的股票抓到新資料（門檻 {MIN_FRESH_RATIO:.0%}），停止發布，網站維持前一版")

    # 最新交易日：超過三成股票（這次新抓到的）有資料的最後一天。
    # 不用 0050 判斷：Yahoo 有時候 0050 會少最後一天甚至連缺好幾天，全部股票就會被卡住。
    cnt = Counter(r[0] for code, rows in data.items() if code not in reused for r in rows)
    last_date = max(d for d, k in cnt.items() if k >= 0.3 * max(1, fresh))
    for code in data:
        data[code] = [r for r in data[code] if r[0] <= last_date]
    log(f"最新交易日 {last_date}（0050 在 Yahoo 的最後一天是 {bench[-1][0]}）")
    if prev_meta and prev_meta.get("last_date", "") > last_date:
        # 不是錯誤：Yahoo 偶爾在半夜暫時少最後一天。這次不發布、網站維持原樣，也不寄信。
        log(f"⏭ 這次抓到的最新交易日 {last_date} 比網站上的 {prev_meta['last_date']} 還舊，"
            f"這次略過不發布（網站維持原樣），下次排程再試")
        skip_publish()
        return


    # 3b. 用官方每日收盤行情修正 Yahoo 資料
    # 注意：Yahoo 的價格已經依之後的分割、減資、配股調整過，和官方「當時的實際價格」尺度不同，
    # 所以一律比「漲跌幅」：官方當天漲跌幅＝收盤 ÷ 參考價，套在 Yahoo 前一筆的價格上。
    off = Official(http_get, log, get_prev("data/official.json"),
                   os.path.join(MOCK_DIR, "") if MOCK_DIR else None, OFFICIAL_BUDGET)
    listed_of = {s[0]: (s[4] if len(s) > 4 else "") for s in stocks}
    names = {s[0]: s[1] for s in stocks}
    repairs = []

    # (1) Yahoo 整個市場都缺的平日：官方有資料 → 補進去
    cal = build_calendar(data, last_date)
    calset = set(cal)
    probe = [d for d in weekdays(cal[0], last_date) if d not in calset]
    added_days = []
    for d in probe:
        res = off.day(d, probe=True)
        if res is None or res == NO_DATA:
            continue
        off.mark_full(d)
        n = 0
        for code, rows in data.items():
            o = res["tw"].get(code) or res["two"].get(code)
            if o and insert_row(rows, d, o):
                n += 1
        if n:
            added_days.append(d)
            repairs.append({"kind": "補缺日", "date": d, "count": n})
            log(f"  {d}：Yahoo 整個市場都缺這天，用官方資料補了 {n} 檔")
    log(f"官方資料：檢查 {len(probe)} 個 Yahoo 缺的平日，補回 {len(added_days)} 個交易日"
        f"（假日 {sum(1 for d in probe if d in off.holidays)} 天）")

    # (2) 可疑漲跌：抓需要的官方日子（最近的優先），再「依日期由舊到新」逐檔比對修正。
    #     修正後可能在隔天冒出新的可疑漲跌（Yahoo 從某天起整段價格尺度不對），所以重複最多 3 輪。
    fixed, need_all, handled, pre = 0, {}, set(), []
    for rnd in range(3):
        cal = build_calendar(data, last_date)
        cal_idx = {d: i for i, d in enumerate(cal)}
        pre = []
        for code, rows in data.items():
            if len(rows) >= 2:
                pre += check_stock(code, names.get(code, ""), [r[0] for r in rows], [r[5] for r in rows],
                                   cal_idx, SIM_START, cal[0], listed_of.get(code, ""))
        todo = [x for x in pre if (x["code"], x["date"]) not in handled]
        if not todo:
            break
        need = {}
        for x in todo:
            need.setdefault(x["date"], set()).add(x["code"])
            need_all.setdefault(x["date"], set()).add(x["code"])
        for d in sorted(need, reverse=True):
            off.day(d, need[d])
        per_stock = {}
        for x in todo:
            per_stock.setdefault(x["code"], []).append(x["date"])
        n_round = 0
        for code, ds in per_stock.items():
            rows = data[code]
            for d in sorted(ds):
                v = off.cached(d, {code})
                if v is None:
                    continue          # 這次沒抓到，下次再處理
                handled.add((code, d))
                o = (v["tw"].get(code) or v["two"].get(code)) if v != NO_DATA else None
                r = official_ret(o)
                i = next((k for k, row in enumerate(rows) if row[0] == d), None)
                if r is None or i is None or i == 0:
                    continue
                p0 = cal_idx.get(rows[i - 1][0])
                if p0 is None or cal_idx.get(d) != p0 + 1:
                    continue   # Yahoo 前一筆不是前一個交易日，無法確定，不動
                y_ret = rows[i][5] / rows[i - 1][5]
                if abs(y_ret / r - 1) <= 0.01:
                    continue
                kind = fix_kind(rows, i, r, cal_idx)
                if kind == "single":     # 只有這一天錯：換掉這一天
                    rows[i] = scaled_row(rows[i - 1], d, o, r)
                    label = "修正單日價格"
                else:                    # 從這天起整段尺度不同：把之前的還原價整段等比例調整
                    k = y_ret / r
                    for j in range(i):
                        rr = rows[j]
                        rows[j] = (rr[0], rr[1], rr[2], rr[3], rr[4], rr[5] * k, rr[6])
                    label = "調整之前的還原價"
                repairs.append({"kind": "修正價格", "how": label, "date": d, "code": code,
                                "name": names.get(code, ""), "yahoo": round(y_ret - 1, 4),
                                "official": round(r - 1, 4)})
                fixed += 1
                n_round += 1
        log(f"  第 {rnd + 1} 輪：可疑漲跌 {len(todo)} 筆、{len(need)} 個日子，修正 {n_round} 筆")
        if n_round == 0:
            break
    for d, codes in need_all.items():
        off.keep_only(d, codes)
    pending = sorted(d for d in need_all if off.cached(d, need_all[d]) is None)
    for x in [r for r in repairs if r["kind"] == "修正價格"][:25]:
        log(f"  修正 {x['code']} {x['name']} {x['date']}：Yahoo 當日 {x['yahoo']:+.1%} → 官方 {x['official']:+.1%}（{x['how']}）")
    log(f"官方資料：修正 {fixed} 筆（{dict(Counter(x['how'] for x in repairs if x['kind'] == '修正價格'))}）；"
        f"本次新抓 {off.fetched} 天，抓失敗 {len(off.failed)} 天，時間不夠留到下次 {len(pending)} 天")

    # 交易日曆：超過三成股票有成交的日子才算交易日（只看 0050 一檔，遇到 Yahoo 漏資料就會錯）
    cal = build_calendar(data, last_date)
    cal_idx = {d: i for i, d in enumerate(cal)}
    bench_dates = {r[0] for r in bench}
    bench_missing = [d for d in cal if d not in bench_dates and d >= sig_start_s]
    if bench_missing:
        log(f"0050 在 Yahoo 缺少 {len(bench_missing)} 個交易日：{', '.join(bench_missing[:20])}")
    log(f"交易日曆 {len(cal)} 天（{cal[0]} ~ {cal[-1]}）")

    # 3c. 大盤指數（加權、櫃買）：官方每月歷史行情為主、Yahoo 補；抓不到不擋發布
    idx_fetch = months_back(px_start, 14).isoformat()   # 多抓一年給均線、訊號暖機
    idx_out = months_back(px_start, 7).isoformat()      # 網頁檔從這天起（K 線圖第一天的 120MA 就有值）
    ioff = IDX.IndexOfficial(http_get, log, get_prev("data/index_official.json"),
                             os.path.join(MOCK_DIR, "") if MOCK_DIR else None)
    months = IDX.month_list(idx_fetch, last_date)
    idx_files, idx_check, idx_rows = {}, {}, {}
    for key, info in IDX.INDEXES.items():
        try:
            ioff.update(key, months, set(months[-2:]))
            try:
                yrows = fetch_yahoo(info["yahoo"], date.fromisoformat(idx_fetch))
            except Exception as e:  # noqa: BLE001
                log(f"  {info['name']} Yahoo 抓取失敗：{e}")
                yrows = None
            rows, chk = IDX.merge(key, yrows, ioff.rows(key), cal, idx_fetch, last_date)
            if len(rows) < 150:
                raise RuntimeError(f"資料只有 {len(rows)} 天")
            idx_rows[key] = rows
            c = np.array([r[4] for r in rows])
            k0 = next((k for k, r in enumerate(rows) if r[0] >= idx_out), 0)
            idx_files[key] = IDX.encode(rows, S.compute_stock(c), S.compute_bear(c), k0, info["name"])
            chk["missing"] = [d for d in chk["missing"] if d >= px_start.isoformat()]
            chk["status"] = "ok"
            log(f"{info['name']}：{len(rows)} 天（官方 {chk['official_days']}、Yahoo {chk['yahoo_days']}），"
                f"官方修正 {chk['fixed_total']} 天、補 {chk['filled_total']} 天，"
                f"K 線圖期間缺 {len(chk['missing'])} 個交易日，最後一天 {chk['last']}"
                + (f"；{chk['note']}" if chk.get("note") else ""))
        except Exception as e:  # noqa: BLE001
            prev = get_prev(f"data/idx/{key}.json")
            chk = {"name": info["name"], "status": "reused" if prev else "none", "note": str(e)}
            if prev:
                idx_files[key] = prev
            log(f"⚠️ {info['name']} 這次產生失敗（{e}），{'沿用前一版' if prev else '網頁上會顯示暫時無法取得'}")
        idx_check[key] = chk
    log(f"指數官方資料：本次抓 {ioff.fetched} 個月，失敗 {len(ioff.failed)} 個月")

    # 3d. RS 評級（上市＋上櫃一起排名，K 線圖期間每天都算好）
    t_rs = time.time()
    rs_map, rs_counts = RS.compute(data, stocks, cal, px_start.isoformat())
    rs_last = rs_counts.get(last_date, 0)
    log(f"RS 評級：{len(rs_counts)} 天，最新一天 {rs_last} 檔有評級（{time.time() - t_rs:.0f} 秒）")
    rs_chk_n, rs_chk_bad = RS.self_check(data, cal, rs_map, {s[0]: (s[4] if len(s) > 4 else "") for s in stocks})
    log(f"RS 自我檢查（最新一天獨立重算 {rs_chk_n} 檔）：順序不一致 {rs_chk_bad} 處")
    lastv = [m.get(last_date) for m in rs_map.values() if m.get(last_date)]
    log("RS 最新一天分布（1-10,11-20,...,91-99）：" + str([sum(1 for v in lastv if min(9, (v - 1) // 10) == k) for k in range(10)]))
    nm = {s[0]: s[1] for s in stocks}
    log("RS 抽查：" + "、".join(f"{c} {nm.get(c, '')} {rs_map.get(c, {}).get(last_date, '—')}"
                               for c in ("2330", "2317", "2454", "2412", "2308", "3029", "1101", "2603")))

    # 3e. 產業輪動圖（族群指數、成交金額、量增家數）；失敗不擋發布，沿用前一版
    rot_web, rot_check = None, {"status": "none"}
    try:
        t_rot = time.time()
        rot_web, rot_check = ROT.compute(data, stocks, cal, idx_rows.get("TWII"),
                                         THEMES_CSV, log)
        rot_check["status"] = "ok"
        log(f"產業輪動：完成（{time.time() - t_rot:.0f} 秒）")
    except Exception as e:  # noqa: BLE001
        import traceback
        rot_web = get_prev("data/rot.json")
        rot_check = {"status": "reused" if rot_web else "none", "note": str(e)}
        log(f"⚠️ 產業輪動這次產生失敗（{e}），{'沿用前一版' if rot_web else '網頁上會顯示暫時無法取得'}\n{traceback.format_exc()}")

    # 3f. 訊號清單的「主題強度排名」：每個主題每天的 120 日強度排名（完整歷史）；失敗時這兩欄留空，不擋發布
    th_names, th_rank, th_mem = [], None, {}
    try:
        th_names, th_rank, th_mem = ROT.rank_history(data, stocks, cal, THEMES_CSV, log)
        if rot_web and rot_check.get("status") == "ok":
            rot_check.update(ROT.rank_check(th_rank, rot_web, th_names))
            log(f"主題強度排名自我檢查：和產業輪動圖最新一天排名不同 {rot_check['rank_diff']} 個、前 20 名不同 {rot_check['top20_diff']} 個")
    except Exception as e:  # noqa: BLE001
        import traceback
        th_rank = None
        rot_check["rank_error"] = str(e)
        log(f"⚠️ 主題強度排名產生失敗（{e}），訊號清單的主題兩欄這次留空\n{traceback.format_exc()}")

    # 4. 計算
    bench_adj = {r[0]: r[5] for r in bench}
    if os.environ.get("RS_STUDY") == "true":   # 手動觸發的一次性研究，不影響網站內容
        try:
            import rs_study
            rs_study.run(data, stocks, cal, bench_adj, log)
        except Exception as e:  # noqa: BLE001
            import traceback
            log(f"RS 研究失敗：{e}\n{traceback.format_exc()}")
        try:
            import rs_line_study
            rs_line_study.run(data, stocks, cal, bench_adj, http_get, fetch_yahoo, get_prev("data/index_official.json"), log)
        except Exception as e:  # noqa: BLE001
            import traceback
            log(f"RS 線研究失敗：{e}\n{traceback.format_exc()}")
    # 沒勾分析時沿用網站上前一次的分析結果，避免之後的每日更新把它蓋掉（2026-12-22 第五輪結果就被緊接著的排程更新蓋掉過）
    rot_study = None if os.environ.get("ROT_STUDY") == "true" else get_prev("data/rot_study.json")
    if os.environ.get("ROT_STUDY") == "true":   # 手動觸發的一次性研究：產業輪動★轉強有效性（結果寫到 data/rot_study.json）
        try:
            import rotation_study
            t_rs2 = time.time()
            rot_study = rotation_study.run(data, stocks, cal, bench_adj, THEMES_CSV,
                                           os.path.join(ROOT, "themes", "xq_subindustry.csv"), log)
            rot_study["generated"] = now.strftime("%Y-%m-%d %H:%M")
            try:
                rot_study["unmapped"] = rotation_study.unmapped(data, stocks, THEMES_CSV, http_get, log)
            except Exception as e:  # noqa: BLE001
                log(f"未對應主題股票清單失敗：{e}")
            log(f"產業輪動分析完成（{time.time() - t_rs2:.0f} 秒）")
        except Exception as e:  # noqa: BLE001
            import traceback
            log(f"產業輪動分析失敗：{e}\n{traceback.format_exc()}")
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    shutil.copytree(SITE_SRC, OUT)
    os.makedirs(os.path.join(OUT, "data", "px"), exist_ok=True)
    os.makedirs(os.path.join(OUT, "data", "idx"), exist_ok=True)
    for key, js in idx_files.items():
        with open(os.path.join(OUT, "data", "idx", f"{key}.json"), "w", encoding="utf-8") as fh:
            json.dump(js, fh, ensure_ascii=False, separators=(",", ":"))
    if rot_study:
        with open(os.path.join(OUT, "data", "rot_study.json"), "w", encoding="utf-8") as fh:
            json.dump(rot_study, fh, ensure_ascii=False)
    if rot_web:
        with open(os.path.join(OUT, "data", "rot.json"), "w", encoding="utf-8") as fh:
            json.dump(rot_web, fh, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(OUT, "data", "index_official.json"), "w", encoding="utf-8") as fh:
        json.dump(ioff.cache(idx_fetch), fh, separators=(",", ":"))

    stock_list, rows_out, flags = [], [], []
    late_rows, late_err = [], []            # 「後來轉強」名單
    idx_close = {k: {r[0]: r[4] for r in v} for k, v in idx_rows.items()}

    def theme_ranks(code, d):
        """這檔股票所屬的每個主題在訊號當天的 120 日強度排名：[[主題序號, 名次（0＝沒有排名）], ...]，名次好的在前。"""
        if th_rank is None:
            return []
        gl = th_mem.get(code, [])
        k = cal_idx.get(d)
        v = [[g, int(th_rank[g, k]) if k is not None else 0] for g in gl]
        v.sort(key=lambda x: (x[1] == 0, x[1]))
        return v
    sim_recs = {"s1": [], "lh80": [], "lh100": []}
    stale, gaps = [], []
    fetch_first = cal[0]
    for s in stocks:
        code, name, market, ind = s[:4]
        listed = s[4] if len(s) > 4 else ""
        tib = s[5] if len(s) > 5 else 0
        rows = data.get(code)
        if not rows or len(rows) < 2:
            continue
        idx = len(stock_list)
        stock_list.append([code, name, market, ind, listed, tib])
        dates = [r[0] for r in rows]
        raw_c = np.array([r[4] for r in rows])
        adj = np.array([r[5] for r in rows])
        vol = np.array([r[6] for r in rows])
        f = adj / raw_c
        res = S.compute_stock(adj)

        for t in np.nonzero(res["sig"])[0]:
            d = dates[t]
            if d < sig_start_s or d < listed:   # 還沒上市櫃（興櫃時期）不算訊號
                continue
            fw = S.forward_stats(adj, t)
            b = {}
            for h in S.HORIZONS:
                b[h] = None
                if t + h < len(dates) and d in bench_adj and dates[t + h] in bench_adj:
                    b[h] = bench_adj[dates[t + h]] / bench_adj[d] - 1
            chg = adj[t] / adj[t - 1] - 1 if t > 0 else None
            rows_out.append([
                d, idx, int(res["type"][t]), int(res["streak"][t]),
                round(float(raw_c[t]), 2), r4(chg), int(round(raw_c[t] * vol[t] / 1e4)),
                r4(res["s5"][t]), r4(res["s10"][t]), r4(res["s20"][t]),
                r4(fw["r5"]), r4(fw["r10"]), r4(fw["r20"]),
                r4(b[5]), r4(b[10]), r4(b[20]),
                r4(fw["rn"]), r4(fw["hi"]), r4(fw["lo"]),
                theme_ranks(code, d),
            ])

        ic = idx_close.get("TWOII" if market else "TWII")
        if ic:
            try:
                for x in LATE.for_stock(rows, res, listed, ic, rs_map.get(code, {}), sig_start_s):
                    late_rows.append([x[0], idx] + x[1:] + [theme_ranks(code, x[1]), theme_ranks(code, x[0])])
            except Exception as e:  # noqa: BLE001  這個名單出錯不擋網站發布
                late_err.append(f"{code} {e}")

        k0 = next((k for k, d in enumerate(dates) if d >= px_start.isoformat()), len(dates))
        if k0 < len(dates):   # K 線圖只放 px_start 之後（檔案比較小）；更早的只給交易模擬用
            with open(os.path.join(OUT, "data", "px", f"{code}.json"), "w", encoding="utf-8") as fh:
                js = encode_px(rows[k0:], adj[k0:], f[k0:])
                rm = rs_map.get(code, {})
                js["rs"] = [rm.get(d, 0) for d in dates[k0:]]   # RS 評級，0＝沒有評級（上市櫃未滿 240 個交易日）
                json.dump(js, fh, separators=(",", ":"))

        # 交易模擬紀錄
        in_cal = np.array([d in cal_idx for d in dates])
        if in_cal.sum() > 1:
            ii = np.nonzero(in_cal)[0]
            cpos = np.array([cal_idx[dates[k]] for k in ii])
            ao = np.array([rows[k][1] * f[k] for k in ii])
            ac, rc, vv = adj[ii], raw_c[ii], vol[ii]
            ok_d = np.array([dates[k] >= SIM_START and dates[k] >= listed for k in ii])
            pick = {"s1": res["sig"][ii] & (res["type"][ii] == S.TYPE_FIRST) & ok_d,
                    "lh80": S.compute_longhigh(ac, 80) & ok_d,
                    "lh100": S.compute_longhigh(ac, 100) & ok_d}
            for key, m in pick.items():
                sim_recs[key] += SIM.stock_records(len(cal), cpos, ao, ac, rc, vv, np.nonzero(m)[0], idx)

        # 資料檢查
        flags += check_stock(code, name, dates, adj, cal_idx, SIM_START, fetch_first, listed)
        if dates[-1] < last_date and code not in reused:
            stale.append({"code": code, "name": name, "last": dates[-1]})
        first_pos = cal_idx.get(dates[0])
        if first_pos is not None:
            have = set(dates)
            miss = [d for d in cal[first_pos:cal_idx.get(dates[-1], len(cal) - 1) + 1]
                    if d not in have and d >= sig_start_s]
            if miss:
                gaps.append({"code": code, "name": name, "days": len(miss), "from": miss[0], "to": miss[-1]})

    rows_out.sort(key=lambda r: (r[0], stock_list[r[1]][0]))
    for x in flags:   # 剩下的可疑漲跌：標註官方資料的比對結果
        v = off.cached(x["date"], {x["code"]})
        o = (v["tw"].get(x["code"]) or v["two"].get(x["code"])) if v and v != NO_DATA else None
        r = official_ret(o)
        x["off"] = ("" if v is None else "none" if not o else "noref" if r is None
                    else "same" if abs((1 + x["ret"]) / r - 1) <= 0.01 else "diff")

    # 可疑漲跌的成因分析（寫在執行紀錄裡）
    if flags:
        diag = {"實際收盤也超過上限": 0, "除權息調整造成": 0, "其他": 0}
        per_stock = Counter(x["code"] for x in flags)
        samples = []
        for x in flags:
            rows = data[x["code"]]
            i = next(k for k, r in enumerate(rows) if r[0] == x["date"])
            raw_ret = rows[i][4] / rows[i - 1][4] - 1
            f0, f1 = rows[i - 1][5] / rows[i - 1][4], rows[i][5] / rows[i][4]
            if abs(raw_ret) > 0.105:
                k = "實際收盤也超過上限"
            elif abs(f1 / f0 - 1) > 0.01:
                k = "除權息調整造成"
            else:
                k = "其他"
            diag[k] += 1
            if len(samples) < 40 and len(samples) < 15 * (1 + list(diag).index(k)):
                samples.append(f"{x['code']} {x['date']} 還原{x['ret']:+.1%} 實際{raw_ret:+.1%} "
                               f"收盤 {rows[i - 1][4]:.2f}→{rows[i][4]:.2f} 還原 {rows[i - 1][5]:.3f}→{rows[i][5]:.3f} [{k}]")
        log(f"剩下的可疑漲跌和官方比對：{dict(Counter(x.get('off') or '未比對' for x in flags))}")
        log(f"可疑漲跌分析：{diag}；涉及 {len(per_stock)} 檔，最多的：{per_stock.most_common(10)}")
        by_year = Counter(x["date"][:4] for x in flags)
        log(f"  依年份：{sorted(by_year.items())}")
        for t in samples:
            log("  " + t)
    miss_total = sum(g["days"] for g in gaps)
    log(f"缺交易日：{len(gaps)} 檔、共 {miss_total} 天（停牌、零成交、或 Yahoo 漏資料）；"
        f"缺最多：{[(g['code'], g['days']) for g in sorted(gaps, key=lambda g: -g['days'])[:10]]}")

    # 5. 寫檔
    fields = ["d", "s", "t", "k", "c", "chg", "amt", "m5", "m10", "m20",
              "r5", "r10", "r20", "b5", "b10", "b20", "rn", "hi", "lo", "th"]
    with open(os.path.join(OUT, "data", "signals.json"), "w", encoding="utf-8") as fh:
        json.dump({"fields": fields, "rows": rows_out, "themes": th_names}, fh, ensure_ascii=False, separators=(",", ":"))
    late_rows.sort(key=lambda x: (x[0], x[5], x[7]), reverse=True)
    log(f"後來轉強名單：{len(late_rows)} 筆，最新一天 {sum(1 for x in late_rows if x[0] == last_date)} 檔"
        + (f"；⚠️ 失敗 {len(late_err)} 檔 {late_err[:5]}" if late_err else ""))
    with open(os.path.join(OUT, "data", "late.json"), "w", encoding="utf-8") as fh:
        json.dump({"fields": LATE.FIELDS, "rows": late_rows, "days": [d for d in cal if d >= sig_start_s],
                   "missing": [k for k in IDX.INDEXES if k not in idx_close], "errors": len(late_err)},
                  fh, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(OUT, "data", "stocks.json"), "w", encoding="utf-8") as fh:
        json.dump({"fields": ["code", "name", "market", "industry", "listed", "tib"], "list": stock_list,
                   "list_date": list_date, "all": stocks},
                  fh, ensure_ascii=False, separators=(",", ":"))

    latest = [r for r in rows_out if r[0] == last_date]
    meta = {
        "generated": now.strftime("%Y-%m-%d %H:%M"),
        "last_date": last_date,
        "sig_start": sig_start_s,
        "px_start": px_start.isoformat(),
        "pool": len(stock_list),
        "signals": len(rows_out),
        "first": sum(1 for r in rows_out if r[2] == S.TYPE_FIRST),
        "stocks_with_signal": len({r[1] for r in rows_out}),
        "latest_all": len(latest),
        "latest_first": sum(1 for r in latest if r[2] == S.TYPE_FIRST),
        "bench": {"d": [ymd_int(r[0]) for r in bench], "c": [round(r[5], 3) for r in bench]},
    }
    with open(os.path.join(OUT, "data", "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, separators=(",", ":"))

    # 檢查結果：只有「這次新出現」的問題才通知（避免同一個問題每天寄信）
    old_keys = {(x.get("code"), x.get("date")) for x in prev_check.get("big", [])}
    old_reused = set(prev_check.get("reused", []))
    recent = set(cal[-5:])
    new_big = [x for x in flags if (x["code"], x["date"]) not in old_keys and x["date"] in recent]
    new_reused = [c for c in reused if c not in old_reused]
    # 創新板：股票清單裡一檔都沒有，多半是證交所改了 ISIN 頁格式 → 第一次發生時通知
    tib_n = sum(1 for s in stocks if len(s) > 5 and s[5])
    tib_missing = tib_n == 0
    new_tib_missing = tib_missing and not prev_check.get("tib_missing")
    check = {
        "generated": meta["generated"],
        "last_date": last_date,
        "status": "problem" if (new_big or new_reused or new_tib_missing) else "ok",
        "tib": tib_n, "tib_missing": tib_missing, "new_tib_missing": new_tib_missing,
        "fresh": fresh, "total": len(stocks),
        "reused": reused, "nodata": nodata,
        "big": flags, "new_big": new_big, "new_reused": new_reused,
        "stale": stale, "gaps": sorted(gaps, key=lambda x: -x["days"])[:200],
        "gaps_total": len(gaps),
        "bench_missing": bench_missing,
        "repairs": repairs,
        "official": {"fetched": off.fetched, "failed": off.failed, "pending": pending},
        "index": idx_check,
        "rs": {"check_n": rs_chk_n, "check_bad": rs_chk_bad, "last_count": rs_last, "days": len(rs_counts), "min_count": min(rs_counts.values()) if rs_counts else 0},
        "index_official_failed": ioff.failed,
        "rotation": rot_check,
    }
    with open(os.path.join(OUT, "data", "check.json"), "w", encoding="utf-8") as fh:
        json.dump(check, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT, "data", "official.json"), "w", encoding="utf-8") as fh:
        json.dump(off.cache(fetch_start.isoformat()), fh, separators=(",", ":"))

    # 交易模擬資料
    os.makedirs(os.path.join(OUT, "data", "sim"), exist_ok=True)
    bench_ff, last = [], None
    for d in cal:
        last = bench_adj.get(d, last)
        bench_ff.append(round(last, 4) if last else None)
    sim_meta = {"cal": [ymd_int(d) for d in cal], "bench": bench_ff, "sim_start": SIM_START,
                "horizons": list(SIM.HORIZONS), "path_len": SIM.PATH_LEN, "rec": SIM.REC,
                "limit": SIM.LIMIT, "strategies": {}}
    for key, recs in sim_recs.items():
        recs.sort(key=lambda b: b[:2])   # 依訊號日排序
        with open(os.path.join(OUT, "data", "sim", f"{key}.bin"), "wb") as fh:
            fh.write(b"".join(recs))
        sim_meta["strategies"][key] = {"count": len(recs)}
    with open(os.path.join(OUT, "data", "sim", "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(sim_meta, fh, separators=(",", ":"))
    log("交易模擬資料：" + "、".join(f"{k} {len(v)} 筆" for k, v in sim_recs.items()))
    with open(os.path.join(OUT, ".nojekyll"), "w") as fh:
        fh.write("")

    log(f"✅ 完成：股票池 {len(stock_list)} 檔，訊號 {len(rows_out)} 筆（首次 {meta['first']}），"
        f"最新一天 {len(latest)} 筆；可疑漲跌 {len(flags)} 筆（新 {len(new_big)}），"
        f"費時 {time.time() - t0:.0f} 秒")


if __name__ == "__main__":
    main()
