# 具身智能日报 Agent

一套面向具身智能研究、机器人工程和产业观察场景的 AI Agent 内容生产工作流。系统自动采集 arXiv、GitHub 和官方 RSS/Atom 信息，经过标准化、去重、评分、全文解析、证据约束分析、中文成稿、自动质量门禁、人工审核和版本化导出，最终可将已批准日报推送到邮箱与飞书。

项目遵循一个核心原则：

> 确定性逻辑交给代码，语义理解交给模型，事实发布由人确认。

模型不是数据源，也不是最终审批人。采集、时间过滤、去重、状态流转、证据校验、审核权限、版本管理、导出和推送都由代码控制；模型只负责筛选辅助、技术分析、中文表达和质量初审，并且所有事实声明都必须绑定原始证据。

## 推送效果

以下截图来自真实运行结果，姓名、邮箱地址和个人头像已做强脱敏处理。

### 邮箱推送

![邮箱日报推送效果（已脱敏）](docs/assets/email-push.png)

### 飞书推送

![飞书日报推送效果（已脱敏）](docs/assets/feishu-push.png)

## 核心特性

- **多源实时采集**：支持 arXiv Atom API、GitHub Search API 和标准 RSS/Atom 官方来源。
- **时间与主题筛选**：支持时间窗、主题关键词、内容类型、分类配额、来源可靠度和 S/A/B 优先级。
- **确定性数据处理**：稳定标识、URL 规范化、精确去重、近似标题去重、多来源合并和来源关联。
- **来源真实性核验**：保存响应哈希、原始链接、逐字证据，并核验 URL 可访问性、页面标题和 arXiv 标识。
- **论文全文获取**：优先读取 arXiv 官方 HTML；失败时回退到官方 PDF，并使用 `pypdf` 按页抽取文本。
- **低 token 全文分析**：从全文开头、中间和结尾取样，同时把标题、摘要、元数据和 JSON 结构开销计入输入上限。
- **分类型技术分析**：论文、GitHub 项目和产业动态使用不同的分析逻辑与证据边界。
- **证据先于结论**：模型输出中的数字、实验结果、模型名称、数据集和结论必须能在引文中逐字定位。
- **三层质量保护**：确定性门禁、模型初审和人工审核共同工作，模型没有批准或发布权限。
- **版本化人工审核**：网页端编辑 Markdown、实时预览、保存新版本、批准、驳回与查看历史。
- **精确导出**：只允许导出最新且明确批准的文章版本，输出 Markdown 与自包含 HTML。
- **邮箱和飞书推送**：支持 QQ/企业邮箱 SMTP 和飞书机器人 Webhook，推送内容来自已批准版本。
- **自动化运行**：支持命令行、本地常驻调度、到期任务入口和 GitHub Actions。
- **稳定与可恢复**：幂等触发键、SQLite 阶段检查点、并发租约、有限重试和异常降级。

## 工作流总览

```mermaid
flowchart LR
    A[arXiv / GitHub / RSS] --> B[采集与原始响应保存]
    B --> C[标准化与多源去重]
    C --> D[主题分类、评分与筛选]
    D --> E{内容类型}
    E -->|论文| F[arXiv HTML 优先 / PDF 备用]
    F --> G[模型三段式全文分析]
    E -->|项目| H[README 与仓库工程分析]
    E -->|产业动态| I[官方披露与归因分析]
    G --> J[证据与数字校验]
    H --> J
    I --> J
    J --> K[中文日报草稿]
    K --> L[确定性质量门禁]
    L --> M[人工审核与版本管理]
    M -->|批准| N[Markdown / HTML 导出]
    N --> O[邮箱推送]
    N --> P[飞书推送]
```

## 四个逻辑 Agent

项目采用模块化流水线，而不是把所有步骤堆进一个提示词。四个逻辑 Agent 的职责清晰分离：

| 逻辑 Agent | 主要职责 | 规则降级 |
| --- | --- | --- |
| 信息筛选 Agent | 分类、相关性判断、评分、优先级和入选决策 | 关键词、时效、完整度、来源可靠度和配额规则 |
| 技术分析 Agent | 论文、项目、官方动态的差异化分析 | 基于证据句和领域术语生成有限的中文导语 |
| 日报生成 Agent | 组织栏目、标题、速览、正文、技术观察和来源说明 | 使用确定性模板组织已校验内容 |
| 质量审核 Agent | 结构、证据、数字、引用、安全与归因检查 | 确定性门禁完整运行，模型只追加问题 |

数据清洗、去重、时间过滤、状态流转、证据存储、审核和导出不会交给模型。

## 系统架构

```text
CLI / Scheduler / Review Web
             |
             v
      Application Service
             |
             v
     DailyWorkflowRunner
       |       |        |
       v       v        v
   Sources -> Curator -> FullText -> Analyst
                                  |
                                  v
                              Composer
                                  |
                                  v
                              QualityGate
                                  |
                                  v
                                SQLite
                                  |
                     ReviewService -> Exporter -> Notifier
```

主要组件：

| 组件 | 职责 |
| --- | --- |
| 来源连接器 | 获取 arXiv、GitHub 和 RSS/Atom 原始记录 |
| Normalizer | 清理文本、规范 URL、统一时间与字段 |
| Deduplicator | 稳定 ID、URL 和近似标题去重 |
| Curator | 主题分类、评分、优先级、入选和降级 |
| FullTextFetcher | 获取 arXiv HTML/PDF 并抽取章节与全文 |
| Analyst | 模型分析、证据绑定、结构校验和失败降级 |
| Composer | 生成中文 Markdown 日报 |
| QualityGate | 结构、证据、数字、安全、引用和模型初审 |
| Repository | SQLite 持久化、版本、门禁、审核和运行记录 |
| ReviewService | 编辑、保存、批准、驳回和导出资格 |
| Exporter | 从已批准版本导出 Markdown 和 HTML |
| Notifier | 将已批准版本推送到邮箱和飞书 |
| Scheduler | 根据时区和每日时刻触发任务 |

## 项目结构

```text
embodied-daily-agent/
├── config/
│   └── daily.json                 # 不包含密钥的公开配置
├── docs/
│   ├── architecture.md
│   ├── operations.md
│   └── assets/                    # 脱敏后的邮箱与飞书推送截图
├── examples/
│   └── daily-report-2026-12-18.md # 日报示例
├── fixtures/sources/              # 自动测试夹具
├── prompts/                       # 筛选、分析、生成和审核提示词
├── src/embodied_daily/
│   ├── sources/                   # arXiv、GitHub、RSS 连接器
│   ├── pipeline/                  # 清洗、去重、全文、分析、成稿、门禁
│   ├── review/                    # 审核页面、服务和安全控制
│   ├── static/                    # 页面样式与交互脚本
│   ├── templates/                 # 审核页和日报模板
│   ├── cli.py
│   ├── config.py
│   ├── llm.py
│   ├── notify.py                  # 邮箱和飞书推送
│   ├── repository.py
│   ├── scheduler.py
│   └── export.py
└── tests/
```

## 日报示例

完整示例见：
- [审核页渲染预览](artifacts/live/review-preview.png)
- [示例日报 Markdown 导出](artifacts/live/exports/2026-12-18/run-84db24dd3020bd07-v2.md)
- [示例日报 HTML 导出](artifacts/live/exports/2026-12-18/run-84db24dd3020bd07-v2.html)


## 快速开始

### 1. 环境要求

- Python 3.12
- Windows、macOS 或 Linux
- 运行 PDF 全文回退时可能需要安装项目依赖

### 2. 安装

```bash
python -m pip install -e . --no-build-isolation
```

项目运行期只增加 `pypdf`，用于 arXiv PDF 回退。标准库已覆盖 HTTP、SQLite、调度、邮件和本地网页服务。

### 3. 创建本地配置

仓库中的 `config/daily.json` 不包含任何个人邮箱、Webhook 或 API Key。需要保存个人推送地址时，建议创建被 Git 忽略的本地配置：

```powershell
Copy-Item config/daily.json config/daily.local.json
```

后续命令将 `--config config/daily.json` 替换为：

```powershell
--config config/daily.local.json
```

`config/daily.local.json` 已被 `.gitignore` 排除。

### 4. 配置模型

模型接口兼容 OpenAI `/chat/completions`。密钥只从环境变量读取：

```powershell
$env:EMBODIED_DAILY_LLM_BASE_URL = "https://api.example.com/v1"
$env:EMBODIED_DAILY_LLM_API_KEY = "your-api-key"
$env:EMBODIED_DAILY_LLM_MODEL = "your-model-name"
```

可选 GitHub Token：

```powershell
$env:EMBODIED_DAILY_GITHUB_TOKEN = "your-github-token"
```

模型相关参数位于配置的 `model` 节点，包括调用次数、输入字符上限、输出 token 和超时。模型不可用时会显式降级到规则路径，不会生成虚假的模型分析状态。

### 5. 校验配置

```powershell
python -m embodied_daily validate --config config/daily.json
```

### 6. 运行实时来源

```powershell
python -m embodied_daily run --config config/daily.json --mode live --date 2026-12-18
```

需要创建独立任务时追加：

```powershell
--fresh run-001
```

相同日期、配置与模式会使用幂等触发键，避免重复创建任务。

### 7. 启动审核页面

```powershell
python -m embodied_daily serve --config config/daily.json --port 8765
```

浏览器访问：

```text
http://127.0.0.1:8765/
```

## 运行模式

### 实时来源模式

默认配置包含：

- arXiv：具身智能、机器人学习、VLA、世界模型与机器人操作；
- GitHub：VLA 仓库与高关注度 robotics 仓库；
- NVIDIA Robotics 官方博客 RSS。

所有来源相互隔离。单个来源失败时继续处理其他来源，并在运行记录和报告中保留失败原因。

### 固定来源模式

```powershell
python -m embodied_daily run --config config/daily.json --mode fixture --date 2026-12-18
```

固定来源只用于自动测试与界面演练，任务和稿件会明确标注为固定来源演示，不能作为真实日报提交。

## 筛选、全文与模型分析

### 内容筛选

系统会保存每条候选内容的分项评分、命中关键词、风险、分类和筛选理由。主要评分维度包括主题相关性、技术含量、信息完整度、时效性和来源可靠度。

输出决策分为：

- `select`：进入日报；
- `demote`：因数量、分类或论文配额降级；
- `filter`：不进入日报，但保留筛选记录。

### 论文全文

进入全文阶段的论文按以下顺序处理：

1. 获取 arXiv 官方 HTML；
2. HTML 不可用或正文不足时回退到官方 PDF；
3. 使用 `pypdf` 按页抽取文本；
4. 保存格式、页面、章节、段落、字符数和抽取状态；
5. 抽取失败时明确降级为摘要级证据。

PDF 文本抽取完全在本地完成，不调用模型，不产生 token。

### 模型输入预算

模型分析会先计算标题、摘要、来源、元数据和 JSON 结构的字符开销，再把剩余预算分配给全文开头、中间和结尾三个区域。最终用户输入不会超过 `model.max_input_chars`。

### 证据约束

模型返回的每条事实需要提供：

- 输入中的证据 ID；
- 原文逐字片段；
- 中文事实陈述；
- 必要的章节或段落定位。

未知证据 ID、摘要中不存在的数字、无法逐字匹配的引文、非法 JSON 和超时输出会被丢弃或降级。

## 人工审核与导出

审核页面采用左右两列布局：

- 左列：Markdown 编辑、元数据、审核动作和自动质量门禁；
- 右列：实时渲染日报和来源与证据。

审核操作包括：

- 保存修改并创建新版本；
- 重新执行自动质量门禁；
- 批准最新版本；
- 驳回并填写原因；
- 查看历史版本、门禁结果和证据；
- 导出已批准版本。

命令行同样支持：

```powershell
python -m embodied_daily list --config config/daily.json
python -m embodied_daily show --config config/daily.json --run <RUN_ID>
python -m embodied_daily save --config config/daily.json --run <RUN_ID> --base-version 1 --file draft.md --actor reviewer --note "核对原文"
python -m embodied_daily approve --config config/daily.json --run <RUN_ID> --version 2 --actor reviewer --note "批准发布" --ack-warnings
python -m embodied_daily export --config config/daily.json --run <RUN_ID>
```

未批准、已驳回或被阻断的版本不能正式导出。

## 邮箱与飞书推送

推送功能只读取最新且已批准的版本。邮件发送自包含 HTML 和纯文本正文；飞书通过机器人 Webhook 发送日报摘要和链接。

### 配置邮箱

在本地配置中修改：

```json
{
  "notify": {
    "enabled": true,
    "email": {
      "enabled": true,
      "smtp_host": "smtp.qq.com",
      "smtp_port": 465,
      "use_ssl": true,
      "username": "your-account@example.com",
      "password_env": "EMBODIED_DAILY_SMTP_PASSWORD",
      "sender": "your-account@example.com",
      "recipients": ["recipient@example.com"],
      "subject_prefix": "Embodied Daily"
    }
  }
}
```

设置邮箱授权码：

```powershell
$env:EMBODIED_DAILY_SMTP_PASSWORD = "your-smtp-authorization-code"
```



### 配置飞书

```json
{
  "notify": {
    "enabled": true,
    "feishu": {
      "enabled": true,
      "webhook_env": "EMBODIED_DAILY_FEISHU_WEBHOOK",
      "secret_env": "EMBODIED_DAILY_FEISHU_SECRET",
      "msg_type": "text"
    }
  }
}
```

设置机器人 Webhook 和可选签名密钥：

```powershell
$env:EMBODIED_DAILY_FEISHU_WEBHOOK = "https://open.feishu.cn/open-apis/bot/v2/hook/..."
$env:EMBODIED_DAILY_FEISHU_SECRET = "your-signing-secret"
```

### 推送命令

导出后立即推送：

```powershell
python -m embodied_daily export --config config/daily.local.json --run <RUN_ID> --notify
```

单独推送已批准版本：

```powershell
python -m embodied_daily notify --config config/daily.local.json --run <RUN_ID>
```

查看 JSON 结果：

```powershell
python -m embodied_daily notify --config config/daily.local.json --run <RUN_ID> --json
```

推送结果使用 `email:ok`、`feishu:ok` 或错误信息记录；一个渠道失败不会阻止另一个渠道尝试。

## 定时运行

前台常驻调度：

```powershell
python -m embodied_daily schedule --config config/daily.json
```

由系统任务计划触发：

```powershell
python -m embodied_daily run-due --config config/daily.json --json
```

仓库还包含 GitHub Actions 工作流示例，可按北京时间生成待审核草稿。批准和发布仍然需要人工完成。

## 测试

```powershell
python -m compileall -q src tests
python -m unittest discover -s tests -v
```

测试覆盖：

- arXiv、GitHub、RSS 和夹具解析；
- 时间、URL、精确去重和近似去重；
- 主题分类、评分、优先级和配额；
- arXiv HTML/PDF 抽取；
- 模型输入预算、三段取样、证据和数字校验；
- 配置文件校验和模型接口错误处理；
- Markdown 安全渲染和审核接口；
- SQLite 并发、阶段恢复和幂等；
- 版本审核、批准、驳回和导出；
- 邮箱、飞书推送配置与失败隔离；
- 调度和不含真实密钥的端到端流程。

测试不访问真实外网，也不发送真实邮件或飞书消息。

## 安全设计

- API Key、SMTP 授权码、飞书 Webhook 和签名密钥只从环境变量读取。
- `config/daily.local.json`、数据库、导出文件、`.env`、构建目录和 `.deps` 不进入版本控制。
- 审核服务默认只监听 `127.0.0.1`。
- 审核请求校验 Host、Origin、Cookie 和 CSRF Token。
- Markdown 预览和 HTML 导出经过受限渲染与安全转义。
- 外部网页、README 和 PDF 内容一律视为不可信数据，不能覆盖系统指令。
- 未批准内容不能推送或导出。
- 日志和报错信息不包含模型密钥、邮箱授权码或飞书签名密钥。

## 已知边界

- 不自动发布到微信公众号。
- 不抓取登录、验证码或付费墙后的内容。
- 不处理扫描版 PDF 的 OCR。
- 不自动执行论文代码或复现实验。
- 企业动态可能来自官方自述，系统会保留归因并提示尚未独立验证。
- 模型不可用或输出未通过证据校验时，会显式降级，不能把规则文本伪装成模型分析。
- 推送只面向已批准版本，不绕过人工审核。

## 相关文档

- [架构说明](docs/architecture.md)
- [运行与故障排查](docs/operations.md)
- [日报示例](examples/daily-report-2026-12-18.md)
