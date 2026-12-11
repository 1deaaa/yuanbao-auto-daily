#!/usr/bin/env bash
# 串行运行多个 KVM Android Emulator 实例（彻底废弃 Waydroid）。
# 同一时刻仅运行一个 KVM 模拟器，完成或退出后优雅落盘关机再启动下一个。
#
# 用法：
#   scripts/run_serial.sh                          # 依次跑 .env.inst1 与 .env.inst2
#   scripts/run_serial.sh .env.inst1               # 只跑单个实例
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON_BIN:-/home/aidea/Desktop/auto-daily/.venv/bin/python}"
LOG_DIR="$ROOT/logs"
STAMP="$(date +%Y%m%d_%H%M%S)"
MAIN_LOG="$LOG_DIR/serial_${STAMP}.log"
export PYTHONUNBUFFERED=1

if [ "$#" -gt 0 ]; then
    ENV_FILES=("$@")
else
    ENV_FILES=("$ROOT/.env.inst1" "$ROOT/.env.inst2")
fi

log() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$MAIN_LOG"; }

mkdir -p "$LOG_DIR"
exec 9>"$ROOT/.serial.lock"
if ! flock -n 9; then
    echo "已有串行调度在运行（锁：$ROOT/.serial.lock）" >&2
    exit 1
fi

log "串行调度启动：共 ${#ENV_FILES[@]} 个实例"
OVERALL_EXIT=0
HAS_IRREVERSIBLE=0

for env_file in "${ENV_FILES[@]}"; do
    if [ ! -f "$env_file" ]; then
        log "跳过不存在的配置：$env_file"
        OVERALL_EXIT=1
        continue
    fi
    name="$(basename "$env_file")"
    inst_log="$LOG_DIR/${name}_${STAMP}.log"
    log "开始实例 $name（日志：$inst_log）"
    ( cd "$ROOT" && "$PY" -m auto_yuanbao run --env-file "$env_file" ) >>"$inst_log" 2>&1
    rc=$?
    log "实例 $name 结束，退出码=$rc"
    if [ "$rc" -eq 75 ] || [ "$rc" -eq 76 ] || [ "$rc" -eq 130 ]; then
        HAS_IRREVERSIBLE=1
    elif [ "$rc" -ne 0 ]; then
        OVERALL_EXIT=1
    fi
    sleep 2
done

log "串行调度全部完成"
if [ "$HAS_IRREVERSIBLE" -eq 1 ]; then
    exit 76
fi
exit "$OVERALL_EXIT"
