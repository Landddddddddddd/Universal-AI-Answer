// Universal AI Answer - filler.js (阶段 4)
// 自动填写 + 可选自动交卷；同时支持「只给答案不填写」（由 popup 侧处理）。
// 与 parser.js 的 target 字段对应，按 name + 控件类型定位，不依赖易变 CSS 选择器。

(() => {
  if (window.__UAA_FILLER_LOADED__) return;
  window.__UAA_FILLER_LOADED__ = true;

  const EXCLUDED = new Set([
    "password", "hidden", "submit", "button", "reset", "file",
    "email", "number", "tel", "url", "date", "time", "search",
    "color", "range", "image"
  ]);

  function usable(el) {
    const type = (el.type || "").toLowerCase();
    return !el.disabled && !el.readOnly && !EXCLUDED.has(type) &&
      !el.closest('[hidden], [aria-hidden="true"]');
  }

  function controlsFor(q) {
    const t = q.target || {};
    const name = t.name || "";
    const type = t.input_type || "";
    let list = Array.from(document.querySelectorAll("input, textarea, select"))
      .filter(usable);

    if (name) {
      const named = list.filter(el => el.getAttribute("name") === name);
      if (named.length) list = named;
    }
    if (type === "radio" || type === "checkbox") {
      list = list.filter(el => (el.type || "").toLowerCase() === type);
    } else if (type === "textarea") {
      list = list.filter(el => el.tagName.toLowerCase() === "textarea");
    } else if (type === "text" || type === "select") {
      list = list.filter(el =>
        type === "select"
          ? el.tagName.toLowerCase() === "select"
          : el.tagName.toLowerCase() === "input" && (el.type || "text") === "text");
    }
    // 按 DOM 顺序（与 parser 的 option_id 生成顺序一致）
    list.sort((a, b) => {
      if (a === b) return 0;
      return a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1;
    });
    return list;
  }

  function letterIndex(id) {
    // "A"->0, "Z"->25, "AA"->26
    let n = 0;
    for (const ch of String(id || "").toUpperCase()) {
      if (ch < "A" || ch > "Z") return -1;
      n = n * 26 + (ch.charCodeAt(0) - 64);
    }
    return n - 1;
  }

  function fire(el, events = ["input", "change"]) {
    for (const name of events) {
      el.dispatchEvent(new Event(name, { bubbles: true }));
    }
  }

  function setNativeValue(el, value) {
    // 兼容 React 受控组件：绕过 value setter 直接设原生值再派发事件
    const proto = el.tagName.toLowerCase() === "textarea"
      ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
    if (setter) setter.call(el, value);
    else el.value = value;
  }

  function fillOne(q, a) {
    const els = controlsFor(q);
    if (!els.length) return { question_id: q.question_id, filled: 0, note: "未找到控件" };

    const answers = (a && Array.isArray(a.answer)) ? a.answer : [];
    const type = q.type;
    let filled = 0;

    if (type === "single_choice" || type === "true_false" || type === "multiple_choice") {
      const want = new Set();
      for (const ans of answers) {
        const s = String(ans).trim();
        // 优先按 option_id 映射
        const idx = letterIndex(s);
        if (idx >= 0 && idx < els.length) {
          want.add(els[idx]);
          continue;
        }
        // 兜底：按选项文本 / value 匹配
        const opt = (q.options || []).find(o =>
          o.option_id === s || String(o.label) === s || String(o.value) === s);
        const byText = els.find(el => {
          const label = (el.labels?.[0]?.innerText || el.closest("label")?.innerText || "").trim();
          return label === s || el.value === s ||
            (opt && (label === String(opt.label) || el.value === String(opt.value)));
        });
        if (byText) want.add(byText);
      }
      for (const el of els) {
        const should = want.has(el);
        if (el.type === "checkbox") {
          if (el.checked !== should) { el.checked = should; fire(el); filled++; }
        } else if (should) {
          if (!el.checked) { el.checked = true; fire(el); filled++; }
        }
      }
      return { question_id: q.question_id, filled, matched: want.size,
               note: want.size ? "" : "答案未匹配到任何选项" };
    }

    // 填空 / 简答 / select
    const value = answers[0] != null ? String(answers[0]) : "";
    if (!value) return { question_id: q.question_id, filled: 0, note: "答案为空" };
    const el = els[0];
    if (el.tagName.toLowerCase() === "select") {
      const opt = Array.from(el.options).find(o => o.value === value || o.text.trim() === value);
      if (opt) { el.value = opt.value; fire(el); filled = 1; }
      return { question_id: q.question_id, filled, note: opt ? "" : "未找到对应选项" };
    }
    setNativeValue(el, value);
    fire(el);
    return { question_id: q.question_id, filled: 1 };
  }

  function verifyOne(q) {
    const els = controlsFor(q);
    if (!els.length) return false;
    if (["single_choice", "true_false", "multiple_choice"].includes(q.type)) {
      return els.some(el => el.checked);
    }
    return String(els[0].value || "").trim().length > 0;
  }

  function findSubmitButton() {
    const candidates = Array.from(
      document.querySelectorAll('button, input[type="submit"], [role="button"]')
    );
    const words = /(提交|交卷|完成|递交|submit|finish|done)/i;
    return candidates.find(el => {
      const text = (el.innerText || el.value || "").trim();
      return words.test(text) && !el.disabled;
    }) || null;
  }

  function doFill(message) {
    const questions = message.questions || [];
    const answers = message.answers || [];
    const results = questions.map((q, i) => fillOne(q, answers[i]));
    const filled = results.filter(r => r.filled > 0).length;
    const verified = questions.filter(verifyOne).length;

    let submitted = false;
    let submitNote = "";
    if (message.autoSubmit) {
      const btn = findSubmitButton();
      if (btn) {
        btn.click();
        submitted = true;
        submitNote = "已点击提交按钮（请自行核对结果）";
      } else {
        submitNote = "未找到提交按钮，未自动交卷";
      }
    } else {
      submitNote = "自动交卷未开启，需你手动确认提交";
    }

    return {
      total: questions.length, filled, verified,
      results, submitted, submitNote,
      filledAt: new Date().toISOString(),
    };
  }

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (message.action === "FILL_ANSWERS") {
      sendResponse(doFill(message));
    }
  });
})();
