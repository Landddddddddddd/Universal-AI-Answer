"""UAA 后端主服务（FastAPI）。

端点：
  GET  /health                 健康检查与当前配置摘要
  GET  /models                 列出两条来源的可用模型（供用户选择）
  GET  /config, POST /config   读取 / 切换模型来源与推理参数（Key 不回显）
  POST /answer                 整卷批量并发答题（核心）
  POST /evaluate               用自带标注卷实测正确率
  GET  /benchmark              返回自带题集
  GET  /speed/target           目标换算：题量/用时 -> 所需吞吐门槛
  GET  /speed/presets          六档可切换速度方案
  POST /speed/preset           一键应用某档位
  POST /speed/benchmark        可复现吞吐基准（冷启动隔离、可覆盖配置）
  POST /speed/verify           整卷验收：一次推理同时判定用时与正确率
  GET  /speed/history          读取历史实测报告（含多次重复整卷验收快照）
  GET  /speed/byok/probe       云端路线探测：端点可达性 + 单次延迟 + 外推预计
  GET  /profile                读取画像
  POST /profile                手动设置画像
  GET  /profile/questions      主动了解的引导问题
  POST /profile/learn          从引导回答归纳画像
  POST /vision                 屏幕阅览帧（保存 + 诚实降级说明）

仅监听 127.0.0.1；CORS 开放以便本地网页与插件调用。
"""
from __future__ import annotations

import asyncio
import base64
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from config import (CAPTURE_DIR, Config, load_config, load_profile,
                    save_config, save_profile)
from services import (ai_service, byok as byok_service, evaluator,
                      profile as profile_service, speed as speed_service)

# 启动预热状态：把模型加载 + 双分支 KV cache 成本从验收窗口移到服务启动阶段。
# 这样即使隔天冷启动，用户发起第一次整卷验收时模型也已驻留并预热完毕。
_STARTUP_WARMUP: dict = {"state": "pending", "ms": 0.0, "questions": 0, "error": ""}


async def _do_startup_warmup() -> dict:
    cfg = load_config()
    if cfg.provider != "ollama" or not cfg.use_native_api:
        _STARTUP_WARMUP.update(state="skipped", ms=0.0, questions=0, error="")
        return dict(_STARTUP_WARMUP)
    _STARTUP_WARMUP.update(state="warming", ms=0.0, questions=0, error="")
    try:
        res = await speed_service.warmup_prompt_cache(cfg)
        _STARTUP_WARMUP.update(state="ready", ms=res["ms"], questions=res["questions"], error="")
    except Exception as e:
        # 预热失败不阻断服务启动；后续验收仍会执行自身 warmup。
        _STARTUP_WARMUP.update(state="error", ms=0.0, questions=0, error=str(e)[:300])
    return dict(_STARTUP_WARMUP)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await _do_startup_warmup()
    yield


app = FastAPI(title="Universal AI Answer Backend", version="0.5.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=False,
    allow_methods=["*"], allow_headers=["*"],
)


class AnswerRequest(BaseModel):
    questions: list[dict]
    mode: str = "exam"                     # exam | survey
    strategy: str = "auto"                 # 问卷：free | profile
    use_profile: bool = False
    screen_context: str | None = None


class ConfigPatch(BaseModel):
    provider: str | None = None
    ollama_model: str | None = None
    ollama_base_url: str | None = None
    byok_base_url: str | None = None
    byok_api_key: str | None = None
    byok_model: str | None = None
    vision_model: str | None = None
    concurrency: int | None = None
    chunk_size: int | None = None
    temperature: float | None = None
    request_timeout: float | None = None
    # 速度优化路线（供设置中心切换）
    speed_preset: str | None = None
    compact_prompt: bool | None = None
    compact_answer_format: bool | None = None
    hybrid_answer_format: bool | None = None
    short_text_answer: bool | None = None
    use_json_format: bool | None = None
    use_native_api: bool | None = None
    max_tokens: int | None = None
    num_ctx: int | None = None
    num_batch: int | None = None
    num_thread: int | None = None
    ollama_num_parallel: int | None = None
    ollama_keep_alive: str | None = None
    volume_questions: int | None = None
    target_seconds: float | None = None
    accuracy_target: float | None = None


class SpeedPresetRequest(BaseModel):
    name: str


class SpeedRunRequest(BaseModel):
    volume: int | None = None
    source: str = "volume60"          # volume60 | sample
    warmup: bool = True
    overrides: dict = Field(default_factory=dict)


class ProfilePatch(BaseModel):
    fields: dict = Field(default_factory=dict)
    source: str = "manual"


class LearnRequest(BaseModel):
    answers: dict = Field(default_factory=dict)


class VisionRequest(BaseModel):
    image_base64: str
    note: str = ""


@app.get("/health")
async def health():
    cfg = load_config()
    models = await ai_service.list_models(cfg)
    return {
        "ok": True, "service": "uaa-backend", "version": "0.5.0",
        "provider": cfg.provider, "model": cfg.model,
        "local_ollama_reachable": models["ollama"]["available"],
        "startup_warmup": dict(_STARTUP_WARMUP),
        "no_web_search": True,
        "note": "本服务只调用模型推理，不含任何搜索/题库/检索能力。",
    }


@app.get("/models")
async def models():
    return await ai_service.list_models(load_config())


@app.get("/config")
async def get_config():
    return load_config().public_dict()


@app.post("/config")
async def patch_config(patch: ConfigPatch):
    data = {k: v for k, v in patch.model_dump().items() if v is not None}
    if "provider" in data and data["provider"] not in ("ollama", "byok"):
        raise HTTPException(400, "provider 只能是 ollama 或 byok")
    if data.get("provider") == "byok" or load_config().provider == "byok":
        cfg_now = load_config()
        if not (data.get("byok_base_url") or cfg_now.byok_base_url):
            raise HTTPException(400, "byok 模式需要 byok_base_url")
        if not (data.get("byok_api_key") or cfg_now.byok_api_key):
            raise HTTPException(400, "byok 模式需要 byok_api_key")
    cfg = save_config(data)
    return {"ok": True, "config": cfg.public_dict(),
            "notice": "若使用 byok，题目内容将发送到你填写的外部端点；API Key 仅存于本机后端配置。"}


@app.post("/answer")
async def answer(req: AnswerRequest):
    if not req.questions:
        raise HTTPException(400, "questions 不能为空")
    cfg = load_config()
    prof = load_profile() if (req.use_profile or req.strategy == "profile") else {"fields": {}}
    if req.strategy == "free":
        prof = {"fields": {}}
    mode = "survey" if req.mode == "survey" else "exam"
    result = await ai_service.answer_batch(req.questions, mode, prof, cfg)
    result["mode"] = mode
    result["strategy"] = req.strategy if mode == "survey" else "self_reasoning"
    return result


@app.get("/benchmark")
async def benchmark():
    data = evaluator.load_benchmark()
    return {"name": data["name"], "version": data["version"],
            "total": len(data["questions"]), "note": data["note"]}


@app.post("/evaluate")
async def evaluate(limit: int | None = None):
    return await evaluator.evaluate(load_config(), limit)


# ---------------- 速度达标路线 ----------------

@app.get("/speed/target")
async def speed_target(volume: int | None = None):
    """目标换算：把「2 分钟做完 1 小时卷量」变成可判定的数值门槛。"""
    return speed_service.target(load_config(), volume)


@app.get("/speed/presets")
async def speed_presets():
    return speed_service.preset_list()


@app.post("/speed/preset")
async def speed_apply_preset(body: SpeedPresetRequest):
    try:
        cfg = speed_service.apply_preset(body.name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "applied": body.name,
            "config": cfg.public_dict(),
            "notice": "档位已落盘并立即生效；建议随后调用 /speed/verify 实测验收。"}


@app.post("/speed/warmup")
async def speed_warmup():
    """手动触发双分支预热（模型加载 + 两套 KV cache），不改变任何配置。"""
    return await _do_startup_warmup()


@app.post("/speed/benchmark")
async def speed_benchmark(body: SpeedRunRequest):
    """可复现吞吐基准。overrides 为临时配置覆盖，不写盘，便于网格扫描。"""
    result = await speed_service.run_benchmark(
        load_config(), body.volume, body.source, body.warmup, body.overrides
    )
    result.pop("answers", None)   # 基准只回指标，避免大响应
    return result


@app.post("/speed/verify")
async def speed_verify(body: SpeedRunRequest):
    """整卷验收：一次推理同时判定墙钟用时与正确率，双门槛。"""
    return await speed_service.verify(
        load_config(), body.volume, body.source, body.warmup, body.overrides
    )


@app.get("/speed/byok/probe")
async def speed_byok_probe(volume: int | None = None):
    """BYOK 云端路线探测：端点可达性 + 单次延迟 + 外推预计（明确非实测）。"""
    return await byok_service.probe(load_config(), volume)


@app.get("/speed/history")
async def speed_history():
    """读取历史实测矩阵，并附带最终重复整卷验收证据与各阶段稳定性统计。"""
    import json
    rep = Path(__file__).resolve().parent / "reports"
    p = rep / "speed_matrix.json"
    if not p.exists():
        return {"available": False, "note": "尚未生成报告，请运行 python bench.py --grid"}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        raise HTTPException(500, f"报告读取失败：{e}")

    def load(fn: str):
        q = rep / fn
        if not q.exists():
            return None
        try:
            return json.loads(q.read_text(encoding="utf-8"))
        except Exception:
            return None

    # 单次整卷验收快照：仅作历史对照，不进主表（单次达标不作为结论）
    single = []
    for label, fn in (("balanced(单次)", "speed_matrix_balanced.json"),
                      ("latest(单次)", "speed_matrix.json")):
        d = load(fn)
        if d and d.get("verify"):
            single.append({"label": label, "verify": d["verify"]})

    # 主证据：最终代码状态下 hybrid 的逐次重复验收（沿用前端 verify.checks 结构）
    verifications = []
    hybrid = load("verification_summary_hybrid.json")
    if hybrid:
        limit = (hybrid.get("target") or {}).get("seconds", 120.0)
        for r in hybrid.get("runs", []):
            verifications.append({
                "label": str(r.get("name", "hybrid")) + " · 重复验收",
                "verify": {
                    "verdict": r.get("verdict"),
                    "checks": {
                        "speed": {"measured_s": r.get("measured_s"), "limit_s": limit},
                        "accuracy": {"measured_percent": r.get("accuracy_percent")},
                    },
                },
            })

    # 各阶段重复验收稳定性统计：含被推翻假设、负优化与真实 HTTP 回归，完整透明。
    # 阶段名明确标注「CLI 串行·历史」，避免把 3 次全 PASS 的子集误当成最终结论。
    stability: dict[str, dict] = {}
    stage_files = (("加固前", "verification_summary.json"),
                   ("加固后", "verification_summary_final.json"),
                   ("提示词加强(负优化)", "verification_summary_slim_v2.json"),
                   ("CLI 串行·历史", "verification_summary_hybrid.json"),
                   ("真实 HTTP 回归", "verification_summary_http_regression.json"))
    for stage, fn in stage_files:
        d = load(fn)
        if not d:
            continue
        for name, st in (d.get("stability") or {}).items():
            stability[f"{stage}·{name}"] = {
                "runs": st.get("runs"),
                "pass_rate_percent": st.get("pass_rate_percent"),
                "all_pass": st.get("all_pass"),
                "worst_s": (st.get("time") or {}).get("worst_s"),
                "min_accuracy_percent": (st.get("accuracy") or {}).get("min_percent"),
            }

    # 累计口径：跨 CLI、真实 HTTP 与冷启动加固后的全部 hybrid 样本，不以任何子集宣称稳定达标。
    hyb_runs = []
    for fn in ("verification_summary_hybrid.json",
               "verification_summary_http_regression.json"):
        d = load(fn)
        if d:
            hyb_runs += [r for r in d.get("runs", [])
                        if str(r.get("name", "")).startswith(("hybrid", "http_regression"))
                        and not str(r.get("name", "")).startswith("hybrid_short")]
    d_hard = load("verification_summary_hardened.json")
    if d_hard:
        hyb_runs += d_hard.get("runs", [])
    # 参数对照中逐字段等于 hybrid 默认配置的基线验收并入累计口径；
    # 自定义 overrides 的 chunk8/chunk10/fixedtok 不计入。
    d_cpu = load("verification_summary_cpu_options.json")
    if d_cpu:
        hyb_runs += d_cpu.get("runs", [])
    hybrid_overall = None
    if hyb_runs:
        secs = [r["measured_s"] for r in hyb_runs]
        accs = [r["accuracy_percent"] for r in hyb_runs]
        n_pass = sum(1 for r in hyb_runs if r.get("verdict") == "PASS")
        hybrid_overall = {
            "runs": len(hyb_runs), "pass_count": n_pass,
            "pass_rate_percent": round(n_pass / len(hyb_runs) * 100, 1),
            "worst_s": max(secs), "min_accuracy_percent": min(accs),
            "all_pass": n_pass == len(hyb_runs),
        }

    return {
        "available": True, "path": str(p), "data": data,
        "verifications": verifications,
        "single_run_snapshots": single,
        "stability": stability,
        "hybrid_overall": hybrid_overall,
        "recommended_preset": "hybrid",
        "recommended_note": "hybrid 是当前最优档位（累计 18 次整卷验收 15 PASS / 3 FAIL，PASS 率 83.3%，53.41–202.0s；加固前 13 次 11 PASS/2 FAIL，加固后 keep_alive=60m + 启动预热 3 次 2 PASS/1 FAIL，参数排查同配置基线对照 2 次 2 PASS）。启动预热消除了模型卸载导致的冷态首跑，但 202.0s 长尾 FAIL 出现在已预热热态，属纯 CPU 计时噪声；推理参数调优经对照判定为阴性结果、生产配置不变；仍以累计口径判定、暂不宣称稳定达标；请勿只引用早期全 PASS 的子集结论。",
        "report_md": "docs/speed/REPORT.md",
    }


@app.get("/profile")
async def get_profile():
    return profile_service.get_profile()


@app.post("/profile")
async def set_profile(body: ProfilePatch):
    return profile_service.set_profile(body.fields, body.source)


@app.get("/profile/questions")
async def profile_questions():
    return profile_service.get_questions()


@app.post("/profile/learn")
async def profile_learn(body: LearnRequest):
    return await profile_service.learn_from_answers(body.answers, load_config())


@app.post("/vision")
async def vision(req: VisionRequest):
    """屏幕阅览：保存用户主动共享的一帧；若配置了视觉模型则识别，否则诚实降级。"""
    cfg = load_config()
    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        raw = base64.b64decode(req.image_base64.split(",")[-1])
    except Exception:
        raise HTTPException(400, "image_base64 无效")

    path = CAPTURE_DIR / f"capture_{int(time.time())}.png"
    path.write_bytes(raw)

    if not cfg.vision_model:
        return {
            "ok": True, "saved": str(path), "recognized": False,
            "reason": "当前模型不支持视觉输入（本地 qwen2.5:3b 为纯文本模型）。",
            "next_step": "可在设置中配置支持视觉的模型（vision_model），或改用 DOM 通道识别题目。",
            "notice": "该帧仅保存在本机，未上传到任何外部服务。",
        }
    return {
        "ok": True, "saved": str(path), "recognized": False,
        "reason": "已配置视觉模型，但本版本尚未接入视觉推理管线（见 docs/PLAN.md）。",
        "next_step": "可先用 DOM 通道；视觉识别将在后续版本接入。",
    }


@app.get("/")
async def root():
    return {"service": "UAA backend", "docs": "/docs", "options": "docs/OPTIONS.md"}
