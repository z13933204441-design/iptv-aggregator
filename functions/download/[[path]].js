// 无为电视固定下载：/download/wuwei-tv.apk
// APK 以 base64 分片文本存放在 site/download/wuwei-tv.apk.b64.part00、part01…（推送通道只支持文本且单次体积受限），
// 本 Function 拼接解码后以安装包形式下发；其余 /download/* 走静态资源（下载页）。
export async function onRequest(context) {
  const url = new URL(context.request.url);
  try {
    if (!url.pathname.endsWith("/wuwei-tv.apk")) {
      return context.env.ASSETS.fetch(context.request);
    }
    let b64 = "";
    for (let i = 0; i < 64; i++) {
      const name = "/download/wuwei-tv.apk.b64.part" + String(i).padStart(2, "0");
      const res = await context.env.ASSETS.fetch(new URL(name, url.origin).toString());
      if (!res.ok) break;
      b64 += await res.text();
    }
    if (!b64) return new Response("APK not found", { status: 404 });
    const bin = atob(b64.replace(/\s+/g, ""));
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new Response(bytes, {
      headers: {
        "Content-Type": "application/vnd.android.package-archive",
        "Content-Disposition": 'attachment; filename="wuwei-tv.apk"',
        "Content-Length": String(bytes.length),
        "Cache-Control": "public, max-age=300",
      },
    });
  } catch (e) {
    return new Response("download error: " + (e && e.message ? e.message : String(e)), { status: 500 });
  }
}
