# PaperRound

每天清晨，把和你研究方向相关的新论文送到门口。抓取 → LLM 筛选 → 两句话 TLDR → 每日日报。勾选感兴趣的，自动精读入库。

## 特性

- **四信源抓取**：arXiv（分类+时间窗）、OpenAlex（种子论文被引追踪）、HuggingFace Daily Papers、顶会（CVPR/ICLR/ECCV/ICCV 等）回填
- **三段 LLM 流水线**：筛选（判相关度）→ TLDR（两句话中文摘要+五维度标签）→ extend（通读全文写九段精读笔记）
- **Markdown-first / Obsidian-ready**：纯 Markdown + YAML frontmatter 是唯一真相源，Papers/ 按领域分文件夹，`#tag` 聚合。Obsidian / VS Code / Typora 都能用，不锁工具
- **前端 Triage + Dashboard**：本地 FastAPI 后端，卡片式勾选 extend，统计与日历视图
- **分级阅读**：TLDR → intuition（直觉层）→ extend（公式层），在笔记里勾选即可逐级深挖
- **标签体系自维护**：五维度带前缀标签（domain/task/approach/property/artifact），AI 辅助审核新标签候选
- **可续跑**：分片增量，单轮超时不丢进度，下次自动续跑
- **双层存储**：candidates.json 存活跃工作集（紧凑，AI 读取快），SQLite 存精读库索引（可查询，前端 Library/Dashboard 用）。自动归档，文件不膨胀

## 前置依赖

1. **Python 3.10+**
2. **opencode**（CLI agent，驱动 LLM 筛选/TLDR/精读）—— [安装见官网](https://opencode.ai)
3. **一个 LLM provider**：在 opencode 里配好（DeepSeek/OpenAI/Claude/本地均可）
4. **macOS**（定时任务用 launchd + caffeinate 防睡眠；Linux 可用 cron 替代，但需自行适配 `run_daily.sh` 里的 `caffeinate`/`osascript` 调用）
5. **Obsidian**（可选，推荐：阅读/双链体验最好；但纯 Markdown，VS Code / Typora 也行）

## 快速开始

```bash
# 1. clone 仓库（放到任意位置，不必在 Obsidian vault 内）
git clone https://github.com/<you>/paper-round.git
cd paper-round

# 2. 一键初始化（--vault 指向你的 Obsidian vault 或任意 Markdown 笔记目录）
python3 init.py --vault /path/to/your/vault

# 3. 装依赖
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 4. 编辑配置
#    - config.yaml：填 model.screen_tldr 和 model.extend（`opencode models` 查可用模型）
#    - <vault>/profile.md：填你的核心研究方向、在追主题
#    - config.yaml 的 sources.openalex.seed_arxiv_ids：填你方向的核心论文 arxiv id

# 5. 手动跑一次验证
./run_daily.sh

# 6. 启动前端（可选）
./run_backend.sh
# → 浏览器打开 http://127.0.0.1:8765

# 7. 装定时任务（可选，macOS，每天 8:00 自动运行）
python3 init.py --vault <vault的绝对路径> --install-launchd
```

## 架构

```
launchd 每日定时
    ↓
fetch.py（抓取 + 去重 + 召回）→ candidates.json
    ↓
opencode #1 筛选（判 tier: strong/edge/skip）
    ↓
opencode #2 写 TLDR（两句话 + 五维度标签）→ Inbox/YYYY-MM-DD.md 每日日报
    ↓
你花 5 分钟看日报 / 前端 Triage 台，勾选要精读的
    ↓
opencode #3 extend（通读全文写九段笔记）→ Papers/<领域>/代号-id.md
```

三段 LLM 调用分别可重跑、调 prompt、换模型。筛选和 TLDR 拆开，skip 的论文不浪费 token 写 TLDR。

## 配置说明

核心配置在 `config.yaml`：

| 字段 | 说明 |
|------|------|
| `model.screen_tldr` | 筛选+TLDR 用的模型 id（便宜模型即可） |
| `model.extend` | 精读用的模型 id（建议强模型） |
| `model.taxonomy_review` | AI 标签审核用的强模型（留空则禁用） |
| `sources.arxiv.categories` | arXiv 分类（默认 cs.CL/cs.CV/cs.LG/cs.AI） |
| `sources.openalex.seed_arxiv_ids` | 种子论文，追踪其最新被引（高召回） |
| `daily.oc_timeout` | 单步 opencode 超时秒数（满量日建议 2400） |
| `daily.giveup_threshold` | 剩余≤此值则放弃重试，避免尾巴卡死管线 |

`profile.md` 是筛选口味的唯一依据，改它等于调筛选。

`taxonomy.yaml` 管五维度标签体系，手动增删 `values` 即可扩展。

### 顶会回填（ICLR）

ICLR 信源需要手工准备 `state/iclr<year>_papers.json`（OpenReview API 被 Cloudflare Turnstile 拦，无法自动抓）。如果你在 profile.md 追了 ICLR，需先准备这个文件，否则 ICLR 论文不会进入候选。

获取方式：用浏览器开发者工具从 OpenReview 抓取，或用第三方工具导出 JSON。文件格式见 `fetch_conf.py` 的 ICLR 解析逻辑。CVPR/ECCV/ICCV/WACV 无需此步骤（自动爬 CVF）。

## 目录结构

```
paper-round/                  ← 本仓库（代码，任意位置）
├─ config.yaml                ← 配置（init.py 生成，gitignore）
├─ taxonomy.yaml              ← 标签体系（init.py 生成，gitignore）
├─ fetch.py / apply.py        ← 抓取 + 合并 LLM 决策
├─ store.py / archive.py      ← SQLite 精读库索引 + 归档
├─ run_daily.sh               ← 每日入口
├─ backend/                   ← FastAPI 后端 + 前端
├─ prompts/ sources/          ← LLM 模板 + 信源 adapter
├─ templates/                 ← 初始化模板
├─ init.py                    ← 一键初始化
├─ tests/                     ← 契约测试
└─ out/ state/ logs/          ← 运行产物（gitignore）

<vault>/                      ← 你的 Obsidian vault 或 Markdown 笔记目录
├─ profile.md                 ← 你的研究画像（init.py 生成，手动维护）
├─ Papers/                    ← 精读笔记，按领域分文件夹
└─ Inbox/YYYY-MM-DD.md        ← 每日日报
```

## 故障排查

- **今天没跑**：`launchctl list | grep paper-round` 看状态；看 `/tmp/paper-round.err` 和 `logs/当天.log`
- **卡在 TLDR 不结束**：`daily.giveup_threshold` 控制剩余多少篇时放弃重试，剩余的留到下次运行
- **opencode 超时**：调大 `daily.oc_timeout`，或减小 `sources.arxiv.max_results`
- **筛选不相关**：改 `<vault>/profile.md`，越具体越准；可加负例
- **标签乱**：前端 Triage 台有标签审核入口，或直接编辑 `taxonomy.yaml`

## 测试

```bash
# 用 unittest（无需额外依赖）
.venv/bin/python -m unittest discover tests/

# 或用 pytest（需先装：.venv/bin/pip install pytest）
.venv/bin/python -m pytest tests/
```

## License

MIT（见 [LICENSE](LICENSE)）
