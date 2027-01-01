#!/usr/bin/env python3
"""IPTV 公开直播源聚合：抓取公开免费 m3u/txt -> 去重 -> 分组 -> 输出 live.m3u/live.txt/index.html
仅聚合公开可获取的免费/公共源，不破解、不抓取付费加密频道。版权归原播出方，仅供个人学习。
零依赖，python3 aggregate.py 即可重复运行刷新。"""
import json, re, ssl, sys, urllib.request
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

def classify(name, hint):
    n, h = name, (hint or "")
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
    if re.search(r"音乐|MTV|演唱|戏曲|梨园|曲艺|综艺|娱乐|生活|美食|旅游|时尚|健康|养生", n, re.I):
        return "综艺生活"
    if re.search(r"省|市|县|区|地方|都市|民生|公共|综合|科教|教育|农业|农村|法治|军事|国防|纪实|纪录|探索|地理|历史|文化|人文", n):
        return "地方/专题"
    if re.search(r"[A-Za-z]{3,}", n) and not re.search(r"[\u4e00-\u9fff]", n):
        return "国际"
    return "其他"

GROUP_ORDER = ["央视","卫视","港澳台","地方/专题","体育","影视","少儿动漫","新闻财经","综艺生活","国际","其他"]

def render_html(d):
    stats = "".join(f"<span class='tag'>{g} {n}</span>" for g, n in d["groups"].items())
    srcs = "".join(f"<li>{s['name']}（解析 {s['parsed']} 条，{s['note']}）</li>" for s in d["sources"])
    tpl = (ROOT / "index_template.html").read_text(encoding="utf-8")
    return (tpl.replace("{{TOTAL}}", str(d["total_channels"]))
               .replace("{{LINES}}", str(d["total_lines"]))
               .replace("{{UPDATED}}", d["updated"])
               .replace("{{STATS}}", stats)
               .replace("{{SOURCES}}", srcs))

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
            seen_url.add(u)
            key = norm(name) or name
            if key not in channels:
                channels[key] = {"name": name.strip(), "group": classify(name, hint), "urls": []}
            if len(channels[key]["urls"]) < 4:
                channels[key]["urls"].append(u)
                added += 1
        report.append((label, url, len(items), f"新增线路 {added}"))
        print(f"[ok] {label}: 解析 {len(items)} 条，新增线路 {added}")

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
    data = {"updated": now, "total_channels": total, "total_lines": lines,
            "groups": {g: len(v) for g, v in groups.items()},
            "sources": [{"name": a, "url": b, "parsed": c, "note": d} for a, b, c, d in report],
            "channels": [{"name": c["name"], "group": g, "urls": c["urls"]}
                         for g, chs in groups.items() for c in chs]}
    (SITE / "data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (SITE / "index.html").write_text(render_html(data), encoding="utf-8")
    print(f"\n完成：{total} 个频道 / {lines} 条线路 / {len(groups)} 个分组，更新于 {now}")
    for g, v in groups.items():
        print(f"  {g}: {len(v)}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
