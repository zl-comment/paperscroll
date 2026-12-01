<p align="center">
  <img src="docs/images/logo.png" width="96" alt="PaperScroll">
</p>

<h1 align="center">PaperScroll</h1>

<p align="center">
  <b>像刷短视频一样刷 arXiv 和顶会论文 —— 部署在自己电脑上、在手机上读的私人论文流。</b><br>
  一屏一篇 · 问题 / 方法 / 结果一眼看懂 · 越刷越懂你
</p>

<p align="center">
  受 <a href="https://paperdance.org">PaperDance</a> 启发 · <a href="README.md">English</a> ·
  <a href="docs/desktop.md">桌面版</a> ·
  <a href="docs/server.md">服务端部署</a> ·
  <a href="docs/android.md">安卓 App</a> ·
  <a href="docs/ios.md">iPhone / iPad</a> ·
  <a href="docs/how-it-works.md">原理</a> ·
  <a href="docs/faq.md">常见问题</a>
</p>

https://github.com/user-attachments/assets/83b980bd-9705-48e1-a686-40216ee145d5

<p align="center"><sub>▶ 1 分钟产品介绍（英文配音 + 中文字幕）</sub></p>

<p align="center">
  <img src="docs/images/feed.jpg" width="820" alt="PaperScroll 卡片截图">
</p>

> **项目持续更新中。** 更新记录见 [CHANGELOG.md](CHANGELOG.md)。
> 有问题、建议或反馈，欢迎提 Issue，或直接发邮件给我：**kyyang26@m.fudan.edu.cn**

---

## 这是什么

PaperScroll **受 [PaperDance（纸上跳舞）](https://paperdance.org) 启发而开发**。PaperDance 让我们看到，用「刷」的方式浏览新论文
可以很轻松；PaperScroll 在这个想法的基础上做成了一套开源、可自行部署的方案：完全运行在你自己的电脑上，
有 Windows / Linux / macOS 桌面版和安卓 App（iPhone / iPad 用主屏幕网页版），并加入了一些自己的功能（问题 / 方法 / 结果一眼看懂、会议级别、在本地学习你偏好的推荐）。


arXiv 每天上新几百篇，光看标题就要花很久。PaperScroll 把它变成一个可以上下滑的信息流：每张卡片给出论文的
关键配图，以及从摘要里挑出的**问题、方法、结果**三句话，几秒钟就能判断值不值得细读。你的喜欢、收藏和跳过会
悄悄调整之后推给你的内容。

所有东西都跑在你自己的电脑上：不需要注册账号、不依赖云服务、推荐也不用付大模型的钱。论文直接来自 arXiv
和 OpenReview，向量在本地 CPU 上计算；手机在同一个 Wi-Fi 下直接连电脑，在外面通过 [Tailscale](https://tailscale.com) 私有网络连。

## 功能

**阅读**
- 一屏一篇，上下滑（电脑上用滚轮或 ↑↓ 键）；下拉或点 ↻ 换一批。
- 「问题 / 方法 / 结果」三段：从摘要原文中挑句子（不改写、不编造），数字如 `+12.3%`、`2.5×` 会高亮。
- 每篇都有图：关键图取自 arXiv 官方 HTML 版；没有可用图的论文显示 PDF 首页。点图全屏放大。
- 标题上方显示方法名和论文类型（基准、数据集、综述、真机、理论）。
- 会议印章带级别，例如 **CVPR 2026 · CCF-A · CORE A\***（CCF 推荐目录和 CORE 排名，目前只覆盖计算机领域）。
- 引用数和正式发表出处来自 [OpenAlex](https://openalex.org)（可选 Semantic Scholar）。
- 摘要里的代码仓库、项目主页链接一键打开；从 arXiv 备注中读出页数和图数。
- 「精读」：完整摘要按句子作用着色，附 PDF / HTML 全文 / arXiv 链接。
- 按需翻译：点卡片右上角「译」翻整篇，精读里点一段翻一段，长按选中只翻选中的文字（见下方「翻译」）。
- 纸面 / 夜读主题，字号可调；信息量三档：精简（只看方法，图更大）、标准、详读（文字完整、作者全列）。
- 电脑上是双栏版式（大图 + 文字，铺满整屏），手机和平板竖屏是单栏卡片。

**推荐**
- 第一次打开选你的领域（人工智能、机器人、数学、物理、统计、生物、经济等 16 个方向），再点几个建议的研究方向
  （或者自己写一句英文、或者留空），就能开始刷。
- 按语义相似度（多语言 MiniLM 向量）、关键词匹配（SQLite FTS5 / BM25）、新鲜度和发表质量综合排序。
- 会学习：喜欢、收藏、笔记、看图、精读、点链接会多推相似的，「不想看」和秒划走会少推；**不看停留时间**
  （屏幕开着人走开了不算）。识别你的多个兴趣分别推荐。设置里可以一键重置推荐系统。
- 四个旋钮：时间、主题贴合度、成色（中稿 / 高引）、新鲜感；不时插入「邻近领域」卡片，避免信息茧房。
- 每张卡都写明推荐理由，比如「相关度前 1% · 提到 *diffusion policy*」。

**会议（OpenReview）**
- 在设置里关注几届会议（预置 ICLR / NeurIPS / ICML 2024–2026，其他会议填会议 ID 添加），需要 OpenReview 账号
  （匿名访问会被 OpenReview 的人机验证拦下）。
- 信息流顶栏点「会议」，选一届，一屏一篇往下刷：按与你课题的相关度、评审均分或最新排序；看过的记为已读，刷完可以重刷。
- 卡片带会议印章、录用档位（Oral / Spotlight / Poster）、评审均分和 OpenReview 链接；图是 PDF 首页。
  已经在 arXiv 里的论文不会出现两次，只给原来的 arXiv 卡片打上会议标签。
- 能拉到的是在 OpenReview 上公开录用论文的会议：ICLR、NeurIPS、ICML、CVPR 都可以，一届几千篇
  （ICLR 2026 约 5,350 篇，NeurIPS 2026 约 7,900 篇，ICML 2026 约 6,300 篇，CVPR 2026 约 5,000 篇）。
  AAAI 这类不在 OpenReview 上公开论文的会议拉不到，关注后设置里的状态会说明原因。

**翻译**
- 任何提供 OpenAI 兼容接口的大模型都行，也可以用 DeepL。设置里预置了智谱、DeepSeek、豆包、OpenAI，换一家只需换一下选项和 key。
- 推荐：智谱的 glm-4.7-flash 免费，但高峰期拥挤，一句可能要等十几秒，程序会自动重试。嫌慢可以用智谱的
  glm-5.3-flash（按量计费，资源包可用）：实测一张卡片约 5 秒，精读全文一节 40 段约 18 秒，每张卡片约 445 token。
- 公式、引用和脚注在译文里原样保留；结果会缓存，同一篇只翻一次。
- 智谱要用开放平台的标准 API key。编码套餐（Coding Plan）的 key 只限编程工具使用，不能用在这里。

**收藏与导出**
- 书房：喜欢 / 收藏 / 笔记 / 不感兴趣分栏，支持写旁注。
- 导出 BibTeX、Markdown、CSV、JSON。
- 每天自动同步你选的 arXiv 类目（设置里可按中文名浏览全部 155 个类目，按领域一键全选 / 清空），保留最近 90 天；
  喜欢、收藏、写过笔记的论文永不清理。

**运行**
- 桌面版：Windows、Linux、macOS 安装包，不需要 Python，自己的窗口，托盘常驻，开机自启，软件内一键更新（论文库保留）。
- 手机：安卓 App（扫码配对）；iPhone / iPad 用 Safari「添加到主屏幕」，全屏使用，不需要 App Store。
  界面都从你的电脑加载，**界面更新不用重装 App**。
- 同一个 Wi-Fi 直接用；在外面用 Tailscale，设置里有分步引导。只有配对过的设备能访问。
- 设置页有两个配对二维码：「同一 Wi-Fi」和「Tailscale」。校园网、公司网络常禁止设备互访，扫第一个打不开时，
  手机打开 Tailscale 后扫第二个（iPhone 在外面用的也是它）。
- 约 5 万篇论文占用约 0.6 GB，空闲时几乎不占 CPU。

<p align="center">
  <img src="docs/images/desktop.png" width="820" alt="电脑上的 PaperScroll：左边大图和摘要其余，右边问题、方法、结果">
</p>

## 快速开始

### 1. 电脑：安装 PaperScroll

从 [Releases](https://github.com/yanggoumao2/paperscroll/releases/latest) 下载对应系统的安装包：

| 系统 | 文件 | 安装 |
|---|---|---|
| Windows 10 / 11 | `PaperScroll-Setup-<版本>.exe` | 双击安装，不需要管理员权限。提示「已保护你的电脑」时点「更多信息 → 仍要运行」（安装包没有代码签名）；Windows 问是否允许访问网络时点**允许** |
| Linux（x86_64） | `PaperScroll-<版本>-linux-x86_64.tar.gz` | 解压后运行 `./install.sh`，会装到个人目录并加入应用菜单 |
| macOS（Apple 芯片） | `PaperScroll-<版本>-macos.zip` | 解压，把 PaperScroll 拖进「应用程序」；第一次右键 →「打开」（没有经过苹果公证） |

> Linux 和 macOS 安装包从 v0.3.1 开始提供，由 GitHub Actions 构建并做启动测试；macOS 版的窗口和托盘还没有在真机上试过，
> 遇到问题欢迎提 Issue。

打开后先选你的领域和研究方向，然后在后台下载论文和向量模型（约 120 MB，首次建库约 10–30 分钟），期间可以正常使用。
之后它常驻在托盘（Windows 右下角），开机自动启动，每天自动同步。关掉窗口不会退出，从托盘图标重新打开。

### 2. 手机：扫码配对

电脑上点托盘图标 →「连接手机…」（或「设置 → 手机连接」），会显示两个二维码和一个 6 位配对码：
「同一 Wi-Fi」的给家里的网络用；「Tailscale」的给校园网、公司网络（它们常禁止设备互访，第一个扫了打不开）和人在外面时用，
扫它之前先在手机上打开 Tailscale。安卓 App 扫哪个都行，它会自己挑能连通的地址。

**安卓**
1. 用手机相机或浏览器扫二维码。
2. 没装 App 的话页面会提供下载（APK，安卓 6.0 以上），装好后回到这一页点「用 App 打开」，配对完成。
3. 也可以先打开 App：点「扫描电脑上的二维码」，或在「同一个 Wi-Fi 下的电脑」里点你的电脑，再输入 6 位配对码。

**iPhone / iPad**（没有 App Store 版，用「添加到主屏幕」，效果和 App 一样）
1. 用系统「相机」扫二维码，点弹出的链接，用 **Safari** 打开（微信里扫码的话先选「在 Safari 中打开」）。
2. 点「开始使用」，配对完成。
3. 点 Safari 底部的「分享」→「添加到主屏幕」→「添加」，以后从桌面图标打开。

详见 [docs/android.md](docs/android.md)、[docs/ios.md](docs/ios.md)。

### 3. 在外面也能用（可选）

同一个 Wi-Fi 下不需要这一步。想在实验室、路上也能刷：电脑上打开「设置 → 手机连接 → 在外面也能用」，按步骤点：
安装 [Tailscale](https://tailscale.com) → 登录 → 开启外网访问；手机上也装 Tailscale（App Store / Google Play / 官方 APK）
并登录同一个账号，再扫一次二维码。之后手机会自动选能连上的地址（家里走 Wi-Fi，外面走 Tailscale）。
Tailscale 免费，在你自己的设备之间建一条加密通道，不需要公网 IP，也不会把电脑暴露到公网。详见 [docs/desktop.md](docs/desktop.md)。

### 4. 更新

托盘菜单或「设置 → 关于与更新」检查更新，Windows 版一键下载安装，自动重新打开；论文库、喜欢、笔记和设置都保留，
不会重建。手机端界面跟着电脑自动更新。

<details>
<summary>从源码运行（开发者 / macOS / Linux）</summary>

需要 Python 3.11–3.12 和 [uv](https://docs.astral.sh/uv/)。

```bash
git clone https://github.com/yanggoumao2/paperscroll.git
cd paperscroll/server
uv sync                      # 在 server/.venv 里安装依赖
uv run python run.py         # 启动服务，并打印带配对令牌的地址 http://127.0.0.1:8765/?t=…
```

用浏览器打开打印出来的地址。常驻后台的方法见 [docs/server.md](docs/server.md#run-it-in-the-background)；
带托盘图标的桌面版：`python desktop/paperscroll_desktop.py`（见 [docs/desktop.md](docs/desktop.md)）。
安卓 App 和 iPhone 的细节见 [docs/android.md](docs/android.md)、[docs/ios.md](docs/ios.md)。
</details>

国内用户：arXiv 和 OpenAlex 通常可以直连；Hugging Face 连不上时，会自动改用 hf-mirror.com 镜像下载模型；
大模型翻译用国内服务商（智谱、DeepSeek、豆包）不需要代理。

## 配置

大部分设置在「设置」页：研究课题和关键词、四个推荐旋钮、主题、字号、信息量、arXiv 类目、保留天数、OpenReview 账号和关注的会议、
翻译服务、API key（保存后只显示末 4 位，OpenAlex 还显示今日用量）、重置推荐系统。
所有选项和环境变量见 [docs/configuration.md](docs/configuration.md)。

这些都是可选的，不填只是少一些功能：
- **OpenAlex**（引用数、发表出处）：<https://openalex.org/settings/api>。不填也能用，只是用共享的匿名额度，几天内补完。
- **Semantic Scholar**（TL;DR 一句话总结）：<https://www.semanticscholar.org/product/api>。
- **OpenReview 账号**（会议论文）：在 <https://openreview.net> 注册，免费。匿名访问会被 OpenReview 的人机验证拦下，所以必须登录。
- **翻译**：智谱开放平台的**标准 API key** <https://bigmodel.cn/usercenter/proj-mgmt/apikeys>（glm-4.7-flash 免费；glm-5.3-flash 按量计费，资源包可用），
  或 DeepL <https://www.deepl.com/pro-api>（每月 50 万字符免费）。不填就不能翻译，其他功能照常。

## 隐私与安全

- 你的课题、阅读记录和笔记只存在你自己的电脑上。对外请求只发往 arXiv、OpenAlex、Semantic Scholar（填了 key 时）、
  bioRxiv / medRxiv、Europe PMC、OpenReview（关注了会议时：账号登录和会议 ID）以及翻译服务的服务商
  （DeepL，或你所填大模型的接口；只发你要翻译的文字）；
  除此之外内容只有论文编号。OpenReview 的邮箱和密码保存在这台电脑的 `data/config.json` 里。
- 只有和电脑**配对过**的设备才能访问（扫码或 6 位配对码，配对码 10 分钟有效、最多试 5 次）。服务监听局域网，
  方便同一 Wi-Fi 的手机连接；不要把端口直接暴露到公网，在外面请用 Tailscale。详见 [docs/server.md](docs/server.md#security)。

## 路线图

- [ ] 英文界面
- [x] 没有 arXiv HTML 版的论文，显示 PDF 首页
- [ ] 可选的本地大模型一句话总结
- [x] GitHub Releases 提供正式签名的 APK；iPhone / iPad 通过「添加到主屏幕」使用
- [x] Windows 桌面版安装包，扫码配对手机
- [x] macOS / Linux 安装包（GitHub Actions 构建）
- [x] Tailscale 分步引导、软件内一键更新
- [x] 期刊论文（OpenAlex）、OpenReview 会议论文
- [ ] 原生 iOS App（需要 Mac 和苹果开发者账号，欢迎贡献）
- [x] bioRxiv / medRxiv 预印本；按会议关注
- [ ] 其他预印本平台；关注作者

欢迎在 Issue 里提需求，也欢迎认领其中一项直接提交 Pull Request。

## 参与与反馈

PaperScroll 欢迎所有人一起改进：修 Bug、更好的设计方案、新的论文来源、文档都可以。
有更好的方案？先开 Issue 讨论，再 Fork 仓库提交 Pull Request，**合并后即成为本仓库的贡献者**。
具体流程和如何确保署名见 [CONTRIBUTING.zh-CN.md](CONTRIBUTING.zh-CN.md)。
其他问题请联系 **杨昆谕（Kunyu Yang）**：**kyyang26@m.fudan.edu.cn**

<a href="https://github.com/yanggoumao2/paperscroll/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=yanggoumao2/paperscroll" alt="贡献者">
</a>

## 致谢

灵感来自 [PaperDance](https://paperdance.org)；PaperScroll 是独立项目，与其无隶属关系。
数据来自 [arXiv](https://arxiv.org)（感谢 arXiv 提供开放获取接口）、[OpenAlex](https://openalex.org) 和
[Semantic Scholar](https://www.semanticscholar.org)。会议级别来自 [CCF 推荐目录](https://www.ccf.org.cn/)
（经 [CCFrank4dblp](https://github.com/WenyanLiu/CCFrank4dblp) 整理）和 [CORE 排名](https://portal.core.edu.au/conf-ranks/)。
第三方组件见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 许可证

[MIT](LICENSE) © 2026 Kunyu Yang。论文元数据、摘要和图片版权归原作者所有，按 arXiv 的条款展示；
PaperScroll 只在本地缓存，供个人阅读。
