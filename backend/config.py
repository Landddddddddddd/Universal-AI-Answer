"""UAA 后端配置：双通道模型来源（本地免费模型 / 用户自带 API Key）。

安全约定：API Key 只存后端本地配置文件，绝不进入前端代码；
对外查询配置时自动掩码，不回显明文密钥。
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, asdict, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.local.json"
PROFILE_PATH = BASE_DIR / "profile.local.json"
DATA_DIR = BASE_DIR / "data"
CAPTURE_DIR = DATA_DIR / "captures"

_LOCK = threading.Lock()


@dataclass
class Config:
    # provider: "ollama"（本地免费模型，我来跑）| "byok"（用户自带 API Key）
    provider: str = "ollama"

    # 通道 A：本地 Ollama（OpenAI 兼容端点）
    ollama_base_url: str = "http://127.0.0.1:11434/v1"
    ollama_model: str = "qwen2.5:3b"

    # 通道 B：用户自带 API Key（任意 OpenAI 兼容端点）
    byok_base_url: str = ""
    byok_api_key: str = ""
    byok_model: str = ""

    # 视觉模型（屏幕阅览通道用；本地 3B 文本模型不支持视觉，留空则诚实降级）
    vision_model: str = ""

    # 推理参数
    concurrency: int = 8          # 并发路数（可选 4 / 8 / 16）
    chunk_size: int = 6           # 每请求打包题目数
    temperature: float = 0.0      # 测试类用 0，最大稳定性
    request_timeout: float = 60.0

    # ---- 速度优化路线（2 分钟做完 1 小时卷量）----
    speed_preset: str = "balanced"  # quality | balanced | turbo
    compact_prompt: bool = True      # 精简输出：只要答案，不输出解析/置信度
    compact_answer_format: bool = False  # 极速：答案用 tuple 数组（省去键名，decode token -59%）
    hybrid_answer_format: bool = False   # 按题型分流：选择题用 tuple、填空/简答用标准格式
    short_text_answer: bool = False      # 填空/简答只输出核心关键词短语（可选档位 hybrid_short）
    use_json_format: bool = True     # Ollama 原生 format=json 结构化输出
    max_tokens: int = 0              # 0 = 按 chunk_size 动态计算 num_predict
    num_ctx: int = 2048              # 缩短上下文，减少 KV cache 与 prefill 开销
    num_batch: int = 0               # 0 = 不指定（交给 Ollama 默认）
    num_thread: int = 0              # 0 = 不指定
    ollama_num_parallel: int = 1     # 建议值；需在 Ollama 服务端设置环境变量后重启生效
    ollama_keep_alive: str = "60m"   # Ollama 模型驻留时长：10m / 60m / -1（常驻）
    use_native_api: bool = True      # 本地 Ollama 走原生 /api/chat（可传 options/format）

    # 达标目标定义（可配置，避免把「1 小时题量」当成隐含常数）
    volume_questions: int = 60       # 一小时限时卷的题量估计
    target_seconds: float = 120.0    # 目标用时
    accuracy_target: float = 90.0    # 正确率硬门槛

    @property
    def base_url(self) -> str:
        return self.byok_base_url if self.provider == "byok" else self.ollama_base_url

    @property
    def model(self) -> str:
        return self.byok_model if self.provider == "byok" else self.ollama_model

    @property
    def api_key(self) -> str:
        return self.byok_api_key if self.provider == "byok" else ""

    def public_dict(self) -> dict:
        """对外可见的配置（不回显任何密钥明文）。"""
        d = asdict(self)
        d["api_key_configured"] = bool(self.byok_api_key)
        d["api_key"] = "***" if self.byok_api_key else ""
        d["effective_model"] = self.model
        d["effective_base_url"] = self.base_url
        return d


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def load_config() -> Config:
    raw = _read_json(CONFIG_PATH)
    cfg = Config()
    for k, v in raw.items():
        if hasattr(cfg, k):
            setattr(cfg, k, v)
    # 环境变量可覆盖（便于临时切换，不落盘）
    if os.environ.get("UAA_PROVIDER"):
        cfg.provider = os.environ["UAA_PROVIDER"]
    if os.environ.get("UAA_MODEL"):
        if cfg.provider == "byok":
            cfg.byok_model = os.environ["UAA_MODEL"]
        else:
            cfg.ollama_model = os.environ["UAA_MODEL"]
    return cfg


def save_config(patch: dict) -> Config:
    """合并更新；api_key 为空字符串时不覆盖已有值（避免误清空）。"""
    with _LOCK:
        raw = _read_json(CONFIG_PATH)
        for k, v in patch.items():
            if k not in Config.__dataclass_fields__:
                continue
            if k == "byok_api_key" and v == "":
                continue
            raw[k] = v
        CONFIG_PATH.write_text(
            json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return load_config()


def load_profile() -> dict:
    return _read_json(PROFILE_PATH) or {"source": "manual", "fields": {}}


def save_profile(profile: dict) -> dict:
    with _LOCK:
        PROFILE_PATH.write_text(
            json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return profile
