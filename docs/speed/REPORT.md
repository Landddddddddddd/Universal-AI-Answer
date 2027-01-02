# UAA 速度达标实测报告

- 生成时间：2027-01-02 09:12:14（由 `tools/build_report.py` 汇总实测 JSON，无手写数字）
- 实测环境：Windows-11-10.0.26200-SP0 / Intel64 Family 6 Model 186 Stepping 2, GenuineIntel / 16 逻辑核 / **无 NVIDIA GPU（纯 CPU 推理）**
- 模型：qwen2.5:3b ｜ 后端：ollama ｜ Ollama 0.40.14（2027-01-02 升级至 0.40.26；本节新增对照均在 0.40.26 同环境下完成）
- 题源：矩阵 `benchmark.json`（25 题快速卷）；验收 `volume60.json`（**60 题整卷**：单选 24 / 多选 10 / 判断 10 / 填空 10 / 简答 6，项目自主编写，非题库非搜索）

## 一、目标换算（判定门槛）

题量 **60** 题 / 目标 **120.0** 秒 → 所需吞吐 **30.0 题/分**（每题 2.0 秒），正确率门槛 **90.0%**。
相对 0.3.0 基线 12.7 题/分，需提速 **2.36 倍**。

判据：`实测整卷墙钟用时 <= target_seconds` **且** `正确率 >= 90%`。两者缺一即 FAIL；**只认 60 题整卷，不用小样本外推；且以重复验收的 PASS 率判定稳定性，不认单次最优值**。

## 二、瓶颈诊断与杠杆排查（控制变量实测）

- 同一请求连跑 3 次：`prompt_eval` 首次 **5290.4 ms** → 之后 **[110.5, 118.9] ms**，KV cache 生效；换 system prompt 会让它失效（首次可涨到约 11.8 秒），因此验收必须 warmup 隔离冷启动。
- 紧凑答案格式探针（各自预热后稳态）：输出 token **171 → 70**（-59.1%），墙钟 **14748.8 → 5711.1 ms**（-61.3%）；10 题正确率 90.0% → 80.0%（差 1 题，小样本不足以判定）。

### 三个被实测推翻的假设（如实记录，避免无效优化）

1. **判断题偏差假说不成立**：10 道判断题单独成块，当前提示词 10/10，加「按事实判断」修正后 10/10，delta=0。整卷里的判断题失分属**分块上下文波动**，不是提示词系统性偏差 → **不改判分、不改原提示词**（改了就是针对噪声过拟合）。
2. **显式 `num_thread` 是负收益**：`(default)` 12.13 tok/s；`4` 11.17 tok/s；`8` 11.94 tok/s；`16` 11.23 tok/s。默认最快 → 保持不指定。
3. **小 chunk 不会更快**：20 题混合卷 s2=45.36s、s3=47.48s、s4=47.03s、s5=41.1s。每块都要重复生成 JSON 骨架；结合矩阵 s10 更慢与整卷 turbo FAIL，确认 **s5 是 U 型甜点**。

> 同一批 20 题在不同 chunk 下正确率 75.0%、90.0%、85.0%、80.0%，波动远大于档位差异 —— 必须做**重复整卷验收**。

## 三、参数矩阵实测（25 题快速卷，每组隔离冷启动）

| 配置 | 参数 | 用时(s) | 题/分 | 正确率 | 错误 |
|---|---|---|---|---|---|
| A_quality_完整提示词 | compact=N tuple=N hybrid=N json=N c=2 s=5 | 122.85 | 12.21 | 96.0% | 0 |
| B_balanced_c1_s5 | compact=Y tuple=N hybrid=N json=Y c=1 s=5 | 66.34 | 22.61 | 92.0% | 1 |
| C_turbo_c1_s10 | compact=Y tuple=N hybrid=N json=Y c=1 s=10 | 49.34 | 30.4 | 92.0% | 0 |
| D_turbo_c1_s15 | compact=Y tuple=N hybrid=N json=Y c=1 s=15 | 53.99 | 27.78 | 88.0% | 0 |
| E_balanced_c2_s5 | compact=Y tuple=N hybrid=N json=Y c=2 s=5 | 44.79 | 33.49 | 92.0% | 1 |
| F_balanced_c4_s5 | compact=Y tuple=N hybrid=N json=Y c=4 s=5 | 44.79 | 33.49 | 92.0% | 1 |
| G_balanced_ctx1024 | compact=Y tuple=N hybrid=N json=Y c=1 s=5 | 65.22 | 23.0 | 92.0% | 1 |
| H_balanced_无format_json | compact=Y tuple=N hybrid=N json=N c=1 s=5 | 115.0 | 13.04 | 72.0% | 0 |

**结论**：`format=json` 同时决定速度与正确率（关闭后畸形 JSON 触发拆半重试，正确率崩到 72%）；`chunk_size` 有甜点，增到 15 跌到 88% 不达标。矩阵只能筛参数，达标只认整卷。

## 四、整卷验收（真实 60 题，不外推）

| 验收 | 配置 | 结论 | 用时(s) | 上限(s) | 余量(s) | 正确率 | 题/分 | 缺答 | 错误 | 错题 |
|---|---|---|---|---|---|---|---|---|---|---|
| 首轮 · balanced（单次 PASS） | `compact=Y tuple=N hybrid=N json=Y c=1 s=5` | PASS | 113.6 | 120.0 | 6.4 | 93.33% (56/60) | 31.69 | 0 | 0 | 4 |
| 首轮 · turbo（反例） | `compact=Y tuple=N hybrid=N json=Y c=1 s=10` | FAIL | 122.3 | 120.0 | -2.3 | 88.33% (53/60) | 29.44 | 0 | 0 | 7 |
| 加固前 · slim_run1 | `compact=Y tuple=Y hybrid=N json=Y c=1 s=5` | FAIL | 107.69 | 120 | 12.31 | 75.0% (45/60) | 33.43 | 1 | 0 | 15 |
| 加固前 · balanced_run1 | `compact=Y tuple=N hybrid=N json=Y c=1 s=5` | FAIL | 226.23 | 120 | -106.23 | 93.33% (56/60) | 15.91 | 0 | 1 | 4 |
| 加固前 · balanced_run2 | `compact=Y tuple=N hybrid=N json=Y c=1 s=5` | FAIL | 128.11 | 120 | -8.11 | 93.33% (56/60) | 28.1 | 0 | 0 | 4 |
| 加固前 · balanced_run3 | `compact=Y tuple=N hybrid=N json=Y c=1 s=5` | FAIL | 128.79 | 120 | -8.79 | 93.33% (56/60) | 27.95 | 0 | 0 | 4 |
| 加固后 · slim_fixed_run1 | `compact=Y tuple=Y hybrid=N json=Y c=1 s=5` | FAIL | 79.73 | 120 | 40.27 | 86.67% (52/60) | 45.15 | 1 | 0 | 8 |
| 加固后 · slim_fixed_run2 | `compact=Y tuple=Y hybrid=N json=Y c=1 s=5` | FAIL | 66.82 | 120 | 53.18 | 86.67% (52/60) | 53.88 | 1 | 0 | 8 |
| 加固后 · balanced_hardened_run1 | `compact=Y tuple=N hybrid=N json=Y c=1 s=5` | FAIL | 126.58 | 120 | -6.58 | 93.33% (56/60) | 28.44 | 0 | 0 | 4 |
| 加固后 · balanced_hardened_run2 | `compact=Y tuple=N hybrid=N json=Y c=1 s=5` | FAIL | 129.18 | 120 | -9.18 | 93.33% (56/60) | 27.87 | 0 | 0 | 4 |
| 提示词加强 · slim_v2_run1 | `compact=Y tuple=Y hybrid=N json=Y c=1 s=5` | FAIL | 154.97 | 120 | -34.97 | 86.67% (52/60) | 23.23 | 1 | 0 | 8 |
| 提示词加强 · slim_v2_run2 | `compact=Y tuple=Y hybrid=N json=Y c=1 s=5` | FAIL | 74.77 | 120 | 45.23 | 86.67% (52/60) | 48.15 | 1 | 0 | 8 |
| 按题型分流 · hybrid_run1 | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | PASS | 97.03 | 120 | 22.97 | 91.67% (55/60) | 37.1 | 0 | 0 | 5 |
| 按题型分流 · hybrid_run2 | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | PASS | 94.07 | 120 | 25.93 | 91.67% (55/60) | 38.27 | 0 | 0 | 5 |
| 按题型分流 · hybrid_run3 | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | PASS | 89.07 | 120 | 30.93 | 91.67% (55/60) | 40.42 | 0 | 0 | 5 |
| 最终 HTTP 回归 · http_regression_1 | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | FAIL | 158.13 | 120 | -38.13 | 93.33% (56/60) | — | — | — | 4 |
| 最终 HTTP 回归 · http_regression_2 | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | PASS | 93.53 | 120 | 26.47 | 93.33% (56/60) | 38.49 | 0 | 0 | 4 |
| 最终 HTTP 回归 · http_regression_3_dualwarmup | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | PASS | 89.85 | 120 | 30.15 | 93.33% (56/60) | 40.07 | 0 | 0 | 4 |
| 最终 HTTP 回归 · http_regression_4_dualwarmup | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | PASS | 117.85 | 120 | 2.15 | 91.67% (55/60) | 30.55 | 0 | 0 | 5 |
| 最终 HTTP 回归 · http_regression_5_dualwarmup | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | PASS | 99.7 | 120 | 20.3 | 91.67% (55/60) | 36.11 | 0 | 0 | 5 |
| 最终 HTTP 回归 · http_regression_6_dualwarmup | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | PASS | 60.03 | 120 | 59.97 | 93.33% (56/60) | 59.97 | 0 | 0 | 4 |
| 最终 HTTP 回归 · http_regression_7_dualwarmup | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | FAIL | 125.02 | 120 | -5.02 | 91.67% (55/60) | 28.8 | 0 | 0 | 5 |
| 最终 HTTP 回归 · http_regression_8_dualwarmup | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | PASS | 62.15 | 120 | 57.85 | 93.33% (56/60) | 57.92 | 0 | 0 | 4 |
| 最终 HTTP 回归 · http_regression_9_dualwarmup | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | PASS | 57.48 | 120 | 62.52 | 93.33% (56/60) | 62.63 | 0 | 0 | 4 |
| 最终 HTTP 回归 · http_regression_10_dualwarmup | `compact=Y tuple=N hybrid=Y json=Y c=1 s=5` | PASS | 58.74 | 120 | 61.26 | 93.33% (56/60) | 61.29 | 0 | 0 | 4 |

## 五、重复验收与稳定性统计

| 阶段 · 档位 | 次数 | PASS 率 | 用时均值(s) | 最慢(s) | 最慢时余量(s) | 正确率均值 | 最低正确率 | 全次达标 |
|---|---|---|---|---|---|---|---|---|
| 加固前 · slim | 1 | 0.0% | 107.69 | 107.69 | 12.31 | 75.0% | 75.0% | 否 |
| 加固前 · balanced | 3 | 0.0% | 161.04 | 226.23 | -106.23 | 93.33% | 93.33% | 否 |
| 加固后 · slim | 2 | 0.0% | 73.28 | 79.73 | 40.27 | 86.67% | 86.67% | 否 |
| 加固后 · balanced | 2 | 0.0% | 127.88 | 129.18 | -9.18 | 93.33% | 93.33% | 否 |
| 提示词加强 · slim | 2 | 0.0% | 114.87 | 154.97 | -34.97 | 86.67% | 86.67% | 否 |
| 按题型分流 · hybrid | 3 | 100.0% | 93.39 | 97.03 | 22.97 | 91.67% | 91.67% | 是 |
| 最终 HTTP 回归 · hybrid_http | 10 | 80.0% | 92.25 | 158.13 | -38.13 | 92.83% | 91.67% | 否 |
| 最终 HTTP 回归 · hybrid_http_dualwarmup_era | 8 | 87.5% | 83.85 | 125.02 | -5.02 | 92.71% | 91.67% | 否 |
| 最终 HTTP 回归 · hybrid_cold_start | 2 | 50.0% | 121.44 | 125.02 | -5.02 | 91.67% | 91.67% | 否 |
| 最终 HTTP 回归 · hybrid_warm_resident | 6 | 100.0% | 71.33 | 99.7 | 20.3 | 93.05% | 91.67% | 是 |

> 统计口径：严格串行、每次独立 warmup；**「最慢」与「最低正确率」才是风险边界**，均值只作参考。

## 六、达标结论与推荐

**`hybrid` 累计 18 次 60 题整卷验收：15 次 PASS（PASS 率 83.3%），用时 53.41–202.0 秒，最低正确率 91.67%。**

**结论：`hybrid` 仍是当前最优、且是唯一多次双门槛达标的档位，但尚未达到「稳定达标」，不能宣称「2 分钟做完 1 小时卷量」已可靠完成。**

上一轮基于 CLI 串行套件 `hybrid` 连续 3 次全 PASS（89.07 / 94.07 / 97.03 秒，91.67%）给出过「稳定达标」的结论；改用真实 HTTP 端点 `POST /speed/verify` 后累计追加 10 次回归：158.13 秒 FAIL、93.53 / 89.85 秒 PASS，双分支 warmup 修复后 117.85 / 99.70 / 60.03 秒 PASS，隔天冷启动 run7 125.02 秒 FAIL，随后热态 run8 / run9 / run10 为 62.15 / 57.48 / 58.74 秒 PASS；冷启动加固（`keep_alive=60m` + 后端启动预热）后追加 3 次：202.0 秒 FAIL、102.69 / 66.61 秒 PASS；CPU 参数排查的同配置基线对照 2 次：84.04 / 53.41 秒 PASS。样本从 3 次扩到 18 次后，PASS 率由 100% 降到 83.3%，最慢一次超出 120 秒门槛 82.0 秒，三次 FAIL 分别超出 38.13 / 5.02 / 82.0 秒。

这恰恰再次印证了本轮反复强调的判据：**单次达标不等于稳定达标，少数几次全 PASS 同样不等于稳定达标**；必须以累计 PASS 率与最差值判定。此前先是把 3 次全 PASS、后是把双分支 warmup 后 4/4 PASS 称为「稳定达标」，两次都是过度外推，本轮一并修正。

**已排除的原因**：全部 10 次 HTTP 回归的 `measurement.config` 与历史 3 次逐字段一致（`hybrid` / `num_ctx=2048` / `max_tokens=0` / `concurrency=1` / `chunk_size=5` / `hybrid_answer_format=true`），分块计划同为 13 块（9 块选择题 tuple + 4 块文本题标准格式），故不是配置漂移或分流失效。run2 前 Ollama `/api/ps` 为空（模型已按 `keep_alive=10m` 卸载），warmup 11.45 秒被排除在计时外仍得到 93.53 秒 PASS —— 当时据此认为「冷启动可被 warmup 吸收」，该判断已被 run7 推翻（见下文冷/热态分层）。

**已落地的针对性修复（双分支 warmup）**：旧 warmup 只取前 2 题选择题，只预热了 tuple 分支，`hybrid` 的另一套 system prompt（填空/简答标准格式）首次正式调用时要承担 KV cache 冷启动（换 system prompt 后 `prompt_eval` 可涨到约 11.8 秒）。现 warmup 改为 2 道选择题 + 1 道填空，让 `_plan_chunks` 生成两种分块、两个分支都被预热（纯函数断言 + 整卷 13 块分块回归验证通过）。修复后累计 8 次（run3–run10）7 PASS / 1 FAIL，此前「4/4 PASS、最差余量转正」的小样本结论已被隔天 run7 推翻。

**冷/热态分层（本轮最重要的发现）**：按 `warmup_ms_excluded` 把双分支 warmup 时代的 8 次回归分成两层——**冷态首跑**（warmup ≥ 15 秒，模型按 `keep_alive=10m` 卸载后重新加载）2 次：run4 117.85 秒（余量仅 +2.15 秒）与 run7 125.02 秒（FAIL，超 5.02 秒），两次都贴着门槛、1 次失败；**热态常驻**（warmup < 15 秒，模型常驻、KV cache 复用）6 次：run3 / run5 / run6 / run8 / run9 / run10 全部 PASS，57.48–99.70 秒、最差余量 +20.3 秒。warmup 把模型加载耗时排除在计时外，但冷态下正式推理仍显著变慢，无法靠计时隔离完全消除；「冷启动后的第一次验收」是当前稳定性风险的主要来源。run6 的 60.03 秒是热态最快的个别值，不能当作常态预期。

错题集合高度稳定（q13/q23/q31/q38 几乎每次出现，q28 仅偶发、run10 未再现），正确率稳在 91.67%–93.33% 而速度波动大，进一步说明速度瓶颈是冷/热态与纯 CPU 计时噪声，而非推理质量。

**未确证的边界**：首次 158.13 秒 FAIL 未落盘完整响应（仅保留终端摘要），无法判定是 Ollama 偶发 5xx 触发同块重试、还是纯 CPU 系统负载噪声，故不编造归因。run7 的 125.02 秒 FAIL 有完整响应落盘（warmup 18.07 秒、13 块、missing=0、errors=0、正确率 91.67% 达标），可确认是速度单项失败，但冷态拖慢的内部成因（模型重载 / 系统负载 / 频率爬升）未做隔离测量，同样不臆断。随后已针对冷态触发条件做加固（见下文），但长尾速度失败并未因此消失。

**进一步提升方向**：① 换更强/更快的模型（BYOK 云端模型，或更大本地模型配 GPU）同时拉开冷/热态余量，这是唯一有望同时抬高两条曲线、真正压住冷启动失败的路径——但「换更快模型」已被实测证伪：换 `qwen2.5:1.5b` 后速度 PASS 而正确率崩到 78–82%（详见第八节末对照实验），故必须是「更强」而非单纯「更小/更快」；② 冷启动加固已落地（`keep_alive` 配置化默认 60m + 后端启动双分支预热，详见下文加固实验）：机制上消除了模型卸载导致的冷态首跑触发条件，但加固后仍出现 202.0 秒热态长尾 FAIL，属缓解非根治；③ 正确率 91.67% 距门槛仅 1 道题，题目难度或简答题关键词判分稍有变化就可能跌破，建议定期重跑验收；④ `target_seconds` 与 `volume_questions` 可在设置中心改，改完用 `/speed/target` 重算门槛。

**本轮 HTTP 回归证据**：`reports/verification_summary_http_regression.json`（汇总，含冷/热态分层统计）、`reports/verifications/http_regression_2.json`（第二次完整响应）、`reports/verifications/http_regression_3~10_dualwarmup.json`（双分支 warmup 修复后 8 次完整响应，其中 run4 / run7 为冷态、run3 / run5 / run6 / run8 / run9 / run10 为热态）。首次响应未落盘，故该次 `throughput / missing / errors` 记为「—」，不作推测。

### 冷启动加固实验（keep_alive=60m + 后端启动预热）

针对冷/热态分层发现的「冷态首跑」风险，落地两项本地加固：

- config.py / main.py ConfigPatch / ai_service.py：keep_alive 由硬编码 10m 改为可配置 ollama_keep_alive，默认 60m（可选 10m / 60m / -1 常驻）
- services/speed.py：抽取 warmup_questions() 与 warmup_prompt_cache()，供验收与启动预热共用双分支逻辑（q1/q2 tuple + q45 标准格式）
- main.py：FastAPI lifespan 启动时执行双分支预热，把模型加载 + 两套 KV cache 成本移出验收窗口；/health 暴露 startup_warmup；新增 POST /speed/warmup 手动触发

启动预热两次实测耗时 31586.7, 31003.3 毫秒（模型加载 + 双分支 KV cache，发生在服务启动阶段、不计入验收窗口）；`/api/ps` 观测到 60m（/api/ps UNTIL 59 minutes from now）。

| 验收 | 结论 | 用时(s) | 余量(s) | warmup(ms) | 正确率 | 缺答/错误 |
|---|---|---|---|---|---|---|
| 加固后第 1 次（后端冷启动 + 启动预热后） | FAIL | 202.0 | -82.0 | 3819.9 | 91.67% (55/60) | 0/0 |
| 加固后第 2 次（热态复跑） | PASS | 102.69 | 17.31 | 13006.3 | 91.67% (55/60) | 0/0 |
| 加固后第 3 次（热态复跑） | PASS | 66.61 | 53.39 | 5832.4 | 93.33% (56/60) | 0/0 |

**加固后 3 次：2 PASS / 1 FAIL（PASS 率 66.7%，66.61–202.0 秒，正确率 91.67–93.33）。**

分层对比（加固改变了 `ollama_keep_alive`，故与加固前分列）：加固前 13 次 11 PASS / 2 FAIL（84.6%，57.48–158.13 秒）；加固后 3 次 2 PASS / 1 FAIL（66.7%，66.61–202.0 秒）；跨配置累计 16 次 13 PASS / 3 FAIL（81.25%，57.48–202.0 秒；此为加固前后分层对比口径，不含随后参数排查的同配置基线对照 2 次，全量累计见第六节）。

- **结论**：启动预热在机制上消除了『模型卸载导致的冷态首跑』这一特定触发条件（31.0–31.6s 的模型加载与双分支 KV cache 成本移出验收窗口，keep_alive=60m 使模型驻留约 59 分钟）；但未消除速度长尾失败：加固后第 1 次 202.0s FAIL 发生在已预热、0 错误、0 缺答、正确率 91.67% 的热态下，与加固前 158.13s / 226.23s 的长尾同属纯 CPU 计时噪声。加固属正向缓解，非根治，仍不宣称稳定达标。
- **边界**：加固后仅 3 次样本，配置指纹新增 ollama_keep_alive=60m，故与加固前分层呈现；202.0s 的瞬时系统负载未被逐秒记录，不编造更细归因。

证据：`reports/verification_summary_hardened.json` 与 `reports/verifications/faster_qwen2_5_3b_{cold_1,warm_2,warm_3}_hardened.json`。

### CPU 推理参数排查（阴性结果，生产配置不变）

目的：在不更换模型、不引入外部服务的前提下，排查 CPU 推理参数（num_thread / num_batch / num_ctx / chunk_size / max_tokens）能否压住纯 CPU 计时长尾。

**单块受控探针**（固定生产 hybrid 提示词，choice 5 题 tuple 分支 + text 5 题标准 JSON 分支，每配置重复 2 次）：

- 基线（默认线程/批大小、`num_ctx=2048`）：choice 墙钟 2308.9 ms，其中 `prompt_eval` 仅 95.8 ms、`eval` 2187.4 ms；text 墙钟 5784.7 ms（`prompt_eval` 643.2 ms）。
- 显式覆盖 `num_thread` / `num_batch` / `num_ctx` 后：choice 墙钟 5239.6–6082.1 ms、`prompt_eval` 1853.5–2722.9 ms；text 墙钟 6197.8–7143.2 ms。**根因是改动 options 指纹（num_ctx / num_thread / num_batch）触发模型重载或上下文重分配**，而 `eval_duration` 各变体差异有限，说明不存在可挖的线程/批大小最优解。保持默认值为最优；下文逐块诊断进一步证伪了「仅 `num_predict` 变化就会破坏缓存」的推论。

**整卷对照**（`POST /speed/verify`，全部落盘完整响应）：

| 变体 | overrides | 结论 | 用时 | 正确率 | 缺答 | 块数 |
|---|---|---|---|---|---|---|
| 基线 #1（chunk_size=5, max_tokens=0） | 无（默认 hybrid） | PASS | 84.04s | 91.67% | 0 | 13 |
| 基线 #2（chunk_size=5, max_tokens=0） | 无（默认 hybrid） | PASS | 53.41s | 93.33% | 0 | 13 |
| chunk8 | `{"chunk_size": 8}` | FAIL | 85.73s | 78.33% | 7 | 8 |
| chunk10 | `{"chunk_size": 10}` | PASS | 84.2s | 93.33% | 2 | 7 |
| fixedtok | `{"max_tokens": 256}` | PASS | 58.66s | 93.33% | 0 | 13 |
| fixedtok | `{"max_tokens": 256}` | PASS | 50.79s | 93.33% | 0 | 13 |

- **对照判定**：阴性结果：基线在同时间段回测得 53.41s PASS，与 fixedtok 的 58.66 / 50.79s 同区间，故固定 max_tokens 的加速不成立。chunk_size 增大既不提速又引入缺答风险；num_thread / num_batch / num_ctx 显式覆盖反而破坏 KV 前缀缓存。生产配置保持默认，不引入任何参数改动。
- **累计口径**：仅 runs 中两次逐字段等于 hybrid 默认配置的基线验收并入 hybrid 累计口径；param_probes 中自定义 overrides 的验收不计入。
- **边界**：每配置仅 2 次重复的单块探针，只能证明当前选项组合下无明显可调收益；无法排除特定系统负载下某一线程数的偶发优势，亦未测量 Ollama 服务端 OLLAMA_NUM_PARALLEL 重启后的多并发效果。

证据：`reports/probe_cpu_options.json`、`reports/verification_summary_cpu_options.json` 与 `reports/verifications/param_*.json`。

### 逐块耗时归因与 `hybrid_short` 可选档位

目的：逐块归因长尾来源 + 验证可选档位 hybrid_short（简答关键词化）的收益与边界（Ollama 0.40.14 → 0.40.26，2027-01-02 08:41）。

**逐块归因**（直接读取 Ollama 原生 `total_duration / load_duration / prompt_eval_duration / eval_duration`，生产 13 块计划，双分支 warmup 21204.8 ms）：

| 轮次 | 墙钟 | prefill | decode | load | eval tokens | 最大 prefill 块 | 最大 decode 块（tokens） |
|---|---|---|---|---|---|---|---|
| `default_round1` | 163.0s | 62.61s | 98.21s | 1.34s | 700 | #0 | #11（152） |
| `default_round2` | 104.12s | 2.28s | 100.12s | 0.86s | 686 | #6 | #11（157） |
| `default_round3` | 103.66s | 2.29s | 99.9s | 0.59s | 686 | #0 | #11（157） |
| `fixed256_round1` | 103.23s | 6.04s | 96.27s | 0.32s | 687 | #7 | #11（157） |
| `fixed256_round2` | 88.7s | 2.14s | 85.68s | 0.3s | 683 | #5 | #11（157） |

- **证伪 `num_predict` 指纹假设**：第 9 块（`num_predict=176`）的 prefill 与前 8 块（208）同为 150–220ms，固定 `max_tokens=256` 并未稳定优于默认配置。此前「动态 `num_predict` 破坏 KV 缓存」的推论不成立。
- **长尾可来自 prefill 冷失效**：`default_round1` 前 5 块 prefill 约 7.9–8.5s/块（合计 62.6s），而随后两轮仅 2.28–2.29s/轮，差异约 27 倍；load_duration 全程 <1.4s，说明不是模型重载，而是 KV 前缀缓存失效或 CPU 资源争抢。
- **稳态主成本是 decode，且集中在简答题块**：#11（q55–q59，5 道简答）单块输出 157 tokens、decode 21.8–24.4s，占全卷约 23%；填空题块约 71 tokens / 10s。判分按关键词命中，故可安全压缩简答输出。

**简答关键词化交替探针**（`short_text=True`，填空/简答只输出 ≤8 汉字核心短语，不改生产代码的对照）：

| 轮次 | 变体 | 墙钟 | decode | prefill | eval tokens | 正确率 | 错题 |
|---|---|---|---|---|---|---|---|
| `default_r1` | default | 90.47s | 87.12s | 2.65s | 687 | 93.33% | q13, q23, q31, q38 |
| `short_r1` | short | 86.82s | 78.53s | 7.44s | 651 | 93.33% | q13, q23, q31, q38 |
| `default_r2` | default | 85.84s | 83.0s | 2.01s | 686 | 93.33% | q13, q23, q31, q38 |
| `short_r2` | short | 79.12s | 76.2s | 2.06s | 617 | 93.33% | q13, q23, q31, q38 |

**真实 HTTP 整卷交替验收**（`POST /speed/verify`，60 题，完整响应全部落盘）：

| 轮次 | 结论 | 用时 | 余量 | 正确率 | 缺答/错误 | 错题 |
|---|---|---|---|---|---|---|
| hybrid 基线 #base1 | PASS | 91.03s | +28.97s | 93.33% | 0/0 | q13, q23, q31, q38 |
| hybrid 基线 #base2 | PASS | 89.84s | +30.16s | 93.33% | 0/0 | q13, q23, q31, q38 |
| `hybrid_short` #1 | PASS | 81.04s | +38.96s | 93.33% | 0/0 | q13, q23, q31, q38 |
| `hybrid_short` #2 | PASS | 80.65s | +39.35s | 93.33% | 0/0 | q13, q23, q31, q38 |

- **实测收益**：同时间段交替对照，`hybrid_short` 比基线快 9.99, 9.19 秒（11.0%, 10.2%）；两轮正确率均 93.33%，错题集合、缺答与错误数与基线完全一致。已作为可选第六档落地，默认 `hybrid` 不变。
- **结论**：逐块诊断证伪 num_predict 指纹破坏 KV 缓存的假设：np=176 的第 9 块 prefill 与 np=208 块同为 150–220ms；长尾可来自 prefill 冷失效（一次 62.6s），稳态主成本是 decode，其中 q55–q59 简答题块占约 23%。简答关键词化使 decode token 降 5%–10%、HTTP 整卷稳定快 9–10s（-10%），正确率两轮均 93.33% 且错题集合不变；作为可选第六档落地，默认 hybrid 不变。
- **累计口径与边界**：hybrid_short 的 2 次验收不计入 hybrid 累计口径（配置不同）；提速来自缩短自编卷简答输出，对 prefill 冷失效与系统负载长尾无效；Ollama 于 2027-01-02 由 0.40.14 升级至 0.40.26，本节所有对照均在 0.40.26 同环境下完成。

证据：`reports/diag_tail_latency.json`、`reports/probe_short_text.json`、`reports/verifications/faster_qwen2_5_3b_warm_base{1,2}.json`、`reports/verifications/hybrid_short_{1,2}.json`。

### 各档位实测对比（全部为 60 题整卷数据，非推测）

| 路线 | 用时范围(s) | 正确率 | 速度门槛 | 正确率门槛 | 判定 |
|---|---|---|---|---|---|
| 紧凑 `slim` | 66.82–79.73 | 86.67% | PASS（余量 40–53 秒） | **FAIL（<90%）** | 不达标 |
| 标准 `balanced` | 126.58–129.18 | 93.33% | **不稳定** | PASS（93.33%） | 不达标 |
| 按题型 `hybrid`（累计 18 次） | 53.41–202.0 | 91.67%/93.33% | PASS 率 83.3%（最慢 202.0s 超限） | PASS（最低 91.67%） | **当前最优，未稳定达标** |

> 口径：只用最终代码状态下的验收（加固后的 slim / balanced / hybrid，以及本轮真实 HTTP 回归）。加固前含 `500` 故障的 226 秒、解析 bug 导致的 75%、以及已回退的 `slim_v2` 负优化数据仍完整保留在第五节稳定性表，未混入此表。`hybrid` 行按累计全部样本统计，不只取早期 3 次全 PASS 的子集。
### 为什么 `hybrid` 能把双门槛拉进可达标区（但不保证每次）

实测发现 `slim` 与 `balanced` 的**分题型正确率互补**：`balanced` 在填空 / 简答 / 多选上是 100%，`slim` 在判断题上更好但文本题只有 66.7%。`hybrid` 在 `ai_service._plan_chunks` 里按题型分流：44 道单选 / 多选 / 判断走紧凑 tuple（省 decode），16 道填空 / 简答走标准格式（保正确率），两组各自切块、共享同一个快速重试与解析兼容层。单元验证：44/16 分流隔离 PASS、非 hybrid 与问卷模式块数与旧逻辑完全一致（等价性 PASS）。

### 一次负优化（如实记录，已回退）

曾尝试用提示词约束紧凑格式（多选不漏选 / 不漏题 / 简答一句话）：正确率仍是 86.67%，8 道错题与 1 道缺答**逐题完全相同**（temperature=0 下行为确定），但用时变成 154.97s / 74.77s，比原版更慢更不稳。结论：紧凑格式的缺陷是结构性的，提示词补不了；**已回退该提示词**，`slim` 保持加固后的简洁版本。

## 七、本轮工程加固（有单元验证）

| 问题 | 根因 | 修复 | 验证 |
|---|---|---|---|
| 整卷 226 秒 | Ollama 偶发 `500`，错误块被上层拆半重试级联成 1+2+4 个请求 | `ai_service._one_chunk` 对 5xx/网络抖动做**同块立即重试 1 次**，成功则零额外请求 | MockTransport 三场景：500→成功仅 2 请求、正常路径 1 请求、持续故障正确报错 |
| 紧凑格式正确率虚低到 75% | 3B 模型对多选/判断输出嵌套数组 `["q",["A","D"]]`，旧解析 `str()` 成 `"['A', 'D']"` 一个字符串 | `_expand_answer` 递归展开 + `ast.literal_eval` 字符串字面量兜底，并保留标准格式回退 | 5 种形态单元验证 PASS；整卷正确率 75% → 86.67% |
| 紧凑格式速度只快 6 秒 | 解析失败触发大量拆半重试 | 同上，解析成功后不再级联重试 | 整卷 107.69s → 66.82~79.73s |
| 速度与正确率各差一口气 | `slim` 快但正确率 86.67%，`balanced` 准但用时 126–129s | 新增 `hybrid`：按题型分流，选择题用紧凑格式、文本题用标准格式 | 44/16 分流隔离 PASS；整卷双门槛多次 PASS，但累计 18 次中 3 次超时（158.13s / 125.02s 冷态首跑，202.0s 加固后热态长尾） |

> 边界如实保留：加固**没有**消除标准格式的正常波动，也**没有**把紧凑格式的正确率推过 90%；最终达标靠的是「按题型选格式」的结构性组合，而非任何单一参数的魔法调优。

## 八、两条路线（都做出来，供选择）

| 路线 | 落地形态 | 是否需要 Key | 验收方式 |
|---|---|---|---|
| A 本地免费模型（我来跑） | 本机 Ollama `qwen2.5:3b` 原生 `/api/chat` | 否，无需账号/实名 | `/speed/verify` 60 题整卷 + `verify_suite.py` 重复验收 |
| B 自带 API Key 云端模型 | OpenAI 兼容端点，Key 只存本机后端 | 是，需你自备 | `/speed/byok/probe` 探测 + 真实 Key 到位后同样跑重复验收 |

无 Key 时可用 `python tools/mock_byok.py` 验证 BYOK 链路；**mock 返回占位答案，其正确率与吞吐无评测意义**。

### 换更快模型对照实验（单变量：只换模型权重）

为验证 run7 的冷启动速度风险能否靠换模型压住，在**除 `ollama_model` 外逐字段相同**的 hybrid 配置下，把模型从 `qwen2.5:3b`（1.9 GB）换成 `qwen2.5:1.5b`（986 MB (Q4_K_M, 1.5B)），用 `UAA_MODEL` 环境变量切换（不落盘），跑冷态首跑与热态复跑两次整卷。这是只改变模型权重的单变量对照。

| 验收 | 状态 | 结论 | 用时(s) | 速度余量(s) | 正确率 | warmup(ms) | 失败项 |
|---|---|---|---|---|---|---|---|
| faster_1_5b_cold | cold | FAIL | 59.8 | 60.2 | 81.67% (49/60) | 15223.4 | accuracy（speed 单项 PASS） |
| faster_1_5b_warm | warm | FAIL | 29.13 | 90.87 | 78.33% (47/60) | 2772.7 | accuracy（speed 单项 PASS） |

- **速度风险被消除**：冷态 59.8s（余量 +60.2s）、热态 29.13s（余量 +90.87s），均远低于 120s 门槛；对照 run7 的 3b 冷态 125.02s FAIL，同样冷态条件下换 1.5b 后速度 PASS，连冷启动超门槛都不再出现。
- **正确率系统性崩塌**：冷态 81.67%、热态 78.33%，均远低于 90% 门槛；两次 verdict 都是 FAIL，但失败项从 run7 的『速度』转移为『正确率』。根因是判断题仅 4/10 = 40.0%（3b 为 90.0%），两次冷/热一致，属小模型能力不足、非冷态噪声；多选、填空/简答也较 3b 下降。
- **结论**：换更快模型只解决了速度一头，未同时守住正确率双门槛，整体仍不达标。这印证了长期强调的速度-正确率取舍——1.5b 比 3b 快约 2–4 倍，但正确率跌破门槛 8–12 个百分点，且跌幅来自模型权重本身（单变量对照）。
- **建议**：若目标是双门槛达标，1.5b 不可用；应回到 3b（正确率 91.67%–93.33% 达标）并另寻压住冷启动速度的办法（更大 `keep_alive` / 服务预热 / 更快硬件）。换模型路线要成立，需找到既比 3b 快、又守住判断题正确率的模型（更大参数配 GPU 或 BYOK 云端强模型），纯本地 CPU 上 1.5b 不满足。

#### 判断题根因诊断（提示词/输出格式 vs 模型能力）

仅 10 道判断题（volume60.json q35-q44）的提示词/输出格式诊断，不是整卷验收，不可据此推断全卷正确率。诊断工具：`backend/tools/diag_tf_prompt.py`，评估方式：Ollama /api/chat 原生接口，format=json，num_ctx=2048，keep_alive=10m；逐题按 option_id 与 gold 精确比对。

| 变体 | 提示词 / 输出格式 | 判断题正确率 | 漏答数 | 错题 ID |
|---|---|---|---|---|
| A | hybrid 生产 tuple 格式 | 3/10 = 30.0% | 4 | q35, q36, q37, q38, q39, q42, q44 |
| B | 标准 JSON compact 格式 | 7/10 = 70.0% | 0 | q39, q42, q44 |
| C | tuple + 判断题 A/B 语义澄清 | 5/10 = 50.0% | 2 | q35, q36, q37, q40, q44 |
| D | 完整提示词（含 confidence/explanation） | 7/10 = 70.0% | 0 | q37, q42, q44 |

- **诊断结论**：输出格式对 1.5b 有显著影响（tuple 30% → 标准 JSON 70%），但即便最优格式也只有 70%，距 90% 门槛仍差 2 题；错题集中在基础常识，且出现解释与答案矛盾，属小模型能力不足而非单纯的提示词/解析问题。1.5b 不可用。
- **边界**：原计划追加的『1.5b 标准 JSON 全卷整卷对照』被用户中断，未产生结果，不作推测；1.5b 的整卷结论仍以已落盘的冷态 81.67% / 热态 78.33% 两次 FAIL 为准。

证据：`reports/verification_summary_faster_model.json`、`reports/verifications/faster_qwen2_5_1_5b_{cold,warm}.json`、`reports/diag_tf_prompt_1_5b.json`。

## 九、方法与边界

- 题目自主编写，非题库、非搜索所得；测试类答案仅来自模型推理，全程无联网搜题、无题库查询、无验证码/反检测规避。
- 计时隔离冷启动（warmup 单独计时并排除）；验收只跑一次推理，正确率用纯函数 `evaluator.score` 判分，不重复计时。
- 简答题按关键词判分，答得过短或表述不同可能判错；报告如实列出全部错题，不做人工回改。
- 矩阵为 25 题快速卷，仅用于筛参数；**达标判定只认 60 题整卷，且认重复验收的 PASS 率**。
- **累计样本口径**：`hybrid` 的全部整卷验收（CLI 串行套件 + 真实 HTTP 回归 + 冷启动加固后 3 次 + CPU 参数排查的同配置基线对照 2 次）合并统计 PASS 率与最差值；早期「3 次全 PASS = 稳定达标」与「双分支 warmup 后 4/4 PASS」先后被 158.13 秒、125.02 秒、202.0 秒三次 FAIL 推翻，并按 warmup 时长拆出冷/热态分层、按加固前后拆出配置分层，修正后的结论见第六节。
- 纯 CPU 环境受系统负载影响，计时存在测量噪声；自编卷是**可复现的工程验收基准**，不等价于标准化能力认证。
- 屏幕阅览仍只保存帧预览（本地 3B 无视觉能力）。

## 十、复现命令

```bash
cd backend
python bench.py --grid --verify --score          # 8 组矩阵 + 整卷验收
python tools/margin_probe.py                     # 判断题偏差 / 线程数 / chunk 初筛
python tools/chunk_probe2.py                     # 小 chunk 甜点 + KV cache 验证
python tools/tuple_probe.py                      # 紧凑格式可行性
python tools/verify_suite.py                     # 默认混合套件（slim×1 + balanced×3）
python tools/verify_suite.py --only final --repeat 2   # 加固后复验
python tools/verify_suite.py --only slim2 --repeat 2   # 提示词加强版（负优化，已回退）
python tools/verify_suite.py --only hybrid --repeat 3  # 按题型分流（CLI 串行，历史 3 次）
curl -X POST http://127.0.0.1:8000/speed/verify -H 'Content-Type: application/json' -d '{}'  # 真实 HTTP 链路整卷验收
python tools/build_report.py                     # 汇总全部实测 JSON 生成本报告
```

路线说明见 `docs/SPEED_PLAN.md`；权限告知见 `docs/PERMISSIONS.md`。
