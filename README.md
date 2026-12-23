# Wuhiufan Topic Distill

填赛道，搜 YouTube / B站 / GitHub / 讨论区的真实热门信号，拆对标频道、读热评，
生成带依据的选题；粘链接拆爆款结构。不用注册，不用填 Key，后端只用免费公开源。

- 在线站：https://129-225-162-130.sslip.io/
- 布局：左结果、右表单（与同类工具左右镜像），配色与文案原创
- 前端：index.html（单文件）
- 后端：backend.py（Python 标准库 + yt-dlp，systemd 常驻，Caddy 反代 HTTPS）
- 流程：开始搜集 → 看各平台结果/对标中位数/热评归类/字幕开头 → 出选题
- 导出：复制 Markdown、下载 Markdown、下载全部数据 JSON
- 限流：每 IP 每小时 30 次；同题缓存 30 分钟
- 诚实边界：TikTok / Reddit / 小红书 / 抖音搜索无免 Key 公开接口，不假装能搜；
  这些平台走粘链接复刻。YouTube 热评/字幕受平台机器人校验影响，取不到会明说，
  B站热评可正常取。

方法源自 lonely-dance-lab/viral-topic-distill（MIT），本站代码与文案全原创重写。
