// 播放地址代理：/p/<base64url(目标URL)>
// 功能：Range 透传（拖动）、m3u8 分片/子列表地址改写为代理地址、广告分片保守过滤、
//       ts/m4s 分片 Cache API 缓存、防盗链（补 UA/Referer，403 时换组合重试）、CORS。
// 安全：仅 http/https，拒绝内网/回环/链路本地/云元数据地址（防 SSRF），重定向逐跳校验。
const PLAYER_UA =
  "Mozilla/5.0 (Linux; Android 11; TV) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36 ExoPlayer";
const BROWSER_UA =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36";

function b64urlDecode(s) {
  s = s.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4) s += "=";
  const bin = atob(s);
  const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}
export function b64urlEncode(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = "";
  bytes.forEach((b) => (bin += String.fromCharCode(b)));
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function isPrivateHost(hostname) {
  const h = hostname.toLowerCase().replace(/^\[|\]$/g, "");
  if (h === "localhost" || h.endsWith(".local") || h.endsWith(".internal") || h.endsWith(".lan"))
    return true;
  if (h === "metadata.google.internal" || h === "metadata") return true;
  // IPv4 字面地址
  const m = h.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
  if (m) {
    const [a, b] = [Number(m[1]), Number(m[2])];
    if (a === 0 || a === 10 || a === 127) return true;
    if (a === 169 && b === 254) return true; // 链路本地/云元数据 169.254.169.254
    if (a === 172 && b >= 16 && b <= 31) return true;
    if (a === 192 && b === 168) return true;
    if (a === 100 && b >= 64 && b <= 127) return true; // CGNAT
    if (a >= 224) return true; // 组播/保留
    return false;
  }
  // IPv6 字面地址：回环/链路本地/唯一本地/未指定
  if (h.includes(":")) {
    if (h === "::1" || h === "::") return true;
    if (/^fe[89ab]/.test(h) || /^f[cd]/.test(h)) return true;
    if (h.startsWith("::ffff:")) return isPrivateHost(h.slice(7));
  }
  return false;
}

function validateTarget(raw) {
  let u;
  try {
    u = new URL(raw);
  } catch {
    return null;
  }
  if (u.protocol !== "http:" && u.protocol !== "https:") return null;
  if (isPrivateHost(u.hostname)) return null;
  return u;
}

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
  "Access-Control-Allow-Headers": "Range, If-Range, If-None-Match, If-Modified-Since",
  "Access-Control-Expose-Headers":
    "Content-Length, Content-Range, Accept-Ranges, Content-Type, X-Cache, X-Proxy-Ad-Filtered",
};

function isPlaylist(url, contentType) {
  if (/\.m3u8?($|\?)/i.test(url.pathname + url.search)) return true;
  return /mpegurl|application\/x-mpegurl/i.test(contentType || "");
}
function isSegment(url, contentType) {
  if (/\.(ts|m4s|mp4|aac|mp3|m4a|vtt)($|\?)/i.test(url.pathname + url.search)) return true;
  return /video\/mp2t|video\/mp4|audio\//i.test(contentType || "");
}

// 广告分片识别（保守：只认明确广告标记，不按不连续段单独误杀正片）
const AD_URI_RE =
  /(doubleclick|googlesyndication|googleads|adservice|adsystem|adserver|amazon-adsystem|scorecardresearch|advertising\.com|moatads|innovid|springserve|spotx|telaria|rubiconproject|pubmatic|openx\.net|criteo|taboola|outbrain)/i;
const AD_PATH_RE = /(^|[/_.\-])(ad|ads|advert|advertisement|commercial|promo|preroll|midroll|postroll|sponsor)([/_.\-0-9]|$)/i;
function isAdUri(uri) {
  return AD_URI_RE.test(uri) || AD_PATH_RE.test(uri);
}

function rewritePlaylist(text, baseUrl, proxyBase) {
  const lines = text.split(/\r?\n/);
  const out = [];
  const segments = []; // 非广告分片/子列表的绝对地址（供预取缓存）
  let pending = []; // 当前分片的标签行（EXTINF/EXT-X-DISCONTINUITY 等），确认非广告后再输出
  let inCueOut = false; // EXT-X-CUE-OUT 广告段
  let filtered = 0;
  const proxify = (uri) => {
    try {
      const abs = new URL(uri.trim(), baseUrl).toString();
      if (!validateTarget(abs)) return uri;
      return proxyBase + b64urlEncode(abs);
    } catch {
      return uri;
    }
  };
  const flushPending = () => {
    out.push(...pending);
    pending = [];
  };
  for (const line of lines) {
    const t = line.trim();
    if (!t) continue;
    if (t.startsWith("#")) {
      if (/^#EXT-X-CUE-OUT/.test(t)) { inCueOut = true; pending = []; continue; }
      if (/^#EXT-X-CUE-IN/.test(t)) { inCueOut = false; pending = []; continue; }
      if (/^#EXT-X-DATERANGE/i.test(t) && /(SCTE35|CLASS="[^"]*ad)/i.test(t)) continue;
      if (/^#EXT-X-(MEDIA|KEY|MAP|I-FRAME-STREAM-INF|SESSION-KEY|SESSION-DATA|PART|PRELOAD-HINT)/i.test(t)) {
        // 带 URI="..." 的标签直接改写输出（不属于单个分片）
        flushPending();
        out.push(line.replace(/URI="([^"]+)"/gi, (m, uri) => `URI="${proxify(uri)}"`));
        continue;
      }
      if (/^#(EXTINF|EXT-X-DISCONTINUITY|EXT-X-BYTERANGE|EXT-X-PROGRAM-DATE-TIME|EXT-X-GAP|EXT-X-BITRATE)/i.test(t)) {
        pending.push(line);
        continue;
      }
      flushPending();
      out.push(line);
      continue;
    }
    // URI 行（分片或子列表）
    if (inCueOut || isAdUri(t)) {
      filtered++;
      pending = []; // 连同其 EXTINF 一起丢弃
      continue;
    }
    flushPending();
    try {
      const abs = new URL(t, baseUrl).toString();
      if (validateTarget(abs)) segments.push(abs);
    } catch {}
    out.push(proxify(t));
  }
  flushPending();
  return { text: out.join("\n") + "\n", filtered, segments };
}

// 虎牙 FLV 转 HLS（2027-01-02 功夫电影修复）：虎牙影视房间解析服务
// （live.metshop.top/huya/<id> 等）302 到 al.flv.huya.com 的 FLV 流，
// 电视端 ExoPlayer 不支持 FLV 表现为不能播放；同一签名把主机换成
// al.hls.huya.com、扩展名换 .m3u8 即为 HLS 播放列表（实测 720p
// h264+aac、分片 200）。签名约 1~2 分钟过期，必须在代理请求时
// 现解析现转换（播放器每次拉列表都经代理重新签名），不能写死地址。
function huyaFlvToHls(u) {
  if (!/\.flv$/i.test(u.pathname)) return u;
  // 斗鱼 FLV 转 HLS（2027-01-02 华语影院二次修复）：斗鱼影视房间
  // 解析服务（live.ottiptv.cc/douyu/<id> 等）302 到 douyucdn 的
  // FLV 流，同一签名扩展名换 .m3u8 即 HLS 播放列表（实测
  // 1920x1080 h264+aac、分片 200），主机不变。
  if (/douyucdn/i.test(u.hostname)) {
    const out = new URL(u.toString());
    out.pathname = u.pathname.replace(/\.flv$/i, ".m3u8");
    return out;
  }
  if (!/\.flv\.huya\.com$/i.test(u.hostname)) return u;
  const out = new URL(u.toString());
  out.protocol = "http:";
  out.hostname = u.hostname.replace(/\.flv\.huya\.com$/i, ".hls.huya.com");
  out.pathname = u.pathname.replace(/\.flv$/i, ".m3u8");
  return out;
}

async function fetchUpstream(target, request, ua, referer) {
  const headers = new Headers();
  headers.set("User-Agent", ua);
  if (referer) headers.set("Referer", referer);
  headers.set("Accept", "*/*");
  // Range 等条件头透传（拖动/断点续播）
  for (const h of ["range", "if-range", "if-none-match", "if-modified-since"]) {
    const v = request.headers.get(h);
    if (v) headers.set(h, v);
  }
  let url = huyaFlvToHls(target);
  for (let hop = 0; hop <= 5; hop++) {
    const res = await fetch(url.toString(), {
      method: request.method === "HEAD" ? "HEAD" : "GET",
      headers,
      redirect: "manual",
      cf: { cacheTtl: 0 },
    });
    if ([301, 302, 303, 307, 308].includes(res.status)) {
      const loc = res.headers.get("location");
      if (!loc) return { res, finalUrl: url };
      const next = validateTarget(new URL(loc, url).toString());
      if (!next) return { res: new Response("blocked redirect", { status: 403 }), finalUrl: url };
      url = huyaFlvToHls(next); // 虎牙 FLV 重定向现转 HLS（见上）
      continue;
    }
    return { res, finalUrl: url };
  }
  return { res: new Response("too many redirects", { status: 502 }), finalUrl: url };
}

// 虎牙/斗鱼分片并行预取（2027-01-02 功夫电影卡顿优化）：虎牙 HLS
// 播放列表只有 3 个 2 秒分片（6 秒窗口），分片约 400KB、码率约
// 1.7Mbps，而 al.hls.huya.com 到 Cloudflare 单连接吞吐实测约
// 1Mbps，播放器逐个拉分片必然卡顿；3 个分片并行拉取实测 2.5 秒
// 全部完成（逐个拉 9.5 秒）。故播放列表改写后立即并行预取全部分片
// 写入 Cache API（键与播放器随后请求的代理地址一致），播放器拉
// 分片时命中缓存（实测 0.44 秒）。每次轮询新列表都会预取新分片，
// 播放器需要时已在缓存中。
async function prefetchSegments(segments, proxyBase, cache) {
  await Promise.all(
    segments.slice(-6).map(async (abs) => {
      try {
        const key = new Request(proxyBase + b64urlEncode(abs), { method: "GET" });
        if (await cache.match(key)) return;
        const u = new URL(abs);
        const res = await fetch(abs, {
          headers: { "User-Agent": PLAYER_UA, Referer: u.origin + "/", Accept: "*/*" },
          cf: { cacheTtl: 0 },
        });
        if (!res.ok || !res.body) {
          try { await res.body?.cancel(); } catch {}
          return;
        }
        const h = new Headers();
        h.set("Content-Type", res.headers.get("content-type") || "video/mp2t");
        if (res.headers.get("content-length")) h.set("Content-Length", res.headers.get("content-length"));
        h.set("Cache-Control", "public, max-age=60, s-maxage=300");
        h.set("X-Cache", "MISS");
        await cache.put(key, new Response(res.body, { status: 200, headers: h }));
      } catch {}
    })
  );
}

export async function onRequest(context) {
  const { request } = context;
  const reqUrl = new URL(request.url);
  if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
  if (!["GET", "HEAD"].includes(request.method))
    return new Response("method not allowed", { status: 405, headers: CORS });

  const encoded = decodeURIComponent(reqUrl.pathname.replace(/^\/p\//, ""));
  let targetRaw;
  try {
    targetRaw = b64urlDecode(encoded);
  } catch {
    return new Response("bad encoding", { status: 400, headers: CORS });
  }
  const target = validateTarget(targetRaw);
  if (!target) return new Response("blocked target", { status: 403, headers: CORS });

  const proxyBase = reqUrl.origin + "/p/";
  const hasRange = !!request.headers.get("range");

  // ts 分片缓存（无 Range 的完整分片才缓存，避免缓存到局部内容）
  const cache = caches.default;
  const cacheKey = new Request(reqUrl.toString(), { method: "GET" });
  const maybeSegment = isSegment(target, "");
  if (maybeSegment && !hasRange && request.method === "GET") {
    const hit = await cache.match(cacheKey);
    if (hit) {
      const h = new Headers(hit.headers);
      h.set("X-Cache", "HIT");
      Object.entries(CORS).forEach(([k, v]) => h.set(k, v));
      return new Response(hit.body, { status: hit.status, headers: h });
    }
  }

  // 防盗链：先用播放器 UA + 目标站 Referer；403/401 时换浏览器 UA 无 Referer 再试
  const clientUa = request.headers.get("user-agent") || "";
  const attempts = [
    { ua: /exoplayer|okhttp|vlc|mpv|kodi|tvbox|leanback/i.test(clientUa) ? clientUa : PLAYER_UA,
      referer: target.origin + "/" },
    { ua: BROWSER_UA, referer: target.origin + "/" },
    { ua: PLAYER_UA, referer: null },
  ];
  // 虎牙/斗鱼解析结果缓存（2027-01-02 功夫电影卡顿优化）：解析服务
  // 302 一跳实测 0.6~1.1 秒，播放器每 2 秒轮询列表都要重解析，
  // 列表拉取总耗时 2~4 秒。转换后的 HLS 地址签名约 1~2 分钟有效，
  // 缓存 25 秒内直接用它拉列表，省一跳；失效（4xx/5xx）自动回退
  // 重新解析，保证可播放。
  const isResolver = /\/(huya|douyu)\/\d+/.test(target.pathname);
  const resolverKey = new Request(reqUrl.origin + "/__resolver/" + b64urlEncode(targetRaw), {
    method: "GET",
  });
  let fetchTarget = target;
  let usedResolverCache = false;
  if (isResolver && request.method === "GET") {
    try {
      const hit = await cache.match(resolverKey);
      if (hit) {
        const age = Date.now() - Number(hit.headers.get("x-stored-at") || 0);
        const cached = validateTarget(await hit.text());
        if (cached && age >= 0 && age < 25000) {
          fetchTarget = cached;
          usedResolverCache = true;
        }
      }
    } catch {}
  }

  let res, finalUrl;
  const runAttempts = async (tgt) => {
    let r, f;
    for (let i = 0; i < attempts.length; i++) {
      ({ res: r, finalUrl: f } = await fetchUpstream(tgt, request, attempts[i].ua, attempts[i].referer));
      // 防盗链/源站抖动：401/403/404/5xx 换 UA/Referer 组合重试（实测同分片首访 404、重试 200）
      if (![401, 403, 404, 500, 502, 503].includes(r.status) || i === attempts.length - 1) break;
      try { await r.body?.cancel(); } catch {}
    }
    return { res: r, finalUrl: f };
  };
  ({ res, finalUrl } = await runAttempts(fetchTarget));
  if (usedResolverCache && !res.ok) {
    try { await res.body?.cancel(); } catch {}
    ({ res, finalUrl } = await runAttempts(target));
  }
  if (isResolver && res.ok && /(huya\.com|douyucdn)/i.test(finalUrl.hostname)) {
    context.waitUntil(
      cache.put(
        resolverKey,
        new Response(finalUrl.toString(), {
          headers: { "Cache-Control": "public, max-age=25, s-maxage=25", "x-stored-at": String(Date.now()) },
        })
      ).catch(() => {})
    );
  }

  const contentType = res.headers.get("content-type") || "";
  const outHeaders = new Headers(CORS);
  for (const h of ["content-type", "content-length", "content-range", "accept-ranges", "etag", "last-modified"]) {
    const v = res.headers.get(h);
    if (v) outHeaders.set(h, v);
  }
  if (!outHeaders.has("accept-ranges") && (hasRange || res.status === 206))
    outHeaders.set("Accept-Ranges", "bytes");

  // m3u8：读文本改写分片地址 + 广告过滤（播放列表不缓存，保证直播新鲜）
  const looksText = /text\/|mpegurl|application\/octet-stream/i.test(contentType);
  if (res.ok && request.method === "GET" && (isPlaylist(finalUrl, contentType) || looksText)) {
    const text = await res.text();
    if (text.trimStart().startsWith("#EXTM3U")) {
      const { text: rewritten, filtered, segments } = rewritePlaylist(text, finalUrl, proxyBase);
      // 虎牙/斗鱼短窗口列表：并行预取分片进缓存，防逐个拉取卡顿
      if (/(huya\.com|douyucdn)/i.test(finalUrl.hostname) && segments.length)
        context.waitUntil(prefetchSegments(segments, proxyBase, cache));
      outHeaders.set("Content-Type", "application/vnd.apple.mpegurl; charset=utf-8");
      outHeaders.set("Cache-Control", "no-cache, max-age=0");
      outHeaders.set("X-Proxy-Ad-Filtered", String(filtered));
      outHeaders.delete("content-length");
      outHeaders.delete("content-range");
      return new Response(rewritten, { status: 200, headers: outHeaders });
    }
    // 不是播放列表的文本（如 php 返回的错误页）原样透传
    return new Response(text, { status: res.status, headers: outHeaders });
  }

  // 分片/媒体：流式透传，完整分片写缓存
  const segment = isSegment(finalUrl, contentType);
  if (segment && res.status === 200 && !hasRange) {
    outHeaders.set("Cache-Control", "public, max-age=60, s-maxage=300");
    outHeaders.set("X-Cache", "MISS");
    const response = new Response(res.body, { status: res.status, headers: outHeaders });
    if (request.method === "GET") context.waitUntil(cache.put(cacheKey, response.clone()));
    return response;
  }
  if (hasRange || res.status === 206) outHeaders.set("Cache-Control", "no-cache");
  return new Response(request.method === "HEAD" ? null : res.body, {
    status: res.status,
    headers: outHeaders,
  });
}
