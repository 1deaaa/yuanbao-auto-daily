"""双实例共享配置加载与模型探测配置模块单元测试。"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from yuanbao_daily.config import Config
from yuanbao_daily.constants import REASONING_EFFORTS
from yuanbao_daily.errors import AgentError
from yuanbao_daily.model_config import (
    REASONING_EFFORT_CHOICES,
    build_models_probe_urls,
    extract_model_ids,
    fetch_models,
    load_shared_model_settings,
    normalize_base_url,
    save_shared_model_settings,
)


class 共享配置与模型探测测试(unittest.TestCase):
    def test_推理强度枚举与主配置常量一致(self):
        self.assertEqual(frozenset(REASONING_EFFORT_CHOICES), REASONING_EFFORTS)
        self.assertEqual(len(REASONING_EFFORT_CHOICES), len(REASONING_EFFORTS))

    def test_双实例共享配置文件继承与互不串味(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shared = root / ".env.shared"
            env_a = root / ".env"
            env_b = root / ".env.b"

            shared.write_text(
                "\n".join(
                    [
                        "MODEL_ID=gpt-shared-test",
                        "BASE_URL=https://shared.example.com/v1",
                        "LOCAL_LLM_API_KEY=shared-secret",
                        "REASONING_EFFORT=high",
                        "MAX_STEPS=180",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            env_a.write_text(
                "\n".join(
                    [
                        "SHARED_ENV_FILE=.env.shared",
                        "ANDROID_DEVICE=auto",
                        "STOP_WAYDROID_AFTER_RUN=true",
                        "STATE_PATH=.state.a.json",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            env_b.write_text(
                "\n".join(
                    [
                        "SHARED_ENV_FILE=.env.shared",
                        "ANDROID_DEVICE=emulator-5556",
                        "STOP_WAYDROID_AFTER_RUN=false",
                        "STATE_PATH=.state.b.json",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            with patch.dict(os.environ, {}, clear=True):
                cfg_a = Config.from_env(env_a)
                cfg_b = Config.from_env(env_b)

            self.assertEqual(cfg_a.model_id, "gpt-shared-test")
            self.assertEqual(cfg_b.model_id, "gpt-shared-test")
            self.assertEqual(cfg_a.base_url, "https://shared.example.com/v1")
            self.assertEqual(cfg_b.base_url, "https://shared.example.com/v1")
            self.assertEqual(cfg_a.reasoning_effort, "high")
            self.assertEqual(cfg_b.reasoning_effort, "high")
            self.assertEqual(cfg_a.max_steps, 180)
            self.assertEqual(cfg_b.max_steps, 180)
            self.assertEqual(cfg_a.device, "auto")
            self.assertEqual(cfg_b.device, "emulator-5556")
            self.assertTrue(cfg_a.stop_waydroid_after_run)
            self.assertFalse(cfg_b.stop_waydroid_after_run)
            self.assertEqual(cfg_a.state_path.name, ".state.a.json")
            self.assertEqual(cfg_b.state_path.name, ".state.b.json")

            # 进程环境变量优先级高于实例配置和共享配置
            with patch.dict(
                os.environ,
                {"MODEL_ID": "override-model", "REASONING_EFFORT": "low"},
                clear=True,
            ):
                cfg_override = Config.from_env(env_b)
            self.assertEqual(cfg_override.model_id, "override-model")
            self.assertEqual(cfg_override.reasoning_effort, "low")
            self.assertEqual(cfg_override.device, "emulator-5556")

    def test_缺失共享配置文件时明确报错(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_b = Path(tmp) / ".env.b"
            env_b.write_text("SHARED_ENV_FILE=missing_shared.env\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(AgentError, "共享配置文件不存在"):
                    Config.from_env(env_b)

    def test_URL规范化与模型列表解析(self):
        self.assertEqual(
            normalize_base_url("https://cctq.ai/v1/chat/completions/"),
            "https://cctq.ai/v1",
        )
        self.assertEqual(
            build_models_probe_urls("https://cctq.ai"),
            [
                ("https://cctq.ai", "https://cctq.ai/models"),
                ("https://cctq.ai/v1", "https://cctq.ai/v1/models"),
            ],
        )
        self.assertEqual(
            build_models_probe_urls("https://cctq.ai/v1/"),
            [("https://cctq.ai/v1", "https://cctq.ai/v1/models")],
        )
        models = extract_model_ids(
            {
                "data": [
                    {"id": "gpt-6-luna"},
                    {"id": "claude-sonnet"},
                    {"id": "gpt-6-luna"},
                ]
            }
        )
        self.assertEqual(models, ["claude-sonnet", "gpt-6-luna"])
        self.assertEqual(
            extract_model_ids({"models": ["zeta", {"name": "alpha"}]}),
            ["alpha", "zeta"],
        )

    def test_探测本地兼容端点支持自动补全v1与鉴权校验(self):
        captured_auth: list[str] = []

        class MockHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                return

            def do_GET(self):
                captured_auth.append(self.headers.get("Authorization", ""))
                if self.path == "/v1/models":
                    if self.headers.get("Authorization") != "Bearer good-token":
                        self.send_response(401)
                        self.end_headers()
                        self.wfile.write(b'{"error":"unauthorized"}')
                        return
                    body = json.dumps(
                        {"data": [{"id": "vision-b"}, {"id": "vision-a"}]}
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            result = fetch_models(
                f"http://127.0.0.1:{port}",
                api_key="good-token",
                proxy="",
                timeout=5.0,
            )
            self.assertEqual(result.models, ("vision-a", "vision-b"))
            self.assertEqual(result.effective_base_url, f"http://127.0.0.1:{port}/v1")
            self.assertEqual(result.probe_url, f"http://127.0.0.1:{port}/v1/models")
            self.assertIn("Bearer good-token", captured_auth)

            with self.assertRaisesRegex(RuntimeError, "401"):
                fetch_models(
                    f"http://127.0.0.1:{port}/v1",
                    api_key="wrong-token",
                    proxy="",
                    timeout=5.0,
                )
        finally:
            server.shutdown()
            server.server_close()

    def test_保存共享配置保留其它键值与注释并安全处理代理(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shared = root / ".env.shared"
            inst1 = root / ".env"
            inst2 = root / ".env.b"
            shared.write_text(
                "\n".join(
                    [
                        "# 保留注释",
                        "MODEL_ID=old-model",
                        "BASE_URL=https://old.example.com/v1",
                        "# HTTPS_PROXY=http://127.0.0.1:7897",
                        "LOCAL_LLM_API_KEY=old-key",
                        "REASONING_EFFORT=low",
                        "MAX_STEPS=260",
                        "FORCE_ALL_DAILY_TASKS=true",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            inst1.write_text(
                "SHARED_ENV_FILE=.env.shared\nANDROID_DEVICE=auto\nSTATE_PATH=.s1.json\n",
                encoding="utf-8",
            )
            inst2.write_text(
                "SHARED_ENV_FILE=.env.shared\nANDROID_DEVICE=emulator-5556\nSTATE_PATH=.s2.json\n",
                encoding="utf-8",
            )

            save_shared_model_settings(
                shared,
                base_url="https://new.example.com/v1/",
                model_id="gpt-6-luna",
                reasoning_effort="xhigh",
                api_key="new-key",
                proxy="http://127.0.0.1:7897",
            )
            loaded = load_shared_model_settings(
                shared, instance_paths=(inst1, inst2)
            )
            self.assertEqual(loaded.base_url, "https://new.example.com/v1")
            self.assertEqual(loaded.model_id, "gpt-6-luna")
            self.assertEqual(loaded.reasoning_effort, "xhigh")
            self.assertEqual(loaded.api_key, "new-key")
            self.assertEqual(loaded.proxy, "http://127.0.0.1:7897")
            self.assertEqual(loaded.instances[0].android_device, "auto")
            self.assertEqual(loaded.instances[1].android_device, "emulator-5556")

            raw = shared.read_text(encoding="utf-8")
            self.assertIn("# 保留注释", raw)
            self.assertIn("MAX_STEPS=260", raw)
            self.assertIn("FORCE_ALL_DAILY_TASKS=true", raw)

            # 清空代理时转为注释，不丢失位置
            save_shared_model_settings(
                shared,
                base_url="https://new.example.com/v1",
                model_id="gpt-6-luna",
                reasoning_effort="medium",
                api_key="new-key",
                proxy="",
            )
            loaded2 = load_shared_model_settings(shared, instance_paths=(inst1, inst2))
            self.assertEqual(loaded2.proxy, "")
            self.assertEqual(loaded2.reasoning_effort, "medium")

            with self.assertRaises(ValueError):
                save_shared_model_settings(
                    shared,
                    base_url="https://new.example.com/v1",
                    model_id="gpt-6-luna",
                    reasoning_effort="bad-level",
                )


if __name__ == "__main__":
    unittest.main()
