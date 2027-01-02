#!/usr/bin/env python3
"""IPTV 公开直播源聚合：抓取公开免费 m3u/txt -> 去重 -> 分组 -> 输出 live.m3u/live.txt/index.html
仅聚合公开可获取的免费/公共源，不破解、不抓取付费加密频道。版权归原播出方，仅供个人学习。
零依赖，python3 aggregate.py 即可重复运行刷新。"""
import json, os, re, ssl, statistics, sys, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "site"
UA = {"User-Agent": "Mozilla/5.0 (iptv-aggregator; personal use)"}

SOURCES = [
    ("iptv-org 中国", "https://iptv-org.github.io/iptv/countries/cn.m3u"),
    ("iptv-org 香港", "https://iptv-org.github.io/iptv/countries/hk.m3u"),
    ("iptv-org 台湾", "https://iptv-org.github.io/iptv/countries/tw.m3u"),
    ("iptv-org 澳门", "https://iptv-org.github.io/iptv/countries/mo.m3u"),
    ("iptv-org 中文", "https://iptv-org.github.io/iptv/languages/zho.m3u"),
    ("fanmingming IPv6", "https://live.fanmingming.cn/tv/m3u/ipv6.m3u"),
    ("Guovin IPv4", "https://raw.githubusercontent.com/Guovin/iptv-api/gd/output/ipv4/result.m3u"),
    ("myIPTV IPv4", "https://raw.githubusercontent.com/suxuang/myIPTV/refs/heads/main/ipv4.m3u"),
    ("myIPTV IPv6", "https://raw.githubusercontent.com/suxuang/myIPTV/refs/heads/main/ipv6.m3u"),
    ("zbds IPv4", "https://live.zbds.top/tv/iptv4.txt"),
    ("junhong044 tvbox", "https://cdn.jsdelivr.net/gh/junhong044/tvbox-ysc-config@main/output/live.txt"),
    # 2027-01-02 整合新增可用公开源（实测 200；fanmingming IPv4 已 404 不加）
    ("Guovin IPv6", "https://raw.githubusercontent.com/Guovin/iptv-api/gd/output/ipv6/result.m3u"),
    ("hujingguang ChinaIPTV", "https://raw.githubusercontent.com/hujingguang/ChinaIPTV/main/cnTV_AutoUpdate.m3u8"),
    ("BurningC4 Chinese-IPTV", "https://raw.githubusercontent.com/BurningC4/Chinese-IPTV/master/TV-IPV4.m3u"),
]

def fetch(url, timeout=25):
    import http.client, time
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=UA)
            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                return r.read().decode("utf-8", "ignore")
        except http.client.IncompleteRead as e:
            return e.partial.decode("utf-8", "ignore")
        except Exception as e:
            last = e
            time.sleep(2)
    raise last

def parse(text):
    out, name, group = [], None, ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            m = re.search(r'group-title="([^"]*)"', line)
            group = m.group(1) if m else ""
            name = line.rsplit(",", 1)[-1].strip()
        elif line.startswith("#"):
            continue
        elif "://" in line and "," in line and not line.startswith("http"):
            n, u = line.split(",", 1)
            n, u = n.strip(), u.strip()
            if u == "#genre#":
                group = n
            elif u.startswith("http"):
                out.append((n, u, group))
        elif line.startswith("http"):
            if name:
                out.append((name, line, group))
            name = None
    return out

def norm(name):
    n = re.sub(r"[\s\-_·•\[\]【】()（）]", "", name).upper()
    n = re.sub(r"(高清|超清|蓝光|HD|FHD|UHD|4K|1080P|720P|标清|频道)$", "", n)
    return n

CCTV = re.compile(r"CCTV|央视|CGTN", re.I)
SAT = ["湖南卫视","浙江卫视","江苏卫视","东方卫视","北京卫视","广东卫视","深圳卫视","山东卫视",
       "安徽卫视","河南卫视","河北卫视","湖北卫视","四川卫视","重庆卫视","天津卫视","辽宁卫视",
       "黑龙江卫视","吉林卫视","山西卫视","陕西卫视","甘肃卫视","青海卫视","宁夏卫视","新疆卫视",
       "西藏卫视","内蒙古卫视","广西卫视","云南卫视","贵州卫视","海南卫视","东南卫视",
       "江西卫视","兵团卫视","延边卫视","三沙卫视","厦门卫视","康巴卫视","安多卫视"]

OPERA = re.compile(
    r"戏曲|梨园|豫剧|越剧|京剧|黄梅戏|秦腔|曲艺|评剧|晋剧|川剧|昆曲|粤剧|潮剧|"
    r"梆子|二人转|蒲剧|吕剧|花鼓戏|湘剧|汉剧|祁剧|赣剧|婺剧|绍剧|淮剧|扬剧|"
    r"锡剧|沪剧|闽剧|歌仔戏|高甲戏|采茶戏|二人台|七彩戏剧|CCTV-?11(?!\d)", re.I)

def classify(name, hint):
    n, h = name, (hint or "")
    if OPERA.search(n):
        return "戏曲"
    if CCTV.search(n):
        return "央视"
    if any(s in n for s in SAT) or "卫视" in n:
        return "卫视"
    if re.search(r"凤凰|TVB|翡翠|明珠|无线|港|澳|台视|中视|华视|民视|东森|三立|年代|纬来|八大|公视|客家|原民", n):
        return "港澳台"
    if re.search(r"体育|足球|篮球|NBA|赛事|搏击|电竞|游戏", n, re.I):
        return "体育"
    if re.search(r"电影|影院|影视|剧场|电视剧|CHC|HBO|星空|动作|喜剧", n, re.I):
        return "影视"
    if re.search(r"少儿|卡通|动画|儿童|动漫|宝宝|金鹰卡通|哈哈|优漫|嘉佳", n):
        return "少儿动漫"
    if re.search(r"新闻|资讯|NEWS|CNN|BBC|半岛|今日|财经", n, re.I):
        return "新闻财经"
    if re.search(r"音乐|MTV|演唱|综艺|娱乐|生活|美食|旅游|时尚|健康|养生", n, re.I):
        return "综艺生活"
    if re.search(r"省|市|县|区|地方|都市|民生|公共|综合|科教|教育|农业|农村|法治|军事|国防|纪实|纪录|探索|地理|历史|文化|人文", n):
        return "地方/专题"
    if re.search(r"[A-Za-z]{3,}", n) and not re.search(r"[\u4e00-\u9fff]", n):
        return "国际"
    return "其他"

GROUP_ORDER = ["央视","卫视","戏曲","港澳台","地方/专题","体育","影视","少儿动漫","新闻财经","综艺生活","国际","其他"]


CHECK = os.environ.get("CHECK", "1") != "0"
CHECK_TIMEOUT = float(os.environ.get("CHECK_TIMEOUT", "5"))
CHECK_WORKERS = int(os.environ.get("CHECK_WORKERS", "50"))
# 首字节超过此毫秒数视为加载慢并剔除（IPv6 未验证线路除外）
CHECK_SLOW_MS = float(os.environ.get("CHECK_SLOW_MS", "4000"))

def is_ipv6_url(url):
    try:
        host = urllib.parse.urlparse(url).hostname or ""
    except Exception:
        return False
    return ":" in host

def _probe_once(url):
    """轻量探测一条线路，返回 (保留?, 耗时ms或None, 说明)。
    GET 只读少量字节即断开；200/206 且首字节不慢才保留。
    IPv6 字面地址探测失败不剔除（测速节点可能无 IPv6），标记未验证排最后。"""
    start = time.monotonic()
    try:
        headers = dict(UA)
        headers["Range"] = "bytes=0-8191"
        safe = urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%~")
        req = urllib.request.Request(safe, headers=headers)
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, timeout=CHECK_TIMEOUT, context=ctx) as r:
            status = r.status
            data = b""
            try:
                data = (r.read1(8192) if hasattr(r, 'read1') else r.read(8192)) or b""
            except Exception:
                pass  # 已拿到响应头，读流中断不算失效
            # 内容校验：200 但返回网页/假 mp4/m3u8 无播放列表标记 = 不能播，剔除
            low = data[:2048].lower()
            path = urllib.parse.urlparse(url).path.lower()
            if b"<html" in low or b"<!doctype" in low:
                return (False, (time.monotonic()-start)*1000, "invalid html")
            if path.endswith(".mp4"):
                return (False, (time.monotonic()-start)*1000, "invalid mp4")
            if ".m3u8" in path and data and b"#EXT" not in data:
                return (False, (time.monotonic()-start)*1000, "invalid playlist")
            ms = (time.monotonic() - start) * 1000
            if status in (200, 206):
                if ms > CHECK_SLOW_MS:
                    return (False, ms, f"slow {ms:.0f}ms")
                return (True, ms, f"{status}")
            return (False, ms, f"http {status}")
    except urllib.error.HTTPError as e:
        ms = (time.monotonic() - start) * 1000
        if is_ipv6_url(url):
            return (True, None, f"ipv6-unverified http {e.code}")
        return (False, ms, f"http {e.code}")
    except Exception as e:
        ms = (time.monotonic() - start) * 1000
        if is_ipv6_url(url):
            return (True, None, f"ipv6-unverified {type(e).__name__}")
        return (False, ms, type(e).__name__)


def probe(url):
    keep, ms, note = _probe_once(url)
    # 超时/连接类失败重试一次，避免瞬时抖动误杀（HTTP 状态码不重试）
    if not keep and not note.startswith(("http","slow","invalid")):
        keep2, ms2, note2 = _probe_once(url)
        if keep2:
            return keep2, ms2, note2
    return keep, ms, note

def check_channels(channels):
    """并发测速：剔除失效/慢线路，同频道按耗时升序（未验证 IPv6 最后），每频道最多 4 条。"""
    urls = [u for ch in channels.values() for u in ch["urls"]]
    print(f"[测速] 共 {len(urls)} 条线路，并发 {CHECK_WORKERS}，超时 {CHECK_TIMEOUT}s，慢阈值 {CHECK_SLOW_MS:.0f}ms ...")
    t0 = time.monotonic()
    results = {}
    with ThreadPoolExecutor(max_workers=CHECK_WORKERS) as ex:
        for url, res in zip(urls, ex.map(probe, urls)):
            results[url] = res
    kept_ms, unverified, removed = [], 0, 0
    fail_stats = {}
    for ch in channels.values():
        scored = []
        for u in ch["urls"]:
            keep, ms, note = results[u]
            if keep and ch.get("group") == "国际" and ms is None:
                keep = False  # 国际频道只要能看的：IPv6 未验证线路不保留
                note = "intl-unverified"
            if keep:
                scored.append((ms if ms is not None else float("inf"), u))
                if ms is None:
                    unverified += 1
                else:
                    kept_ms.append(ms)
            else:
                removed += 1
                fail_stats[note.split()[0]] = fail_stats.get(note.split()[0], 0) + 1
        scored.sort(key=lambda x: x[0])
        if ch.get("group") == "卫视":
            verified = [x for x in scored if x[0] != float("inf")]
            if verified:
                scored = verified  # 有实测可播线时剔除 IPv6 未验证线
            fast = [x for x in scored if x[0] <= 2500]
            if len(fast) >= 2:
                scored = fast  # 有足够快线时剔除首字节>2.5s 慢线
        ch["urls"] = [u for _, u in scored[:4]]
        ch["latency_ms"] = [None if ms == float("inf") else round(ms) for ms, _ in scored[:4]]
    elapsed = time.monotonic() - t0
    info = {
        "enabled": True,
        "checked_lines": len(urls),
        "removed_lines": removed,
        "unverified_ipv6_lines": unverified,
        "median_ms": round(statistics.median(kept_ms)) if kept_ms else None,
        "p90_ms": round(sorted(kept_ms)[int(len(kept_ms) * 0.9)]) if kept_ms else None,
        "elapsed_sec": round(elapsed, 1),
        "timeout_sec": CHECK_TIMEOUT,
        "slow_threshold_ms": CHECK_SLOW_MS,
        "fail_reasons": fail_stats,
        "note": "服务器节点测速过滤：失效与首字节过慢线路已剔除，同频道快线在前；IPv6 线路测速节点无法验证时保留排后。测速结果与本地宽带可能有差异。",
    }
    print(f"[测速] 完成：剔除 {removed} 条，IPv6 未验证保留 {unverified} 条，"
          f"保留线路中位响应 {info['median_ms']}ms，耗时 {elapsed:.1f}s")
    return info

def render_html(d):
    stats = "".join(f"<span class='tag'>{g} {n}</span>" for g, n in d["groups"].items())
    srcs = "".join(f"<li>{s['name']}（解析 {s['parsed']} 条，{s['note']}）</li>" for s in d["sources"])
    tpl = (ROOT / "index_template.html").read_text(encoding="utf-8")
    return (tpl.replace("{{TOTAL}}", str(d["total_channels"]))
               .replace("{{LINES}}", str(d["total_lines"]))
               .replace("{{UPDATED}}", d["updated"])
               .replace("{{STATS}}", stats)
               .replace("{{SOURCES}}", srcs)
               .replace("{{CHECK}}", (d.get("check") or {}).get("note", "本次未测速过滤。")))

def main():
    channels = OrderedDict()
    seen_url = set()
    report = []
    for label, url in SOURCES:
        try:
            items = parse(fetch(url))
        except Exception as e:
            report.append((label, url, 0, f"失败: {e}"))
            print(f"[跳过] {label}: {e}")
            continue
        added = 0
        for name, u, hint in items:
            if not name or u in seen_url or len(name) > 40:
                continue
            if re.search(r"付费|VIP|破解|盗版|成人|18\+", name + hint, re.I):
                continue
            if name.startswith("http") or "://" in name:
                continue
            # 戏曲频道名归一：CCTV11 各种写法合并为一条，梨园频道并入梨园
            if re.search(r"CCTV-?11(?!\d)", name, re.I):
                name = "CCTV-11 戏曲"
            elif name.strip() == "梨园频道":
                name = "梨园"
            group = classify(name, hint)
            # 国际分组恢复：只保留测速实测通过的频道（见 check_channels 严格过滤）
            seen_url.add(u)
            key = norm(name) or name
            if key not in channels:
                channels[key] = {"name": name.strip(), "group": group, "urls": []}
            cap = 14 if group == "卫视" else (6 if CHECK else 4)
            if len(channels[key]["urls"]) < cap:
                channels[key]["urls"].append(u)
                added += 1
        report.append((label, url, len(items), f"新增线路 {added}"))
        print(f"[ok] {label}: 解析 {len(items)} 条，新增线路 {added}")

    pre_channels = len(channels)
    pre_lines = sum(len(c["urls"]) for c in channels.values())
    check_info = check_channels(channels) if CHECK else {"enabled": False, "note": "本次未测速过滤（CHECK=0）。"}
    if CHECK:
        channels = OrderedDict((k, v) for k, v in channels.items() if v["urls"])
    else:
        # 未测速时国际频道无法确认能看，整组剔除
        channels = OrderedDict((k, v) for k, v in channels.items() if v["group"] != "国际")
    check_info["before_channels"] = pre_channels
    check_info["before_lines"] = pre_lines

    groups = OrderedDict((g, []) for g in GROUP_ORDER)
    for ch in channels.values():
        groups.setdefault(ch["group"], []).append(ch)
    groups = OrderedDict((g, sorted(v, key=lambda c: c["name"])) for g, v in groups.items() if v)
    total = sum(len(v) for v in groups.values())
    lines = sum(len(c["urls"]) for v in groups.values() for c in v)
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")

    SITE.mkdir(exist_ok=True)
    with open(SITE / "live.m3u", "w", encoding="utf-8") as f:
        f.write('#EXTM3U x-tvg-url="https://iptv-org.github.io/epg/guides/cn.xml"\n')
        for g, chs in groups.items():
            for c in chs:
                for i, u in enumerate(c["urls"]):
                    suffix = "" if i == 0 else f" 线路{i+1}"
                    f.write(f'#EXTINF:-1 group-title="{g}",{c["name"]}{suffix}\n{u}\n')
    with open(SITE / "live.txt", "w", encoding="utf-8") as f:
        for g, chs in groups.items():
            f.write(f"{g},#genre#\n")
            for c in chs:
                for u in c["urls"]:
                    f.write(f'{c["name"]},{u}\n')
    data = {"updated": now, "total_channels": total, "total_lines": lines, "check": check_info,
            "groups": {g: len(v) for g, v in groups.items()},
            "sources": [{"name": a, "url": b, "parsed": c, "note": d} for a, b, c, d in report],
            "channels": [{"name": c["name"], "group": g, "urls": c["urls"],
                          "latency_ms": c.get("latency_ms", [])}
                         for g, chs in groups.items() for c in chs]}
    (SITE / "data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (SITE / "index.html").write_text(render_html(data), encoding="utf-8")
    write_vod_files()
    print(f"\n完成：{total} 个频道 / {lines} 条线路 / {len(groups)} 个分组，更新于 {now}")
    for g, v in groups.items():
        print(f"  {g}: {len(v)}")
    return 0

def write_vod_files():
    """影视源接口静态文件：TVBox/影视仓配置 config.json + 自有影片 custom.json。
    点播接口本身在 functions/api/vod.js（Cloudflare Pages Functions，workflow 不动）。
    本函数每次聚合都重写 site/config.json 与 site/custom.json，每日更新不丢。"""
    base_url = "https://iptv-aggregator.pages.dev"
    config = {
        "spider": "",
        "wallpaper": "",
        "lives": [{
            "name": "直播", "type": 0, "url": f"{base_url}/live.txt",
            "playerType": 1, "ua": "Mozilla/5.0", "epg": "", "logo": "",
        }],
        "sites": [{
            "key": "archive_vod", "name": "公有领域影院", "type": 1,
            "api": f"{base_url}/api/vod", "playUrl": "",
            "searchable": 1, "quickSearch": 1, "filterable": 1, "changeable": 1,
        }],
        "parses": [], "flags": [], "ads": [],
    }
    (SITE / "config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    custom_src = ROOT / "custom.json"
    custom_text = custom_src.read_text(encoding="utf-8") if custom_src.exists() else "[]"
    try:
        json.loads(custom_text)
    except Exception:
        print("[警告] custom.json 不是合法 JSON，site/custom.json 写空数组")
        custom_text = "[]"
    (SITE / "custom.json").write_text(custom_text, encoding="utf-8")
    print("影视源接口文件已写：site/config.json、site/custom.json")

if __name__ == "__main__":
    sys.exit(main())
