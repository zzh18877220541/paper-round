---
name: paper-tldr
description: 为候选论文写两句话中文 TLDR，并给出相关理由、五维度标签、落库领域。用于每日论文筛选环节，帮助快速决定是否精读。
---

# Paper TLDR Skill

只读标题 + 摘要即可（筛选阶段**不必抓全文**）。对每篇候选写回 `candidates.json` 的字段：

## tldr（两句话；唯一目的：让我 5 秒决定要不要精读）
- **第 1 句：Problem & Motivation** —— 这篇针对什么问题、为什么值得做（两者常融合成一句）。
- **第 2 句：Method 或 Conclusion** —— 有 method 的论文讲 method（怎么做的、关键洞察）；没有 method 的论文（分析 / benchmark / survey）讲 conclusion（得出什么结论）。**有 method 就不必再讲 conclusion。**
- 每句简洁、客观、点名关键方法，可加粗 1–2 个关键词；**不照抄标题**，不写"效果显著/新颖"这类评价。

## reason（一句）
为什么和我相关 / 和我哪类已有笔记同路线。与 tldr 分开：**tldr 讲论文本身，reason 讲它对我的意义**。

## tags_suggested（五维度，全部带前缀）
优先从 `taxonomy.yaml` 的 active values 里选；找不到合适的才用同前缀新词（lowercase-kebab-case，必须是可复用概念，禁止论文特有短语）。**只用这五个前缀**：
- `domain/*`：大语境/模态，**至少 1 个**（`domain/language` `domain/image` `domain/video` `domain/multimodal` `domain/agent` …）
- `task/*`：跨领域可复用的能力/任务（`task/generate` `task/edit` `task/reasoning` `task/memory` …）
- `approach/*`：方法路线（`approach/diffusion` `approach/RAG` `approach/GRPO` …）
- `property/*`：关注的性质/风险/现象，可选（`property/efficiency` `property/stability` …）
- `artifact/*`：论文产物，**1 个为主**（`artifact/method` `artifact/benchmark` `artifact/dataset` `artifact/survey` `artifact/analysis`）

## area
落库领域桶（兼容旧分组），由标签反推，决定 `Papers/<领域>/` 文件夹。优先用 `LLM` `MLLM` `image-gen` `image-edit` `agent-memory`；不合适时用 `agent` `video` `robotics` `science` `misc`。
