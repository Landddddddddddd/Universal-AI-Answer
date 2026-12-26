// Universal AI Answer - background service worker (v0.3)
// 多动作路由：扫描 / 解析（三档范围） / 答题 / 填写 / 交卷 / 权限 / 配置 / 评测
// 注意：MV3 service worker 不支持 importScripts，本文件自包含，不依赖页面脚本。

const BACKEND = "http://127.0.0.1:8000";
const INJECT_FILES = ["content.js", "parser.js"];
const FILL_FILE = "filler.js";

const DEFAULTS = {
  scope: "tab", autoSubmit: false, delivery: "auto",
  captureMode: "dom", screenReview: false, provider: "ollama",
  surveyStrategy: "free", profileSource: "manual",
  concurrency: 8, examMode: true, siteWhitelist: [],
};

async function settings() {
  const s = await chrome.storage.local.get("uaa_settings");
  return { ...DEFAULTS, ...(s.uaa_settings || {}) };
}

async function saveSettings(patch) {
  const next = { ...(await settings()), ...patch };
  await chrome.storage.local.set({ uaa_settings: next });
  return next;
}

async function backend(path, options = {}) {
  const resp = await fetch(BACKEND + path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  if (!resp.ok) throw new Error(`后端 ${path} 返回 ${resp.status}`);
  return resp.json();
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) throw new Error("未找到当前标签页");
  return tab;
}

function usable(tab) {
  return /^(https?|file):/.test(tab.url || "");
}

// 识别范围三档：tab=当前页 / site=同 origin / all=全部标签页
async function resolveTargets(scope) {
  if (scope === "tab") {
    const t = await activeTab();
    return usable(t) ? [t] : [];
  }
  const tabs = await chrome.tabs.query({ currentWindow: true });
  if (scope === "site") {
    const cur = await activeTab();
    let origin;
    try { origin = new URL(cur.url).origin; } catch (e) { return []; }
    return tabs.filter(t => {
      try { return usable(t) && new URL(t.url).origin === origin; }
      catch (e) { return false; }
    });
  }
  return tabs.filter(usable);
}

async function inject(tabId, files) {
  await chrome.scripting.executeScript({ target: { tabId }, files });
}

async function parseOnTab(tab) {
  await inject(tab.id, INJECT_FILES);
  return chrome.tabs.sendMessage(tab.id, { action: "PARSE_PAGE" });
}

async function parseAll(scope) {
  const tabs = await resolveTargets(scope);
  if (!tabs.length) throw new Error("该范围内没有可识别的 http/https/file 页面");
  const results = await Promise.all(tabs.map(async t => {
    try { return { tab, data: await parseOnTab(t) }; }
    catch (e) { return { tab, error: e.message }; }
  }));

  const questions = [];
  for (const r of results) {
    if (r.error) continue;
    const prefix = results.length > 1 ? `t${r.tab.id}_` : "";
    for (const q of (r.data.questions || [])) {
      questions.push({ ...q, question_id: prefix + q.question_id,
                       _tabId: r.tab.id, _originId: q.question_id });
    }
  }
  return {
    questionCount: questions.length, questions,
    tabs: results.map(r => ({
      id: r.tab.id, title: r.tab.title, url: r.tab.url,
      count: r.data?.questionCount || 0, error: r.error || null,
    })),
  };
}

// 答题：把整卷一次提交给后端
async function answerQuestions(questions, cfg) {
  const payload = {
    questions: questions.map(q => ({
      question_id: q.question_id, type: q.type, stem: q.stem,
      options: q.options || [],
    })),
    mode: cfg.examMode ? "exam" : "survey",
    strategy: cfg.surveyStrategy,
    use_profile: cfg.surveyStrategy === "profile",
  };
  return backend("/answer", { method: "POST", body: JSON.stringify(payload) });
}

// 填写 + 可选自动交卷：按目标标签页分组注入
async function fillAnswers(questions, answers, cfg, opts) {
  // 答案表以「带标签页前缀的 question_id」为键（与 PARSE_ALL/ANSWER 一致）
  const answerMap = {};
  for (const a of answers) answerMap[a.question_id] = a;

  const byTab = {};
  for (const q of questions) {
    const tid = q._tabId || (await activeTab()).id;
    (byTab[tid] ||= []).push(q);
  }

  // 自动交卷双重约束：设置开关 + 本次确认 + 站点白名单（白名单为空时仅靠本次确认）
  const whitelist = cfg.siteWhitelist || [];
  const reports = [];
  for (const [tid, qs] of Object.entries(byTab)) {
    const tabId = Number(tid);
    let allowSubmit = !!opts.autoSubmit && cfg.autoSubmit;
    if (allowSubmit && whitelist.length) {
      try {
        const host = new URL((await chrome.tabs.get(tabId)).url).host;
        allowSubmit = whitelist.some(w => host.includes(w) || w.includes(host));
      } catch (e) { allowSubmit = false; }
    }
    try {
      await inject(tabId, [FILL_FILE]);
      const res = await chrome.tabs.sendMessage(tabId, {
        action: "FILL_ANSWERS",
        questions: qs,
        answers: qs.map(q => answerMap[q.question_id] || {}),
        autoSubmit: allowSubmit,
      });
      reports.push({ tabId, ...res, autoSubmitAllowed: allowSubmit });
    } catch (e) {
      reports.push({ tabId, error: e.message });
    }
  }
  return reports;
}

// 把模型来源/并发设置同步到后端（API Key 只由 options 页提交到后端，不经此处）
async function syncBackendConfig(patch) {
  const body = {};
  if (patch.provider) body.provider = patch.provider;
  // concurrency / chunk_size / num_ctx 由速度档位（设置中心第 6 项）经 /speed/preset
  // 或 /config 直接管理；此处不再同步，避免「保存全部设置」意外覆盖已达标配置。
  if (patch.byok_base_url) body.byok_base_url = patch.byok_base_url;
  if (patch.byok_api_key) body.byok_api_key = patch.byok_api_key;
  if (patch.byok_model) body.byok_model = patch.byok_model;
  if (patch.ollama_model) body.ollama_model = patch.ollama_model;
  if (!Object.keys(body).length) return null;
  try { return await backend("/config", { method: "POST", body: JSON.stringify(body) }); }
  catch (e) { return { error: e.message }; }
}

const PERMISSION_REQ = {
  tabs: { permissions: ["tabs"] },
  allUrls: { origins: ["<all_urls>"] },
  desktopCapture: { permissions: ["desktopCapture"] },
};

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  const action = message?.action;
  const allowed = [
    "SCAN_PAGE", "PARSE_PAGE", "PARSE_ALL", "ANSWER", "FILL",
    "GET_SETTINGS", "SET_SETTINGS", "REQUEST_PERMISSION", "HAS_PERMISSION",
    "GET_MODELS", "GET_CONFIG", "SET_CONFIG", "EVALUATE", "HEALTH",
    "GET_BENCHMARK", "GET_PROFILE", "SET_PROFILE", "PROFILE_QUESTIONS",
    "PROFILE_LEARN", "VISION",
    "SPEED_TARGET", "SPEED_PRESETS", "SPEED_APPLY", "SPEED_BENCHMARK",
    "SPEED_VERIFY", "SPEED_HISTORY",
  ];
  if (!allowed.includes(action)) return;

  (async () => {
    try {
      let data;
      switch (action) {
        case "SCAN_PAGE": {
          const tab = await activeTab();
          if (!usable(tab)) throw new Error("当前页面不支持扫描");
          await inject(tab.id, INJECT_FILES);
          data = await chrome.tabs.sendMessage(tab.id, { action: "GET_QUESTIONS" });
          break;
        }
        case "PARSE_PAGE": {
          const tab = await activeTab();
          if (!usable(tab)) throw new Error("当前页面不支持识别");
          data = await parseOnTab(tab);
          break;
        }
        case "PARSE_ALL":
          data = await parseAll((await settings()).scope);
          break;
        case "ANSWER":
          data = await answerQuestions(message.questions || [], await settings());
          break;
        case "FILL":
          data = await fillAnswers(message.questions || [], message.answers || [],
                                   await settings(), message.opts || {});
          break;
        case "GET_SETTINGS":
          data = await settings();
          break;
        case "SET_SETTINGS": {
          const next = await saveSettings(message.patch || {});
          await syncBackendConfig(message.patch || {});
          data = next;
          break;
        }
        case "REQUEST_PERMISSION": {
          const req = PERMISSION_REQ[message.key];
          if (!req) throw new Error("未知权限项");
          data = { granted: await chrome.permissions.request(req), key: message.key };
          break;
        }
        case "HAS_PERMISSION": {
          const req = PERMISSION_REQ[message.key];
          data = { granted: req ? await chrome.permissions.contains(req) : true };
          break;
        }
        case "GET_MODELS": data = await backend("/models"); break;
        case "GET_CONFIG": data = await backend("/config"); break;
        case "SET_CONFIG":
          data = await backend("/config", { method: "POST",
            body: JSON.stringify(message.patch || {}) }); break;
        case "EVALUATE":
          data = await backend(`/evaluate${message.limit ? "?limit=" + message.limit : ""}`,
                               { method: "POST" }); break;
        case "HEALTH": data = await backend("/health"); break;
        case "GET_BENCHMARK": data = await backend("/benchmark"); break;
        case "GET_PROFILE": data = await backend("/profile"); break;
        case "SET_PROFILE":
          data = await backend("/profile", { method: "POST",
            body: JSON.stringify(message.body || {}) }); break;
        case "PROFILE_QUESTIONS": data = await backend("/profile/questions"); break;
        case "PROFILE_LEARN":
          data = await backend("/profile/learn", { method: "POST",
            body: JSON.stringify({ answers: message.answers || {} }) }); break;
        case "VISION":
          data = await backend("/vision", { method: "POST",
            body: JSON.stringify({ image_base64: message.image_base64,
                                  note: message.note || "" }) }); break;
        // 速度达标路线（/speed/verify 为整卷长请求，建议由设置页直连后端调用）
        case "SPEED_TARGET":
          data = await backend(`/speed/target${message.volume ? "?volume=" + message.volume : ""}`); break;
        case "SPEED_PRESETS": data = await backend("/speed/presets"); break;
        case "SPEED_APPLY":
          data = await backend("/speed/preset", { method: "POST",
            body: JSON.stringify({ name: message.name }) }); break;
        case "SPEED_BENCHMARK":
          data = await backend("/speed/benchmark", { method: "POST",
            body: JSON.stringify(message.body || {}) }); break;
        case "SPEED_VERIFY":
          data = await backend("/speed/verify", { method: "POST",
            body: JSON.stringify(message.body || {}) }); break;
        case "SPEED_HISTORY": data = await backend("/speed/history"); break;
      }
      sendResponse({ success: true, data });
    } catch (error) {
      sendResponse({ success: false, error: error.message });
    }
  })();

  return true;
});
