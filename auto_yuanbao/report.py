"""单轮可视化 HTML 轨迹回放报告（借鉴 Midscene 可观测体验，零外部依赖）。"""

from __future__ import annotations

import base64
import html
import io
import json
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw

from .models import StepRecord, UsageSummary


def _annotate_jpeg(jpeg_bytes: bytes, markers: list[tuple[int, int, str]]) -> str:
    """在截图副本上绘制红色点击落点并返回 base64 字符串。"""
    if not markers:
        return base64.b64encode(jpeg_bytes).decode("ascii")
    try:
        with Image.open(io.BytesIO(jpeg_bytes)) as opened:
            canvas = opened.convert("RGB")
        draw = ImageDraw.Draw(canvas)
        w, h = canvas.size
        for idx, (raw_x, raw_y, _label) in enumerate(markers, start=1):
            x = max(0, min(w - 1, int(raw_x)))
            y = max(0, min(h - 1, int(raw_y)))
            r = 12
            draw.ellipse((x - r, y - r, x + r, y + r), outline=(255, 255, 255), width=5)
            draw.ellipse((x - r, y - r, x + r, y + r), outline=(230, 30, 30), width=3)
            draw.line((x - 18, y, x + 18, y), fill=(230, 30, 30), width=2)
            draw.line((x, y - 18, x, y + 18), fill=(230, 30, 30), width=2)
            draw.text((min(w - 20, x + 14), max(0, y - 14)), str(idx), fill=(255, 60, 60))
        buf = io.BytesIO()
        canvas.save(buf, format="JPEG", quality=75)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except OSError:
        return base64.b64encode(jpeg_bytes).decode("ascii")


def write_html_report(
    report_dir: Path,
    *,
    instance_name: str,
    status: str,
    summary_text: str,
    usage: UsageSummary,
    steps: list[StepRecord],
    started_at: datetime,
    elapsed_s: float,
) -> Path:
    """生成独立的单文件 HTML 回放报告，便于 10 秒内定位任何异常或成本热点。"""
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = started_at.strftime("%Y%m%d_%H%M%S")
    path = report_dir / f"{instance_name}_{stamp}.html"

    cards_html: list[str] = []
    for rec in steps:
        img_b64 = _annotate_jpeg(rec.jpeg_bytes, rec.markers)
        args_pretty = html.escape(json.dumps(rec.tool_args, ensure_ascii=False, indent=2))
        badge_cls = "ok" if rec.ok else "fail"
        hit_pct = (
            f"{rec.usage.cached_tokens * 100 / rec.usage.prompt_tokens:.0f}%"
            if rec.usage.prompt_tokens > 0
            else "0%"
        )
        cards_html.append(
            f"""
            <div class="card">
              <div class="card-head">
                <span class="step">Step #{rec.step}</span>
                <span class="phase">{html.escape(rec.phase)}</span>
                <span class="tool">{html.escape(rec.tool_name)}</span>
                <span class="badge {badge_cls}">{'OK' if rec.ok else 'FAIL'}</span>
                <span class="meta">耗时 {rec.elapsed_s:.1f}s | 成本 {rec.usage.cost_units:.0f} | 命中 {hit_pct} | 输出 {rec.usage.completion_tokens}</span>
              </div>
              <div class="card-body">
                <div class="shot">
                  <img src="data:image/jpeg;base64,{img_b64}" alt="step {rec.step}" />
                </div>
                <div class="detail">
                  <p><strong>前台包名：</strong><code>{html.escape(rec.foreground_package or '未知')}</code></p>
                  <p><strong>返回结果：</strong>{html.escape(rec.message)}</p>
                  <pre>{args_pretty}</pre>
                </div>
              </div>
            </div>
            """
        )

    hit_rate = f"{usage.cache_hit_rate * 100:.1f}%"
    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>auto-yuanbao 回放 - {html.escape(instance_name)} ({stamp})</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 20px; background: #111827; color: #e5e7eb; }}
  .summary {{ background: #1f2937; padding: 16px 20px; border-radius: 10px; margin-bottom: 20px; }}
  .summary h1 {{ margin: 0 0 8px 0; font-size: 20px; }}
  .kpis {{ display: flex; flex-wrap: wrap; gap: 16px; margin-top: 10px; font-size: 14px; color: #9ca3af; }}
  .kpis strong {{ color: #f9fafb; }}
  .card {{ background: #1f2937; border-radius: 10px; margin-bottom: 16px; overflow: hidden; border: 1px solid #374151; }}
  .card-head {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; padding: 10px 14px; background: #0f172a; font-size: 13px; }}
  .step {{ font-weight: 700; color: #60a5fa; }}
  .phase {{ background: #374151; padding: 2px 8px; border-radius: 4px; }}
  .tool {{ color: #fbbf24; font-family: monospace; }}
  .badge.ok {{ background: #065f46; color: #a7f3d0; padding: 2px 8px; border-radius: 4px; }}
  .badge.fail {{ background: #7f1d1d; color: #fecaca; padding: 2px 8px; border-radius: 4px; }}
  .meta {{ margin-left: auto; color: #9ca3af; }}
  .card-body {{ display: flex; gap: 16px; padding: 14px; flex-wrap: wrap; }}
  .shot img {{ max-width: 260px; border-radius: 6px; border: 1px solid #4b5563; }}
  .detail {{ flex: 1; min-width: 280px; }}
  pre {{ background: #0f172a; padding: 10px; border-radius: 6px; overflow-x: auto; font-size: 12px; }}
</style>
</head>
<body>
  <div class="summary">
    <h1>auto-yuanbao 执行回放：{html.escape(instance_name)}（{html.escape(status)}）</h1>
    <div>{html.escape(summary_text)}</div>
    <div class="kpis">
      <span>总步数：<strong>{len(steps)}</strong></span>
      <span>VLM 请求：<strong>{usage.requests}</strong></span>
      <span>总耗时：<strong>{elapsed_s:.1f}s</strong></span>
      <span>总成本单位：<strong>{usage.cost_units:.0f}</strong></span>
      <span>缓存命中率：<strong>{hit_rate}</strong></span>
      <span>未命中输入：<strong>{usage.uncached_tokens}</strong></span>
      <span>命中输入：<strong>{usage.cached_tokens}</strong></span>
      <span>输出 token：<strong>{usage.completion_tokens}</strong></span>
    </div>
  </div>
  {''.join(cards_html)}
</body>
</html>
"""
    path.write_text(doc, encoding="utf-8")
    return path
