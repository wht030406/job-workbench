# 团队协作

从最新的 `main` 建短期分支。一个改动对应一个 PR。先在 Issue 中约定负责人和修改范围。多人并行开发时按下表划分模块，共用的接口、队列状态和数据结构先对齐。

```powershell
git switch main
git pull --ff-only
git switch -c feat/queue-filter
# 修改后检查文件列表，只暂存本次涉及的代码
git status --short
git add ui/applications.js
git diff --cached
git commit -m "为待投递列表增加筛选"
git push -u origin HEAD
```

请将分支推送到 GitHub，创建目标为 `main` 的 PR。仓库所有者 @wht030406 可以直接更新主线。其他成员的 PR 必须经 @wht030406 批准，获批后如有新的代码改动，请重新申请审核。

请在 PR 中说明行为变化、隐私边界和回退方案。建议等 Windows tests 通过后再使用 Squash and merge。合并后远端功能分支自动清理。修复用 `fix/`，文档用 `docs/`。

## 模块分工

| 开发方向 | 主要文件 | 联调重点 |
| --- | --- | --- |
| 岗位采集 | `src/catalog/` 下的 `campus`、`opencli`、`jobspy`、`radar`、`discovery`、`sync` | 新来源先转成 `model.Job`，记录采集失败 |
| 搜索与岗位库 | `src/catalog/` 下的 `storage`、`query`、`details`、`digest`，`src/api/catalogue.py`，`ui/browse.js` | 稳定编号、去重、页面筛选和命令行筛选 |
| 材料与简历 | `src/resume/material_library.py`、`src/resume/resumes.py`、`matcher_*.py`、`resume_*.py`，前后端的 profile、templates、revisions、resumes | 母版来源、双页校验、预览版本一致 |
| AI 与辅助填表 | `src/application/codex.py`、`src/assistant/form_matching.py`、`src/assistant/form_assist.py`、`src/assistant/form_session.py`、`src/api/assist.py`、`ui/assist.js` | 识别、人工勾选、写入与回读，保持已有值 |
| 任务与跟踪 | `src/api/` 下的 `queue`、`batch`、`worker`、`storage`，`ui/queue.js`、`ui/applications.js` | 任务互斥、状态恢复、人工核实与防重复提交 |
| 投递渠道与归档 | `src/application/` 下的 `channels`、`email_delivery`、`site_delivery`、`archive` | 核验主体、附件摘要和回执，区分提交前中断与回执丢失 |

`workbench.py` 组装七个 Flask 蓝图并启动本地服务。`src/api/http.py` 统一检查请求来源。业务模块不反向导入工作台入口。`src/application/workbench_tasks.py` 连接本地配置与各服务。`jobs.py` 和 `sources.py` 保留原有命令与公开导入。

`ui/app.js` 负责页面初始化、导航和刷新。`ui/api.js` 统一发送请求，`ui/queue.js` 维护队列快照。新增页面功能时从对应模块导入所需函数。新增样式表需在 `ui/index.html` 中引用。

## 本地检查

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -v
Get-ChildItem ui -File -Filter '*.js' | ForEach-Object { node --check $_.FullName }
git diff --cached --check
```

安装 Edge 后可用以下两条命令做离线浏览器验收。第一条检查桌面和移动端、模拟投递和恢复，第二条检查多段经历、联动下拉框与智能填表。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m tests.web_acceptance ui
.\.venv\Scripts\python.exe -X utf8 -m tests.test_form_assist --browser
```

使用虚构的候选人、临时数据库和模拟投递渠道。请勿上传真实简历、招聘账号、浏览器配置、职位投递回执、含个人信息的截图和日志。根目录采用白名单规则，新增目录前先检查 `.gitignore`。不要用 `git add -f` 绕过个人文件排除规则。
