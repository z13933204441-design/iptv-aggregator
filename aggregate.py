#!/usr/bin/env python3
"""IPTV 公开直播源聚合：抓取公开免费 m3u/txt -> 去重 -> 分组 -> 输出 live.m3u/live.txt/index.html
仅聚合公开可获取的免费/公共源，不破解、不抓取付费加密频道。版权归原播出方，仅供个人学习。
零依赖，python3 aggregate.py 即可重复运行刷新。"""
import base64, json, os, re, shutil, ssl, statistics, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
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
    # 2027-01-02 收录 YueChan GNTV（实测 160 线可播率 93%、中位约 0.7s）
    ("YueChan GNTV", "https://raw.githubusercontent.com/YueChan/Live/refs/heads/main/GNTV.m3u"),
    # 2027-01-02 用户 13 条清单逐条检测后收录（抽样可播、公开仓库、无成人/付费破解标记）
    ("jincg99 tvbox", "https://raw.githubusercontent.com/jincg99/tvbox/main/live.txt"),
    ("iptv-org 新闻", "https://iptv-org.github.io/iptv/categories/news.m3u"),
    ("iptv-org cn streams", "https://raw.githubusercontent.com/iptv-org/iptv/master/streams/cn.m3u"),
    # fanmingming 官网源本节点拉取曾截断（仅解析 15 条），加 GitHub 镜像补全（同源去重）
    ("fanmingming IPv6 GitHub", "https://raw.githubusercontent.com/fanmingming/live/main/tv/m3u/ipv6.m3u"),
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
    # 分辨率/画质后缀归一（如 四川卫视(576p)/四川卫视4K 与 四川卫视 同频道合并候选）
    n = re.sub(r"(高清|超清|蓝光|HD|FHD|UHD|4K|8K|\d{3,4}P|标清|频道)+$", "", n)
    return n

CCTV = re.compile(r"CCTV|央视|CGTN", re.I)

# 央视只收录 1~17 套中文节目（2027-01-03 用户要求）：央视组只保留
# CCTV-1..17 中文（含 CCTV-5+），共 18 个规范频道；CGTN 全部外语频道、
# CCTV-4 America/Asia/Europe 等海外版、CCTV4K/8K、CCTV+、风云/剧场等
# 央视付费数字频道一律剔除。同一套的写法变体（CCTV-1/CCTV-1 HD (1080p)/
# CCTV-1综合/CCTV1综合等）合并为一个规范名共享候选池，不再拆成多条目；
# CCTV-11 戏曲归央视组按套号排序（戏曲组保留其他戏曲频道）。
CCTV_CANONICAL = {
    "1": "CCTV-1 综合", "2": "CCTV-2 财经", "3": "CCTV-3 综艺",
    "4": "CCTV-4 中文国际", "5": "CCTV-5 体育", "5+": "CCTV-5+ 体育赛事",
    "6": "CCTV-6 电影", "7": "CCTV-7 国防军事", "8": "CCTV-8 电视剧",
    "9": "CCTV-9 纪录", "10": "CCTV-10 科教", "11": "CCTV-11 戏曲",
    "12": "CCTV-12 社会与法", "13": "CCTV-13 新闻", "14": "CCTV-14 少儿",
    "15": "CCTV-15 音乐", "16": "CCTV-16 奥林匹克", "17": "CCTV-17 农业农村",
}
CCTV_ORDER = {name: i for i, name in enumerate(CCTV_CANONICAL.values())}
# 每套允许的中文后缀（规范名后缀及常见简称）；带英文后缀（America 等
# 海外版/外语版）或陌生后缀的一律不收
CCTV_SUFFIXES = {
    "1": {"", "综合"}, "2": {"", "财经"}, "3": {"", "综艺"},
    "4": {"", "中文国际", "中文", "国际"}, "5": {"", "体育"},
    "5+": {"", "体育赛事", "体育", "赛事"}, "6": {"", "电影"},
    "7": {"", "国防军事", "军事"}, "8": {"", "电视剧"},
    "9": {"", "纪录", "纪录片"}, "10": {"", "科教"}, "11": {"", "戏曲"},
    "12": {"", "社会与法"}, "13": {"", "新闻"}, "14": {"", "少儿"},
    "15": {"", "音乐"}, "16": {"", "奥林匹克", "奥运"},
    "17": {"", "农业农村", "农业"},
}
# 央视付费数字频道（无 CCTV 数字套号的写法），不属于 1~17 套，剔除
CCTV_PAID_NAMES = {"风云足球", "风云音乐", "风云剧场", "第一剧场", "怀旧剧场",
                   "女性时尚", "世界地理", "卫生健康", "央视台球", "台球",
                   "央视文化精品", "文化精品", "央视高网", "高尔夫网球"}

def cctv_canonical(name):
    """央视家族判定：返回规范名（1~17 套中文）、False（央视家族但不收，
    须剔除）或 None（非央视家族，不处理）。"""
    n = (name or "").strip()
    base = re.sub(r"(高清|超清|蓝光|HD|频道)+$", "", n, flags=re.I).strip()
    if base in CCTV_PAID_NAMES:
        return False
    m = re.match(r"^(?:中央电视台|央视)\s*(1[0-7]|[1-9])\s*套", n)
    if m:
        return CCTV_CANONICAL[m.group(1)]
    if re.match(r"^(?:CGTN|央视|中央电视台)", n, re.I):
        return False  # CGTN 外语、央视付费/无套号条目
    m = re.match(r"^CCTV[- ]?(1[0-7]|[1-9])(\+)?(.*)$", n, re.I)
    if m:
        key = m.group(1) + ("+" if m.group(2) else "")
        if key not in CCTV_CANONICAL:
            return False  # 如 CCTV-1+、CCTV-6+ 等不存在的套号
        rest = m.group(3).strip(" -_·•")
        rest = re.sub(r"\((?:\d{3,4}[pi]|HD|FHD|UHD)\)", "", rest, flags=re.I)
        rest = re.sub(r"(高清|超清|蓝光|标清|频道|HD|FHD|UHD|\d{3,4}[pi])+$",
                      "", rest.strip(), flags=re.I).strip(" -_·•")
        if rest == "套":
            rest = ""
        # 英文后缀（America/Asia/Europe/Documentary 等）或陌生后缀不收；
        # CCTV4K/CCTV8K 的 rest 为 K/K超高清，同样在此剔除
        return CCTV_CANONICAL[key] if rest in CCTV_SUFFIXES[key] else False
    if re.match(r"^CCTV", n, re.I):
        return False  # CCTV+、CCTV-风云剧场等非 1~17 套条目
    return None

def cctv_url_mismatch(canonical_name, url):
    """URL 路径明示套号与频道套号不一致 = 上游互标串台线（如 CCTV-1
    条目下挂 cctv8hd/cctv3hd、CCTV-5 下挂 cctv5p 的 5+ 线、CCTV-4 下挂
    cctv4k 的 4K 线），剔除；URL 无套号标记（PLTV 数字 ID 等）信任频道名。"""
    key = next((k for k, v in CCTV_CANONICAL.items() if v == canonical_name), None)
    m = re.search(r"cctv[-_]?(1[0-7]|[1-9])(\+|p|k)?(?!\d)", url, re.I)
    if not m:
        return False
    tag = m.group(1) + ("+" if (m.group(2) or "").lower() in ("+", "p") else "")
    if (m.group(2) or "").lower() == "k":
        return True  # cctv4k/cctv8k 是 4K/8K 超高清频道，非 1~17 套
    return tag != key
SAT = ["湖南卫视","浙江卫视","江苏卫视","东方卫视","北京卫视","广东卫视","深圳卫视","山东卫视",
       "安徽卫视","河南卫视","河北卫视","湖北卫视","四川卫视","重庆卫视","天津卫视","辽宁卫视",
       "黑龙江卫视","吉林卫视","山西卫视","陕西卫视","甘肃卫视","青海卫视","宁夏卫视","新疆卫视",
       "西藏卫视","内蒙古卫视","广西卫视","云南卫视","贵州卫视","海南卫视","东南卫视",
       "江西卫视","兵团卫视","延边卫视","厦门卫视","康巴卫视","安多卫视"]

OPERA = re.compile(
    r"戏曲|梨园|豫剧|越剧|京剧|黄梅戏|秦腔|曲艺|评剧|晋剧|川剧|昆曲|粤剧|潮剧|"
    r"梆子|二人转|蒲剧|吕剧|花鼓戏|湘剧|汉剧|祁剧|赣剧|婺剧|绍剧|淮剧|扬剧|"
    r"锡剧|沪剧|闽剧|歌仔戏|高甲戏|采茶戏|二人台|七彩戏剧|CCTV-?11(?!\d)", re.I)

# 频道别名归一（2027-01-02 凤凰修复）：同一频道多写法曾被拆成多个条目，
# 每条只剩 1-2 线且多为同一后端/FLV，单线挂即不能播；合并后候选池共享、
# 测速保留多条异构线路供播放器自动切换。凤凰卫视台=凤凰中文（EPG 同此映射）。
CHANNEL_ALIASES = {
    "凤凰卫视台": "凤凰中文", "凤凰卫视": "凤凰中文", "凤凰中文台": "凤凰中文",
    "凤凰中文高清": "凤凰中文", "Phoenix Chinese Channel": "凤凰中文",
    "凤凰资讯台": "凤凰资讯", "凤凰资讯高清": "凤凰资讯",
    "Phoenix InfoNews Channel": "凤凰资讯",
    "凤凰香港台": "凤凰香港", "凤凰香港高清": "凤凰香港",
    # 海南卫视原名旅游卫视（2027-01-02 核实台标为海南卫视），上游两种
    # 写法并存、lyws 缩写线即海南卫视，合并候选避免拆条目。注意 hnws
    # 缩写是湖南/河南卫视，与海南无关，勿混。
    "旅游卫视": "海南卫视",
    # 莲花卫视（澳门莲花）上游写法并存：澳门莲花/Lotus TV 合并候选
    "澳门莲花": "莲花卫视", "澳门莲花卫视": "莲花卫视", "Lotus TV": "莲花卫视",
    # 农林卫视全称陕西农林卫视，上游两种写法并存，合并候选避免拆条目
    "陕西农林卫视": "农林卫视",
    # 金鹰卡通（2027-01-02 用户要求添加）：iptv-org 英文名 Golden Eagle
    # Cartoon 此前被 classify 判「国际」整组剔除，中文名候选又多为死线，
    # 导致频道缺失；别名归一后归少儿动漫组（classify 含金鹰卡通）。
    "Golden Eagle Cartoon": "金鹰卡通",
    # 北京卡酷少儿上游写法并存（卡酷少儿/卡酷动画/BRTV卡酷少儿/英文名），
    # 合并候选避免拆条目（2027-01-02 不能播放修复）
    "卡酷少儿": "北京卡酷少儿", "卡酷动画": "北京卡酷少儿",
    "BRTV卡酷少儿": "北京卡酷少儿",
    "BRTV Kaku Childrens Channel": "北京卡酷少儿",
    # 哈哈炫动上游写法并存（炫动卡通），合并候选（2027-01-02 修复）
    "炫动卡通": "哈哈炫动",
    # NewTV 古装剧场上游写法并存（古装剧场/NewTV古装剧场），合并候选
    # 避免拆条目（2027-01-02 不能播放修复）
    "古装剧场": "NewTV 古装剧场", "NewTV古装剧场": "NewTV 古装剧场",
    # 功夫电影上游写法并存（电影功夫片同为虎牙 11352941 房间），
    # 合并候选避免拆条目（2027-01-02 不能播放修复）
    "电影功夫片": "功夫电影",
    # 华语影院上游写法并存（华语影视同为斗鱼 3928 房间解析线），
    # 合并候选避免拆条目（2027-01-02 二次修复）
    "华语影视": "华语影院",
    # 北京影视上游写法并存（BRTV影视，myIPTV 收录官方 btime 签名线），
    # 合并候选避免拆条目（2027-01-02 不能播放修复）
    "BRTV影视": "北京影视",
    # AMC电影台上游写法并存（繁体 AMC電影台/AMC电影），合并候选
    # 避免拆条目（2027-01-02 不能播放修复）
    "AMC電影台": "AMC电影台", "AMC电影": "AMC电影台",
    "amc電影台": "AMC电影台",
    # CHC家庭影院上游写法并存（英文 CHC Home Theater/家庭影院/HD），
    # 此前英文条目单独成频道、中文条目只有海外 IP 线，合并候选
    # 避免拆条目（2027-01-02 不能播放修复）
    "CHC Home Theater": "CHC家庭影院", "家庭影院": "CHC家庭影院",
    "CHC家庭影院HD": "CHC家庭影院",
}
# 候选池扩容频道：上游候选多但失效/假线比例高，默认 cap 6 会把可用线挤在池外
WIDE_CAP_NAMES = {"凤凰中文", "凤凰资讯", "凤凰香港", "凤凰电影", "金鹰卡通"}

def classify(name, hint):
    n, h = name, (hint or "")
    if CCTV.search(n):
        return "央视"  # 须在戏曲判定前：CCTV-11 戏曲归央视组（1~17 套齐全）
    if OPERA.search(n):
        return "戏曲"
    if "凤凰" in n:
        return "港澳台"  # 须在卫视判定前，否则凤凰卫视台被误分卫视组
    if any(s in n for s in SAT) or "卫视" in n:
        return "卫视"
    if re.search(r"TVB|翡翠|明珠|无线|港|澳|台视|中视|华视|民视|东森|三立|年代|纬来|八大|公视|客家|原民", n):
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

# 2027-01-02 用户要求删除国际、新闻频道：整组剔除「国际」「新闻财经」，每日更新保持
DROP_GROUPS = {"国际", "新闻财经"}
# 2027-01-02/03 用户要求删除三沙卫视、华藏卫视、海峡卫视：整频道剔除
# （采集阶段跳过、置顶/备选不再注入、写文件前兜底移除），每日 04:00
# 自动更新保持，不会排回。
DROP_CHANNELS = {"三沙卫视", "华藏卫视", "海峡卫视"}
GROUP_ORDER = ["央视","卫视","戏曲","港澳台","地方/专题","体育","影视","少儿动漫","综艺生活","其他"]

# 频道专属优选线（置顶、豁免测速剔除）：测速节点在海外，国内官方域名线常被
# 地区限制 403 误剔，但用户国内宽带可播；置顶后播放器先试官方线，失败自动切备选。
PINNED_LINES = {
    # CCTV-1 综合（2027-01-03 不能播放修复）：每日更新后仅剩 74/38 海外 IP
    # 线 + IPv6 线，用户本地不能播。cmsrict 国内 CDN G_CCTV-1-HQ 为真实流
    # （h264 1920×1080+AAC、抓帧台标 CCTV1 综合、分片吞吐 8~11Mbps、
    # 代理实测 200），http 置顶、https 第二；107 线 720p+AAC 第三，
    # 原 74 线第四备选。其余 cmsrict 猜测名均为空占位。央视 1~17 规则不变。
    "CCTV-1 综合": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-1-HQ/G_CCTV-1-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-1-HQ/G_CCTV-1-HQ.m3u8",
        "http://107.150.60.122/live/cctv1hd.m3u8",
        "http://74.91.26.218:82/live/cctv1hd.m3u8",
    ],
    # CCTV-2 财经 / CCTV-3 综艺（2027-01-03 不能播放修复）：原仅海外 IP 线
    # （204/198/107/192、69/107/63）+ IPv6 线，用户本地不能播，107/38
    # 分片实测 404 假活。cmsrict 国内 CDN G_CCTV-2-HQ / G_CCTV-3-HQ 为
    # 真实流（h264 1920×1080+AAC、抓帧台标 CCTV2 财经 / CCTV3 综艺、
    # 分片吞吐约 10.5/10.3Mbps），http 置顶、https 第二，原海外线备选。
    # 其余 cmsrict 猜测名均为空占位。央视 1~17 规则不变。
    "CCTV-2 财经": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-2-HQ/G_CCTV-2-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-2-HQ/G_CCTV-2-HQ.m3u8",
        "http://198.204.228.26/live/cctv2hd.m3u8",
        "http://192.151.150.154/live/cctv2hd.m3u8",
    ],
    "CCTV-3 综艺": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-3-HQ/G_CCTV-3-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-3-HQ/G_CCTV-3-HQ.m3u8",
        "http://69.30.245.50/live/cctv3.m3u8",
        "http://107.150.60.122/live/cctv3hd.m3u8",
    ],
    # CCTV-4 中文国际调序（2027-01-03 用户要求）：原 3 号线 cmsrict 国内
    # CDN 线 G_CCTV-4-HQ 排首线（播放列表实测 200、PDT 实时），原 1/2 号
    # 海外 IP 线 107/173 顺延备选。央视 1~17 规则不变。
    "CCTV-4 中文国际": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-4-HQ/G_CCTV-4-HQ.m3u8",
        "http://107.150.60.122/live/cctv4hd.m3u8",
        "http://173.208.212.130:8181/1080p/cctv4.m3u8",
    ],
    # CCTV-5 体育 / 6 电影 / 7 国防军事 / 8 电视剧 / 9 纪录
    # （2027-01-03 不能播放修复）：原仅海外 IP 线 + IPv6 线，用户本地不能
    # 播。cmsrict 国内 CDN G_CCTV-{5,6,7,8,9}-HQ 均为真实流（h264
    # 1920×1080+AAC、抓帧台标分别为 CCTV5 体育（非 5+）/CCTV6 电影/
    # CCTV7 国防军事/CCTV8 电视剧/CCTV9 纪录、无串台，https 播放列表
    # 实测 200），http 置顶、https 第二，原海外线备选。其余 cmsrict
    # 猜测名（含 5+ 的 PLUS/P 变体）均为空占位。央视 1~17 规则不变。
    "CCTV-5 体育": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-5-HQ/G_CCTV-5-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-5-HQ/G_CCTV-5-HQ.m3u8",
        "http://107.150.60.122/live/cctv5hd.m3u8",
    ],
    "CCTV-6 电影": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-6-HQ/G_CCTV-6-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-6-HQ/G_CCTV-6-HQ.m3u8",
        "http://74.91.26.218:82/live/cctv6hd.m3u8",
        "http://69.30.245.50/live/cctv6.m3u8",
    ],
    "CCTV-7 国防军事": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-7-HQ/G_CCTV-7-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-7-HQ/G_CCTV-7-HQ.m3u8",
        "http://107.150.60.122/live/cctv7hd.m3u8",
        "http://69.30.245.50/live/cctv7.m3u8",
    ],
    "CCTV-8 电视剧": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-8-HQ/G_CCTV-8-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-8-HQ/G_CCTV-8-HQ.m3u8",
        "http://69.30.245.50/live/cctv8.m3u8",
    ],
    "CCTV-9 纪录": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-9-HQ/G_CCTV-9-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-9-HQ/G_CCTV-9-HQ.m3u8",
        "http://107.150.60.122/live/cctv9hd.m3u8",
        "http://74.91.26.218:82/live/cctv9hd.m3u8",
    ],
    # CCTV-11 戏曲 / 12 社会与法 / 13 新闻（2027-01-03 不能播放修复）：
    # 原仅海外 IP 线 + IPv6 线，用户本地不能播。cmsrict 国内 CDN
    # G_CCTV-{11,12,13}-HQ 均为真实流（h264 1920x1080+AAC、抓帧台标
    # 分别为 CCTV11 戏曲/CCTV12 社会与法/CCTV13 新闻、无串台、分片
    # 吞吐约 9~12Mbps），http 置顶、https 第二，原海外线备选。其余
    # cmsrict 猜测名均为空占位。央视 1~17 规则不变。
    "CCTV-11 戏曲": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-11-HQ/G_CCTV-11-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-11-HQ/G_CCTV-11-HQ.m3u8",
        "http://198.204.228.26/live/cctv11hd.m3u8",
    ],
    "CCTV-12 社会与法": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-12-HQ/G_CCTV-12-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-12-HQ/G_CCTV-12-HQ.m3u8",
        "http://107.150.60.122/live/cctv12hd.m3u8",
    ],
    "CCTV-13 新闻": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-13-HQ/G_CCTV-13-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-13-HQ/G_CCTV-13-HQ.m3u8",
        "http://63.141.230.178:82/gslb/zbdq5.m3u8?id=cctv13hd",
    ],
    # CCTV-14 少儿 / 15 音乐 / 17 农业农村（2027-01-03 不能播放修复）：
    # 原仅海外 IP 线（204/198/38/63、74/38/63，17 的 cmsrict 线被排
    # 末位），用户本地不能播。cmsrict 国内 CDN G_CCTV-{14,15,17}-HQ
    # 均为真实流（h264 1920x1080+AAC、播放列表 10 分片 PDT 实时、
    # 抓帧台标分别为 CCTV14 少儿/CCTV15 音乐/CCTV17 农业农村、无串台），
    # http 置顶、https 第二，原海外线备选。其余 cmsrict 猜测名
    # （G_CCTV-{14,15,17}、G_CCTV{14,15,17}-HQ）均为空占位。
    # 央视 1~17 规则不变。
    "CCTV-14 少儿": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-14-HQ/G_CCTV-14-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-14-HQ/G_CCTV-14-HQ.m3u8",
        "http://204.12.221.218:8181/3m1080p/cctv14.m3u8",
        "http://198.204.228.26/live/cctv14hd.m3u8",
    ],
    "CCTV-15 音乐": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-15-HQ/G_CCTV-15-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-15-HQ/G_CCTV-15-HQ.m3u8",
        "http://204.12.221.218:8181/3m1080p/cctv15.m3u8",
        "http://198.204.228.26/live/cctv15hd.m3u8",
    ],
    "CCTV-17 农业农村": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-17-HQ/G_CCTV-17-HQ.m3u8",
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_CCTV-17-HQ/G_CCTV-17-HQ.m3u8",
        "http://74.91.26.218:82/live/cctv17hd.m3u8",
        "http://38.75.136.137:98/gslb/dsdqbv/cctv17hd.m3u8?auth=test20251009",
    ],
    # 人间卫视（2027-01-02 卡顿优化）：全部上游只有台湾源站 bltvhd/bltv1 一个
    # 720p 约 2.5Mbps 流，IP 与 streamlock 域名同源。原排序 IP 线首字节略快
    # 排第一，但三轮分片吞吐中位仅 0.83Mbps（域名线 1.41~1.5Mbps）且代理版
    # IP 线被 Cloudflare 拦；域名主列表+子列表置顶，IP 线作备选。
    "人间卫视": [
        "https://5ddce30eb4b55.streamlock.net/bltvhd/bltv1/playlist.m3u8",
        "https://5ddce30eb4b55.streamlock.net/bltvhd/bltv1/chunklist_w511254805.m3u8",
    ],
    # 山西卫视（2027-01-02 串台修复）：此前置顶的 cmsrict G_SHANXI-HQ 经
    # 抓帧看台标实为陕西卫视（拼音 SHANXI 对应陕西，cmsrict 无山西线，
    # G_SHAANXI 等变体均为空占位），用户反馈山西播陕西节目。sxws 流抓帧
    # 台标为山西卫视，107/192/173 三入口分片序号一致为同一山西流，置顶；
    # G_SHANXI/snws 对山西按频道拉黑（见 CHANNEL_BLOCKED_PATTERNS），
    # 该 cmsrict 线归陕西卫视（见下）。
    "山西卫视": [
        "http://107.150.60.122/live/sxwshd.m3u8",
        "http://192.151.150.154/live/sxwshd.m3u8",
        "http://173.208.212.130:8181/720p/sxwshd.m3u8",
    ],
    # 陕西卫视（2027-01-02 串台修复）：cmsrict G_SHANXI-HQ 与 snws 流抓帧
    # 台标均为陕西卫视，置顶；原首线 38 线 sxwshd 实为山西卫视串台，
    # sxws 对陕西按频道拉黑（见 CHANNEL_BLOCKED_PATTERNS）。
    "陕西卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_SHANXI-HQ/G_SHANXI-HQ.m3u8",
        "http://107.150.60.122/live/snwshd.m3u8",
    ],
    # 山东卫视（2027-01-02 不能播放修复）：原仅 2 线，首线 120.76 bfgd 播放
    # 列表活着但分片主机 httplive.slave.bfgd.com.cn 超时（ffprobe/分片吞吐均
    # 失败，假活线，已拉黑），次线海外 IP 用户本地不能播。全上游 29 条候选
    # 三轮深测：cmsrict 域名线 1080p h264（国内 CDN、可走代理）置顶，
    # 107 线吞吐 5.5Mbps、222 国内 IP 线 hevc 1080p 备选。
    # 山东卫视无声修复（2027-01-02）：cmsrict 首线有 AAC 音轨但音量实测
    # mean -28.9dB 明显偏低（用户反馈没声音），107 线 mean -19.8dB 正常，
    # 故 107 置顶、cmsrict 降第二。
    # 山东卫视串台修复（2027-01-02 用户反馈播北京卫视节目）：逐线抓帧
    # 核对台标，107/cmsrict/38 三线均为山东卫视，原第三线 222.90 线
    # （hevc+aac）抓帧台标为 BRTV 北京卫视、与北京卫视线同节目，系
    # 上游互标串台，已剔除并按频道拉黑（见 CHANNEL_BLOCKED_PATTERNS）。
    # 补 192 线为第四线：抓帧台标山东卫视、h264 1080p+aac；63 线
    # （id=sdwshd）虽为真山东但音频 mp2 电视端解不了，一并按频道拉黑。
    # 山东卫视调序（2027-01-02 用户要求）：原 2 号线 cmsrict 国内 CDN 线
    # 排首线，其余顺延（107/38/192）。
    "山东卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_SHANDONG-HQ/G_SHANDONG-HQ.m3u8",
        "http://107.150.60.122/live/sdwshd.m3u8",
        "http://38.75.136.137:98/gslb/dsdqpub/sdwshd.m3u8?auth=testpub",
        "http://192.151.150.154/live/sdwshd.m3u8",
    ],
    # 东南卫视（2027-01-02 不能播放修复）：原首线 120.76 bfgd 播放列表活着
    # 但分片主机 httplive.slave.bfgd.com.cn 超时/吞吐仅 1.4Mbps（假活线，
    # 已拉黑），其余为海外 IP 线用户本地不能播。全上游 20 条候选两轮深测
    # （分片吞吐+ffprobe）：cmsrict 域名线 1080p h264（国内 CDN、可走代理）
    # 置顶（http 版：https 版经 Cloudflare 代理 1016，http 版代理实测正常），
    # zohi.tv 福建官方域名线 1080p、107 线吞吐 10~15Mbps 备选。
    "东南卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_DONGNAN-HQ/G_DONGNAN-HQ.m3u8",
        "http://live.zohi.tv/video/s10001-fztv-3/index.m3u8",
        "http://107.150.60.122/live/dnwshd.m3u8",
    ],
    # 厦门卫视（2027-01-02 二次修复）：官方 live1b.kxm.xmtv.cn 360p 线置顶
    # 后用户反馈本地仍不能播，复测官方线直连/代理均 403，移除不再占用
    # 首选位。深查发现 cmsrict 无 -HQ 后缀名 G_XIAMEN 为真实流（此前只试
    # G_XIAMEN-HQ/G_XMWS-HQ 空占位）：国内 CDN 域名线、h264 720x576、
    # 分片吞吐 4.1~6.5Mbps、代理版播放列表与分片实测均 200，置顶。
    # 107/63/192 海外 IP 线（576p、分片实测正常）备选，移动 OTT 线
    # （海外超时、国内可能可播）末位兜底见 EXTRA_LINES；其余候选
    # 112.25/mobaibox/home.wwang 超时、8.138 502、rtp 组播，均不可用。
    "厦门卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_XIAMEN/G_XIAMEN.m3u8",
        "http://107.150.60.122/live/xmws.m3u8",
        "http://63.141.230.178:82/gslb/zbdq5.m3u8?id=xmws",
        "http://192.151.150.154/live/xmws.m3u8",
    ],
    # 广东卫视（2027-01-02 不能播放修复）：原仅 2 线，首线海外 IP 用户本地
    # 不能播，次线 120.76 bfgd 两轮深测均断连（假线，已拉黑）。全上游 20 条
    # 候选两轮深测（分片吞吐+ffprobe）：cmsrict 域名线 1080p h264（国内 CDN、
    # 代理版实测 200）置顶，38 线吞吐 9.5~10Mbps、107 线备选，均为 1080p。
    "广东卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_GUANGDONG-HQ/G_GUANGDONG-HQ.m3u8",
        "http://38.75.136.137:98/gslb/dsdqpub/gdwshd.m3u8?auth=testpub",
        "http://107.150.60.122/live/gdwshd.m3u8",
    ],
    # 宁夏卫视（2027-01-02 不能播放修复）：原 4 线首/三线为 264788 两条，
    # 实测重定向到 error_account_pirated.mp4 假线（已拉黑），次线海外 IP
    # 用户本地不能播，cmsrict 国内 CDN 线被排末位。全上游 28 条候选两轮
    # 深测（分片吞吐）：cmsrict 域名线置顶（国内 CDN、可走代理），112
    # 国内 IP 线吞吐 2.2~2.7Mbps、107 线 1080p h264 备选；官方黄河云线
    # 海外 WAF 403 作末位备选（见 EXTRA_LINES），移动 OTT 等均超时。
    "宁夏卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_NINGXIA/G_NINGXIA.m3u8",
        "http://112.123.243.37:50085/tsfile/live/0125_1.m3u8?key=txiptv&playlive=0&authid=0",
        "http://107.150.60.122/live/nxws.m3u8",
    ],
    # 康巴卫视（2027-01-02 二次修复）：移动 OTT 线置顶后用户本地仍不能播。
    # 扩大公开源（CCSH/IPTV）新候选逐条深测：110.185 线实测 200 约
    # 0.55s、真实 TS 分片、ffprobe h264 1920x1080+aac，置顶；
    # cmsrict G_KANGBA 为空播放列表占位、121.199 官方签名线 sign error
    # （签名过期）、ottrrs 域名版与移动线均超时，四川台官方旧域名
    # scgctvshow.sctv.com 死域名已拉黑。移动线与原 IPv6 线保留备选。
    # 注：首线为 IP 直连，代理版会被 Cloudflare 拦，直连版优先。
    "康巴卫视": [
        "http://110.185.237.164:8888/hls/30/index.m3u8",
        "http://223.110.245.139/PLTV/4/224/3221227008/index.m3u8",
        "http://39.134.65.65/ottrrs.hl.chinamobile.com/PLTV/88888888/224/3221225660/index.m3u8",
    ],
    # 湖北卫视（2027-01-02 不能播放修复）：原仅 2 线，首线海外 IP 用户本地
    # 不能播，次线 120.76 bfgd 播放列表活但分片吞吐实测失败（假活线，
    # 已拉黑）。全上游 14 条候选两轮深测（分片吞吐+ffprobe+抓帧看台标）：
    # cmsrict G_HUBEI-HQ 域名线 1080p h264、抓帧台标「湖北卫视」无串台
    # （G_HUBEI/G_HBWS 等无 -HQ 名为空播放列表占位），国内 CDN 置顶；
    # 107 线吞吐 5.7Mbps、38 线 5.54Mbps 备选，均为 1080p。
    "湖北卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_HUBEI-HQ/G_HUBEI-HQ.m3u8",
        "http://107.150.60.122/live/hbwshd.m3u8",
        "http://38.75.136.137:98/gslb/dsdqpub/hbwshd.m3u8?auth=testpub",
    ],
    # 海南卫视（2027-01-02 不能播放修复）：原仅 2 线，首线 120.76 bfgd
    # 播放列表活着但分片主机 httplive.slave.bfgd.com.cn 断连（假活线，
    # 已拉黑），播放器先撞它表现为不能播放。全上游候选两轮深测（分片
    # 吞吐+ffprobe+抓帧台标）：cmsrict 域名线 1080p h264（国内 CDN、
    # 吞吐约 5.5Mbps、抓帧台标海南卫视）置顶；107 lywshd 线吞吐约
    # 16Mbps、192 线备选（lyws=旅游卫视旧名，抓帧台标同为海南卫视，
    # 与 cmsrict 同节目无串台）。其余候选 livelyws 404、061899 403、
    # zby TLS 失败、移动 OTT/home.wwang 超时，均不可用。
    "海南卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_HAINAN-HQ/G_HAINAN-HQ.m3u8",
        "http://107.150.60.122/live/lywshd.m3u8",
        "http://192.151.150.154/live/lywshd.m3u8",
    ],
    # 辽宁卫视（2027-01-02 不能播放修复）：原仅 3 条海外 IP 线，用户本地
    # 不能播。全上游 26 条候选两轮深测（分片吞吐+ffprobe+抓帧台标）：
    # cmsrict G_LIAONING-HQ 域名线 1080p h264、抓帧台标「辽宁卫视」无串台
    # （G_LIAONING/G_LNWS 等变体为空播放列表占位），国内 CDN 置顶；
    # 107 线吞吐 5.8~13Mbps、38 线 7~9.7Mbps 备选，均为 1080p。
    # 其余候选移动 OTT/txiptv/home.wwang/zby 等均超时/失效。
    "辽宁卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_LIAONING-HQ/G_LIAONING-HQ.m3u8",
        "http://107.150.60.122/live/lnwshd.m3u8",
        "http://38.75.136.137:98/gslb/dsdqpub/lnwshd.m3u8?auth=testpub",
    ],
    # 莲花卫视/澳门莲花（2027-01-02 不能播放修复）：原仅 1 线 jdshipin
    # amlh.php，实测返回 invalid domain JSON 假线（已拉黑）。全上游候选
    # 深测：官方 live-hls.macaulotustv.com 域名线 CDN 返回 invalid domain
    # 403（域名未授权，末位备选见 EXTRA_LINES）；cmsrict 各猜测名均为空
    # 播放列表占位；107 lhwshd 未配置频道（偶发重定向为其他流，串台风险
    # 不用）；hls123 线断连。skygo Lotus 线播放列表实时更新（720p 两档）
    # 但分片 403 地区限制，置顶后用户本地反馈仍不能播（2027-01-02），
    # 已降为末位备选（见 EXTRA_LINES）并按频道拉黑 skygo.mn 防每日聚合
    # 把它当存活候选重新排到前面（见 CHANNEL_BLOCKED_PATTERNS）。
    # 麒麟 kylintv 线抓帧台标 LOTUS MACAU 无串台、h264 1280x760 分片
    # 吞吐约 12Mbps，2027-01-02 复测分片仍可下载（206），但播放列表
    # 冻结在 2026-12-31（延迟循环、播约两分钟可能停滞），现置顶先播，
    # 是公开源里唯一实测能出画面的线。官网首页带签名入口本次节点
    # 无法访问（连接被断），jdshipin https 变体亦断连，无新线可用。
    # 卡顿复查（2027-01-02 用户反馈首线卡顿）：麒麟播放列表冻结在
    # 2026-12-31 16:04、仅 12 个 10 秒分片（约 2 分钟循环/停滞），
    # 这是卡顿主因；分片本身服务器端吞吐约 14Mbps、代理版分片
    # 约 11~13Mbps 且可缓存，用户本地直连卡可试代理版订阅。
    # 再查无更稳新线：麒麟其他 CDN/命名变体均断连/404，官方线
    # 仍 403，skygo 分片仍地区限制，jdshipin 仍 invalid domain
    # 假线，官网带签名入口仍连不上。顺序保持不变。
    "莲花卫视": [
        "https://h5cdn3.kylintv.tv/live/lotustv_iphone.m3u8",
    ],
    # 内蒙古卫视（2027-01-02 不能播放修复）：原 4 线首线 264788 重定向到
    # error_account_pirated.mp4 假线（已拉黑），末线 bfgd 播放列表活但
    # 分片超时假活（已拉黑），中间海外 IP 线用户本地不能播。全上游 28 条
    # 候选深测（分片吞吐+ffprobe+抓帧台标）：cmsrict G_NEIMENGGU 无 -HQ
    # 后缀为真实流（-HQ 等变体为空播放列表占位），国内 CDN 域名线 h264
    # 720x576、吞吐 7~8.7Mbps、抓帧台标「内蒙古卫视」无串台、代理实测
    # 200，置顶；107 线吞吐约 15Mbps、38 线约 5Mbps 备选（抓帧台标同为
    # 内蒙古卫视）。官方 play1-qk.nmtv.cn 线抓帧为蒙语频道（台标蒙文、
    # 节目与内蒙古卫视不一致），防串台按频道拉黑（见
    # CHANNEL_BLOCKED_PATTERNS）；其余候选移动 OTT/txiptv/061899 等
    # 超时/403/失效。
    "内蒙古卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_NEIMENGGU/G_NEIMENGGU.m3u8",
        "http://107.150.60.122/live/nmgws.m3u8",
        "http://38.75.136.137:98/gslb/dsdqpub/nmgws.m3u8?auth=testpub",
    ],
    # 四川卫视（2027-01-02 三次修复）：cmsrict 置顶、38 海外 IP 置顶后
    # 用户本地均不能播。全部上游候选两轮深测（播放列表+分片）：38/107/63
    # 海外线服务器端均 200 且分片 3~14Mbps，问题在本地宽带到海外后端；
    # 183.129 国内线抓帧为华数「本频道已停播」测试卡不用，huuc/dzxw
    # 域名线超时/断连，移动 OTT 等国内 IP 线海外超时无法验证。改用
    # YueChan 源国内 txiptv 线（120.238，1080p h264、播放列表约 1s、
    # 分片海外测 1.2~1.5Mbps，国内宽带应更快）置顶首试；cmsrict
    # 域名线第二且单独走代理（见 PROXY_LINES，代理播放列表/分片实测
    # 200，偶发 530）；107/63 海外线备选，38 线移除。
    "四川卫视": [
        "http://120.238.84.45:9901/tsfile/live/1058_1.m3u8?key=txiptv&playlive=1&authid=0",
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_SICHUAN-HQ/G_SICHUAN-HQ.m3u8",
        "http://107.150.60.122/live/scwshd.m3u8",
        "http://63.141.230.178:82/gslb/zbdq5.m3u8?id=scwshd",
    ],
    # 天津卫视（2027-01-02 广告修复）：38/107/63 三线同为海外 gslb
    # 后端（tjwshd 入口），卡顿修复时置顶后用户本地反馈播广告/贴片
    # 循环（服务器节点抓帧为真节目，疑按国内 IP 插播广告），三线
    # 全部剔除并按频道拉黑 tjwshd（见 CHANNEL_BLOCKED_PATTERNS），
    # 防每日聚合排回。改回 cmsrict G_TIANJIN-HQ 国内 CDN 域名线
    # 置顶：用户此前确认能播放，抓帧台标「天津」真节目《群英会》、
    # h264 1920x1080+aac、播放列表带实时 PDT、分片吞吐复测约
    # 9Mbps（码率约 3.3Mbps）；第二线 txiptv 国内线（112.123，
    # h264 1080p+mp2、抓帧同为天津真节目），移动 OTT 线末位备选
    # 见 EXTRA_LINES。每日 04:00 自动更新保持此顺序，直连版优先。
    "天津卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_TIANJIN-HQ/G_TIANJIN-HQ.m3u8",
        "http://112.123.243.37:50085/tsfile/live/0128_1.m3u8?key=txiptv&playlive=0&authid=0",
    ],
    # 农林卫视（2027-01-02 不能播放修复）：原仅 2 线，首线 120.76 bfgd
    # 播放列表活但分片主机 httplive.slave.bfgd.com.cn 断连 EOF（ffprobe
    # 三轮均失败，假活线，已拉黑），次线咪咕中转 migu.php 返回
    # 「此ID违规」文本假线（已拉黑）。全部上游仅 4 条候选（另两条
    # home.wwang/chinacert 海外超时，作末位备选见 EXTRA_LINES）；
    # cmsrict 各猜测名（G_NONGLIN/G_NLWS 等）均为空播放列表占位，
    # 107/192/38/63 的 nlws 入口均未配置频道，45.192 线不可达，
    # 8.138 跳广告 mp4，移动 OTT 线海外超时。改用陕西广电官方
    # stream.snrtv.com 域名线置顶：ffprobe 实测 h264 720x404+aac、
    # 抓帧台标「农林卫视」无串台、播放列表实时更新。官方地址带
    # 随机后缀且会整批换名（旧名失效），故每日聚合时由
    # refresh_snrtv_pinned() 现解官网公开直播目录刷新首线，
    # 下方静态地址仅作解码失败时的兜底。
    "农林卫视": [
        "http://stream.snrtv.com/sxbc-nl-cwBCT3.m3u8",
    ],
    # 云南卫视（2027-01-02 用户要求能播放的线排首线）：原 4 线前三条均为
    # 海外 IP 线、末线 120.76 bfgd 播放列表活但分片断连假活（已拉黑）。
    # cmsrict 猜测名逐个验证：G_YUNNAN-HQ 为真实流（其余 G_YUNNAN/
    # G_YNWS(-HQ) 等均为空播放列表占位），国内 CDN 域名线 h264
    # 1920x1080+aac、分片吞吐 3.2~11.7Mbps、抓帧台标「云南卫视」
    # 无串台、代理版实测 200，置顶；107/38/63 海外 IP 线备选。
    "云南卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_YUNNAN-HQ/G_YUNNAN-HQ.m3u8",
        "http://107.150.60.122/live/ynwshd.m3u8",
        "http://38.75.136.137:98/gslb/dsdqbv/ynwshd.m3u8?auth=test20251009",
        "http://63.141.230.178:82/gslb/zbdq5.m3u8?id=ynwshd",
    ],
    # 大湾区卫视（2027-01-02 用户指定顺序）：原顺序 107 线、38 线、
    # 198 线、63 线；用户要求 2 号线（38 线）排首线，其余顺延。
    # PINNED 置顶豁免测速剔除，每日 04:00 自动更新保持此顺序。
    "大湾区卫视": [
        "http://38.75.136.137:98/gslb/dsdqpub/nfws.m3u8?auth=testpub",
        "http://107.150.60.122/live/nfws.m3u8",
        "http://198.204.228.26/live/nfws.m3u8",
        "http://63.141.230.178:82/gslb/zbdq5.m3u8?id=nfws",
    ],
    # 金鹰卡通（2027-01-02 用户要求添加，归少儿动漫组）：全部上游候选
    # 深测——zby TLS 握手失败、iptv1688 断连、tvbox6 返回网页假线、
    # wwang/freetv 四线/1.24/112.25/gitv 均超时、教育网线 503；
    # 芒果官方 mgtv 360p 线实测可播但为带签名地址（数小时过期），
    # 不静态置顶，靠 hujingguang 上游每日刷新进候选池（已扩容 cap）。
    # cmsrict G_JINYING（无 -HQ 后缀为真实流，-HQ 等变体为空占位）
    # 国内 CDN 域名线 h264 720x576、两轮分片吞吐 8.7~9.0Mbps、
    # 抓帧台标「金鹰卡通」无串台、代理版实测 200，置顶。
    # 2027-01-02 用户要求原 2 号线（https 直连）排首线，http 单独
    # 代理线（见 PROXY_LINES）顺延第二，移动 OTT 备选末位不变。
    "金鹰卡通": [
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_JINYING/G_JINYING.m3u8",
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_JINYING/G_JINYING.m3u8",
    ],
    # 北京卡酷少儿（2027-01-02 不能播放修复）：原仅 3 线，首线海外 IP
    # 107 线用户本地不能播，后两条 IPv6 未验证线。全上游候选深测：
    # zby TLS 握手失败、rrs01.hw.gmcc/home.wwang/ottrrs 域名线海外
    # 超时（国内可能可播，作末位备选见 EXTRA_LINES）、brtvcloud
    # 官方域名线 403、咪咕 token 线不收。cmsrict G_KAKU（无 -HQ 后缀
    # 为真实流，G_KAKU-HQ/G_BTVKK 等变体均为空占位）国内 CDN 域名线
    # h264 720x576、分片吞吐约 5.4Mbps、抓帧台标「BRTV KAKU少儿」
    # 无串台、代理版实测 200，置顶；107/38/63 海外 IP 线（1080p
    # 分片实测正常）备选。221.120 国内 IP 线为无扩展名 TS 流
    # （mpeg2 720x576、抓帧台标同为卡酷少儿），电视端默认按 HLS
    # 处理可能识别失败，作末位备选见 EXTRA_LINES。
    "北京卡酷少儿": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_KAKU/G_KAKU.m3u8",
        "http://107.150.60.122/live/btvkk.m3u8",
        "http://38.75.136.137:98/gslb/dsdqpub/btvkk.m3u8?auth=testpub",
        "http://63.141.230.178:82/gslb/zbdq5.m3u8?id=btvkk",
    ],
    # 安徽卫视（2027-01-02 没有声音修复）：原首线 107 线 ffprobe 音频为
    # mp2（MPEG audio layer 2，192kb/s，音量实测正常），电视端
    # ExoPlayer/MediaCodec 多不支持 mp2 解码，表现为有画面没声音；
    # 63 线同为 mp2。cmsrict 猜测名逐个验证：G_ANHUI-HQ 为真实流
    # （G_ANHUI/G_AHWS(-HQ) 均为空占位），国内 CDN 域名线 h264
    # 1920x1080+aac 48kHz、分片吞吐 8.8~10.8Mbps、抓帧台标
    # 「安徽卫视」无串台、音量实测正常，置顶；198/173/38 三线
    # 均为 h264 1080p+aac 备选。mp2 的 107/63 线按频道拉黑
    # （见 CHANNEL_BLOCKED_PATTERNS），防每日聚合排回前面。
    "安徽卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_ANHUI-HQ/G_ANHUI-HQ.m3u8",
        "http://198.204.228.26/live/ahwshd.m3u8",
        "http://173.208.212.130:8181/720p/ahws.m3u8",
        "http://38.75.136.137:98/gslb/dsdqpub/ahwshd.m3u8?auth=testpub",
    ],
    # 吉林卫视（2027-01-02 没有声音修复）：原首线 63 线与 107/38 线
    # ffprobe 音频均为 mp2，电视端 ExoPlayer/MediaCodec 多不支持解码
    # （同安徽/西藏卫视），有画面没声音，已按频道拉黑 jlwshd 入口
    # （见 CHANNEL_BLOCKED_PATTERNS）。cmsrict G_JILIN-HQ 国内 CDN 线
    # h264 1920x1080+aac 48kHz、抓帧台标「吉林卫视」无串台。用户
    # 2027-01-02 指定 2 号线（https 版）排首线，http 版顺延第二。
    # PINNED 豁免测速剔除，每日 04:00 自动更新保持此顺序。
    "吉林卫视": [
        "https://shangyan-livod-cdn.cmsrict.com/gitv_live/G_JILIN-HQ/G_JILIN-HQ.m3u8",
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_JILIN-HQ/G_JILIN-HQ.m3u8",
    ],
    # 深圳卫视（2027-01-02 用户指定顺序）：原顺序 bfgd 线、38 线；
    # 用户要求 2 号线（38 线）排首线，其余顺延。PINNED 置顶豁免
    # 测速剔除，每日 04:00 自动更新保持此顺序。
    "深圳卫视": [
        "http://38.75.136.137:98/gslb/dsdqpub/szwshd.m3u8?auth=testpub",
        "http://120.76.248.139/live/bfgd/4200000100.m3u8",
    ],
    # 甘肃卫视（2027-01-02 用户指定顺序）：原顺序 bfgd 线、119 txiptv 线、
    # 63 线、甘肃台官方 gstv 线；用户要求 2 号线（119 txiptv 线）排首线，
    # 其余顺延。PINNED 置顶豁免测速剔除，每日 04:00 自动更新保持此顺序。
    "甘肃卫视": [
        "http://119.62.24.75:50085/tsfile/live/0131_1.m3u8?key=txiptv&playlive=0&authid=0",
        "http://120.76.248.139/live/bfgd/4200000119.m3u8",
        "http://63.141.230.178:82/gslb/zbdq5.m3u8?id=gswshd",
        "https://live.gstv.com.cn/live/oxfhvoy.m3u8",
    ],
    # 西藏卫视（2027-01-02 用户指定 4 号线排首线后反馈没有声音）：
    # 原 4 号线 38 线 ffprobe 音频为 mp2，电视端 ExoPlayer/MediaCodec
    # 多不支持解码（同安徽卫视），有画面没声音，已按频道拉黑（见
    # CHANNEL_BLOCKED_PATTERNS）。cmsrict G_XIZANG（无 -HQ 后缀为真实
    # 流，其余变体为空占位）国内 CDN 线 h264 720x576 + aac、抓帧台标
    # XZTV 西藏卫视无串台，置顶；107 线 1080p + aac 第二；112 txiptv
    # 线海外超时无法验证，国内可能可播，第三备选。
    # PINNED 置顶豁免测速剔除，每日 04:00 自动更新保持此顺序。
    "西藏卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_XIZANG/G_XIZANG.m3u8",
        "http://107.150.60.122/live/xzws.m3u8",
        "http://112.27.5.218:9901/tsfile/live/0111_1.m3u8?key=txiptv&playlive=1&authid=0",
    ],
    # 星空卫视（2027-01-02 没有声音修复）：原仅 1 线 txiptv 116 线，
    # ffprobe 音频为 mp2 384kb/s（音量 mean -27.6dB 正常），电视端
    # ExoPlayer/MediaCodec 多不支持 mp2 解码（同安徽/西藏卫视），
    # 有画面没声音。全部上游候选深测：cmsrict 各猜测名均为空占位，
    # 107/63/192/198 的 xkws 入口未配置频道，8.138 线跳广告 mp4
    # 假线（已拉黑），txiptv 其他入口同为 mp2，移动/教育网线超时/
    # 503。38 gslb xkwshd 入口首测 h264 720p+aac，但复测返回
    # 「频道没有配置任何服务器」时好时坏。myIPTV 收录的 iot 域名线
    # 与 Guovin 收录的 freetv 域名线海外测速超时、代理 520/522，
    # 国内宽带可能可播且为域名线，置顶先试；38 线第三，mp2 的
    # txiptv 线保留末位保画面。PINNED 豁免测速剔除，每日保持。
    # 二次修复（2027-01-02 晚用户再报修复）：全上游重搜新增候选
    # 218.202 STARTV 线（iptv-org 收录）、txiptv 111/122 国内线、
    # freetv 10/11 号线；本节点深测国内线均超时/EOF、freetv 5xx、
    # 域名线经自有代理 520/超时（单独代理救不了，故不设代理），
    # 38 线仍返回未配置，唯一实测可播仍是 mp2 的 116 线（见
    # EXTRA_LINES 末位保画面）。新顺序把未试过的国内线提前先试，
    # 音轨待用户本地实测反馈。PINNED 豁免测速剔除，每日保持。
    "星空卫视": [
        "http://218.202.220.2:5000/nn_live.ts?id=STARTV",
        "http://111.221.137.234:44330/tsfile/live/0112_2.m3u8?key=txiptv&playlive=0&authid=0",
        "http://iot-mqqt.111yao.cn:8080/live/diyp_xingkong.m3u8",
        "https://stream1.freetv.fun/xing-kong-wei-shi-12.m3u8",
    ],
    # 广西卫视（2027-01-02 广告修复）：原 4 线中 38/107/173 同为海外
    # gslb 后端（gxwshd 入口，抓帧台标广西卫视），用户本地反馈播广告
    # （同天津卫视，疑按国内 IP 插播贴片），三线全部剔除并按频道
    # 拉黑 gxwshd（见 CHANNEL_BLOCKED_PATTERNS）；120.76 bfgd 线为
    # 分片主机假活模式一并拉黑。cmsrict G_GUANGXI-HQ 为真实流（其余
    # G_GUANGXI/G_GXWS(-HQ) 等均为空播放列表占位）：国内 CDN 域名线
    # h264 1920x1080+aac、抓帧台标「广西卫视」、播放列表带实时 PDT、
    # 分片吞吐约 9.5Mbps，置顶；移动 OTT 域名线海外超时、国内可能
    # 可播，末位备选见 EXTRA_LINES。liangtv 线分片解码乱码（疑加密）
    # 按频道拉黑，061899 403、zby TLS 失败均不可用。
    "广西卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_GUANGXI-HQ/G_GUANGXI-HQ.m3u8",
    ],
    # 新疆卫视（2027-01-03 广告修复）：每日更新后仅剩 198/107/38/63
    # 四条海外 xjws 后端线，用户本地反馈播广告（同天津/广西，疑按
    # 国内 IP 插播贴片），全部剔除并按频道拉黑 xjws（见
    # CHANNEL_BLOCKED_PATTERNS）。cmsrict G_XINJIANG（无 -HQ 后缀
    # 为真实流，-HQ 为空占位）：国内 CDN 域名线 h264 720x576+aac、
    # 播放列表带实时 PDT、分片吞吐约 8Mbps，置顶；txiptv 119 国内
    # 线 h264 720x576+aac、分片约 7.2Mbps 第二。注：凌晨抓帧两线
    # 与 xjws 线同播带新疆台标的购物广告，疑为频道夜间广告时段，
    # 时段过后应恢复节目。移动 PLTV 域名线末位备选见 EXTRA_LINES。
    "新疆卫视": [
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_XINJIANG/G_XINJIANG.m3u8",
        "http://119.62.24.75:50085/tsfile/live/1001_1.m3u8?key=txiptv&playlive=0&authid=0",
    ],
    # 亚洲影院（2027-01-02 不能播放修复）：百视通轮播频道，全部上游
    # 仅 myIPTV IPv6 一条移动 OTT 线（2409:8087 字面地址，用户本地
    # 无 IPv6 路由播不了，代理实测 1003）。cmsrict 各猜测名
    # （G_YAZHOU/G_YZYY/G_ASIA 等）均为空播放列表占位，107/38/63
    # gslb 的 yzyy/yazhou 等入口未配置频道，8.138 跳广告 mp4 假线。
    # 改用同一 Contentid 的移动域名线 gslbserv.itv.cmvideo.cn
    # （同华语影院修复格式，IPv4 可达）：海外节点重定向
    # cache.ott.wasulive 后 403 Edge IP Restricted、代理同样 403，
    # 故不单独代理，国内宽带应可播，置顶；同 Contentid 的移动
    # IPv4 主机线第二（海外超时），原 IPv6 线保留末位。
    # hsyzyy 线（QingYan 公开列表标注亚洲影院）海外实测
    # h264 720p、分片 8.7~15.8Mbps 可播，但抓帧台标「经典影艺」
    # 且音频 mp2（电视端可能没声音）。2027-01-02 用户要求原 3 号线
    # （hsyzyy）排首线，移动域名线/IPv4 主机线顺延备选。bfgd
    # 4200000289 线播放列表活、分片假活，已拉黑（见 BLOCKED_URLS）。
    # 2027-01-02 二次修复：用户反馈 107 线首线本地仍不能播放。
    # 全上游重搜（myIPTV/zbds/junhong/jincg99/Guovin/QingYan/mavin）
    # 仅新增 QingYan 国内优选收录的同后端另一主机
    # 192.187.124.34:81 hsyzyy 线：海外实测播放列表 200、ffprobe
    # h264 720p+mp2（同 107 线节目，电视端可能没声音），置顶首试；
    # 107 线顺延第二，移动域名线/IPv4 主机线/IPv6 线备选不变。
    # 两条 hsyzyy 均为 IP 线，经 Cloudflare 代理实测 403，故不单独
    # 代理；斗鱼/虎牙无亚洲影院房间解析线。
    "亚洲影院": [
        "http://192.187.124.34:81/live/hsyzyy.m3u8",
        "http://107.150.60.122/live/hsyzyy.m3u8",
        "http://gslbserv.itv.cmvideo.cn/5841816227539527643/1.m3u8?channel-id=wasusyt&Contentid=5841816227539527643&livemode=1&stbId=3",
        "http://39.134.136.161:6610/000000001000/5841816227539527643/index.m3u8?channel-id=wasusyt&Contentid=5841816227539527643&livemode=1&stbId=3",
    ],
    # 华语影院（2027-01-02 二次修复，用户反馈移动域名线本地仍不能播）：
    # 百视通轮播频道，全部上游仅 myIPTV IPv6 一条移动 OTT 线；同
    # Contentid 的移动域名线 gslbserv.itv.cmvideo.cn 海外 403、用户
    # 本地实测也不能播，cmsrict 各猜测名均为空占位，107/38/63/192/
    # 198 gslb 的 hyyy/hshyyy 等入口均未配置频道。深查上游另有
    # 斗鱼「华语影院」房间 3928 解析线（myIPTV 以华语影视/小鬼华语
    # 影院收录）：302 到 douyucdn FLV 流，电视端不支持 FLV；同一
    # 签名扩展名换 .m3u8 即 HLS（实测 1920x1080 h264+aac、抓帧为
    # 华语影视剧轮播带斗鱼水印），签名短时过期须经代理现解析现转
    # （见 PROXY_LINES 与 functions/p/[[path]].js douyuFlvToHls），
    # 两条解析线置顶互为备选。第三线为同 Contentid 的 bestzb
    # 国内 itv 线（哈哈炫动同格式，海外超时、国内可能可播），
    # 第四线保留原移动域名线；移动 IPv4 主机线与原 IPv6 线作末位
    # 备选见 EXTRA_LINES。PINNED 豁免测速剔除，每日保持此顺序。
    "华语影院": [
        "https://live.ottiptv.cc/douyu/3928",
        "http://www.goodiptv.club/douyu/3928",
        "http://111.22.153.159:35455/itv/5000000011000288005.m3u8?cdn=bestzb",
        "http://gslbserv.itv.cmvideo.cn/5000000011000288005/1.m3u8?channel-id=bestzb&Contentid=5000000011000288005&livemode=1&stbId=3",
    ],
    # 嘉佳卡通（2027-01-02 不能播放修复）：原仅 1 线 txiptv 120.198
    # （播放列表活、序列实时，但分片下载 20s 未下完、音频 mp2 电视端
    # 可能没声音，用户本地不能播）。全部上游仅 4 条候选：112.25 广东
    # jjkt 线与移动 PLTV 线海外测速超时（国内宽带可能可播，广东本地
    # 线置顶、移动线第二）；cmsrict 各猜测名（G_JIAJIA/G_JJKT 等）
    # 均为空播放列表占位，107/38/63 gslb jjkt 入口均未配置频道，
    # 8.138 跳广告 mp4 假线（已拉黑），freetv/php17186/cntv.lat
    # 海外超时。gmxw 域名线抓帧台标「嘉佳卡通」无串台、h264
    # 1920x1080+mp2、播放列表实时，但分片极慢（代理实测约
    # 0.28Mbps），单独走代理作第三线（见 PROXY_LINES）；txiptv
    # 原线降末位。wwang 线海外超时作备选见 EXTRA_LINES。
    # 2027-01-02 用户要求原 4 号线（txiptv 线）排首线并单独使用
    # 代理访问（见 PROXY_LINES；IP 线经 Cloudflare 代理实测 403，
    # 按用户要求设置，其余线顺延、wwang 备选末位不变）。
    "嘉佳卡通": [
        "http://120.198.86.186:9901/tsfile/live/1053_1.m3u8?key=txiptv&playlive=1&authid=0",
        "http://112.25.48.68/live/program/live/jjkt/1300000/mnf.m3u8",
        "http://223.110.245.139/PLTV/4/224/3221227009/index.m3u8",
        "http://gmxw.7766.org:808/hls/8/index.m3u8",
    ],
    # 哈哈炫动（2027-01-02 不能播放修复）：原仅 1 条移动 IPv6 线
    # （2409:8087 字面地址，用户本地无 IPv6 路由播不了）。全部上游
    # 候选深测：zby TLS 握手失败、jdshipin/freetv 两线超时（代理
    # 同样超时）、107/38/63 hhxd 入口未配置频道；cmsrict 猜测名
    # 仅 G_XUANDONG 有分片但抓帧台标 CCTV-1 综合为串台（已按频道
    # 拉黑，见 CHANNEL_BLOCKED_PATTERNS），其余均为空占位；061899
    # tl.php?id=hhxd 抓帧为养生广告节目串台、m2 域名海外 403，
    # 一并拉黑。无服务器端实测可播的真直播线，改用国内线置顶
    # 先试：111.22 上海 bestzb 线（myIPTV 上海频道收录）、223.110
    # 移动 PLTV 线（iptv-org 收录 576p）、home.wwang bestzb 域名
    # 线，三线海外测速均超时、代理 522/被拦故不单独代理，国内
    # 宽带可能可播；原 IPv6 线保留末位备选见 EXTRA_LINES。
    # PINNED 豁免测速剔除，每日 04:00 自动更新保持此顺序。
    "哈哈炫动": [
        "http://111.22.153.159:35455/itv/5000000011000031123.m3u8?cdn=bestzb",
        "http://223.110.245.139/PLTV/4/224/3221226388/index.m3u8",
        "http://home.wwang.pw:35455/itv/5000000011000031123.m3u8?cdn=bestzb",
    ],
    # NewTV 古装剧场（2027-01-02 不能播放修复）：原仅 1 条移动 IPv6 线
    # （用户本地不能播、海外节点断连）。全部上游仅另有同名移动 PLTV
    # 线（myIPTV 以「古装剧场」收录，已加别名合并）；cmsrict 各猜测名
    # （G_GUZHUANG/G_GZJC 等）均为空播放列表占位，catvod 线跳 backup
    # 假线。改用同一 Contentid 的移动域名线 gslbserv.itv.cmvideo.cn
    # （与上游条目 Contentid 一致，无串台）：海外节点 403 地区限制、
    # 代理同样 403，故不单独代理，国内宽带应可播，置顶；移动 PLTV
    # IPv4 线与域名线海外超时（国内可能可播）作第二/三备选，原 IPv6
    # 线保留末位。
    "NewTV 古装剧场": [
        "http://gslbserv.itv.cmvideo.cn/2000000003000000024/1.m3u8?channel-id=hnbblive&Contentid=2000000003000000024&livemode=1&stbId=3",
        "http://39.134.65.73/ottrrs.hl.chinamobile.com/PLTV/88888888/224/3221225663/index.m3u8",
        "http://ottrrs.hl.chinamobile.com/PLTV/88888888/224/3221225663/index.m3u8",
    ],
    # 功夫电影（2027-01-02 不能播放修复）：全部上游仅虎牙 11352941
    # 房间解析线（metshop/ottiptv/jdshipin 等同后端），302 到
    # al.flv.huya.com 的 FLV 流，电视端 ExoPlayer 不支持 FLV 故
    # 不能播放；中华功夫 cdnstv 线 404、中国功夫移动线海外超时
    # 且为另一频道，不混用。同一签名换 al.hls.huya.com + .m3u8
    # 即 HLS（实测 720p h264+aac、抓帧为功夫电影、分片 200），
    # 但签名约 1~2 分钟过期不能写死：整频道单独走代理
    # （见 PROXY_CHANNELS），代理请求时现解析 FLV 重定向并转
    # HLS（见 functions/p/[[path]].js huyaFlvToHls），分片经
    # 代理改写。两条解析线置顶互为备选，PINNED 豁免测速剔除，
    # 每日 04:00 自动更新保持。2027-01-02 卡顿优化：虎牙列表仅
    # 3 个 2 秒分片、单连接吞吐低于码率，代理已加分片并行预取
    # 缓存 + 解析结果 25 秒缓存（见 prefetchSegments）。
    "功夫电影": [
        "https://live.metshop.top/huya/11352941",
        "https://live.ottiptv.cc/huya/11352941",
    ],
    # 林正英电影（2027-01-02 不能播放修复）：全部上游仅虎牙 11342421
    # 房间解析线（myIPTV/zbds/junhong044 同一条 metshop 线；myIPTV
    # IPv6 的直连 m3u8 IP 线海外超时），302 到 al.flv.huya.com 的
    # FLV 流，电视端 ExoPlayer 不支持 FLV 故不能播放（同功夫电影）。
    # 同一签名换 al.hls.huya.com + .m3u8 即 HLS（实测 720p
    # h264+aac、抓帧为林正英电影、分片 200），签名短时过期不能
    # 写死：整频道单独走代理（见 PROXY_CHANNELS），代理现解析
    # FLV 重定向并转 HLS（见 functions/p/[[path]].js huyaFlvToHls）。
    # 两条解析线置顶互为备选，PINNED 豁免测速剔除，每日保持。
    "林正英电影": [
        "https://live.metshop.top/huya/11342421",
        "https://live.ottiptv.cc/huya/11342421",
    ],
    # 北京影视（2027-01-02 不能播放修复，用户称北京电影）：原仅 1 条
    # 移动 IPv6 线，用户本地无 IPv6 路由播不了。全部上游仅另有
    # BRTV影视官方 btime 签名线（已过期 403，已加别名合并、测速
    # 会剔除）；cmsrict 各猜测名均为空占位，107/38 入口未配置
    # 频道。改用国内线置顶：北邮教育网 btv4（iptv-org 收录同系
    # btv1/5/8、btv4 为北京影视）、安徽农大教育网 btv4hd、同
    # PLTV ID 的移动域名线 otttv.bj.chinamobile.com。三线海外
    # 节点均超时无法验证画面，国内宽带可能可播；原 IPv6 线保留
    # 其后，移动 ottrrs 域名线末位备选（见 EXTRA_LINES）。
    "北京影视": [
        "http://ivi.bupt.edu.cn/hls/btv4.m3u8",
        "http://iptv.huuc.edu.cn/hls/btv4hd.m3u8",
        "http://otttv.bj.chinamobile.com/PLTV/88888888/224/3221226433/1.m3u8",
    ],
    # AMC电影台（2027-01-02 不能播放修复）：原仅 1 条台湾 IP 线
    # 61.221.215.25/hls/43，播放列表已 ENDLIST 冻结（仅 5 个分片、
    # Last-Modified 2025-03，同主机其他频道正常、唯 43 号流已结束），
    # 故不能播放。全部上游仅另有 myIPTV IPv4 收录的台湾线
    # 122.117.71.103 转发 61.222.53.250 的 AMC_TS 流（海外节点
    # 超时/空回复，国内宽带可能可播）；cmsrict 各猜测名均为空
    # 占位，jincg99 的 AMC PLUS 线 404 且为另一频道不混用，
    # 4GTV 官方为付费豪华套餐不接解锁线。置顶 myIPTV 线与其
    # 内层直连线先试，冻结线降末位备选（见 EXTRA_LINES）；
    # IP 线经代理被拦（error 1003），故不单独代理。PINNED 豁免
    # 测速剔除，每日 04:00 自动更新保持，上游出现新线自动并入。
    "AMC电影台": [
        "http://122.117.71.103:8559/http/61.222.53.250:8092/upload/115/AMC_TS-1111_1.m3u8",
        "http://61.222.53.250:8092/upload/115/AMC_TS-1111_1.m3u8",
    ],
    # CHC家庭影院（2027-01-02 不能播放修复）：原 4 线全为海外 IP
    # （107/63/198/192 的 chcjt 入口，服务器端 1080p h264+aac、
    # 抓帧台标 CHC家庭影院，但用户本地不能播）。全上游深测：
    # cmsrict 各猜测名均为空占位；国内候选 txiptv 58.19 线与移动
    # PLTV 39.134 线海外节点超时无法验证、国内宽带可能可播，置顶
    # 先试；iptv-org 的 27.41 线（原英文条目）服务器端实测可播、
    # 抓帧台标 CHC家庭影院，但 hevc 720x576+mp2 音频电视端可能
    # 没声音，排第三保画面；38 gslb 线海外后端分片吞吐最快
    # （约 12Mbps、1080p+aac）第四。107 海外线与 huan.tv H265
    # 国内线末位备选（见 EXTRA_LINES）。IP 线经代理被拦/超时，
    # 故不单独代理。PINNED 豁免测速剔除，每日 04:00 保持。
    "CHC家庭影院": [
        "http://58.19.38.162:9901/tsfile/live/1006_1.m3u8?key=txiptv&playlive=1&authid=0",
        "http://39.134.19.153/dbiptv.sn.chinamobile.com/PLTV/88888888/224/3221226462/index.m3u8",
        "http://27.41.251.17:1080/hls/525/index.m3u8",
        "http://38.75.136.137:98/gslb/dsdqpub/chcjt.m3u8?auth=testpub",
    ],
    # 凤凰中文（2027-01-03 不能播放修复）：每日更新后仅剩 txiptv
    # 120.238 线（ffprobe 为 mpeg2video 720x576+mp2，电视端
    # ExoPlayer/MediaCodec 多解不了）+移动 PLTV 备选，用户本地
    # 不能播。全上游候选深测：phenix.php 404、jdshipin/kkitv/
    # kylintv/xiangz/wouu/125.210/txiptv 221.7 均超时或断连，
    # cmsrict 各猜测名均为空占位，107/38 gslb fhzw 入口未配置，
    # ifeng 官方仅 _audio 纯音频线（master 的 tv1/tv2 变体 404）。
    # myIPTV 收录的凤凰官方 fengshows FLV 线（0701pcc72.flv，
    # pcc=中文/pin=资讯/phk=香港）同路径换 .m3u8 即 HLS：
    # 实测 h264 1280x720+aac、播放列表实时、分片吞吐约
    # 2.7~3Mbps（码率约 0.93Mbps），置顶先试；域名版
    # qctv.fengshows.cn 直连 403，故用 IP 主机版。IP 线经代理
    # 被拦，故不单独代理。原 txiptv 线降第二保画面，移动 PLTV
    # 线末位备选（见 EXTRA_LINES）。PINNED 豁免测速剔除，
    # 每日 04:00 自动更新保持。
    "凤凰中文": [
        "http://43.152.224.209/qctv.fengshows.cn/live/0701pcc72.m3u8",
        "http://120.238.84.45:9901/tsfile/live/1007_1.m3u8?key=txiptv&playlive=1&authid=0",
    ],
}
# 备选兜底线（排在实测线之后、豁免测速剔除，总数上限 5）：
# 凤凰的移动 OTT 线（iptv-org 收录）海外测速节点超时被剔，国内宽带可能可播，
# 作末位备选不影响首选；实测线全挂时播放器自动切到它。
EXTRA_LINES = {
    # 星空卫视备选：38 gslb 线时好时坏（aac 但常返回未配置）、
    # txiptv 116 线唯一实测可播但音频 mp2 电视端没声音，末位保画面
    "星空卫视": ["http://38.75.136.137:98/gslb/dsdqpub/xkwshd.m3u8?auth=testpub",
                 "http://116.77.33.98:44330/tsfile/live/1012_1.m3u8?key=txiptv&playlive=0&authid=0"],
    "凤凰中文": ["http://223.110.245.139/ott.js.chinamobile.com/PLTV/3/224/3221226922/index.m3u8"],
    "凤凰资讯": ["http://223.110.245.167/ott.js.chinamobile.com/PLTV/3/224/3221226923/index.m3u8"],
    "凤凰香港": ["https://epg.pw/stream/5f16dc7fc8aaaed3205516c63e4a8c24bca9dbba1181684244729cf574505b0e.m3u8",
                 "http://223.110.245.136/PLTV/3/224/3221226975/index.m3u8"],
    # 宁夏官方黄河云线：海外 WAF 403，国内宽带可能可播，末位备选
    "宁夏卫视": ["https://hls.ningxiahuangheyun.com/live/nxws1M.m3u8"],
    # 厦门移动 OTT 线：海外测速超时，国内宽带可能可播，末位备选
    "厦门卫视": ["http://223.110.245.159/ott.js.chinamobile.com/PLTV/3/224/3221226996/index.m3u8"],
    # 莲花卫视官方域名线（CDN 现返回 invalid domain 403）、hls123 线
    # （断连）与 skygo 两线（分片 403 地区限制、用户本地置顶实测不能播，
    # 2027-01-02 降位）：末位备选，官方恢复授权后自动可播
    "莲花卫视": ["http://live-hls.macaulotustv.com/lotustv/macaulotustv.m3u8",
                 "http://push.cdn1.hls123.de:8080/streams/8nsrl4s4evv/index.m3u8",
                 "https://cdn4.skygo.mn/live/disk1/Lotus/HLSv3-FTA/Lotus.m3u8",
                 "https://cdn1.skygo.mn/live/disk1/Lotus/HLSv3-FTA/Lotus.m3u8"],
    # 农林卫视备选：chinacert 域名线与 home.wwang 线海外测速超时、
    # 安徽农大教育网线海外 503，国内宽带可能可播，末位备选
    "农林卫视": ["https://live.chinacert.cftest5.cn/cnmg/live/956904896",
                 "http://itv.ahau.edu.cn:81/nlws/sd/live.m3u8",
                 "http://home.wwang.pw:35455/itv/1000000005000266003.m3u8?cdn=ystenlive"],
    # 金鹰卡通移动 OTT 线（iptv-org 收录）：海外测速超时，国内宽带
    # 可能可播，末位备选
    "金鹰卡通": ["http://223.110.245.145/ott.js.chinamobile.com/PLTV/3/224/3221226303/index.m3u8"],
    # 北京卡酷少儿备选：221.120 国内 IP 无扩展名 TS 线与移动域名线
    # （rrs01.hw.gmcc/ottrrs.hl.chinamobile）海外超时，国内宽带
    # 可能可播，末位备选
    "北京卡酷少儿": ["http://221.120.140.115:8000/play/a01f",
                     "http://rrs01.hw.gmcc.net:8088/PLTV/81/224/3221226677/1.m3u8"],
    # 天津卫视移动 OTT 线（iptv-org 收录）：海外测速断连，国内宽带
    # 可能可播，末位备选
    "天津卫视": ["http://223.110.245.155/ott.js.chinamobile.com/PLTV/3/224/3221227382/index.m3u8"],
    # 广西卫视移动 OTT 域名线（BurningC4 收录）：海外测速超时，国内
    # 宽带可能可播，末位备选
    "广西卫视": ["http://ottrrs.hl.chinamobile.com/PLTV/88888888/224/3221226549/index.m3u8"],
    # 新疆卫视移动 PLTV 域名线（BurningC4 收录）：海外测速超时，国内
    # 宽带可能可播，末位备选
    "新疆卫视": ["http://ottrrs.hl.chinamobile.com/PLTV/88888888/224/3221225635/index.m3u8"],
    # 嘉佳卡通 wwang 线（myIPTV IPv6 收录）：海外测速超时，国内宽带
    # 可能可播，末位备选
    "嘉佳卡通": ["http://home.wwang.pw:35455/itv/1000000002000025964.m3u8?cdn=ystenlive"],
    # 哈哈炫动原移动 IPv6 线：本地有 IPv6 路由时可播，末位备选
    "哈哈炫动": ["http://[2409:8087:8:21::18]:6610/otttv.bj.chinamobile.com/PLTV/88888888/224/3221226931/1.m3u8"],
    # 华语影院备选：同 Contentid 移动 IPv4 主机线（海外超时）与原
    # IPv6 线，末位备选（置顶斗鱼解析线见 PINNED_LINES 华语影院）
    "华语影院": ["http://39.134.136.161:6610/000000001000/5000000011000288005/index.m3u8?channel-id=bestzb&Contentid=5000000011000288005&livemode=1&stbId=3",
                 "http://[2409:8087:5e00:24::2d]:6610/000000001000/1/5000000011000288005/index.m3u8?channel-id=bestzb&Contentid=5000000011000288005&livemode=1&stbId=YanG-1989"],
    # 北京影视移动 ottrrs 域名线（同 PLTV ID）：海外超时，国内
    # 宽带可能可播，末位备选
    "北京影视": ["http://ottrrs.hl.chinamobile.com/PLTV/88888888/224/3221226433/index.m3u8"],
    # AMC电影台原冻结线（播放列表 ENDLIST 已结束）：末位备选，
    # 源站若恢复直播自动可播（见 PINNED_LINES AMC电影台）
    "AMC电影台": ["http://61.221.215.25:8800/hls/43/index.m3u8"],
    # CHC家庭影院备选：107 海外线（1080p+aac、抓帧无串台）与
    # huan.tv H265 国内线（海外超时、国内可能可播），末位备选
    "CHC家庭影院": ["http://107.150.60.122/live/chcjt.m3u8",
                    "http://122.228.73.138:2380/hw1live.rxip.sc96655.com.huan.tv/live/jbtygqCHCjtyyH265_4000.m3u8"],
}
# 已证实会串台的入口（2027-01-02 复测曾重定向到 yss 延边卫视流），不再收录
BLOCKED_URLS = {
    "http://198.204.228.26/live/ssws.m3u8",
    # 三沙假线/死线（2027-01-02 深测）：8.138 跳广告 mp4、nn.7x9d 404、
    # livessws.hnntv 404、home.wwang 超时
    "http://8.138.7.223/tv/ssws.m3u8",
    "https://livessws.hnntv.cn/live/ssws_260111hnntv.m3u8",
    # 人间卫视 IP 线 .m3 与同路径 .m3u8 为同一流重复（且 .m3 后缀个别播放器
    # 识别异常、分片吞吐最差），只保留 .m3u8 版作备选
    "http://61.216.67.119:1935/bltvhd/bltv1/chunklist_w1266569526.m3",
    # 山西卫视 264788 两条：重定向到 error_account_pirated.mp4 假线（2027-01-02 实测）
    "https://live.264788.xyz/channel/shanxiweishi?streamid=69e002ac7467d661ff7ad0671ed43f16&livekey=01WgOR41rriMmMkzNsd0UoaxJRwetZdxIvtVk",
    "https://live.264788.xyz/channel/shanxiweishi?streamid=eeb7d60ca6e0db131ea7a092a3cd28d2&livekey=01WgOR41rriMmMkzNsd0UoaxJRwetZdxIvtVk",
    # 山东卫视 bfgd 线：播放列表活、分片主机超时假活（2027-01-02 深测）
    "http://120.76.248.139/live/bfgd/4200000099.m3u8",
    # 东南卫视 bfgd 线：同上假活（2027-01-02 深测分片超时）
    "http://120.76.248.139/live/bfgd/4200000483.m3u8",
    # 厦门卫视死线（2027-01-02 深测）：8.138 线 502、xiaomidadi 超时/断连；
    # 官方 live1b 线置顶后用户本地仍不能播、复测直连/代理均 403，拉黑
    "https://live1b.kxm.xmtv.cn/xmtvbf/tvzb/live.m3u8",
    "http://8.138.7.223/tv/fjtv1.php?id=xmws",
    "http://ip1.xiaomidadi.cn:8004/pull/7PXtTuHrH6KsOblC/hls.m3u8",
    # 广东卫视 bfgd 线：两轮深测均断连假线（2027-01-02）
    "http://120.76.248.139/live/bfgd/4200000092.m3u8",
    # 宁夏卫视 264788 三条：重定向到 error_account_pirated.mp4 假线；
    # bfgd 线一轮通一轮超时假活（2027-01-02 深测）
    "https://live.264788.xyz/channel/ningxiaweishi?streamid=e1236348f815c36a0429357e5b5c5f10&livekey=01WgOR41rriMmMkzNsd0UoaxJRwetZdxIvtVk",
    "https://live.264788.xyz/channel/ningxiaweishi?streamid=551474d02bee1c160e1692e22c45ddba&livekey=01WgOR41rriMmMkzNsd0UoaxJRwetZdxIvtVk",
    "https://live.264788.xyz/channel/ningxiaweishi?streamid=1b2952717a920173e66d4a348f9dcb5c&livekey=01WgOR41rriMmMkzNsd0UoaxJRwetZdxIvtVk",
    "http://120.76.248.139/live/bfgd/4200000118.m3u8",
    # 康巴卫视官方旧域名线：scgctvshow.sctv.com 已无 A 记录死域名（2027-01-02）
    "http://scgctvshow.sctv.com/hdlive/kangba/1.m3u8",
    # 湖北卫视 bfgd 线：播放列表活、分片吞吐实测失败假活（2027-01-02 深测）
    "http://120.76.248.139/live/bfgd/4200000102.m3u8",
    # 海南卫视 bfgd 线：播放列表活、分片主机断连假活（2027-01-02 深测）
    "http://120.76.248.139/live/bfgd/4200000473.m3u8",
    # 莲花卫视 jdshipin 线：返回 invalid domain JSON 假线（2027-01-02 实测）
    "http://php.jdshipin.com:8880/amlh.php",
    # 内蒙古卫视 264788 两条重定向 error_account_pirated.mp4 假线、
    # bfgd 线分片超时假活（2027-01-02 深测）
    "https://live.264788.xyz/channel/neimengguweishi?streamid=81a015dbecf3031d7d847b7a9b059f67&livekey=01WgOR41rriMmMkzNsd0UoaxJRwetZdxIvtVk",
    "https://live.264788.xyz/channel/neimengguweishi?streamid=3e7340acf8869ac1c7dad1bb836dcd35&livekey=01WgOR41rriMmMkzNsd0UoaxJRwetZdxIvtVk",
    "http://120.76.248.139/live/bfgd/4200000110.m3u8",
    # 农林卫视 bfgd 线分片断连假活、咪咕中转线返回违规文本假线
    # （2027-01-02 深测，ffprobe 三轮失败）
    "http://120.76.248.139/live/bfgd/4200000122.m3u8",
    "http://43.143.123.112:8168/migu/migu.php?uid=13600944913&ukey=123456&pid=956904896",
    # 云南卫视 bfgd 线：播放列表活、分片断连假活（2027-01-02 深测）
    "http://120.76.248.139/live/bfgd/4200000482.m3u8",
    # 金鹰卡通 tvbox6 线：返回 HTML 网页假线（2027-01-02 深测）
    "http://tvbox6.icu/tv/mgtv.php?id=287",
    # 星空卫视 8.138 线：302 跳 aad.mp4 广告假线（2027-01-02 实测）
    "http://8.138.7.223/tv/xkws.m3u8",
    # 广西卫视 bfgd 线：播放列表活、分片主机假活模式（2027-01-02）
    "http://120.76.248.139/live/bfgd/4200000116.m3u8",
    # 亚洲影院 bfgd 线：播放列表活、分片主机假活（2027-01-02 深测）
    "http://120.76.248.139/live/bfgd/4200000289.m3u8",
    # 嘉佳卡通 8.138 线：302 跳 add.mp4 广告假线（2027-01-02 实测）
    "http://8.138.7.223/tv/jjkt.m3u8",
}
# 按频道拉黑的串台线模式（URL 含任一子串即对该频道剔除，但对正确频道保留）：
# 山西/陕西拼音与缩写易混，2027-01-02 抓帧看台标核实：cmsrict G_SHANXI-HQ
# 与 snws 流为陕西卫视，sxws 流为山西卫视。上游常把两者互标串台。
CHANNEL_BLOCKED_PATTERNS = {
    "山西卫视": ("G_SHANXI", "snws"),
    "陕西卫视": ("sxws",),
    # 官方 nmtv 该入口抓帧为蒙语频道，与内蒙古卫视节目不一致，防串台
    "内蒙古卫视": ("play1-qk.nmtv.cn/live/1769652018126032",),
    # 莲花 skygo 线播放列表存活但分片 403 地区限制、用户本地不能播：
    # 阻止每日聚合把它当存活候选排到麒麟线前面（末位备选走 EXTRA_LINES，
    # 不经候选采集，不受此拉黑影响）
    "莲花卫视": ("skygo.mn",),
    # 安徽卫视 mp2 音频线（电视端解不了没声音，2027-01-02 ffprobe
    # 实测）：107 与 63 入口音频为 mp2，AAC 线见 PINNED_LINES 安徽卫视
    "安徽卫视": ("107.150.60.122/live/ahwshd", "id=ahwshd"),
    # 吉林卫视 mp2 音频线（电视端解不了没声音，2027-01-02 ffprobe
    # 实测）：63/107/38 的 jlwshd 入口音频均为 mp2，AAC 线见
    # PINNED_LINES 吉林卫视（cmsrict G_JILIN-HQ）
    "吉林卫视": ("jlwshd",),
    # 天津卫视广告线（2027-01-02 用户本地反馈播广告/贴片循环）：
    # 38/107/63 同后端 tjwshd 入口全部剔除，防每日聚合排回前面；
    # 真节目线见 PINNED_LINES 天津卫视（cmsrict+txiptv）
    "天津卫视": ("tjwshd",),
    # 西藏卫视 mp2 音频线（电视端解不了没声音，2027-01-02 ffprobe
    # 实测）：38 与 198 入口音频为 mp2，AAC 线见 PINNED_LINES 西藏卫视
    "西藏卫视": ("38.75.136.137:98/gslb/dsdqpub/xzws", "198.204.228.26/live/xzws"),
    # 山东卫视串台线（2027-01-02 抓帧实测）：222.90 线台标为 BRTV
    # 北京卫视；63 线 id=sdwshd 音频 mp2 电视端没声音。真山东 AAC 线
    # 见 PINNED_LINES 山东卫视（cmsrict/107/38/192）。
    "山东卫视": ("222.90.21.30:9901/hls/26", "id=sdwshd"),
    # 广西卫视广告线（2027-01-02 用户本地反馈播广告）：38/107/173/63/
    # 192/198 同后端 gxwshd 入口全部剔除，防每日聚合排回前面；liangtv
    # 线分片解码乱码疑加密一并剔除。真节目线见 PINNED_LINES 广西卫视
    "广西卫视": ("gxwshd", "hlscdn.liangtv.cn"),
    # 新疆卫视广告线（2027-01-03 用户本地反馈播广告）：198/107/38/63
    # 同后端 xjws 入口全部剔除，防每日聚合排回前面；真节目线见
    # PINNED_LINES 新疆卫视（cmsrict+txiptv）
    "新疆卫视": ("xjws",),
    # 哈哈炫动串台/广告线（2027-01-02 抓帧实测）：cmsrict
    # G_XUANDONG 台标 CCTV-1 综合；061899 tl.php?id=hhxd 为养生
    # 广告节目。防每日聚合把假线排回前面（炫动卡通别名同拉黑）。
    "哈哈炫动": ("G_XUANDONG", "061899"),
    "炫动卡通": ("G_XUANDONG", "061899"),
}
# 频道级单独代理（2027-01-02 用户要求）：直连版 live.txt/live.m3u 中
# 这些频道的播放地址单独改写为 /p/<base64url> 代理地址（分片缓存、
# 防盗链处理，见 functions/p/[[path]].js），其他频道保持直连。
# 莲花卫视首线麒麟线直连卡顿、代理版分片实测 11~13Mbps 且可缓存，
# 故单独走代理。功夫电影/林正英电影为虎牙 FLV 解析线，须经代理
# 现转 HLS 才能在电视端播放（见 PINNED_LINES），整频道单独代理。
# data.json 仍保留原始地址供测速/排查，live-proxy
# 全量代理版不变。每日 04:00 自动更新保持。
PROXY_CHANNELS = {"莲花卫视", "功夫电影", "林正英电影"}

# 单线单独代理：直连版中仅指定频道的指定线路改写为代理地址，
# 其余线路保持直连（IP 线经 Cloudflare 代理会被拦，不能整频道代理）。
# 四川卫视 cmsrict 线直连用户本地不能播，代理实测可播，故单独代理。
# 金鹰卡通 cmsrict 线服务器端直连 200，但用户本地不能播（2027-01-02
# 反馈）；代理播放列表/分片实测 200/206，故首线单独代理，移动 OTT
# IP 备选线保持直连（IP 线经代理 403）。
PROXY_LINES = {
    "四川卫视": {
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_SICHUAN-HQ/G_SICHUAN-HQ.m3u8",
    },
    "金鹰卡通": {
        "http://shangyan-livod-cdn.cmsrict.com/gitv_live/G_JINYING/G_JINYING.m3u8",
    },
    # 嘉佳卡通 gmxw 域名线直连分片极慢，代理播放列表实测 200 且
    # 分片改写正常，故该线单独代理；其余 IP 线保持直连（IP 线经
    # Cloudflare 代理会被拦）。
    "嘉佳卡通": {
        "http://gmxw.7766.org:808/hls/8/index.m3u8",
        # 用户要求首线 txiptv 线单独代理（IP 字面地址经 Cloudflare
        # 代理实测 403/error 1003，按要求设置，播放器失败自动切线）
        "http://120.198.86.186:9901/tsfile/live/1053_1.m3u8?key=txiptv&playlive=1&authid=0",
    },
    # 华语影院斗鱼 3928 房间解析线为 FLV 流，须经代理现解析并转
    # HLS 才能在电视端播放（同功夫电影虎牙套路）；其余 bestzb/
    # 移动 IP 线保持直连（IP 线经 Cloudflare 代理会被拦）。
    "华语影院": {
        "https://live.ottiptv.cc/douyu/3928",
        "http://www.goodiptv.club/douyu/3928",
    },
}

# 陕西广电官网公开直播目录（live.snrtv.com 页面加载的 stream.js）：
# 频道地址以 AES-128-CBC 混淆下发（key/iv 取 sTV/sRadio 前 16 字符，
# 官网播放器同法解码，无登录/付费/DRM），且地址带随机后缀、会整批
# 换名。农林卫视无其他可用公开线，故每日聚合时现解目录刷新官方
# 首线（见 PINNED_LINES 农林卫视说明）；解码失败保留静态兜底地址。
# 纯 Python AES 解密保持零依赖（GitHub Actions 无需额外安装）。
def _aes128_cbc_decrypt(key, iv, data):
    def gf_mul(a, b):
        r = 0
        while b:
            if b & 1:
                r ^= a
            a = ((a << 1) ^ 0x11B) & 0xFF if a & 0x80 else a << 1
            b >>= 1
        return r
    sbox = []
    for i in range(256):
        inv = 0 if i == 0 else next(j for j in range(1, 256) if gf_mul(i, j) == 1)
        s = inv
        for rot in (1, 2, 3, 4):
            s ^= ((inv << rot) | (inv >> (8 - rot))) & 0xFF
        sbox.append((s ^ 0x63) & 0xFF)
    inv_sbox = [0] * 256
    for i, v in enumerate(sbox):
        inv_sbox[v] = i
    # 密钥扩展（AES-128，11 组轮密钥）
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    rcon = 1
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = [sbox[t[1]] ^ rcon, sbox[t[2]], sbox[t[3]], sbox[t[0]]]
            rcon = gf_mul(rcon, 2)
        w.append([w[i - 4][j] ^ t[j] for j in range(4)])
    round_keys = [[b for col in w[r * 4:(r + 1) * 4] for b in col] for r in range(11)]
    def decrypt_block(block):
        s = [block[i] ^ round_keys[10][i] for i in range(16)]
        for rnd in range(9, 0, -1):
            # InvShiftRows + InvSubBytes（状态按列优先：s[col*4+row]）
            s = [inv_sbox[s[((c - r) % 4) * 4 + r]] for c in range(4) for r in range(4)]
            s = [s[i] ^ round_keys[rnd][i] for i in range(16)]
            # InvMixColumns
            out = [0] * 16
            for c in range(4):
                a = s[c * 4:(c + 1) * 4]
                out[c * 4 + 0] = gf_mul(a[0], 14) ^ gf_mul(a[1], 11) ^ gf_mul(a[2], 13) ^ gf_mul(a[3], 9)
                out[c * 4 + 1] = gf_mul(a[0], 9) ^ gf_mul(a[1], 14) ^ gf_mul(a[2], 11) ^ gf_mul(a[3], 13)
                out[c * 4 + 2] = gf_mul(a[0], 13) ^ gf_mul(a[1], 9) ^ gf_mul(a[2], 14) ^ gf_mul(a[3], 11)
                out[c * 4 + 3] = gf_mul(a[0], 11) ^ gf_mul(a[1], 13) ^ gf_mul(a[2], 9) ^ gf_mul(a[3], 14)
            s = out
        s = [inv_sbox[s[((c - r) % 4) * 4 + r]] for c in range(4) for r in range(4)]
        return bytes(s[i] ^ round_keys[0][i] for i in range(16))
    out, prev = b"", iv
    for i in range(0, len(data) - 15, 16):
        block = data[i:i + 16]
        dec = decrypt_block(block)
        out += bytes(dec[j] ^ prev[j] for j in range(16))
        prev = block
    return out

def refresh_snrtv_pinned():
    """现解陕西广电官网直播目录，刷新农林卫视官方首线（失败保留静态兜底）。"""
    try:
        text = fetch("http://toutiao.cnwest.com/static/v1/group/stream.js", timeout=15)
        s_tv = re.search(r'sTV="([^"]+)"', text).group(1)
        s_radio = re.search(r'sRadio="([^"]+)"', text).group(1)
        plain = _aes128_cbc_decrypt(s_tv[:16].encode(), s_radio[:16].encode(),
                                     base64.b64decode(s_tv[16:]))
        directory = json.loads(plain.rstrip(b"\x00").decode("utf-8"))
        url = directory["sxbc"]["nl"]["m3u8"]
        if url.startswith("http") and "snrtv.com" in url:
            PINNED_LINES["农林卫视"] = [url]
            print(f"[官网目录] 农林卫视官方线已刷新：{url}")
    except Exception as e:
        print(f"[官网目录] 农林卫视官方线刷新失败，保留静态兜底：{e}")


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

GEOBLOCK_STATUSES = {403, 451, 426}  # 借鉴 IPTVChecker: 地区限制类状态码
DRM_MARKERS = ("com.widevine.alpha", "playready", "9a04f079-9840-4286-ab92-e65be0885f95",
               "com.apple.streamingkeydelivery", "fairplay", "sample-aes")
AUDIO_CODECS = ("mp4a", "ac-3", "ec-3", "opus", "vorbis", "mp3")
VIDEO_CODECS = ("avc", "hev", "hvc", "vp9", "vp09", "av01", "mp4v")

def analyze_playlist(data):
    """解析 m3u8 内容: DRM 标记 / 纯音频 / 最高分辨率与码率(借鉴 IPTVChecker 判定)。"""
    text = data.decode("utf-8", "ignore")
    low = text.lower()
    info = {"drm": None, "audio_only": False, "max_height": None, "bandwidth_kbps": None}
    if any(m in low for m in DRM_MARKERS):
        info["drm"] = next(m for m in DRM_MARKERS if m in low)
    heights = [int(h) for h in re.findall(r"RESOLUTION=\d+x(\d+)", text)]
    if heights:
        info["max_height"] = max(heights)
    bws = [int(b) for b in re.findall(r"(?:AVERAGE-)?BANDWIDTH=(\d+)", text)]
    if bws:
        info["bandwidth_kbps"] = max(bws) // 1000
    codecs = re.findall(r'CODECS="([^"]+)"', text)
    if codecs and all(any(c.strip().lower().startswith(a) for a in AUDIO_CODECS)
                      and not any(v in c.lower() for v in VIDEO_CODECS)
                      for c in codecs for c in [c]):
        info["audio_only"] = True
    if "#EXT-X-MEDIA:" in text and "TYPE=AUDIO" in text and "#EXT-X-STREAM-INF" not in text:
        info["audio_only"] = True
    return info

def _probe_once(url):
    """轻量探测一条线路，返回 (保留?, 耗时ms或None, 分类, 播放列表信息)。
    分类: alive/dead/geoblocked/drm/fake/slow/audio_only/ipv6-unverified。"""
    start = time.monotonic()
    empty = {}
    try:
        headers = dict(UA)
        headers["Range"] = "bytes=0-16383"
        safe = urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%~")
        req = urllib.request.Request(safe, headers=headers)
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, timeout=CHECK_TIMEOUT, context=ctx) as r:
            status = r.status
            ctype = (r.headers.get_content_type() or "").lower()
            final_url = r.geturl()
            data = b""
            try:
                data = (r.read1(16384) if hasattr(r, 'read1') else r.read(16384)) or b""
            except Exception:
                pass
            ms = (time.monotonic() - start) * 1000
            low = data[:2048].lower()
            path = urllib.parse.urlparse(url).path.lower()
            if b"<html" in low or b"<!doctype" in low:
                return (False, ms, "fake", empty)
            # 重定向终点也要查：264788 山西卫视线重定向到 error_account_pirated.mp4，
            # 原始路径无 .mp4、Range 读到的首包偶尔为空，ftyp 检查会漏放
            final_path = urllib.parse.urlparse(final_url).path.lower()
            if path.endswith(".mp4") or final_path.endswith(".mp4") or data[4:8] == b"ftyp":
                return (False, ms, "fake", empty)  # MP4 点播/错误页伪装直播线
            # FLV 流电视端 ExoPlayer 不支持（凤凰多条 .flv/伪 m3u8 实为 FLV 曾被当活线保留）
            if data[:3] == b"FLV" or "flv" in ctype or path.endswith(".flv"):
                return (False, ms, "fake", empty)
            if ".m3u8" in path and data and b"#EXT" not in data:
                return (False, ms, "fake", empty)
            info = analyze_playlist(data) if b"#EXT" in data else empty
            if "_audio" in path:
                info = dict(info, audio_only=True)  # 如凤凰 ifeng _audio 纯音频线
            # 主播放列表深探：只测主列表首字节会放过子列表握手超时/失效的假活线
            # （凤凰 jdshipin 主列表 0.3s 返回、子列表曾 11s+ 超时，用户端不能播）。
            # 跟随一层变体列表，总耗时计入 ms，子列表失败即判 dead。
            if b"#EXT-X-STREAM-INF" in data and status in (200, 206):
                variants = [l.strip() for l in data.decode("utf-8", "ignore").splitlines()
                            if l.strip() and not l.startswith("#")]
                if variants:
                    sub = urllib.parse.urljoin(final_url, variants[-1])
                    sub_req = urllib.request.Request(
                        urllib.parse.quote(sub, safe=":/?#[]@!$&'()*+,;=%~"), headers=headers)
                    try:
                        with urllib.request.urlopen(sub_req, timeout=CHECK_TIMEOUT, context=ctx) as sr:
                            sdata = sr.read(16384) or b""
                        ms = (time.monotonic() - start) * 1000
                        if sr.status not in (200, 206) or b"#EXT" not in sdata:
                            return (False, ms, "dead", info)
                        if sdata[:3] == b"FLV":
                            return (False, ms, "fake", info)
                    except Exception:
                        ms = (time.monotonic() - start) * 1000
                        return (False, ms, "dead", info)
            if info.get("drm"):
                return (False, ms, "drm", info)  # DRM 加密流普通播放器播不了
            if status in (200, 206):
                if ms > CHECK_SLOW_MS:
                    return (False, ms, "slow", info)
                if info.get("audio_only"):
                    return (True, ms, "audio_only", info)  # 保留但排最后并标记
                return (True, ms, "alive", info)
            if status in GEOBLOCK_STATUSES:
                return (False, ms, "geoblocked", info)
            return (False, ms, "dead", info)
    except urllib.error.HTTPError as e:
        ms = (time.monotonic() - start) * 1000
        if is_ipv6_url(url):
            return (True, None, "ipv6-unverified", empty)
        if e.code in GEOBLOCK_STATUSES:
            return (False, ms, "geoblocked", empty)
        return (False, ms, "dead", empty)
    except Exception as e:
        ms = (time.monotonic() - start) * 1000
        if is_ipv6_url(url):
            return (True, None, "ipv6-unverified", empty)
        return (False, ms, "dead", empty)


def probe(url):
    keep, ms, cat, info = _probe_once(url)
    if not keep and cat == "dead":
        keep2, ms2, cat2, info2 = _probe_once(url)
        if keep2:
            return keep2, ms2, cat2, info2
    return keep, ms, cat, info

def segment_mbps(url):
    """卫视线分片吞吐实测：拉播放列表后 Range 下载末分片至多 512KB，返回 Mbps。
    首字节快但分片吞吐低（如 txiptv 576p 线 0.1Mbps）是卡顿主因，仅靠首字节测不出。"""
    import http.client
    ctx = ssl.create_default_context()
    try:
        cur = url
        for _ in range(2):  # 主列表 -> 子列表 至多跟一层
            req = urllib.request.Request(urllib.parse.quote(cur, safe=":/?#[]@!$&'()*+,;=%~"), headers=UA)
            with urllib.request.urlopen(req, timeout=6, context=ctx) as r:
                final, raw = r.geturl(), r.read(65536)
            lines = [l.strip() for l in raw.decode("utf-8", "ignore").splitlines() if l.strip()]
            segs = [l for l in lines if not l.startswith("#")]
            if not segs:
                return None
            nxt = urllib.parse.urljoin(final, segs[-1])
            if ".m3u8" in nxt.split("?")[0]:
                cur = nxt
                continue
            t0, got = time.monotonic(), 0
            req = urllib.request.Request(nxt, headers={**UA, "Range": "bytes=0-524287"})
            with urllib.request.urlopen(req, timeout=6, context=ctx) as r:
                while got < 524288 and time.monotonic() - t0 < 6:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    got += len(chunk)
            dt = time.monotonic() - t0
            return round(got * 8 / dt / 1e6, 2) if dt > 0 and got else None
    except http.client.IncompleteRead:
        return None
    except Exception:
        return None

def check_channels(channels):
    """并发测速：剔除失效/慢线路，同频道按耗时升序（未验证 IPv6 最后），每频道最多 4 条。"""
    urls = [u for ch in channels.values() for u in ch["urls"]]
    print(f"[测速] 共 {len(urls)} 条线路，并发 {CHECK_WORKERS}，超时 {CHECK_TIMEOUT}s，慢阈值 {CHECK_SLOW_MS:.0f}ms ...")
    t0 = time.monotonic()
    results = {}
    with ThreadPoolExecutor(max_workers=CHECK_WORKERS) as ex:
        for url, res in zip(urls, ex.map(probe, urls)):
            results[url] = res
    # 卫视专属优选（四川卫视卡顿优化）：首轮存活线二次复测 + 分片吞吐实测。
    # 首字节快不等于不卡：4K 线码率高、个别线分片吞吐只有 0.1Mbps，都会卡顿。
    sat_urls = [u for ch in channels.values() if ch.get("group") == "卫视"
                for u in ch["urls"] if results[u][0] and results[u][1] is not None]
    sat_retest, sat_mbps = {}, {}
    if sat_urls:
        print(f"[卫视优选] {len(sat_urls)} 条存活线二次复测 + 分片吞吐 ...")
        with ThreadPoolExecutor(max_workers=30) as ex:
            for url, res in zip(sat_urls, ex.map(_probe_once, sat_urls)):
                sat_retest[url] = res
        # 分片吞吐并发须低：30 并发会自相拥堵把所有线测成低吞吐（实测教训）
        with ThreadPoolExecutor(max_workers=8) as ex:
            for url, mbps in zip(sat_urls, ex.map(segment_mbps, sat_urls)):
                sat_mbps[url] = mbps
    kept_ms, unverified, removed = [], 0, 0
    categories = {}
    for ch in channels.values():
        scored = []
        for u in ch["urls"]:
            keep, ms, cat, info = results[u]
            categories[cat] = categories.get(cat, 0) + 1
            if keep and ch.get("group") == "卫视" and u in sat_retest:
                keep2, ms2, cat2, _ = sat_retest[u]
                if not keep2:
                    keep = False  # 二次复测失败 = 不稳定线，剔除（如 264788 4K 线时好时坏）
                elif ms2 is not None:
                    ms = max(ms, ms2)  # 两轮取慢者排序，防单轮偶然快
            if keep:
                # 纯音频排最后（广播类频道除外不特别处理，仅排序靠后）
                penalty = 1e9 if cat == "audio_only" else 0
                if ch.get("group") == "卫视" and ms is not None:
                    mbps = sat_mbps.get(u)
                    if mbps is not None:
                        # 吞吐惩罚与缺口成正比：全线低吞吐时仍优先相对高者
                        penalty += max(0.0, 3.0 - mbps) * 3000
                    if "4k" in u.lower() or "8k" in u.lower():
                        penalty += 1500  # 4K 高码率老盒子易卡，有 1080 线时优先 1080
                    host = urllib.parse.urlparse(u).hostname or ""
                    if not re.match(r"^\d+\.\d+\.\d+\.\d+$", host) and ":" not in host:
                        penalty -= 100  # 域名线小幅优先（便于代理、防 IP 变更）
                scored.append(((ms if ms is not None else float("inf")) + penalty, u,
                               {**info, "_ms": ms, "_mbps": sat_mbps.get(u)}))
                if ms is None:
                    unverified += 1
                else:
                    kept_ms.append(ms)
            else:
                removed += 1
        scored.sort(key=lambda x: x[0])
        if ch.get("group") == "卫视":
            verified = [x for x in scored if x[0] != float("inf")]
            if verified:
                scored = verified  # 有实测可播线时剔除 IPv6 未验证线
            fast = [x for x in scored if x[0] <= 2500]
            if len(fast) >= 2:
                scored = fast  # 有足够快线时剔除首字节>2.5s 慢线
        # 有视频线时剔除纯音频线（电视频道只出声等于不能看，如凤凰 ifeng _audio）
        if any(x[0] < 1e9 for x in scored):
            scored = [x for x in scored if x[0] < 1e9]
        # 异构选线：先按速度挑不同主机的线，再补齐，避免 4 条全是同一后端同挂
        picked, seen_hosts = [], set()
        for x in scored:
            host = urllib.parse.urlparse(x[1]).hostname or ""
            if host not in seen_hosts:
                picked.append(x); seen_hosts.add(host)
            if len(picked) >= 4:
                break
        if len(picked) < 4:
            for x in scored:
                if x not in picked:
                    picked.append(x)
                if len(picked) >= 4:
                    break
        scored = sorted(picked[:4], key=lambda x: x[0])
        ch["urls"] = [u for _, u, _ in scored[:4]]
        ch["latency_ms"] = [None if i.get("_ms") is None else round(i["_ms"]) for _, _, i in scored[:4]]
        if ch.get("group") == "卫视":
            ch["segment_mbps"] = [i.get("_mbps") for _, _, i in scored[:4]]
        heights = [i["max_height"] for _, _, i in scored[:4] if i.get("max_height")]
        bws = [i["bandwidth_kbps"] for _, _, i in scored[:4] if i.get("bandwidth_kbps")]
        flags = []
        if any(i.get("audio_only") for _, _, i in scored[:4]):
            flags.append("audio_only")
        if re.search(r"高清|超清|蓝光|FHD|UHD|4K|1080", ch["name"], re.I) and heights and max(heights) < 720:
            flags.append("hd_mismatch")  # 名称标高清但播放列表最高不足720p
        ch["quality"] = {"max_height": max(heights) if heights else None,
                         "bandwidth_kbps": max(bws) if bws else None, "flags": flags}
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
        "categories": categories,
        "note": "服务器节点测速过滤：失效/地区限制(403等)/DRM加密/假线(网页mp4)与首字节过慢线路已剔除，同频道快线在前，纯音频排后；IPv6 线路测速节点无法验证时保留排后。测速结果与本地宽带可能有差异。",
    }
    print(f"[测速] 完成：剔除 {removed} 条，IPv6 未验证保留 {unverified} 条，"
          f"保留线路中位响应 {info['median_ms']}ms，耗时 {elapsed:.1f}s，分类 {categories}")
    return info

FFPROBE_SAMPLE = int(os.environ.get("FFPROBE_SAMPLE", "12"))

def ffprobe_sample(channels):
    """抽样 ffprobe 实测画质（限卫视/央视首线，借鉴 IPTVChecker 的 ffmpeg 实测）。
    无 ffprobe（如部分 Actions 环境）自动跳过；并发6、单条超时6s，时长可控。"""
    if not FFPROBE_SAMPLE or not shutil.which("ffprobe"):
        return {"enabled": False, "note": "ffprobe 不可用或 FFPROBE_SAMPLE=0，跳过实测画质抽样。"}
    targets = [c for c in channels.values() if c.get("group") in ("卫视", "央视") and c["urls"]][:FFPROBE_SAMPLE]
    def one(ch):
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "quiet", "-select_streams", "v:0",
                 "-show_entries", "stream=codec_name,width,height",
                 "-of", "json", "-rw_timeout", "5000000", ch["urls"][0]],
                capture_output=True, text=True, timeout=8)
            st = (json.loads(out.stdout or "{}").get("streams") or [{}])[0]
            return ch["name"], st
        except Exception:
            return ch["name"], {}
    probed = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        for name, st in ex.map(one, targets):
            if st.get("height"):
                probed[name] = {"codec": st.get("codec_name"), "width": st.get("width"), "height": st.get("height")}
    for ch in channels.values():
        if ch["name"] in probed:
            ch.setdefault("quality", {"max_height": None, "bandwidth_kbps": None, "flags": []})
            ch["quality"]["probe"] = probed[ch["name"]]
            if re.search(r"高清|超清|蓝光|FHD|UHD|4K|1080", ch["name"], re.I) and probed[ch["name"]]["height"] < 720 \
               and "hd_mismatch" not in ch["quality"]["flags"]:
                ch["quality"]["flags"].append("hd_mismatch")
    print(f"[ffprobe] 抽样 {len(targets)} 个卫视/央视，实测到画质 {len(probed)} 个")
    return {"enabled": True, "sampled": len(targets), "probed": len(probed),
            "results": probed, "note": "卫视/央视首线抽样 ffprobe 实测分辨率/编码。"}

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
            if not name or u in seen_url or u in BLOCKED_URLS or len(name) > 40:
                continue
            if re.search(r"付费|VIP|破解|盗版|成人|18\+", name + hint, re.I):
                continue
            if name.startswith("http") or "://" in name:
                continue
            # 央视只收录 1~17 套中文（见 cctv_canonical）：变体合并为
            # 规范名共享候选池，CGTN/海外版/付费数字频道整条剔除，
            # URL 套号与频道套号不一致的串台线一并剔除
            cctv_name = cctv_canonical(name)
            if cctv_name is False:
                continue
            if cctv_name:
                if cctv_url_mismatch(cctv_name, u):
                    continue
                name = cctv_name
            elif name.strip() == "梨园频道":
                name = "梨园"
            # 别名归一（凤凰等）：去掉分辨率后缀后查表合并同一频道
            alias_key = re.sub(r"\s*\((?:720|576|1080)p\)\s*$", "", name.strip())
            if alias_key in CHANNEL_ALIASES:
                name = CHANNEL_ALIASES[alias_key]
            # 串台线按频道拉黑（山西/陕西互标，见 CHANNEL_BLOCKED_PATTERNS）
            base_name = re.sub(r"(高清|超清|蓝光|HD|4K|频道)+$", "", alias_key)
            # 整频道删除（见 DROP_CHANNELS）：含高清等后缀变体一并剔除
            if base_name in DROP_CHANNELS or name.strip() in DROP_CHANNELS:
                continue
            if any(p in u for p in CHANNEL_BLOCKED_PATTERNS.get(base_name, ())):
                continue
            group = classify(name, hint)
            if group in DROP_GROUPS:
                continue
            seen_url.add(u)
            key = norm(name) or name
            if key not in channels:
                channels[key] = {"name": name.strip(), "group": group, "urls": []}
            # 卫视候选池 30：前排源失效线多，14 会把后排源的快线挤在池外（四川卫视实测）
            # 央视候选池 24：1~17 套变体合并后候选多，默认 6 会把后排源好线挤在池外
            cap = 24 if name.strip() in WIDE_CAP_NAMES else (30 if group == "卫视" else (24 if group == "央视" else (6 if CHECK else 4)))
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
        channels = OrderedDict((k, v) for k, v in channels.items() if v["group"] not in DROP_GROUPS)
    # 专属优选线置顶（豁免测速剔除，见 PINNED_LINES 说明）
    refresh_snrtv_pinned()  # 农林卫视官方地址整批换名，每日现解官网目录
    for pin_name, pin_urls in PINNED_LINES.items():
        key = norm(pin_name) or pin_name
        if key not in channels:
            channels[key] = {"name": pin_name, "group": classify(pin_name, ""), "urls": []}
        ch = channels[key]
        rest = [u for u in ch["urls"] if u not in pin_urls]
        rest_lat = [ms for u, ms in zip(ch["urls"], ch.get("latency_ms", [])) if u not in pin_urls]
        ch["urls"] = (pin_urls + rest)[:4]
        ch["latency_ms"] = ([None] * len(pin_urls) + rest_lat)[:4]
    # 备选兜底线追加（见 EXTRA_LINES 说明）
    for extra_name, extra_urls in EXTRA_LINES.items():
        key = norm(extra_name) or extra_name
        if key not in channels:
            channels[key] = {"name": extra_name, "group": classify(extra_name, ""), "urls": [], "latency_ms": []}
        ch = channels[key]
        for u in extra_urls:
            if u not in ch["urls"] and len(ch["urls"]) < 6:
                ch["urls"].append(u)
                ch.setdefault("latency_ms", []).append(None)
    # 整频道删除兜底：置顶/备选注入后仍移除（见 DROP_CHANNELS）；
    # 央视兜底：置顶/备选注入的非 1~17 套央视条目同样移除
    channels = OrderedDict((k, v) for k, v in channels.items()
                           if v["name"] not in DROP_CHANNELS
                           and cctv_canonical(v["name"]) is not False)
    check_info["ffprobe"] = ffprobe_sample(channels) if CHECK else {"enabled": False}
    check_info["before_channels"] = pre_channels
    check_info["before_lines"] = pre_lines

    groups = OrderedDict((g, []) for g in GROUP_ORDER)
    for ch in channels.values():
        groups.setdefault(ch["group"], []).append(ch)
    # 央视组按套号排序（1,2,...,5,5+,6,...,17），其余组按频道名
    groups = OrderedDict((g, sorted(v, key=lambda c: (CCTV_ORDER.get(c["name"], 99), c["name"])
                                     if g == "央视" else c["name"]))
                          for g, v in groups.items() if v)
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
                    # 频道级单独代理（见 PROXY_CHANNELS）
                    out_u = proxy_url(u) if c["name"] in PROXY_CHANNELS or u in PROXY_LINES.get(c["name"], ()) else u
                    f.write(f'#EXTINF:-1 group-title="{g}",{c["name"]}{suffix}\n{out_u}\n')
    with open(SITE / "live.txt", "w", encoding="utf-8") as f:
        for g, chs in groups.items():
            f.write(f"{g},#genre#\n")
            for c in chs:
                for u in c["urls"]:
                    out_u = proxy_url(u) if c["name"] in PROXY_CHANNELS or u in PROXY_LINES.get(c["name"], ()) else u
                    f.write(f'{c["name"]},{out_u}\n')
    write_proxy_files(groups)
    data = {"updated": now, "total_channels": total, "total_lines": lines, "check": check_info,
            "groups": {g: len(v) for g, v in groups.items()},
            "sources": [{"name": a, "url": b, "parsed": c, "note": d} for a, b, c, d in report],
            "channels": [{"name": c["name"], "group": g, "urls": c["urls"],
                          "latency_ms": c.get("latency_ms", []),
                          "segment_mbps": c.get("segment_mbps", []),
                          "quality": c.get("quality", {})}
                         for g, chs in groups.items() for c in chs]}
    (SITE / "data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (SITE / "index.html").write_text(render_html(data), encoding="utf-8")
    write_vod_files()
    print(f"\n完成：{total} 个频道 / {lines} 条线路 / {len(groups)} 个分组，更新于 {now}")
    for g, v in groups.items():
        print(f"  {g}: {len(v)}")
    return 0

PROXY_BASE = "https://iptv-aggregator.pages.dev/p/"

def proxy_url(u):
    return PROXY_BASE + base64.urlsafe_b64encode(u.encode()).decode().rstrip("=")

def write_proxy_files(groups):
    """代理版订阅 live-proxy.txt/live-proxy.m3u：播放地址经 /p/<base64url> 代理
    （Range 透传、m3u8 广告过滤、分片缓存、防盗链，见 functions/p/[[path]].js）。
    默认 live.txt/live.m3u 保持直连，避免全量代理的带宽/延迟与单点风险。"""
    def ordered(urls):
        # Cloudflare fetch 不能直连 IP 字面地址（error 1003），代理版域名线路排前优先试
        def is_ip(u):
            h = urllib.parse.urlparse(u).hostname or ""
            return bool(re.match(r"^\d+\.\d+\.\d+\.\d+$", h)) or ":" in h
        return sorted(urls, key=is_ip)
    with open(SITE / "live-proxy.m3u", "w", encoding="utf-8") as f:
        f.write('#EXTM3U x-tvg-url="https://iptv-org.github.io/epg/guides/cn.xml"\n')
        for g, chs in groups.items():
            for c in chs:
                for i, u in enumerate(ordered(c["urls"])):
                    suffix = "" if i == 0 else f" 线路{i+1}"
                    f.write(f'#EXTINF:-1 group-title="{g}",{c["name"]}{suffix}\n{proxy_url(u)}\n')
    with open(SITE / "live-proxy.txt", "w", encoding="utf-8") as f:
        for g, chs in groups.items():
            f.write(f"{g},#genre#\n")
            for c in chs:
                for u in ordered(c["urls"]):
                    f.write(f'{c["name"]},{proxy_url(u)}\n')
    print("代理版订阅已写：site/live-proxy.txt、site/live-proxy.m3u")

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
        }, {
            "name": "直播(代理)", "type": 0, "url": f"{base_url}/live-proxy.txt",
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
