// 影视源点播接口（MacCMS/苹果CMS 兼容格式，TVBox/影视仓 type=1 站点）
// 数据源：Internet Archive (archive.org) 公开条目——公有领域经典电影、默片、
// 开放授权动画与纪录片（Prelinger 等馆藏），播放地址为 archive.org 官方直链。
// 不接盗版采集站、不抓付费/加密内容。版权归原权利方，条目页见 archive.org/details/<id>。
// 自有影片：在仓库根目录 custom.json 添加（格式见 README），每日聚合会同步到 /custom.json。

const PAGE_SIZE = 20;
const UA = { "User-Agent": "iptv-aggregator-vod (personal use)" };

const CATEGORIES = [
  { type_id: 1, type_name: "经典电影", q: "collection:feature_films AND mediatype:movies" },
  { type_id: 2, type_name: "喜剧", q: "collection:feature_films AND mediatype:movies AND subject:comedy" },
  { type_id: 3, type_name: "恐怖悬疑", q: "collection:feature_films AND mediatype:movies AND subject:horror" },
  { type_id: 4, type_name: "科幻", q: 'collection:feature_films AND mediatype:movies AND (subject:"science fiction" OR subject:sci-fi)' },
  { type_id: 5, type_name: "西部", q: "collection:feature_films AND mediatype:movies AND subject:western" },
  { type_id: 6, type_name: "犯罪黑色", q: 'collection:feature_films AND mediatype:movies AND (subject:"film noir" OR subject:crime)' },
  { type_id: 7, type_name: "默片经典", q: "collection:silent_films AND mediatype:movies" },
  { type_id: 8, type_name: "动画", q: "collection:animationandcartoons AND mediatype:movies" },
  { type_id: 9, type_name: "纪录片", q: "collection:prelinger AND mediatype:movies" },
  { type_id: 10, type_name: "经典剧集", q: "collection:classic_tv AND mediatype:movies" },
  { type_id: 99, type_name: "我的收藏", q: null }, // custom.json 自有影片
];
const SEARCH_SCOPE =
  "(collection:feature_films OR collection:silent_films OR collection:prelinger OR collection:animationandcartoons OR collection:classic_tv) AND mediatype:movies";

function json(data, maxAge = 3600) {
  return new Response(JSON.stringify(data), {
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": `public, max-age=${maxAge}`,
      "Access-Control-Allow-Origin": "*",
    },
  });
}

function base(code = 1, msg = "数据列表") {
  return { code, msg, page: 1, pagecount: 1, limit: String(PAGE_SIZE), total: 0, list: [], class: [] };
}

async function archiveSearch(q, page) {
  const p = new URLSearchParams();
  p.set("q", q);
  for (const f of ["identifier", "title", "year", "description", "creator", "downloads", "subject"]) p.append("fl[]", f);
  p.append("sort[]", "downloads desc");
  p.set("rows", String(PAGE_SIZE));
  p.set("page", String(page));
  p.set("output", "json");
  const r = await fetch(`https://archive.org/advancedsearch.php?${p}`, {
    headers: UA,
    cf: { cacheTtl: 3600, cacheEverything: true },
  });
  if (!r.ok) throw new Error(`archive search ${r.status}`);
  const d = await r.json();
  return d.response || { numFound: 0, docs: [] };
}

function cleanText(v, max = 300) {
  const s = Array.isArray(v) ? v.join("、") : String(v || "");
  return s.replace(/<[^>]+>/g, "").replace(/\s+/g, " ").trim().slice(0, max);
}

function docToVod(doc, typeName) {
  const id = doc.identifier;
  const year = doc.year ? String(doc.year).slice(0, 4) : "";
  return {
    vod_id: id,
    vod_name: cleanText(doc.title || id, 120),
    type_id: 0,
    type_name: typeName || "",
    vod_en: id,
    vod_time: "",
    vod_remarks: year ? `${year}年` : "经典",
    vod_play_from: "archive",
    vod_play_url: "",
    vod_pic: `https://archive.org/services/img/${encodeURIComponent(id)}`,
    vod_actor: cleanText(doc.creator, 120),
    vod_director: "",
    vod_content: cleanText(doc.description, 500),
    vod_year: year,
    vod_area: "美国",
    vod_lang: "英语",
    vod_score: "0.0",
  };
}

async function loadCustom(origin) {
  try {
    const r = await fetch(`${origin}/custom.json`, { cf: { cacheTtl: 300, cacheEverything: true } });
    if (!r.ok) return [];
    const arr = await r.json();
    return Array.isArray(arr) ? arr.filter((x) => x && x.enabled !== false && x.name && x.url) : [];
  } catch {
    return [];
  }
}

function customToVod(item, i) {
  return {
    vod_id: `custom-${i}`,
    vod_name: item.name,
    type_id: 99,
    type_name: item.category || "我的收藏",
    vod_en: "",
    vod_time: "",
    vod_remarks: item.remarks || "自有",
    vod_play_from: "自有源",
    vod_play_url: `正片$${item.url}`,
    vod_pic: item.pic || "",
    vod_actor: item.actor || "",
    vod_director: item.director || "",
    vod_content: item.content || "",
    vod_year: item.year ? String(item.year) : "",
    vod_area: item.area || "",
    vod_lang: item.lang || "",
    vod_score: "0.0",
  };
}

// 从 archive 条目文件里挑 mp4：非 512kb 版作高清，512kb 版作流畅
function pickPlayUrls(identifier, files) {
  const mp4 = (files || []).filter((f) => /\.mp4$/i.test(f.name || ""));
  const size = (f) => Number(f.size || 0);
  const is512 = (f) => /512kb/i.test(f.name);
  const hd = mp4.filter((f) => !is512(f)).sort((a, b) => size(b) - size(a));
  const sd = mp4.filter(is512).sort((a, b) => size(b) - size(a));
  const url = (f) => `https://archive.org/download/${encodeURIComponent(identifier)}/${f.name.split("/").map(encodeURIComponent).join("/")}`;
  const from = [];
  const urls = [];
  if (hd.length) { from.push("archive高清"); urls.push(`正片$${url(hd[0])}`); }
  if (sd.length) { from.push("archive流畅"); urls.push(`正片$${url(sd[0])}`); }
  if (!from.length) {
    const other = (files || []).filter((f) => /\.(m4v|webm|ogv)$/i.test(f.name || "")).sort((a, b) => size(b) - size(a));
    if (other.length) { from.push("archive"); urls.push(`正片$${url(other[0])}`); }
  }
  return { from: from.join("$$$"), url: urls.join("$$$") };
}

async function detailOne(id, origin) {
  if (id.startsWith("custom-")) {
    const items = await loadCustom(origin);
    const i = Number(id.slice(7));
    return items[i] ? customToVod(items[i], i) : null;
  }
  const r = await fetch(`https://archive.org/metadata/${encodeURIComponent(id)}`, {
    headers: UA,
    cf: { cacheTtl: 86400, cacheEverything: true },
  });
  if (!r.ok) return null;
  const d = await r.json();
  const m = d.metadata || {};
  if (!m.identifier) return null;
  const vod = docToVod(
    { identifier: m.identifier, title: m.title, year: m.year || (m.date || "").slice(0, 4), description: m.description, creator: m.creator },
    ""
  );
  const play = pickPlayUrls(m.identifier, d.files);
  vod.vod_play_from = play.from || "archive";
  vod.vod_play_url = play.url;
  vod.vod_content = (vod.vod_content || "") + `\n来源：Internet Archive 公开条目 https://archive.org/details/${m.identifier}（公有领域/开放授权，版权归原权利方）`;
  return vod;
}

export async function onRequest(context) {
  const url = new URL(context.request.url);
  const ac = url.searchParams.get("ac") || "list";
  const pg = Math.max(1, parseInt(url.searchParams.get("pg") || "1", 10) || 1);
  const t = parseInt(url.searchParams.get("t") || "0", 10) || 0;
  const wd = (url.searchParams.get("wd") || "").trim();
  const ids = (url.searchParams.get("ids") || "").trim();
  const origin = url.origin;

  try {
    // 详情：ac=detail&ids=id1,id2
    if (ids) {
      const list = [];
      for (const id of ids.split(",").map((s) => s.trim()).filter(Boolean).slice(0, 10)) {
        const v = await detailOne(id, origin);
        if (v) list.push(v);
      }
      const out = base(1, "详情");
      out.total = list.length;
      out.list = list;
      return json(out, 3600);
    }

    // 搜索：wd=关键词（ac=videolist 或 ac=detail 均可）
    if (wd) {
      const custom = await loadCustom(origin);
      const hits = custom
        .map((item, i) => customToVod(item, i))
        .filter((v) => v.vod_name.toLowerCase().includes(wd.toLowerCase()));
      const q = `(${SEARCH_SCOPE}) AND (title:(${wd}) OR ${wd})`;
      const res = await archiveSearch(q, pg);
      const out = base(1, "搜索结果");
      out.page = pg;
      out.total = res.numFound + hits.length;
      out.pagecount = Math.max(1, Math.ceil(res.numFound / PAGE_SIZE));
      out.list = (pg === 1 ? hits : []).concat(res.docs.map((d) => docToVod(d, "")));
      out.class = CATEGORIES.map(({ type_id, type_name }) => ({ type_id, type_name }));
      return json(out, 1800);
    }

    // 分类列表：ac=videolist&t=分类id&pg=页码
    if (ac === "videolist" && t) {
      const cat = CATEGORIES.find((c) => c.type_id === t);
      if (!cat) return json(base(0, "分类不存在"));
      const out = base(1, "数据列表");
      out.page = pg;
      if (cat.type_id === 99) {
        const custom = await loadCustom(origin);
        out.total = custom.length;
        out.pagecount = Math.max(1, Math.ceil(custom.length / PAGE_SIZE));
        out.list = custom.slice((pg - 1) * PAGE_SIZE, pg * PAGE_SIZE).map((item, i) => customToVod(item, (pg - 1) * PAGE_SIZE + i));
      } else {
        const res = await archiveSearch(cat.q, pg);
        out.total = res.numFound;
        out.pagecount = Math.max(1, Math.ceil(res.numFound / PAGE_SIZE));
        out.list = res.docs.map((d) => docToVod(d, cat.type_name));
      }
      out.class = CATEGORIES.map(({ type_id, type_name }) => ({ type_id, type_name }));
      return json(out, 3600);
    }

    // 首页：ac=list 返回分类 + 经典电影第一页
    const res = await archiveSearch(CATEGORIES[0].q, pg);
    const out = base(1, "数据列表");
    out.page = pg;
    out.total = res.numFound;
    out.pagecount = Math.max(1, Math.ceil(res.numFound / PAGE_SIZE));
    out.list = res.docs.map((d) => docToVod(d, CATEGORIES[0].type_name));
    out.class = CATEGORIES.map(({ type_id, type_name }) => ({ type_id, type_name }));
    out.filters = {};
    return json(out, 3600);
  } catch (e) {
    const out = base(0, `接口错误: ${e.message || e}`);
    return json(out, 60);
  }
}
