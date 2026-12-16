# auto-yuanbao

基于**纯视觉（Axis-Grid v3 + ZoomClick）**与**串行隔离 KVM Android 模拟器**的腾讯元宝每日任务自动化系统，支持 **Agents 模式（订阅制通用 AI Agent）** 与 **API 自编排模式（定时无人值守）** 双模式无缝切换，并共用 `.agents/skills/yuanbao-daily/SKILL.md` 作为唯一权威提示源。

## 两种工作模式

### 1. Agents 模式（Codex / Antigravity / OpenCode 等通用 Agent，无需 API 密钥）
- 通用 Agent 读取 [AGENTS.md](./AGENTS.md) 与标准 Skill [.agents/skills/yuanbao-daily/SKILL.md](./.agents/skills/yuanbao-daily/SKILL.md)；
- 通过统一 CLI 入口 `auto_yuanbao agentctl` 复用全部视觉增强、软键盘防偏、包名围栏与兑换硬锁基础设施，无需自己拼装裸 ADB 命令；
- 可使用 `python -m auto_yuanbao timer disable` 或在 `参数配置.pyw` 中一键关闭 API 定时模式，避免定时脚本与手动/Agent 接管冲突。

### 2. API 自编排模式（OpenAI 兼容多模态端点 + systemd 定时）
- 内置 `DailyAgent` 单一追加式前缀缓存视觉代理，直接读取 `.agents/skills/yuanbao-daily/SKILL.md` 的共享提示词主体；
- 通过 `参数配置.pyw` 管理兼容端点、模型、推理强度、KVM 内存/CPU、每日定时时间以及一键**开启/关闭 API 定时模式**。

## 核心基础设施（双模式共用）

1. **纯视觉 + 去无障碍树**：彻底移除易超时/空树的 `uiautomator dump`，仅通过毫秒级 `dumpsys window` 读取前台包名做安全围栏；截屏自动叠加 `Axis-Grid v3` 刻度网格（100px 实线 + 50px 虚线 + 中区交叉坐标微标），并支持 `ZoomClick` 无损局部放大与未命中红圈标定。
2. **不变核安全护栏**：
   - **包名围栏**：误触外部 App（微信/QQ/浏览器/应用商店等）自动拉回元宝；
   - **兑换二次硬锁**：`confirm_redeem` 强校验目标商品名称（默认 `QQ超级会员3天卡`）、黑名单拦截（绿钻/黄钻/音乐等）与积分阈值；
   - **阶段防漏与预算/停滞熔断**：`mark_phase` 自动拦截仍含未满次每日任务（如 `做同款2/3`）的阶段切换。
3. **串行同分辨率异特征 KVM**：
   - 统一使用 KVM Android 13 x86_64 + `libndk_translation` 高效 ARMv8a 转译；
   - 双实例分辨率严格一致（`1080×1600`, `density 300`），硬件指纹完全隔离，强制串行运行并优雅关机落盘。

## 目录结构

```text
auto-yuanbao/
├── AGENTS.md                         # 通用 Agent 入口规范与项目开发约束
├── .agents/skills/yuanbao-daily/
│   └── SKILL.md                      # 唯一权威提示源（Agents CLI 手册 + 双模式共用业务规则）
├── auto_yuanbao/
│   ├── config.py                     # 分层 .env 加载、Skill 提示词解析、可选 VLM 配置
│   ├── models.py                     # 截屏帧、用量成本、轨迹记录模型
│   ├── device.py                     # 纯 ADB 控制（缩放截屏、输入、推图、音频回环、帧差静止检测）
│   ├── vision.py                     # Axis-Grid v3 刻度渲染、ZoomCrop 无损局部放大、空间键中英检测
│   ├── emulator.py                   # KVM AVD 启停与指纹体检
│   ├── guardrails.py                 # 包名围栏、兑换硬锁、阶段校验、预算/停滞熔断、当日状态
│   ├── toolkit.py                    # 双模式共用交互执行器与安全动作调度核心
│   ├── agentctl.py                   # 面向 Codex/Antigravity/OpenCode 的通用 Agent CLI 控制器
│   ├── tools.py                      # API 模式固定 8 工具契约
│   ├── vlm.py                        # API 模式单一追加前缀缓存 VLM 客户端
│   ├── agent.py                      # API 模式 3 阶段视觉代理主循环
│   ├── settings_store.py             # 参数配置读写、模型探测、systemd 定时启停与同步
│   └── cli.py                        # 统一 CLI（run / doctor / agentctl / timer）
├── 参数配置.pyw                       # 图形化配置与定时模式开关
└── scripts/run_serial.sh             # 串行多实例调度脚本
```

## 快速命令

```bash
# 查看或启停 API 自动定时模式
/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao timer status
/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao timer disable   # 或 enable

# Agents 模式 CLI 示例（先跑 inst1 并关机，再跑 inst2）
/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao agentctl status
/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao agentctl up --env-file .env.inst1
/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao agentctl act --env-file .env.inst1 --steps '[{"op":"tap","x":26,"y":57}]'
/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao agentctl down --env-file .env.inst1

# API 模式手动单跑或串行多实例
/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao run --env-file .env.inst1
./scripts/run_serial.sh
```
