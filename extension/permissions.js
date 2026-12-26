// Universal AI Answer - 选项与权限定义（单一数据源）
// 所有「既可以 A 又可以 B」都在此登记为两个可选值，供 options / popup / web 共用。

const BACKEND = "http://127.0.0.1:8000";

const DEFAULTS = {
  scope: "tab",            // tab | site | all
  autoSubmit: false,       // 是否自动交卷
  delivery: "auto",        // auto | manual
  captureMode: "dom",      // dom | screen
  screenReview: false,     // 是否允许屏幕阅览
  provider: "ollama",      // ollama | byok
  surveyStrategy: "free",  // free | profile
  profileSource: "manual", // manual | interactive
  concurrency: 8,          // 4 | 8 | 16
  examMode: true,          // true=测试类(禁搜题) false=问卷类
  siteWhitelist: [],       // 自动交卷白名单
};

// 权限说明：申请前必须展示给用户（对应用户设定「该访问的权限要告知用户」）
const PERMISSION_NOTICES = {
  base: {
    title: "基础权限（安装即需）",
    items: [
      "activeTab：仅在你点击插件时临时访问当前标签页",
      "scripting：向当前页面注入识别脚本，读取题目文本、写回答案",
      "storage：在本机保存设置与画像，不上传云端",
      "127.0.0.1:8000：与本机 AI 后端通信，不经过外网",
    ],
    risk: "低",
  },
  tabs: {
    title: '识别范围「当前应用 / 所有页面」需要读取标签页信息',
    items: [
      "tabs：读取所有标签页的 URL、标题、图标，用于确定识别目标",
      "不会读取标签页的正文内容，除非你触发识别",
    ],
    risk: "中偏高：可了解你打开了哪些站点",
    permissions: ["tabs"],
  },
  allUrls: {
    title: '识别范围「所有页面」需要访问全部网站',
    items: [
      "<all_urls>：允许在任意站点注入识别与填写脚本",
      "拒绝后自动降级为「单个页面」模式，功能不受影响",
    ],
    risk: "高：可读取所有站点的页面数据，请仅在信任的环境启用",
    optionalHostPermissions: ["<all_urls>"],
  },
  desktopCapture: {
    title: '「屏幕阅览」需要屏幕捕获权限',
    items: [
      "desktopCapture / getDisplayMedia：捕获屏幕一帧，用于识别图片题或 DOM 抓不到的界面",
      "每次都需由你主动选择共享哪个屏幕/窗口并确认，插件不会静默截屏",
      "画面仅保存在本机，未配置视觉模型时不做任何识别",
    ],
    risk: "高：可能包含屏幕上的敏感信息，建议只在必要时开启一次",
    permissions: ["desktopCapture"],
  },
  byok: {
    title: '「自带 API Key」会把题目发送到外部端点',
    items: [
      "题目文本、选项以及你的画像会发送到你填写的模型端点",
      "API Key 只保存在本机后端配置中，不会写入插件前端代码",
      "可随时切回本地模型（ollama），全程数据不出本机",
    ],
    risk: "中偏高：数据离开本机",
  },
};

async function loadSettings() {
  const saved = await chrome.storage.local.get("uaa_settings");
  return { ...DEFAULTS, ...(saved.uaa_settings || {}) };
}

async function saveSettings(patch) {
  const cur = await loadSettings();
  const next = { ...cur, ...patch };
  await chrome.storage.local.set({ uaa_settings: next });
  return next;
}

// 按需申请可选权限；返回 {granted, notice}
async function requestPermission(key) {
  const notice = PERMISSION_NOTICES[key];
  if (!notice) return { granted: false, notice: null };
  const req = {};
  if (notice.permissions) req.permissions = notice.permissions;
  if (notice.optionalHostPermissions) {
    req.origins = notice.optionalHostPermissions;
  }
  if (!req.permissions && !req.origins) return { granted: true, notice };
  try {
    const granted = await chrome.permissions.request(req);
    return { granted, notice };
  } catch (e) {
    return { granted: false, notice, error: e.message };
  }
}

async function hasPermission(key) {
  const notice = PERMISSION_NOTICES[key];
  if (!notice) return false;
  try {
    if (notice.permissions) {
      return await chrome.permissions.contains({ permissions: notice.permissions });
    }
    if (notice.optionalHostPermissions) {
      return await chrome.permissions.contains({ origins: notice.optionalHostPermissions });
    }
  } catch (e) { /* ignore */ }
  return true;
}

// 本地网页版共用（非扩展环境）时的兜底
const UAA = {
  BACKEND, DEFAULTS, PERMISSION_NOTICES,
  loadSettings, saveSettings, requestPermission, hasPermission,
};
if (typeof module !== "undefined") module.exports = UAA;
