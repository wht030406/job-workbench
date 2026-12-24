# 寻职台 · Job Workbench

本地运行的岗位检索、简历预览和投递跟踪工具。每位成员使用独立的本机数据库。团队通过 GitHub 共享代码。

## 开发入口

[设计与接口说明](docs/DESIGN.md) · [协作指南](CONTRIBUTING.md)

业务代码在 src 下，按 catalog、resume、application、assistant、api 分组。配置在 config，独立任务在 scripts，离线测试在 tests。请从项目根目录运行模块命令，例如 python -m scripts.resume_flow --help。

workspace 用于本机个人资料入口和预览，不随仓库分发。原有个人材料、投递材料与岗位简报目录保持原路径。

## Windows 快速启动

请先安装 Git 和 Python 3.11，在 PowerShell 中运行以下命令。

```powershell
git clone https://github.com/wht030406/job-workbench.git
Set-Location job-workbench
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -v
.\.venv\Scripts\python.exe workbench.py
```

打开 [本机工作台](http://127.0.0.1:8717/)。首次启动会创建空库。以后可双击「启动求职工作台.cmd」。本地服务仅供单人使用，请保留回环地址。

## 可选模块

- 岗位采集需要本机网络与各来源的访问条件。先安装可选依赖，再在项目目录运行 `.\.venv\Scripts\python.exe -X utf8 jobs.py refresh`。会访问招聘网站并更新本机数据库。只重建简报可使用 `jobs.py report`。
- OpenCLI 需要本地浏览器桥接和成员自己的登录会话。JobSpy、文档处理工具和 OpenCLI 可用以下命令安装。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-optional.txt
npm ci --prefix tools/opencli
```

- 简历生成需本机已登录的 Codex CLI。准备自己的材料并确认允许交给模型处理。Resume Matcher 的后端使用独立的 Python 3.14 环境，前端按其 package.json 指定的 Node 版本构建。另需 uv 和 Microsoft Edge。首次安装可在仓库根目录执行以下命令。

```powershell
git clone https://github.com/srbhr/Resume-Matcher.git tools/resume-matcher
git -C tools/resume-matcher checkout --detach 959e4587dab33d7ff849d822b8182e11e7669dfc
uv sync --directory tools/resume-matcher/apps/backend --frozen
npm ci --prefix tools/resume-matcher/apps/frontend
npm ci --prefix tools/matcher-print
node tools/matcher-print/build.mjs
$env:WORKBENCH_DOC_PYTHON = (Resolve-Path '.\.venv\Scripts\python.exe').Path
```

设置文档解释器后，在同一终端启动工作台。工具版本见 [依赖记录](tools/upstream-versions.txt)。本仓库不附带求职账号、个人材料、岗位数据库或已经生成的简历。

## 智能填表

在「待投递」中打开已生成结构化岗位简历的北森网申岗位，点击「智能填表」。在专用 Edge 窗口登录并打开表单，回到工作台点击「识别当前页」。核对预填值和各段经历的对应关系，再点「填写所选」。换页、添加经历或联动选项变化后，重新识别即可。

默认使用本地规则。勾选 Codex 后，工作台会把未匹配的简短字段标签发给模型分类，AI 建议需手动勾选。验证码、声明、附件及最终提交由本人处理。网站可能自动保存草稿，关窗前请核对填写结果。专用浏览器登录状态保存在本机 `data/辅助填表浏览器`，请勿共享。

安装 Edge 后可运行 `.\.venv\Scripts\python.exe -X utf8 -m tests.test_form_assist --browser`，使用虚构岗位和临时数据库测试识别、预览与回填。

## 参与开发

请阅读 [协作说明](CONTRIBUTING.md)。自动检查仅运行单元测试和前端语法检查，不执行真实采集或投递。
