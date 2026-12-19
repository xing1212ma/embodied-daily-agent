# 交付演示证据

本目录只保存真实来源的最终运行与人工审核结果。`example.com`、`demo-lab` 等固定夹具仅用于自动测试，不出现在任何交付日报中。

## 最终实时日报

- 运行日期：2026-12-18
- 任务：`run-84db24dd3020bd07`
- 来源：arXiv、GitHub VLA、GitHub Robotics、NVIDIA Robotics RSS，共 4 个来源，全部成功
- 采集与筛选：28 条原始记录，全部形成有效规范化记录，最终入选 8 条
- 来源核验：8 条全部通过逐字证据、官方响应摘要、原始 URL 访问与页面标题匹配
- 优先级：2 条 S 级本期重点，6 条 A 级值得关注
- 全文层级：8 篇论文全部取得 arXiv 官方 HTML 全文并本地解析，按 150/300/150 字三段式生成
- PDF 回退冒烟：强制跳过 HTML 后成功抽取 arXiv 官方 PDF 23 页、67,946 字符，模型调用为 0
- 自动门禁：0 个阻断，0 个警告
- 生成方式：中文规则导读（未调用模型）
- 批准记录：`工作流验收审核人`，用于工作流验收演示

文件：

- [实时 Markdown 成稿](live/exports/2026-12-18/run-84db24dd3020bd07-v2.md)
- [实时自包含 HTML 成稿](live/exports/2026-12-18/run-84db24dd3020bd07-v2.html)
- [实时运行报告](live/run-report.json)
- [实时任务、来源、证据、门禁和版本详情](live/task-detail.json)
- [实时批准报告](live/approval-report.txt)
- [实时导出报告](live/export-report.json)
- [真实 PDF 回退按页抽取报告](live/pdf-smoke-report.json)
- [审核页 Markdown 渲染预览截图](live/review-preview.png)

## 可安装构建

`package/embodied_daily-0.1.0-py3-none-any.whl` 的 HTML 与固定来源路径只使用标准库，PDF 备用路径声明唯一运行期依赖 `pypdf>=5,<7`。构建包含 CLI、4 个模板、3 个静态审核资源与 5 个模型提示词。
