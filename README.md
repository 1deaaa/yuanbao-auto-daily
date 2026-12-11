# 元宝每日任务

[![测试](https://github.com/1deaaa/yuanbao-auto-daily/actions/workflows/test.yml/badge.svg)](https://github.com/1deaaa/yuanbao-auto-daily/actions/workflows/test.yml)

通过 Android 截图、无障碍层级和 ADB 操作腾讯元宝每日任务的自动化示例。模型每轮只提出一个白名单动作；Python 编排器负责阶段、前置条件、重试、任务计数、兑换证据和完成断言。

仅适用于你拥有或明确获授权测试的设备、账号和应用。项目不会绕过登录、验证码、二维码、应用风控或第三方服务访问控制。

## 设计要点

- **本地快路径 + VLM 接管**：计数、输入、发送、等待、选图、领奖、返回等可验证动作由本地执行；页面偏离预期、本地入口失效或连续失败时，把连续多步决策交给视觉模型重新规划。
- **页面回合上下文**：同一页面只发送一次截图，同页后续请求只追加状态、动作和结果；换页时旧页归档为纯文本摘要。固定提示与完整工具表保持稳定，尽量复用请求前缀缓存。
- **兑换硬约束**：目标固定为 `QQ超级会员3天卡`。确认前必须核对商品名称；出现 QQ 音乐绿钻、黄钻、其它会员或任何非目标商品时立即退出，不尝试其它商品。
- **新增任务边界**：固定任务完成后可巡查福利页新增任务，但排除邀请好友/助力/拉新、外部 App、分享、绑定授权、支付充值、实名等外部影响操作，也绝不进入兑换流程。
- **失败可恢复**：同日任务进度写入本地状态文件；服务重启后可继续，收尾前仍以福利页实际计数为准，不凭本地状态跳过任务。

## 环境要求

- Python 3.10+
- 已安装 `com.tencent.hunyuan.app.chat` 并完成 ADB 授权的 Android 设备、模拟器或 Waydroid
- 一个兼容 OpenAI Chat Completions、支持图片输入和 function tools 的视觉模型端点

## 快速开始

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
.venv/bin/python -m yuanbao_daily --once
```

也可以使用兼容入口：`.venv/bin/python 元宝每日任务.py --once`。

至少填写 `.env` 中的端点与密钥：

```dotenv
MODEL_ID=gpt-6-luna
BASE_URL=https://cctq.ai/v1
LOCAL_LLM_API_KEY=请填入兼容端点密钥
REASONING_EFFORT=xhigh
ANDROID_DEVICE=auto
```

完整配置项见 [.env.example](.env.example)。默认测试图片和语音位于 `assets/`，提示词位于 `prompts/`。

### 设备支持

| 配置 | 设备 | Waydroid 依赖 |
| --- | --- | --- |
| `ANDROID_DEVICE=auto` | Linux Wayland 上的 Waydroid | 自动启动/停止 Waydroid |
| `ANDROID_DEVICE=emulator-5554` | Android Studio、MuMu 等本地模拟器 | 无 |
| `ANDROID_DEVICE=<USB_SERIAL>` | 已授权 USB 真机 | 无 |
| `ANDROID_DEVICE=<主机>:5555` | ADB TCP 设备或远程模拟器 | 无 |

显式设备模式只调用 `adb -s <设备>`，不执行 Waydroid 命令。当前任务规则针对腾讯元宝；其它应用需要自行编写页面阶段和成功断言。

## 模型介入边界

| 场景 | 决策方 | 理由 |
| --- | --- | --- |
| 福利页任务计数 `x/3`、`(x/N)` | 本地无障碍树 | 计数是明确文本节点，模型读截图反而更差 |
| 主轮播卡“去体验/已完成” | 本地固定区域 | 二元状态固定在同一位置 |
| 收尾快路径是否成立 | 本地（以福利页计数为准） | 本地状态可能把没做的任务记成已完成 |
| 语音输入控件定位 | 本地语义定位 | 控件位置多变，模型猜坐标容易误长按 |
| 每日任务行入口 | 本地语义定位 | 任务行与右侧行动按钮是稳定语义 |
| 趣问元宝入口（推荐问题卡片） | 本地语义定位 | 卡片标题是零高度节点，入口位置随滚动变化 |
| 生成中等待、空输入补填 | 本地 | 生成态和输入框状态明确，模型只需决定页面，不必重复执行确定性前置 |
| 图片/模板页发送 | 本地（存在明确发送控件时） | 只发图片和模板提交的空输入是正常形态，不应因此进入接管 |
| 推荐模板卡片选择 | 视觉模型 | 卡片数量与位置每天变化 |
| 抽屉、兑换入口、活动页、返回路径 | 视觉模型 | 页面改版频繁，固定坐标必然过期 |
| 卡住恢复 | 视觉模型自由决策 | 异常页面无法穷举，需要看截图换策略 |
| 积分与商品价格 | 本地可读时本地优先 | 兑换分支容不得读数错误 |

入口坐标不在轮次之间缓存；每次按当前无障碍层级重新定位，读不到语义时才交给模型。

## 上下文与成本

视觉请求按“页面回合”组织：同一页面只发送一次截图，同页状态、动作和结果追加在同一前缀后；编排状态和无障碍树未变化时不重复发送；换页时旧截图被替换为文字摘要。工具定义始终完整、固定顺序发送，阶段白名单写在最新观测末尾并由编排器硬校验。

这样缓存命中输入只按重复读取计价，同时上下文里始终只有一张当前页截图，不会随步数线性堆积旧截图。详细布局、实测 token 数据和维护约束见 [请求前缀缓存与上下文](docs/请求前缀缓存与上下文.md)。

## 定时运行

`deploy/systemd/` 提供用户级 systemd 示例，默认按 `Asia/Shanghai` 每天 00:05 运行。单元中的 `%h/yuanbao-auto-daily` 是示例仓库路径，部署到其他目录时请同步修改 `WorkingDirectory`、`EnvironmentFile` 和 `ExecStart`。

```bash
mkdir -p ~/.config/systemd/user
cp deploy/systemd/yuanbao-daily.service deploy/systemd/yuanbao-daily.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now yuanbao-daily.timer
```

普通失败会自动重试；登录、验证码、扫码或 ANR 等人工阻塞以退出码 `75` 结束，达到内部重试上限时以退出码 `76` 结束，`RestartPreventExitStatus=75 76` 会阻止 systemd 重复拉起同一阻塞页面。可选加固配置见 `deploy/systemd/yuanbao-daily.service.d/recovery.conf`。

Waydroid 路线可继续安装 `deploy/waydroid/` 中的主机级恢复配置。它会拉起异常退出的容器管理器、每 10 分钟检查空闲实例句柄，并在每天 23:50、仅当 Android 容器未运行时重启一次管理器：

```bash
sudo install -Dm755 deploy/waydroid/waydroid-container-healthcheck.sh /usr/local/sbin/waydroid-container-healthcheck
sudo install -Dm644 deploy/waydroid/waydroid-container.service.d/recovery.conf /etc/systemd/system/waydroid-container.service.d/recovery.conf
sudo install -Dm644 deploy/waydroid/waydroid-container-watchdog.service deploy/waydroid/waydroid-container-daily-reset.service /etc/systemd/system/
sudo install -Dm644 deploy/waydroid/waydroid-container-watchdog.timer deploy/waydroid/waydroid-container-daily-reset.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now waydroid-container-watchdog.timer waydroid-container-daily-reset.timer
```

健康检查阈值默认为空闲管理器 800 个文件句柄，可通过 `WAYDROID_FD_THRESHOLD` 调整；`Container: RUNNING` 时不会重启实例。

## 目录结构

```text
元宝每日任务.py          # 兼容 CLI 入口
yuanbao_daily/           # 实现包：设备、执行层、编排层、视觉模型与运行入口
tests/                   # 单元测试
assets/                  # 脱敏测试图片与语音
prompts/                 # 模型系统提示词
docs/                    # 安装教程、上下文与缓存设计
deploy/systemd/          # 用户级服务与定时器
deploy/waydroid/         # Waydroid 主机级恢复配置
```

`yuanbao_daily/` 内部分层：

| 模块 | 职责 |
| --- | --- |
| `constants` / `models` / `ui` / `errors` | 常量、屏幕数据、无障碍解析、错误类型 |
| `config` / `state` / `reporting` | 环境配置、当天进度、失败报告 |
| `device` / `waydroid_runtime` / `welfare` | ADB 通道、Waydroid 会话生命周期、福利页语义 |
| `tools` / `vision` | 工具契约、视觉模型封装与页面回合上下文 |
| `executor*` | 执行层：把受限动作落到设备并维护页面证据 |
| `workflow*` | 编排层：阶段状态机、入口定位、动作守卫、任务推进 |
| `runner*` | 运行入口：会话启动、主循环、收尾 |

## 文档

- [从零安装与设备接入](docs/从零安装与设备接入.md)：Waydroid、ADB、设备接入与故障排查。
- [请求前缀缓存与上下文](docs/请求前缀缓存与上下文.md)：页面回合布局、缓存成本模型与实测数据。

## 开发检查

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/ruff check --select F401,F811,F821,F841,E9 yuanbao_daily tests 元宝每日任务.py
.venv/bin/python -m compileall -q yuanbao_daily tests 元宝每日任务.py
```

## 安全与许可

不要提交 `.env`、模型密钥、手机号、验证码、二维码、Cookie、Token、真实登录日志或含个人信息的截图。ARM 翻译库、GApps、目标 APK 和第三方模拟器由各自项目或厂商授权，本仓库不重新分发。设备伪装和应用私有 WebView 偏好只应用于你有权测试的设备和账号，并且可能随应用更新失效。

本项目代码采用 [MIT 许可证](LICENSE)。第三方组件和目标应用不包含在本许可证授权范围内。
