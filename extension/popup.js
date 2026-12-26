// Universal AI Answer - popup 主逻辑 (v0.3)
// 完整链路：扫描 → 识别 → AI 答题 → 交付（自动填写 / 只给答案，两条都做）

const TYPE_LABEL = {
  single_choice: "单选题", multiple_choice: "多选题", true_false: "判断题",
  fill_blank: "填空题", short_answer: "简答题",
};

const $ = id => document.getElementById(id);
let S = { ...DEFAULTS };
let QUESTIONS = [];
let ANSWERS = [];
let CURRENT_TAB = "questions";

function send(action, payload = {}) {
  return new Promise(resolve => {
    chrome.runtime.sendMessage({ action, ...payload }, res => resolve(res || {}));
  });
}

function summary(text, err = false) {
  $("summary").textContent = text;
  $("summary").className = err ? "err" : "";
}

function renderCfg() {
  const bits = [
    `范围:${S.scope === "tab" ? "单页" : S.scope === "site" ? "当前站点" : "所有页面"}`,
    `交付:${S.delivery === "auto" ? "自动填写" : "只给答案"}`,
    `交卷:${S.autoSubmit ? "自动" : "手动"}`,
    `通道:${S.captureMode === "dom" ? "DOM" : "屏幕"}`,
    `模型:${S.provider === "ollama" ? "本地免费" : "自带Key"}`,
    `类型:${S.examMode ? "测试类" : "问卷类"}`,
  ];
  $("cfgbar").innerHTML = bits.map((b, i) =>
    `<span class="${i < 3 ? "hl" : ""}">${b}</span>`).join("");
}

function render() {
  if (CURRENT_TAB === "questions") renderQuestions();
  else renderAnswers();
}

function renderQuestions() {
  if (!QUESTIONS.length) { $("panel").innerHTML = '<div class="opts">暂无题目，先点「识别题目」。</div>'; return; }
  $("panel").innerHTML = QUESTIONS.map(q => {
    const opts = (q.options || []).map(o =>
      `${o.option_id}. ${o.label || "（空标签）"}`).join(" ｜ ");
    return `<div class="card">
      <div class="head"><span class="qid">${q.question_id}</span>
        <span class="badge">${TYPE_LABEL[q.type] || q.type}</span>
        <span class="conf">${q._tabId ? "标签页 " + q._tabId : ""}</span></div>
      <div class="stem ${q.stem ? "" : "empty"}">${q.stem || "（未识别到题干）"}</div>
      ${opts ? `<div class="opts">${opts}</div>` : `<div class="opts">[${q.target?.input_type || "文本输入"}]</div>`}
    </div>`;
  }).join("");
}

function renderAnswers() {
  if (!ANSWERS.length) { $("panel").innerHTML = '<div class="opts">暂无答案，先点「AI 答题」。</div>'; return; }
  const qmap = {};
  for (const q of QUESTIONS) qmap[q.question_id] = q;
  $("panel").innerHTML = ANSWERS.map(a => {
    const q = qmap[a.question_id] || {};
    const ans = (a.answer || []).join("、");
    const low = (a.confidence ?? 0) < 0.6;
    return `<div class="card ${low ? "low" : ""} ${S.delivery === "manual" ? "manual" : ""}">
      <div class="head"><span class="qid">${a.question_id}</span>
        <span class="badge">${TYPE_LABEL[q.type] || q.type || ""}</span>
        <span class="conf">置信度 ${(a.confidence ?? 0).toFixed(2)}</span></div>
      <div class="stem">${q.stem || ""}</div>
      <div class="ans ${a.answer?.length ? "" : "miss"}">${a.answer?.length ? "答案：" + ans : "未生成答案"}</div>
      ${a.explanation ? `<div class="why">${a.explanation}</div>` : ""}
      ${low ? '<div class="why">⚠ 置信度较低，建议人工复核</div>' : ""}
    </div>`;
  }).join("");
}

async function doScan() {
  summary("正在扫描页面元素…");
  const r = await send("SCAN_PAGE");
  if (!r.success) return summary("扫描失败：" + r.error, true);
  const d = r.data;
  summary(`页面：${d.title}\n候选控件 ${d.elementCount} 个 · 选项组 ${(d.groups || []).length} 个。`);
  $("raw").textContent = JSON.stringify(d, null, 2);
  CURRENT_TAB = "questions";
  renderQuestions();
}

async function doParse() {
  summary("正在识别题目…");
  const r = S.scope === "tab" ? await send("PARSE_PAGE") : await send("PARSE_ALL");
  if (!r.success) return summary("识别失败：" + r.error, true);
  const d = r.data;
  // PARSE_PAGE 返回 {questions,...}；PARSE_ALL 也返回同结构
  QUESTIONS = (d.questions || []).map(q => ({ ...q, _tabId: q._tabId || null }));
  ANSWERS = [];
  const tabsNote = d.tabs
    ? `\n覆盖标签页 ${d.tabs.length} 个` + (d.tabs.filter(t => t.error).length ? `（${d.tabs.filter(t => t.error).length} 个失败）` : "")
    : "";
  summary(`页面：${d.title || "多标签页"}\n识别到 ${QUESTIONS.length} 道题目${tabsNote}`);
  $("raw").textContent = JSON.stringify(d, null, 2);
  CURRENT_TAB = "questions";
  render();
}

async function doAnswer() {
  if (!QUESTIONS.length) return summary("请先点「识别题目」。", true);
  summary(`正在答题（${QUESTIONS.length} 题，${S.provider === "ollama" ? "本地模型" : "外部端点"}）…`);
  const r = await send("ANSWER", { questions: QUESTIONS });
  if (!r.success) return summary("答题失败：" + r.error + "（后端是否已启动？）", true);
  const d = r.data;
  ANSWERS = d.answers || [];
  const low = ANSWERS.filter(a => (a.confidence ?? 0) < 0.6).length;
  summary(`完成 ${d.question_count} 题 · 耗时 ${(d.elapsed_ms / 1000).toFixed(1)}s · 模型 ${d.model} · 并发 ${d.concurrency}` +
    (low ? `\n${low} 题置信度偏低，建议复核` : "") +
    (d.errors?.length ? `\n${d.errors.length} 个分块出错（已自动拆半重试）` : ""));
  $("raw").textContent = JSON.stringify(d, null, 2);
  CURRENT_TAB = "answers";
  document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.t === "answers"));
  render();
}

async function doDeliver() {
  if (!ANSWERS.length) return summary("请先点「AI 答题」。", true);

  if (S.delivery === "manual") {
    // 路径 B：只提供答案，用户自己填
    CURRENT_TAB = "answers";
    document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.t === "answers"));
    render();
    return summary(`已列出 ${ANSWERS.length} 条答案与解析，请自行填写到页面（未写入任何控件）。`);
  }

  // 路径 A：自动填写（+ 可选自动交卷）
  let autoSubmit = false;
  if (S.autoSubmit) {
    const allow = confirm(
      "【交卷确认】\n\n设置中已开启自动交卷。填写完成后将自动点击页面提交按钮。\n\n" +
      "请确认这是你有权操作的练习/模拟卷/问卷，且不用于正式考试或受监考测评。\n\n是否继续？"
    );
    if (!allow) return summary("已取消自动交卷，仅填写不提交。");
    autoSubmit = true;
  }
  summary("正在自动填写…");
  const r = await send("FILL", { questions: QUESTIONS, answers: ANSWERS, opts: { autoSubmit } });
  if (!r.success) return summary("填写失败：" + r.error, true);
  const reports = r.data || [];
  const total = reports.reduce((a, x) => a + (x.total || 0), 0);
  const filled = reports.reduce((a, x) => a + (x.filled || 0), 0);
  const verified = reports.reduce((a, x) => a + (x.verified || 0), 0);
  const notes = reports.map(x => x.submitNote).filter(Boolean).join("；");
  summary(`填写完成：${filled}/${total} 题写入，${verified} 题校验通过。\n${notes}` +
    (S.delivery === "auto" ? "\n（可在设置中心切换为「只提供答案」）" : ""));
  $("raw").textContent = JSON.stringify(reports, null, 2);
  render();
}

async function doScreen() {
  const n = PERMISSION_NOTICES.desktopCapture;
  const ok = confirm(`【权限告知】\n\n${n.title}\n风险：${n.risk}\n\n${n.items.map(i => "· " + i).join("\n")}\n\n是否继续？接下来浏览器会让你选择共享哪个屏幕/窗口。`);
  if (!ok) return;
  const res = await UAA_CAPTURE.captureFrame();
  if (!res.ok) return summary(res.cancelled ? "已取消屏幕共享" : res.reason, !res.cancelled);
  summary(`已捕获一帧（${res.width}×${res.height}），正在交由本机后端处理…`);
  const r = await send("VISION", { image_base64: res.dataUrl, note: "popup 屏幕阅览" });
  if (!r.success) return summary("后端处理失败：" + r.error, true);
  const d = r.data;
  summary(d.recognized
    ? "屏幕内容已识别"
    : `帧已保存在本机：${d.saved}\n${d.reason}\n${d.next_step}`);
  $("raw").textContent = JSON.stringify(d, null, 2);
}

async function doEval() {
  summary("正在跑自带模拟卷正确率评测（约 1~2 分钟）…");
  const r = await send("EVALUATE");
  if (!r.success) return summary("评测失败：" + r.error, true);
  const d = r.data;
  summary(`正确率 ${d.accuracy}%（${d.correct}/${d.total}）· 目标 ${d.target}% · ${d.target_met ? "已达标" : "未达标"}\n` +
    `耗时 ${(d.elapsed_ms / 1000).toFixed(1)}s · 吞吐 ${d.throughput_questions_per_min} 题/分\n` +
    (d.target_met ? "" : "未达标时请在设置中心换更强模型。"));
  $("raw").textContent = JSON.stringify(d, null, 2);
}

document.addEventListener("DOMContentLoaded", async () => {
  const r = await send("GET_SETTINGS");
  if (r.success) S = { ...DEFAULTS, ...r.data };
  renderCfg();
  render();

  $("openOptions").addEventListener("click", () => chrome.runtime.openOptionsPage());
  $("openPerm").addEventListener("click", () => {
    const n = $("permNotice");
    const shown = n.style.display !== "none";
    n.style.display = shown ? "none" : "block";
    n.innerHTML = shown ? "" :
      `<b>权限告知</b><br>${PERMISSION_NOTICES.base.items.map(i => "· " + i).join("<br>")}` +
      `<br><br>可选权限（在设置中心按需申请）：tabs 读取标签页信息、&lt;all_urls&gt; 访问所有网站、desktopCapture 屏幕捕获。` +
      `<br>详见项目内 docs/PERMISSIONS.md。`;
  });
  $("btnScan").addEventListener("click", doScan);
  $("btnParse").addEventListener("click", doParse);
  $("btnAnswer").addEventListener("click", doAnswer);
  $("btnDeliver").addEventListener("click", doDeliver);
  $("btnScreen").addEventListener("click", doScreen);
  $("btnEval").addEventListener("click", doEval);
  $("toggleRaw").addEventListener("click", () => {
    const v = $("raw").style.display === "block";
    $("raw").style.display = v ? "none" : "block";
    $("toggleRaw").textContent = v ? "显示原始 JSON" : "隐藏原始 JSON";
  });
  document.querySelectorAll(".tab").forEach(t => t.addEventListener("click", () => {
    CURRENT_TAB = t.dataset.t;
    document.querySelectorAll(".tab").forEach(x => x.classList.toggle("active", x === t));
    render();
  }));
});
