// 无为电视账号/会员接口（Cloudflare Pages Functions）
// 需要在 Pages 项目绑定 KV 命名空间：变量名 AUTH_KV
// 密码 PBKDF2-SHA256 加盐哈希存储，不存明文；会话 token 随机生成存 KV。
// 会员开通为模拟流程（真实支付未接入）。

const enc = new TextEncoder();

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status, headers: { "Content-Type": "application/json; charset=utf-8" }
  });
}
function hex(buf) {
  return [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, "0")).join("");
}
async function hashPw(password, saltHex) {
  const salt = Uint8Array.from(saltHex.match(/../g).map(h => parseInt(h, 16)));
  const key = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits(
    { name: "PBKDF2", salt, iterations: 100000, hash: "SHA-256" }, key, 256);
  return hex(bits);
}
function randHex(n) {
  const a = new Uint8Array(n); crypto.getRandomValues(a); return hex(a.buffer);
}

async function getUser(env, phone) {
  const raw = await env.AUTH_KV.get("user:" + phone);
  return raw ? JSON.parse(raw) : null;
}
async function saveUser(env, u) {
  await env.AUTH_KV.put("user:" + u.phone, JSON.stringify(u));
}
function publicUser(u) {
  const now = Date.now();
  return {
    phone: u.phone,
    member: !!(u.memberUntil && u.memberUntil > now),
    memberUntil: u.memberUntil || 0,
    createdAt: u.createdAt
  };
}
async function authUser(request, env) {
  const token = (request.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
  if (!token) return null;
  const phone = await env.AUTH_KV.get("sess:" + token);
  if (!phone) return null;
  return getUser(env, phone);
}

export async function onRequest(context) {
  const { request, env } = context;
  if (!env.AUTH_KV) return json({ ok: false, error: "KV_NOT_BOUND", message: "服务端未绑定 AUTH_KV" }, 503);
  const url = new URL(request.url);
  const action = url.searchParams.get("action") || "";
  let body = {};
  if (request.method === "POST") { try { body = await request.json(); } catch (e) {} }

  try {
    if (action === "register" || action === "login") {
      const phone = String(body.phone || "").trim();
      const password = String(body.password || "");
      if (!/^1[3-9]\d{9}$/.test(phone)) return json({ ok: false, error: "BAD_PHONE", message: "手机号格式不正确" }, 400);
      if (password.length < 6) return json({ ok: false, error: "BAD_PW", message: "密码至少6位" }, 400);
      let user = await getUser(env, phone);
      if (action === "register") {
        if (user) return json({ ok: false, error: "EXISTS", message: "该手机号已注册，请登录" }, 409);
        const salt = randHex(16);
        user = { phone, salt, hash: await hashPw(password, salt), memberUntil: 0, favs: [], createdAt: Date.now() };
        await saveUser(env, user);
      } else {
        if (!user) return json({ ok: false, error: "NO_USER", message: "账号不存在，请先注册" }, 404);
        if (await hashPw(password, user.salt) !== user.hash)
          return json({ ok: false, error: "BAD_PW", message: "密码错误" }, 401);
      }
      const token = randHex(32);
      await env.AUTH_KV.put("sess:" + token, phone, { expirationTtl: 30 * 24 * 3600 });
      return json({ ok: true, token, user: publicUser(user) });
    }

    const user = await authUser(request, env);
    if (!user) return json({ ok: false, error: "UNAUTHORIZED", message: "未登录或登录已过期" }, 401);

    if (action === "me") return json({ ok: true, user: publicUser(user) });

    if (action === "logout") {
      const token = (request.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
      await env.AUTH_KV.delete("sess:" + token);
      return json({ ok: true });
    }

    if (action === "activate") {
      // 模拟开通：真实支付未接入，默认开通30天
      const days = Math.min(366, Math.max(1, parseInt(body.days || 30, 10) || 30));
      const base = Math.max(Date.now(), user.memberUntil || 0);
      user.memberUntil = base + days * 24 * 3600 * 1000;
      await saveUser(env, user);
      return json({ ok: true, simulated: true, user: publicUser(user) });
    }

    if (action === "favs") {
      const pub = publicUser(user);
      if (request.method === "GET") return json({ ok: true, favs: user.favs || [] });
      if (!pub.member) return json({ ok: false, error: "MEMBER_ONLY", message: "收藏同步为会员权益" }, 403);
      user.favs = Array.isArray(body.favs) ? body.favs.slice(0, 500).map(String) : [];
      await saveUser(env, user);
      return json({ ok: true, favs: user.favs });
    }

    return json({ ok: false, error: "BAD_ACTION" }, 400);
  } catch (e) {
    return json({ ok: false, error: "SERVER_ERROR", message: String(e && e.message || e) }, 500);
  }
}
