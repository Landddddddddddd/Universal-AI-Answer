"""AI 服务层：统一封装两种模型来源，实现整卷一次提交 + 并发推理。

设计要点：
- 全项目唯一的网络出口就是模型推理端点；没有任何搜索/题库/检索调用。
- answer_batch：把整卷按 chunk_size 切块，用 asyncio.Semaphore 并发请求，最后按 question_id 归位合并。
- 结构化输出做了容错解析（去 Markdown 包裹、截取首个 JSON 对象、字段补全）。
"""
from __future__ import annotations

import ast
import asyncio
import json
import re
import time
from typing import Any

import httpx

from config import Config
from services.prompt import build_messages


def _extract_json(text: str) -> dict | None:
    """从模型输出里稳健地提取 JSON 对象。"""
    if not text:
        return None
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    # 退回：截取首个 { 到最后一个 }
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(cleaned[start:end + 1])
        except json.JSONDecodeError:
            return None
    return None


def _find_answer_items(parsed: Any) -> list[dict]:
    """从模型输出里稳健地找出答案条目列表。

    小参数模型常会模仿输入结构，把外层键写成 "questions" / "results" /
    "data"，或直接输出数组。这里递归查找任何「含 question_id 的字典列表」。
    """
    found: list[dict] = []
    if isinstance(parsed, list):
        if any(isinstance(x, dict) and "question_id" in x for x in parsed):
            return [x for x in parsed if isinstance(x, dict)]
        for x in parsed:
            found.extend(_find_answer_items(x))
    elif isinstance(parsed, dict):
        vals = [v for v in parsed.values() if isinstance(v, list)]
        for v in vals:
            if any(isinstance(x, dict) and "question_id" in x for x in v):
                return [x for x in v if isinstance(x, dict)]
        for v in parsed.values():
            found.extend(_find_answer_items(v))
    return found


def _normalize_answers(parsed: dict | None, questions: list[dict]) -> list[dict]:
    """把模型输出规范化，并为缺失题目补占位（保证答案与题目一一对应）。"""
    by_id: dict[str, dict] = {}
    for a in _find_answer_items(parsed):
        qid = str(a.get("question_id", ""))
        ans = a.get("answer", a.get("answers", []))
        if isinstance(ans, str):
            ans = [ans]
        if not isinstance(ans, list):
            ans = [str(ans)]
        by_id[qid] = {
            "answer": [str(x) for x in ans],
            "confidence": float(a.get("confidence", 0.5) or 0.5),
            "explanation": str(a.get("explanation", "")),
        }

    result = []
    for q in questions:
        qid = str(q.get("question_id"))
        got = by_id.get(qid)
        if got:
            result.append({"question_id": qid, **got, "status": "ok"})
        else:
            result.append({
                "question_id": qid,
                "answer": [],
                "confidence": 0.0,
                "explanation": "模型未返回该题答案",
                "status": "missing",
            })
    return result


def _expand_answer(x: Any) -> list[str]:
    """把紧凑格式里的答案元素展开成字符串列表。

    3B 模型在 tuple 格式下会混用两种写法：
      单选 -> ["q13","D"]                 （扁平字符串）
      多选/判断 -> ["q32",["A","D"]]     （嵌套数组，保留 answer 是数组的直觉）
    早期版本直接 str(x) 会把 ["A","D"] 变成 "['A', 'D']" 一个字符串，
    导致判分全部不命中（实测整卷正确率虚低到 75%）。这里递归展开，
    并对 "['A', 'D']" 这类字符串字面量做 ast.literal_eval 兜底。
    """
    if isinstance(x, (list, tuple)):
        out: list[str] = []
        for y in x:
            out.extend(_expand_answer(y))
        return out
    s = str(x).strip()
    if s.startswith("[") and s.endswith("]"):
        try:
            v = ast.literal_eval(s)
            if isinstance(v, (list, tuple)):
                out = []
                for y in v:
                    out.extend(_expand_answer(y))
                return out
        except (ValueError, SyntaxError):
            pass
    return [s]


def _answers_from(parsed: Any, questions: list[dict]) -> list[dict]:
    """兼容两种输出结构：标准 {"answers":[{question_id,answer}]} 与极速
    紧凑 {"a":[["q1","B"],["q2","A","C"]]}。后者省去键名，decode token 少 59%。

    紧凑结构先转成标准对象再交给 _normalize_answers；若模型没按紧凑格式输出，
    自动回退到原解析，保证向后兼容、不会因为格式切换导致整卷丢答案。
    """
    if isinstance(parsed, dict) and isinstance(parsed.get("a"), list):
        items = []
        for row in parsed["a"]:
            if isinstance(row, list) and len(row) >= 2:
                ans: list[str] = []
                for x in row[1:]:
                    ans.extend(_expand_answer(x))
                items.append({"question_id": str(row[0]), "answer": ans})
        if items:
            return _normalize_answers({"answers": items}, questions)
    return _normalize_answers(parsed, questions)


def _use_native(cfg: Config) -> bool:
    """本地 Ollama 走原生 /api/chat，才能传 options（num_predict/num_ctx）与 format=json。
    BYOK 仍走标准 OpenAI 兼容 /v1/chat/completions。"""
    return cfg.provider == "ollama" and cfg.use_native_api


def _native_base(cfg: Config) -> str:
    return cfg.ollama_base_url.replace("/v1", "").rstrip("/")


def _dynamic_max_tokens(cfg: Config, chunk_len: int) -> int:
    """num_predict / max_tokens 上限。0 表示按题量动态给，避免截断 JSON。
    只是上限而非目标长度，模型遇到 EOS 会自然停止，给宽不影响速度。"""
    if cfg.max_tokens > 0:
        return cfg.max_tokens
    return max(64, chunk_len * 32 + 48)


def _native_options(cfg: Config, chunk_len: int) -> dict:
    opts = {
        "temperature": cfg.temperature,
        "num_predict": _dynamic_max_tokens(cfg, chunk_len),
        "num_ctx": max(512, cfg.num_ctx),
    }
    if cfg.num_batch > 0:
        opts["num_batch"] = cfg.num_batch
    if cfg.num_thread > 0:
        opts["num_thread"] = cfg.num_thread
    return opts


async def _one_chunk(client: httpx.AsyncClient, cfg: Config,
                     chunk: list[dict], mode: str, profile: dict,
                     sem: asyncio.Semaphore) -> tuple[list[dict], str | None]:
    native = _use_native(cfg)
    messages = build_messages(
        chunk, mode, profile, compact=cfg.compact_prompt,
        compact_answer_format=cfg.compact_answer_format,
        short_text=getattr(cfg, "short_text_answer", False),
    )
    if native:
        url = _native_base(cfg) + "/api/chat"
        payload = {
            "model": cfg.model,
            "messages": messages,
            "stream": False,
            "options": _native_options(cfg, len(chunk)),
            "keep_alive": cfg.ollama_keep_alive,
        }
        if cfg.use_json_format:
            payload["format"] = "json"
        headers = {"Content-Type": "application/json"}
    else:
        url = f"{cfg.base_url.rstrip('/')}/chat/completions"
        payload = {
            "model": cfg.model,
            "messages": messages,
            "temperature": cfg.temperature,
            "stream": False,
            "max_tokens": _dynamic_max_tokens(cfg, len(chunk)),
        }
        headers = {"Content-Type": "application/json"}
        if cfg.api_key:
            headers["Authorization"] = f"Bearer {cfg.api_key}"

    async with sem:
        last_err = "unknown"
        for attempt in range(2):  # 首次 + 1 次「同块快速重试」
            try:
                resp = await client.post(
                    url, json=payload, headers=headers, timeout=cfg.request_timeout,
                )
                resp.raise_for_status()
                data = resp.json()
                if native:
                    content = data.get("message", {}).get("content", "")
                else:
                    content = data["choices"][0]["message"]["content"]
                return _answers_from(_extract_json(content), chunk), None
            except (httpx.HTTPStatusError, httpx.TransportError,
                    httpx.TimeoutException) as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                if attempt == 0:
                    # Ollama 偶发 5xx / 网络抖动：立即重试同一块。
                    # 旧逻辑把错误块交给上层「拆半重试」，可能级联成 1+2+4
                    # 个请求，实测把整卷从 113s 拖到 226s。同块重试成功则
                    # 零额外请求，正常路径完全不受影响。
                    continue
                return _answers_from(None, chunk), last_err
            except Exception as exc:  # 解析等非网络错误不做无谓重试
                return _answers_from(None, chunk), f"{type(exc).__name__}: {exc}"
        return _answers_from(None, chunk), last_err


TEXT_TYPES = {"fill_blank", "short_answer"}


def _plan_chunks(questions: list[dict], mode: str, cfg: Config):
    """生成 [(chunk, chunk_cfg), ...]。

    hybrid_answer_format=True（仅测试类）时按题型分流：
      - 单选/多选/判断 -> 紧凑 tuple 格式（decode 快）
      - 填空/简答     -> 标准 compact 格式（正确率高：实测 100% vs 66.7%）
    依据：slim 与 balanced 的分题型正确率互补，见 docs/speed/REPORT.md。
    非 hybrid 时与旧逻辑完全等价，行为零变化。
    """
    if mode == "exam" and getattr(cfg, "hybrid_answer_format", False):
        from dataclasses import replace
        choice_q = [q for q in questions if q.get("type") not in TEXT_TYPES]
        text_q = [q for q in questions if q.get("type") in TEXT_TYPES]
        plans = [(choice_q, replace(cfg, compact_answer_format=True)),
                 (text_q, replace(cfg, compact_answer_format=False))]
    else:
        plans = [(questions, cfg)]
    out = []
    for qs, c in plans:
        size = max(1, c.chunk_size)
        for i in range(0, len(qs), size):
            out.append((qs[i:i + size], c))
    return out


async def answer_batch(questions: list[dict], mode: str, profile: dict,
                       cfg: Config) -> dict:
    """整卷一次提交、并发推理；失败分块自动拆半重试。返回答案 + 计时 + 错误信息。

    本地小模型在多路并发时容易排队超时，因此失败的分块会递归拆成更小的
    单题请求重试（最多 2 层），尽量不让整卷因个别超时而丢答案。
    """
    t0 = time.perf_counter()
    if not questions:
        return {"answers": [], "elapsed_ms": 0, "question_count": 0,
                "chunks": 0, "errors": []}

    work = _plan_chunks(questions, mode, cfg)
    sem = asyncio.Semaphore(max(1, cfg.concurrency))
    errors: list[str] = []
    merged: dict[str, dict] = {}

    async with httpx.AsyncClient() as client:
        pending = work
        for depth in range(3):  # 原始块 → 拆半 → 单题
            if not pending:
                break
            tasks = [
                _one_chunk(client, ccfg, chunk, mode, profile, sem)
                for chunk, ccfg in pending
            ]
            results = await asyncio.gather(*tasks)
            retry: list[tuple[list[dict], Config]] = []
            for (chunk, ccfg), (answers, err) in zip(pending, results):
                if err:
                    errors.append(err)
                    if len(chunk) > 1:
                        mid = len(chunk) // 2
                        retry.append((chunk[:mid], ccfg))
                        retry.append((chunk[mid:], ccfg))
                    continue

                ok_count = 0
                for a in answers:
                    if a.get("status") == "ok":
                        merged[a["question_id"]] = a
                        ok_count += 1
                # 整块无任何有效答案时拆细重试（可能只是提示词过长/超时）
                if ok_count == 0 and len(chunk) > 1:
                    mid = len(chunk) // 2
                    retry.append((chunk[:mid], ccfg))
                    retry.append((chunk[mid:], ccfg))
            pending = retry

    # 按输入顺序归位
    ordered = [merged.get(str(q.get("question_id"))) or {
        "question_id": str(q.get("question_id")), "answer": [],
        "confidence": 0.0, "explanation": "未生成", "status": "missing",
    } for q in questions]

    elapsed = round((time.perf_counter() - t0) * 1000, 1)
    return {
        "answers": ordered,
        "elapsed_ms": elapsed,
        "question_count": len(questions),
        "chunks": len(work),
        "concurrency": cfg.concurrency,
        "chunk_size": cfg.chunk_size,
        "model": cfg.model,
        "provider": cfg.provider,
        "compact_prompt": cfg.compact_prompt,
        "compact_answer_format": cfg.compact_answer_format,
        "hybrid_answer_format": getattr(cfg, "hybrid_answer_format", False),
        "use_json_format": cfg.use_json_format if _use_native(cfg) else False,
        "num_ctx": cfg.num_ctx if _use_native(cfg) else None,
        "speed_preset": cfg.speed_preset,
        "errors": errors,
    }


async def chat(messages: list[dict], cfg: Config) -> str:
    """通用单轮对话（用于画像归纳、视觉识别后的文本处理）。"""
    native = _use_native(cfg)
    headers = {"Content-Type": "application/json"}
    if native:
        url = _native_base(cfg) + "/api/chat"
        payload = {"model": cfg.model, "messages": messages, "stream": False,
                   "options": {"temperature": 0.2, "num_ctx": max(512, cfg.num_ctx),
                               "num_predict": 512},
                   "keep_alive": cfg.ollama_keep_alive}
    else:
        url = f"{cfg.base_url.rstrip('/')}/chat/completions"
        payload = {"model": cfg.model, "messages": messages,
                   "temperature": 0.2, "stream": False}
        if cfg.api_key:
            headers["Authorization"] = f"Bearer {cfg.api_key}"
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json=payload, headers=headers,
                                 timeout=cfg.request_timeout)
        resp.raise_for_status()
        data = resp.json()
        if native:
            return data.get("message", {}).get("content", "")
        return data["choices"][0]["message"]["content"]


async def list_models(cfg: Config) -> dict:
    """列出两条来源的可用模型，供用户选择。"""
    local_models: list[str] = []
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                cfg.ollama_base_url.replace("/v1", "") + "/api/tags", timeout=5.0
            )
            if resp.status_code == 200:
                local_models = [m.get("name", "") for m in resp.json().get("models", [])]
    except Exception:
        pass

    return {
        "ollama": {
            "available": bool(local_models),
            "models": local_models,
            "current": cfg.ollama_model,
            "note": "本地免费模型，无需 API Key / 无需实名，我来跑",
        },
        "byok": {
            "configured": bool(cfg.byok_base_url and cfg.byok_api_key),
            "current": cfg.byok_model or "(未设置)",
            "base_url": cfg.byok_base_url or "(未设置)",
            "note": "用户自带 API Key；题目内容会发送到该外部端点",
        },
        "active": cfg.provider,
    }
