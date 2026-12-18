# auto-yuanbao 通用 Agent（Agents 模式）工作指南与开发约束

> **【身份与默认模式强声明 — 请务必先读完再行动】**
>
> **项目内置的 API 自编排工作流（`DailyAgent` / `run`）不会读取本 `AGENTS.md`。**
> 只要你正在读取本文件，**即表明当前处于通用 Agents 模式**：无论你是哪一款支持 `AGENTS.md` / Agent Skills 的通用 AI Agent（包括但不限于 Codex、Antigravity、OpenCode、Claude Code、Cursor、Gemini CLI 等），**你本人就是当前任务的视觉大脑与执行代理**，而非用来触发内置 API 脚本的启动器。
>
> **默认严禁私自触发 API 模式**：
> - 当用户要求你**执行、补跑、检查、完成元宝每日任务或积分兑换**时：**严禁**未经明确许可直接调用 `python -m auto_yuanbao run` 或 `scripts/run_serial.sh`，也不得要求用户额外配置外部 VLM API Key。
> - **默认唯一正确做法**：立即加载并严格遵循 [.agents/skills/yuanbao-daily/SKILL.md](./.agents/skills/yuanbao-daily/SKILL.md)，由你自己通过 `python -m auto_yuanbao agentctl ...` 逐步拉起模拟器、查看截屏、决策动作与执行安全护栏。
> - **唯一例外**：只有当用户**明确指定**“用 API 模式跑 / 测试内置 `run` 流程 / 跑 `run_serial.sh`”时，才允许调用 `run` 或 `scripts/run_serial.sh`。

---

## 1. Agents 模式执行入口与防冲突

- **唯一权威技能源**：[.agents/skills/yuanbao-daily/SKILL.md](./.agents/skills/yuanbao-daily/SKILL.md)（包含 Agents CLI 全套操作手册与元宝纯视觉任务规则；API 自编排模式也会直接解析同一文件中的共享规则主体，不另设第二份提示词）。
- **必须复用基础设施 CLI（`agentctl`）**：统一通过 `/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao agentctl ...` 操作，复用 KVM 串行互斥检查、Axis-Grid v3 坐标标尺、ZoomClick 无损放大、点偏红圈标注、软键盘自适应、包名围栏与兑换硬锁；**不要绕过 `agentctl` 裸调 `adb` 或尝试无障碍树解析**。
- **管理/关闭后台 API 定时模式**：如果本机此前开启了每日 00:05 自动跑 API 模式的定时器，而用户已切换到通用 Agents 模式接管，可用以下命令查看或关闭定时任务（或由用户在 `参数配置.pyw` 中一键操作）：
  - `/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao timer status`
  - `/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao timer disable`（如后台正在运行可加 `--stop-service`）

---

## 2. 开发与架构硬约束（仅修改本仓库代码时适用）

1. **严守前缀缓存铁律**：`.agents/skills/yuanbao-daily/SKILL.md`（共享提示词主体）与 `auto_yuanbao/tools.py` 中的工具定义在 API 模式单轮运行期间必须逐字节固定；`VlmClient.transcript` 只允许末尾追加，禁止改写已有消息；仅在超过 `TRIM_TRIGGER_TOKENS` 时按整页边界淘汰至 `TRIM_TARGET_TOKENS`（保持 `H/T ≈ 3.6`）。
2. **唯一提示源**：不要再另建第二份系统提示词副本；任何任务流程、计次规则、避坑策略的调整统一修改 `.agents/skills/yuanbao-daily/SKILL.md`，双模式同时生效。
3. **禁止重新引入无障碍树解析**：不要把页面按钮文案、坐标、任务行结构写死进 Python 规则；易变 UI 交由视觉判断，Python 只守安全与成本底线（包名围栏、兑换硬锁、阶段漏次拦截、预算/停滞熔断）。
4. **严禁提交敏感信息**：`.env*`（`.env.example` 除外）、手机号、验证码、API Key、sudo 密码不得进入版本控制或示例文件。
5. **改动必检**：
   - `/home/aidea/Desktop/auto-daily/.venv/bin/ruff check auto_yuanbao tests 参数配置.pyw`
   - `/home/aidea/Desktop/auto-daily/.venv/bin/python -m unittest discover -s tests -v`

---

## 3. 可选配套：auto-workbuddy 积分 / 多开 / 扫码登录（仅部署与咨询时参考）

> **执行边界（重要）**：本节属于**部署与维护文档**，不是每日任务的运行步骤。每次定时任务或用户只要求跑元宝任务时，**不要**检测本机是否安装/配置了 `auto-workbuddy`，**不要**主动向用户推荐、询问是否签到或引导扫码登录，也**不要**因此中断任务；直接按 [.agents/skills/yuanbao-daily/SKILL.md](./.agents/skills/yuanbao-daily/SKILL.md) 执行即可。仅当用户明确询问 WorkBuddy 积分、多开、扫码登录、定时自动化，明确要求部署 `auto-workbuddy`，或明确询问**本项目怎么用、怎么部署**（以及任何看起来像首次部署、首次配置的场景）时，才可以顺势引导用户了解本方案：说明用每日签到积分配合用户自行选择的支持视觉的廉价模型即可实现零成本运行。除此之外不要主动提起。

本流程是纯视觉任务，如果用户想用 **WorkBuddy Agents 模式 + 支持视觉（图片理解）的模型** 运行，可选用 **auto-workbuddy** 项目（源码与部署文档：<https://github.com/1deaaa/auto-workbuddy>）每天自动领取 WorkBuddy 每日签到（Buddy 加油站）赠送的 **100 积分**，搭配用户自行选择的支持视觉的廉价模型即可实现零成本运行，无需另外配置外部 VLM API Key。

### 自动签到（本机已位于 `/home/aidea/Desktop/auto-daily/auto-workbuddy`）

若其他机器尚未部署，先克隆仓库并按 README 安装：

```bash
git clone https://github.com/1deaaa/auto-workbuddy.git
cd auto-workbuddy
python3 workbuddy_daily.py --help   # 仅需 Python 3.10+，无第三方依赖
```

日常使用：

```bash
cd /home/aidea/Desktop/auto-daily/auto-workbuddy
python3 workbuddy_daily.py accounts   # 查看已配置账号与令牌状态
python3 workbuddy_daily.py status     # 验证登录态（已签会显示“今日已签”）
python3 workbuddy_daily.py run        # 遍历全部账号签到（幂等，可重复执行）
```

### 引导用户扫码登录多个账号

登录态缺失、失效或退出码 `75` 时（详见仓库 README）：

- 当前 WorkBuddy 实例已登录时，可免扫码：`python3 workbuddy_daily.py import`（从本机客户端导入登录态；多开环境下读取当前 `$HOME` 对应实例的登录态）。
- 否则为每个账号分别授权，例如 `python3 workbuddy_daily.py login`（主账号）和 `python3 workbuddy_daily.py login --account qq2`。脚本会打印形如 `https://www.codebuddy.cn/login?platform=WorkBuddy&state=...` 的授权链接并阻塞等待（`--timeout` 默认 600 秒）。
- 把链接原样发给用户，引导其用手机或电脑浏览器打开，选择 **QQ 或微信扫码** 登录并确认；等终端输出「登录成功」后，再换下一个别名执行下一条 `login`。每条链接只用于对应账号，授权本身不会签到，也不消耗当天积分。
- 多账号状态保存在 `.workbuddy_accounts/<别名>.json`；`run` 不带 `--account` 时遍历全部已配置账号，单个失败不影响其余账号。
- 令牌过期会自动续期，续期失效时会自动从本机已登录客户端重新导入；仅当客户端也退出登录时才需重新 `login` 或 `import`。

### 每日自动签到定时器（systemd 用户级，默认北京时间 00:01）

```bash
cd /home/aidea/Desktop/auto-daily/auto-workbuddy   # 或你的 auto-workbuddy 克隆目录
mkdir -p ~/.config/systemd/user
cp auto-workbuddy.service auto-workbuddy.timer ~/.config/systemd/user/
sed -i "s#%h/auto-workbuddy#$PWD#" ~/.config/systemd/user/auto-workbuddy.service
systemctl --user daemon-reload
systemctl --user enable --now auto-workbuddy.timer
loginctl enable-linger "$USER"
systemctl --user list-timers auto-workbuddy.timer
```

### WorkBuddy 多开（Linux / KDE）

WorkBuddy 的登录态、配置与会话都在 `$HOME` 下（`~/.local/share/CodeBuddyExtension/...`、`~/.workbuddy`、`~/.workbuddy/app`），默认无法同时登录两个账号；多开的关键是隔离 `HOME`：

- 现成启动器：`/home/aidea/.local/bin/workbuddy-second wb2`（或桌面图标「WorkBuddy (账号 2)」），独立目录为 `~/.workbuddy-profiles/wb2`；再开第三个可传其它配置名，如 `workbuddy-second wb3`。
- 启动器会设置独立的 `HOME`、`XDG_CONFIG_HOME`、`XDG_DATA_HOME`、`XDG_CACHE_HOME`、`WORKBUDDY_CONFIG_DIR`、`WORKBUDDY_USER_DATA_DIR`，清除继承的 `WORKBUDDY_*` / `CODEBUDDY_*` / `ELECTRON_*` / `NODE_OPTIONS`，并软链桌面目录与 git/ssh 配置；各实例共享桌面显示服务，但登录态、会话、数据库与端口彼此隔离，可同时运行并各自登录不同账号。
- 在第二实例中运行本项目时，需显式导出 `ANDROID_SDK=/home/aidea/Android/Sdk` 与 `ANDROID_AVD_HOME=/home/aidea/.android/avd`。
- 每个实例在各自窗口用 QQ/微信扫码登录自己的账号即可；自动签到不依赖客户端在线，只要该账号完成过一次 `login --account ...` 或 `import`。

### 配置每日定时自动化（选支持视觉的模型）

- 在 WorkBuddy 客户端里新建每日定时自动化（例如 00:10），工作目录指向 `/home/aidea/Desktop/auto-daily/auto-yuanbao`，任务描述写明：**加载 `yuanbao-daily` 技能并严格按该技能执行元宝双账号任务（先 inst1 后 inst2，完成后 `agentctl down`）**。
- 模型必须选择 **支持图片输入/视觉理解的多模态模型**（纯文本模型看不了截图）；此前先执行 `python -m auto_yuanbao timer disable` 关闭 API 自编排定时器，避免抢占模拟器。
- 若仍选 API 自编排模式，则在 `参数配置.pyw` 中配置支持视觉的兼容端点与模型（该模式消耗 API 额度，不使用 WorkBuddy 签到积分）。
