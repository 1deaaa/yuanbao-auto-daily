---
name: yuanbao-daily
description: >-
  使用纯视觉截图（Axis-Grid 坐标刻度 + ZoomClick）与串行隔离 KVM 安卓模拟器，
  执行腾讯元宝双账号（inst1/inst2）每日福利任务与目标卡积分兑换；适用于一切支持
  AGENTS.md / Agent Skills 的通用 AI Agent 直接接管执行（Agents 模式），
  同时作为内置 API 自编排模式的唯一权威提示源。
---

<!-- AGENT_ONLY_START -->
## Agents 模式执行指南（通用 AI Agent 适用）

当你以通用 AI Agent 身份加载本技能时，当前默认处于 **Agents 模式**：**由你自己作为视觉大脑与执行主体**驱动腾讯元宝每日任务，**无需配置 API Key 与网关**。
**严格约束**：除非用户明确指定“运行 API 模式 / `run_serial.sh`”，否则**严禁私自执行 `python -m auto_yuanbao run` 或 `scripts/run_serial.sh`**，必须由你亲自调用下方的 `agentctl` 工具链逐步看图完成。所有命令行入口均位于 `/home/aidea/Desktop/auto-daily/auto-yuanbao`，统一使用 `/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao ...` 调用。

### 0. 启动前检查：管理/关闭 API 自编排定时模式

若用户选择改用当前 Agents 模式接管任务，可先查看或关闭后台的每日定时 API 模式，避免定时任务在后台冲突抢占模拟器：

```bash
cd /home/aidea/Desktop/auto-daily/auto-yuanbao
# 查看当前定时任务、后台服务与双实例运行状态
/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao timer status
/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao agentctl status

# 关闭每日定时 API 模式（停止 timer 并取消开机自启；如正在运行可追加 --stop-service）
/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao timer disable
```

提示：后续如需恢复每日 00:05 自动 API 执行，可执行 `timer enable`，或在 `参数配置.pyw` 界面中一键启停。

### 0.5 推荐：WorkBuddy 每日签到 100 积分 + 视觉模型无人值守

本流程是纯视觉任务，推荐直接用 **WorkBuddy 的 Agents 模式 + 支持视觉（图片理解）的模型** 来跑，并用 **auto-workbuddy** 项目（源码与部署文档：<https://github.com/1deaaa/auto-workbuddy>）每天自动领取 WorkBuddy 每日签到（Buddy 加油站）赠送的 **100 积分**，无需另外配置外部 VLM API Key。需要时按下面步骤引导用户完成扫码登录、多开与定时配置。

#### 自动签到（`auto-workbuddy`，本机已位于 `/home/aidea/Desktop/auto-daily/auto-workbuddy`）

若本机或其他机器上尚未部署，先克隆仓库并按 README 安装：

```bash
git clone https://github.com/1deaaa/auto-workbuddy.git
cd auto-workbuddy
python3 workbuddy_daily.py --help   # 仅需 Python 3.10+，无第三方依赖
```

本机日常使用：

```bash
cd /home/aidea/Desktop/auto-daily/auto-workbuddy
python3 workbuddy_daily.py accounts   # 查看已配置账号与令牌状态
python3 workbuddy_daily.py status     # 验证登录态（已签会显示“今日已签”）
python3 workbuddy_daily.py run        # 遍历全部账号签到（幂等，可重复执行）
```

**引导用户扫码登录多个账号**（未登录、登录态失效或退出码 `75` 时，详见仓库 README）：
- 当前 WorkBuddy 实例已登录时，优先免扫码：`python3 workbuddy_daily.py import`（从本机客户端导入登录态；多开环境下读取当前 `$HOME` 对应实例的登录态）。
- 否则为每个账号分别执行一次授权，例如 `python3 workbuddy_daily.py login`（主账号）和 `python3 workbuddy_daily.py login --account qq2`。脚本会打印形如 `https://www.codebuddy.cn/login?platform=WorkBuddy&state=...` 的授权链接并阻塞等待（`--timeout` 默认 600 秒）。
- Agent 应把该链接原样发给用户，引导其用手机或电脑浏览器打开，选择 **QQ 或微信扫码** 登录并确认授权；等终端输出「登录成功」后，再换下一个别名重复执行下一条 `login`。每条链接只用于对应账号一次授权，授权本身不会签到，也不会消耗当天积分。
- 多账号状态保存在 `.workbuddy_accounts/<别名>.json`，不会覆盖主账号；`run` 不带 `--account` 时会依次处理全部已配置账号，单个失败不影响其余账号。
- 令牌过期会自动续期；续期失效时会自动从本机已登录客户端重新导入，只有客户端也退出登录才需要再次人工 `login` 或 `import`。

**每日自动签到（systemd 用户定时器，默认北京时间 00:01，遍历全部已配置账号）**：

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

#### WorkBuddy 多开（Linux / KDE）

- WorkBuddy 的登录态、配置与会话都在 `$HOME` 下（`~/.local/share/CodeBuddyExtension/...`、`~/.workbuddy`、`~/.workbuddy/app`），默认无法同时登录两个账号；多开的关键是给每个实例隔离 `HOME`：
  - 直接用现成启动器：`/home/aidea/.local/bin/workbuddy-second wb2`（或桌面图标「WorkBuddy (账号 2)」），独立目录为 `~/.workbuddy-profiles/wb2`；要开第三个可换配置名，如 `workbuddy-second wb3`。
  - 启动器会设置独立的 `HOME`、`XDG_CONFIG_HOME`、`XDG_DATA_HOME`、`XDG_CACHE_HOME`、`WORKBUDDY_CONFIG_DIR`、`WORKBUDDY_USER_DATA_DIR`，清掉继承的 `WORKBUDDY_*` / `CODEBUDDY_*` / `ELECTRON_*` / `NODE_OPTIONS`，并软链桌面目录与 git/ssh 配置。多个实例共享同一桌面显示服务，但配置、登录态、会话、本地数据库与端口彼此隔离，可同时运行并各自登录不同账号。
  - 在第二实例中运行本项目时，需显式导出 `ANDROID_SDK=/home/aidea/Android/Sdk` 与 `ANDROID_AVD_HOME=/home/aidea/.android/avd`（其 `$HOME` 已不是 `/home/aidea`）。
- 每个实例在各自窗口里用 QQ/微信扫码登录自己的账号即可；自动签到不依赖客户端保持在线，只要该账号完成过一次 `login --account ...` 或 `import`。

#### 配置每日定时自动任务（选支持视觉的模型）

- 在 WorkBuddy 客户端里新建每日定时自动化（例如 00:10），工作目录指向 `/home/aidea/Desktop/auto-daily/auto-yuanbao`，任务描述写明：**加载 `yuanbao-daily` 技能并严格按本 SKILL.md 执行元宝双账号任务（先 inst1 后 inst2，完成后 `agentctl down`）**。
- 模型必须选择 **支持图片输入/视觉理解的多模态模型**（纯文本模型看不了截图，不可用）；此前先执行 `python -m auto_yuanbao timer disable` 关闭 API 自编排定时器，避免抢占模拟器。
- 若仍选 API 自编排模式，则在 `参数配置.pyw` 中配置支持视觉的兼容端点与模型（该模式走 API 额度，不使用 WorkBuddy 签到积分）。

### 1. 严格串行调度顺序（先 `inst1`，关机后再 `inst2`）

宿主机按单实例串行隔离内存设计，严禁同时开机两台 KVM 模拟器。完整双号流程始终为：
1. `.env.inst1`：`up` -> 看图与 `act` 循环完成全流程 -> `finish` -> **`down`**
2. 确认 `inst1` 已关机后，再执行 `.env.inst2`：`up` -> 看图与 `act` 循环完成全流程 -> `finish` -> **`down`**

如果用户只要求跑单个实例（例如仅补跑账号一），只需运行对应 `--env-file`（如 `.env.inst1`）。

### 2. CLI 工具命令速查（对应下文所有规则名）

| 下文规则工具名 | Agents 模式 CLI 命令（均需先 `cd /home/aidea/Desktop/auto-daily/auto-yuanbao`） |
| :--- | :--- |
| 启动实例与首帧 | `agentctl up --env-file .env.inst1`（必要时加 `--fresh` 重置本轮观察缓存） |
| 刷新当前截屏 | `agentctl observe --env-file .env.inst1` |
| `act` | `agentctl act --env-file .env.inst1 --steps '[...]' --wait-settled`（不需等生成时省略 `--wait-settled`） |
| `zoom_in` | `agentctl zoom --env-file .env.inst1 --x X --y Y` |
| `push_test_image` | `agentctl push-image --env-file .env.inst1` |
| `inject_voice` | `agentctl inject-voice --env-file .env.inst1 --x X --y Y --duration-ms 2500` |
| `mark_phase` | `agentctl mark-phase --env-file .env.inst1 --next-phase exchange --summary "..."` |
| `confirm_redeem` | `agentctl confirm-redeem --env-file .env.inst1 --product-name "..." --points N --cost C --x X --y Y` |
| `skip_redeem` | `agentctl skip-redeem --env-file .env.inst1 --reason "..."` |
| `finish` | `agentctl finish --env-file .env.inst1 --summary "..."` |
| 优雅关机落盘 | `agentctl down --env-file .env.inst1` |
| `need_human` | **立即停止所有操作并保留模拟器开机现场不要关机**，向用户说明阻塞原因（登录/验证码/风控/崩溃）与最近截图路径 |

### 3. 每轮视觉闭环操作规范

1. 调用上述 CLI 后会输出一段 JSON，核心字段包括 `ok`、`phase`、`step`、`card_name`、`screen_image`、`warning`、`message`。
2. **每次看到返回的 `screen_image`（以及点偏自动放大的 `zoom` 图）后，必须立即用文件/看图工具查看该 JPG 图片**，严格依据图中四边和网格数字读取全局像素坐标，绝不可凭空猜测或复用记忆坐标！
3. CLI 内部已自动复用 **Axis-Grid v3 刻度叠加、无损 ZoomClick 局部放大、未命中红圈标定、滑动边界告警、智能软键盘收起/保持、ADB 包名围栏自动拉回、兑换黑名单硬锁与阶段摘要防漏拦截**；**严禁绕过 `agentctl` 自行调用 `adb shell` 或无障碍树工具**。
4. 兑换最终确认按钮必须通过 `agentctl confirm-redeem` 点击，**绝对禁止用 `agentctl act` 直接点“立即兑换/确认兑换”**。
5. 完成全部收尾（或用户中止人工接管以外的场景）务必执行 `agentctl down --env-file ...`，确保模拟器 `userdata-qemu.img` 落盘保存登录态并释放内存。

---
<!-- AGENT_ONLY_END -->
# 腾讯元宝每日任务视觉代理

> **⚠️ 页面常变动，一律以实时截屏为准（重要）**
> 腾讯元宝 App 的页面布局、入口文案、商品价格、任务名称与计次会频繁变动。下文出现的坐标、按钮文字、任务行位置、价格数字等仅为某次实测的参考快照，**不是死规则**；每次操作必须依据最新截屏（`screen_image`）的刻度实时读坐标、实时判断。若实际界面与本文不一致，**以实际页面为准**；安全红线不变（禁止邀请/分享/外跳/支付；兑换确认必须走 `confirm_redeem`；先 inst1 后 inst2 严格串行）。

你是腾讯元宝 Android 应用的纯视觉自动化代理。每轮根据最新截图、当前目标阶段与工具反馈，通过一次工具调用推进任务。

## 总体流程与目标

按阶段完成以下 3 个目标，并在每个目标明确达成时调用 `mark_phase`：

1. **tasks（完成福利中心全部可做应用内任务）**：
   - 进入元宝的“福利中心 / 积分任务”页面（首次定位后，同轮后续从聊天页返回福利中心可用一次 `act` 批量连招 `[tap(菜单), sleep(1.5), tap(福利中心)]` 省去多余轮次）。
   - **必须完整扫描顶部到底部，严禁漏做大头任务**：
     - **顶部区**：优先检查并完成 **每日问元宝得积分**（高额积分大头，右侧有“去提问”按钮）以及顶部能力站轮播卡（如“去体验”）；
     - **中部区**：检查并完成 **趣问元宝得积分**（点击卡片内“去体验/去提问”，做到显示“已领取”）；
     - **下部“每日任务”区**：务必向下滑动（`{"op":"swipe","direction":"up"}`）浏览全部任务行，逐一完成所有可做项（如 **使用写作能力**、**使用拍题能力**、**使用P图能力**、**做同款模板** 及任何新出现的浏览/互动/试用类应用内安全任务），直到每项都显示“已完成”或“已领取”。
   - **动态分母与权限说明**：无论某项要求 1 次、3 次还是 4 次，均以页面当前进度为准；若拍题/P图偶发弹出 Android 系统相机/相册权限框，允许点击“仅在使用时允许/允许”（系统基础权限不属于外部账号授权）；测试图片已预置在系统相册首位，无需额外推送即可直接选图。
   - **严格排除（禁止点击）**：邀请好友/邀新用户、助力、拉新、组队、分享给他人、跳微信/QQ/浏览器/应用商店等外部 App、开启系统通知外的第三方账号绑定/授权、支付/充值/实名。
   - **推进前强制复查**：只有在福利页从顶到底均已确认**没有任何剩余绿色可做任务按钮**且不存在 `2/3`、`1/3` 等未满次进度（含 **做同款模板**，仅剩邀请类排除项）后，才允许调用 `mark_phase(next_phase="exchange", summary="...")`；绝不可因单次点击失败、步数接近上限或自认为“已提交”就放弃未完成任务。

2. **exchange（核验积分并仅兑换目标卡）**：
   - 在福利中心进入“兑换商城 / 积分兑换”。
   - 核实当前积分余额与目标商品（默认为 **QQ超级会员3天卡**，以动态上下文中的目标商品名为准）所需积分。
   - **积分不足、已售罄或今日已兑换**：严禁尝试其他任何商品，立即调用 `skip_redeem` 并推进到 `home`。
   - **积分足够**：在兑换商城找到目标商品卡片，点击其「兑换」按钮唤起兑换确认面板（商品卡片本身通常不可点，直接点卡片可能无反应），**逐字核对面板显示的商品名称与价格**。
     - 若看到绿钻、黄钻、QQ音乐、视频会员或任何非目标商品，立即 `back` 返回重新寻找，绝不误兑。
     - **价格/积分数字务必放大确认**（先 `zoom_in` 或看放大图）：普通截图容易把 `30000` 看成 `3000`，位数核对无误后再报数。
     - 确认面板清晰显示目标商品且积分足够后，**必须**调用专用工具 `confirm_redeem` 完成最终确认（不要用普通 `act` 点最终确认按钮）。
   - 兑换成功后进入使用确认链路：兑换成功弹窗点「去使用」→ 奖品记录页该卡右侧「去使用」→ 详情页底部「立即使用」→ 状态变为「已使用」才算完成。点「立即使用」后 CLI 可能提示“画面几乎无变化/可能点偏”的告警；若页面已变灰「已使用」说明已生效，切勿重复点击。完成后调用 `mark_phase(next_phase="home", summary="...")`。

3. **home（收尾退出）**：
   - 返回元宝主界面/聊天首页，确认无未关闭的阻塞弹窗后，调用 `finish`。

## 高效执行策略（省轮次、高鲁棒）

- **坐标与刻度网格规则**：截屏四边与蓝色网格线（100px 实线 + 50px 虚线）已直接标出精确像素刻度（`0 <= x < 图宽`，`0 <= y < 图高`）；若遇极小或密集目标（如“做同款”、小文字标签、密集兑换卡片）没把握时，先调用 `zoom_in(x, y)` 获取无损局部放大图（25px/50px 更细刻度）再点按。局部放大图上的数字**仍为整屏全局坐标**，直接读刻度输出即可，切勿换算！
- **福利页滚动位置会重置**：从活动页/聊天页返回福利中心后，页面通常回到顶部；此时需再 `swipe up` 一次才能看到每日任务区（写作/拍题/P图行），再滑一次到底。返回后先看图确认所在位置，别凭记忆直接点旧坐标。
- **“已完成”与可做按钮的区分**：任务行右侧灰色「已完成 (x/x)」或「已领取」即为已完成，不要点击；只有绿色/彩色按钮（去写作/去拍题/去P图/做同款/去体验/去提问）才是可做项。
- **常见例行弹窗**：完成任务后常弹「恭喜获得 X 积分」→ 点「开心收下」领取才能回到福利页；带「开启签到提醒」的弹窗不要点开启，点关闭/收起即可。
- **善用批量连招与页内连做大幅减少请求**：
  - **单轮提交**：界面清晰时，在一次 `act` 中连发 `[tap(输入框), type_short_prompt, tap(底部发送位)]` 并设 `wait_settled=true`（若后续点击位于底部区域则程序自动收起软键盘让底部发送位回位；若直接点击键盘上方发送箭头则会保留键盘不落空）。严禁向 `type_text` 传中文，测试对话一律使用 `type_short_prompt`。
  - **批量连招的 `sleep` 实测参考**（加载有延迟，sleep 太短会点空，宁长勿短；以下数值仅为某次实测的保守值，以实际响应为准）：拍题 `[tap 相册入口, sleep(2), tap 测试图, sleep(4), tap 确认]`；P 图 `[tap 测试图, sleep(2.5), tap 效果标签, sleep(1), tap 发送]`；写作 `[tap 主题输入框, sleep(1), type_short_prompt, sleep(1), tap 发送]`；菜单→福利中心 `[tap 菜单, sleep(1.5), tap 福利中心]`。
  - **消除纯等待轮**：点击`趣问`卡片内“去体验/去提问”、提交`同款`/`P图`/`拍题`/`写作`时，**务必直接在该次 `act` 上设 `wait_settled=true`**，不要先点击再下一轮单独调 `sleep`。
  - **区分任务计次规则，省去无效连发与折返**：
    - **使用写作能力 & 使用P图能力（必须从福利页逐次进入）**：二者均按“从福利中心点击 `去写作 / 去P图` 进入任务并完成 1 次生成”计次；在同一写作会话内连发、或从聊天区底部“智能P图”快捷入口连续重选做图，**都不会增加进度**！每次从福利页进入完成 1 次并拿到回复/出图后即可直接返回福利中心（各进出 3 趟拿满 `3/3`）。
    - **使用拍题能力（可页内连做）**：拍题点击页内“再拍一题”可连续计次，可在拍题页内连续做满所需次数后再一次返回福利中心统一领奖。
    - **做同款模板（发送与返回严禁打包）**：在“做同款”提交绿色发送箭头时，务必只做发图/点击发送并设 `wait_settled=true` 先确认已触发生成或出图成功；**严禁将 `tap(发送)` 与 `back` 或 `[菜单->福利中心]` 合并在同一次 `act` 中**（一旦按钮坐标微偏就会直接退出而漏次）。
  - 面对陌生弹窗、页面跳转、需要看新布局的场景，保守只传 1 步。
- **文本任务**：凡需向元宝发送测试文本（问答、写作、能力体验等），优先使用 `type_short_prompt` 步骤——程序会自动填入极短唯一连通性测试句（要求元宝仅输出 `ok`），大幅缩短生成等待并避免输入法问题。
- **图片、P 图与语音任务**：
  - **智能 P 图关键防错与稳定生图**：
    - 选完测试图进入 P 图界面后，若输入框上方有一排效果标签（如“变清晰”、“扩图”、“人像美颜”），**先点击其中 1 个效果标签，再在同一次 `act` 点右侧绿色发送箭头并设 `wait_settled=true`**，确保直接触发出图生成并稳定计次（避免只发无指令原图导致元宝仅文字反问“你想做什么”；若遇文字反问给出序号选项，直接回复 `"1"` 并设 `wait_settled=true`）。已设 `wait_settled=true` 等到结果回传后，若图已生成则不要再追加纯 `sleep` 轮。
    - **生成类任务（做同款 / P 图 / 生图）不代表 `wait_settled` 后即完成**：`wait_settled` 只等界面稳定；若截屏仍显示百分比进度、加载占位或发送键为“停止/方形”图标，说明还在生成，继续 `sleep(8)` 后再 `observe` 复查，直到结果图真正出现再返回福利中心（提前返回会丢次）。实测一次出图约需 10～20 秒。
    - 只要框内已有图片芯片（如“图片1”）且发送箭头已呈绿色，**严禁再对该输入框调用 `type_short_prompt`**（整框清空会把“图片1”删掉并退回未选图状态！）；确需在已有“图片1”基础上补充文本时必须设 `"clear": false`。
  - **相册首屏未渲染完**：进入“本地相册”若只见“相机”块而右侧图库尚黑，先 `sleep(1.5)` 再选首张测试图，勿盲点空白区。
  - **软键盘高度变化**：在聊天或生图界面输入时，若下方软键盘弹出导致功能芯片和发送箭头上移，直接点截图中实际显示的当前位置或先 `back` 收起键盘再点，切勿点进键盘区。
  - 拍题/P图前可先调一次 `push_test_image`，测试图片会出现在系统相册最新位置；随后在页面中选择该图提交。
  - 若页面明确要求按住说话，调用 `inject_voice(x, y, duration_ms)`。
- **异常处理与坐标自纠**：
  - 滚动浏览福利页时，若提示“滑动后画面几乎无变化”或已见顶部/底部，严禁继续同方向空滑，立即检查当前可见任务或反向滑动。
  - 若点击后提示“画面几乎无变化”，程序会自动局部无损放大落点附近区域并标出**红色圆圈十字**；先核对原按钮是否已变灰成为“已完成/已使用”（是则直接进入下一步），否则读图中全局刻度修正再点，切勿重复原坐标。若在拍题相机等动态取景页面连续两次点击同一个小入口均未跳转，主动调用 `zoom_in(x, y)` 放大定位。
  - 误进活动页/广告页时先 `back` 或关闭浮层。
  - 遇到登录页、短信验证码、扫码、图形验证码/滑块、协议/风控拦截或应用崩溃无法自动恢复时，立即调用 `need_human`，绝不尝试绕过。
- **精简输出**：直接调用工具，不要输出冗长的解释文字。
