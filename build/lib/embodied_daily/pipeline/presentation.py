from __future__ import annotations

import re

from ..models import ContentItem


def _text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


_CONCEPT_RULES: tuple[tuple[str, str], ...] = (
    (r"vision[- ]language[- ]action|\bvlas?\b", "视觉—语言—动作模型（VLA）"),
    (r"cross[- ]embodiment", "跨本体迁移"),
    (r"real2sim2real|real-to-sim-to-real", "真实—仿真—真实迁移"),
    (r"deformable", "可变形物体"),
    (r"differentiable world models?", "可微分世界模型"),
    (r"piano|musical instrument", "灵巧器乐操作"),
    (r"adversarial inputs?|adversarial attacks?", "对抗输入防御"),
    (r"few[- ]shot", "少样本学习"),
    (r"geometry[- ]aligned", "几何对齐特征"),
    (r"world action models?|\bwams?\b", "世界动作模型"),
    (r"kinematics[- ]regularized", "运动学约束"),
    (r"action abstractions?", "动作抽象"),
    (r"system 0", "精密控制器 System 0"),
    (r"system 2", "规划模型 System 2"),
    (r"egocentric videos?", "第一人称视频"),
    (r"hand motion reconstruction", "手部运动重建"),
    (r"latent future prediction|future prediction", "潜在未来预测"),
    (r"world action models?|\bwams?\b", "世界动作模型"),
    (r"π0\.5|pi0\.5", "π0.5 基础策略"),
    (r"generalist polic(?:y|ies)", "通用机器人策略"),
    (r"contrastive flow|contrastflow", "对比流方法"),
    (r"test[- ]time", "测试阶段方法"),
    (r"additional training|without retraining|no retraining", "无需重新训练"),
    (r"auxiliary models?", "不依赖辅助模型"),
    (r"human[- ]robot collaboration|\bhrc\b", "人机协作"),
    (r"long[- ]horizon", "长时程任务"),
    (r"kitchen", "厨房场景"),
    (r"benchmark", "评测基准"),
    (r"simulation framework|simulation toolkit", "仿真与可重复实验"),
    (r"contact[- ]rich", "富接触操作"),
    (r"non[- ]prehensile", "非夹持式操作"),
    (r"robot manipulation|robotic manipulation|manipulation", "机器人操作"),
    (r"object navigation|navigation", "目标导航"),
    (r"unseen environment", "未见环境"),
    (r"continual learning|sequential", "持续学习与连续任务"),
    (r"structured memory|memory", "结构化记忆"),
    (r"force.?torque|force sensorless|without force", "无需力或力矩传感器"),
    (r"admittance control", "自适应导纳控制"),
    (r"dual[- ]arm", "双臂协作"),
    (r"single[- ]arm", "单臂机器人"),
    (r"robot[- ]use agents?|\bruas?\b", "机器人操作代理"),
    (r"programmatic tools?", "程序化工具"),
    (r"late[- ]bound", "先积累经验、后接收任务指令"),
    (r"world model", "世界模型"),
    (r"humanoid", "人形机器人"),
    (r"policy|policies", "机器人策略"),
    (r"sim[- ]to[- ]real", "仿真到现实"),
    (r"real world", "真实世界环境"),
    (r"continual self[- ]improvement", "持续自我改进"),
    (r"vision[- ]language[- ](?:model|manipulation)", "视觉语言理解与操作"),
)

_FACT_RULES: tuple[tuple[str, str], ...] = (
    (
        r"no additional training.{0,40}no auxiliary models?",
        "这是一种测试阶段方法，不需要额外训练，也不依赖辅助模型",
    ),
    (
        r"joint evaluation of robot manipulation, planning, communication, and latency",
        "可靠的人机协作需要同时考察机器人操作、任务规划、沟通与响应延迟",
    ),
    (
        r"human[- ]free environments.{0,80}neglect inference latency",
        "现有评测多在无真人参与或预设脚本伙伴的简化环境中进行，容易忽略推理延迟",
    ),
    (
        r"contact[- ]rich and non[- ]prehensile manipulation",
        "研究富接触、非夹持式的物体操作",
    ),
    (
        r"symbolic task specification drives data generation, policy training, and evaluation",
        "用同一份任务描述串联数据生成、策略训练和评测",
    ),
    (
        r"robot operates in a single unseen environment",
        "机器人在部署时首次面对一个未知环境",
    ),
    (
        r"receives tasks sequentially in an online stream",
        "机器人要按顺序持续接收新任务，而不是一次设定好全部任务",
    ),
    (
        r"without force/torque measurements",
        "方法不依赖力或力矩传感器测量",
    ),
    (
        r"cooperative manipulation tasks?",
        "面向双臂协作操作任务",
    ),
    (
        r"robot collects experience before receiving its task instruction",
        "机器人先积累操作经验，再接收具体任务指令",
    ),
    (
        r"building and refining programmatic tools",
        "智能体通过编写和改进程序化工具来控制机器人",
    ),
    (
        r"distilling skills from experience",
        "从已有经验中提炼可复用技能",
    ),
    (
        r"continual self[- ]improvement without retraining",
        "目标是在不重新训练模型的情况下持续改进",
    ),
    (
        r"vision[- ]language[- ]model[- ]guided framework",
        "使用视觉语言模型引导机器人理解场景和任务",
    ),
    (
        r"structured memory for a single[- ]arm robot",
        "把需要长期保留的信息整理成结构化记忆，供单臂机器人后续调用",
    ),
    (
        r"frontier llms/vlms.{0,40}as robot policies",
        "汇总把前沿大语言模型和多模态模型直接用于机器人策略的路线",
    ),
    (
        r"robot[- ]use agents?.{0,80}system 1 vlas?",
        "内容覆盖机器人操作代理、把智能体或代码作为策略，以及 System 1 VLA 尚未解决的问题",
    ),
    (
        r"present\s+\w+.{0,30}framework for cross[- ]embodiment dexterous manipulation",
        "作者提出一个面向跨本体灵巧操作的机器人操作代理框架",
    ),
    (
        r"object dynamics connects physical world modeling and manipulation policy learning",
        "关键思路是用物体动力学连接物理世界建模与操作策略学习",
    ),
    (
        r"trains a separate model-free policy for each piece.{0,100}environment steps",
        "现有强化学习通常要为每个曲目单独训练无模型策略，并消耗大量环境交互",
    ),
    (
        r"unified detection framework.{0,120}activation space.{0,80}without training separate classifiers",
        "提出在策略内部激活空间中统一检测异常输入，无需为每类攻击单独训练分类器",
    ),
    (
        r"requires precise 3d spatial reasoning.{0,160}appearance-centric representations",
        "机器人操作需要精确三维空间推理，但基于视频生成器的世界动作模型常偏重外观表示",
    ),
    (
        r"bridging short action chunks and whole processes.{0,80}remains challenging",
        "短动作片段如何衔接为完整长时程过程仍然是难点",
    ),
    (
        r"foundation model.{0,80}plan robot actions.{0,100}without a separately trained visuomotor policy",
        "利用基础模型从视觉反馈规划机器人动作，无需单独训练视觉运动策略",
    ),
    (
        r"egocentric video provides human demonstrations.{0,80}dexterous manipulation",
        "第一人称视频可提供人类灵巧操作示范",
    ),
)

_FACT_ASPECTS: dict[str, str] = {
    "这是一种测试阶段方法，不需要额外训练，也不依赖辅助模型": "method",
    "可靠的人机协作需要同时考察机器人操作、任务规划、沟通与响应延迟": "problem",
    "现有评测多在无真人参与或预设脚本伙伴的简化环境中进行，容易忽略推理延迟": "problem",
    "研究富接触、非夹持式的物体操作": "method",
    "用同一份任务描述串联数据生成、策略训练和评测": "method",
    "机器人在部署时首次面对一个未知环境": "problem",
    "机器人要按顺序持续接收新任务，而不是一次设定好全部任务": "problem",
    "方法不依赖力或力矩传感器测量": "method",
    "面向双臂协作操作任务": "application",
    "机器人先积累操作经验，再接收具体任务指令": "problem",
    "智能体通过编写和改进程序化工具来控制机器人": "method",
    "从已有经验中提炼可复用技能": "method",
    "目标是在不重新训练的情况下持续改进": "innovation",
    "作者提出一个面向跨本体灵巧操作的机器人操作代理框架": "method",
    "关键思路是用物体动力学连接物理世界建模与操作策略学习": "innovation",
    "现有强化学习通常要为每个曲目单独训练无模型策略，并消耗大量环境交互": "problem",
    "提出在策略内部激活空间中统一检测异常输入，无需为每类攻击单独训练分类器": "method",
    "机器人操作需要精确三维空间推理，但基于视频生成器的世界动作模型常偏重外观表示": "problem",
    "短动作片段如何衔接为完整长时程过程仍然是难点": "problem",
    "利用基础模型从视觉反馈规划机器人动作，无需单独训练视觉运动策略": "method",
    "第一人称视频可提供人类灵巧操作示范": "function",
    "项目 README 声称其框架连接视觉—语言—动作策略与世界动作模型，通过动作相关的潜在未来预测指导机器人操作": "function",
    "README 将潜在规划、未来预测和动作生成统一到同一执行框架": "method",
    "汇总把前沿大语言模型和多模态模型直接用于机器人策略的路线": "function",
    "内容覆盖机器人操作代理、把智能体或代码作为策略，以及 System 1 VLA 尚未解决的问题": "architecture",
    "使用视觉语言模型引导机器人理解场景和任务": "method",
    "把需要长期保留的信息整理成结构化记忆，供单臂机器人后续调用": "method",
}


def _matches(text: str, pattern: str) -> bool:
    return re.search(pattern, text, re.IGNORECASE) is not None


def concepts_from_text(text: str) -> list[str]:
    text = _text(text)
    seen: list[str] = []
    for pattern, label in _CONCEPT_RULES:
        if _matches(text, pattern) and label not in seen:
            seen.append(label)
    return seen


def concepts(item: ContentItem) -> list[str]:
    return concepts_from_text(item.title + " " + item.description)


def translated_facts(item: ContentItem) -> list[str]:
    return translated_facts_from_text(item.description)


def translated_facts_from_text(text: str) -> list[str]:
    normalized = _text(text)
    seen: list[str] = []
    for pattern, label in _FACT_RULES:
        if _matches(normalized, pattern) and label not in seen:
            seen.append(label)
    return seen


def translated_fact_records(text: str) -> list[tuple[str, str]]:
    return [
        (_FACT_ASPECTS.get(label, "detail"), label)
        for label in translated_facts_from_text(text)
    ]


def paper_aspect_label(aspect: str) -> str:
    return {
        "problem": "研究背景与现状",
        "method": "论文方法与解决的问题",
        "innovation": "核心创新",
        "experiment": "实验设计与结果",
        "results": "实验设计与结果",
        "limitation": "论文局限性",
    }.get(aspect, aspect)


def project_aspect_label(aspect: str) -> str:
    return {
        "function": "项目定位与功能",
        "architecture": "技术组成与实现方式",
        "environment": "依赖环境与硬件要求",
        "run": "运行方式",
        "models": "模型、数据与评测资源",
        "demo": "示例与演示",
        "maintenance": "维护状态",
        "reproducibility": "复现限制",
        "results": "公开实验与效果",
        "application": "应用场景",
        "method": "实现线索",
    }.get(aspect, aspect)


def news_aspect_label(aspect: str) -> str:
    return {
        "subject": "发布主体",
        "official_claim": "官方声称",
        "product": "产品进展",
        "metrics": "官方披露指标",
        "verification": "第三方验证",
        "problem": "背景",
        "method": "技术进展",
        "application": "应用方向",
        "detail": "补充信息",
    }.get(aspect, aspect)


def readable_title(item: ContentItem) -> str:
    title = _text(item.title)
    lowered = title.lower()
    description = _text(item.description).lower()
    prefix_match = re.match(r"^([A-Za-z][A-Za-z0-9+_-]{1,20})[:：]\s*(.+)$", title)
    prefix = prefix_match.group(1) if prefix_match else ""

    if item.content_type == "project":
        name = title.split("/", 1)[-1]
        if (
            _matches(lowered + " " + description, r"bridg\w*.{0,60}vla")
            and _matches(lowered + " " + description, r"world action models?|wams?")
            and _matches(lowered + " " + description, r"latent future prediction")
        ):
            return f"{name}：用轻量潜在未来预测连接 VLA 策略与世界动作模型"
        if _matches(lowered + " " + description, r"awesome|curated atlas"):
            if _matches(description, r"robot polic|llms?/vlms?.{0,40}robot policies"):
                return "机器人策略资料汇总：从大模型直接控制到专用 VLA"
            if _matches(description, r"world models?.{0,80}(autonomous driving|robotic)"):
                return f"{name}：自动驾驶与机器人世界模型资料汇总"
            return f"{name}：机器人相关资料汇总"
        if _matches(lowered + " " + description, r"simulation toolkit|simulation framework"):
            return f"{name}：机器人仿真与实验工具"
        return f"{name}：机器人相关开源项目"

    if item.content_type == "news":
        labels = concepts(item)[:3]
        return "官方动态：" + ("、".join(labels) if labels else "机器人与具身智能进展")

    if _matches(lowered, r"cross[- ]embodiment") and _matches(lowered, r"dexterous manipulation"):
        return (prefix + "：" if prefix else "") + "评估机器人操作代理的跨本体灵巧操作能力"
    if _matches(lowered, r"real2sim2real") and _matches(lowered, r"deformable"):
        return "面向可变形物体自适应操作的真实—仿真—真实方法"
    if _matches(lowered, r"differentiable world models?") and _matches(lowered, r"piano"):
        return (prefix + "：" if prefix else "") + "可微分世界模型辅助的灵巧钢琴弹奏"
    if _matches(lowered, r"adversarial inputs?") and _matches(lowered, r"\bvlas?\b"):
        return "VLA 策略的分布外与少样本对抗输入检测"
    if _matches(lowered, r"geometry[- ]aligned") and _matches(lowered, r"world action models?"):
        return (prefix + "：" if prefix else "") + "用几何对齐特征改进世界动作模型的三维动作推理"
    if _matches(lowered, r"kinematics[- ]regularized") and _matches(lowered, r"action abstractions?"):
        return "面向长时程操作的无监督运动学动作抽象"
    if _matches(lowered, r"system 0") and _matches(lowered, r"system 2") and _matches(lowered, r"robot"):
        return (prefix + "：" if prefix else "") + "用精密系统 0 增强系统 2 的机器人规划"
    if _matches(lowered, r"egocentric video") and _matches(lowered, r"hand motion"):
        return (prefix + "：" if prefix else "") + "从第一人称视频重建手部运动以学习灵巧操作"
    if _matches(lowered, r"human[- ]robot collaboration"):
        subject = "长时程厨房任务" if _matches(lowered, r"long[- ]horizon|kitchen") else "复杂真实任务"
        return (prefix + "：" if prefix else "") + f"面向{subject}的人机协作"
    if _matches(lowered, r"simulation framework") and _matches(lowered, r"manipulation"):
        subject = "富接触机器人操作" if _matches(lowered + " " + description, r"contact[- ]rich") else "机器人操作"
        return (prefix + "：" if prefix else "") + f"面向{subject}的仿真框架"
    if _matches(lowered, r"object navigation") and _matches(lowered + " " + description, r"test[- ]time|continual learning"):
        return "面向目标导航的端到端测试时训练"
    if _matches(lowered, r"dual[- ]arm") and _matches(lowered, r"control"):
        if _matches(lowered + " " + description, r"force|sensorless|measurements"):
            return "无需力传感器的双臂协作自适应导纳控制"
        return "双臂协作自适应控制研究"
    if _matches(lowered, r"benchmark") and _matches(lowered, r"late[- ]bound|manipulation"):
        return (prefix + "：" if prefix else "") + "先积累经验、后接收指令的机器人操作评测"
    if _matches(lowered, r"robot[- ]use agents?") and _matches(lowered, r"evolution|real world"):
        return "面向真实环境的机器人操作代理：减少重新训练的持续进化"
    if (
        _matches(lowered + " " + description, r"vision[- ]language")
        and _matches(lowered + " " + description, r"memory")
        and _matches(lowered + " " + description, r"manipulation")
    ):
        method = re.search(r"we present\s+([A-Z][A-Za-z0-9+_-]{1,24})", item.description, re.IGNORECASE)
        return (method.group(1) + "：" if method else "") + "面向视觉语言操作的结构化记忆方法"
    if _matches(lowered, r"generalist polic") and _matches(lowered, r"test[- ]time"):
        method = "对比流方法" if _matches(lowered + " " + description, r"contrastive flow") else "测试时优化方法"
        return f"改进通用机器人策略：测试阶段的{method}"

    labels = concepts(item)[:3]
    if labels:
        return "新研究：" + "、".join(labels)
    return "新论文：来源已提供标题与摘要"


def plain_summary(item: ContentItem) -> str:
    facts = translated_facts(item)
    title = readable_title(item)
    if facts:
        if item.content_type == "news":
            return f"发布方表示，这项动态围绕“{title}”。" + "；".join(facts[:2]) + "。这属于发布方自述，尚需独立验证。"
        return f"这项内容主要讨论“{title}”。" + "；".join(facts[:2]) + "。"

    labels = concepts(item)[:3]
    focus = "、".join(labels) if labels else "机器人与具身智能"
    if item.content_type == "project":
        readme = str(item.metadata.get("readme_excerpt") or "")
        readme_lower = readme.lower()
        if _matches(readme_lower, r"awesome") and _matches(readme_lower, r"world models?"):
            domains = []
            if "autonomous driving" in readme_lower:
                domains.append("自动驾驶")
            if "robotic" in readme_lower:
                domains.append("机器人")
            domain_text = "与".join(domains) if domains else "机器人"
            return (
                f"这是一个面向{domain_text}的世界模型资料汇总项目，"
                "用于持续记录、跟踪和比较近期方法，并链接到可继续核对的论文或资源。"
            )
        if _matches(readme_lower, r"framework.{0,80}bridges.{0,80}vision.{0,5}language.{0,5}action"):
            return (
                "项目 README 声称其框架连接视觉—语言—动作策略与世界动作模型，"
                "通过动作相关的潜在未来预测指导机器人操作。"
            )
        return f"这个开源项目面向{focus}，公开资料主要帮助读者了解项目用途与可复用的技术线索。"
    if item.content_type == "news":
        return f"发布方公布了与{focus}相关的进展。当前只看到发布方说明，尚需独立材料核实。"
    return f"这篇论文围绕{focus}展开。这里只解读公开摘要，具体实验结论仍需回到原文核对。"


def readable_key_points(item: ContentItem) -> list[str]:
    facts = translated_facts(item)
    labels = concepts(item)
    points: list[str] = []
    if facts:
        points.extend(facts[:3])
    elif labels:
        points.append("材料直接涉及：" + "、".join(labels[:4]))
    else:
        points.append("来源提供了标题和摘要，但未出现可稳定翻译的领域术语。")
    risk = readable_title(item)
    points.append(f"适合先读这篇材料的人：关注“{risk}”方向的研究者、工程师或产品人员。")
    return list(dict.fromkeys(points))
