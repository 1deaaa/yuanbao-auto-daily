#!/bin/bash
# 等模型网关恢复后补跑当天任务。
#
# 背景：2026-12-10 网关从凌晨起持续不可用，整轮跑 73 分钟零进展。与其让程序
# 在必然失败的请求上空转，不如先退出，由这里低频探测；网关一通就立刻补跑。
#
# 用法：scripts/gateway_watch.sh [最长守护秒数，默认 14400=4 小时]
set -u
cd "$(dirname "$0")/.." || exit 1
set -a
. ./.env 2>/dev/null
if [ -n "${SHARED_ENV_FILE:-}" ]; then
  case "$SHARED_ENV_FILE" in
    /*) _shared_env="$SHARED_ENV_FILE" ;;
    *) _shared_env="./$SHARED_ENV_FILE" ;;
  esac
  if [ -f "$_shared_env" ]; then
    . "$_shared_env"
    . ./.env 2>/dev/null
  fi
fi
set +a

: "${BASE_URL:?缺少 BASE_URL}"
: "${LOCAL_LLM_API_KEY:?缺少 LOCAL_LLM_API_KEY}"
: "${MODEL_ID:?缺少 MODEL_ID}"

BUDGET=${1:-14400}
DEADLINE=$(( $(date +%s) + BUDGET ))
PROBE_INTERVAL=${PROBE_INTERVAL:-300}
MAX_RUNS=${MAX_RUNS:-6}
runs=0

probe() {
  curl -s -o /dev/null -w "%{http_code}" --max-time 40 \
    -X POST "$BASE_URL/chat/completions" \
    -H "Authorization: Bearer $LOCAL_LLM_API_KEY" \
    -H "Content-Type: application/json" \
    -d "{\"model\":\"$MODEL_ID\",\"messages\":[{\"role\":\"user\",\"content\":\"ok\"}],\"max_tokens\":8}"
}

tasks_done() {
  .venv/bin/python - <<'PY'
import json, sys
try:
    data = json.load(open(".yuanbao_daily_state.json"))
except Exception:
    sys.exit(1)
progress = data.get("task_progress") or {}
if not progress:
    sys.exit(1)
target = data.get("task_targets") or {}
expected = 3
ok = all(
    progress.get(key) == target.get(key, expected)
    for key in ("question", "writing", "photo_question", "image", "same_template")
)
sys.exit(0 if ok else 1)
PY
}

echo "$(date -Is) 守护启动：最长 ${BUDGET}s，每 ${PROBE_INTERVAL}s 探测一次"

while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  code=$(probe)
  if [ "$code" = "200" ]; then
    runs=$((runs + 1))
    echo "$(date -Is) 网关已恢复（HTTP 200），第 ${runs}/${MAX_RUNS} 次补跑"
    .venv/bin/python -m yuanbao_daily --once
    rc=$?
    echo "$(date -Is) 本轮退出码 ${rc}"
    if tasks_done; then
      echo "$(date -Is) 当日任务已完成，守护退出"
      exit 0
    fi
    if [ "$runs" -ge "$MAX_RUNS" ]; then
      echo "$(date -Is) 已达补跑次数上限，守护退出"
      exit 1
    fi
  else
    echo "$(date -Is) 网关仍不可用（HTTP ${code}），${PROBE_INTERVAL}s 后再试"
  fi
  sleep "$PROBE_INTERVAL"
done

echo "$(date -Is) 超过守护期限，退出"
exit 1
