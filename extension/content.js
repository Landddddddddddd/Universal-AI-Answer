// Universal AI Answer - content script (Phase 1)
// 第一版页面识别器：抓取常见表单控件，提取关联标签，生成候选元素清单。
// 增强点：radio/checkbox 按 name 属性分组，便于第二阶段组装成完整题目。

(() => {
  if (window.__UAA_LOADED__) return;
  window.__UAA_LOADED__ = true;

  function getLabel(element) {
    const labels = element.labels
      ? Array.from(element.labels)
          .map(label => label.innerText.trim())
          .filter(Boolean)
      : [];

    const aria = element.getAttribute("aria-label");

    return (
      labels.join(" ") ||
      aria ||
      element.placeholder ||
      ""
    );
  }

  // 依据最近的题干容器猜测题干文本：
  // 向上寻找包含较多文本且直接包裹当前控件的块级祖先。
  function guessQuestionText(el) {
    let node = el.closest("fieldset, li, .question, .topic, form div");
    let hops = 0;
    while (node && node !== document.body && hops < 5) {
      const text = (node.innerText || "").trim();
      if (text && text.length <= 500) {
        // 取前 120 字符作为题干候选
        return text.slice(0, 120);
      }
      node = node.parentElement;
      hops++;
    }
    return "";
  }

  function scanPage() {
    const elements = Array.from(
      document.querySelectorAll(
        'input[type="radio"], input[type="checkbox"], ' +
          'textarea, input[type="text"], input:not([type])'
      )
    );

    const candidates = elements
      .filter(el => {
        const type = (el.type || "").toLowerCase();

        if (el.disabled || el.readOnly) return false;
        if (el.closest('[hidden], [aria-hidden="true"]')) {
          return false;
        }

        return !["password", "hidden", "submit", "button", "file", "email", "number"].includes(type);
      })
      .map((el, index) => {
        const name = el.getAttribute("name") || "";
        return {
          id: `candidate_${index + 1}`,
          type: el.type || "text",
          name, // radio/checkbox 分组键
          label: getLabel(el),
          placeholder: el.placeholder || "",
          tagName: el.tagName.toLowerCase(),
          checked: el.checked || false,
          questionHint: guessQuestionText(el)
        };
      });

    // 分组统计：name 相同的 radio/checkbox 视为同一题的选项组
    const groups = {};
    for (const c of candidates) {
      if ((c.type === "radio" || c.type === "checkbox") && c.name) {
        groups[c.name] = (groups[c.name] || 0) + 1;
      }
    }

    return {
      elementCount: candidates.length,
      groups: Object.entries(groups).map(([name, count]) => ({
        name,
        type: candidates.find(c => c.name === name)?.type,
        optionCount: count
      })),
      elements: candidates
    };
  }

  // 暴露给 parser.js（同一隔离世界共享 window）
  window.__UAA_scanPage = scanPage;

  chrome.runtime.onMessage.addListener(
    (message, sender, sendResponse) => {
      if (message.action === "GET_QUESTIONS") {
        sendResponse({
          url: location.origin === "null" ? location.href : location.origin,
          title: document.title,
          scannedAt: new Date().toISOString(),
          ...scanPage()
        });
      }
    }
  );
})();
