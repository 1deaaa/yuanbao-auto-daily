# auto-yuanbao

基于**纯视觉 VLM** 与**串行隔离 KVM Android 模拟器**的腾讯元宝每日任务自动化系统（v2 重构版）。

## 核心设计原则

1. **纯视觉 + 去无障碍树**：彻底移除易超时/空树的 `uiautomator dump`，仅通过毫秒级 `dumpsys window` 读取前台包名做安全围栏；页面改版、新增任务类型均由 VLM 自动适应。
2. **高效率与低成本平衡**：
   - 默认 `REASONING_EFFORT=medium`，兼顾复杂页面鲁棒性与输出成本；
   - 仅 8 个固定工具，核心 `act` 支持单轮 1~5 步原子连招 + 本地帧差静止等待（`wait_settled`）；
   - 文本类任务使用极短唯一连通性测试句（要求仅回复 `ok`，禁止其他文本），将元宝生成耗时压缩到 1~3 秒；
   - 截图等比缩放为长边 960px JPEG，严格遵守**单一追加式前缀缓存 + 宽跨度淘汰（H/T=3.6）**。
3. **不变核安全护栏**：
   - **包名围栏**：误触外部 App（微信/QQ/浏览器/应用商店等）自动拉回元宝；
   - **兑换二次硬锁**：`confirm_redeem` 强校验目标商品名称（默认 `QQ超级会员3天卡`）、黑名单拦截（绿钻/黄钻/音乐等）与积分阈值；
   - **预算/停滞熔断与人工退出码**：登录/验证码/风控以退出码 `75` 保留现场，超预算/连续停滞以 `76` 止损。
4. **串行同分辨率异特征 KVM**：
   - 废弃 Waydroid，统一使用 KVM Android 13 x86_64 + `libndk_translation` 高效 ARMv8a 转译；
   - 双实例分辨率严格一致（`1080×1600`, `density 300`），机型/品牌/指纹/序列号/IMEI/ICCID/Android ID 完全隔离，串行运行并优雅关机落盘登录态。

## 目录结构

```text
auto_yuanbao/
├── config.py      # 分层 .env 配置加载
├── models.py      # 截屏帧、用量成本、轨迹记录模型
├── device.py      # 纯 ADB 控制（缩放截屏、输入、推图、音频回环、帧差静止检测）
├── emulator.py    # KVM AVD 启停与指纹体检
├── tools.py       # 固定 8 工具契约
├── guardrails.py  # 包名围栏、兑换硬锁、预算/停滞熔断、轻量当日状态
├── vlm.py         # 单一追加前缀缓存 VLM 客户端
├── report.py      # 单文件 HTML 可视化回放报告
├── agent.py       # 3 阶段（tasks -> exchange -> home）视觉代理主循环
└── cli.py         # CLI 入口（run / doctor）
```

## 快速使用

```bash
# 体检设备指纹与分辨率
/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao doctor --env-file .env.inst1

# 运行单实例
/home/aidea/Desktop/auto-daily/.venv/bin/python -m auto_yuanbao run --env-file .env.inst1

# 串行运行多实例
./scripts/run_serial.sh
```
