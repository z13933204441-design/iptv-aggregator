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
