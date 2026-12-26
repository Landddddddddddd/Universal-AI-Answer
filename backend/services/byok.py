"""BYOK（用户自带 API Key）云端路线的可验证探测。

诚实的边界说明：
- 真实整卷验收必须在用户填入可用 Key 后，走 /speed/verify（与本地路线同一套判据）。
- 本模块只做「端点可达性 + 单次延迟」探测，并据此给出**外推预计**，明确标注不是实测。
- 无 Key 时可用 tools/mock_byok.py 起一个本地 OpenAI 兼容端点验证整条链路，
  但 mock 不产生真实答案，其正确率与吞吐数据不具备评测意义。
"""
from __future__ import annotations

import math
import time
from typing import Any

import httpx

from config import Config
from services.prompt import build_messages

MOCK_HINT = {
    "how_to_verify_without_key": [
        "在 backend/ 目录运行：python tools/mock_byok.py",
        "POST /config 设为 provider=byok, byok_base_url=http://127.0.0.1:8765/v1, byok_api_key=test, byok_model=mock-model",
        "调用 /speed/byok/probe 与 /answer 验证配置切换、鉴权头、max_tokens 与请求格式",
        "验证完 POST /config 设 provider=ollama 切回本地",
    ],
    "caveat": "mock 端点只回格式正确但内容占位的答案，正确率与吞吐数据无意义，仅用于链路验证。",
}


def _sample_questions(n: int = 2) -> list[dict]:
    return [
        {"question_id": "probe1", "type": "single_choice",
         "stem": "水的化学式是？",
         "options": [{"option_id": "A", "label": "CO2"},
                     {"option_id": "B", "label": "H2O"}]},
        {"question_id": "probe2", "type": "fill_blank",
         "stem": "中国的首都是____。", "options": []},
    ][:n]


async def probe(cfg: Config, volume: int | None = None) -> dict:
    """探测 BYOK 端点；返回配置状态、单次延迟与外推预计（非实测）。"""
    v = int(volume or cfg.volume_questions)
    configured = bool(cfg.byok_base_url and cfg.byok_api_key and cfg.byok_model)
    base = {
        "route": "byok（自带 API Key 云端模型）",
        "configured": configured,
        "base_url": cfg.byok_base_url or "(未设置)",
        "model": cfg.byok_model or "(未设置)",
        "api_key_configured": bool(cfg.byok_api_key),
        "volume_questions": v,
        "target_seconds": cfg.target_seconds,
        "mock_hint": MOCK_HINT,
        "permission_notice": "题目文本、选项与画像会发送到你填写的外部端点；API Key 仅存本机后端配置，不进前端代码。",
    }
    if not configured:
        base.update({
            "ok": False,
            "reason": "BYOK 未完整配置（需要 byok_base_url / byok_api_key / byok_model）",
            "next_step": "填入真实端点与 Key 后重新探测；或无 Key 时按 mock_hint 验证链路。",
        })
        return base

    url = f"{cfg.byok_base_url.rstrip('/')}/chat/completions"
    headers = {"Content-Type": "application/json",
               "Authorization": f"Bearer {cfg.byok_api_key}"}
    payload = {
        "model": cfg.byok_model,
        "messages": build_messages(_sample_questions(2), "exam", {},
                                   compact=cfg.compact_prompt),
        "temperature": cfg.temperature,
        "stream": False,
        "max_tokens": max(64, 2 * 32 + 48),
    }

    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(url, json=payload, headers=headers,
                                     timeout=min(cfg.request_timeout, 60.0))
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            if resp.status_code != 200:
                return {**base, "ok": False,
                        "reason": f"端点返回 HTTP {resp.status_code}",
                        "body_preview": resp.text[:300], "latency_ms": latency_ms}
            data = resp.json()
    except Exception as e:
        return {**base, "ok": False,
                "reason": f"{type(e).__name__}: {e}",
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}

    # 响应格式校验
    shape_ok = True
    shape_note = ""
    try:
        content = data["choices"][0]["message"]["content"]
    except Exception:
        shape_ok = False
        content = ""
        shape_note = "响应缺少 choices[0].message.content，可能不是 OpenAI 兼容端点"

    chunks = math.ceil(v / max(1, cfg.chunk_size))
    waves = math.ceil(chunks / max(1, cfg.concurrency))
    est_s = round(waves * latency_ms / 1000.0, 2)
    est_qpm = round(v / (est_s / 60.0), 1) if est_s else 0

    return {
        **base,
        "ok": True,
        "shape_ok": shape_ok,
        "shape_note": shape_note,
        "sample_latency_ms": latency_ms,
        "response_preview": str(content)[:200],
        "extrapolation": {
            "chunks": chunks, "waves": waves,
            "estimated_seconds": est_s,
            "estimated_questions_per_min": est_qpm,
            "would_meet_target": est_s <= cfg.target_seconds,
            "method": "块数 = ceil(题量/chunk_size)；轮数 = ceil(块数/concurrency)；预计用时 = 轮数 × 单次延迟",
            "DISCLAIMER": "这是外推，不是整卷实测。真实端点受速率限制(RPM/TPM)、排队、长题目输出影响，"
                          "务必在填入真实 Key 后用 /speed/verify 跑 60 题整卷验收。",
        },
    }
