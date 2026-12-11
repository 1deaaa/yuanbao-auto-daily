#!/home/aidea/miniconda3/bin/python3
"""元宝双实例共享模型配置 GUI（CustomTkinter）。"""

from __future__ import annotations

import argparse
from pathlib import Path
import queue
import re
import sys
import threading

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import customtkinter as ctk
except Exception as exc:  # pragma: no cover - 仅在缺少 GUI 依赖的环境中兜底提示
    print(
        f"无法启动配置界面：当前 Python（{sys.executable}）缺少 tkinter/customtkinter（{type(exc).__name__}）。\n"
        f"请改用：/home/aidea/miniconda3/bin/python3 {Path(__file__).name}",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

from yuanbao_daily.model_config import (  # noqa: E402
    DEFAULT_INSTANCE_ENV_PATHS,
    DEFAULT_SHARED_ENV_PATH,
    REASONING_EFFORT_CHOICES,
    ModelProbeResult,
    SharedModelSettings,
    fetch_models,
    load_shared_model_settings,
    normalize_base_url,
    save_shared_model_settings,
)

_URL_READY_RE = re.compile(r"^https?://[A-Za-z0-9._-]+(?::\d+)?(?:/.*)?$")
_UI_FONT_FAMILY = "Microsoft YaHei"


class ModelConfigApp(ctk.CTk):
    """编辑 .env.shared 通用模型配置并自动探测模型列表的简易界面。"""

    def __init__(
        self,
        shared_path: Path = DEFAULT_SHARED_ENV_PATH,
        *,
        auto_probe_on_open: bool = True,
    ) -> None:
        super().__init__()
        self.shared_path = shared_path
        self.settings: SharedModelSettings = load_shared_model_settings(
            shared_path,
            instance_paths=DEFAULT_INSTANCE_ENV_PATHS,
        )

        self._probe_seq = 0
        self._debounce_job: str | None = None
        self._poll_job: str | None = None
        self._probe_queue: queue.SimpleQueue[
            tuple[int, str, ModelProbeResult | None, str | None]
        ] = queue.SimpleQueue()
        self._suppress_url_trace = False
        self._last_probed_signature: tuple[str, str, str] | None = None
        self._probed_models: list[str] = []
        self._model_buttons: list[tuple[str, ctk.CTkButton]] = []
        self._key_visible = False

        self.title("元宝双实例共享模型配置")
        self.geometry("700x710")
        self.minsize(620, 620)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        self._font_title = ctk.CTkFont(family=_UI_FONT_FAMILY, size=18, weight="bold")
        self._font_label = ctk.CTkFont(family=_UI_FONT_FAMILY, size=13, weight="bold")
        self._font_body = ctk.CTkFont(family=_UI_FONT_FAMILY, size=12)
        self._font_small = ctk.CTkFont(family=_UI_FONT_FAMILY, size=11)

        self.base_url_var = ctk.StringVar(value=self.settings.base_url)
        self.api_key_var = ctk.StringVar(value=self.settings.api_key)
        self.proxy_var = ctk.StringVar(value=self.settings.proxy)
        self.model_var = ctk.StringVar(value=self.settings.model_id)
        self.effort_var = ctk.StringVar(value=self.settings.reasoning_effort)
        self.filter_var = ctk.StringVar(value="")
        self.auto_probe_var = ctk.BooleanVar(value=True)

        self._build_header()
        self._build_endpoint_card()
        self._build_model_and_reasoning_card()
        self._build_footer()

        self.bind("<Control-s>", lambda _event: self._save_config())
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.filter_var.trace_add("write", lambda *_args: self._refresh_model_buttons())
        self.model_var.trace_add("write", lambda *_args: self._highlight_selected_model())
        self.base_url_var.trace_add("write", lambda *_args: self._schedule_debounced_probe())

        self._poll_job = self.after(50, self._poll_probe_queue)
        if auto_probe_on_open and self.base_url_var.get().strip():
            self.after(150, lambda: self.trigger_probe(force=True))

    def _build_header(self) -> None:
        header = ctk.CTkFrame(self, corner_radius=10)
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 8))
        header.columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text="元宝双实例共享模型配置",
            font=self._font_title,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(10, 2))

        ctk.CTkLabel(
            header,
            text=f"共享配置文件：{self.shared_path}（保存后第一、第二实例同步生效）",
            font=self._font_body,
            text_color=("gray30", "gray75"),
            anchor="w",
        ).grid(row=1, column=0, sticky="w", padx=14, pady=(0, 6))

        summary_parts: list[str] = []
        for item in self.settings.instances:
            state_flag = "已关联" if item.shared_env_file else ("存在但未关联" if item.exists else "未创建")
            summary_parts.append(
                f"{item.label} ({item.env_path.name}): 设备={item.android_device} | 状态={item.state_path} | {state_flag}"
            )
        ctk.CTkLabel(
            header,
            text="\n".join(summary_parts),
            font=self._font_small,
            text_color=("gray35", "gray70"),
            justify="left",
            anchor="w",
        ).grid(row=2, column=0, sticky="w", padx=14, pady=(0, 10))

    def _build_endpoint_card(self) -> None:
        card = ctk.CTkFrame(self, corner_radius=10)
        card.grid(row=1, column=0, sticky="ew", padx=16, pady=6)
        card.columnconfigure(1, weight=1)

        ctk.CTkLabel(card, text="Base URL", font=self._font_label, width=92, anchor="w").grid(
            row=0, column=0, sticky="w", padx=(14, 8), pady=(12, 6)
        )
        self.base_url_entry = ctk.CTkEntry(
            card,
            textvariable=self.base_url_var,
            placeholder_text="https://example.com/v1",
            font=self._font_body,
        )
        self.base_url_entry.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=(12, 6))
        self.base_url_entry.bind("<Return>", lambda _e: self.trigger_probe(force=True))
        self.base_url_entry.bind("<FocusOut>", lambda _e: self._on_base_url_focus_out())

        self.probe_btn = ctk.CTkButton(
            card,
            text="探测模型",
            width=96,
            font=self._font_body,
            command=lambda: self.trigger_probe(force=True),
        )
        self.probe_btn.grid(row=0, column=2, padx=(0, 14), pady=(12, 6))

        ctk.CTkLabel(card, text="API Key", font=self._font_label, width=92, anchor="w").grid(
            row=1, column=0, sticky="w", padx=(14, 8), pady=6
        )
        self.api_key_entry = ctk.CTkEntry(
            card,
            textvariable=self.api_key_var,
            show="•",
            placeholder_text="输入接口密钥（LOCAL_LLM_API_KEY）",
            font=self._font_body,
        )
        self.api_key_entry.grid(row=1, column=1, sticky="ew", padx=(0, 8), pady=6)

        self.toggle_key_btn = ctk.CTkButton(
            card,
            text="显示",
            width=96,
            fg_color=("gray70", "gray30"),
            hover_color=("gray60", "gray40"),
            text_color=("black", "white"),
            font=self._font_body,
            command=self._toggle_api_key_visibility,
        )
        self.toggle_key_btn.grid(row=1, column=2, padx=(0, 14), pady=6)

        ctk.CTkLabel(card, text="HTTPS 代理", font=self._font_label, width=92, anchor="w").grid(
            row=2, column=0, sticky="w", padx=(14, 8), pady=(6, 10)
        )
        self.proxy_entry = ctk.CTkEntry(
            card,
            textvariable=self.proxy_var,
            placeholder_text="可选，如 http://127.0.0.1:7897（留空表示直连）",
            font=self._font_body,
        )
        self.proxy_entry.grid(row=2, column=1, sticky="ew", padx=(0, 8), pady=(6, 10))

        ctk.CTkCheckBox(
            card,
            text="自动探测",
            variable=self.auto_probe_var,
            font=self._font_small,
            width=96,
        ).grid(row=2, column=2, sticky="w", padx=(0, 14), pady=(6, 10))

    def _build_model_and_reasoning_card(self) -> None:
        card = ctk.CTkFrame(self, corner_radius=10)
        card.grid(row=2, column=0, sticky="nsew", padx=16, pady=6)
        card.columnconfigure(1, weight=1)
        card.rowconfigure(2, weight=1)

        ctk.CTkLabel(card, text="当前模型", font=self._font_label, width=92, anchor="w").grid(
            row=0, column=0, sticky="w", padx=(14, 8), pady=(12, 6)
        )
        initial_values = [self.settings.model_id] if self.settings.model_id else []
        self.model_combo = ctk.CTkComboBox(
            card,
            variable=self.model_var,
            values=initial_values,
            font=self._font_body,
            dropdown_font=self._font_body,
        )
        self.model_combo.grid(row=0, column=1, columnspan=2, sticky="ew", padx=(0, 14), pady=(12, 6))

        ctk.CTkLabel(card, text="候选列表", font=self._font_label, width=92, anchor="w").grid(
            row=1, column=0, sticky="w", padx=(14, 8), pady=4
        )
        self.filter_entry = ctk.CTkEntry(
            card,
            textvariable=self.filter_var,
            placeholder_text="按关键字过滤下方探测到的模型...",
            font=self._font_body,
        )
        self.filter_entry.grid(row=1, column=1, sticky="ew", padx=(0, 8), pady=4)

        self.probe_count_label = ctk.CTkLabel(
            card,
            text="尚未探测",
            font=self._font_small,
            text_color=("gray35", "gray70"),
            width=96,
            anchor="e",
        )
        self.probe_count_label.grid(row=1, column=2, sticky="e", padx=(0, 14), pady=4)

        self.model_list_frame = ctk.CTkScrollableFrame(card, height=160, corner_radius=8)
        self.model_list_frame.grid(row=2, column=0, columnspan=3, sticky="nsew", padx=14, pady=(4, 10))
        self.model_list_frame.columnconfigure(0, weight=1)

        ctk.CTkLabel(card, text="推理强度", font=self._font_label, width=92, anchor="w").grid(
            row=3, column=0, sticky="w", padx=(14, 8), pady=(4, 4)
        )
        self.effort_selector = ctk.CTkSegmentedButton(
            card,
            values=list(REASONING_EFFORT_CHOICES),
            variable=self.effort_var,
            font=self._font_body,
        )
        self.effort_selector.grid(row=3, column=1, columnspan=2, sticky="ew", padx=(0, 14), pady=(4, 4))

        ctk.CTkLabel(
            card,
            text="说明：推理强度从 none（不推理）到 max（最高强度），与主程序校验范围一致；默认常用 xhigh。",
            font=self._font_small,
            text_color=("gray35", "gray70"),
            anchor="w",
        ).grid(row=4, column=1, columnspan=2, sticky="w", padx=(0, 14), pady=(0, 12))

    def _build_footer(self) -> None:
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=3, column=0, sticky="ew", padx=16, pady=(4, 14))
        footer.columnconfigure(0, weight=1)

        self.status_label = ctk.CTkLabel(
            footer,
            text="就绪：可修改 Base URL 自动探测模型，完成后点击“保存配置”。",
            font=self._font_body,
            text_color=("gray25", "gray80"),
            anchor="w",
            wraplength=420,
            justify="left",
        )
        self.status_label.grid(row=0, column=0, sticky="w", padx=(2, 10))

        btn_bar = ctk.CTkFrame(footer, fg_color="transparent")
        btn_bar.grid(row=0, column=1, sticky="e")

        self.save_btn = ctk.CTkButton(
            btn_bar,
            text="保存共享配置",
            width=120,
            fg_color="#1f8b4c",
            hover_color="#18703d",
            font=self._font_label,
            command=self._save_config,
        )
        self.save_btn.pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            btn_bar,
            text="关闭",
            width=76,
            fg_color=("gray70", "gray30"),
            hover_color=("gray60", "gray40"),
            text_color=("black", "white"),
            font=self._font_body,
            command=self._on_close,
        ).pack(side="left")

    def _on_close(self) -> None:
        if self._debounce_job is not None:
            self.after_cancel(self._debounce_job)
            self._debounce_job = None
        if self._poll_job is not None:
            self.after_cancel(self._poll_job)
            self._poll_job = None
        self.destroy()

    def _poll_probe_queue(self) -> None:
        if not self.winfo_exists():
            return
        while True:
            try:
                seq, req_url, result, err = self._probe_queue.get_nowait()
            except queue.Empty:
                break
            if err is not None:
                self._on_probe_failed(seq, err)
            elif result is not None:
                self._on_probe_succeeded(seq, req_url, result)
        self._poll_job = self.after(50, self._poll_probe_queue)

    def _set_status(self, message: str, *, level: str = "info") -> None:
        colors = {
            "info": ("gray25", "gray80"),
            "ok": ("#156f3b", "#4cd984"),
            "warn": ("#b25e09", "#f5a642"),
            "error": ("#b42318", "#ff6b6b"),
        }
        self.status_label.configure(text=message, text_color=colors.get(level, colors["info"]))

    def _toggle_api_key_visibility(self) -> None:
        self._key_visible = not self._key_visible
        self.api_key_entry.configure(show="" if self._key_visible else "•")
        self.toggle_key_btn.configure(text="隐藏" if self._key_visible else "显示")

    def _schedule_debounced_probe(self) -> None:
        if self._suppress_url_trace:
            return
        if self._debounce_job is not None:
            self.after_cancel(self._debounce_job)
            self._debounce_job = None
        if not self.auto_probe_var.get():
            return
        candidate = self.base_url_var.get().strip()
        if not _URL_READY_RE.match(candidate):
            return
        self._debounce_job = self.after(900, lambda: self.trigger_probe(force=False))

    def _on_base_url_focus_out(self) -> None:
        if not self.auto_probe_var.get():
            return
        candidate = self.base_url_var.get().strip()
        if _URL_READY_RE.match(candidate):
            self.trigger_probe(force=False)

    def trigger_probe(self, *, force: bool = False) -> None:
        """在后台线程探测模型列表，避免阻塞界面事件循环。"""
        if self._debounce_job is not None:
            self.after_cancel(self._debounce_job)
            self._debounce_job = None

        raw_url = self.base_url_var.get().strip()
        api_key = self.api_key_var.get().strip()
        proxy = self.proxy_var.get().strip()

        try:
            normalized_url = normalize_base_url(raw_url)
        except ValueError as exc:
            if force:
                self._set_status(f"无法探测：{exc}", level="error")
            return

        signature = (normalized_url, api_key, proxy)
        if not force and signature == self._last_probed_signature:
            return

        self._last_probed_signature = signature
        self._probe_seq += 1
        seq = self._probe_seq

        self.probe_btn.configure(state="disabled", text="探测中...")
        self._set_status(f"正在探测模型列表：{normalized_url} ...", level="info")

        def worker() -> None:
            try:
                result = fetch_models(
                    normalized_url,
                    api_key=api_key,
                    proxy=proxy,
                    timeout=15.0,
                )
            except Exception as exc:
                self._probe_queue.put((seq, normalized_url, None, str(exc)))
                return
            self._probe_queue.put((seq, normalized_url, result, None))

        threading.Thread(target=worker, daemon=True).start()

    def _on_probe_succeeded(
        self,
        seq: int,
        requested_base_url: str,
        result: ModelProbeResult,
    ) -> None:
        if not self.winfo_exists() or seq != self._probe_seq:
            return
        self.probe_btn.configure(state="normal", text="探测模型")

        models = list(result.models)
        self._probed_models = models
        self.probe_count_label.configure(text=f"共 {len(models)} 个")

        auto_completed_v1 = result.effective_base_url != requested_base_url
        if auto_completed_v1:
            self._suppress_url_trace = True
            try:
                self.base_url_var.set(result.effective_base_url)
            finally:
                self._suppress_url_trace = False
            self._last_probed_signature = (
                result.effective_base_url,
                self.api_key_var.get().strip(),
                self.proxy_var.get().strip(),
            )

        current_model = self.model_var.get().strip()
        combo_values = list(models)
        if current_model and current_model not in models:
            combo_values.insert(0, current_model)
        self.model_combo.configure(values=combo_values)

        if not current_model and models:
            self.model_var.set(models[0])
            current_model = models[0]

        self._refresh_model_buttons()

        suffix = f"（已自动补全为 {result.effective_base_url}）" if auto_completed_v1 else ""
        if current_model in models:
            self._set_status(
                f"探测成功：共 {len(models)} 个模型，当前已选中 {current_model}{suffix}",
                level="ok",
            )
        else:
            self._set_status(
                f"探测成功：共 {len(models)} 个模型；原模型 {current_model or '(空)'} 不在返回列表中，请点选目标模型{suffix}",
                level="warn",
            )

    def _on_probe_failed(self, seq: int, error_message: str) -> None:
        if not self.winfo_exists() or seq != self._probe_seq:
            return
        self.probe_btn.configure(state="normal", text="探测模型")
        self.probe_count_label.configure(text="探测失败")
        self._set_status(f"模型探测失败：{error_message}", level="error")

    def _select_model(self, model_id: str) -> None:
        self.model_var.set(model_id)
        self._set_status(f"已选中模型：{model_id}（记得点击“保存共享配置”生效）", level="info")

    def _refresh_model_buttons(self) -> None:
        for _mid, button in self._model_buttons:
            button.destroy()
        self._model_buttons.clear()

        keyword = self.filter_var.get().strip().lower()
        filtered = [m for m in self._probed_models if not keyword or keyword in m.lower()]

        if not filtered:
            placeholder = (
                "暂无匹配筛选关键词的模型"
                if self._probed_models
                else "点击“探测模型”或在 Base URL 中回车以获取可用模型列表"
            )
            empty_label = ctk.CTkButton(
                self.model_list_frame,
                text=placeholder,
                state="disabled",
                fg_color="transparent",
                text_color=("gray45", "gray65"),
                anchor="w",
                font=self._font_small,
            )
            empty_label.grid(row=0, column=0, sticky="ew", padx=4, pady=4)
            self._model_buttons.append(("", empty_label))
            return

        for idx, model_id in enumerate(filtered):
            btn = ctk.CTkButton(
                self.model_list_frame,
                text=model_id,
                anchor="w",
                height=30,
                font=self._font_body,
                command=lambda mid=model_id: self._select_model(mid),
            )
            btn.grid(row=idx, column=0, sticky="ew", padx=4, pady=2)
            self._model_buttons.append((model_id, btn))

        self._highlight_selected_model()

    def _highlight_selected_model(self) -> None:
        selected = self.model_var.get().strip()
        for model_id, btn in self._model_buttons:
            if not model_id:
                continue
            if model_id == selected:
                btn.configure(
                    fg_color=("#1f6aa5", "#1f6aa5"),
                    hover_color=("#185685", "#185685"),
                    text_color="white",
                )
            else:
                btn.configure(
                    fg_color=("gray88", "gray22"),
                    hover_color=("gray78", "gray30"),
                    text_color=("gray10", "gray92"),
                )

    def _save_config(self) -> None:
        api_key = self.api_key_var.get().strip()
        if not api_key:
            self._set_status("保存失败：API Key 不能为空。", level="error")
            return
        try:
            clean_url = normalize_base_url(self.base_url_var.get())
            saved_path = save_shared_model_settings(
                self.shared_path,
                base_url=clean_url,
                model_id=self.model_var.get(),
                reasoning_effort=self.effort_var.get(),
                api_key=api_key,
                proxy=self.proxy_var.get(),
            )
        except Exception as exc:
            self._set_status(f"保存失败：{exc}", level="error")
            return

        self.base_url_var.set(clean_url)
        self._set_status(
            f"已保存到 {saved_path.name}：模型={self.model_var.get().strip()}，推理={self.effort_var.get()}（双实例共用生效）",
            level="ok",
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="元宝双实例共享模型配置 GUI")
    parser.add_argument(
        "--shared-env",
        type=Path,
        default=DEFAULT_SHARED_ENV_PATH,
        help="共享配置文件路径，默认 .env.shared",
    )
    parser.add_argument(
        "--no-auto-probe",
        action="store_true",
        help="启动时不自动请求 Base URL 的模型列表",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    ctk.set_appearance_mode("System")
    ctk.set_default_color_theme("blue")
    app = ModelConfigApp(
        shared_path=args.shared_env,
        auto_probe_on_open=not args.no_auto_probe,
    )
    app.mainloop()
    return 0


if __name__ == "__main__":  # pragma: no cover - GUI 入口
    raise SystemExit(main())
