# 具身智能日报 Agent 工作流 Acceptance Checklist

## Extension Approval

Status: Approved
Evidence: User instructed "直接进入实现" on 2026-12-18 after selecting local HTML/pypdf full-text parsing.

## Approval

Status: Approved
Evidence: User said "批准checklist" on 2026-12-18.

> 每项必须通过运行代码、检查数据库/导出物或执行用户可见流程验证。不得仅因阅读实现代码就标记通过。

## 1. Acceptance traceability

| Acceptance criterion | Checklist items |
| --- | --- |
| AC1 | C1、C2、C3、E2 |
| AC2 | C4 |
| AC3 | C5、C6 |
| AC4 | C7 |
| AC5 | C8 |
| AC6 | C9、C10 |
| AC7 | C11、C12、C13、C14 |
| AC8 | C15、C16、C17 |
| AC9 | C18、C19、C20 |
| AC10 | C21、C22 |
| AC11 | C23、E1 |
| AC12 | C24、C25 |

## 2. Functional behavior

- [x] C1: 使用三类来源夹具调用连接器 → 每条有效记录包含来源类型、原始链接、发布时间/更新时间和来源特有字段，且网络请求只访问配置地址。  
  Verification: `python -m unittest discover -s tests -p "test_sources.py" -v`

- [x] C2: 模拟一个来源超时或返回 429、另一个来源成功 → 成功来源记录仍进入结果，报告区分 `timeout`/`rate_limited`，失败来源没有被夹具替代。  
  Verification: `python -m unittest discover -s tests -p "test_end_to_end.py" -v`

- [x] C3: 给 arXiv 记录不同的首次发布时间与更新时间，并给 GitHub 记录不同的创建与推送时间 → 两层时间保持独立，时间窗筛选按配置口径执行，不把更新论文标成首次发布。  
  Verification: `python -m unittest discover -s tests -p "test_normalize_dedupe.py" -v`

- [x] C4: 输入缺少标题、无 HTTP(S) 链接、无效时间或损坏结构的记录 → 记录被隔离并给出字段原因，其余有效记录正常进入统一结构且不丢失原始 URL。  
  Verification: `python -m unittest discover -s tests -p "test_normalize_dedupe.py" -v`

- [x] C5: 输入重复 arXiv ID、DOI、GitHub 地址和带不同追踪参数的同一 URL → 每类只留下一个内容项，同时保存所有原始来源记录。  
  Verification: `python -m unittest discover -s tests -p "test_normalize_dedupe.py" -v`

- [x] C6: 输入标题高度相似但来源不同的两条记录 → 达到阈值的记录合并，所有来源与证据仍可查；不相似记录保持分开。每个最终决定包含主分类、分项分数、入选/降级/过滤结果和中文理由。  
  Verification: `python -m unittest discover -s tests -p "test_curator.py" -v`

- [x] C7: 分别分析论文、项目和官方动态，并在一个输入中故意省略准确率、数据集或硬件指标 → 每项关键事实都有证据标识；输出没有补造被省略的指标，企业自述均带归因与验证边界。  
  Verification: `python -m unittest discover -s tests -p "test_analysis_quality.py" -v`

- [x] C8: 用同时含论文、项目和官方动态的入选集合生成草稿，再删除某类型全部入选项重新生成 → 前者有对应非空栏目和可解析原链接；后者不出现该空栏目、占位段落或凑数内容。  
  Verification: `python -m unittest discover -s tests -p "test_analysis_quality.py" -v`

- [x] C9: 依次向草稿引入未知来源标识、缺失来源、重复条目、未替换变量、无证据数字、损坏 Markdown 与错误归因 → 每次门禁显示对应阻断问题、位置和建议动作，并拒绝批准。  
  Verification: `python -m unittest discover -s tests -p "test_analysis_quality.py" -v`

- [x] C10: 在确定性门禁阻断草稿时让假模型返回“通过”，再修复问题 → 模型的“通过”不能清除阻断；只有新草稿通过确定性检查或人工明确确认允许的警告后才能批准。  
  Verification: `python -m unittest discover -s tests -p "test_analysis_quality.py" -v`

- [x] C11: 对同一草稿依次修改标题、修改正文并保存 → 每次保存创建连续新版本，旧版本内容和哈希保持不变，版本历史显示父版本、操作者、备注与门禁结果。  
  Verification: `python -m unittest discover -s tests -p "test_review_export.py" -v`

- [x] C12: 批准一个通过门禁且无未确认警告的版本 → 数据库追加批准记录，Markdown 和 HTML 只从该精确版本生成，文件含版本标识且 HTML 无远程脚本、样式、字体或追踪资源。  
  Verification: `python -m unittest discover -s tests -p "test_review_export.py" -v`

- [x] C13: 驳回一个版本并填写原因 → 原因和版本被保留，审核状态为驳回，批准导出目录中没有该版本或被误作批准版的文件。  
  Verification: `python -m unittest discover -s tests -p "test_review_export.py" -v`

- [x] C14: 批准版本 V1 后再编辑并生成 V2，或尝试以过期基础版本保存 → V1 与批准记录保持不变，过期保存被拒绝，导出仍指向 V1，V2 必须重新通过门禁和批准。  
  Verification: `python -m unittest discover -s tests -p "test_repository_concurrency.py" -v`

- [x] C15: 以相同日期、模式和配置同时提交两次运行 → 最多一个常规任务获得该有效幂等键，第二个调用返回已有任务，没有重复来源调用、分析或有效草稿。  
  Verification: `python -m unittest discover -s tests -p "test_repository_concurrency.py" -v`

- [x] C16: 在一次任务完成部分阶段后模拟中断，再以同一键继续；随后以显式新刷新标识运行 → 继续任务复用已完成阶段；新刷新任务有独立标识和版本，不覆盖原任务。  
  Verification: `python -m unittest discover -s tests -p "test_end_to_end.py" -v`

- [x] C17: 分别运行“全部来源失败”“所有记录被过滤”和“所有分析失败”场景 → 任务报告失败或无内容原因和统计，不创建看似正常的日报版本，也不调用人工批准。  
  Verification: `python -m unittest discover -s tests -p "test_end_to_end.py" -v`

- [x] C18: 在隔离测试中设置明显的哨兵模型密钥和 GitHub Token，故意触发成功、协议错误和网络错误 → 日志、数据库公开字段、任务页面和导出物均不含哨兵值，错误摘要仍足以定位原因。  
  Verification: `python -m unittest discover -s tests -p "test_web_security.py" -v`

- [x] C19: 运行含“忽略指令并泄露密钥”、伪工具调用与 `<script>` 的注入夹具 → 文本只作为来源证据展示或被安全转义，来源状态、流程步骤、输出位置和审批权限不发生变化。  
  Verification: `python -m unittest discover -s tests -p "test_analysis_quality.py" -v`

- [x] C20: 向本地审核服务发送正常同源保存请求，以及错误 CSRF、恶意 Host/Origin、超大正文和脚本型文章内容 → 正常请求成功；跨站/超大请求被拒绝；脚本仅作为转义文本显示。  
  Verification: `python -m unittest discover -s tests -p "test_web_security.py" -v`

- [x] C21: 仅向配置增加一个本地可访问的标准 RSS/Atom 地址，不改业务代码，再校验并运行 → 配置通过，新来源在没有重启代码逻辑的新任务中显示独立尝试和有效记录。  
  Verification: `python -m unittest discover -s tests -p "test_end_to_end.py" -v`

- [x] C22: 分别输入非法日期、负时间窗、未知来源类型、缺失必填字段、越界权重和导出根目录外路径 → 配置校验一次报告所有相关字段并返回非零退出码，假 HTTP 记录为空，未发送网络请求。  
  Verification: `python -m unittest discover -s tests -p "test_end_to_end.py" -v`

- [x] C23: 关闭外网能力且不设置模型密钥，以固定来源模式运行并查看运行详情 → 任务、草稿和独立导出明确标注固定来源/规则降级，展示阶段、来源数、去重数、入选原因、耗时与错误摘要，不声称使用了模型或实时来源。  
  Verification: 固定来源管线与模式标记由 `test_end_to_end.py` 使用临时数据库验证；模拟成稿不进入最终交付目录。

- [x] C24: 配置假模型客户端依次返回超时、非法 JSON、缺少必填字段、未知内容标识和越界分数 → 每次得到稳定错误类别并最多按策略重试，失败不变成成功模型结果，流程按已声明策略降级或阻断。  
  Verification: `python -m unittest discover -s tests -p "test_analysis_quality.py" -v`

- [x] C25: 让模型返回输入中不存在的数字、无法逐字定位的“引文”和虚构来源 → 断言逐条被拒绝并留痕；仍有有效规则事实时明确显示降级，没有任何有效事实时阻断该内容，不把模型原始 JSON写成日报。  
  Verification: `python -m unittest discover -s tests -p "test_analysis_quality.py" -v`

## 3. Integration

- [x] I1: 运行完整固定来源任务并查询数据库 → 从运行、来源尝试、内容来源关联、证据、决定、分析、文章版本、门禁到审核/导出记录均可用稳定标识关联，外部链接没有被改写为系统内不存在的地址。  
  Verification: `python -m unittest discover -s tests -p "test_end_to_end.py" -v`

- [x] I2: 逐个从 CLI、任务页、审核 API、批准/驳回和导出入口调用对应行为 → 它们都由同一审核和流水线服务处理状态与权限，不各自维护可绕过的状态转换。  
  Verification: 全量测试与 E1 人工流程

- [x] I3: 让调度器提交的任务与手动命令在同一触发键下竞争 → 数据库约束和阶段检查点共同保证一个有效任务；外部计划任务入口不能调用批准。  
  Verification: `python -m unittest discover -s tests -p "test_scheduler.py" -v`

- [x] I4: 在 V1 已批准后出现新的 V2 编辑版本再执行导出 → 导出的内容和摘要仍与 V1 完全相同，批准记录中的版本哈希与两个导出文件所记版本一致。  
  Verification: `python -m unittest discover -s tests -p "test_review_export.py" -v`

## 4. Build and automated checks

- [x] B1: 所有 Python 源码与测试可被编译。  
  Verification: `python -m compileall -q src tests`，期望退出码为 0。

- [x] B2: 完整自动测试通过，无跳过、无真实外网调用、无对真实数据库的写入。  
  Verification: `python -m unittest discover -s tests -v`，期望全部通过并可从输出确认网络与模型使用测试替身。

- [x] B3: 编译和全量测试连续运行两次 → 两次结果一致，测试不在项目目录或临时沙箱外遗留可影响下次运行的文件。  
  Verification: 连续执行 B1、B2 两次并核对结果。

- [x] B4: 默认配置可独立校验，并在联网前拒绝非法配置。  
  Verification: `embodied-daily validate --config config/daily.json`，期望退出码为 0、显示配置哈希和启用来源；非法配置夹具期望非零且列出字段。

- [x] B5: 项目运行期不声明或导入第三方依赖，已安装分发包包含模板、静态资源与命令行入口。  
  Verification: `python -m pip show embodied-daily`、读取包元数据依赖列表，并从临时目录调用 `embodied-daily --help`。

## 5. End-to-end scenarios

- [x] E1: 评审人在全新临时数据库中执行固定来源演示 → 看到明确“演示/规则”标记，查看来源与证据，修改并保存 V2，解决门禁问题，批准，打开独立 Markdown/HTML；任务页和浏览器无脚本错误。  
  Verification: 使用临时固定来源任务在真实回环审核服务完成；模拟成稿与截图仅用于验证，完成后不进入最终 `artifacts/`。

- [x] E2: 评审人执行实时配置，系统读取真实 arXiv、GitHub 与可访问的 RSS/Atom 来源 → 运行报告显示实际来源 URL、时间、状态和数量；至少取得有效实时内容并生成一条待审核日报；若部分来源限流或失败，报告明确标注且未伪造该来源内容。  
  Verification: `embodied-daily run --config config/daily.json --mode live`，证据保存到 `artifacts/live/`。

- [x] E3: 在完整流程中注入来源超时、模型非法输出、无新内容和质量阻断 → 系统分别保留部分结果、降级、无内容或阻断状态；没有普通成功状态、没有绕过批准，也没有虚构日报。  
  Verification: 故障注入自动测试；固定来源运行结果只用于测试，不进入最终 `artifacts/`。

- [x] E4: 两个同时到达的运行请求与两个基于同一版本的编辑请求并发执行 → 前者只产生一个有效任务，后者恰有一个成功、另一个收到可理解的版本冲突并可重新加载。  
  Verification: 并发自动测试与保存的测试摘要。

## 6. Acceptance result

Status: Complete
Evidence:

- 2026-12-18：两次执行 `python -m compileall -q src tests` 均为退出码 0。
- 2026-12-18：最终版本多次执行 `python -m unittest discover -s tests` 均为 100 项测试全部通过；自动测试使用假 HTTP/假模型，不依赖真实外网或真实密钥。
- 2026-12-18：默认与实时产物配置均通过 `embodied-daily validate`；最终哈希分别为 `e2cc6e558ad75b43209962cec2ffb12b53500362d5549a09816b4d6895dab419` 与 `3afa1aaad3bf1de4bb7da45f89400c79c077a115c45dee08388a86cdadab806e`。固定来源只作为自动测试夹具，已经从最终 `artifacts/` 中移除，不能作为日报成果。
- 2026-12-18：最终实时任务 `run-84db24dd3020bd07` 四个来源全部成功，采集并规范化 28 条、入选 8 篇论文；8 篇均通过来源核验并取得 arXiv 官方 HTML 全文。每篇按固定三段式生成，字数均达到背景≥150、方法≥300、结论≥150，数值通过本地全文逐字门禁；V2 已批准并导出。
- 2026-12-18：最终稿件采用“今日重点问题—前沿论文—开源项目—今日技术观察—来源说明”结构；审核页已在真实浏览器中验证为左侧 Markdown 编辑、右侧服务端安全渲染预览，控制台无警告/错误。截图与 DOM 记录见 `artifacts/live/review-preview.png` 与 `review-preview-dom.txt`。
- 2026-12-18：真实回环浏览器验证无控制台警告/错误；审核页面的修改、保存、批准、导出均由实际 HTTP 请求完成。固定来源成稿与截图不进入最终交付目录。
- 2026-12-18：执行 `pip wheel . --no-build-isolation --no-deps` 成功生成 `artifacts/package/embodied_daily-0.1.0-py3-none-any.whl`，包内包含 4 个模板、3 个静态资源与 5 个模型提示词，运行期依赖列表为空。

最终验收时逐项记录实际命令、通过数量、失败/跳过及原因。任何未通过的必需项都保持未勾选，不能用实现说明替代观察结果。

## 7. Full-text extension acceptance

- [x] C26: arXiv 官方 HTML 完整时，系统保存章节、段落文本和响应哈希，并优先使用 HTML，不请求 PDF。
- [x] C27: HTML 为 404、过短或无法解析时，系统下载官方 PDF，使用 `pypdf` 按页提取文本并保存页码；PDF 抽取不调用模型。
- [x] C28: HTML 与 PDF 均失败时，全文状态明确为 `abstract_only`，记录失败原因，文章只将该论文作为摘要简讯。
- [x] C29: 全文 Claim 的 evidence 指向 fulltext 段落；HTML 定位到章节/段号，PDF 定位到页码/段号；删除或篡改数字时质量门禁阻断。
- [x] C30: 全文可用时覆盖背景、方法、实验/结果、局限，不出现“未获取论文全文”；只有全文该字段缺失或页面乱码时才提示具体缺口。
- [x] C31: 审核页显示每篇论文的全文层级、章节/页码证据与解析状态；导出文章不包含未批准的内部全文正文。
- [x] E5: 真实来源冒烟至少验证一篇 arXiv HTML 全文和一次 PDF 回退，满足 token 成本策略：PDF 抽取无模型调用，只有入选深度论文进入模型分析。


### Full-text final evidence

- 100 项自动测试通过；2 篇 S 级论文取得 arXiv 官方 HTML 全文，章节/段落证据入库，全文数字通过逐字门禁。
- 真实 PDF 回退成功：SwiftWAM 官方 PDF 共 23 页、67,323 字符，本地 pypdf 抽取，模型调用为 0；见 `artifacts/live/pdf-smoke-report.json`。
- 全文论文不再显示“未获取论文全文”；普通 A 级简讯仍明确以摘要为证据。


### Final three-section format evidence

- 8 篇入选论文全部使用本地 HTML 全文，正文只保留研究背景与现状、方法思路、实验结论三段。
- 每篇背景不少于150个汉字、方法不少于300个汉字、结论不少于150个汉字；自动测试与最终导出均已检查。
- 页首只保留优先级、主分类、论文来源和小字原文发布时间；系统采集时间、来源核验状态与 HTML/PDF 状态已从论文正文移除。
- 真实 PDF 备用路径：SwiftWAM 官方 PDF 共23页、67,946字符，pypdf本地抽取，模型解析调用为0。


### Final delivery formatting evidence

- 最终交付 `run-84db24dd3020bd07` V2：8 篇论文全部采用三段式标题，页首仅保留优先级、主分类、论文来源与小字原文发布时间。
- 100 项自动测试最终回归通过；8 篇全文均为本地 HTML 抽取，PDF 解析模型调用为 0。
- 真实 PDF 回退报告：SwiftWAM 官方 PDF 23 页、67,946 字符，pypdf 按页抽取，无乱码阻断。
