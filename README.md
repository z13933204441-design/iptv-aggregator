# IPTV 公开直播源聚合站

仅聚合公开可获取的免费/公共直播源（iptv-org 等公开仓库、公开列表），
不破解、不提供付费/加密频道。流地址版权归原播出方，仅供个人学习。

## 本地刷新
    python3 aggregate.py        # 输出 site/live.m3u、site/live.txt、site/index.html、site/data.json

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
