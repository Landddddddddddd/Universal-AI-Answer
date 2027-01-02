# Universal AI Answer (UAA)

可配置的通用 AI 答题助手。**核心设定：所有「既可以 A 又可以 B」都做成两条可运行的实现，由用户在设置中心选择；涉及访问权限的功能一律先告知再申请。**

- 阶段 1 ✅ 基础插件：安装、页面扫描、表单元素提取
- 阶段 2 ✅ 智能题目识别：控件 → 完整题目对象（题干 / 题型 / 选项 / 稳定 ID）
- 阶段 3 ✅ AI 后端：本地免费模型（Ollama）与自带 API Key 双通道、整卷批量并发、结构化答案
- 阶段 4 ✅ 答案交付：自动填写 / 只提供答案，两条路径都实现
- 阶段 5 ✅ 可配置化：识别范围三档、自动交卷、屏幕阅览、问卷画像双来源
- 阶段 6 ✅ 质量：自带标注模拟卷 + 正确率评测（如实报告）
- 阶段 7 ✅ 本地网页版（电脑）+ 响应式适配 Pad / 手机浏览器
- 阶段 8 ✅ **速度达标路线**：六档可切换方案（默认 `hybrid`）、60 题整卷验收、参数矩阵、重复验收稳定性统计、BYOK 云端路线探测
- 📋 手机原生 App（小窗/浮窗、安装包）与线上网站：按用户要求**只写进 `docs/PLAN.md`，本轮不实现**

> 边界：仅用于你明确有权操作的练习、模拟卷与问卷；不用于正式考试/受监考测评，不处理验证码、不规避反作弊，不联网搜题。自动交卷默认关闭。

## 快速开始（3 步）

1. **启动后端**：双击 `backend/run_backend.bat`（首次会自动装依赖）。看到 `Uvicorn running on http://127.0.0.1:8000` 即可。
   - 本地免费模型通道需要先装好 Ollama 并拉取模型（本机已具备 `qwen2.5:3b`），无需账号、密钥或实名。
2. **本地网页版**（电脑 / Pad / 手机浏览器通用）：用浏览器打开 `web/index.html`，右上角应显示「已连接」。
3. **浏览器插件**：`chrome://extensions/` 或 `edge://extensions/` → 开发者模式 → 「加载已解压的扩展程序」 → 选 `extension/` 文件夹。**改代码后点「重新加载」**，否则仍是旧版本。

## 项目结构

```text
Universal-AI-Answer/
├── extension/                  # Chrome/Edge MV3 插件（v0.5.0）
│   ├── manifest.json           # 基础权限 + 可选权限（按需动态申请）
│   ├── permissions.js          # 选项默认值 + 全部权限告知文案（单一数据源）
│   ├── background.js           # 多动作路由 + 后端通信 + 范围/交卷/权限/速度端点
│   ├── content.js              # 阶段1 控件扫描器
│   ├── parser.js               # 阶段2 题目组装引擎（五种题型）
│   ├── filler.js               # 阶段4 自动填写 + 可选自动交卷
│   ├── capture.js              # 屏幕阅览（逐次主动授权捕获一帧）
│   ├── popup.html / popup.js   # 主界面：扫描→识别→答题→交付
│   └── options.html / options.js  # 设置中心：所有选项供选择（含速度达标方案）
├── backend/                    # FastAPI + 本地 Ollama（v0.5.0）
│   ├── run_backend.bat         # Windows 一键启动
│   ├── main.py                 # /answer /evaluate /config /profile /vision /speed/*
│   ├── bench.py                # 速度达标 CLI：网格扫描 + 整卷验收 + 报告生成
│   ├── config.py               # 双通道模型 + 速度参数（Key 只存后端、不回显）
│   ├── services/
│   │   ├── ai_service.py       # 双端点批量推理 / 5xx 同块快速重试 / 紧凑格式解析兼容
│   │   ├── prompt.py           # 禁搜题 / 精简输出 / 紧凑 tuple / 问卷自由发挥 / 画像注入
│   │   ├── profile.py          # 画像：手动设置 与 主动了解 双来源
│   │   ├── evaluator.py        # 判分（score 纯函数）+ 正确率评测
│   │   ├── speed.py            # 目标换算 / 六档预设 / 基准 / 整卷验收
│   │   └── byok.py             # BYOK 端点探测 + 外推预计（明确非实测）
│   ├── tools/
│   │   ├── probe_ollama.py     # Ollama 计时字段探针（decode / prefill 量化）
│   │   ├── probe2_ollama.py    # 控制变量 + 并发真实性实验
│   │   ├── margin_probe.py     # 判断题偏差 / num_thread / chunk 初筛
│   │   ├── chunk_probe2.py     # 小 chunk 甜点 + KV cache 复用验证
│   │   ├── tuple_probe.py      # 紧凑答案格式可行性（token / 墙钟 / 正确率）
│   │   ├── verify_suite.py     # 串行重复整卷验收 + 稳定性统计
│   │   ├── mock_byok.py        # 本地 mock OpenAI 兼容端点（无 Key 验证链路）
│   │   └── build_report.py     # 汇总全部实测 JSON 生成最终报告
│   ├── data/
│   │   ├── benchmark.json      # 自编 25 题快速卷（非题库、非搜索）
│   │   └── volume60.json       # 自编 60 题整卷（速度达标验收取题源）
│   └── reports/                # speed_matrix*.json + verifications/*.json + 各探针 JSON
├── web/index.html              # 本地网页版，响应式适配桌面/Pad/手机
├── docs/
│   ├── OPTIONS.md              # 选项矩阵：每条「两个都做」的实现与默认值
│   ├── PERMISSIONS.md          # 权限告知清单（用途/范围/风险/拒绝后降级）
│   ├── PLAN.md                 # 长期计划（手机 App、浮窗、安装包、线上网站）
│   ├── SPEED_PLAN.md           # 速度达标优化路线（机制、杠杆、判据、两路线）
│   └── speed/REPORT.md         # 自动生成：矩阵 + 全部整卷验收 + 稳定性统计 + 杠杆探针
└── tests/                      # test_mixed.html / test_plain.html 测试页
```

## 选项总览（全部可在设置中心切换）

| 维度 | 选项（都实现，供选择） | 默认 |
|---|---|---|
| 识别范围 | 单个页面 / 当前应用 / 所有页面 | 单个页面 |
| 自动交卷 | 关 / 开（需二次确认 + 白名单） | 关 |
| 答案交付 | 自动操作填写 / 只提供答案用户填写 | 自动填写 |
| 取题通道 | DOM 结构抓取 / 屏幕阅览（主动授权） | DOM |
| 模型来源 | 本地免费模型（我来跑）/ 自带 API Key | 本地 |
| 问卷策略 | 自由发挥 / 按我的喜好 | 自由发挥 |
| 画像来源 | 我自己设置 / 主动了解我 | 我自己设置 |
| **速度档位** | **quality / balanced / turbo / slim / hybrid / hybrid_short（六档都可运行、都可实测）** | **hybrid（当前最优；累计 15/18 次 PASS，未稳定达标）** |
| **目标定义** | 卷子题量 / 目标用时 / 正确率门槛均可改 | 60 题 / 120 秒 / 90% |
| **高级参数** | 并发路数 / 分块大小 / 上下文长度可自定义 | c1 / s5 / ctx2048 |

完整映射见 `docs/OPTIONS.md`；权限与风险见 `docs/PERMISSIONS.md`；速度路线见 `docs/SPEED_PLAN.md`。

## 实测结果（如实，含未达标项与反例）

### 基础验证（2026-11-20）

| 项目 | 结果 |
|---|---|
| 后端 /health、/models | 正常，本地 Ollama 可达 |
| 题目解析（两个测试页） | 5/5 题、五种题型判定正确、干扰项过滤 | PASS |
| 自动填写（jsdom） | 5/5 写入 + 校验通过，不误交卷 | PASS |
| 自动交卷（有/无提交按钮） | 有则触发、无则明确提示 | PASS |
| 问卷双策略 / 画像双来源 | 均返回不同作答、归纳正常 | PASS |
| 合规自检 | 后端唯一网络出口为模型端点，无搜索/题库/检索 | PASS |
| 正确率（25 题自编卷，旧配置） | 96%（24/25） |
| 首次评测（并发 8、超时 60s） | 24% —— 并发排队超时失真，已修复 |
| 修复手段 | 失败分块自动拆半重试 + 并发/超时可调 + 输出解析通用化 |

### 速度达标验证（2026-12-27 更新：累计 PASS 率 83.3%，冷启动加固与 CPU 参数调优后仍有长尾噪声）

**结论：`hybrid`（按题型分流）是当前最优档位** —— 累计 **18 次 60 题整卷验收：15 次 PASS、3 次 FAIL（PASS 率 83.3%）**，用时 **53.41–202.0 秒**，最低正确率 **91.67%**（距 90% 门槛仅 1 道题）。分层口径：加固前 13 次 11 PASS / 2 FAIL（158.13s、125.02s 两次超时均为冷态首跑；按 `warmup_ms_excluded` 分层，冷态 2 次 1 PASS/1 FAIL、热态 6 次全 PASS）；加固后（`keep_alive` 配置化默认 60m + 后端启动双分支预热）3 次 2 PASS / 1 FAIL（66.61–202.0s），其中 202.0s FAIL 发生在已预热、0 错误、0 缺答的热态下；CPU 参数排查的同配置基线对照 2 次 2 PASS（84.04 / 53.41s）。启动预热消除了模型卸载导致的冷态首跑触发条件，但未消除纯 CPU 计时长尾噪声；`num_thread` / `num_batch` / `num_ctx` / `chunk_size` / `max_tokens` 调优经对照判定为阴性结果，生产配置保持默认，**暂不宣称稳定达标**，不能宣称「2 分钟做完 1 小时卷量」已可靠完成。完整结论见 `docs/speed/REPORT.md` 第六节。

**五次结论修正（如实记录）**：
1. 上一轮 `balanced` 单次 113.6 秒 PASS 是乐观样本；串行重复 3 次得 226.23 / 128.11 / 128.79 秒，PASS 率 0%。「单次达标」不等于「稳定达标」。
2. 一度据 `hybrid` CLI 串行 3 次全 PASS（89–97 秒 / 91.67%）宣称「稳定达标」；随后在**最终代码状态**下用真实 HTTP 端点 `POST /speed/verify` 追加回归，得到 **158.13 秒 FAIL** 与 **93.53 秒 PASS**。样本扩大后 PASS 率下降，故再次修正结论。**少数几次全 PASS 同样不等于稳定达标**，必须以累计 PASS 率与最差值判定。
3. 针对性修复已落地：**双分支 warmup**（旧 warmup 只预热 tuple 分支，标准格式分支首次正式调用要付约 11.8 秒 KV cache 冷启动）—— 现改为 2 道选择题 + 1 道填空同时预热两个分支。修复后一度 4/4 PASS，据此曾再次给出「稳定达标」结论。
4. 隔天冷启动 run7（warmup 18.07 秒）得 **125.02 秒 FAIL**，推翻「4/4 PASS = 稳定达标」。把双分支 warmup 时代 8 次按 warmup 时长拆层后确认：**冷态首跑是当时的主要风险**（warmup 排除计时也无法消除冷态推理变慢），热态 6 次则全 PASS。
5. 针对冷态落地加固（`keep_alive` 配置化默认 60m + 后端启动双分支预热，约 31 秒加载与 KV cache 成本移出验收窗口），但加固后首次验收仍得 **202.0 秒 FAIL**（已预热、0 错误、0 缺答、正确率 91.67%），随后两次 102.69 / 66.61 秒 PASS。冷态触发条件被消除，纯 CPU 计时长尾噪声成为剩余主导风险。五次修正共同印证：只有累计 PASS 率与分层后的最差值才能判定稳定性。

**CPU 推理参数排查（阴性结果，生产配置不变）**：显式覆盖 `num_thread` / `num_batch` / `num_ctx` 会破坏 Ollama 跨请求的 KV 前缀缓存复用，单块 `prompt_eval` 从 95.8ms 涨至 1.85–2.72s；增大 `chunk_size` 不提速且引入缺答（chunk8 缺答 7 题、正确率 78.33%）；固定 `max_tokens=256` 一度测得 58.66 / 50.79s，但同时间段基线回测 53.41s，证明差异来自系统负载而非参数。故不修改生产配置，证据见 `docs/speed/REPORT.md` 第六节「CPU 推理参数排查」。

| 路线 | 60 题整卷用时 | 正确率 | 速度门槛 | 正确率门槛 | 判定 |
|---|---|---|---|---|---|
| `balanced` 标准格式 | 126.58–129.18 秒 | 93.33% | 不稳定 | PASS | 不达标 |
| `slim` 紧凑格式 | 66.82–79.73 秒 | 86.67% | PASS | **FAIL（<90%）** | 不达标 |
| **`hybrid` 按题型分流（累计 18 次）** | **53.41–202.0 秒** | **91.67%–93.33%** | **PASS 率 83.3%（3 次超时：2 次冷态首跑 + 1 次热态长尾）** | **PASS（最低 91.67%）** | **当前最优（默认，暂不宣称稳定达标）** |
| `turbo` 大分块 | 122.3 秒 | 88.33% | FAIL | FAIL | 反例对照 |

**已排除 / 未确证的边界**：HTTP 回归的 `measurement.config` 与历史 3 次逐字段一致、分块计划同为 13 块，故不是配置漂移或分流失效。错题集合高度稳定：q13/q23/q31/q38 几乎每次出现，q28 仅偶发加入（run10 未再现），与速度波动无关联 —— 正确率稳定在 91.67%–93.33%，说明速度瓶颈是冷/热态与 CPU 计时噪声、而非推理质量。**冷/热态分层**：冷态首跑（warmup ≥15 秒、模型重新加载）2 次贴门槛、1 次 FAIL；热态常驻（warmup <15 秒）6 次全 PASS。warmup 排除了模型加载耗时，但冷态下正式推理仍显著变慢，无法靠计时隔离完全消除。首次 158.13 秒 FAIL 未落盘完整响应，**不编造归因**；run7 的 125.02 秒 FAIL 有完整响应落盘，可确证为速度单项失败，但冷态拖慢的内部成因未做隔离测量。run6 的 60.03 秒是热态最快个别值，**不能当作常态预期**。**冷启动加固**：`keep_alive` 已配置化（默认 60m，可选 10m / 60m / -1），后端启动时自动双分支预热（`/health` 暴露 `startup_warmup`，`POST /speed/warmup` 可手动触发）；加固后 3 次 2 PASS / 1 FAIL，202.0s 长尾未归因为加固回归（0 错误、0 缺答、配置逐字段一致），但 3 次样本不足以确证。**换更快模型路线已证伪**：`qwen2.5:1.5b` 冷态 59.8s 速度达标但正确率 81.67% / 78.33% 系统性 FAIL，判断题 40% 的根因诊断显示最优提示词格式也仅 70%（详见报告第八节末）。证据：`backend/reports/verification_summary_http_regression.json`、`verification_summary_hardened.json`、`verification_summary_faster_model.json`、`diag_tf_prompt_1_5b.json` 与 `verifications/` 下对应完整响应。

**通关机制**：实测发现 `slim` 与 `balanced` 的**分题型正确率互补** —— `balanced` 在填空 / 简答 / 多选上是 100%，`slim` 在判断题上更好但文本题只有 66.7%。`hybrid` 在 `ai_service._plan_chunks` 按题型分流：44 道单选 / 多选 / 判断走紧凑 tuple 省 decode，16 道填空 / 简答走标准格式保正确率；两组各自切块，共享同一个快速重试与解析兼容层。单元验证 44/16 分流隔离 PASS，非 hybrid 与问卷模式行为完全不变。

**本轮被实测推翻的三个假设**（不做无效优化）：① 判断题「系统性选错误」假说不成立（10 道判断题单独成块测 10/10，加 bias 提示无变化）；② 显式 `num_thread` 全档位变慢（默认 12.13 tok/s 最快）；③ 减小 `chunk_size` 不会更快（s5 是 U 型甜点）。另有提示词加强尝试属**负优化**（正确率不变、用时恶化），已回退。

**工程加固（均有单元验证）**：① 紧凑格式解析兼容 —— 3B 模型会输出嵌套数组 `["q32",["A","D"]]`，旧解析把内层 `str()` 成 `"['A', 'D']"` 一个字符串，正确率虚低到 75%；修复后 86.67%、用时 107.69 → 66–80 秒。② Ollama 偶发 `500` 时**同块立即重试 1 次**，消除「失败块拆半重试级联成 1+2+4 请求」把整卷从 113 秒拖到 226 秒的问题（MockTransport 三场景验证）。

环境：Windows 11 / 16 逻辑核 / **无 NVIDIA GPU（纯 CPU 推理）** / Ollama 0.40.14（2027-01-02 升级至 0.40.26） / `qwen2.5:3b`（Q4_K_M）。8 组参数矩阵、**18 次 `hybrid` 整卷验收**、10 组稳定性统计（含冷/热态分层与加固前后分层）、CPU 参数排查阴性结果、逐块耗时归因与 `hybrid_short` 可选档位对照、错题明细与复现命令见 `docs/speed/REPORT.md`。

**逐块归因与可选第六档（2027-01-02 补充，Ollama 0.40.26 同环境对照）**：逐块读取 Ollama 原生计时字段后确认，`num_predict` 随块题量变化**不破坏 KV 缓存**（第 9 块 np=176 与 np=208 块 prefill 同为 150–220ms），证伪此前推论；长尾可来自 prefill 冷失效（一次 62.6s，为稳态 2.3s 的 27 倍，load <1.4s 排除模型重载），稳态主成本是 decode，其中 q55–q59 简答题块占约 23%。由于判分按关键词命中，落地可选档位 `hybrid_short`（填空/简答只输出 ≤8 汉字核心短语）：交替 HTTP 整卷验收 2 次均 PASS，81.04 / 80.65s，对照同时间段 `hybrid` 基线 91.03 / 89.84s，稳定快 **9.19–9.99s（-10%~-11%）**，正确率两轮均 93.33%、错题集合与 0 缺答/0 错误完全一致。该档位未改动默认 `hybrid`、不计入其 18 次累计口径；收益对 prefill 长尾无效，仅缩短稳态 decode。证据：`backend/reports/diag_tail_latency.json`、`probe_short_text.json`、`verification_summary_hybrid_short.json` 与 `verifications/hybrid_short_{1,2}.json`。

**边界（如实）**：`hybrid` 正确率 91.67% 距 90% 门槛只差 1 道题，题目难度变化或简答题关键词判分差异都可能让它跌破，建议定期重跑验收；自编卷是**可复现的工程验收基准**，不等价于标准化能力认证。

### 关于「≥90% 正确率」

达标数据来自本项目自编的 60 题模拟卷（托福风格 + 通用学术，答案唯一明确），**只靠模型自身推理，不联网、不搜题库**。需明确：正确率强依赖模型能力与题目难度，本地 3B 模型在更难的真题级阅读上未必能保持 90%。可随时用 `/evaluate`（25 题）或 `/speed/verify`（60 题整卷）复测，也可切换到更强的模型（自带 API Key 或更大本地模型）。

### 关于「屏幕阅览 / 控制屏幕」

实现了 DOM 通道（无需拖文件，插件直接读页面结构送本机模型）与屏幕阅览通道（用户逐次主动授权捕获一帧）。**诚实边界**：浏览器扩展无法静默截屏、无法控制系统级鼠标键盘；且本地 `qwen2.5:3b` 是纯文本模型，不具备视觉识别能力，因此屏幕帧目前只在本机保存预览，需配置支持视觉的模型才能识别（`docs/PLAN.md` 已列入后续管线）。

### 关于「自带 API Key」

`provider=byok` 时题目会发往你填写的外部端点；Key 只写本机后端 `config.local.json`，**不进前端代码**。`GET /speed/byok/probe` 可探测端点、鉴权、响应格式与单次延迟，并给出**明确标注为外推**的预计值；真实 Key 到位后仍用同一个 `/speed/verify` 跑 60 题整卷判定。无 Key 时可运行 `python tools/mock_byok.py` 验证整条链路（配置切换 / Authorization / max_tokens / 答案解析），**mock 返回占位答案，其正确率与吞吐无评测意义**。

## API 一览

```
GET  /health  /models  /config  /profile  /profile/questions  /benchmark
GET  /speed/target  /speed/presets  /speed/history  /speed/byok/probe
POST /config  /answer  /evaluate  /profile  /profile/learn  /vision
POST /speed/preset  /speed/benchmark  /speed/verify
```

交互式文档：启动后端后访问 `http://127.0.0.1:8000/docs`。

## 复现速度验收

```bash
cd backend
python bench.py --grid --verify --score               # 8 组矩阵 + 60 题整卷验收
python tools/margin_probe.py                         # 判断题偏差 / 线程数 / chunk 初筛
python tools/chunk_probe2.py                         # 小 chunk 甜点 + KV cache 验证
python tools/tuple_probe.py                          # 紧凑格式可行性
python tools/verify_suite.py                         # 混合套件（slim×1 + balanced×3）
python tools/verify_suite.py --only balanced --repeat 3   # 单档位重复验收
python tools/verify_suite.py --only final --repeat 2      # 加固后复验
python tools/build_report.py                         # 汇总全部实测 JSON 生成报告
```

设置中心第 6 项与网页版「速度达标验收」提供等价的图形化入口（换算门槛 / 应用档位 / 整卷验收 / 查看报告），切换档位**不需要任何新的浏览器权限**。整卷验收会在本机 CPU 连续推理 60 道自编题约 1–2 分钟，期间本机可能变慢；题目只存本机，不联网搜题、不上传。
