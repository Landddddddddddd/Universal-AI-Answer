"""提示词构造。

关键约束（用户明确要求）：测试类答案必须来自模型自身推理，
禁止联网搜索、禁止查询题库。所有提示词均显式写入该禁令，
后端代码层面也不存在任何搜索/检索调用。
"""
from __future__ import annotations

import json

# 测试类：严格、只靠自身知识、结构化输出
EXAM_SYSTEM = """你是一个严谨的答题引擎。请仅凭你自身的知识与推理能力作答。

硬性规则：
1. 禁止联网搜索、禁止查询题库、禁止引用外部答案来源。你没有任何外部工具，只能靠自己推理。
2. 逐题给出答案，附带 0~1 的置信度 confidence 与简短解析 explanation。
3. 单选题/判断题：answer 数组只含 1 个选项标识（用题目给出的 option_id，如 "B"）。
   多选题：answer 数组含所有正确选项标识。
   填空题/简答题：answer 数组含 1 个文本答案，简洁准确。
4. 不确定的题目也要给出你判断的最可能答案，并把 confidence 调低（<0.6），不要留空、不要写「不知道」。
5. 严格输出 JSON，不要输出任何解释性文字、Markdown 代码块以外的内容。
6. 输出对象的顶层键必须是 "answers"，其值为数组；不要使用 "questions" 或其他键名。

输出格式（必须严格遵守，键名 answers 不可更改）：
{"answers":[{"question_id":"q1","answer":["B"],"confidence":0.92,"explanation":"..."}]}
"""

# 测试类·速度优化版：只输出答案，不输出解析/置信度。
# 实测依据（tools/probe_ollama.py）：完整提示词 5 题输出 296 token（decode 25.3s），
# 精简版输出 80 token（decode 6.0s），是纯 CPU 推理下收益最大的单一杠杆。
# 合规约束同样保留：禁止联网搜索 / 禁止查题库。
EXAM_COMPACT_SYSTEM = """答题引擎。只凭自身知识推理，禁止联网搜索、禁止查询题库。
严格输出 JSON，顶层键必须是 answers，值为数组；每一项只含 question_id 与 answer，禁止输出 confidence、explanation 或任何额外文字。
单选/判断：answer 只含 1 个 option_id；多选：含全部正确 option_id；填空/简答：含 1 个简短文本答案。
不确定的题目也要给出最可能的答案，不要留空、不要写「不知道」。
格式：{"answers":[{"question_id":"q1","answer":["B"]}]}
"""

# 测试类·极速版：在 compact 基础上再去掉 JSON 里的键名，用 tuple 数组表达答案。
# 实测依据（tools/tuple_probe.py，各自预热后的稳态）：10 题输出 171 -> 70 token
# （-59.1%），墙钟 14.75s -> 5.71s（-61.3%）。稳态收益来自 decode 变短，
# 不是 prefill；换 system 会让 KV cache 失效，故验收必须先 warmup。
# 代价：10 题小样本正确率 90% -> 80%，需 60 题整卷验收才能判定（见 docs/speed/REPORT.md）。
EXAM_TUPLE_SYSTEM = """答题引擎。只凭自身知识推理，禁止联网搜索、禁止查询题库。
严格输出 JSON：顶层键必须是 a，值为数组；每个元素本身也是数组，第 1 个是 question_id，其后是答案。
单选/判断/填空/简答给 1 个答案；多选给多个答案。禁止输出其他字段、键名、confidence、explanation 或任何文字。
格式：{"a":[["q1","B"],["q2","A","C"],["q3","北京"]]}
"""

# 测试类·文本题关键词版：在 compact 基础上要求填空/简答只给核心关键词短语。
# 实测依据（tools/probe_short_text.py，交替对照 2 轮，同 hybrid 分块）：
# decode token 686/687 -> 617/651（-5%~-10%），decode 耗时降 6.8~8.6 秒，
# 正确率两轮均为 93.33% 且错题集合完全一致（关键词命中判分）。
# 收益有限且对 prefill/系统负载导致的长尾无效，故做成可选档位而非改动 hybrid 默认。
EXAM_SHORT_TEXT_SYSTEM = """答题引擎。只凭自身知识推理，禁止联网搜索、禁止查询题库。
严格输出 JSON，顶层键必须是 answers，值为数组；每一项只含 question_id 与 answer，禁止输出 confidence、explanation 或任何额外文字。
单选/判断：answer 只含 1 个 option_id；多选：含全部正确 option_id；
填空/简答：只输出最核心的关键词或短语，不超过 8 个汉字，不要写完整句子、不要解释。
不确定的题目也要给出最可能的答案，不要留空、不要写「不知道」。
格式：{"answers":[{"question_id":"q1","answer":["B"]}]}
"""

# 问卷类：自由发挥
SURVEY_FREE_SYSTEM = """你是一个协助填写问卷的助手。请根据题目给出合理、连贯、自然的作答。

硬性规则：
1. 量表/评分/选择题：给出明确选项，不要回避。
2. 开放题：给出通顺、具体、不过度夸张的文字回答。
3. 遇到要求填写个人真实信息（姓名、身份证、账号、密码等）的字段，一律用中性的占位表述，不要编造真实身份信息。
4. 严格输出 JSON。
{"answers":[{"question_id":"q1","answer":["非常同意"],"confidence":0.8,"explanation":"..."}]}
"""

# 问卷类：按用户画像
SURVEY_PROFILE_SYSTEM = """你是一个协助填写问卷的助手，需要按照用户的偏好画像来作答。

硬性规则：
1. 回答必须与下方「用户画像」一致，体现其偏好、口吻与详略习惯。
2. 画像没有覆盖的维度，用中性、合理的默认倾向作答。
3. 遇到要求填写个人真实信息（姓名、身份证、账号、密码等）的字段，一律用中性的占位表述，不要编造真实身份信息。
4. 不预设任何政治立场；画像只影响表达风格与一般性偏好。
5. 严格输出 JSON。
{"answers":[{"question_id":"q1","answer":["..."],"confidence":0.8,"explanation":"..."}]}
"""


def _coerce_options(raw) -> list[dict]:
    """规范化 options，兼容不同来源，避免非法输入让 /answer 直接 500。

    标准格式（插件解析 / 本地网页 / 自带卷）：[{"option_id":"A","label":"..."}]，
    原样透传，不改变任何已验证链路的行为。
    额外兼容：{"A":"...","B":"..."} 与 ["A","B"] 这类简写。
    """
    if not raw:
        return []
    if isinstance(raw, dict):
        return [{"option_id": str(k), "label": str(v)} for k, v in raw.items()]
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[dict] = []
    for o in raw:
        if isinstance(o, dict):
            out.append({"option_id": o.get("option_id"),
                        "label": o.get("label", "")})
        else:
            out.append({"option_id": str(o), "label": str(o)})
    return out


def build_messages(questions: list[dict], mode: str, profile: dict,
                   image_hint: str | None = None,
                   compact: bool = False,
                   compact_answer_format: bool = False,
                   short_text: bool = False) -> list[dict]:
    """构造 chat messages。questions 为解析后的题目对象列表。

    compact=True              -> 只输出答案，显著减少 decode token。
    compact_answer_format=True -> 进一步改用 tuple 数组，去掉 JSON 键名（仅测试类）。
    short_text=True            -> 填空/简答只输出核心关键词短语（仅测试类、需 compact）。
    无论哪种模式，禁止联网搜题的约束都保留。
    """
    if mode == "survey":
        fields = (profile or {}).get("fields") or {}
        use_profile = bool(fields) and (profile or {}).get("source") in (None, "manual", "interactive")
        system = SURVEY_PROFILE_SYSTEM if use_profile else SURVEY_FREE_SYSTEM
        if use_profile:
            system += "\n\n【用户画像】\n" + json.dumps(fields, ensure_ascii=False)
        if compact:
            system += ("\n\n【速度模式】输出只含 question_id 与 answer，"
                       "不要 confidence、不要 explanation、不要任何其他文字。")
    else:
        if compact and compact_answer_format:
            system = EXAM_TUPLE_SYSTEM
        elif compact and short_text:
            system = EXAM_SHORT_TEXT_SYSTEM
        else:
            system = EXAM_COMPACT_SYSTEM if compact else EXAM_SYSTEM

    slim = []
    for q in questions:
        item = {
            "question_id": q.get("question_id"),
            "type": q.get("type"),
            "stem": q.get("stem", ""),
        }
        options = _coerce_options(q.get("options"))
        if options:
            item["options"] = options
        slim.append(item)

    user = {
        "mode": mode,
        "question_count": len(slim),
        "items": slim,   # 刻意不用 "questions"，避免小模型模仿输入键名输出
    }
    if image_hint:
        user["screen_context"] = image_hint

    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
    ]
