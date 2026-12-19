# 具身智能日报 Agent 工作流 Task Plan

## Extension Approval

Status: Approved
Evidence: User instructed "直接进入实现" on 2026-12-18 after approving local HTML/pypdf full-text parsing.

## Approval

Status: Approved
Evidence: User said "批准task" on 2026-12-18.

## 1. Prerequisites

- `spec.md` 与 `plan.md` 已获用户批准。
- 本机具备 Python 3.12。实时采集演示需要访问 arXiv、GitHub 和公开 RSS/Atom 地址；自动测试与固定来源演示不依赖外网。
- 大模型不是运行前提。若环境设置了 `EMBODIED_DAILY_LLM_API_KEY`、`EMBODIED_DAILY_LLM_BASE_URL` 和 `EMBODIED_DAILY_LLM_MODEL`，真实演示可使用兼容服务；否则必须显示并使用规则降级。
- 实施时不安装运行期第三方包。可编辑安装只用于生成 `embodied-daily` 命令。

## 2. File map

| Path | Action | Purpose |
| --- | --- | --- |
| `.github/workflows/daily.yml` | Create | 提供只生成待审核任务的每日计划任务示例 |
| `.gitignore` | Create | 排除虚拟环境、密钥、数据库、临时日志与缓存 |
| `.env.example` | Create | 说明可选模型与 GitHub 环境变量名称，不含真实值 |
| `README.md` | Create | 展示项目价值、快速启动、操作流程、目录与成本说明 |
| `pyproject.toml` | Create | 声明 Python 3.12、可编辑安装、命令入口与测试设置 |
| `config/daily.json` | Create | 提供可校验的正式默认流程配置和真实来源配置 |
| `docs/architecture.md` | Create | 解释阶段、证据链、数据表、状态和扩展方式 |
| `docs/operations.md` | Create | 说明实时、演示、定时、审核、导出和故障排查 |
| `fixtures/sources/arxiv_embodied.json` | Create | 提供固定 arXiv 响应和真实感内容记录 |
| `fixtures/sources/github_embodied.json` | Create | 提供固定 GitHub Search 响应 |
| `fixtures/sources/rss_official.json` | Create | 提供固定 RSS/Atom 官方动态响应 |
| `fixtures/sources/injection_attack.json` | Create | 提供含提示词注入、秘密诱导与脚本内容的隔离样例 |
| `prompts/curate.md` | Create | 约束语义筛选输出与允许字段 |
| `prompts/analyze_paper.md` | Create | 约束论文证据分析 |
| `prompts/analyze_project.md` | Create | 约束开源项目证据分析 |
| `prompts/analyze_news.md` | Create | 约束官方动态归因分析 |
| `prompts/quality_review.md` | Create | 约束模型初审只发现问题、不覆盖确定性门禁 |
| `src/embodied_daily/__init__.py` | Create | 暴露包版本与公共入口版本 |
| `src/embodied_daily/__main__.py` | Create | 支持 `python -m embodied_daily` |
| `src/embodied_daily/cli.py` | Create | 实现校验、运行、审核、导出、服务和调度命令 |
| `src/embodied_daily/clock.py` | Create | 统一 UTC、Asia/Shanghai 与可注入测试时钟 |
| `src/embodied_daily/config.py` | Create | 解析、合并、校验配置并计算配置哈希 |
| `src/embodied_daily/models.py` | Create | 定义不可变领域记录、状态、结果与异常类型 |
| `src/embodied_daily/http.py` | Create | 实现受限 HTTP 请求、重试、退避与响应上限 |
| `src/embodied_daily/llm.py` | Create | 实现可选 OpenAI-compatible JSON 调用、预算与证据校验辅助 |
| `src/embodied_daily/repository.py` | Create | 实现 SQLite 架构、事务、幂等、版本与审核存储 |
| `src/embodied_daily/sources/__init__.py` | Create | 组织来源模块公共导出 |
| `src/embodied_daily/sources/base.py` | Create | 定义 `SourceConnector`、`FetchResult` 与解析辅助 |
| `src/embodied_daily/sources/arxiv.py` | Create | 解析 arXiv Atom 响应并输出统一原始记录 |
| `src/embodied_daily/sources/github.py` | Create | 调用/解析 GitHub Search 仓库响应 |
| `src/embodied_daily/sources/rss.py` | Create | 解析 RSS 2.0 与 Atom feed |
| `src/embodied_daily/sources/fixture.py` | Create | 从受控夹具运行与实时来源相同的连接器路径 |
| `src/embodied_daily/sources/registry.py` | Create | 按已校验配置创建连接器并隔离单项配置 |
| `src/embodied_daily/pipeline/__init__.py` | Create | 组织流水线模块公共导出 |
| `src/embodied_daily/pipeline/normalize.py` | Create | 规范 URL、时间、文本、标识并隔离无效项 |
| `src/embodied_daily/pipeline/dedupe.py` | Create | 执行精确与近似合并并保留全部来源 |
| `src/embodied_daily/pipeline/relevance.py` | Create | 执行主题分类、规则评分、配额和可选语义补充 |
| `src/embodied_daily/pipeline/analysis.py` | Create | 提取引文并形成带证据的差异化分析 |
| `src/embodied_daily/pipeline/compose.py` | Create | 形成章节计划并渲染中文 Markdown 草稿 |
| `src/embodied_daily/pipeline/quality.py` | Create | 实现确定性质量门禁与可选模型初审 |
| `src/embodied_daily/pipeline/runner.py` | Create | 编排阶段、检查点、降级、恢复和部分成功 |
| `src/embodied_daily/review/__init__.py` | Create | 组织审核模块公共导出 |
| `src/embodied_daily/review/service.py` | Create | 实现版本化编辑、批准/驳回和导出资格 |
| `src/embodied_daily/review/render.py` | Create | 实现受限 Markdown 渲染与来源页生成 |
| `src/embodied_daily/review/security.py` | Create | 实现 CSRF、Cookie、Host/Origin 与秘密脱敏检查 |
| `src/embodied_daily/review/server.py` | Create | 实现本地任务页、审核页和 JSON 接口 |
| `src/embodied_daily/export.py` | Create | 从精确批准版本原子导出 Markdown 与自包含 HTML |
| `src/embodied_daily/scheduler.py` | Create | 计算 Asia/Shanghai 每日触发并调用幂等入口 |
| `src/embodied_daily/templates/article.md.tmpl` | Create | 定义可复用日报 Markdown 结构 |
| `src/embodied_daily/templates/article.html.tmpl` | Create | 定义无远程依赖的微信排版迁移 HTML |
| `src/embodied_daily/templates/review.html.tmpl` | Create | 定义编辑、来源证据、门禁与历史页面 |
| `src/embodied_daily/templates/tasks.html.tmpl` | Create | 定义任务列表和状态筛选页面 |
| `src/embodied_daily/static/app.css` | Create | 提供响应式审核界面和成稿样式 |
| `src/embodied_daily/static/review.js` | Create | 实现保存、批准、驳回与错误反馈 |
| `src/embodied_daily/static/tasks.js` | Create | 实现状态筛选、刷新和运行入口反馈 |
| `tests/__init__.py` | Create | 标记测试包并集中测试兼容辅助 |
| `tests/support.py` | Create | 提供临时目录、假时钟、假 HTTP、假模型与运行时构造器 |
| `tests/test_sources.py` | Create | 验证解析器、HTTP 限制、重试和来源隔离 |
| `tests/test_normalize_dedupe.py` | Create | 验证标准化、精确/近似去重和证据保留 |
| `tests/test_curator.py` | Create | 验证分类、评分、配额、理由和模型输出边界 |
| `tests/test_analysis_quality.py` | Create | 验证分析证据、缺失值、生成、门禁与注入防护 |
| `tests/test_repository_concurrency.py` | Create | 验证事务、幂等、并发、检查点、版本与恢复 |
| `tests/test_review_export.py` | Create | 验证编辑版本、批准/驳回和双格式导出 |
| `tests/test_web_security.py` | Create | 通过真实回环服务验证页面动作与跨站防护 |
| `tests/test_scheduler.py` | Create | 验证时区、每日边界、错过后触发与幂等 |
| `tests/test_end_to_end.py` | Create | 验证配置和完整离线成功/故障链 |
| `artifacts/demo/` | Create | 保存离线流程运行记录、审核截图和导出示例 |
| `artifacts/live/` | Create | 保存真实来源运行报告、日报与审核证据 |

## 3. Execution order

```text
T1 -> T2 -> T3 -> T4 -> T5 -> T6 -> T7 -> T8 -> T9 -> T10 -> T11 -> T12 -> T13
```

T2 至 T4 可以在保持接口不变时并行开发，但交付时按顺序逐项验证。T5 使用前面稳定的领域记录和仓库接口；T7 只编排已经独立测试的组件；T8、T9 分离业务审核与 HTTP 传输；T13 必须在前序自动化与文档全部通过后运行。

## 4. Tasks

### T1. 建立零依赖工程、领域模型与配置校验

- Depends on: None
- Files: `pyproject.toml`、`.gitignore`、`.env.example`、`src/embodied_daily/__init__.py`、`src/embodied_daily/__main__.py`、`src/embodied_daily/models.py`、`src/embodied_daily/clock.py`、`src/embodied_daily/config.py`、`src/embodied_daily/cli.py`、`tests/__init__.py`、`tests/test_end_to_end.py`
- Status: Pending

Steps:

1. 配置 Python 3.12、`src` 包发现、包内模板/静态资源和 `embodied-daily` 控制台入口，不添加运行期依赖。
2. 定义计划中的配置、内容、证据、分析、文章、审核、阶段和结果数据类，以及稳定枚举、错误类型和时钟接口。
3. 实现 JSON 配置读取、默认可选合并、严格类型/范围校验、环境变量引用和规范化 SHA-256。
4. 建立最小 CLI 分发器与 `validate` 命令；未知命令与非零退出码可测试。
5. 在 `test_end_to_end.py` 加入合法配置、多个字段错误一次报告、未知来源、非法时区和越界路径测试。

Verify:

- 运行 `python -m pip install -e .`，期望本地无运行期依赖安装成功并生成 `embodied-daily` 命令。
- 运行 `python -m embodied_daily --help`，期望列出后续命令框架且退出码为 0。
- 运行 `python -m unittest discover -s tests -p "test_end_to_end.py" -v`，期望 T1 配置测试全部通过。

### T2. 实现受限 HTTP 与三类实时来源连接器

- Depends on: T1
- Files: `src/embodied_daily/http.py`、`src/embodied_daily/sources/__init__.py`、`src/embodied_daily/sources/base.py`、`src/embodied_daily/sources/arxiv.py`、`src/embodied_daily/sources/github.py`、`src/embodied_daily/sources/rss.py`、`src/embodied_daily/sources/registry.py`、`tests/support.py`、`tests/test_sources.py`
- Status: Pending

Steps:

1. 实现只允许 HTTP(S)、限制重定向与响应大小、注入时钟、区分状态码并能解析有界 `Retry-After` 的 `HttpClient`。
2. 固定来源状态与 `FetchResult`，确保连接器异常被转换为 `timeout`、`rate_limited` 或 `parse_error` 而不泄漏响应体或凭据。
3. 实现 arXiv Atom 解析，保留首次/更新时间、分类、摘要、作者、摘要页和 PDF 地址，并遵守返回数量上限。
4. 实现 GitHub Search 解析，支持可选 Bearer Token，只映射仓库字段，不执行或下载仓库内容。
5. 实现 RSS 2.0/Atom 公共解析和内容清理；来源注册表在调用前确保类型支持。
6. 测试正常、空响应、429、5xx、超时、畸形 XML/JSON、超大响应、重定向和密钥不出现在错误文本中。

Verify:

- 运行 `python -m unittest discover -s tests -p "test_sources.py" -v`，期望连接器与 HTTP 测试全部通过。
- 测试中间件记录调用顺序，期望瞬时错误最多重试两次，永久错误只调用一次。

### T3. 实现标准化、去重与可解释精选

- Depends on: T1、T2
- Files: `src/embodied_daily/pipeline/__init__.py`、`src/embodied_daily/pipeline/normalize.py`、`src/embodied_daily/pipeline/dedupe.py`、`src/embodied_daily/pipeline/relevance.py`、`config/daily.json`、`tests/test_normalize_dedupe.py`、`tests/test_curator.py`
- Status: Pending

Steps:

1. 实现时间标准化、URL 规范化、稳定规范标识、文本截断、安全链接判断和必要字段隔离报告。
2. 实现 arXiv ID、DOI、GitHub 全名、URL 精确合并，以及同内容类型的标题相似度合并；合并结果保留所有 `item_sources` 与证据。
3. 实现按配置主题的关键词分类、时效/完整度/可靠性评分、风险标记、稳定排序和每类配额。
4. 为每个入选、降级或过滤决定输出分数构成与中文理由；禁止因为模型结果覆盖确定性的时间或精确匹配结果。
5. 提供包含真实 arXiv/GitHub/RSS 地址的 `config/daily.json`，演示配置与正式配置使用相同字段。
6. 测试日期口径、追踪参数、无效 URL/标题、相同链接、相同标题、不同来源合并、评分边界、配额和空主题。

Verify:

- 运行 `python -m unittest discover -s tests -p "test_normalize_dedupe.py" -v`，期望合并组保留所有原始链接。
- 运行 `python -m unittest discover -s tests -p "test_curator.py" -v`，期望每个决定都有分类、分项分数和理由。

### T4. 实现 SQLite 状态、事务与并发幂等

- Depends on: T1
- Files: `src/embodied_daily/repository.py`、`tests/test_repository_concurrency.py`
- Status: Pending

Steps:

1. 创建带版本号的幂等架构初始化，启用外键、WAL、忙等待和唯一/检查约束。
2. 实现运行、阶段、来源尝试、内容来源关联、证据、决定、分析、文章版本、门禁、审核和事件的事务方法。
3. 由 `trigger_key UNIQUE` 裁决重复运行；实现阶段检查点、输入哈希、任务状态和事件查询。
4. 实现文章版本 `base_version` 乐观并发检查；批准记录追加后提供只读约束，任何编辑都不能修改旧版本。
5. 测试并发创建同一触发、不同触发、两个保存版本冲突、事务回滚、进程重开后恢复、重复批准和无公开密钥字段。

Verify:

- 运行 `python -m unittest discover -s tests -p "test_repository_concurrency.py" -v`，期望所有并发测试通过且只存在一个常规任务有效键。
- 检查临时数据库日志，期望失败事务不留下半写入的来源、文章或审核记录。

### T5. 实现模型适配器与证据约束分析

- Depends on: T1、T3、T4
- Files: `src/embodied_daily/llm.py`、`src/embodied_daily/pipeline/analysis.py`、`src/embodied_daily/pipeline/relevance.py`、`prompts/curate.md`、`prompts/analyze_paper.md`、`prompts/analyze_project.md`、`prompts/analyze_news.md`、`tests/support.py`、`tests/test_analysis_quality.py`
- Status: Pending

Steps:

1. 实现模型开关、环境读取、调用次数/输入输出长度预算、JSON 提取与结构验证；错误只返回稳定错误码和耗时。
2. 接入策展器的可选语义补充，验证所有 `item_id`、标签和分数范围；非法输出直接保留规则结果。
3. 为论文、开源项目和官方动态生成句子级证据表；无模型时按实际字段形成中文事实类别和逐字引文。
4. 实现模型断言逐条校验：引文属于对应内容、数字逐字存在、缺失指标未补写、来源归因未升级。
5. 对模型超时、非法 JSON、未知标识、幻觉数字、跨内容引文和全部断言失败分别测试降级与阻断。

Verify:

- 运行 `python -m unittest discover -s tests -p "test_analysis_quality.py" -v`，期望 T5 分析测试全部通过。
- 使用缺失实验指标的假来源调用分析，期望结果不包含任何准确率、数据集或硬件数字。

### T6. 实现中文内容组合、模板与自动质量门禁

- Depends on: T3、T5
- Files: `src/embodied_daily/pipeline/compose.py`、`src/embodied_daily/pipeline/quality.py`、`src/embodied_daily/templates/article.md.tmpl`、`prompts/quality_review.md`、`tests/test_analysis_quality.py`
- Status: Pending

Steps:

1. 实现按可用内容生成章节计划，空缺类型不创建栏目，数量来自实际选择结果。
2. 从通过校验的事实声明生成中文标题、摘要、论文/项目/官方动态段落、边界说明、主编观察和来源表；规则路径逐字引用来源，模型改写不能新增链接。
3. 实现可检查模板占位符、系统生成日期/统计/模式字段和模板版本。
4. 实现质量门禁：未知/缺失引用、重复项、无证据数字、空栏目、残留变量、损坏结构、归因、注入、脚本和密钥检查。
5. 将模型初审作为只能追加问题的可选步骤，验证任何模型“通过”都不能清除确定性阻断。
6. 测试有模型、无模型、混合类型、无某类内容、无依据数字、空栏目、错误引用、企业自述、注入和秘密场景。

Verify:

- 运行 `python -m unittest discover -s tests -p "test_analysis_quality.py" -v`，期望全部通过。
- 检查生成夹具 Markdown，期望不存在未替换变量、空章节或孤立来源标识。

### T7. 编排可恢复流水线并保存运行证据

- Depends on: T2、T4、T6
- Files: `src/embodied_daily/pipeline/runner.py`、`fixtures/sources/arxiv_embodied.json`、`fixtures/sources/github_embodied.json`、`fixtures/sources/rss_official.json`、`fixtures/sources/injection_attack.json`、`src/embodied_daily/sources/fixture.py`、`src/embodied_daily/sources/registry.py`、`tests/test_end_to_end.py`
- Status: Pending

Steps:

1. 实现任务创建、配置哈希、触发键和固定阶段的顺序执行，模型在整条流水线解析阶段结束后才消费内容。
2. 并行采集启用来源，完整保存每次尝试；实现无内容、全部失败、部分成功和门禁阻断的明确结果。
3. 每阶段提交结果与统计；同键重跑复用完成阶段，显式 `fresh_id` 创建新任务；中断的租约任务可继续。
4. 保证草稿是 `COMPOSER` 产物，门禁阻断不丢失可修订版本；自动运行只进入待审核/阻断，不调用批准。
5. 加入固定来源模式标签、数量统计、耗时、模型状态和来源错误摘要。
6. 在 `test_end_to_end.py` 测试固定来源成功链、单项来源失败、全部失败、无入选、重复触发、阶段恢复、新鲜运行和注入来源只作为数据。

Verify:

- 运行 `python -m unittest discover -s tests -p "test_end_to_end.py" -v`，期望成功与故障链全部通过。
- 检查临时数据库，期望每个任务的阶段、来源尝试、证据和版本都能相互追溯。

### T8. 实现版本化人工审核与批准导出

- Depends on: T4、T6
- Files: `src/embodied_daily/review/__init__.py`、`src/embodied_daily/review/service.py`、`src/embodied_daily/review/render.py`、`src/embodied_daily/export.py`、`src/embodied_daily/templates/article.html.tmpl`、`src/embodied_daily/static/app.css`、`tests/test_review_export.py`
- Status: Pending

Steps:

1. 实现草稿读取和保存，原子创建新版本并对旧门禁、新正文重新计算版本哈希与质量门禁。
2. 实现批准/驳回：批准强制检查当前版本、门禁和警告确认；驳回必须填写原因；追加记录不可修改。
3. 实现只读取明确批准版本的导出资格、目录边界和原子文件写入。
4. 实现受限 Markdown 转 Markdown/HTML，外部文本转义，只允许安全标题、段落、列表、引用、强调和 HTTP(S) 链接。
5. 测试编辑产生新版本、旧版本不变、冲突保存、阻断批准、警告确认、驳回、批准后编辑重新审核、原子导出和无远程资源 HTML。

Verify:

- 运行 `python -m unittest discover -s tests -p "test_review_export.py" -v`，期望全部通过。
- 检查批准前后导出目录，期望驳回或仅编辑时没有已批准文件。

### T9. 实现本地任务与审核网页

- Depends on: T8
- Files: `src/embodied_daily/review/security.py`、`src/embodied_daily/review/server.py`、`src/embodied_daily/templates/review.html.tmpl`、`src/embodied_daily/templates/tasks.html.tmpl`、`src/embodied_daily/static/app.css`、`src/embodied_daily/static/review.js`、`src/embodied_daily/static/tasks.js`、`tests/test_web_security.py`
- Status: Pending

Steps:

1. 实现回环默认绑定、Host/Origin 校验、严格会话 Cookie、随机 CSRF token、请求体上限和静态路径白名单。
2. 实现任务列表、状态/模式标签、运行统计、文章预览、来源证据、门禁问题和版本历史页面。
3. 实现同源 JSON 保存、批准、驳回操作，设置 `base_version` 并显示版本冲突、门禁失败和成功反馈。
4. 实现移动端布局、键盘可用表单、加载/禁用状态和中文错误消息，不依赖远程脚本、字体或图片。
5. 在真实回环服务器上测试正常流程、错误 CSRF、恶意 Host/Origin、非法方法、超大正文、路径穿越和 HTML 注入。

Verify:

- 运行 `python -m unittest discover -s tests -p "test_web_security.py" -v`，期望真实 HTTP 流程和安全拒绝测试全部通过。
- 使用测试客户端读取任务页和审核页，期望页面包含来源标识、门禁严重级别、版本号和批准条件。

### T10. 完成 CLI、调度器和外部计划任务入口

- Depends on: T7、T8、T9
- Files: `src/embodied_daily/cli.py`、`src/embodied_daily/scheduler.py`、`.github/workflows/daily.yml`、`tests/test_scheduler.py`、`tests/test_end_to_end.py`
- Status: Pending

Steps:

1. 实现 `validate`、`run`、`list`、`show`、`save`、`approve`、`reject`、`export`、`serve`、`run-due` 与 `schedule` 命令及一致退出码。
2. CLI 审核命令调用同一 `ReviewService`；`save` 从 UTF-8 文件读取正文，审批/驳回保留审核人与原因。
3. 使用 `zoneinfo` 实现 Asia/Shanghai 下一次触发、夏令时安全计算、休眠切片和收到中断后的干净退出。
4. `run-due` 只执行已到点且尚未由该日键完成的常规任务；计划任务调用 `run` 时不包含批准/导出操作。
5. GitHub Actions 示例只安装、运行计划任务并上传待审核产物；写明外部凭据仅通过 Secrets 注入且不自动批准。
6. 测试跨午夜、无时区、已过时、进程重启、重复触发、CLI 退出码和审核命令权限复核。

Verify:

- 运行 `python -m unittest discover -s tests -p "test_scheduler.py" -v`，期望调度边界全部通过。
- 运行 `python -m embodied_daily validate --config config/daily.json`，期望退出码 0 并显示配置哈希与启用来源。
- 运行 `python -m embodied_daily --help` 和各命令 `--help`，期望列出已实现入口。

### T11. 完成全链路、并发、安全和故障回归

- Depends on: T2 至 T10
- Files: `tests/support.py`、`tests/test_sources.py`、`tests/test_normalize_dedupe.py`、`tests/test_curator.py`、`tests/test_analysis_quality.py`、`tests/test_repository_concurrency.py`、`tests/test_review_export.py`、`tests/test_web_security.py`、`tests/test_scheduler.py`、`tests/test_end_to_end.py`
- Status: Pending

Steps:

1. 补齐跨模块断言，确保每个公开应用接口都有真实调用者，测试不使用生产数据库或真实密钥。
2. 增加完整离线场景：来源成功与部分失败、合并、分析、规则生成、门禁、人工修改、批准、Markdown/HTML 导出。
3. 增加恢复与并发场景：两个调用者同时触发、运行中断后继续、模型失败降级、保存版本冲突、重复批准、无内容与全部来源失败。
4. 增加安全场景：提示词注入、HTML/JavaScript、CSRF、恶意 Host/Origin、探测路径、秘密扫描和错误日志脱敏。
5. 执行测试覆盖率导向的缺口检查，不引入第三方覆盖率工具；用公开行为断言确认每个需求和失败分支都有测试。

Verify:

- 运行 `python -m compileall -q src tests`，期望退出码 0。
- 运行 `python -m unittest discover -s tests -v`，期望全部测试通过、无跳过，且没有访问外部网络。
- 连续运行两次全量测试，期望结果一致且不依赖前一次临时数据库或当前工作目录之外的文件。

### T12. 编写面向评委与运营人员的文档和配置示例

- Depends on: T10、T11
- Files: `README.md`、`.env.example`、`config/daily.json`、`docs/architecture.md`、`docs/operations.md`
- Status: Pending

Steps:

1. README 以问题、方案、为何不用强制 Dify、关键取舍、功能清单、快速启动、固定来源演示、实时运行和人工审核操作为主线。
2. 明确展示工作流总览、四个逻辑 Agent 的职责、规则与模型边界、证据链、质量门禁、版本流程和成本控制，不使用未经实测的性能数字。
3. 文档给出 Windows PowerShell 与 macOS/Linux 等价命令，说明需要安装/不需要安装的内容、输出位置、日志和常用退出码。
4. 运维文档说明新增 RSS/Atom、调整主题、替换兼容模型、环境变量、常驻调度、外部计划任务、备份 SQLite 与常见故障。
5. 确认所有命令、路径、环境变量、配置键和输出文件与实现一致；说明模型缺失时实际发生什么，避免把规则降级说成模型结果。

Verify:

- 从全新临时工作目录按 README 执行固定来源最短流程，期望能够到达待审核任务；仅安装步骤允许引用项目目录。
- 逐项核对运维文档中的命令，期望帮助输出和选项名称一致。
- 搜索文档和示例中的明显未完成标记与真实凭据模式，期望没有残留。

### T13. 运行真实流程、人工审核并生成最终交付演示

- Depends on: T11、T12
- Files: `artifacts/demo/`、`artifacts/live/`
- Status: Pending

Steps:

1. 使用隔离的临时数据库运行 `config/daily.json` 的固定来源流程，保存终端报告、任务页、审核页和批准后的 Markdown/HTML。
2. 使用新的隔离数据库运行实时模式，保存每个启用来源的实际状态、请求时间、采集数量、过滤原因、模式和耗时。对不可用来源保留真实失败，不替换为夹具。
3. 在本地审核页打开真实任务，核对每条来源与证据，至少完成一次实际正文修改、保存新版本、确认门禁、批准和导出；保留审核记录。
4. 若环境中存在受支持模型配置，则记录实际模型名、调用状态与降级情况；否则明确保存“规则降级”证据，不声称调用过模型。
5. 保存桌面和窄屏截图、命令行运行记录、完整 Markdown、自包含 HTML 与最终导出摘要；确保产物不含密钥、数据库或临时环境路径。
6. 依据 `checklist.md` 逐项运行，记录失败、修复后重跑和最终证据位置。未通过的项目不得在交付说明中写为完成。

Verify:

- 演示结果：打开 `artifacts/demo` 的导出 HTML，期望无需网络即可正常阅读，页面和任务明确标注固定来源演示。
- 真实结果：打开 `artifacts/live` 的日报与运行报告，期望每条内容可打开原始来源，失败来源有明确状态，人工批准与导出摘要可对应到同一版本。
- 运行最终全量测试、编译检查和配置校验，期望全部退出码为 0；再确认导入页面没有浏览器控制台错误。

## 5. Full-text extension tasks

### T14. 增加全文配置、依赖与本地文档模型

- Depends on: T13
- Files: `pyproject.toml`、`src/embodied_daily/config.py`、`src/embodied_daily/models.py`、`config/daily.json`、`tests/test_end_to_end.py`
- Status: Completed

Steps:

1. 增加 `FullTextConfig`，校验 HTML/PDF 开关、响应上限、全文最大字符、并发和超时。
2. 定义 `FullTextSection`、`FullTextParagraph`、`FullTextDocument`，保留 HTML/PDF 类型、URL、哈希、抓取时间、解析器版本、页码、章节与问题。
3. 添加 `pypdf>=5,<7` 依赖，HTML 路径仍使用标准库。

Verify:

- `python -m embodied_daily validate --config config/daily.json --json` 成功并显示全文配置。
- 配置边界与非法值测试通过。

### T15. 实现官方 HTML 与 PDF 全文抓取器

- Depends on: T14
- Files: `src/embodied_daily/http.py`、`src/embodied_daily/pipeline/fulltext.py`、`tests/test_fulltext.py`
- Status: Completed

Steps:

1. 用标准库 HTMLParser 解析官方 arXiv HTML，忽略导航、脚本和样式，提取章节、段落、图注与表格文本。
2. HTML 不足时下载官方 PDF，以 `pypdf.PdfReader` 逐页抽取文本，不执行附件、脚本或外链。
3. 按常见论文标题切分章节，保留章标题、段号、起止页；无法识别时保留页级段落。
4. 检测替换字符、乱码和短页，污染页标记不可核验。
5. 测试 HTML 完整、HTML 不完整转 PDF、PDF 正常、乱码页、两路失败和超限。

Verify:

- `python -m unittest discover -s tests -p "test_fulltext.py" -v` 通过。
- 每个 quote 能在对应章节/页码文本中逐字定位。

### T16. 持久化全文与全文证据

- Depends on: T15
- Files: `src/embodied_daily/repository.py`、`src/embodied_daily/models.py`、`tests/test_repository_concurrency.py`
- Status: Completed

Steps:

1. 新增 `fulltext_documents` 表与迁移，保存全文、章节 JSON、页码、响应哈希、解析器版本和状态。
2. 将全文段落写入 evidence 表，HTML 使用章节/段号，PDF 使用页码/段号。
3. 保持全文与证据同一事务，提供 save/load 与重跑复用。

Verify:

- 重开数据库后全文、页码和证据定位保持一致。
- 事务失败不留下半写全文。

### T17. 增加 FULLTEXT 阶段并接入分析器

- Depends on: T15、T16
- Files: `src/embodied_daily/pipeline/runner.py`、`src/embodied_daily/pipeline/analysis.py`、`prompts/analyze_paper.md`、`tests/test_analysis_quality.py`、`tests/test_end_to_end.py`
- Status: Completed

Steps:

1. 在 VERIFY 后、ANALYZE 前为入选深度论文并行抓取 HTML/PDF 全文，阶段检查点支持恢复。
2. 全文可用时，从背景、方法、实验、结果、局限章节生成 Claims，并允许模型只读取抽取后的相关章节。
3. 全文可用时移除“未获取论文全文”通用提示，改为具体字段缺口；只有全文不可用才降级为摘要简讯。
4. 数字、Baseline、数据集和硬件信息绑定本地全文引文并执行逐字核对。

Verify:

- 全文 Claim 的证据 ID 指向 fulltext evidence。
- 删除或篡改全文数字后对应 Claim 被阻断。
- HTML 成功时不再出现“未获取论文全文”。

### T18. 更新日报、审核页与真实全文验收

- Depends on: T17
- Files: `src/embodied_daily/pipeline/compose.py`、`src/embodied_daily/review/server.py`、`src/embodied_daily/templates/review.html.tmpl`、`src/embodied_daily/static/app.css`、`README.md`、`docs/architecture.md`、`docs/operations.md`、`artifacts/live/`
- Status: Completed

Steps:

1. 每条论文显示全文层级：HTML 全文、PDF 全文与页码、仅摘要。
2. 审核页来源区展示章节/页码证据与解析状态，导出物不泄露全文正文。
3. 运行真实 arXiv HTML/PDF 冒烟并生成最终真实日报、审核截图和报告。
4. 更新依赖、token 成本与范围文档。

Verify:

- 浏览器预览和原始证据定位可见。
- 最终实时稿中的深度论文不再重复摘要级缺失提示。
- 全量测试、配置校验和 wheel 构建通过。
