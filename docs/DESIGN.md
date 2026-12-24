# 寻职台设计说明

本文基于 2026-12-24 的 `76872d1`，路径按目录重构更新。范围包括仓库内的工作台、采集命令、简历工具、辅助填表、投递适配器与测试。外部依赖说明到本项目调用它们的接口为止。文中的岗位、地址和凭证占位符均为示例。

**先分清三个编号。** `code` 定位一个合并后的岗位，`version` 确认待发送的 PDF 内容，`attempt` 定位一次提交尝试。同一岗位更新简历时可以保持 `code`，核实回执时则必须对应到具体的 `attempt`。

| 要完成的工作 | 先读 | 运行时依据 |
| --- | --- | --- |
| 接入招聘来源或排查过期岗位 | [采集与检索](#采集与检索) | 来源日志、最近观测日、截止日和关闭标记 |
| 修改前端或联调服务 | [前端与请求](#前端与请求)、[HTTP 接口](#http-接口) | 浏览器请求和队列快照 |
| 调整简历内容、模板与审核 | [材料与简历](#材料与简历) | 事实出处、岗位版 JSON、PDF 及检查报告 |
| 接入新的表单控件 | [智能填表](#智能填表) | 当前窗口、识别批次、选中的字段及回读结果 |
| 处理重复投递或回执丢失 | [任务与投递](#任务与投递)、[恢复与核实](#恢复与核实) | 队列状态、阶段、归档副本、人工核实记录 |
| 做代码评审 | [验证与维护](#验证与维护) | 离线验收、已知差异、回归范围 |

## 系统边界

寻职台在每台电脑上独立运行。GitHub 共享代码，岗位库、简历、发件配置和浏览器会话按本机隔离。当前工作台没有团队账户、共享队列或自动收件箱同步。安装见 [README](../README.md)，分支与审查规则见 [CONTRIBUTING](../CONTRIBUTING.md)。

```mermaid
flowchart LR
  A["job_radar / OpenCLI / JobSpy"] --> B["jobs.py refresh"]
  B --> C[("jobs.sqlite")]
  C --> D["search / show / report"]
  C --> E["Flask 工作台"]
  U["浏览器 · 五个页面"] <-->|HTTP| E
  E <-->|选择、状态、偏好| F[("workbench.sqlite")]
  E --> G["批处理线程"]
  G --> H["简历生成与排版"]
  P["母版或原始资料"] --> H
  H --> J["结构化简历与 PDF"]
  J -->|预览和修订| E
  E --> K["辅助填表线程"]
  J -->|岗位版 JSON| K
  K -->|仅填所选项| L["官网表单"]
  G -->|确认投递后| M["归档并调用渠道"]
  J -->|核对 PDF 摘要| M
  M --> N["北森或 SMTP"]
  N -->|返回结果| M
  M --> O["每次尝试的独立归档"]
  M -->|当前状态| F
```

### 启动与依赖

| 入口或函数 | 输入 | 输出和副作用 |
| --- | --- | --- |
| [启动求职工作台.cmd](../启动求职工作台.cmd) → [launch_workbench.py](../launch_workbench.py) · `running()` | [本机地址](../config/workbench_address.py)，默认 `http://127.0.0.1:8717/` | 检查首页前 8192 字节中是否有主脚本。未运行时启动子进程，追加 `data/workbench.log`，轮询后打开浏览器 |
| [workbench.py](../workbench.py) · `build_app()` | 进程令牌、应用目录、数据库访问函数、共享线程池和助手实例 | 返回注册了七个蓝图的 Flask 应用。只构建应用不会执行数据库初始化 |
| `main() → init()` | [运行目录](../src/catalog/runtime.py)和配置端口 | Windows 上持有 `data/workbench.lock`，创建 Waitress 服务，初始化数据库并开始监听回环地址。HTTP 使用 6 个线程 |
| [http.create_app(ui, token, blueprints)](../src/api/http.py) | 静态目录、写请求令牌和蓝图列表 | 注册首页、资源、来源检查、响应头及异常转换 |
| [workbench_tasks.py](../src/application/workbench_tasks.py) | 项目目录、`WORKBENCH_DOC_PYTHON`、Codex、网络及浏览器依赖 | 给服务函数注入材料目录、文档解释器和渠道实现。现有脚本仍能通过此文件导入服务函数 |

批处理线程池和辅助填表线程池各自只有一个工作线程。前者把耗时任务排队后立即返回，后者让 Playwright 在同一线程中操作持久窗口，HTTP 请求等待本次动作完成。重启会丢失内存中的任务、令牌、SMTP 设置和填表会话，磁盘上的状态由启动恢复逻辑处理。

核心 Python 依赖见 [requirements.txt](../requirements.txt)，采集及文档扩展见 [可选依赖](../requirements-optional.txt)。工作台运行环境、文档解释器、Resume Matcher 后端环境彼此独立。OpenCLI 使用 [本地 npm 工程](../tools/opencli/package.json)，打印模板从 [构建入口](../tools/matcher-print/build.mjs) 打包。外部源码基线记录在 [upstream-versions.txt](../tools/upstream-versions.txt)。

## 数据模型

### 两个数据库

[岗位库建表](../src/catalog/storage.py)位于 `data/jobs.sqlite`。[工作台存储](../src/api/storage.py)用只读连接查询岗位库，用单独的连接管理 `data/workbench.sqlite`。两库通过应用层的 `code` 关联，没有跨库外键或跨文件统一事务。

| 表 | 标识与主要字段 | 写入者及使用方式 |
| --- | --- | --- |
| `jobs` | `code` 主键，`first, active` 和下文的 Job 字段 | `save` 合并岗位，`apply_visibility` 调整可见性。列表只展示有效且未过期的岗位 |
| `source_listings` | `listing_code` 主键，`code, region, source, url, normalized_url, signature, observed, role_key` | 一个来源条目对应一个统一岗位。多个来源可以共享一个 `code` |
| `radar_state` | `listing_code → closed` | 快照导入记录已关闭信息，保留历史编号 |
| `company_sizes` | `employer, employees, size, scope, evidence, checked` | 按公司名关联人数、统计口径与证据，未匹配时显示规模未知 |
| `metadata` | `key → value` | `radar_generation` 记录快照代次，`status` 保存来源消息数组的 JSON，`size_updated` 记录规模更新时间 |
| `items` | `code` 主键，单个岗位一行 | 选择、生成、审阅、投递共用当前状态。不能用行数统计累计尝试次数 |
| `preferences` | `key → value` | `template` 保存默认样式 |
| `submission_checks` | `attempt` 主键，`code, version, previous_note, resolution, checked_at` | 人工核实写入原说明、核实结论和核实时间 |

**Job 的内部表示**见 [model.Job](../src/catalog/model.py)。必填字段为 `region, source, ref, title, company, city, category, kind, url`。可选文本为 `posted, deadline, observed, degree, graduation, currency, period, description`，缺省为空串。薪资 `low, high` 为数字或空值。`first` 表示首次入库日，`posted` 表示发布日期，`observed` 表示来源观测日。展示时 `display` 将 CN/HK 转为大陆/香港，并补充 `pay` 字符串。

**Item 的读写字段**分为四组。

- `selected, status, note, stamp` 表示勾选状态、业务状态、说明和本地更新时间。取消勾选会保留原行。
- `folder, version, template_id, resume_engine` 指向当前产物。队列响应剔除本地目录，按预览文件数量添加 `pages`。
- `generation_started, generation_percent, generation_seconds` 对应启动秒时间戳、进度里程碑和耗时。进度由任务上报。
- `channel, recipient, subject, target_url, receipt, attempt, submit_phase` 保存投递目标、回执与尝试阶段。新提交生成随机尝试号，人工核实使用它拒绝旧页面请求。

### 文件与内存

| 位置 | 内容及生命周期 |
| --- | --- |
| `data/radar/`、`岗位简报/` | 本机快照、按日 Markdown、最新完整 CSV。更新简报不触发外部采集 |
| `个人材料/原始资料/`、`个人材料/master.json`、`个人材料/岗位双页底稿.json` | 原件、已整理事实、可复用的双语底稿。上传原件只保存文件，母版需要另行维护 |
| `投递材料/<code>/<uuid>/` | 生成工作目录。常见文件有 `岗位原文.json`、`事实出处.json`、`matcher.json`、`岗位版.json`、`payload.json`、`resume.docx`、`resume.pdf`、`check.json` 和 `pages/page-001.png`。可选文件因处理路径而异 |
| `投递材料/简历样例库/<方向>/<code>/revision-*/` | 在线修订或上传的终稿和样例元数据。切换样式使用源目录下的 `pdf-templates/` 缓存 |
| `投递材料/投递归档/<code>/<uuid>/` | 每次进入归档步骤后保留独立的 PDF 和 `投递记录.json`。归档目录 UUID 与数据库尝试号分别生成 |
| `data/网申浏览器/`、`data/辅助填表浏览器/` | 两种 Edge 持久配置，登录状态可能不同。均不应提交到 Git |
| 浏览器和服务内存 | 浏览器保存筛选和预设。服务进程保存 `TOKEN`、`MAIL`、`FACETS`、助手及任务池。页面刷新不会清除服务器进程中的发件设置 |

## 采集与检索

[命令入口](../jobs.py)和 [sources.py](../sources.py) 保留旧脚本导入方式。新增来源宜放在 `src/catalog/` 内。命令参数中的 `db` 指 SQLite 连接，`cfg` 是筛选字典。下列命令以虚构编号说明调用关系。

| 命令 | 调用顺序 | 可见输出或写入 |
| --- | --- | --- |
| `jobs.py refresh [--cached-radar]` | `refresh → discover_jobs → update_radar / sync_radar → save → apply_visibility → report` | 更新岗位、来源日志、规模和简报。缓存参数只跳过雷达下载，其他来源仍可能联网 |
| `jobs.py report` | `read_filters → search → report` | 本地重建 `岗位简报/YYYY-MM-DD.md` 和 `全部岗位.csv` |
| `jobs.py search --cities 深圳 --types 实习 --keywords 光模块 硅光 --limit 10` | `read_filters → search → display → line` | 打印匹配行，未指定上限时最多 30 行 |
| `jobs.py show CN-0123456789ABCD` | `detail(db, code)` | 打印详情 JSON。部分来源会尝试补正文 |
| `jobs.py jd CN-0123456789ABCD` | `detail → 写文件` | 输出 `投递材料/<code>/岗位原文.txt` 路径。正文缺失时停止并给出原文地址 |

### 来源函数

| 模块与输入 | 返回及处理 |
| --- | --- |
| [runtime.run_tool(tool, *args, timeout=300)](../src/catalog/runtime.py) | 调用当前解释器目录下的工具，返回标准输出和错误输出二元组。非零退出抛 `RuntimeError` |
| [discovery.discover_jobs()](../src/catalog/discovery.py) | 4 个线程并发执行 `opencli_batch()`、`linkedin_batch(searches)` 和各 JobSpy 查询，返回 `(list[Job], list[str])`。来源失败写诊断 |
| [opencli.opencli_data(platform, *args)](../src/catalog/opencli.py)、`opencli(*args, platform="boss")` | 解析 CLI 返回的数据。`boss_batch()` 返回岗位和日志，`frontpage_job(item)` 将前程无忧卡片转成 Job 或跳过 |
| [campus.campus_url(board, area, kind)](../src/catalog/campus.py)、`campus_jobs(board)` | 构造深圳或全国的实习、校招地址。智联使用 [zhaopin_cards.js](../tools/zhaopin_cards.js)，猎聘、牛客和实习僧使用 [campus_cards.js](../tools/campus_cards.js)。输出去重岗位列表和诊断 |
| [jobspy.jobspy_search(board, term, location, region, fetch_description=…)](../src/catalog/jobspy.py) | 解析逐行 JSON，返回岗位列表和警告文本。请求近 336 小时、每次最多 35 条。Indeed 覆盖大陆及香港，香港还查 SEEK。LinkedIn 单独处理限流与香港延迟重试 |
| [geography](../src/catalog/geography.py) · `locations(raw)`、`jobspy_city(raw, region)`、`campus_city(location, area)` | 将城市 JSON、平台位置文本或校招地点归一成城市名或空结果。`domestic_names()` 和 `city_aliases()` 供地区匹配使用 |
| [radar.stated_pay(text_db)](../src/catalog/radar.py)、`radar_jobs(conn, pay)` | 从有明确薪资标识和周期的文本生成岗位 ID 到上下限、币种、周期的映射，再逐条产出 Job。未标币种的大陆薪资按 CNY，香港保留未注明 |
| [sync.update_radar()](../src/catalog/sync.py)、[release_digests()](../scripts/radar_release.py) | 调用快照更新命令。遇到指定完整性清单错误时走发布页校验路径。更新失败时记录原因并尝试本地快照 |
| `sync_radar(db)`、`refresh(db, cached=False)` | 同一代读取岗位和正文库。代次变化才重新导入，返回同步说明。刷新用保存点隔离快照导入失败，合并其他来源后返回消息列表 |
| [company_sizes](../src/catalog/company_sizes.py) · `collect()`、`band(count)`、`refresh(db)` | 获取披露记录并按员工数分档。1–99 人为小厂，100–999 为中厂，1000 及以上为大厂。已有数据在 30 天内跳过更新 |

### 合并和查询

1. `Job.record()` 返回来源编号和字段字典。编号由区域前缀、连字符和 `source + "|" + ref` 的 SHA-256 前 14 位大写十六进制字符组成。
2. [storage.save(db, batch)](../src/catalog/storage.py) 先复用已知映射，再比对去除追踪参数的链接或足够长的正文签名。信息不全时可用 `role_key(company, title, city)` 对比近 14 天跨平台的非通用岗位。唯一匹配才复用编号，同时保留每条来源链接。
3. `apply_visibility(db)` 隐藏过期未观测的非雷达记录、已确认关闭且无有效雷达来源的记录和命中排除规则的企业。保留历史行供旧编号查询。检索时再按截止日过滤。
4. [query.read_filters(args)](../src/catalog/query.py) 将命令行参数覆盖到 [筛选条件](../config/筛选条件.json)。`search(db, cfg)` 返回游标，同组词用或，不同维度用且。按薪资下限匹配币种和周期，默认保留未知薪资。CLI 关键词匹配标题，网页还查公司和编号。
5. [digest.report(db, cfg)](../src/catalog/digest.py) 先向 CSV 写全部匹配行，再按每日推荐地域挑选 Markdown 内容。新增按 `first`，临期按当日至第七天。临时文件写完再替换目标文件。
6. [details.detail(db, code, fetch_missing=True)](../src/catalog/details.py) 返回展示字段、正文与 `sources`。雷达正文取自本机快照。允许补全时，BOSS、前程无忧缺失的正文可通过 OpenCLI 回填。[catalogue.get_job](../src/api/catalogue.py) 追加规模、渠道和目标信息。香港 SEEK 或 Indeed 记录只有在同公司同岗位唯一匹配有效官方岗位页时才采用 `official` 路径。

## 前端与请求

[主页面](../ui/index.html) 使用原生 ES 模块。[app.js](../ui/app.js) 依次加载元数据、队列和保存的岗位页，再按 URL 片段切换视图。打开 `#history` 仍会先初始化岗位广场。只在待投递或投递记录页可见时每 3.5 秒刷新一次队列。

| 页面与代码 | 输入和入口 | 输出及状态 |
| --- | --- | --- |
| [api.js](../ui/api.js)、[dom.js](../ui/dom.js) | `loadMeta()`，`api(path, body?)`，`html(s)`，`external(url, label)` | 缓存令牌，有 body 时以 JSON 或 FormData 发送 POST。返回解析后的 JSON，失败抛错。DOM 工具转义文字、构造链接和提示 |
| `#browse` · [browse.js](../ui/browse.js) | `initBrowse(metadata)`、`search(page)`、`show(code, mobile)` | 绘制筛选、分页、岗位详情和移动端视图。浏览器 `job-filter` 存筛选，`job-presets` 存预设，与 CLI 文件分开 |
| [queue.js](../ui/queue.js) | `choose(code, on)`、`loadQueue()`、`onQueueChange(handler)` | 选择操作返回成功布尔值。加载用递增编号丢弃迟到响应，映射 `assisting` 后发出 change 事件 |
| `#queue`、`#history` · [applications.js](../ui/applications.js) | `renderQueue()`、`renderHistory()`、`confirmRows(rows)`、`resolveResult(result)` | 同一份队列按状态分组，渲染卡片、收件信息和回执。确认框冻结岗位到版本的映射，核实动作带上尝试号 |
| [resumes.js](../ui/resumes.js) | `generateResumes(rows, update)`、`showRevision(row)`、`saveRevision(row, body)`、`previewResume(e)` | 生成或重做、编辑或上传，刷新版本后展示逐页预览和 PDF 链接 |
| [assist.js](../ui/assist.js) | `startAssist(code)`、`initAssist()` | 窗口内维护当前岗位、会话号、预览令牌和来源选择，展示写入与跳过数 |
| `#templates` · [templates.js](../ui/templates.js) | `setTemplateJob(code)`、`loadTemplates()`、`initTemplates(openTab)` | 无目标时设置默认模板，指定岗位时对当前简历换版，成功后重新读取队列 |
| `#profile` · [profile.js](../ui/profile.js) | `loadProfile()`、`initProfile()`、`librarySelection()` | 在分类、项目和文件之间导航，上传原件，保存或清除发件设置 |
| 独立静态页 | [深圳岗位页](../ui/shenzhen-intern.html) 和 [intern-round.js](../ui/intern-round.js)，[模板展示页](../ui/reactive-templates.html) 和 [reactive-templates.js](../ui/reactive-templates.js) | 前者用页面中的固定岗位编号调用选择接口，后者展示静态预览。主模板选择以运行时模板接口为准 |

公共布局由 [style.css](../ui/style.css) 提供。投递、填表、模板和材料样式分别在 [applications.css](../ui/applications.css)、[assist.css](../ui/assist.css)、[templates.css](../ui/templates.css) 和 [profile.css](../ui/profile.css)。独立预览使用 [reactive-templates.css](../ui/reactive-templates.css)。

## HTTP 接口

本节按 Flask 的路由模板列出 12 个 GET 和 10 个 POST，包括首页和静态资源。尖括号表示路径变量。表中对象使用字段简写，`?` 表示可选。除文件下载、静态资源和表单上传外，使用 JSON。

- 先请求 `GET /api/meta`。非 GET 需要当前进程的 `X-Workbench` 令牌，并且 `Origin` 必须与当前请求来源一致。允许主机为 localhost 和 127.0.0.1，请求体上限 16 MiB。
- 错误通常为 `{"error":"说明"}`。输入或业务条件不符合通常返回 400，来源错误返回 403，资源不存在返回 404，状态冲突返回 409。未捕获异常记录服务日志并返回 500。队列跳过不合格岗位也可能返回 200 和零入队数。
- `ui/api.js` 仅对选择操作的 403 尝试刷新令牌再重试一次。服务重启后其他操作应刷新页面并重新核对，不自动重发提交请求。

### 查询、队列与任务

| 方法及路径 | 输入 | 成功响应或副作用 |
| --- | --- | --- |
| `GET /` | 无 | `ui/index.html` |
| `GET /assets/<path:filename>` | 相对静态资源路径 | UI 脚本、样式、静态页或图片 |
| `GET /api/meta` | 无 | `{groups, facets, degree_aliases, stamp, refresh_status, size_rule, token}`。统计按数据目录、库修改时间和本地日期缓存 |
| `GET /api/jobs` | 查询参数见下文 | `{rows, total, page}`，每页最多 20 条。列表不含完整正文 |
| `GET /api/job/<code>` | 统一岗位编号 | 详情对象，含 `sources, description, size_info, host, channel, recipient`，可含 `official, apply_description`。该入口关闭 OpenCLI 补正文 |
| `GET /api/queue` | 无 | `{rows, typical_seconds, assisting}`。行含当前项、公司、标题、链接及页数。耗时取最近 30 条正耗时记录中仍有用时文件者的中位数，无样本为空 |
| `POST /api/select` | `{code, selected: boolean}` | `{ok:true}`。按编号插入或更新勾选位，保留已有业务状态 |
| `POST /api/queue/clear` | `{codes: string[]}` | `{removed: number}`。对确认时的编号去重，再在事务中跳过忙碌和正在填表的项目 |
| `POST /api/queue/resolve` | `{code, attempt, result}`，结果为 `sent` 或 `not_sent` | `{status}`。只接受当前待核实的尝试，记录结论，不触发再次提交 |
| `POST /api/batch/<action>` | `{items: {code: version}, template?}`，动作见下表 | `{queued: number}`。后台任务另行执行，经队列查询结果 |

`GET /api/jobs` 支持重复参数 `region, category, graduation, kind, degree, size`。城市 `city` 接受逗号、中文逗号或顿号分隔。`q` 搜标题、公司或完整编号。`since` 限定最早发布日，`until` 限定最晚截止日，均使用 YYYY-MM-DD。`known=1` 排除薪资未知，`min` 配合 `currency` 和 `period`，默认 CNY 和 monthly。`order` 取 `recent`、`closing` 或 `seen`，`page` 从 1 开始。

| 批处理动作 | 条件 | 执行结果 |
| --- | --- | --- |
| `generate` | 已选，非忙碌，未被助手占用，跳过已有可预览版本。首次生成传空版本串 | 采用请求模板或默认模板，尝试复用终稿或生成 |
| `regenerate` | 请求恰好一项，状态可预览且版本匹配 | 优先沿用该岗位模板，上传 PDF 时改用默认模板。失败保留旧稿 |
| `submit` | 已选，有匹配版本，Resume Matcher 引擎，状态为可预览或需处理，渠道为北森网申或招聘邮箱 | 生成尝试号，排入实际投递任务。需要用户在页面确认 |

### 材料、模板、修订和填表

| 方法及路径 | 输入 | 成功响应或副作用 |
| --- | --- | --- |
| `GET /api/materials` | 无 | `{groups, files, sender}`。项目分组和扁平文件列表，不返回密码 |
| `GET /api/materials/file/<key>` | 原件相对路径的摘要 | 重新枚举原件，匹配后下载文件 |
| `POST /api/materials` | multipart 的 `file, category?, project?` | `{name}`。支持 docx、pdf、txt、md、json，重名时增加随机后缀 |
| `POST /api/mail` | `{sender, host, port?, password}`，端口默认 465 | `{ok:true}`。没有 sender 时清除进程内设置。保存时不验证登录 |
| `GET /api/templates` | 无 | `{templates:[{id,label,pages,preview,pdf}],default_template}`。仅列出具有完整样张的模板 |
| `GET /api/template/sample/<key>/<ext>` | 模板 ID 和 `pdf` 或 `preview` | 样例 PDF 或预览 PNG |
| `POST /api/template/default` | `{template}` | `{ok:true,default_template}`，更新偏好 |
| `POST /api/template/apply` | `{code,version,template}` | `{ok:true,version,template}`。渲染后再次检查旧版本和状态再切换 |
| `GET /api/revision/<code>/<version>` | 已选、可预览的结构化版本 | `{fields:[{label,text}]}`，顺序与保存契约一致 |
| `POST /api/revision/<code>/<version>` | JSON `{fields:string[]}`，或 multipart 的 `pdf` | `{version}`。返回新 PDF 摘要，旧版本请求可能失效 |
| `GET /api/file/<code>/<version>/<ext>` | 当前版本，扩展项为 `pdf`、`docx`、`page-001.png` 等 | 返回当前产物。上传终稿通常没有 Word。这个接口不枚举历史归档 |
| `POST /api/assist/<action>` | `open, scan, fill, close` 四个动作 | 同步返回本次会话、预览、写入计数或关闭结果，详见[智能填表](#智能填表) |

### 一次不提交的联调示例

下表使用虚构数据。`v1` 代表上一次队列响应中的完整 PDF 摘要，调用方必须原样回传。

| 顺序 | 请求或操作 | 结果 |
| --- | --- | --- |
| 1 | `GET /api/jobs?region=CN&city=深圳&kind=实习&q=光模块` | 从 `rows` 取目标 `code`，再读详情 |
| 2 | `POST /api/select`，正文 `{"code":"CN-0123456789ABCD","selected":true}` | 首次选择新增“已选”行 |
| 3 | `POST /api/batch/generate`，正文 `{"items":{"CN-0123456789ABCD":""}}` | `{"queued":1}` 只说明接受任务 |
| 4 | `GET /api/queue` | 找到同编号行。进入“可预览”后读取 `version`，若为“需处理”则查看 `note` |
| 5 | `GET /api/file/CN-0123456789ABCD/v1/pdf` | 检查实际 PDF。改稿后重新读取版本再预览 |

## 材料与简历

### 输入来源与路径选择

[材料入口](../src/api/profile.py)调用 [material_library.py](../src/resume/material_library.py)。`originals()` 枚举个人材料目录及根目录中符合规则的文件，跳过链接和临时文件。`file_key(path)` 用相对路径生成标识，文件改名会改变标识。`grouped_files(paths)` 返回分组树和文件列表，每条文件记录有 `name, path, size, id`。分类取自 `data/material-categories.json`，未配置时使用待归类组。

```mermaid
flowchart TD
  A["生成或重新生成"] --> B{"首次生成路径且存在可复用终稿"}
  B -->|满足| C["复用终稿目录"]
  B -->|不满足| D{"有 master.json"}
  D -->|有| E{"双页底稿摘要匹配"}
  E -->|匹配| F["快速路径 · 摘要和局部改写"]
  E -->|不匹配| G["母版按经历 ID 拆为证据"]
  D -->|无| H["原件解析与摘录"]
  G --> I["完整路径 · 取证和改写"]
  H --> I
  I --> J["Matcher 校验、保存、回读"]
  F --> J
  J --> K["生成 Word / PDF / 预览图及检查结果"]
  C --> L["记录当前目录和 PDF 摘要"]
  K --> L
  L --> M["可预览"]
```

| 函数与输入 | 返回、落盘和约束 |
| --- | --- |
| [resume_examples.py](../src/resume/resume_examples.py) · `direction(title,category)`、`title_key(title)`、`matches(root,job)` | 归一岗位方向与标题，筛选同地区的候选样例并排序。相似样例可用于参考修改意见 |
| `reusable(root,job,template,master)` | 返回 `(folder,example)` 或空值。要求双页、母版文件摘要和 PDF 摘要一致、标题归一后相等、模板匹配或为上传终稿、正文相似度至少 0.88。跨公司再检查旧公司名称是否残留 |
| [src.resume.resumes.make_resume](../src/resume/resumes.py) | 接收 `job, template, progress`，另注入输出根目录、个人材料目录、文档解释器、模型回调和文件枚举函数。返回版本目录 Path。正文为空则要求补充原文 |
| [matcher_evidence.py](../src/resume/matcher_evidence.py) · `document_parts(path)`、`excerpts(path,terms,overview)` | 逐段产出位置及正文，按岗位词和代表性摘录，返回文本与截断标志。覆盖文本、PDF、Word、PPTX、XLSX 等可读内容 |
| `collect_evidence(job,files,directory,codex_json,doc_python)` | 返回来源到文本的映射，写 `材料取证记录.json`。无可读原文会停止生成。已有母版时优先使用母版字段和经历 ID |
| [codex.find_codex()](../src/application/codex.py) 和 `codex_json(prompt,folder)` | 依次检查运行时指定路径、PATH 和 Windows 打包应用。通过标准输入交给临时只读 CLI 会话，在目录中读取 JSON 响应，超时 600 秒。生成简历的请求可包含个人材料 |
| [resume_sections.matcher_sections(resume,english)](../src/resume/resume_sections.py) | 统一自定义栏目与内置栏目元数据，输出结构化简历字典，供 Matcher 校验或保存 |

### 快速路径与完整路径

**快速路径**使用 [resume_fast.py](../src/resume/resume_fast.py) 和 [matcher_session.py](../src/resume/matcher_session.py)。`load_base(master,job)` 对照 `digest_master(master)` 的内容摘要，未命中返回空值。命中后取所需语言的底稿，按最新母版刷新姓名、邮箱和区域电话。`language(job)` 优先读取明确的简历语言要求，香港默认英文，大陆默认中文。明确实习时仅写六个月期限，不写具体到岗日期。

`prompt_for(job,data)` 生成改写请求。`prepare(job,data,result)` 检查摘要、关键词、条目 ID、句子下标、数字和工具名，输出 `{summary,keywords,edits}`。`generate(...)` 写入 `重点.json` 和 `底稿.json`。保存阶段校验失败或出现正文保留问题时尝试退回原文，只改摘要。导出后 `run_session(folder,"verify")` 比较保存内容与岗位版，使用实际 PDF 调用 `verify_resume` 和 `parse_check_file`。页数、文字层、乱码或截断检查失败会中止。成功时写入 `用时.json`。

**完整路径**在 [matcher_bridge.py](../src/resume/matcher_bridge.py) 实现。`tailor_job(job,directory,evidence,codex_json,fit_feedback,progress)` 接收岗位、证据映射、回调和上一轮排版反馈。模型先给出 `{resume_data,keywords,evidence}`，证据项包含 `claim,source,quote`。代码去除空白后核对摘录是否在来源中，允许一次修正，不支持的引用会中止。这项检查只能证明摘录存在，仍需人工核对表述是否准确。

`run_matcher(tool,store=…,**args)` 将 JSON 经标准输入交给独立后端，解析标准输出，按目录隔离 Matcher 数据。调用顺序为 `create_master_resume → get_resume → add_job → validate_tailored_resume → save_tailored_resume → get_resume`。首次校验未通过可请求改写。保存时 `track_application=False`。返回回读后的实际岗位版，输出 `matcher.json`。完整路径允许一次页数反馈重写，最终执行 `parse_check_file`。本版本中，显式调用 `verify_resume` 的是快速路径。

### 输出与改稿

| 模块和函数 | 输入 → 输出 |
| --- | --- |
| `matcher_bridge.export_review(directory,resume_data,doc_python,template)` | 保存 `岗位版.json`，调用文档子进程生成 Word 和联系方式载荷，再按样式生成 PDF，返回目录 |
| [matcher_render.render_resume](../src/resume/matcher_render.py) | `resume_data, docx_path, engineering` → 写可编辑 DOCX。工程样式使用 Word 转 PDF 路径 |
| [matcher_templates.render_template](../src/resume/matcher_templates.py) | `resume_data, template_id, pdf_path` → 使用本地构建的打印页面和 Edge 写入 PDF。[modern-cn.js](../tools/matcher-print/modern-cn.js) 提供中文样式 |
| [resume_styles.py](../src/resume/resume_styles.py) · `style_folder(source,style)`、`render_variant(source,style,doc_python)` | 按结构化内容摘要和样式计算目录，在同目标锁内生成或复用，返回目标目录。默认样式 `swiss-single`，用户偏好可覆盖 |
| `check_pages(folder,uploaded=False)` | 读取 PDF，生成预览图和 `check.json`。结构化产物检查姓名、邮箱及空白页，上传版另外保存 `终稿文字.json` |
| [revisions.editable_fields(data)](../src/api/revisions.py) | 逐项产出 `(显示名,所属对象,字段键)`，覆盖简介、教育、工作、项目、自定义栏目和技能。POST 按 GET 原顺序写回，列表按换行拆分 |
| [templates.default_template(db)](../src/api/templates.py) | 从 `preferences` 读取默认模板，未设置则使用代码默认值。修改默认模板不会重排已有版本 |

换版、改稿或上传后，服务在短事务中重新检查版本和状态，成功才切换目录指针。上传 PDF 会复制旧 `payload.json`，并设置 `template_id=uploaded-pdf`。它不会从新 PDF 重建结构化联系方式。若在终稿上改过电话或邮箱，应额外核对网申表单内容。

**独立命令行工具**见 [resume_flow.py](../scripts/resume_flow.py)。输入为岗位编号或 UTF-8 原文文件，另需 `--master` 和 `--python`。`prepare` 校验母版并输出选材建议，`build` 需要显式 `--select` 经历编号，构建并检查 Word、PDF 和载荷。该路径调用 [resume-workbench 脚本](../tools/skills/resume-workbench/scripts/resume.py)，与网页使用的 Matcher 路径分开。其 [rw 目录](../tools/skills/resume-workbench/scripts/rw) 集中管理导入、选材、排版、导出、质量检查和工作区工具。

## 智能填表

[assist 蓝图](../src/api/assist.py)只接受已勾选、具有有效版本的北森网申岗位，状态为“可预览”或“需处理”。[form_session.verified_resume(row,job)](../src/assistant/form_session.py) 核对招聘主体、目标 URL、`.zhiye.com` 子域、目录、结构化文件和 PDF 摘要，返回 `(target, resume)`。上传 PDF 无法进入这个流程。

| 动作 | 请求字段 | 返回字段和影响 |
| --- | --- | --- |
| `open` | `code,version` | `{session,site}`。启动专用 Edge 并核对页面中的公司和职位。已有同岗窗口可复用 |
| `scan` | `code,version,session,ai?` | `{token,warning,rows}`。新识别替换前一份预览。每行提供 `label,heading,required,value,source,skip,ai,choices` |
| `fill` | `code,version,session,token,indices,choices?` | `{filled,skipped}`。indices 为从零开始的行号，choices 如 `{"2":"教育 2"}`，值必须来自该行的候选来源 |
| `close` | `session` | `{closed:true}`。关闭上下文并释放本次占用，不清除持久登录目录 |

```mermaid
sequenceDiagram
  participant U as 用户
  participant A as 工作台
  participant W as Assistant 单线程
  participant B as Edge 官网
  U->>A: 选择岗位并打开
  A->>W: open(code, version)
  W->>B: 验证目标页
  W-->>A: session, site
  U->>B: 登录并打开申请表
  A->>W: scan(session, ai)
  W->>B: 读取可见控件元数据
  W-->>A: token, rows, warning
  U->>A: 核对并勾选字段和经历来源
  A->>W: fill(token, indices, choices)
  W->>B: 重新检查字段并写入、回读
  W-->>A: filled, skipped
  U->>B: 核对、上传、决定是否提交
```

1. `Assistant.command(action,body,load)` 在助手线程上执行。它校验会话和版本，使用浏览器上下文中最后一页，检查当前来源。一次只能占用一个岗位。
2. [form_assist.Review(page,resume,ask)](../src/assistant/form_assist.py) 从页面前 250 个 input、select、textarea 中筛出可用控件。浏览器脚本返回标签、分组、选项、是否已经填写等元数据。已有输入以是否为空表示。
3. [form_matching.records(resume)](../src/assistant/form_matching.py) 输出 `{basic,education,work,project}` 四组候选行。`dates(text)` 提取年月，`field_value(meta,key,row)` 生成候选字符串。多段经历按分组和出现次序匹配，已有行也占序号。
4. `plan(metas,resume,ask=None)` 原地补充候选和跳过原因，返回警告字符串。跳过已有值、敏感字段、跨站表单、声明、文件等。用户启用 AI 后，`classify(labels,ask)` 只对最多 40 个符合格式的未知短标签分类，输出受规则表限制，模型失败保留本地结果。
5. `Review.preview()` 返回本次识别令牌与行数据。`Review.fill(token,indices,choices)` 从服务端候选中取值，消费令牌后逐项确认 URL、控件属性和空值状态，再写入并回读检查。动态选项变化可能造成部分跳过，需重新识别。

**操作边界**包括三种不同凭据。服务请求头令牌用于本机写操作，`session` 标识当前浏览器会话，`token` 只对应一次页面预览。填表不点击最终提交，也不更新投递成功状态。官网可能自动保存草稿。

## 任务与投递

[queue.py](../src/api/queue.py) 管理选择和核实，[batch.py](../src/api/batch.py) 在 `BEGIN IMMEDIATE` 事务内检查资格并写入忙碌状态。事务结束后才向线程池提交任务。[worker.execute_one(code, action, template, …)](../src/api/worker.py) 使用注入的 `state, update, get_job, mail_settings` 执行单岗工作。它通过数据库和文件报告结果，不向原 HTTP 调用返回最终结果。

```mermaid
stateDiagram-v2
  [*] --> Selected
  state "已选或待生成" as Selected
  state "生成中" as Generating
  state "可预览" as Ready
  state "需处理" as Fix
  state "投递中" as Sending
  state "待核实" as Unknown
  state "已提交或邮件已发送" as Done
  Selected --> Generating: 生成
  Generating --> Ready: 生成成功或重做失败保留旧版
  Generating --> Fix: 首次生成失败
  Generating --> Selected: 无旧稿时重启
  Ready --> Generating: 重新生成
  Fix --> Generating: 重新处理
  Ready --> Sending: 确认版本
  Fix --> Sending: 具备有效版本且再次确认
  Sending --> Done: 获得提交结果
  Sending --> Fix: 提交前失败或明确拒绝
  Sending --> Unknown: 可能已提交但结果不明
  Unknown --> Done: 人工确认成功
  Unknown --> Ready: 人工确认未投且有有效版本
  Unknown --> Selected: 人工确认未投且无可用版本
```

### 投递路径

| 位置 | 输入 | 输出或副作用 |
| --- | --- | --- |
| [channels.route(job)](../src/application/channels.py) | 目标 URL、岗位正文 | 返回 `(channel,recipient)`。JobsDB 和 Indeed 指定子域走原文。其余先找明确投递指令旁的唯一邮箱，再判断北森子域，否则原文办理 |
| `public_url(url)`、`page_text(url)`、`verify_identity(text,job)` | 目标地址、招聘页文本、岗位名称和公司 | 检查公开 HTTPS 目标。网页读取限制重定向和响应大小。身份检查要求公司和岗位均出现，命中关闭提示时转人工 |
| [archive.digest(path)](../src/application/archive.py)、`archive_submission(job,item,folder,output=…)` | 当前目录、队列版本、岗位 | 重新读取并核对 PDF 字节，返回 `(archive,record)`。写入 PDF 副本和初始待核实记录 |
| [email_delivery.mail_contents](../src/application/email_delivery.py) | `job,recipient,profile,path,sender` | 构造含主题、Message-ID 和 PDF 附件的 EmailMessage。当前正文模板为中文 |
| `apply_email(job,recipient,profile,path,mail,…)` | 归档 PDF、发件配置、网页读取和提交前回调 | 重读原文并核实唯一邮箱，SMTP SSL 登录后发送。返回 `("邮件已发送",Message-ID)`。该结果不代表对方阅读或录取 |
| [site_delivery.apply_site](../src/application/site_delivery.py) | `job,profile,pdf` 与注入的浏览器目录、地址检查和提交前回调 | 使用专用 Edge 核对域名、岗位和公司，必要时限制申请入口为只读导航，再调用 `submit_form` |
| `submit_form(page,profile,pdf,before_submit=…)` | 页面、姓名/电话/邮箱、归档 PDF | 支持带单个文件输入的唯一表单。发现验证码、额外附件或缺少有效提交条件时转人工。点击后等待成功文案，返回 `("已提交",回执文本)` 或抛出结果不确定异常 |
| `write_submission(archive,record,status,receipt)` | 归档目录、记录对象、状态、回执或说明 | 原地更新记录，先写临时文件，再用 `os.replace` 替换 `投递记录.json`。随后 worker 更新数据库 |

用户确认时冻结 `code → version`。后台再检查岗位是否有效、是否过期、文件内容摘要、渠道、收件人和目标 URL。通过后先归档，再把归档副本交给渠道。原文办理的岗位需要自行打开招聘页。助手窗口中的人工提交也不会自动回传本地成功回执。

### 恢复与核实

提交分两个阶段。`preparing` 表示已入队，尚未进入最终发送步骤。`before_submit()` 在点击提交或调用 SMTP 发送前持久化 `sending`。这两个标记用于判断服务中断后能否安全重试。

| 中断或结果 | 代码处理 | 用户可见行为 |
| --- | --- | --- |
| 启动发现“生成中” | [storage.init](../src/api/storage.py) 检查旧版本和引擎 | 有可用 Matcher 旧稿则恢复可预览，否则回待生成 |
| 启动发现“投递中” | preparing 转需处理，其余包括旧记录转待核实 | 不自动重放投递 |
| 提交前出错或明确需要人工输入 | [NeedsInput](../src/application/errors.py) 或提交前的普通异常 | 需处理，查看原因并核对后再操作 |
| 发送中断、点击后回执丢失 | `Uncertain` 或进入发送步骤后的非 NeedsInput 异常 | 待核实，阻止直接重投 |
| 人工确认已提交 | `resolve_submission()` 校验当前状态和 attempt | 写入核实表，按原渠道转已提交或邮件已发送 |
| 人工确认未提交 | 同一事务写核实结果并恢复选中 | 有对应 Matcher 版本则回可预览，否则回已选。需重新确认才会再投 |

**待投递和投递记录的关系。** `GET /api/queue` 读取勾选项以及已提交、投递中、邮件已发送、待核实四类状态。前端把这四类放进投递记录，其他已勾选项归入待投递。“生成中”留在待投递且受清空保护。即使某项取消勾选，四类跟踪状态仍能显示。查询还需要找到对应岗位行。

**归档和核实的关系。** 人工核实只更新 `items` 和 `submission_checks`，不会重写原归档 JSON。归档描述当时发生了什么，工作台展示后续核实结果。核对时应同时查看两者。当前 `/api/file` 按队列中的目录和版本取文件，归档副本需到归档目录查找。

## 跨模块函数契约

下面的类型用于说明调用边界。实际实现以普通字典、SQLite 行、Path 和回调传递数据。返回 None 的函数通常通过文件、数据库或传入的可变对象交付结果。

| 调用方 → 被调用函数 | 输入约定 | 返回值和调用方责任 |
| --- | --- | --- |
| jobs → `connect(data_dir=None)` | 可写数据目录，省略时使用项目 data 目录 | 返回 SQLite 连接并准备表和索引。调用方结束事务并关闭连接 |
| sync → `save(db,batch)`、`apply_visibility(db)` | 可写连接、可迭代的 Job 对象 | 两者均返回 None。前者写岗位与来源，后者重算隐藏条件，外层刷新事务负责提交 |
| query → `degree_clause(db,selected)` | 连接和选中学历字符串集合 | 返回 SQL 条件与绑定值列表。没有可匹配的库内学历时返回恒假条件 |
| catalogue → `metadata(data,catalogue,cached)` | 目录、只读连接工厂、旧的二元组缓存 | 返回新的 `(cache_key,facets_and_counts)`，由工作台保存。HTTP 层单独加入请求令牌 |
| workbench → `state(path)` 与 `catalogue(data)` | 状态库文件和岗位库目录 | 前者是上下文管理器，正常退出提交，异常退出回滚，最后关闭。后者返回只读连接，用 `closing` 关闭 |
| worker → `update(state,code,**changes)` | 状态连接工厂、岗位编号、内部指定的变化字段 | 返回 None，写当前行及秒级时间。进度回调 `progress(message,milestone)` 只上报已经到达的最高里程碑 |
| worker → `make_resume(job,template=None,progress=…)` | 详情字典，含 code、title、company、description、region 和 url。模板是样式 ID | 返回版本目录。worker 从 `payload.json` 读取 profile，从 `resume.pdf` 计算 version，并记录渠道 |
| 简历服务 → `codex_json(prompt,folder)` | 提示词字符串和存在的工作目录 | 返回解析后的 JSON。调用方分别校验简历证据、改写计划或标签分类，不能直接把模型输出当作表单填写值 |
| 快速路径 → `prepare(job,data,result)` | 结构化底稿与模型返回的 focus、keywords、projects、skills、competition_first、edits | 原地调整项目、技能和栏目顺序。仅检查前两条编辑建议，将合格的条目 ID 转为数组索引，返回摘要、关键词及改写计划 |
| 导出 → `build_documents(directory)` | 目录内的岗位版 JSON，子进程参数控制工程版或仅 Word | 写入 DOCX 和 `payload.json`。工程版另执行 Word 转 PDF、预览和质量检查。失败以异常或子进程非零退出报告 |
| 助手 → `validate_employer(job)`、`verified_resume(row,job)` | 公司、标题、描述、地区、当前版本行、网址与渠道 | 前者命中排除条件时抛 ValueError。后者返回目标地址和岗位版字典，任何核对失败均不启动填写 |
| 识别 → `key_for(label)`、`field_value(meta,key,row)` | 控件标签、元数据和某一段经历 | 前者返回标准字段键或空值。后者返回可写字符串或空串，检查长度、日期格式、姓名语言和下拉项唯一性 |
| 渠道 → `before_submit()` | 无参数，捕获本次 code 和 attempted | 返回 None，先更新数据库阶段，再标记本次调用已进入发送步骤。渠道必须在外部提交动作前调用 |

### 一个岗位的字段流转

| 来源 | 中间形态 | 最终读取位置 |
| --- | --- | --- |
| 平台记录的 source、ref、region | 原始 listing_code → 来源映射 → 统一 code | 工作台 `items.code`、简历目录及归档目录。后续请求使用统一编号 |
| 招聘链接和正文 | `url,description`，必要时附加 `official,apply_description` | 简历服务读取 description，渠道选择优先用匹配的官方信息，worker 将目标写到 target_url 并在提交前重核 |
| 母版的 profile 和经历 | 岗位版 `personalInfo,education,workExperience,personalProjects,additional` 等 | 排版读取结构化正文。填表读取 basic、education、work 和 project 四类候选行 |
| 岗位版 `personalInfo` | `payload.json` 中的 `profile.name, profile.email, profile.phone` | 网申适配器和邮件构造函数读取。自动提交使用的联系信息与用户在辅助窗口临时修改的内容独立 |
| 预览目录中的 PDF 字节 | SHA-256 → `items.version` → 确认框中的版本映射 | 提交前重新计算摘要，归档再次核对并复制，渠道使用归档 PDF |
| 渠道返回的二元组 | `(status,receipt)` → 归档记录和当前队列行 | 投递记录卡片。人工核实使用 `attempt` 关联旧说明和新结论 |

## 验证与维护

### 测试范围

| 测试入口 | 验证内容 |
| --- | --- |
| [test_job_catalog.py](../tests/test_job_catalog.py) | 来源去重、编号保留、关闭状态、地点、薪资、CLI 兼容性 |
| [test_clear_queue.py](../tests/test_clear_queue.py) | 初始化、清空时的并发状态变化和受保护记录 |
| [test_form_assist.py](../tests/test_form_assist.py) | 教育和多段经历、选项歧义、字段排除、AI 回退、失效请求和跨来源检查 |
| [test_matcher_evidence.py](../tests/test_matcher_evidence.py)、[test_resume_fast.py](../tests/test_resume_fast.py) | 证据覆盖、母版变更、联系方式、双语和实习期限 |
| [test_submission_status.py](../tests/test_submission_status.py) | 提交前中断、点击后中断、重启恢复、旧尝试号和重复提交 |
| [test_workbench_cli.py](../tests/test_workbench_cli.py)、[test_workbench_modules.py](../tests/test_workbench_modules.py) | CLI 查找、路由及写请求保护、静态模块、浏览器目录配置和双页约束 |
| [web_acceptance.py](../tests/web_acceptance.py) · `ui` | 临时数据库、桌面和移动端、筛选、预览、模拟表单及邮件、版本锁和人工核实 |

[CI](../.github/workflows/checks.yml) 在 Windows 上运行单元测试并检查 UI 脚本语法。浏览器验收需要本地 Edge，需另行运行。以下命令均在项目根目录执行。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -v
Get-ChildItem ui -File -Filter '*.js' | ForEach-Object { node --check $_.FullName }
.\.venv\Scripts\python.exe -X utf8 -m tests.web_acceptance ui
.\.venv\Scripts\python.exe -X utf8 -m tests.test_form_assist --browser
```

本次以 `76872d1` 的临时副本运行上述检查，35 项单元测试、12 个 JS 文件语法检查和两组离线浏览器验收通过。未对真实账户执行网申、发信、岗位刷新或模型生成。单独的 `web_acceptance.py generation` 仍使用旧样例和一页断言，未纳入上述通过范围。

### 需要团队留意的差异

| 现状 | 影响和建议 |
| --- | --- |
| 自动生成要求两页，模板换版和上传终稿的 `require_job_page_count` 允许一至两页 | 如果所有最终投递均须双页，应在提交前补统一页数检查，并同步更新旧验收样例 |
| 队列状态在前后端分别列举 | 增加新状态时一并核对 `storage.BUSY`、队列查询、`ui/queue.js`、独立岗位页和恢复测试，避免记录消失或可重复提交 |
| 提交尝试号和归档目录各自生成，人工核实只写库 | 建议后续在归档 JSON 加入 attempt 字段，用同一编号串起渠道结果和人工核实。保留原始回执 |
| 通用投递与辅助填表分别核验招聘主体，覆盖字段不同 | 修改企业排除策略时同时检查采集可见性、助手和最终发送路径。可将检查统一到渠道操作之前 |
| CLI 与网页各自实现筛选 | 网页按公司或标题搜索，CLI 关键词只查标题。薪资、日期和地区规则变更时两条路径应分别测试 |
| 运行时有多个数据时间 | `src.catalog.runtime.DAY` 使用导入时的 UTC+8 日期，网页按当前本机日期查询。长驻进程跨日时应注意二者差异。定期刷新依赖外部调度 |
| 处理个人材料时模型调用和本地文件读写并存 | 简历生成可将岗位和经历交给模型，填表分类只传候选短标签。避免提交材料、登录资料、模型输出、数据库或真实投递日志 |

### 扩展入口

- **新增采集源**。先返回统一 Job 和诊断列表，接入 discovery，补充缺字段、重复观测、跨源合并及下架测试。不要让单一来源失败造成其他岗位丢失。
- **新增投递渠道**。同步更新路由、前端 ready 判断、批处理准入和 worker 分发。外部动作前调用 `before_submit`，回执丢失转待核实。至少覆盖未点击、已点击无回执、已成功三个用例。
- **新增网申字段**。先扩展匹配规则和数据来源，再核对已有值保护、敏感字段、候选来源选择与回读。测试使用虚构表单。
- **新增简历模板**。同步模板目录、打印构建和样张。分别验证自动生成、在线修订、换版和 PDF 预览。只修改前端卡片不会让缺少样张的模板出现在接口中。
