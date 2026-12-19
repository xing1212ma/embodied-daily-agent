# 具身智能日报｜2026年12月19日

**关注方向：** 视觉—语言—动作模型、世界模型与仿真、机器人基础模型、人形机器人、灵巧手与触觉、机器人操作与系统、评测基准与数据集、开源生态、产业动态

**数据范围：** 最近 72 小时  
**信息来源：** arXiv、GitHub VLA、GitHub Robotics、NVIDIA Robotics 官方博客  
**本期内容：** 3篇前沿论文、2个开源项目

**运行模式：** 实时来源 ｜ **内容生成：** 模型增强中文稿 + 证据校验（5 条）

> 来源状态：本期启用来源均已完成采集。

---

## 一、今日重点速览

今日内容主要围绕以下问题：

- **跨本体与灵巧操作：** 如何让操作代理适应不同机械臂与灵巧手，并复用可迁移的技能？ 相关材料：[新研究：视觉—语言—动作模型（VLA）、少样本学习、长时程任务](http://arxiv.org/abs/2612.29351v1) [S:item-5f295b32b2ff7a]。
- **世界模型与复杂操作：** 如何把物体动力学和可微分世界模型用于复杂物体的操作学习？ 相关材料：[SwiftWAM：面向视觉语言操作的结构化记忆方法](http://arxiv.org/abs/2612.29342v1) [S:item-3353336e9e01f2]；[新研究：机器人操作、世界模型](http://arxiv.org/abs/2612.29441v1) [S:item-d95d32d4e1abb4]。
- **机器人策略与可靠执行：** 如何提升 VLA 策略在异常输入、三维空间和长时程任务中的可靠性？ 相关材料：[新研究：视觉—语言—动作模型（VLA）、少样本学习、长时程任务](http://arxiv.org/abs/2612.29351v1) [S:item-5f295b32b2ff7a]；[SwiftWAM：面向视觉语言操作的结构化记忆方法](http://arxiv.org/abs/2612.29342v1) [S:item-3353336e9e01f2]；[Awesome-World-Action-Model：机器人相关资料汇总](https://github.com/HyperbolicCurve/Awesome-World-Action-Model) [S:item-8494c092cbb88f]。

## 二、论文前沿

### [EgoCraft: A Recipe for Turning Human Experience into Robot Skills](http://arxiv.org/abs/2612.29351v1)

**优先级：** S 级（本期重点）

**主分类：** 机器人操作 / 灵巧手 / VLA

**论文来源：** [EgoCraft: A Recipe for Turning Human Experience into Robot Skills, arXiv:2612.29351v1](http://arxiv.org/abs/2612.29351v1)

*原文发布时间：2026-12-18 02:38（北京时间）*

**一、研究背景与研究现状**

第一人称人类视频能够大规模记录日常操作，为机器人策略学习提供多样的交互与环境上下文。 [S:item-5f295b32b2ff7a]

与机器人遥操作数据不同，第一人称人类视频缺乏可靠的动作标签，并且在视觉视角和末端执行器运动学上存在差异。 [S:item-5f295b32b2ff7a]

本文研究如何全面利用第一人称数据，将人类经验有效迁移为机器人技能。 [S:item-5f295b32b2ff7a]

**二、方法思路**

作者设计自动化数据处理流水线，将原始记录转换为涵盖视觉序列、视觉问答对和动作轨迹的多维监督训练语料。 [S:item-5f295b32b2ff7a]

EgoCraft 采用统一架构，在异构数据源上联合优化动作预测、未来视觉预测和具身视觉问答目标。 [S:item-5f295b32b2ff7a]

**三、实验结论**

真实世界评估在一台 AgiBot G02 人形平台上进行，覆盖三种末端执行器配置和 14 项真实世界任务。 [S:item-5f295b32b2ff7a]

EgoCraft 中来自第一人称数据的动作监督仅使用双手腕部位姿，而许多灵巧技能需要手腕与手指的协调运动。 [S:item-5f295b32b2ff7a]
### [SwiftWAM: Rolling Multi-Horizon Latent World-Action Models from Scratch for Real-Time Manipulation](http://arxiv.org/abs/2612.29342v1)

**优先级：** S 级（本期重点）

**主分类：** 世界模型 / VLA / 机器人操作

**论文来源：** [SwiftWAM: Rolling Multi-Horizon Latent World-Action Models from Scratch for Real-Time Manipulation, arXiv:2612.29342v1](http://arxiv.org/abs/2612.29342v1)

*原文发布时间：2026-12-18 02:34（北京时间）*

**一、研究背景与研究现状**

机器人使用智能体（RUA）跨任务泛化广但运行慢，而世界-动作模型（WAM）更适合快速、领域特定的执行。 [S:item-3353336e9e01f2]

近期WAM依赖数十亿参数的预训练视频或视觉-语言骨干，带来沉重推理延迟，阻碍消费级GPU上的高频闭环控制。 [S:item-3353336e9e01f2]

**二、方法思路**

SwiftWAM及其低延迟异步变体SwiftWAM-Async是在冻结的紧凑视觉特征上从零训练的最小潜在流匹配WAM。 [S:item-3353336e9e01f2]

每一步SwiftWAM用单次滚动去噪步骤推进稠密近期槽位和稀疏远期槽位，仅将近期计划传给语言盲逆动力学模型（IDM），并原生支持特征规范化与全回合记忆。 [S:item-3353336e9e01f2]

**三、实验结论**

在RoboTwin 2.0 C2R上，SwiftWAM在干净、2D增强和同轨迹3D重渲染协议下均优于匹配的从零训练基线，平均达到78.7%，并超过若干数十亿参数预训练模型（包括在同一3D重渲染数据上微调的π0.5）。 [S:item-3353336e9e01f2]

在仅使用头部单IDM的编码器替换对照中，切换到DINOv2-S使14任务平均从43.4%降至19.1%，而将同一DINOv2-S世界模型与完整腕部IDM集成配对后性能恢复至44.0%，表明瓶颈在于头部单IDM下的动作解码。 [S:item-3353336e9e01f2]
### [MEO-WM: Multi-view Efficiency-Oriented World Model for Better Zero-Shot Robotic Planning](http://arxiv.org/abs/2612.29441v1)

**优先级：** A 级（值得关注）

**主分类：** 世界模型 / 机器人操作

**论文来源：** [MEO-WM: Multi-view Efficiency-Oriented World Model for Better Zero-Shot Robotic Planning, arXiv:2612.29441v1](http://arxiv.org/abs/2612.29441v1)

*原文发布时间：2026-12-18 02:59（北京时间）*

**一、研究背景与研究现状**

基于潜在世界模型的零样本机器人规划有望在无需任务特定训练的情况下实现操作。 [S:item-d95d32d4e1abb4]

现有方法通常依赖单一相机视角，限制了三维感知精度和对遮挡的鲁棒性。 [S:item-d95d32d4e1abb4]

将模型扩展到多视角可提升规划精度，但会显著增加计算成本，使重复的世界模型推理代价过高。 [S:item-d95d32d4e1abb4]

**二、方法思路**

MEO-WM 是一种高效的动作条件 V-JEPA 世界模型，使用计算高效的预测器架构联合预测多个相机视角的未来表示。 [S:item-d95d32d4e1abb4]

MEO-WM 的预测器 FLOPs 约为朴素三视角扩展 V-JEPA-AC 基线的 6 倍更低，同时预测器计算量比原始单视角 V-JEPA-AC 少 2 倍。 [S:item-d95d32d4e1abb4]

动态视角加权（DVW）自适应调整各视角对规划目标的相对贡献，以支持非贪心的 U 形操作轨迹，而无需显式指定中间子目标或分层规划。 [S:item-d95d32d4e1abb4]

用于训练分类器的数据集由 DROID 训练集中的轨迹片段构成，包含 U 形片段和随机采样片段，并聚焦于物体操作类别中的成功轨迹。 [S:item-d95d32d4e1abb4]

**三、实验结论**

在仿真和真实机器人环境中的实验表明，MEO-WM 在降低推理延迟的同时保持了较强的规划精度和任务成功率。 [S:item-d95d32d4e1abb4]

在真实机器人抓取并移动玩具菠萝的实验中，单视角 V-JEPA-AC 选择直接朝向方块的贪心路径而不抓取玩具菠萝；无 DVW 的 MEO-WM 在不同视角的相反信号间困惑并来回移动，随后锁定方块；使用 DVW 的 MEO-WM 以显著更高的成功率完成任务。 [S:item-d95d32d4e1abb4]

真实机器人实验要求机械臂先将夹爪移动到玩具菠萝处抓取，再将其移向蓝色方块；不提供中间子目标，模型仅依据最终目标视角零样本完成任务，每个模型测试 10 次。 [S:item-d95d32d4e1abb4]

## 三、开源项目

### [HyperbolicCurve/Awesome-World-Action-Model](https://github.com/HyperbolicCurve/Awesome-World-Action-Model)

**优先级：** A 级（值得关注） ｜ **主分类：** 开源生态

*最近代码推送：2026-12-19 12:14（北京时间）*

**一、项目定位与解决的问题**

A curated list of academic papers and resources on Vision-Language-Action (VLA) and World Action Models (WAM) [S:item-8494c092cbb88f]
这是一个面向机器人基础模型研究者的论文与资源清单，按视觉-语言-动作（VLA）和世界动作模型（WAM）两类整理学术论文，帮助读者快速定位相关研究。
采集时该仓库有 38 个 Star 和 4 个 Fork；Star 数仅反映当时的关注度。

**二、核心功能与技术设计**

- 清单用分类体系组织内容，区分以视觉-语言先验起步的 VLA 和以视频/动力学先验起步的 WAM，并指出两者存在交叉：基于预训练 VLM 构建的 WAM 同时属于两类。 [S:item-8494c092cbb88f]
- 条目使用统一图例标注资源类型：arXiv 论文、项目主页、代码和数据集/基准，便于按资源形态筛选。 [S:item-8494c092cbb88f]
- “最新论文”板块由 GitHub Action 每天从 arXiv 自动抓取更新，其余内容为人工维护。 [S:item-8494c092cbb88f]

**三、工程价值与使用注意**

- 该项目可作为相关方向的工程实现参考。
- 许可证：MIT。
- 主要语言：Python。
- 具体安装、运行与硬件兼容性请以仓库最新文档为准。

### [ttylerzh/robotics_paper_daily](https://github.com/ttylerzh/robotics_paper_daily)

**优先级：** B 级（简讯收录） ｜ **主分类：** 开源生态

*最近代码推送：2026-12-19 12:02（北京时间）*

**一、项目定位与解决的问题**

Customized version of "cold-young/robotics_paper_daily" [S:item-bf69da671a639c]
这是一个机器人论文日报项目，是 cold-young/robotics_paper_daily 的定制版本，通过 README 中的目录和条目汇总机器人相关论文，帮助关注机器人研究的工程师按主题浏览近期论文。
README 的目录按主题组织论文条目，可见的主题包括 VLA、World Model、RL、EGO Policy、Dexterous 和 Manipulation，另有 HuggingFace Hot Papers 栏目。
论文条目以表格形式列出团队、ArXiv 链接和热度标记，例如可见 Natasha Jaques Team 的条目及 🔥2 标记。
README 顶部标注更新日期为 2026.12.19，说明该日报内容在该日期有更新记录。

**二、核心功能与技术设计**

- 仓库元数据标注主要语言为 Python，许可证为 Apache-2.0。 [S:item-bf69da671a639c]

**三、工程价值与使用注意**

- 该项目可作为相关方向的工程实现参考。
- 许可证：Apache-2.0。
- 主要语言：Python。
- 具体安装、运行与硬件兼容性请以仓库最新文档为准。

## 四、今日技术观察

本期内容显示，VLA 与预测性表示、世界动作模型等方向正在结合，关注点从直接生成动作扩展到几何约束、记忆、动作抽象和部署适配。 灵巧操作方向涵盖跨本体执行、第一人称示范数据等线索，后续可重点核对数据集、基线和样本效率。 长时程任务相关材料关注短动作片段如何衔接成完整过程，以及规划模型与高低频控制器的分工。 开源项目提供了可参考的工程实现线索，模型权重、硬件兼容性和真实演示仍需结合实际项目验证。

## 五、来源与说明

- [EgoCraft: A Recipe for Turning Human Experience into Robot Skills](http://arxiv.org/abs/2612.29351v1) ｜ arXiv ｜ 官方来源响应已绑定；证据逐字存在；原始链接已打开且标题匹配。
- [SwiftWAM: Rolling Multi-Horizon Latent World-Action Models from Scratch for Real-Time Manipulation](http://arxiv.org/abs/2612.29342v1) ｜ arXiv ｜ 官方来源响应已绑定；证据逐字存在；原始链接已打开且标题匹配。
- [MEO-WM: Multi-view Efficiency-Oriented World Model for Better Zero-Shot Robotic Planning](http://arxiv.org/abs/2612.29441v1) ｜ arXiv ｜ 官方来源响应已绑定；证据逐字存在；原始链接已打开且标题匹配。
- [HyperbolicCurve/Awesome-World-Action-Model](https://github.com/HyperbolicCurve/Awesome-World-Action-Model) ｜ GitHub VLA ｜ 官方来源响应已绑定；证据逐字存在；原始链接已打开且标题匹配。
- [ttylerzh/robotics_paper_daily](https://github.com/ttylerzh/robotics_paper_daily) ｜ GitHub VLA ｜ 官方来源响应已绑定；证据逐字存在；原始链接已打开且标题匹配。

- 本稿只使用本期成功采集并通过逐字证据、URL 与标题核验的来源；未取得的实验结果、依赖或第三方验证会明确标为“当前材料未提供”。
- 规则导读不会补写来源中不存在的指标；正式发布前必须由审核人核对原文并明确批准。
- 模板版本：v1。
