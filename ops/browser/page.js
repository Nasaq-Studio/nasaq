// Describe the visible page as text, and number everything that can be used.
() => {
  const BLOCK = /^(P|DIV|LI|UL|OL|H\d|SECTION|ARTICLE|ASIDE|HEADER|FOOTER|MAIN|NAV|FORM|TR|TABLE|DL|DT|DD|FIELDSET|DETAILS|BR)$/;
  const SKIP = /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|SVG|IFRAME)$/;
  const clean = (text) => (text || "").replace(/\s+/g, " ").trim();
  const quote = (text) => JSON.stringify(clean(text));
  const lines = [""];
  let count = 0;
  const add = (text) => (lines[lines.length - 1] += text);
  const number = (element) => {
    element.setAttribute("data-nasaq", ++count);
    return `[${count}]`;
  };
  const name = (element) =>
    clean(element.labels?.[0]?.innerText || element.getAttribute("aria-label") || element.placeholder || element.name);
  // One with only an icon is known by what the page says about it, and then by its address.
  const words = (element) => {
    const picture = element.querySelector("img[alt]:not([alt=''])")?.alt || element.querySelector("svg title")?.textContent;
    const where = element.href && element.getAttribute("href").split(/[?#]/)[0].split("/").filter(Boolean).pop();
    const found = [element.innerText, element.tagName === "LI" ? "" : element.value, element.getAttribute("aria-label"), element.title, picture, element.name, element.id, where];
    return found.map((text) => clean(String(text ?? ""))).find(Boolean) || "";
  };
  // Scripts make buttons and fields of other elements too.
  const ROLE = { button: "button", link: "link", menuitem: "button", tab: "button", option: "button", switch: "button" };
  const field = (element) => {
    const type = element.type;
    if (["hidden", "password"].includes(type)) return;
    if (type === "file") {
      const names = [...element.files].map((file) => file.name);
      return add(` ${number(element)} file field ${quote(name(element))} = ${JSON.stringify(names)}`);
    }
    if (element.disabled || element.readOnly) return add(` (locked field ${quote(name(element))})`);
    let text = ` ${number(element)} `;
    if (type === "checkbox" || type === "radio") {
      text += `${type} ${quote(name(element))} ${element.checked ? "on" : "off"}`;
    } else if (element.tagName === "SELECT") {
      const options = [...element.options].map((option) => clean(option.text));
      text += `choice ${quote(name(element))} = ${quote(element.selectedOptions[0]?.text)}, options: ${JSON.stringify(options)}`;
    } else {
      text += `field ${quote(name(element))} = ${JSON.stringify(element.value)}`;
    }
    add(text + (element.required ? " (required)" : ""));
  };
  const walk = (node) => {
    if (node.nodeType === 3) return add(node.data.replace(/\s+/g, " "));
    if (node.nodeType !== 1 || SKIP.test(node.tagName.toUpperCase())) return;
    const tag = node.tagName;
    if (tag === "BR") return lines.push("");
    if (!node.checkVisibility({ visibilityProperty: true })) return;
    if (tag === "LABEL") {
      // The text of a label is already part of its field.
      for (const element of node.querySelectorAll("input,select,textarea")) field(element);
      return;
    }
    if (BLOCK.test(tag)) lines.push("");
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(tag)) {
      if (["submit", "button", "image", "reset"].includes(node.type)) add(` ${number(node)} button ${quote(words(node))}`);
      else field(node);
    } else if (tag === "BUTTON" || tag === "SUMMARY") add(` ${number(node)} button ${quote(words(node))}${node.disabled ? " (off)" : ""} `);
    else if (tag === "A" && node.href) add(` ${number(node)} link ${quote(words(node))} `);
    else if (node.isContentEditable) add(` ${number(node)} field ${quote(node.getAttribute("aria-label") || node.dataset.placeholder)} = ${JSON.stringify(node.innerText.trim())}`);
    else if (ROLE[node.getAttribute("role")] && !node.querySelector("a[href],button,input,select,textarea")) {
      add(` ${number(node)} ${ROLE[node.getAttribute("role")]} ${quote(words(node))} `);
    }
    else {
      if (/^H[1-4]$/.test(tag)) add("# ");
      for (const child of node.childNodes) walk(child);
    }
    if (BLOCK.test(tag)) lines.push("");
  };
  document.querySelectorAll("[data-nasaq]").forEach((element) => element.removeAttribute("data-nasaq"));
  walk(document.body);
  return lines.map(clean).filter(Boolean).join("\n");
}
