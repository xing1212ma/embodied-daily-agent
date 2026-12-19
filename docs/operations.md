# 运行与维护手册

## 1. 准备环境

要求 Python 3.12。核心运行不需要安装第三方包。

Windows PowerShell：

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m embodied_daily validate --config config/daily.json
```

macOS / Linux：

```bash
PYTHONPATH=src python -m embodied_daily validate --config config/daily.json
```

需要 `embodied-daily` 命令时可在本机执行：

```bash
python -m pip install -e . --no-build-isolation
```

该命令使用本机 setuptools 并安装唯一的运行期依赖 `pypdf`。若只跑固定来源或 HTML 路径，也可以设置 `PYTHONPATH=src` 直接使用 `python -m embodied_daily`；PDF 备用路径需要安装项目依赖。

## 2. 配置

默认文件是 `config/daily.json`。`validate` 会在联网前一次报告多个错误。

| 配置 | 作用 |
| --- | --- |
| `project.timezone` | 调度与默认日期时区，默认 `Asia/Shanghai` |
| `run.*` | 模式、时间窗、总量与分类上限 |
| `topics` | 分类、关键词和权重 |
| `scoring` | 分项权重、最低分、近似去重阈值、重点数量配置 |
| `sources` | arXiv、GitHub、RSS/Atom 或固定来源 |
| `model` | 可选兼容模型环境变量、预算、长度、token 与温度 |
| `schedule.daily_at` | 每日 `HH:MM` |
| `server` | 审核服务地址与端口 |
| `storage` | SQLite、导出和夹具目录 |

相对存储路径以启动命令的当前目录为基准。不要在配置中放任何密钥；配置只保存环境变量名称。

### 新增 RSS/Atom

在 `sources` 增加：

```json
{
  "id": "official-robotics",
  "type": "rss",
  "name": "企业机器人官方博客",
  "enabled": true,
  "reliability": 0.9,
  "max_results": 5,
  "url": "https://example.com/robotics/feed.xml"
}
```

重新执行 `validate` 即可。新来源在下一任务中拥有独立尝试记录，解析失败不会阻断其他来源。

### 调整选题

`topics[].keywords` 同时匹配标题、摘要和标签；`category` 是稿件“方向”与配额键。调整关键词后配置哈希会变化，新任务视为不同配置，不会静默覆盖旧稿。

## 3. 两种运行模式

### 固定来源

```powershell
python -m embodied_daily run --config config/daily.json --mode fixture --date 2026-12-18
```

同一流水线把启用来源替换为 `fixtures/sources` 中的受控响应。稿件明确标记“固定来源演示”，适合评审、培训和测试界面功能。

### 实时来源

```powershell
python -m embodied_daily run --config config/daily.json --mode live --date 2026-12-18
```

实际请求 arXiv、GitHub 与配置 feed。查看详情：

```powershell
python -m embodied_daily list --config config/daily.json
python -m embodied_daily show --config config/daily.json --run <RUN_ID>
python -m embodied_daily show --config config/daily.json --run <RUN_ID> --json
```

JSON 适合排查；不要将包含外部原文的数据库或 JSON 直接当作已审核成稿发布。

## 4. 模型与 GitHub 凭据

PowerShell：

```powershell
$env:EMBODIED_DAILY_LLM_BASE_URL = "https://provider.example/v1"
$env:EMBODIED_DAILY_LLM_API_KEY = "secret"
$env:EMBODIED_DAILY_LLM_MODEL = "model-name"
$env:EMBODIED_DAILY_GITHUB_TOKEN = "github-token"
```

随后将配置 `model.enabled` 设为 `true`。服务必须兼容 `POST {base_url}/chat/completions` 的 `choices[0].message.content` 返回结构。

排查时应查看模型状态与降级原因，不要提高打印级别输出 Authorization。系统只记录稳定错误码、调用次数和耗时。

## 5. 审核服务

```powershell
python -m embodied_daily serve --config config/daily.json --port 8765
```

访问终端显示的 `http://127.0.0.1:8765/`。页面可以：

1. 启动固定来源或实时运行；
2. 按任务状态筛选；
3. 查看编辑器和来源证据；
4. 保存新版本并重新执行门禁；
5. 确认警告、批准或填写原因驳回；
6. 导出已批准版本。

默认只监听回环地址。若在配置中显式改成非本机地址，系统没有用户登录与角色权限；不要直接暴露到不可信网络。远程使用时应在可信反向代理后增加身份认证和 HTTPS。

## 6. 命令行审核

导出当前版本正文到文件后编辑：

```powershell
python -m embodied_daily show --config config/daily.json --run <RUN_ID> --json
python -m embodied_daily save --config config/daily.json --run <RUN_ID> --base-version 1 --file draft.md --title "标题" --actor reviewer --note "核对来源"
python -m embodied_daily approve --config config/daily.json --run <RUN_ID> --version 2 --actor reviewer --note "批准发布"
python -m embodied_daily export --config config/daily.json --run <RUN_ID> --json
```

`save` 需要包含完整 Markdown 正文的 UTF-8 文件。如果审核基础版本已经落后，命令会返回版本冲突；重新读取最新稿件后再保存。警告存在时批准必须显式添加 `--ack-warnings`。驳回使用：

```powershell
python -m embodied_daily reject --config config/daily.json --run <RUN_ID> --version 2 --actor reviewer --note "引用不足"
```

## 7. 定时执行

前台常驻使用项目时区：

```powershell
python -m embodied_daily schedule --config config/daily.json
```

外部任务计划建议召唤一次性的：

```powershell
python -m embodied_daily run-due --config config/daily.json --json
```

例如 Windows 任务计划每天 08:05 运行该命令。重复调用由数据库幂等键与租约保护。GitHub Actions 示例位于 `.github/workflows/daily.yml`，它只上传待审核数据，不批准或导出。

## 8. 数据、备份与恢复

- 数据库：`data/embodied_daily.sqlite3`，同时可能出现 `-wal` 与 `-shm`。
- 导出：`exports/YYYY-MM-DD/`。
- 演示材料：`artifacts/demo/`。
- 实时材料：`artifacts/live/`。

备份 SQLite 时先停止审核服务与调度，并复制数据库及同目录的 WAL/SHM 文件；或使用 SQLite 的在线备份功能。不要只复制主文件而忽略仍活跃的 WAL。

进程中断后，同一幂等键通常可直接继续。运行租约默认 900 秒；若进程崩溃未正常释放，需要等待租约过期。已完成阶段与文章版本不会因此丢失。`--fresh` 永远创建可区分的新任务，不用于替代正常恢复。

## 9. 常见问题

| 现象 | 原因与处理 |
| --- | --- |
| 未配置模型 | 这是受支持路径。稿件写“中文规则导读（未调用模型）”，先给中文导语与关键信息，英文原文放在“原文核对”中 |
| 全文状态为仅摘要 | 查看 `show --json` 中 `fulltext` 阶段。HTML 不存在或不完整时会尝试 PDF；检查网络、PDF 大小、页数、解析异常与乱码页记录 |
| 需要 PDF 解析但缺少 pypdf | 在项目根目录执行 `python -m pip install -e . --no-build-isolation`，或安装 `pypdf>=5,<7` |
| 某个来源失败 | 查看 `show --json` 中来源状态与错误码；其他来源结果仍会生成，稿件标明部分来源不可用 |
| 全部失败 / 无内容 | 不生成日报。检查网络、限流、时间窗、关键词与配置哈希；修复后可用同一键重试失败任务或 `--fresh` 新建 |
| 门禁阻断批准 | 在审核页查看具体 `code` 与位置。未知引用、无证据数字、注入或脚本必须修正，模型不能覆盖 |
| 存在警告无法批准 | 阅读警告后在网页勾选确认，或 CLI 显式使用 `--ack-warnings` |
| 版本冲突 | 另一处审核已创建新版本。刷新页面，检查最新版本与修改差异后再保存 |
| 驳回后没有导出 | 预期行为。导出只接受 `APPROVED` 且具有批准记录的精确版本 |
| 端口被占用 | 使用 `--port 8766` 或配置其他端口 |
| 中文终端显示乱码 | 在 Windows 执行 `chcp 65001` 或把输出重定向为 UTF-8 文件；网页与导出文件本身为 UTF-8 |
| GitHub 403 / 429 | 设置 `EMBODIED_DAILY_GITHUB_TOKEN`，或等待限额恢复；不要用伪造数据替代真实失败 |

## 10. 修改后维护检查

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m compileall -q src tests
python -m unittest discover -s tests -v
python -m embodied_daily validate --config config/daily.json
```

任何修改都应保持三类不变量：外部内容不能改变控制流；未验证断言不能进入成稿；自动任务不能产生批准结论。
