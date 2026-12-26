"""用户画像：两条来源都实现（用户自己设置 / 系统主动了解）。

画像只影响问卷类作答的表达风格与一般偏好，不预设政治立场、
不代用户生成敏感观点、不存储真实身份信息。
"""
from __future__ import annotations

import json

from config import load_profile, save_profile, Config
from services.ai_service import chat

# 「主动了解我」的引导问题（中性、可跳过）
DISCOVERY_QUESTIONS = [
    {"key": "verbosity", "question": "填写问卷时，你偏好简短还是详细的回答？",
     "options": ["尽量简短", "适中", "详细展开"]},
    {"key": "tone", "question": "你的作答口吻更接近？",
     "options": ["正式书面", "自然口语", "专业严谨"]},
    {"key": "rating_bias", "question": "遇到满意度量表（1~5 分），你通常倾向？",
     "options": ["偏正面（多选 4~5）", "中性（多选 3）", "偏严格（多选 2~3）", "依题目而定"]},
    {"key": "innovation", "question": "对新产品/新功能的态度？",
     "options": ["乐于尝试", "谨慎观察", "偏好成熟稳定"]},
    {"key": "detail", "question": "开放题中你希望？",
     "options": ["给具体例子", "概括性表述即可", "分点列举"]},
    {"key": "language", "question": "作答语言？",
     "options": ["中文", "英文", "跟随题目语言"]},
]

FIELD_LABELS = {
    "verbosity": "详略偏好", "tone": "口吻", "rating_bias": "量表倾向",
    "innovation": "对新事物态度", "detail": "开放题风格", "language": "作答语言",
}


def get_profile() -> dict:
    p = load_profile()
    p.setdefault("source", "manual")
    p.setdefault("fields", {})
    return p


# 中文标签 → 英文键（用于归一化模型润色后的输出）
LABEL_TO_KEY = {v: k for k, v in FIELD_LABELS.items()}


def set_profile(fields: dict, source: str = "manual") -> dict:
    # 同时接受英文键（表单）与中文标签键（模型归纳结果），统一归一化为英文键
    clean = {}
    for k, v in fields.items():
        if not v:
            continue
        key = k if k in FIELD_LABELS else LABEL_TO_KEY.get(k)
        if key:
            clean[key] = str(v)
    return save_profile({"source": source, "fields": clean})


def get_questions() -> dict:
    return {"questions": DISCOVERY_QUESTIONS, "labels": FIELD_LABELS,
            "note": "可全部跳过；回答仅用于本机的问卷作答风格，不上传。"}


async def learn_from_answers(answers: dict, cfg: Config) -> dict:
    """把用户对引导问题的回答归纳成画像。优先用模型归纳，失败则规则拼接。"""
    mapped = {}
    for q in DISCOVERY_QUESTIONS:
        val = answers.get(q["key"])
        if val:
            mapped[FIELD_LABELS[q["key"]]] = str(val)

    if not mapped:
        return set_profile({}, "interactive")

    # 尝试让模型润色为一致的画像描述
    try:
        messages = [
            {"role": "system", "content":
             "把用户的偏好回答整理为简洁的中文画像字段，严格输出 JSON 对象，"
             "键为维度名，值为简短描述。不要添加任何未提供的信息，不要涉及政治立场。"},
            {"role": "user", "content": json.dumps(mapped, ensure_ascii=False)},
        ]
        text = await chat(messages, cfg)
        start, end = text.find("{"), text.rfind("}")
        parsed = json.loads(text[start:end + 1]) if start != -1 and end > start else {}
        if isinstance(parsed, dict) and parsed:
            mapped = {str(k): str(v) for k, v in parsed.items()}
    except Exception:
        pass  # 规则结果已足够可用

    return set_profile(mapped, "interactive")
