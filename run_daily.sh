#!/bin/zsh
# 每日管线：fetch → opencode 筛选 → 应用 tier → opencode 写 TLDR → 合并 + 日报 + taxonomy review
# 硬化：caffeinate 防运行中睡眠、看门狗杀整棵进程树、无新论文时跳过 opencode。
set -uo pipefail

# 用 caffeinate 重新执行自己，运行期间阻止系统空闲睡眠
# （根治：睡眠会冻结 sleep 计时，导致看门狗失效 / 任务卡死跨天）
if [[ -z "${_CAFFEINATED:-}" ]]; then
  export _CAFFEINATED=1
  exec caffeinate -i "$0" "$@"
fi

SCRIPT="${0:A}"
PIPE="${SCRIPT:h}"
PY="${PAPER_PY:-$PIPE/.venv/bin/python}"
[[ -x "$PY" ]] || PY="$(command -v python3)"

cfg() { "$PY" "$PIPE/common.py" "$1" 2>/dev/null; }

VAULT="${PAPER_VAULT:-$(cfg paths.vault)}"
MODEL="${PAPER_MODEL:-$(cfg model.screen_tldr)}"
OC_TIMEOUT="${OC_TIMEOUT:-$(cfg daily.oc_timeout)}"   # 单个 opencode 步骤最长秒数
SCREEN_PASSES="${SCREEN_PASSES:-$(cfg daily.screen_passes)}"  # 分片增量最大重试轮数
GIVEUP_THRESHOLD="${GIVEUP_THRESHOLD:-$(cfg daily.giveup_threshold)}"  # 剩余≤此值则放弃重试
VAULT="${VAULT:-${PIPE:h:h}}"
OC_TIMEOUT="${OC_TIMEOUT:-2400}"
SCREEN_PASSES="${SCREEN_PASSES:-3}"
GIVEUP_THRESHOLD="${GIVEUP_THRESHOLD:-3}"

LOGDIR="$PIPE/logs"
mkdir -p "$LOGDIR"
LOG="$LOGDIR/$(date +%Y-%m-%d).log"
exec > >(tee -a "$LOG") 2>&1
echo "==================== $(date '+%F %T') 开始 ===================="

notify() { osascript -e "display notification \"$2\" with title \"$1\"" >/dev/null 2>&1 || true; }

# MODEL 空时报错退出——不静默用可能不存在的默认 id
if [[ -z "$MODEL" ]]; then
  echo "[ERROR] 未配置模型。请在 config.yaml 的 model.screen_tldr 填写 opencode 模型 id（\`opencode models\` 查看）。"
  notify "论文管线失败 ❌" "未配置模型"
  exit 1
fi

fail() {
  echo "[ERROR] 步骤失败：$1（详见 $LOG）"
  notify "论文管线失败 ❌" "$1 失败，查看日志"
  exit 1
}

# 递归杀进程树（opencode 会派生子进程，只杀父进程杀不干净）
kill_tree() {
  local p=$1 c
  for c in $(pgrep -P "$p" 2>/dev/null); do kill_tree "$c"; done
  kill -TERM "$p" 2>/dev/null
}

# 抗睡眠超时：后台跑命令 + 看门狗，超时杀整棵树
run_to() {
  local secs=$1; shift
  "$@" &
  local pid=$!
  ( sleep "$secs"; kill_tree "$pid"; sleep 5; kill -KILL "$pid" 2>/dev/null ) &
  local watcher=$!
  wait "$pid" 2>/dev/null
  local rc=$?
  kill "$watcher" 2>/dev/null
  return $rc
}

# 统计 candidates.json 中某 status 的条数
count_status() {
  "$PY" -c "import json,sys;d=json.load(open('$PIPE/out/candidates.json'));print(sum(1 for it in d['items'] if it.get('status')=='$1'))" 2>/dev/null || echo 0
}

# 分片增量跑一个 opencode 阶段：每轮清分片 → 跑 opencode（超时不致命）→ 应用已完成分片 → 重算待办；
# 无待办或连续无进展即停。剩余待办数通过全局 REMAIN 传出。
#   $1 阶段名  $2 待办 status  $3 prompt 文件  $4 分片文件前缀(stem)  $5 apply 子命令  $6 最大轮数
run_oc_stage() {
  local name=$1 stat=$2 prompt=$3 stem=$4 applycmd=$5 maxpass=$6
  local todo pass=0 prev=-1
  todo=$(count_status "$stat")
  while (( todo > 0 && pass < maxpass )); do
    pass=$((pass+1))
    echo "  [$name] 第 $pass/$maxpass 轮：待处理 $stat=$todo"
    for f in "$PIPE/out/"${stem}*.json(N); do rm -f "$f"; done
    run_to "$OC_TIMEOUT" opencode run "$(render_prompt "$prompt")" --dir "$VAULT" -m "$MODEL" < /dev/null \
      || echo "  [warn] [$name] 第 $pass 轮 opencode 超时/失败，仍应用已完成分片"
    "$PY" "$PIPE/apply.py" "$applycmd" || fail "apply $applycmd"
    todo=$(count_status "$stat")
    if (( todo <= GIVEUP_THRESHOLD )); then
      echo "  [$name] 剩余 $todo ≤ 阈值 $GIVEUP_THRESHOLD，停止重试（留待下次运行）"; break
    fi
    if (( todo == prev )); then
      echo "  [$name] 连续两轮无进展，停止重试（仍剩 $todo）"; break
    fi
    prev=$todo
  done
  REMAIN=$todo
}

PROFILE_MD="${PAPER_PROFILE:-$(cfg paths.profile)}"
PROFILE_MD="${PROFILE_MD:-profile.md}"
[[ "$PROFILE_MD" != /* ]] && PROFILE_MD="$VAULT/$PROFILE_MD"  # 相对路径补成绝对

render_prompt() {
  sed \
    -e "s#{{VAULT}}#$VAULT#g" \
    -e "s#{{PIPE}}#$PIPE#g" \
    -e "s#{{CANDIDATES_JSON}}#$PIPE/out/candidates.json#g" \
    -e "s#{{PROFILE_MD}}#$PROFILE_MD#g" \
    -e "s#{{OUT_DIR}}#$PIPE/out#g" \
    "$1"
}

echo "[1/5] 抓取候选..."
# 先增量更新顶会队列（拉新论文、补 arxiv id），再跑主抓取
"$PY" "$PIPE/fetch_conf.py" --no-arxiv 2>/dev/null || true
"$PY" "$PIPE/fetch.py" || fail "fetch 抓取"

if [[ "$(count_status new)" -gt 0 ]]; then
  echo "[2-3/5] opencode 筛选（分片增量，最多 ${SCREEN_PASSES} 轮）→ 应用 tier ..."
  run_oc_stage "筛选" new "$PIPE/prompts/screen.txt" decisions tiers "$SCREEN_PASSES"
  if (( REMAIN > 0 )); then
    echo "  [筛选] 重试后仍剩 $REMAIN 篇未决，兜底降级为 edge 以免遗漏。"
    "$PY" "$PIPE/apply.py" tiers --sweep || fail "apply tiers --sweep"
  fi
else
  echo "[2-3/5] 无新论文（new=0），跳过筛选。"
fi

if [[ "$(count_status screened)" -gt 0 ]]; then
  echo "[4-5/5] opencode 写 TLDR（分片增量，最多 ${SCREEN_PASSES} 轮）→ 合并 + 日报 ..."
  run_oc_stage "TLDR" screened "$PIPE/prompts/tldr.txt" tldr digest "$SCREEN_PASSES"
  (( REMAIN > 0 )) && echo "  [TLDR] 仍剩 $REMAIN 篇 screened 未写 TLDR，将于下次运行自动重试。"
  notify "论文管线完成 ✓" "今日日报已生成"
else
  echo "[4-5/5] 无待写 TLDR 的论文（screened=0），跳过。"
  notify "论文管线完成 ✓" "今日无新论文需处理"
fi

echo "[review] 更新 taxonomy 候选队列和报告 ..."
"$PY" "$PIPE/review_taxonomy.py" || echo "[warn] taxonomy review 失败，日报流程已完成。"

echo "[citations] 刷新引用数（OpenAlex：先补没抓过的，再滚动刷最旧的一批）..."
"$PY" "$PIPE/citations.py" --limit 150 || echo "[warn] 引用数刷新失败，不影响主流程。"

echo "[archive] 归档已精读/已忽略项到 DB，candidates.json 保持紧凑..."
"$PY" "$PIPE/archive.py" || echo "[warn] 归档失败，不影响主流程。"

echo "==================== $(date '+%F %T') 完成 ===================="
echo "日报见 $VAULT/Inbox/"
