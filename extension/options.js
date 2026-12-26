// Universal AI Answer - 设置中心逻辑
// 依赖 permissions.js 提供的 DEFAULTS / PERMISSION_NOTICES / 读写与权限申请函数。

let S = { ...DEFAULTS };
let MODELS = null;
let PROFILE_LABELS = {
  verbosity: "详略偏好", tone: "口吻", rating_bias: "量表倾向",
  innovation: "对新事物态度", detail: "开放题风格", language: "作答语言",
};

const $ = id => document.getElementById(id);

function send(action, payload = {}) {
  return new Promise(resolve => {
    chrome.runtime.sendMessage({ action, ...payload }, res => resolve(res || {}));
  });
}

function noticeHtml(key) {
  const n = PERMISSION_NOTICES[key];
  if (!n) return "";
  return `<b>${n.title}（风险：${n.risk}）</b><ul>${n.items.map(i => `<li>${i}</li>`).join("")}</ul>`;
}

function markActive(containerId, value) {
  const box = $(containerId);
  if (!box) return;
  box.querySelectorAll(".opt").forEach(el => {
    el.classList.toggle("active", el.dataset.v === value);
  });
}

function bindOpts(containerId, key, onChange) {
  const box = $(containerId);
  if (!box) return;
  box.querySelectorAll(".opt").forEach(el => {
    el.addEventListener("click", () => {
      S[key] = el.dataset.v;
      markActive(containerId, S[key]);
      if (onChange) onChange(S[key]);
    });
  });
  markActive(containerId, S[key]);
}

function renderAll() {
  bindOpts("scopeOpts", "scope", v => {
    $("scopeNotice").style.display = v === "tab" ? "none" : "block";
    $("scopeNotice").innerHTML = v === "site"
      ? noticeHtml("tabs")
      : noticeHtml("tabs") + noticeHtml("allUrls");
  });
  $("scopeNotice").style.display = S.scope === "tab" ? "none" : "block";
  if (S.scope !== "tab") {
    $("scopeNotice").innerHTML = S.scope === "site"
      ? noticeHtml("tabs") : noticeHtml("tabs") + noticeHtml("allUrls");
  }

  $("autoSubmit").checked = !!S.autoSubmit;
  $("siteWhitelist").value = (S.siteWhitelist || []).join(", ");
  bindOpts("deliveryOpts", "delivery");
  bindOpts("captureModeOpts", "captureMode");
  $("screenReview").checked = !!S.screenReview;
  $("screenNotice").innerHTML = noticeHtml("desktopCapture");

  bindOpts("providerOpts", "provider", v => {
    $("byokFields").style.display = v === "byok" ? "block" : "none";
  });
  $("byokFields").style.display = S.provider === "byok" ? "block" : "none";
  $("examMode").value = S.examMode ? "true" : "false";

  bindOpts("strategyOpts", "surveyStrategy");
  bindOpts("profileSourceOpts", "profileSource", v => {
    $("manualFields").style.display = v === "manual" ? "block" : "none";
    $("interactiveFields").style.display = v === "interactive" ? "block" : "none";
  });
  $("manualFields").style.display = S.profileSource === "manual" ? "block" : "none";
  $("interactiveFields").style.display = S.profileSource === "interactive" ? "block" : "none";
}

function readForm() {
  S.autoSubmit = $("autoSubmit").checked;
  S.siteWhitelist = $("siteWhitelist").value.split(/[,，]/)
    .map(s => s.trim()).filter(Boolean);
  S.screenReview = $("screenReview").checked;
  S.examMode = $("examMode").value === "true";

  if (S.provider === "byok") {
    S.byok_base_url = $("byokBase").value.trim();
    S.byok_api_key = $("byokKey").value.trim();
    S.byok_model = $("byokModel").value.trim();
  }
  if (S.provider === "ollama" && $("modelSelect").value) {
    S.ollama_model = $("modelSelect").value;
  }
  return S;
}

function collectProfileFields() {
  const fields = {};
  $("profileInputs").querySelectorAll("input[data-key]").forEach(i => {
    if (i.value.trim()) fields[i.dataset.key] = i.value.trim();
  });
  return fields;
}

function renderProfileInputs(profile) {
  const cur = (profile && profile.fields) || {};
  $("profileInputs").innerHTML = Object.entries(PROFILE_LABELS).map(([k, label]) =>
    `<label>${label}<input type="text" data-key="${k}" value="${(cur[k] || "").replace(/"/g, "&quot;")}" placeholder="可留空"></label>`
  ).join("");
}

async function refreshModels() {
  const res = await send("GET_MODELS");
  if (!res.success) { $("backendStatus").textContent = "后端未连接：" + res.error; return; }
  MODELS = res.data;
  const sel = $("modelSelect");
  const list = MODELS.ollama?.models || [];
  sel.innerHTML = list.length
    ? list.map(m => `<option value="${m}">${m}（本地免费）</option>`).join("")
    : `<option value="">（未检测到本地模型）</option>`;
  if (S.ollama_model && list.includes(S.ollama_model)) sel.value = S.ollama_model;
  $("backendStatus").textContent =
    `后端已连接 · 本地模型 ${list.length} 个 · 当前 ${MODELS.active}`;
  $("backendStatus").className = "status ok";
}

async function requestScopePermission() {
  const keys = S.scope === "all" ? ["tabs", "allUrls"] : S.scope === "site" ? ["tabs"] : [];
  for (const key of keys) {
    const n = PERMISSION_NOTICES[key];
    // 申请前再次明确告知，并等待用户确认
    const ok = confirm(`【权限告知】\n\n${n.title}\n风险：${n.risk}\n\n${n.items.map(i => "· " + i).join("\n")}\n\n是否授予？拒绝后将自动降级为「单个页面」模式。`);
    if (!ok) {
      S.scope = "tab";
      $("scopeStatus").textContent = "已拒绝授权，自动降级为「单个页面」";
      $("scopeStatus").className = "status err";
      renderAll();
      return false;
    }
    const r = await send("REQUEST_PERMISSION", { key });
    if (!r.success || !r.data?.granted) {
      S.scope = "tab";
      $("scopeStatus").textContent = "权限未授予，自动降级为「单个页面」";
      $("scopeStatus").className = "status err";
      renderAll();
      return false;
    }
  }
  return true;
}

async function saveAll() {
  readForm();
  if (S.scope !== "tab") {
    const ok = await requestScopePermission();
    if (!ok) return;
  }
  if (S.screenReview) {
    const n = PERMISSION_NOTICES.desktopCapture;
    const ok = confirm(`【权限告知】\n\n${n.title}\n风险：${n.risk}\n\n${n.items.map(i => "· " + i).join("\n")}\n\n是否允许屏幕捕获权限？（每次使用仍需你在浏览器中主动选择共享对象）`);
    if (ok) await send("REQUEST_PERMISSION", { key: "desktopCapture" });
    else S.screenReview = false;
  }
  if (S.provider === "byok" && !(S.byok_base_url && S.byok_api_key && S.byok_model)) {
    $("saveStatus").textContent = "自带 Key 模式需要填写端点、Key 与模型名";
    $("saveStatus").className = "status err";
    return;
  }

  const patch = { ...S };
  const r = await send("SET_SETTINGS", { patch });
  if (!r.success) { $("saveStatus").textContent = "保存失败：" + r.error; return; }

  // 画像保存（manual 模式）
  if (S.profileSource === "manual") {
    await send("SET_PROFILE", { body: { source: "manual", fields: collectProfileFields() } });
  }
  $("saveStatus").textContent = "已保存，立即生效";
  $("saveStatus").className = "status ok";
}

async function loadDiscovery() {
  const r = await send("PROFILE_QUESTIONS");
  if (!r.success) return;
  const qs = r.data.questions || [];
  PROFILE_LABELS = r.data.labels || PROFILE_LABELS;
  $("discoveryGrid").innerHTML = qs.map(q =>
    `<div class="qitem"><b>${q.question}</b><select data-key="${q.key}">
       <option value="">（跳过）</option>
       ${q.options.map(o => `<option value="${o}">${o}</option>`).join("")}
     </select></div>`
  ).join("");
  renderProfileInputs();
}

async function learnProfile() {
  const answers = {};
  $("discoveryGrid").querySelectorAll("select[data-key]").forEach(s => {
    if (s.value) answers[s.key] = s.value;
  });
  const r = await send("PROFILE_LEARN", { answers });
  $("profileStatus").textContent = r.success
    ? "画像已生成（本机保存），可切到「我自己设置」查看"
    : "生成失败：" + r.error;
  $("profileStatus").className = r.success ? "status ok" : "status err";
}

async function runEvaluate() {
  $("evalStatus").textContent = "正在跑自带模拟卷评测（约 1~2 分钟）…";
  const r = await send("EVALUATE");
  if (!r.success) { $("evalStatus").textContent = "评测失败：" + r.error; return; }
  const d = r.data;
  $("evalStatus").textContent =
    `正确率 ${d.accuracy}%（${d.correct}/${d.total}）· 目标 ${d.target}% · ${d.target_met ? "已达标" : "未达标"} · 耗时 ${(d.elapsed_ms / 1000).toFixed(1)}s · 吞吐 ${d.throughput_questions_per_min} 题/分。${d.target_met ? "" : " 若未达标，请换更强模型（见设置第 5 项）。"}`;
  $("evalStatus").className = d.target_met ? "status ok" : "status err";
}

// ---------- 速度达标路线（直连后端；整卷验收是长请求，避免经 service worker 转发）----------
const BACKEND = "http://127.0.0.1:8000";
let SPEED_PRESET = "hybrid";

async function speedApi(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const r = await fetch(BACKEND + path, opts);
  if (!r.ok) throw new Error(`后端 ${path} 返回 ${r.status}`);
  return r.json();
}

async function showSpeedTarget() {
  const v = Number($("volQuestions").value) || 60;
  const t = await speedApi(`/speed/target?volume=${v}`);
  $("speedTargetText").textContent =
    `${v} 题 / ${t.target_seconds}s → 需 ${t.required_throughput_questions_per_min} 题/分` +
    `（每题 ${t.required_seconds_per_question}s），正确率门槛 ${t.accuracy_target_percent}%；` +
    `相对 0.3.0 基线需提速 ${t.needed_speedup_vs_baseline} 倍。`;
  $("speedTargetText").className = "status";
}

function renderVerify(d) {
  const c = d.checks, sp = c.speed, ac = c.accuracy;
  const rows = d.wrong_questions.slice(0, 12).map(w =>
    `<tr><td>${w.question_id}</td><td>${w.type}</td><td>${JSON.stringify(w.gold)}</td><td>${JSON.stringify(w.got)}</td></tr>`
  ).join("");
  return `<div style="border:1px solid var(--border);border-radius:8px;padding:10px">
    <b>整卷验收结果：${d.verdict === "PASS" ? "达标" : "未达标"}</b>
    <table style="width:100%;border-collapse:collapse;margin-top:8px;font-size:12px">
      <tr><td>速度</td><td>${sp.measured_s}s / 上限 ${sp.limit_s}s（余量 ${sp.margin_s}s）· ${sp.ok ? "达标" : "未达标，仍需提速 " + sp.needed_speedup + " 倍"}</td></tr>
      <tr><td>正确率</td><td>${ac.measured_percent}%（${ac.correct}/${ac.total}）/ 门槛 ${ac.limit_percent}% · ${ac.ok ? "达标" : "未达标"}</td></tr>
      <tr><td>吞吐</td><td>${d.measurement.throughput_questions_per_min} 题/分 · 每题 ${d.measurement.seconds_per_question}s · ${d.measurement.chunks} 块 · 缺答 ${d.measurement.missing_answers}</td></tr>
      <tr><td>配置</td><td>${JSON.stringify(d.measurement.config)}</td></tr>
    </table>
    ${rows ? `<div style="margin-top:8px"><b>错题（前 12）</b><table style="width:100%;font-size:12px"><tr><th align="left">题号</th><th align="left">题型</th><th align="left">标准</th><th align="left">作答</th></tr>${rows}</table></div>` : "<div style=\"margin-top:8px;color:var(--ok)\">无错题</div>"}
  </div>`;
}

async function loadSpeed() {
  try {
    const cfg = await speedApi("/config");
    $("volQuestions").value = cfg.volume_questions ?? 60;
    $("targetSec").value = cfg.target_seconds ?? 120;
    $("advConcurrency").value = cfg.concurrency ?? 1;
    $("advChunk").value = cfg.chunk_size ?? 5;
    $("advCtx").value = cfg.num_ctx ?? 2048;
    if ($("advKeepAlive")) $("advKeepAlive").value = cfg.ollama_keep_alive || "60m";
    SPEED_PRESET = cfg.speed_preset || "hybrid";
    markActive("speedPresetOpts", SPEED_PRESET);
    await showSpeedTarget();
  } catch (e) {
    $("speedTargetText").textContent = "无法读取速度配置（后端未启动）：" + e.message;
    $("speedTargetText").className = "status err";
  }
}

async function applyAdvanced() {
  const patch = {
    concurrency: Number($("advConcurrency").value) || 1,
    chunk_size: Number($("advChunk").value) || 5,
    num_ctx: Number($("advCtx").value) || 2048,
    speed_preset: "custom",
  };
  try {
    await speedApi("/config", patch);
    SPEED_PRESET = "custom";
    ["speedPresetOpts"].forEach(id => $(id).querySelectorAll(".opt")
      .forEach(el => el.classList.remove("active")));
    $("speedStatus").textContent = "已应用自定义参数（档位标记为 custom）。建议跑整卷验收确认仍达标。";
    $("speedStatus").className = "status ok";
  } catch (e) {
    $("speedStatus").textContent = "应用失败：" + e.message;
    $("speedStatus").className = "status err";
  }
}

function bindSpeedEvents() {
  $("btnAdvApply").addEventListener("click", applyAdvanced);
  $("btnKeepAlive").addEventListener("click", async () => {
    const v = $("advKeepAlive").value;
    try {
      await speedApi("/config", { ollama_keep_alive: v });
      $("warmupStatus").textContent = `驻留已设为 ${v}（不改变速度档位）`;
    } catch (e) {
      $("warmupStatus").textContent = "设置失败：" + e.message;
    }
  });
  $("btnSpeedWarmup").addEventListener("click", async () => {
    const b = $("btnSpeedWarmup"); b.disabled = true;
    $("warmupStatus").textContent = "正在预热模型（约 30 秒）…";
    try {
      const d = await speedApi("/speed/warmup", {});
      $("warmupStatus").textContent = d.state === "ready"
        ? `预热完成：${d.ms}ms / ${d.questions} 题`
        : `预热状态 ${d.state}${d.error ? "：" + d.error : ""}`;
    } catch (e) {
      $("warmupStatus").textContent = "预热失败：" + e.message;
    } finally { b.disabled = false; }
  });
  $("speedPresetOpts").querySelectorAll(".opt").forEach(el => {
    el.addEventListener("click", async () => {
      SPEED_PRESET = el.dataset.v;
      markActive("speedPresetOpts", SPEED_PRESET);
      $("speedStatus").textContent = "正在应用档位…";
      try {
        await speedApi("/speed/preset", { name: SPEED_PRESET });
        $("speedStatus").textContent = `已切换到「${SPEED_PRESET}」并立即生效。建议点「跑整卷验收」实测。`;
        $("speedStatus").className = "status ok";
      } catch (e) {
        $("speedStatus").textContent = "应用失败：" + e.message;
        $("speedStatus").className = "status err";
      }
    });
  });

  $("btnSpeedTarget").addEventListener("click", async () => {
    const v = Number($("volQuestions").value) || 60;
    const s = Number($("targetSec").value) || 120;
    try {
      await speedApi("/config", { volume_questions: v, target_seconds: s });
      await showSpeedTarget();
      $("speedStatus").textContent = "目标已保存并重算门槛";
      $("speedStatus").className = "status ok";
    } catch (e) {
      $("speedStatus").textContent = "保存失败：" + e.message;
      $("speedStatus").className = "status err";
    }
  });

  $("btnSpeedBench").addEventListener("click", async () => {
    const b = $("btnSpeedBench"); b.disabled = true;
    $("speedStatus").textContent = "正在跑 25 题吞吐基准（约 30~60 秒）…";
    try {
      const r = await speedApi("/speed/benchmark",
        { volume: 25, source: "sample", warmup: true });
      $("speedStatus").textContent =
        `吞吐 ${r.throughput_questions_per_min} 题/分 · 用时 ${r.elapsed_s}s · ` +
        `每题 ${r.seconds_per_question}s · ${r.chunks} 块 · 缺答 ${r.missing_answers} · 错误 ${r.errors.length}`;
      $("speedStatus").className = "status ok";
      $("speedResult").innerHTML = `<div style="border:1px solid var(--border);border-radius:8px;padding:10px"><b>当前配置</b><pre style="margin:6px 0 0;font-size:11px">${JSON.stringify(r.config, null, 2)}</pre></div>`;
    } catch (e) {
      $("speedStatus").textContent = "基准失败：" + e.message;
      $("speedStatus").className = "status err";
    } finally { b.disabled = false; }
  });

  $("btnSpeedVerify").addEventListener("click", async () => {
    const b = $("btnSpeedVerify"); b.disabled = true;
    $("speedStatus").textContent = "正在跑 60 题整卷验收（约 1~2 分钟，请勿关闭页面）…";
    try {
      const d = await speedApi("/speed/verify", { source: "volume60", warmup: true });
      $("speedStatus").textContent =
        `结论 ${d.verdict} · 用时 ${d.checks.speed.measured_s}s / ${d.checks.speed.limit_s}s · 正确率 ${d.checks.accuracy.measured_percent}%`;
      $("speedStatus").className = d.verdict === "PASS" ? "status ok" : "status err";
      $("speedResult").innerHTML = renderVerify(d);
    } catch (e) {
      $("speedStatus").textContent = "验收失败：" + e.message;
      $("speedStatus").className = "status err";
    } finally { b.disabled = false; }
  });

  $("btnSpeedReport").addEventListener("click", async () => {
    try {
      const h = await speedApi("/speed/history");
      if (!h.available) { $("speedStatus").textContent = "暂无报告：请先在后端运行 python bench.py --grid --verify --score"; return; }
      const g = h.data.grid || [];
      const rows = g.map(r => `<tr><td>${r.label}</td><td>${r.elapsed_s ?? "-"}</td><td>${r.qpm ?? "-"}</td><td>${r.accuracy ?? "-"}</td></tr>`).join("");
      const vs = h.verifications || [];
      const vrows = vs.map(x => {
        const c = x.verify.checks;
        return `<tr><td>${x.label}</td><td>${x.verify.verdict}</td><td>${c.speed.measured_s}s / ${c.speed.limit_s}s</td><td>${c.accuracy.measured_percent}%</td></tr>`;
      }).join("");
      const st = h.stability || {};
      const ov = h.hybrid_overall;
      const ovRow = ov ? `<div style="margin:6px 0;padding:6px 8px;border:1px solid var(--border);border-radius:6px"><b>hybrid 累计（全部 ${ov.runs} 次 60 题整卷）</b>：PASS ${ov.pass_count}/${ov.runs}（${ov.pass_rate_percent}%），最慢 ${ov.worst_s}s，最低正确率 ${ov.min_accuracy_percent}% → <b>${ov.all_pass ? "稳定达标" : "未稳定达标"}</b></div>` : "";
      const strows = Object.entries(st).map(([k, v]) => `<tr><td>${k}</td><td>${v.runs ?? "-"}</td><td>${v.pass_rate_percent ?? "-"}%</td><td>${v.worst_s ?? "-"}s</td><td>${v.min_accuracy_percent ?? "-"}%</td><td>${v.all_pass ? "该组全 PASS（子集）" : "—"}</td></tr>`).join("");
      $("speedResult").innerHTML = `<div style="border:1px solid var(--border);border-radius:8px;padding:10px">
        ${ovRow}
        <b>整卷验收（60 题 · CLI 串行 3 次，属子集）</b><table style="width:100%;font-size:12px;margin:6px 0"><tr><th align="left">档位</th><th align="left">结论</th><th align="left">用时</th><th align="left">正确率</th></tr>${vrows || '<tr><td colspan="4">暂无</td></tr>'}</table>
        <b>各阶段稳定性统计（分组口径，勿单独引用）</b><table style="width:100%;font-size:12px;margin:6px 0"><tr><th align="left">阶段·档位</th><th align="left">次数</th><th align="left">PASS率</th><th align="left">最慢</th><th align="left">最低正确率</th><th align="left">结论</th></tr>${strows || '<tr><td colspan="6">暂无</td></tr>'}</table>
        <b>历史实测矩阵（${h.data.environment?.measured_at || ""}）</b><table style="width:100%;font-size:12px;margin-top:6px"><tr><th align="left">配置</th><th align="left">用时(s)</th><th align="left">题/分</th><th align="left">正确率</th></tr>${rows}</table>
        <div style="margin-top:6px;color:var(--muted)">推荐档位：<b>${h.recommended_preset || "hybrid"}</b> · ${h.recommended_note || ""}</div>
        <div style="margin-top:6px;color:var(--muted)">完整报告：${h.report_md || "docs/speed/REPORT.md"}</div></div>`;
      $("speedStatus").textContent = `已载入实测报告（hybrid 累计 ${ov?.runs ?? "—"} 次：PASS 率 ${ov?.pass_rate_percent ?? "—"}%，${ov?.all_pass ? "全次达标" : "未稳定达标"}）`;
    } catch (e) { $("speedStatus").textContent = "读取报告失败：" + e.message; }
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  const r = await send("GET_SETTINGS");
  if (r.success) S = { ...DEFAULTS, ...r.data };
  renderAll();
  await refreshModels();
  await loadDiscovery();
  bindSpeedEvents();
  await loadSpeed();

  $("btnSave").addEventListener("click", saveAll);
  $("btnReset").addEventListener("click", async () => {
    if (!confirm("恢复全部默认设置？")) return;
    S = { ...DEFAULTS };
    await send("SET_SETTINGS", { patch: { ...DEFAULTS } });
    renderAll();
    $("saveStatus").textContent = "已恢复默认";
  });
  $("btnRefreshModels").addEventListener("click", refreshModels);
  $("btnHealth").addEventListener("click", async () => {
    const h = await send("HEALTH");
    $("backendStatus").textContent = h.success
      ? `后端正常 · ${h.data.provider} / ${h.data.model} · 无联网搜题`
      : "后端未连接：" + h.error;
  });
  $("btnEval").addEventListener("click", runEvaluate);
  $("btnPermScreen").addEventListener("click", async () => {
    const n = PERMISSION_NOTICES.desktopCapture;
    const ok = confirm(`【权限告知】\n\n${n.title}\n风险：${n.risk}\n\n${n.items.map(i => "· " + i).join("\n")}\n\n是否申请？`);
    if (!ok) return;
    const p = await send("REQUEST_PERMISSION", { key: "desktopCapture" });
    $("screenNotice").innerHTML = noticeHtml("desktopCapture") +
      `<div style="margin-top:6px">申请结果：${p.data?.granted ? "已授予" : "未授予（可继续用 DOM 通道）"}</div>`;
  });
  $("btnLearn").addEventListener("click", learnProfile);
});
