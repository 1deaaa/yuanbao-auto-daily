#!/usr/bin/env bash
# 串行跑两个元宝实例：实例1（waydroid 主账号）→ 释放资源 → 实例2（emulator 第二账号）。
#
# 为什么串行：并行时两个模拟器同时抢内存/CPU，实测 load 13+、swap 写满，
# uiautomator dump 全部超时，两边都退化成纯截图观测（2026-12-10 实测 233 次
# ADB 超时、成本 4,016,196）。串行下同一时刻只有一个 Android 在跑，
# 本地快路径可用，步数和成本都低一个量级。
#
# 资源限制：emulator 用 -memory / -cores 显式限死；waydroid 的 LXC 配置由
# nobody 拥有且 sudo 在本机不可用，无法改 cgroup 上限，靠串行 + 跑完即停来释放。
#
# 用法：
#   scripts/serial_daily.sh                 # 实例1 完成后自动跑实例2
#   INST1_RETRY=0 scripts/serial_daily.sh   # 实例1 瞬态失败不重试
#   INST2_MEMORY_MB=3072 scripts/serial_daily.sh
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
LOG_DIR="$ROOT/logs"
STAMP="$(date +%Y%m%d_%H%M%S)"
MAIN_LOG="$LOG_DIR/serial_${STAMP}.log"

ANDROID_SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Android/Sdk}}"
EMU_BIN="$ANDROID_SDK/emulator/emulator"
AVD_NAME="${INST2_AVD:-yuanbao_b}"
EMU_CONSOLE_PORT="${INST2_CONSOLE_PORT:-5556}"
EMU_SERIAL="emulator-${EMU_CONSOLE_PORT}"
EMU_MEMORY="${INST2_MEMORY_MB:-2560}"
EMU_CORES="${INST2_CORES:-2}"
EMU_ADB_PORT="${INST2_ADB_PORT:-5038}"
INST1_ADB_PORT="${INST1_ADB_PORT:-5037}"
INST1_ENV="${INST1_ENV:-.env}"
INST2_ENV="${INST2_ENV:-.env.b}"
INST1_RETRY="${INST1_RETRY:-1}"
BOOT_TIMEOUT="${INST2_BOOT_TIMEOUT:-420}"
# 失败报告窗口在串行编排里必须快速自关，否则会白等 5 分钟。
export YUANBAO_FAILURE_ALERT_SECONDS="${YUANBAO_FAILURE_ALERT_SECONDS:-45}"
# 未缓冲输出：串行编排里靠日志判断阶段推进，缓冲会让日志长时间空白、无法监控。
export PYTHONUNBUFFERED=1

log() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$MAIN_LOG"; }

stop_emulator() {
    adb -P "$EMU_ADB_PORT" emu kill >/dev/null 2>&1 || true
    sleep 2
    # pkill -f 会匹配到本脚本自身的命令行，必须用精确前缀 + 排除自身。
    local pids
    pids="$(pgrep -f "^${ANDROID_SDK}/emulator/qemu/" 2>/dev/null || true)"
    if [ -n "$pids" ]; then
        # shellcheck disable=SC2086
        kill -9 $pids 2>/dev/null || true
    fi
    sleep 2
}

stop_waydroid() {
    waydroid session stop >/dev/null 2>&1 || true
    sleep 1
    timeout 30 waydroid container stop >/dev/null 2>&1 || true
    sleep 2
}

release_resources() {
    log "释放资源：停 waydroid / emulator / adb server"
    stop_waydroid
    stop_emulator
    adb -P "$INST1_ADB_PORT" kill-server >/dev/null 2>&1 || true
    adb -P "$EMU_ADB_PORT" kill-server >/dev/null 2>&1 || true
    sleep 2
    if command -v free >/dev/null 2>&1; then
        log "当前可用内存：$(free -h | awk 'NR==2{print $7}')"
    fi
}

start_emulator() {
    if [ ! -x "$EMU_BIN" ]; then
        log "找不到 emulator：$EMU_BIN"
        return 1
    fi
    # emulator 通过 ANDROID_ADB_SERVER_PORT 决定注册到哪个 adb server；
    # 不设置就会落回默认 5037，与实例1 抢同一个 server。
    export ANDROID_ADB_SERVER_PORT="$EMU_ADB_PORT"
    log "启动实例2：$AVD_NAME 内存 ${EMU_MEMORY}MB / ${EMU_CORES} 核 / adb $EMU_ADB_PORT"
    "$EMU_BIN" -avd "$AVD_NAME" \
        -ports "${EMU_CONSOLE_PORT},$((EMU_CONSOLE_PORT + 1))" \
        -no-window -no-audio -no-boot-anim -no-snapshot -writable-system \
        -gpu host -memory "$EMU_MEMORY" -cores "$EMU_CORES" \
        >>"$LOG_DIR/emulator_${STAMP}.log" 2>&1 &
    return 0
}

wait_boot() {
    local deadline=$((SECONDS + BOOT_TIMEOUT)) boot=""
    adb -P "$EMU_ADB_PORT" start-server >/dev/null 2>&1 || true
    while [ $SECONDS -lt $deadline ]; do
        boot="$(adb -P "$EMU_ADB_PORT" -s "$EMU_SERIAL" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r\n')"
        if [ "$boot" = "1" ]; then
            log "实例2 启动完成（$((BOOT_TIMEOUT - (deadline - SECONDS)))s）"
            return 0
        fi
        sleep 5
    done
    log "实例2 启动超时（${BOOT_TIMEOUT}s），最近读数：${boot:-空}"
    return 1
}

run_instance() {
    local name="$1" env_file="$2" log_file="$3" code=0
    log "$name 开始执行（配置 $env_file，日志 $log_file）"
    ( cd "$ROOT" && "$PY" -m yuanbao_daily --once --env-file "$env_file" ) >>"$log_file" 2>&1
    code=$?
    log "$name 结束，退出码 $code"
    return "$code"
}

cleanup_on_exit() {
    local code=$?
    if [ "${SERIAL_DONE:-0}" != "1" ]; then
        log "脚本异常中断（退出码 $code），释放资源"
        release_resources
    fi
    exit "$code"
}
trap cleanup_on_exit EXIT INT TERM

main() {
    mkdir -p "$LOG_DIR"
    exec 9>"$ROOT/.serial_daily.lock"
    if ! flock -n 9; then
        echo "已有串行编排在运行（锁 $ROOT/.serial_daily.lock）" >&2
        SERIAL_DONE=1
        exit 1
    fi

    log "串行编排开始：实例1($INST1_ENV) → 实例2($INST2_ENV，$AVD_NAME 内存 ${EMU_MEMORY}MB / ${EMU_CORES} 核)"
    release_resources

    local code1=0 attempt=0
    while :; do
        attempt=$((attempt + 1))
        log "阶段1：实例1 第 $attempt 次"
        run_instance "实例1" "$INST1_ENV" "$LOG_DIR/serial_inst1_${STAMP}_run${attempt}.log"
        code1=$?
        # 0 完成；75 需人工（不可逆）；76 重试耗尽（不可逆）；130 中止。
        if [ "$code1" -eq 0 ] || [ "$code1" -eq 75 ] || [ "$code1" -eq 76 ] || [ "$code1" -eq 130 ]; then
            break
        fi
        if [ "$attempt" -ge $((INST1_RETRY + 1)) ]; then
            log "实例1 连续瞬态失败，放弃重试，直接转实例2"
            break
        fi
        log "实例1 瞬态失败（退出码 $code1），10s 后重试"
        sleep 10
    done

    release_resources

    if [ "$code1" -eq 130 ]; then
        log "实例1 被中止，跳过实例2"
        SERIAL_DONE=1
        exit 130
    fi

    log "阶段2：准备实例2"
    if ! start_emulator || ! wait_boot; then
        log "实例2 设备未就绪，本轮跳过"
        release_resources
        SERIAL_DONE=1
        exit 1
    fi

    local code2=0
    run_instance "实例2" "$INST2_ENV" "$LOG_DIR/serial_inst2_${STAMP}.log"
    code2=$?

    release_resources
    SERIAL_DONE=1
    log "串行编排结束：实例1=$code1 实例2=$code2"
    # 两个都成功才算成功，便于外部（systemd/监控）判断。
    if [ "$code1" -eq 0 ] && [ "$code2" -eq 0 ]; then
        exit 0
    fi
    # 不可逆失败（需人工 75 / 重试耗尽 76 / 中止 130）按 76 退出：
    # service 的 RestartPreventExitStatus 会跳过重启，避免把同一轮失败重跑一遍。
    local code
    for code in "$code1" "$code2"; do
        case "$code" in
            75 | 76 | 130)
                log "存在不可逆失败（$code），按 76 退出，交给人工处理"
                exit 76
                ;;
        esac
    done
    exit 1
}

main "$@"
