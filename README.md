# IPTV 公开直播源聚合站

仅聚合公开可获取的免费/公共直播源（iptv-org 等公开仓库、公开列表），
不破解、不提供付费/加密频道。流地址版权归原播出方，仅供个人学习。

## 本地刷新
    python3 aggregate.py        # 聚合 + 线路测速过滤，输出 site/live.m3u、site/live.txt、site/index.html、site/data.json
    CHECK=0 python3 aggregate.py  # 跳过测速（调试用）

测速过滤（默认开启）：并发探测每条线路，失效（超时/403/404/410/5xx 等）
与首字节过慢（>4 秒）的线路剔除，同频道按响应快慢排序、最多保留 4 条；
IPv6 线路在测速节点无法验证时保留并排在最后。测速在服务器节点进行，
与本地宽带实际体验可能有差异。每日自动更新（GitHub Actions）同样带测速。

## 部署到 Cloudflare Pages（免费，推荐）
1. GitHub 新建仓库 iptv-aggregator，把本目录全部文件推上去（或让 Muse 推）。
2. Cloudflare 控制台 → Workers 和 Pages → 创建 → Pages → 连接到 Git → 选该仓库。
3. 构建命令留空，输出目录填 `site`，保存并部署。
4. 得到 https://iptv-aggregator.pages.dev ，订阅地址：
   - 影视仓/TVBox: https://iptv-aggregator.pages.dev/live.txt
   - 播放器:      https://iptv-aggregator.pages.dev/live.m3u
5. 自动更新：仓库已带 .github/workflows/update.yml，每天北京时间 04:00
   自动重新聚合提交，Cloudflare 随之自动重新部署。也可在 GitHub Actions 页手动 Run workflow。

## 影视仓添加
设置 → 直播地址 → 粘贴 live.txt 订阅地址 → 确认 → 返回直播页。

## 影视源接口（直播 + 点播）
- **配置地址（影视仓/TVBox 填这个）**：https://iptv-aggregator.pages.dev/config.json
  影视仓：设置 → 配置地址（数据源）→ 粘贴 → 确认，即同时有直播与点播。
- **点播接口**（MacCMS 兼容，TVBox type=1）：https://iptv-aggregator.pages.dev/api/vod
  - `?ac=list` 分类 + 首页；`?ac=videolist&t=分类id&pg=页码` 分类列表；
    `?ac=detail&ids=影片id` 详情（含播放地址）；`?ac=videolist&wd=关键词` 搜索。
  - 实现在 `functions/api/vod.js`（Cloudflare Pages Functions），每日 workflow 只提交
    `site/`，不会动它；`site/config.json`、`site/custom.json` 由 `aggregate.py` 每次生成。
- **直播地址**：https://iptv-aggregator.pages.dev/live.txt

点播内容为 Internet Archive (archive.org) 公开条目：公有领域经典电影、默片、
开放授权动画与纪录片（Prelinger 等馆藏），播放为 archive.org 官方直链（高清/流畅两档）。
不接盗版采集站、不抓付费/加密内容；版权归原权利方，非最新院线片，片名多为英文。

### 加自有影片（我的收藏分类）
编辑仓库根目录 `custom.json`（数组），每日聚合自动同步到线上 `/custom.json`，
接口「我的收藏」分类与搜索即包含。格式：
```json
[{"enabled": true, "name": "我的影片", "url": "https://example.com/movie.mp4",
  "pic": "https://example.com/poster.jpg", "year": "2026",
  "category": "我的收藏", "remarks": "自有", "content": "简介"}]
```
`url` 需为可直连的 mp4/m3u8 直链；只放自有版权或已获授权的内容。
`enabled: false` 的条目不展示（仓库里有一条示例）。

## 无为电视固定下载页
- 下载页：https://iptv-aggregator.pages.dev/download/ （`site/download/index.html`）
- 安装包：`site/download/wuwei-tv.apk`（英文名，避免下载丢 .apk 后缀）
- 以后每次发布无为电视新版本：把最新 APK 覆盖到 `site/download/wuwei-tv.apk`，
  并同步更新下载页的版本号/更新日期/大小，推送后 Cloudflare 自动部署。
- `aggregate.py` 每日只重写 live.txt/live.m3u/index.html/data.json/config.json/custom.json，
  不删除 `site/download/`；workflow `git add site/` 会保留该目录。
- 注意：推送通道只支持文本，APK 实际以 base64 存在 `site/download/wuwei-tv.apk.b64`，
  由 `functions/download/[[path]].js` 解码下发为 `/download/wuwei-tv.apk`。
  更新新版本时重新生成 .b64（`base64 -w 76 wuwei-tv.apk > wuwei-tv.apk.b64`）一并推送。
- 分片：.b64 按 700KB 切为 wuwei-tv.apk.b64.part00… 逐个推送（单次推送体积受限，整包会 413），
  Function 按序拼接；更新时删旧分片、重新切分推送（分片数变化时注意清理多余旧分片）。
- 更新分片后必须同步改 `functions/download/[[path]].js` 里的 PART_COUNT 为实际分片数。
- `site/download/version.json` 供 App「检查更新」读取（versionCode/versionName/url/notes），每次发布新版本必须同步更新，否则 App 会误判最新版。

## 播放地址代理（/p/）
- 代理版订阅：https://iptv-aggregator.pages.dev/live-proxy.txt （m3u 同站 /live-proxy.m3u），
  由 aggregate.py 每日与直连版同步生成；默认 live.txt/live.m3u 保持直连。
- 单条代理地址格式：`https://iptv-aggregator.pages.dev/p/<base64url(原始播放地址)>`
  （无自有 IP 服务器，用 Cloudflare Pages 域名等效实现原 IP:8901/p/ 方案）。
- 实现在 `functions/p/[[path]].js`：Range 请求透传（支持拖动）、m3u8 分片/子列表
  地址改写为代理地址、广告分片保守过滤（广告域名/路径标记、CUE-OUT 段）、
  ts/m4s 分片 Cache API 缓存（X-Cache 头）、防盗链（补播放器 UA/Referer，403 换组合重试）、CORS。
- 安全：仅 http/https，拒绝内网/回环/云元数据地址防 SSRF，重定向逐跳校验。
- 限制：Cloudflare 免费档带宽/CPU 有限，全量代理会增加延迟与单点风险，故只作
  备选订阅；个别源按 IP/地区拦截时代理也可能被拦。config.json 已含「直播(代理)」入口。
