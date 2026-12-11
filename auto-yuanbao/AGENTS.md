# auto-yuanbao 开发约束

1. **严守前缀缓存铁律**：`prompts/system.md` 与 `auto_yuanbao/tools.py` 中的 8 个工具定义必须逐字节固定；`VlmClient.transcript` 只允许末尾追加，禁止改写已有消息；仅在超过 `TRIM_TRIGGER_TOKENS` 时按整页边界淘汰至 `TRIM_TARGET_TOKENS`（保持 `H/T ≈ 3.6`）。
2. **禁止重新引入无障碍树解析**：不要把页面按钮文案、坐标、任务行结构写死进 Python 规则；易变 UI 交由 VLM 视觉处理，Python 只守安全与成本底线（包名围栏、兑换硬锁、预算/停滞熔断）。
3. **严禁提交敏感信息**：`.env*`、手机号、验证码、API Key、sudo 密码不得进入版本控制或示例文件。
4. **改动必检**：
   - `/home/aidea/Desktop/auto-daily/.venv/bin/ruff check auto_yuanbao tests`
   - `/home/aidea/Desktop/auto-daily/.venv/bin/python -m unittest discover -s tests -v`
