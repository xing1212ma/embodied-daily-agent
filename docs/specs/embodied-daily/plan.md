# 具身智能日报 Agent 工作流 Technical Plan

## Extension Approval

Status: Approved
Evidence: User selected the prior local HTML-first/PDF-fallback scheme and instructed "直接进入实现" on 2026-12-18.

## Approval

Status: Approved
Evidence: User said "批准plan" on 2026-12-18.

## 1. Architecture overview

系统采用“本地应用 + 模块化阶段流水线 + 可选模型适配器”的单机架构。命令行、定时器和本地审核页只是同一套应用服务的三个入口，避免出现三个入口各自实现业务规则。

核心依赖只使用 Python 3.12 标准库：HTTP 采集、SQLite、线程池、网页服务与 Markdown 渲染均可直接运行。大模型服务通过 OpenAI-compatible JSON 接口作为可选适配器接入；没有密钥、超时或输出不合格时，工作流使用同一阶段中的规则实现继续运行。模型负责“有限的语义增强”，来源获取、时间、去重、引用关系、版本、审核、导出和状态转换均由代码控制。

```text
CLI / Scheduler / Review Web
             |
             v
      Application Service
             |
             v
     DailyWorkflowRunner
       |      |       |
       v      v       v
  Sources -> Curator -> Analyst -> Composer -> Gate
       |      |          |           |          |
       +------+----------+-----------+----> SQLite
                                         |
                         ReviewService -> Exporter
```

一个运行任务由 `DailyWorkflowRunner` 顺序推进固定阶段。各阶段把输入、输出和状态写入 SQLite；同一幂等键重跑时会跳过已完成阶段，也可在显式 `--fresh` 时创建新任务。所有外部内容先变成带来源标识的内容项，再进入证据表、分析、文章和质量门禁；模型不能直接写数据库、访问密钥或执行信息源中的指令。

## 2. Components

| Component | Responsibility | Depends on |
| --- | --- | --- |
| `ConfigLoader` | 读取、合并默认值并校验 JSON 配置和环境变量；生成稳定配置哈希 | Python 标准库 |
| `HttpClient` | 对外请求施加超时、重试、退避、响应大小与响应数量上限 | `urllib` |
| `SourceRegistry` | 根据配置创建对应来源连接器并隔离各来源的运行结果 | `HttpClient`、连接器 |
| `ArxivConnector`、`GitHubConnector`、`RssConnector`、`FixtureConnector` | 把外部响应解析为统一原始记录；不负责评分和持久化 | `HttpClient`、解析器 |
| `Normalizer` | 清理文本、解析时间、规范化 URL、生成规范标识并隔离无效项 | 配置、原始记录 |
| `Deduplicator` | 精确合并、近似合并并保留每条原始证据 | 内容项、配置阈值 |
| `Curator` | 分类、规则评分、排序与可选模型语义补充，产出可解释决定 | 配置、`ModelClient` |
| `Analyst` | 提取原文证据并按论文、项目、官方动态形成结构化事实 | 内容项、`ModelClient` |
| `Composer` | 只在入选分析上组织选题，再用模板生成中文 Markdown 草稿 | 分析、模板配置 |
| `QualityGate` | 执行确定性事实、引用、重复、结构、安全和秘密检查，并生成初审 | 草稿、证据、配置、`ModelClient` |
| `DailyWorkflowRunner` | 创建任务、按依赖执行阶段、保存检查点、处理降级和部分失败 | 全部流水线组件、仓库 |
| `Repository` | 用事务维护任务、阶段、来源、内容、分析、版本、审核和事件 | SQLite |
| `ReviewService` | 保存人工编辑形成新版本，执行批准/驳回规则并分析导出资格 | 仓库、渲染器 |
| `Exporter` | 只从明确的已批准版本生成 Markdown 和自包含 HTML | 仓库、安全渲染器 |
| `ReviewServer` | 提供受限的本地网页、JSON API、CSRF/Router 防护与并发请求处理 | 应用服务、模板和静态资源 |
| `Scheduler` | 按 Asia/Shanghai 的每日时刻触发幂等任务 | `DailyWorkflowRunner`、`zoneinfo` |
| `ModelClient` | 发送结构化任务、校验 JSON/预算、提取文本证据；不拥有业务状态 | 可选模型 HTTP 接口 |

依赖方向只能由入口指向应用服务，再由应用服务指向流水线和仓库。来源连接器不得导入网页、调度器或仓库；渲染器不得导入采集器；模型适配器不得读写数据库。

## 3. Core interfaces and data structures

### 3.1 Configuration

`AppConfig` 是不可变数据类，包含以下结构：

```text
AppConfig
  project: {name, default_author, audience, timezone}
  run: {mode, time_window_hours, max_items, max_per_category}
  topics: {name, keywords, source_weight}[]
  scoring: {weights, thresholds, near_duplicate_ratio}
  sources: SourceSpec[]
    SourceSpec: {id, type, enabled, reliability, max_results, query, ...}
  model: {enabled, base_url_env, api_key_env, model_env, timeout, max_calls}
  schedule: {daily_at}
  server: {host, port, allowed_hosts}
  storage: {database_path, export_dir}
```

配置键一经使用即保持稳定。`load()` 在联网前返回所有字段错误；`config_hash()` 只对影响产出的规范化配置计算 SHA-256。模型密钥与 GitHub Token 不进入 `AppConfig` 的可序列化副本，只在发出请求时由环境读取。

### 3.2 Unified records

核心数据以不可变数据类传递，并以 JSON 存入 SQLite 对应列：

```text
RawRecord(source_id, source_type, payload)
ContentItem(
  item_id, canonical_id, source_id, source_type, content_type,
  title, description, raw_excerpt, url, pdf_url,
  published_at, updated_at, collected_at, authors, metadata,
  evidence[]
)
Evidence(evidence_id, item_id, kind, locator, quote, url)
CuratorDecision(
  item_id, category, tags, component_scores, total_score,
  decision, reasons, risk_flags, model_used
)
Claim(claim_id, text_zh, evidence_ids, confidence_basis)
Analysis(
  item_id, content_type, claims[], limitations[], missing_fields[],
  model_used, fallback_used, analysis_version
)
ArticleVersion(
  article_id, run_id, version, parent_version, operation,
  title, markdown, author, template_version, created_at
)
AuditIssue(
  code, severity, message, section, evidence_ids, suggested_action
)
AuditResult(version, passed, blocking_issues[], warnings[], model_used)
```

`evidence_id` 在一次任务内唯一。每个 `Claim` 至少有一个证据标识；`text_zh` 可由模型改写，但必须另有来自输入的 `quote` 通过规范性空白与大小写处理后的逐字包含校验。数值型事实还要在对应引文中逐字存在。模板产生的固定中文措辞不含事实断言，不参与此校验。

### 3.3 Connector and model contracts

```text
SourceConnector.fetch(spec, search, http, clock) -> FetchResult
FetchResult.status = ok | empty | rate_limited | timeout | parse_error
FetchResult.records, error_code, retry_after, request_urls

ModelClient.complete_json(
  purpose,
  system_prompt,
  payload,
  required_fields,
  max_output_tokens
) -> ModelResult
ModelResult.status = ok | disabled | timeout | protocol_error | invalid_output
ModelResult.data, error_code, model, usage, elapsed_ms
```

连接器只在内存中返回数据；`DailyWorkflowRunner` 在调用返回后立即保存来源尝试。模型适配器只接受字符串/JSON 数据，不接收仓库、文件句柄、密钥或工具。每个任务有模型调用次数、输入长度和输出长度上限。

### 3.4 Repository and state

SQLite 开启外键、WAL 和 `busy_timeout=5000`；多步写操作使用 `BEGIN IMMEDIATE`。主要表为：

| Table | Key fields and invariants |
| --- | --- |
| `runs` | `run_id`、`trigger_key UNIQUE`、日期、模式、配置哈希、状态、统计 JSON、错误摘要 |
| `stages` | `(run_id, name) UNIQUE`、状态、尝试次数、输入哈希、结果摘要、时间 |
| `source_attempts` | `run_id`、`source_id`、URL、状态、错误码、原始响应哈希、记录数、耗时 |
| `items` | `item_id`、稳定内容标识、统一字段、原文摘录、来源特有 JSON、归属合并组 |
| `item_sources` | 多条原始来源记录与合并后内容项的多对多关系，保存原始链接 |
| `evidence` | `evidence_id`、`item_id`、定位字段、逐字引文、链接 |
| `decisions` | `item_id`、分类、分项分数、总分、决定、理由、风险与模型标记 |
| `analyses` | `(run_id, item_id, analysis_version)`、结构化事实 JSON、降级信息 |
| `article_versions` | `(run_id, version) UNIQUE`、父版本、操作、标题、Markdown、模板版本 |
| `audits` | `(article_version, audit_kind)`、门禁版本、是否通过、问题 JSON |
| `reviews` | `article_version`、动作、备注、审核人名称、时间；批准记录追加后不可改 |
| `events` | `run_id`/`article_id`、事件类型、阶段、消息、耗时与安全过滤后的详情 |

任务状态为 `CREATED`、`RUNNING`、`CONTENT_READY`、`NO_CONTENT`、`FAILED`；内容结果状态独立记录为 `GENERATED`、`BLOCKED`、`IN_REVIEW`、`APPROVED`、`REJECTED`，避免把“任务执行完成”和“文章批准完成”混成一个状态。阶段状态为 `PENDING`、`RUNNING`、`COMPLETED`、`DEGRADED`、`FAILED`。

`trigger_key` 为运行日期、模式、规范化配置哈希和可选外部触发标识的哈希。常规重复触发使用同一键；显式刷新增加调用方提供的唯一 `fresh_id`。创建任务由数据库唯一约束裁决，后到的并发请求读取已创建任务。新任务默认沿用同一 `(run_id, item_id, analysis_version)` 和草稿版本，不会因调度轮询重复调用模型或新增文章。

### 3.5 Application interfaces

```text
DailyWorkflowRunner.run(RunRequest) -> RunOutcome
ReviewService.save_draft(run_id, base_version, title, markdown, actor, note)
  -> ArticleVersion
ReviewService.decide(run_id, version, action, actor, note) -> ReviewOutcome
Exporter.export_approved(run_id) -> {markdown_path, html_path, digest}
Scheduler.run_forever() -> None
```

`save_draft` 以 `base_version` 乐观并发检查拒绝覆盖；新版本先运行质量门禁，再允许批准。`decide(APPROVE)` 在同一事务内确认最新版本、最新门禁和批准条件后追加审核记录并锁定被批准版本。随后 `Exporter` 读取该精确版本，不从“最新编辑版”重新取内容。

## 4. Module interactions

### 4.1 Collection and curation

1. 配置校验通过后，入口以幂等方式创建任务。
2. 启用来源在最多四个线程中并行采集。每个请求首次失败后最多重试两次；只重试超时、429 和 5xx。`Retry-After` 超出自定义上限时不等待，直接记录限流。
3. 每条成功响应先校验媒体类型、响应大小与顶层结构，再交给连接器解析。单条无效记录形成校验问题；整个来源解析失败不向后续阶段传递半结构化数据。
4. 标准化器使用来源稳定编号或规范化 URL 生成 `canonical_id`，并将文本限制为配置允许的摘录长度。URL 只允许 HTTP(S)，去除追踪参数，但保留可解析的原始链接。
5. 去重器先按 arXiv ID、DOI、GitHub 全名和规范化 URL 精确合并，再在相同内容类型内用标题词集合 Jaccard 与序列相似度计算候选。达到阈值且主题不冲突时合并为一个内容项，并把所有来源记录加入 `item_sources`。
6. 策展器先计算时效、完整度、来源可靠性、关键词命中与主题分布。只有配置了大模型时才按小批次请求语义相关性/风险补充；模型返回的标识必须属于输入，分数必须位于规定区间，否则丢弃模型结果并标记降级。
7. 排序先满足最低分和类别约束，再按总分、来源多样性和内容类型配额选择。每个决定保存命中词、原始信号和最终理由。

### 4.2 Evidence-bound analysis and generation

1. 分析器为每篇论文、每个项目和每条官方动态生成句子级证据。论文只使用标题、摘要、元数据和链接；项目只使用搜索 API 字段与可选 RSS 描述；官方动态只使用 feed 提供的内容。
2. 规则分析按内容类型抽取存在的事实类别。可选模型分析使用一个固定任务模板返回 `Claim` 候选、证据序号、局限与缺失字段，不返回自创来源。
3. 系统逐条执行“引文属于该内容、事实类别允许、缺失指标未补写、数字可追溯”校验。不合格断言被丢弃并记入审计事件；没有任何可用分析时，这条内容不达到生成条件。
4. 写作器先根据入选类型形成章节计划，再为选定内容生成“推荐理由 + 核心事实 + 技术意义/边界 + 来源”结构。规则模板始终保留中文解释和必要的英文逐字引文，因此无模型也能形成诚实、可读的中文草稿；模型只改写已通过校验的断言，不拥有新增链接或新事实的权限。
5. 主编观察只归纳已入选内容的配置主题与标题/标签，不推断行业趋势或市场结论。来源页从实际引用的内容和证据自动生成。
6. 渲染器从结构化章节生成 Markdown。标题、日期、统计时间窗、模式标识和版本号由系统填充；模板使用可检查占位符，不留未替换变量。

### 4.3 Quality and review

`QualityGate` 先执行以下确定性检查，再可选调用一次模型作表达与归因初审：

1. 解析章节和来源引用，检查主条目的 `item_id` 属于本次入选集合。
2. 将正文中的来源标识与来源表交叉解析，阻断未知或缺失引用。
3. 对照所有关联证据检查数字 token、日期和高风险专有声明；只允许证据、元数据或系统生成字段提供的事实数字。
4. 检测重复内容标识、空章节、模板变量、标题层级和损坏链接语法。
5. 扫描“官方宣称/作者声称/不能独立确认”等归因是否在对应类型中有明确表述。
6. 扫描高置信度指令注入、脚本标签、活动内容以及当前配置的真实密钥值。来源中的普通指令文本被保留为引用证据，不能触发任何解析任务。

`BLOCKING` 问题使版本成为 `BLOCKED`。人工仍能查看和修改，但批准接口会拒绝，直到新版本通过门禁；`WARNING` 必须由审核备注明确确认放行。模型初审只能追加问题，不能把确定性阻断改成通过。

网页使用服务端渲染的任务页与内嵌的同源 JavaScript 表单。修改保存发送 `base_version` 和 CSRF token，成功响应返回新版本；审核页同时显示来源证据与门禁问题。驳回必须填写原因。服务默认绑定 `127.0.0.1`，检查 `Host`、`Origin` 和表单体大小，为会话设置严格 Cookie，不提供远程管理能力。

### 4.4 Export and scheduling

`Exporter` 验证批准记录、审核时版本哈希和质量门禁，再以原子写入生成两个文件：Markdown 保留来源链接；HTML 使用内联 CSS 和内联安全脚本文本（仅在需要复制时），不加载远程资源。外部文本在 HTML 中按文本节点转义，内容由受限 Markdown 渲染器转换成标题、段落、列表、引用、粗体和链接。导出物包含版本与生成时间，不包含环境信息。

调度器只负责计算下一次触发时间并提交常规运行请求。它与手动运行共享幂等键、仓库事务和流水线，因此两个进程同时触发也不会生成重复任务或被覆盖的版本。另提供一次性的 `run-due` 命令供操作系统计划任务或 GitHub Actions 调用；自动任务只生成待审核内容，永不带批准权限。

## 5. File organization

```text
笔试/
├── .github/
│   └── workflows/
│       └── daily.yml
├── .gitignore
├── .env.example
├── README.md
├── pyproject.toml
├── config/
│   └── daily.json
├── docs/
│   ├── architecture.md
│   ├── operations.md
│   └── specs/embodied-daily/
│       ├── spec.md
│       ├── plan.md
│       ├── task.md
│       └── checklist.md
├── fixtures/
│   └── sources/
│       ├── arxiv_embodied.json
│       ├── github_embodied.json
│       ├── rss_official.json
│       └── injection_attack.json
├── prompts/
│   ├── curate.md
│   ├── analyze_paper.md
│   ├── analyze_project.md
│   ├── analyze_news.md
│   └── quality_review.md
├── src/
│   └── embodied_daily/
│       ├── __init__.py
│       ├── __main__.py
│       ├── cli.py
│       ├── clock.py
│       ├── config.py
│       ├── models.py
│       ├── http.py
│       ├── llm.py
│       ├── repository.py
│       ├── sources/
│       │   ├── __init__.py
│       │   ├── base.py
│       │   ├── arxiv.py
│       │   ├── github.py
│       │   ├── rss.py
│       │   ├── fixture.py
│       │   └── registry.py
│       ├── pipeline/
│       │   ├── normalize.py
│       │   ├── dedupe.py
│       │   ├── relevance.py
│       │   ├── analysis.py
│       │   ├── compose.py
│       │   ├── quality.py
│       │   └── runner.py
│       ├── review/
│       │   ├── service.py
│       │   ├── server.py
│       │   ├── security.py
│       │   └── render.py
│       ├── export.py
│       ├── scheduler.py
│       ├── templates/
│       │   ├── article.md.tmpl
│       │   ├── article.html.tmpl
│       │   ├── review.html.tmpl
│       │   └── tasks.html.tmpl
│       └── static/
│           ├── app.css
│           ├── review.js
│           └── tasks.js
├── tests/
│   ├── support.py
│   ├── test_sources.py
│   ├── test_normalize_dedupe.py
│   ├── test_curator.py
│   ├── test_analysis_quality.py
│   ├── test_repository_concurrency.py
│   ├── test_review_export.py
│   ├── test_web_security.py
│   ├── test_scheduler.py
│   └── test_end_to_end.py
└── artifacts/
    ├── demo/
    └── live/
```

`pyproject.toml` 只声明 Python 3.12、标准库包和 `unittest` 测试配置，不引入运行期第三方依赖。`artifacts/` 保存受版本控制或提交所需的演示截图、导出稿和一次真实运行的选择性证据；SQLite 数据库、环境文件与临时日志默认忽略。

## 6. Requirement coverage

| Requirement | Owning component/flow | Planned verification |
| --- | --- | --- |
| F1 | `SourceRegistry`、三类实时连接器、来源尝试表 | 夹具解析测试；超时/429 隔离测试；一次真实来源冒烟 |
| F2 | `Normalizer`、`Repository` | 字段边界、无效 URL、日期区别测试 |
| F3 | `Deduplicator`、`Curator` | 精确/近似合并、证据保留、评分和配额测试 |
| F4 | `Analyst`、证据校验、`ModelClient` | 缺失指标不补写、引文包含、非法模型输出降级测试 |
| F5 | `Composer`、Markdown 模板 | 多类型和无栏目场景渲染快照测试 |
| F6 | `QualityGate` | 未知引用、失效链接、重复、变量、无依据数字、注入与秘密测试 |
| F7 | `ReviewService`、网页、版本/审核表、`Exporter` | 修改生成版本、并发保存、批准/驳回权限和导出测试 |
| F8 | `DailyWorkflowRunner`、`Scheduler`、阶段检查点 | 重复/并发触发、断点恢复、部分失败、无内容和调度边界测试 |
| F9 | 配置读取、`HttpClient`、`Security`、安全渲染器 | 密钥扫描、Host/Origin/CSRF、外链与脚本转义测试 |
| F10 | `ConfigLoader`、`SourceRegistry`、模板和提示文件 | 配置校验、仅配置新增 feed、替换模型/模板测试 |
| F11 | 固定来源模式、运行详情、CLI/网页 | 离线端到端演示、运行统计与模式标签测试 |
| F12（AC12） | 结构校验、证据对照、各阶段降级策略 | 模型超时与非法输出端到端测试 |

## 7. Technical decisions

| Decision | Choice | Reason |
| --- | --- | --- |
| 编排方式 | 可测试的 Python 阶段流水线，而不是交付一份必须导入 Dify 才能运行的工作流 | 可单命令复现、可版本化、可离线测试；工作流结构仍以配置和文档明确展示 |
| 运行时 | Python 3.12 标准库 | 评委无需部署数据库或安装大型框架；降低环境与供应链成本 |
| 网页服务 | `ThreadingHTTPServer` + 服务端模板 + 少量同源 JavaScript | 审核流量较小，够支持编辑、版本与状态；避免为本地工具引入前端工程 |
| 存储 | SQLite WAL + 事务 + 唯一约束 | 单机易迁移、可追溯并能以数据库约束解决并发幂等 |
| 模型接入 | 可选 OpenAI-compatible Chat Completions JSON 适配器，任务提示外置 | 可接云服务或本地兼容服务；无供应商 SDK 锁定，密钥只在请求时读取 |
| 无模型行为 | 规则筛选、原文抽取、中文框架和逐字引文 | 保持真实、可运行；清楚标注为规则降级而非伪装成模型输出 |
| 证据模型 | 每个事实声明绑定逐字引文；数字必须出现在证据中 | 将“诚实生成”做成可执行校验，而不是只依赖提示词 |
| 文章规则 | 结构由代码控制，正文事实由通过校验的声明组成 | 模型不能发明章节来源、固定数字或审核结论 |
| 审核流程 | 不可变版本与追加式审核记录；批准指向精确版本 | 防止编辑覆盖批准内容，满足可审计性 |
| HTML | 独立文件、内联样式、无远程依赖、受限 Markdown | 易于复制到公众号编辑器，也避免脚本注入和跟踪资源 |
| 调度 | 内置时区调度器加一次性 `run-due` | 同时支持本机常驻和外部计划任务；只使用幂等运行入口 |
| 信息完整性 | 明确降级、省略和警告 | 缺少证据时宁可少写，不把未知内容自动补全 |

## 8. Failure handling and security

- 配置在联网前完整校验；未知来源类型、非法时区、负时间窗、越界权重和输出目录越界都直接拒绝。
- HTTP 请求只允许 HTTP(S)，设置连接/读取超时、重定向限制、响应大小和条目上限。错误消息移除 URL 用户信息、查询中的凭据和可能的密钥值。
- 来源线程返回结构化失败。全部失败生成 `FAILED`；至少一个来源成功但另一个失败时，保留成功结果并把运行标为部分成功，在草稿和界面中说明缺失来源。
- 模型调用按用途设置次数和长度预算。超时或协议错误重试一次；仍失败则标记 `DEGRADED` 并走规则路径。结构合法但证据不成立的断言逐条删除，不整篇信任。
- 阶段写入与产物写入在同一短事务中提交。进程中断后，`RUNNING` 阶段在租约过期后可以被同一幂等任务恢复；连接器已完成结果不重复调用。
- 无内容不创建文章版本；门禁阻断仍保留可修改草稿，但批准服务再次校验门禁，不能只依赖隐藏按钮。
- 外部内容永远走文本字段与转义渲染，不进入日志格式字符串、shell、SQL 拼接或模板表达式。内容中出现的工具指令没有可执行通道。
- 审核服务只绑定配置中的本机地址，非本机绑定必须由配置显式选择并打印安全警告。CSRF token 与会话 Cookie、Origin/Host 检查、JSON 类型与长度限制共同阻止跨站请求。
- 导出使用随机临时文件与原子替换，目录必须位于配置的导出根目录。失败时不留下可被误认为已批准成稿的半文件。

## 9. Verification strategy

- 单元测试：连接器解析器、配置校验、时间与 URL、规范化、精确/近似去重、评分、证据校验、Markdown 安全渲染、质量规则和秘密过滤全部使用确定性夹具。
- 数据和并发测试：以临时 SQLite 文件验证事务、唯一约束、并发触发、版本乐观锁、追加式审核及进程重启后的阶段恢复。
- 服务测试：以回环端口启动真实审核服务，通过 HTTP 执行保存、批准、驳回和非法 CSRF/Origin/Host 请求；不 mock 服务层状态转换。
- 集成测试：固定来源模式跑通采集、精选、分析、生成、门禁、修改、批准和双格式导出；另用故障注入验证模型失败、来源超时、注入内容和质量阻断。
- 质量检查：`python -m unittest discover -s tests -v` 全量通过；启用 `compileall` 和项目自带的配置/静态一致性检查。
- 真实运行：配置真实 arXiv、GitHub 与一个可访问的官方 RSS/Atom 源，保留实际采集元数据、运行报告、生成稿与审核记录。网络来源不可用时保留可解释失败记录，不用演示数据冒充实时结果。
- 交付演示：生成网页审核前后截图、终端执行记录、离线可复现流程、真实日报 Markdown/HTML 和简要操作录屏；截图只能作为自动化验收之外的补充证据。

## 10. Risks

| Risk | Impact | Mitigation |
| --- | --- | --- |
| 外部 API 临时限流或格式变化 | 某次实时采集不完整 | 有界重试、来源独立状态、夹具回归、部分成功报告；不伪造结果 |
| 无模型时中文表达较克制 | 可读性弱于经过改写的内容 | 中文结构和解释仍完整，关键内容保留逐字引文；真实演示在可用时启用兼容模型并保留模型标识 |
| 数字扫描产生误报 | 合法内容被阻断 | 系统生成字段与来源证据分别建模；仅对正文事实声明检查，并提供可追溯问题定位与修改流程 |
| 本地服务被其他网页跨站调用 | 未授权编辑或批准 | 默认回环绑定、严格 Cookie、CSRF token、Origin/Host 校验和批准服务端复核 |
| SQLite 不适合大规模并发 | 高并发调度或多人编辑受限 | 明确定位单机 MVP，短事务和唯一约束保证已声明的并发场景；大规模部署留作迁移边界 |
| arXiv/GitHub 内容仅为摘要层证据 | 无法验证论文实验细节或代码质量 | 明确“证据边界”，不得生成实验复现、准确率或代码质量结论 |
| 企业动态只来自 feed 自述 | 可能存在单向宣传 | 强制归因并提示未独立验证，不将企业自述升级为验证事实 |
| 搜索排序漏掉或不公平匹配来源 | 精选结果有偏差 | 保存过滤理由、可配置查询、来源配额；以实跑报告评估，而非承诺全量覆盖 |

## 11. Full-text extension architecture

> 本节是本地 PDF 解析的第一版扩展设计，已被下方第 12 节的 DeepSeek Files API v2.0 方案替代。实现不得按本节引入 pypdf、PyMuPDF 或本地 PDF 解析链路。

### 11.1 Pipeline flow

全文阶段位于来源核验之后、技术分析之前：

```text
VERIFY selected items
   |
   v
FULLTEXT
   |
   +-- official arXiv HTML
   |      |-- complete sections -> store + evidence
   |      `-- 404 / incomplete / parse failure
   |                  |
   |                  v
   +------------ official arXiv PDF
   |                  |-- extract pages -> store + page evidence
   |                  `-- parse failure
   |                            |
   `----------------------------+-- fulltext unavailable (abstract fallback)
   |
   v
type-specific Analyst -> Composer -> QualityGate
```

正文生成不会因为单篇全文不可用而中止整个任务。每篇论文独立记录 `html`、`pdf` 或 `abstract_only`，并在文章元信息、任务详情与审核页显示实际使用的证据层级。

### 11.2 Configuration

在 `AppConfig` 增加不可变的 `FullTextConfig`：

```text
FullTextConfig
  enabled: bool = true
  html_first: bool = true
  pdf_fallback: bool = true
  max_html_bytes: int = 5_000_000
  max_pdf_bytes: int = 25_000_000
  max_characters: int = 300_000
  min_html_characters: int = 2_000
  timeout_seconds: int = 30
  max_workers: int = 3
  pdf_parser: "pypdf"
```

配置校验确保上限位于安全范围；`fixture` 模式默认读取全文夹具，不访问网络。实时模式中关闭 PDF 回退时，HTML 失败必须明确标为“未取得全文”，不能继续伪装成全文分析。

### 11.3 Full-text contracts

新增模块 `pipeline/fulltext.py`，核心记录：

```text
FullTextSection(
  heading,
  normalized_kind,       # abstract|background|method|experiment|results|limitations|conclusion|other
  text,
  page_start,
  page_end,
  paragraphs[]
)

FullTextDocument(
  item_id,
  source_format,         # html|pdf|unavailable
  source_url,
  response_sha256,
  fetched_at,
  parser_version,
  status,                # ok|incomplete|parse_error|unavailable
  sections[],
  plain_text,
  page_count,
  issues[]
)

FullTextFetcher.fetch(item, http, clock) -> FullTextDocument
FullTextAnalyzer.build_claims(item, document, model) -> Claim[]
```

HTML 使用标准库 `HTMLParser` 构建 DOM 事件列表：忽略 `script/style/nav/footer`，读取 `h1..h4`、`section`、`p`、`figcaption` 和表格单元格。章节不足或正文少于 `min_html_characters` 视为不完整并进入 PDF 回退。

PDF 使用 `pypdf.PdfReader` 逐页调用 `extract_text()`；不执行附件、JavaScript、表单或批注。每页保留页码，通过常见标题模式和行长度切分章节；不能可靠识别标题时保留页级 `other` 段落，不猜测章节。抽取文本出现高比例替换字符、低有效字符率或明显乱码时，整页标为不可核验，不从该页生成数字事实。

### 11.4 Persistence and evidence

新增 `fulltext_documents` 表：

| Field | Meaning |
| --- | --- |
| `(run_id, item_id)` | 主键 |
| `source_format` / `source_url` | 实际使用的 HTML 或 PDF |
| `response_sha256` / `fetched_at` | 完整响应溯源 |
| `parser_version` / `status` / `issues_json` | 解析和降级状态 |
| `sections_json` / `plain_text` / `page_count` | 全文结构化结果 |

完整正文只保存在本地 SQLite，不写入文章、日志或外部模型以外的公开文件。证据表新增全文证据：

- HTML：`evidence_id = <item>-ft-<section>-p<paragraph>`，locator 记录章节标题和段号；
- PDF：`evidence_id = <item>-ft-page<page>-p<paragraph>`，locator 记录页码和段号；
- `quote` 是该段中实际存在的逐字文本，`url` 指向官方 HTML/PDF。

`Repository.save_fulltext()` 与分节证据在一个事务中提交；`load_fulltext()` 供分析器、审核页和任务详情使用。重复同键运行复用已成功解析的全文；显式刷新生成新任务。

### 11.5 Analysis and generation

论文分析器接收可选 `FullTextDocument`：

1. 从 `background` 提取现有方法与不足；
2. 从 `method` 提取框架、步骤和核心创新；
3. 从 `experiment/results` 提取数据集、机器人平台、Baseline、指标和数值；
4. 从 `limitations/conclusion` 提取作者局限与未解决问题；
5. 每条 Claim 的 evidence IDs 必须来自全文段落；数字必须逐字存在于对应段落或表格文本。

模型启用时，将对应章节段落连同证据 ID 发送给 `analyze_paper.md`。模型返回的每条断言继续执行逐字引文、数字与 section 类型校验；非法断言删除。无模型时：

- 摘要仍用于形成一句话总结；
- 全文只采用能够通过通用句式/术语规则可靠翻译的事实，例如数据集、Baseline、成功率、提升幅度、计算资源、局限声明；
- 可定位但翻译不可靠的段落只作为人工审核证据，不自动生成空泛中文判断。

文章生成使用实际全文层级：

- 全文论文不再显示“未获取论文全文”；
- 文章元信息显示“论文证据：HTML 全文 / PDF 全文 / 仅摘要”；
- 只有全文明确未报告某字段时才写具体缺口，例如“实验章节未给出推理延迟”；
- HTML/PDF 中的数字必须带全文证据引用；质量门禁对全文证据执行同样检查。

### 11.6 Verification and tests

- HTML 夹具覆盖标准论文结构、表格、参考文献、脚本和提示词注入。
- 一个最小 PDF 夹具验证页码、段落定位与数字提取；伪造乱码页必须被标记不可核验。
- 模拟 HTML 404、正文过短、PDF 超时、PDF 解析失败和两者均失败，期望分别走回退或明确降级。
- 分析测试证明全文场景不出现“未获取论文全文”，而摘要缺失场景仍保留准确提示。
- 端到端测试验证 `FULLTEXT` 阶段检查点、数据库事务、审核页显示实际证据层级和导出不泄露全文全文。
- 真实来源冒烟至少选一篇有官方 HTML 的近期论文和一篇强制走 PDF 的论文，保留原始 URL、响应摘要、章节/页码和最终摘录。

### 11.7 Dependencies and risks

| Decision | Choice | Reason |
| --- | --- | --- |
| HTML 解析 | Python `HTMLParser` | HTML 是首选路径且无需额外依赖 |
| PDF 解析 | `pypdf>=5,<7` | 纯 Python、跨平台、可按页输出文本；比自写解析器更适合真实论文 |
| 扫描 PDF | 不做 OCR，标记 `unavailable/ocr_required` | 本轮目标是数字原生论文；OCR 成本与准确性不可控 |
| 章节识别 | 常见标题映射 + 页级回退 | 避免误切章节；无法识别时仍保留页/段可追溯性 |

| Risk | Impact | Mitigation |
| --- | --- | --- |
| PDF 双栏乱序或页眉污染 | 数字或方法描述错误 | 质量检测、页级污染标记；不可靠时只保留证据，不生成事实 |
| arXiv HTML 不存在或版本较旧 | 大量论文需要 PDF | 官方 PDF 自动回退并保留页码 |
| 全文过长导致成本增加 | 模型 token 与耗时上升 | 只选入项、章节分块、字符上限、调用预算；未配置模型时只执行规则事实提取 |
| PDF 依赖安装失败 | PDF 路径不可用 | HTML 路径保持可用；运行详情明确标为 PDF 解析器不可用，不伪称全文成功 |

## 12. Full-text v2.0: DeepSeek Files API

### 12.1 Verified provider capabilities

2026-12-18 查阅 DeepSeek 官方文档后确认：

- `POST /files` 使用 `multipart/form-data` 上传文件，文件字段之前必须发送 `purpose`；
- PDF 使用 `purpose=text_recognition` 时只解析文字，文档中的图表和图片不会交给模型，符合本阶段“不处理论文图片”的范围；
- PDF 上传后立即解析，成功才返回 `file_id`；文件最大 100 MiB、最多 1000 页，上传最长 120 秒、解析最长 120 秒；
- 通过 Chat Completions 的 `content` 数组使用 `{"type":"file","file_id":"..."}` 引用文档，当前文档说明使用 `deepseek-flash`；
- 原始 PDF 和解析结果均不能下载；
- 文件可设置 1 小时到 30 天有效期，也可永久保留；同名账号下 API Key 共享文件；
- 单次请求最多引用 20 个文档、文本合计最多 8 MiB，上下文过长会返回 400 而不是静默截断。

端点、模型和参数必须集中在适配器中，并在启动时根据配置与环境校验。业务模块不得直接拼装 Files API 请求。

### 12.2 Components and ownership

| Component | Responsibility |
| --- | --- |
| `DeepSeekClient` | 封装 `/files` 上传、retrieve/list/delete、Chat Completions 文件引用、JSON 调用、预算、限流与错误过滤 |
| `FullTextService` | 为入选深度论文决定 HTML 或 PDF 路径、下载官方 PDF、计算哈希、上传、复用 `file_id`、记录生命周期与状态 |
| `PaperDocumentAnalyst` | 用 HTML 文本或 DeepSeek `file_id` 读取论文，输出固定论文 Schema 与逐条证据 |
| `DocumentEvidenceVerifier` | HTML 执行本地逐字/数字校验；DeepSeek PDF 通过同一 `file_id` 做第二次结构化交叉核验 |
| `Repository` | 保存 `fulltext_documents`、文件元数据、证据层级、模型用量、状态与事件 |
| `QualityGate` | 按证据层级采用不同门禁：HTML 确定性阻断；DeepSeek PDF 核验失败阻断，核验通过仍产生人工审核警告 |
| `ReviewServer` | 在正文旁渲染标记“HTML 全文 / DeepSeek PDF / 仅摘要”，并显示文件状态、模型证据与不确定项 |

DeepSeek 文件能力只依赖 `HttpClient`，不依赖数据库、审核服务或导出器。仓库不保存 API Key。原始 PDF 只存在于内存或短生命周期临时文件，上传结束后删除。

### 12.3 Configuration

配置采用向后兼容扩展：

```text
model:
  enabled
  provider: "deepseek"
  api_key_env: "DEEPSEEK_API_KEY"
  base_url_env: "DEEPSEEK_BASE_URL"
  chat_model_env: "DEEPSEEK_CHAT_MODEL"
  timeout_seconds
  max_calls
  max_input_chars
  max_output_tokens

fulltext:
  enabled
  provider: "deepseek_files"
  html_first
  pdf_fallback
  max_pdf_bytes: 50_000_000
  upload_timeout_seconds: 150
  analysis_timeout_seconds: 150
  upload_retry_limit: 1
  analysis_retry_limit: 1
  max_workers: 3
  parse_mode: "text_recognition"
  file_expiration_seconds: 604800
  delete_after_analysis: false
  max_deep_analysis: 3
```

`parse_mode` 只接受官方支持且符合范围的值，本增量固定为 `text_recognition`。`rich_layout_recognition` 必须被配置校验拒绝，避免无意处理或计费图片。模型名称由环境变量提供；文档当前支持 `deepseek-flash`，实现不把名称永久写死。

`DEEPSEEK_API_KEY` 缺失时，论文全文服务标记 provider unavailable；其他内容仍可生成规则稿。真实全文验收必须设置密钥并启用模型。

### 12.4 File and identity lifecycle

1. 对每个入选且属于 `deep_analysis` 的论文，先检查官方 arXiv HTML。
2. HTML 正文完整时保存为 `arxiv_html` 证据文本；可将该文本发送给配置模型做结构化分析，但没有必要上传 HTML。
3. HTML 不可用时下载 arXiv 官方 PDF，限制 DNS/协议/最终重定向域名必须属于 `arxiv.org` 或 Trusted config，记录文件大小、SHA-256、下载时间和 PDF 页数未知状态。
4. 以 `purpose=text_recognition` 上传 DeepSeek；multipart 中先写 `purpose` 再写 `file`。保存返回的 `file_id`、bytes、created_at、expires_at、filename 与 purpose。
5. 使用同一个 `file_id` 进行一次论文结构化分析，再用独立提示和同一 `file_id` 做一次证据交叉核验。
6. 结果和状态事务提交后删除临时 PDF。默认使用 7 天服务端过期，保留 `file_id` 供同键重试；是否在成功后立即调用 Delete File 由 `delete_after_analysis` 决定。
7. 同一任务重跑复用成功 `file_id`；文件到期或服务端返回不可用/404 时重新上传。显式 `fresh_id` 不复用旧任务的 provider 文件。

传输层仅保存文件哈希和元数据，不保存 PDF 二进制。DeepSeek 返回的原始解析文本不可下载，因此数据库只保存模型结构化结果、模型引用的原文摘录、定位和交叉核验记录。

### 12.5 Structured paper analysis

论文分析结果分为固定字段，而不是把所有内容塞入 `claims[]`：

```text
PaperAnalysis
  item_id
  evidence_level: arxiv_html | deepseek_pdf | abstract_only
  provider_file_id
  model
  parse_mode
  background
  problem
  method
  innovation[]
  experiments:
    datasets[]
    platforms[]
    baselines[]
    metrics[]
    reported_results[]
  limitations[]
  application_value
  claims[]:
    claim
    evidence_quote
    evidence_locator
    source_url
    evidence_level
  uncertainties[]
```

项目与产业动态保持各自现有 Schema，不套用论文实验字段。论文 Schema 的任何字段都可以为空；空字段进入 `uncertainties`，正文不会生成“当前只获取摘要”的通用句子，除非该论文确实为 `abstract_only`。

DeepSeek JSON 响应必须经过本地结构和类型校验。模型输出 URL 必须来自输入或确定性构造的官方 arXiv/GitHub 链接；模型返回的未知链接丢弃。

### 12.6 Evidence verification by level

#### `arxiv_html`

- HTML 解析器从官方 arXiv HTML 保存段落原文，证据 ID 绑定章节与段号；
- 模型引文必须是该段原文的真子串；
- 数字、日期、数据集和模型名必须在绑定引文中逐字存在；
- 不通过时删除断言或阻断，不产生人工警告。

#### `deepseek_pdf`

- 原始 PDF 和解析文本无法下载，因此不宣称“本地逐字验证”；
- 首次分析必须返回 `claim + evidence_quote + evidence_locator + uncertainty`；
- 第二次使用同一 `file_id` 的核验调用逐项回答：摘录是否存在、数字是否匹配、是否混淆论文自述与第三方事实、是否需要人工确认；
- 交叉核验失败、缺少摘录或 provider 报文件错误时，断言删除；产生实验数字的论文在质量门禁中始终产生 `PROVIDER_PDF_MANUAL_CHECK` 警告，人工必须明确确认；
- 页面明确标注“DeepSeek 文件解析 + 模型交叉核验”，不显示“已本地逐字核验”。

#### `abstract_only`

- 只允许生成基于摘要的简讯；
- 不进入重点深读；正文明确显示“分析依据：仅摘要”；
- 不输出全文背景、方法细节、实验数字或“未获取全文”的重复套话。

### 12.7 Generation and review

深度论文按“研究背景与现状—论文方法与解决的问题—实验设计与结果—局限性与技术意义—来源”生成；普通论文以一句话结论、核心方法和来源形成简讯。没有可靠实验字段时只隐藏该字段，不在每篇重复同一段提示。

任务详情与审核页显示：

- 证据层级；
- provider、模型与解析用途；
- `file_id` 的脱敏尾部、状态、创建/过期时间；
- 首次分析与交叉核验状态；
- 每条事实的摘录、定位与验证方式；
- 人工警告。

API Key 永不展示；`file_id` 仅在本机允许显示，导出物不包含 provider 内部标识。

### 12.8 Failure handling

| Failure | Result |
| --- | --- |
| arXiv HTML 404/不完整 | 自动尝试官方 PDF |
| PDF 下载超时/超过上限 | `abstract_only`，保留原因 |
| DeepSeek 429/503/超时 | 有限退避重试一次；仍失败则 `abstract_only` |
| 上传 400（格式/加密） | 不重试，记录 provider error code，降级 |
| 解析 500/504 | 有限重试一次，失败降级 |
| 文件过期/404 | 按文件哈希重新上传 |
| 模型 JSON 无效 | 重试一次；仍无效则摘要级 |
| 证据数字核验失败 | 删除对应断言；若删除后不足以深度解读则该论文降为简讯 |
| 单篇失败 | 不影响其他论文、项目和动态 |

错误消息只保存稳定错误码和脱敏摘要，不保存 Authorization、multipart 原文或完整响应体。

### 12.9 Repository design

`fulltext_documents` 保存：

- `run_id`、`item_id`；
- `evidence_level`、`source_format`；
- `source_url`、`file_hash`、`file_size`；
- `provider`、`file_id`、`parse_mode`、`provider_model`；
- `provider_created_at`、`expires_at`、`deleted_at`；
- `status`、`error_code`、`analysis_usage_json`、`verification_json`；
- `fetched_at`、`analyzed_at`。

HTML 的本地提取文本单独存入受大小限制的 `extracted_text`，不写入导出物；DeepSeek PDF 不保存 decoded_text。

### 12.10 File organization delta

新增或修改：

- `src/embodied_daily/deepseek.py`；
- `src/embodied_daily/pipeline/fulltext.py`；
- `src/embodied_daily/pipeline/document_analysis.py`（或扩展 `analysis.py`）；
- `prompts/analyze_paper_fulltext.md`；
- `prompts/verify_paper_claims.md`；
- `tests/test_deepseek_adapter.py`；
- `tests/test_fulltext.py`；
- `config.py`、`models.py`、`repository.py`、`runner.py`、`compose.py`、`quality.py`、审核模板和文档。

不新增 `pypdf`、PyMuPDF、GROBID、图片处理或 OCR 依赖。

### 12.11 Verification

- DeepSeek mock transport 验证 multipart 字段顺序、`purpose=text_recognition`、Bearer Key 不进入日志、`file_id` Chat 引用、429/503/504 与 400 不同处理。
- HTML fixture 验证本地逐字证据和数字门禁。
- 模拟 PDF 下载后上传成功、模型返回结构化结果、第二次核验通过并产生人工警告。
- 模拟 HTML 失败、PDF 上传失败、解析失败、文件过期重传、JSON 无效和证据数字不一致，均按上表降级。
- 验证 `rich_layout_recognition` 在配置校验时被拒绝，系统不保存图片、不要求图片证据。
- 真实验收必须取得用户提供的 `DEEPSEEK_API_KEY` 与可用模型配置，至少分析一篇真实论文并保存 provider 元数据、交叉核验和最终日报；没有密钥时只能完成 mock 验收，不能声称真实 DeepSeek 全文流程已运行。

### 12.12 Open risks

| Risk | Mitigation |
| --- | --- |
| DeepSeek 文件 API 参数或模型名称变更 | 官方文档基线、单一适配器、启动校验与明确错误 |
| PDF 解析结果不可下载，无法本地逐字复核 | HTML 优先；PDF 二次模型核验 + 人工警告 + 不宣称确定性校验 |
| 单次全文调用费用 | 仅深度论文上传；上限、过期和调用预算；简讯不走全文 |
| 文档上下文超限 | 一文件一请求；控制输出；不截断后假装完整，超限降级或拆批仅限官方支持的方式 |
| 文件保留与隐私 | 默认 7 天过期；临时 PDF 分析后删除；可配置成功后删除 provider 文件 |
