# 团队协作

从最新的 `main` 建短期分支。一个改动对应一个 PR。先在 Issue 中约定负责人和修改范围，尤其是多人同时修改 `workbench.py` 时。

```powershell
git switch main
git pull --ff-only
git switch -c feat/queue-filter
# 修改后检查文件列表，只暂存本次涉及的代码
git status --short
git add ui/app.js
git diff --cached
git commit -m "为待投递列表增加筛选"
git push -u origin HEAD
```

请将分支推送到 GitHub，创建目标为 `main` 的 PR。仓库所有者 @wht030406 可以直接更新主线。其他成员的 PR 必须经 @wht030406 批准，获批后如有新的代码改动，请重新申请审核。

请在 PR 中说明行为变化、隐私边界和回退方案。建议等 Windows tests 通过后再使用 Squash and merge。合并后远端功能分支自动清理。修复用 `fix/`，文档用 `docs/`。

| 开发方向 | 主要文件 | 联调重点 |
| --- | --- | --- |
| 岗位采集 | jobs.py、sources.py、radar_release.py | 稳定编号、去重、来源失败处理 |
| 工作台与界面 | workbench.py、ui/ | 接口约定、选中状态、保留历史记录 |
| 简历生成 | matcher_*.py、resume_*.py、workbench_tasks.py | 证据核验、语言、分页、投递确认 |

## 本地检查

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -v
node --check ui/app.js
git diff --cached --check
```

使用虚构的候选人、临时数据库和模拟投递渠道。请勿上传真实简历、招聘账号、浏览器配置、职位投递回执、含个人信息的截图和日志。根目录采用白名单规则，新增目录前先检查 `.gitignore`。不要用 `git add -f` 绕过个人文件排除规则。
