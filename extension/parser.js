// Universal AI Answer - parser.js (Phase 2)
// 智能题目识别引擎：把零散的表单控件组装成「完整题目对象」。
// 输出结构：
//   { question_id, type, stem, options[], target, parse_confidence }
// 题型标识与后端约定一致：single_choice / multiple_choice / true_false / fill_blank / short_answer

(() => {
  if (window.__UAA_PARSER_LOADED__) return;
  window.__UAA_PARSER_LOADED__ = true;

  // 判断题的常见选项词（归一化后比较）
  const TF_LABELS = new Set([
    "正确", "错误", "对", "错", "是", "否", "真", "假",
    "true", "false", "t", "f", "yes", "no", "√", "×", "✓", "✗"
  ]);

  // 题型标题行（如「第 3 题 · 判断题」），不应进入题干
  const TITLE_LINE = /^第?\s*\d*\s*题?\s*[·\-—:：]?\s*(单选|多选|判断|填空|简答|问答)?\s*题?$/;

  const EXCLUDED_INPUT_TYPES = new Set([
    "password", "hidden", "submit", "button", "reset", "file",
    "email", "number", "tel", "url", "date", "time", "search",
    "color", "range", "image"
  ]);

  // 搜索/筛选类输入框不是题目，按 placeholder、name、id、class 判定
  const NOISE_PATTERN =
    /(搜索|查找|检索|筛选|过滤|关键字|search|filter|query|keyword)/i;

  function isNoiseInput(el) {
    const meta = [
      el.getAttribute("placeholder"),
      el.getAttribute("aria-label"),
      el.getAttribute("name"),
      el.id,
      typeof el.className === "string" ? el.className : ""
    ]
      .filter(Boolean)
      .join(" ");
    return NOISE_PATTERN.test(meta);
  }

  function textOf(el) {
    if (!el) return "";
    const t =
      (typeof el.innerText === "string" && el.innerText) || el.textContent || "";
    return t.replace(/\s+/g, " ").trim();
  }

  function linesOf(el) {
    if (!el) return [];
    const raw =
      (typeof el.innerText === "string" && el.innerText) || el.textContent || "";
    return raw
      .split(/\n+/)
      .map(s => s.replace(/\s+/g, " ").trim())
      .filter(Boolean);
  }

  function isUsable(el) {
    const type = (el.type || "").toLowerCase();
    if (!el.isConnected) return false;
    if (el.disabled || el.readOnly) return false;
    if (EXCLUDED_INPUT_TYPES.has(type)) return false;
    // 不可见（display:none / hidden 属性 / aria-hidden 祖先）
    if (el.closest('[hidden], [aria-hidden="true"]')) return false;
    if (el.offsetParent === null && getComputedStyle(el).position !== "fixed") {
      return false;
    }
    return true;
  }

  // 取控件自身的选项文本（label > 父级文本兜底）
  function optionText(el) {
    const labelEl =
      (el.labels && el.labels[0]) ||
      el.closest("label") ||
      el.parentElement;
    let t = textOf(labelEl);
    // 去掉控件自带的 value 文本重复
    return t.slice(0, 200);
  }

  // 多个元素的最近公共祖先
  function commonAncestor(els) {
    if (!els.length) return null;
    let node = els[0].parentElement;
    while (node) {
      if (els.every(e => node.contains(e))) return node;
      node = node.parentElement;
    }
    return document.body;
  }

  // 题块容器：优先语义容器，否则退化为公共祖先
  function findContainer(els) {
    const anchor = els[0];
    const semantic = anchor.closest(
      "fieldset, li, tr, .question, .q-item, .topic, article, section"
    );
    if (semantic && els.every(e => semantic.contains(e))) return semantic;
    return commonAncestor(els);
  }

  function extractStem(container, optionTexts) {
    const normOpts = optionTexts
      .map(s => s.replace(/\s+/g, "").toLowerCase())
      .filter(Boolean);

    // 优先取语义化的题干容器（如 .question / .stem / .subject）
    if (container) {
      const host = container.querySelector(
        '[class*="question"]:not(fieldset), [class*="stem"], [class*="subject"], [class*="q-title"]'
      );
      if (host && host !== container) {
        const t = textOf(host);
        const normT = t.replace(/\s+/g, "").toLowerCase();
        const isOptionOnly = normOpts.some(o => o === normT);
        if (t && !isOptionOnly && t.length <= 400) return t.slice(0, 300);
      }
    }

    const lines = linesOf(container);

    const kept = [];
    for (const line of lines) {
      const norm = line.replace(/\s+/g, "").toLowerCase();
      if (!norm) continue;
      if (TITLE_LINE.test(norm)) continue;
      if (/^(单选|多选|判断|填空|简答|问答)题$/.test(norm)) continue;
      // 与某个选项完全相同的行 → 是选项，不是题干
      if (normOpts.some(o => norm === o)) continue;
      // 「A. xxx」形式的选项行
      if (/^[a-dA-D][.、)．]/.test(line) && line.length <= 40) continue;
      kept.push(line);
    }

    let stem = kept.join(" ");
    stem = stem
      .replace(/^第\s*\d+\s*题\s*[·\-—:：]\s*/, "")
      .replace(/^第\s*\d+\s*[题、.．]\s*/, "")
      .replace(/^[一二三四五六七八九十]+\s*[、.．)]\s*/, "")
      .replace(/^\d+\s*[.、)．]\s*/, "")
      .trim();

    // 多行题干合并时去掉尾部标点冗余
    return stem.slice(0, 300).trim();
  }

  function isTrueFalse(optionLabels) {
    if (optionLabels.length < 2 || optionLabels.length > 3) return false;
    const norm = optionLabels.map(s =>
      s.replace(/[\s。.、)）]/g, "").toLowerCase()
    );
    const hits = norm.filter(s => TF_LABELS.has(s)).length;
    return hits >= 2 && hits === norm.length;
  }

  function letterAt(i) {
    // 0 -> A, 25 -> Z, 26 -> AA
    let s = "";
    let n = i;
    do {
      s = String.fromCharCode(65 + (n % 26)) + s;
      n = Math.floor(n / 26) - 1;
    } while (n >= 0);
    return s;
  }

  // 主流程：把控件组装为题目对象
  function parsePage() {
    const controls = Array.from(
      document.querySelectorAll('input, textarea, select')
    ).filter(isUsable);

    const questionUnits = [];
    const groupedNames = new Map(); // name -> [els]

    for (const el of controls) {
      const tag = el.tagName.toLowerCase();
      const type = (el.type || "").toLowerCase();

      if (tag === "input" && (type === "radio" || type === "checkbox")) {
        const name = el.getAttribute("name") || "";
        // 无 name 时用父元素作为临时分组键（真实页面较少见）
        const key = name ? `${type}:${name}` : `${type}:anon:${questionUnits.length}`;
        if (!groupedNames.has(key)) groupedNames.set(key, []);
        groupedNames.get(key).push(el);
        continue;
      }

      if (tag === "textarea" || (tag === "input" && (type === "text" || type === ""))) {
        if (isNoiseInput(el)) continue; // 搜索/筛选类输入框直接跳过
        questionUnits.push({
          kind: "text",
          els: [el],
          inputType: tag === "textarea" ? "textarea" : "text"
        });
        continue;
      }

      if (tag === "select") {
        questionUnits.push({ kind: "select", els: [el] });
      }
    }

    for (const [key, els] of groupedNames) {
      const type = key.startsWith("radio:") ? "radio" : "checkbox";
      questionUnits.push({ kind: "choice", type, els });
    }

    // 按 DOM 出现顺序排序，保证题目编号与页面一致
    questionUnits.sort((a, b) => {
      if (a.els[0] === b.els[0]) return 0;
      const rel = a.els[0].compareDocumentPosition(b.els[0]);
      return rel & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1;
    });

    const questions = questionUnits.map((unit, idx) => {
      const container = findContainer(unit.els);
      const rawOptionTexts =
        unit.kind === "choice" || unit.kind === "select"
          ? unit.els.map(el =>
              unit.kind === "select"
                ? textOf(el.options[el.selectedIndex] || el.options[0])
                : optionText(el)
            )
          : [];

      const options =
        unit.kind === "choice" || unit.kind === "select"
          ? unit.els.map((el, i) => ({
              option_id: letterAt(i),
              label: rawOptionTexts[i],
              value:
                unit.kind === "select"
                  ? el.options[el.selectedIndex]?.value ?? ""
                  : el.getAttribute("value") ?? "",
              checked:
                unit.kind === "select"
                  ? el.options[el.selectedIndex]?.selected ?? false
                  : el.checked
            }))
          : [];

      const stem = extractStem(container, rawOptionTexts);

      let type;
      if (unit.kind === "choice") {
        type =
          unit.type === "radio"
            ? isTrueFalse(rawOptionTexts)
              ? "true_false"
              : "single_choice"
            : "multiple_choice";
      } else if (unit.kind === "select") {
        type = "single_choice";
      } else if (unit.inputType === "textarea") {
        type = "short_answer";
      } else {
        type = "fill_blank";
      }

      const question = {
        question_id: `q${idx + 1}`,
        type,
        stem,
        options,
        target: {
          name: unit.els[0].getAttribute("name") || "",
          input_type:
            unit.kind === "choice"
              ? unit.type
              : unit.kind === "select"
                ? "select"
                : unit.inputType,
          count: unit.els.length,
          dom_index: idx
        },
        parse_confidence: stem ? 0.8 : 0.4
      };

      return question;
    });

    const byType = questions.reduce((acc, q) => {
      acc[q.type] = (acc[q.type] || 0) + 1;
      return acc;
    }, {});

    return {
      url: location.origin === "null" ? location.href : location.origin,
      title: document.title,
      parsedAt: new Date().toISOString(),
      questionCount: questions.length,
      byType,
      questions
    };
  }

  window.__UAA_parsePage = parsePage;

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (message.action === "PARSE_PAGE") {
      sendResponse(parsePage());
    }
  });
})();
