// 无为电视固定下载：/download/wuwei-tv.apk
// APK 以 base64 分片文本存放在 site/download/wuwei-tv.apk.b64.part00、part01…（推送通道只支持文本且单次体积受限），
// 本 Function 拼接后用运行时原生解码下发（避免逐字节循环超 CPU 限额）；其余 /download/* 走静态资源（下载页）。
export async function onRequest(context) {
  const url = new URL(context.request.url);
  try {
    if (!url.pathname.endsWith("/wuwei-tv.apk")) {
      return context.env.ASSETS.fetch(context.request);
    }
    const parts = [];
    const PART_COUNT = 8; // 更新 APK 重新分片后同步改此数（缺失路径会被 SPA 回退成首页200，不能靠404判断）
    for (let i = 0; i < PART_COUNT; i++) {
      const name = "/download/wuwei-tv.apk.b64.part" + String(i).padStart(2, "0");
      const res = await context.env.ASSETS.fetch(new URL(name, url.origin).toString());
      if (!res.ok) break;
      parts.push((await res.text()).replace(/\s+/g, ""));
    }
    if (!parts.length) return new Response("APK not found", { status: 404 });
    const decoded = await fetch(
      "data:application/vnd.android.package-archive;base64," + parts.join("")
    );
    return new Response(decoded.body, {
      headers: {
        "Content-Type": "application/vnd.android.package-archive",
        "Content-Disposition": 'attachment; filename="wuwei-tv.apk"',
        "Cache-Control": "public, max-age=300",
      },
    });
  } catch (e) {
    return new Response("download error: " + (e && e.message ? e.message : String(e)), { status: 500 });
  }
}
