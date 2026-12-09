"use strict";

/*
 * Template editor. The draft is the template JSON itself: moving or editing an element
 * changes only the properties concerned, so field bindings, formats and every other
 * property stay exactly as they were. Coordinates are always kept in the template's unit
 * (mm or cm); the canvas converts them to screen pixels with one scale factor, so browser
 * zoom or window size never changes what is saved.
 */

const NBSP = " ";
const MM_PER_UNIT = { mm: 1, cm: 10 };
const MM_PER_PT = 25.4 / 72;
const CONTAINED = new Set(["text", "qr", "stack"]); // must stay inside the tag (rule 17)
const STASH_KEY = "ptg-editor-draft";
const ID_PATTERN = /^[a-z0-9][a-z0-9-]{0,63}$/;
const RESERVED_IDS = new Set(["con", "prn", "aux", "nul",
  ...Array.from({ length: 10 }, (_, i) => `com${i}`), ...Array.from({ length: 10 }, (_, i) => `lpt${i}`)]);

const TYPE_NAMES = {
  text: "Текст", image: "Изображение", qr: "QR-код", rect: "Прямоугольник", ellipse: "Эллипс", stack: "Группа",
};
const FIELD_NAMES = {
  id: "ID товара", name: "Название товара", currency: "Валюта",
  price_without_tariff: "Цена без тарифа", price_with_tariff: "Цена с тарифом",
  "installment.monthly_payment": "Платёж в месяц", "installment.months": "Срок рассрочки, мес",
  "tariff.minutes_to_other_networks": "Минуты на другие сети", "tariff.internet_gb": "Интернет, ГБ",
  qr_data: "Данные для QR",
};
const FORMAT_NAMES = { thousands: "Разряды (1 234 567)" };
const PROP_NAMES = {
  x: "X", y: "Y", width: "Ширина", height: "Высота", size: "Размер", content: "Содержимое",
  font_size_pt: "Размер шрифта", min_font_size_pt: "Мин. размер шрифта", bold: "Жирный", color: "Цвет",
  align: "Выравнивание", valign: "Вертикально", overflow: "Перенос", max_lines: "Макс. строк",
  line_height: "Межстрочный", field: "Поле", background: "Фон", error_correction: "Коррекция ошибок",
  quiet_zone_modules: "Поля QR", fill: "Заливка", stroke: "Обводка", stroke_width_pt: "Толщина обводки",
  dash_pt: "Пунктир", corner_radius: "Скругление", src: "Файл", fit: "Масштаб", gap: "Отступ",
  children: "Элементы группы", name: "Название", description: "Описание", id: "ID", unit: "Единицы",
  "size.width": "Ширина ценника", "size.height": "Высота ценника", elements: "Элементы",
};

const state = {
  fields: [],          // [{path, kind}]
  formatters: [],      // [{name, kind}]
  products: [],
  templates: [],       // summaries of saved templates
  unavailable: [],
  draft: null,         // the template being edited
  isNew: false,        // not saved yet: «Сохранить» creates it
  savedKey: null,      // JSON of the draft as last saved
  previewKey: null,    // JSON of draft + product at the last successful preview
  previewUrl: null,
  selected: null,      // index of the selected element
  errors: [],          // [{path, message}]
  scale: 1,            // screen px per template unit
};

const $ = (id) => document.getElementById(id);
const tagEl = $("tag");

class SignedOut extends Error {}

// --- small helpers ------------------------------------------------------------------------

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child !== null && child !== undefined && child !== false) {
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
  }
  return node;
}

const draftKey = () => JSON.stringify(state.draft);
const previewKeyNow = () => JSON.stringify({ t: state.draft, p: $("product-select").value });
const unit = () => state.draft.unit;
const unitLabel = () => (unit() === "cm" ? "см" : "мм");
const step = () => (unit() === "cm" ? 0.01 : 0.1);
const fromMm = (mm) => mm / MM_PER_UNIT[unit()];
const fmt = (n) => String(Number(n.toFixed(4))).replace(".", ",");

function roundToStep(value) {
  const s = step();
  return Number((Math.round(value / s) * s).toFixed(4));
}

function px(value) {
  return `${value * state.scale}px`;
}

function ptToPx(pt) {
  return fromMm(pt * MM_PER_PT) * state.scale;
}

function elementSize(el) {
  return el.type === "qr" ? [el.size, el.size] : [el.width, el.height];
}

function segmentsOf(content) {
  if (typeof content === "string") return [{ text: content }];
  return (content || []).map((s) => (typeof s === "string" ? { text: s } : s));
}

function fieldKind(path) {
  return state.fields.find((f) => f.path === path)?.kind;
}

function selectedProduct() {
  return state.products.find((p) => p.id === $("product-select").value) || null;
}

function productValue(product, path) {
  let value = product;
  for (const part of path.split(".")) {
    if (value === null || value === undefined) return undefined;
    value = value[part];
  }
  return value;
}

function formatValue(value, format) {
  if (format === "thousands") {
    const n = Math.trunc(Number(value));
    const digits = String(Math.abs(n)).replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
    return n < 0 ? `-${digits}` : digits;
  }
  return String(value);
}

function notify(text, kind = "info") {
  const box = $("notice");
  box.replaceChildren(...(Array.isArray(text) ? text : [text]));
  box.className = `notice ${kind}`;
  box.hidden = false;
  clearTimeout(notify.timer);
  if (kind === "success") notify.timer = setTimeout(() => { box.hidden = true; }, 3500);
}

// --- server -------------------------------------------------------------------------------

async function api(method, url, body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(url, options);
  if (response.status === 401) {
    signedOut();
    throw new SignedOut();
  }
  return response;
}

function signedOut() {
  if (state.draft) {
    sessionStorage.setItem(STASH_KEY, JSON.stringify({
      draft: state.draft, isNew: state.isNew, savedKey: state.savedKey,
    }));
  }
  notify([
    "Сеанс завершён. Черновик сохранён в этой вкладке и откроется после входа. ",
    h("a", { href: "/login" }, "Войти снова"),
  ], "error");
}

async function readError(response) {
  try {
    return (await response.json()).detail;
  } catch {
    return null;
  }
}

// --- error messages -----------------------------------------------------------------------

const TRANSLATIONS = [
  [/^Field required$/, "обязательное поле"],
  [/^Input should be greater than (\S+)$/, "должно быть больше $1"],
  [/^Input should be greater than or equal to (\S+)$/, "должно быть не меньше $1"],
  [/^Input should be a valid number.*$/, "должно быть числом"],
  [/^Input should be a valid string$/, "должно быть текстом"],
  [/^String should match pattern.*$/, "неверный формат"],
  [/^Extra inputs are not permitted$/, "лишнее свойство"],
  [/^.* starts left of the tag \(x=(\S+) (mm|cm)\)$/, "выходит за левый край ценника (x = $1 $2)"],
  [/^.* starts above the tag \(y=(\S+) (mm|cm)\)$/, "выходит за верхний край ценника (y = $1 $2)"],
  [/^.* ends at x=(\S+) (mm|cm), past the tag width of (\S+) (?:mm|cm)$/,
    "выходит за правый край ценника: заканчивается на x = $1 $2 при ширине ценника $3 $2"],
  [/^.* ends at y=(\S+) (mm|cm), past the tag height of (\S+) (?:mm|cm)$/,
    "выходит за нижний край ценника: заканчивается на y = $1 $2 при высоте ценника $3 $2"],
  [/^missing value$/, "у товара нет этого значения"],
  [/^text '(.*)' does not fit (.*) even at (\S+) pt$/, "текст «$1» не помещается даже при размере $3 pt"],
  [/^content is .* wide, but the stack is .*$/, "содержимое группы шире её рамки"],
  [/is .* high, but the stack is .*$/, "элемент выше рамки группы"],
  [/^characters not in the bundled font: (.*)$/, "символов нет в шрифте: $1"],
  [/font has no glyph for (.*)$/, "символов нет в шрифте: $1"],
  [/^explicit line breaks need overflow "wrap"$/, "переносы строк возможны только в режиме «С переносом»"],
  [/^max_lines above 1 requires overflow "wrap"$/, "больше одной строки — только в режиме «С переносом»"],
  [/^must not exceed font_size_pt.*$/, "не может быть больше размера шрифта"],
  [/^asset not found: (.*)$/, "файл не найден: $1"],
  [/the id cannot be changed/, "ID шаблона нельзя изменить"],
  [/^unknown product$/, "товар не найден"],
];

function translate(message) {
  for (const [pattern, replacement] of TRANSLATIONS) {
    if (pattern.test(message)) {
      return message.replace(pattern, replacement).replace(/ mm/g, " мм").replace(/ cm/g, " см");
    }
  }
  return message;
}

/** Turns a 422 body (template errors or print issues) into [{path, message}]. */
function errorsFrom(detail) {
  if (!detail) return [{ path: "", message: "неизвестная ошибка" }];
  if (typeof detail === "string") return [{ path: "", message: translate(detail) }];
  if (Array.isArray(detail)) { // FastAPI request validation
    return detail.map((e) => ({ path: "", message: `${(e.loc || []).join(".")}: ${translate(e.msg)}` }));
  }
  return (detail.errors || []).map((e) => {
    if ("reason" in e) { // print issue from preview
      const field = e.field ? ` (${FIELD_NAMES[e.field] || e.field})` : "";
      return { path: e.element || "", message: translate(e.reason) + field };
    }
    const path = e.field === "(template)" || e.field === "(file)" ? "" : e.field;
    return { path, message: translate(e.message) };
  });
}

function elementIndexOf(path) {
  const match = /^elements\[(\d+)\]/.exec(path || "");
  return match ? Number(match[1]) : null;
}

function errorsForElement(index) {
  return state.errors.filter((e) => elementIndexOf(e.path) === index);
}

/** Errors whose path is `base.key`, `base.key[...]` or `base.key.…`. */
function errorsAt(path) {
  return state.errors.filter((e) => e.path === path || e.path.startsWith(`${path}[`) || e.path.startsWith(`${path}.`));
}

function describePath(path) {
  if (!path) return "Шаблон";
  const index = elementIndexOf(path);
  if (index === null) return PROP_NAMES[path] || path;
  const el = state.draft.elements[index];
  const rest = path.replace(/^elements\[\d+\]\.?/, "");
  const prop = rest.split(/[.[]/)[0];
  const what = `Элемент ${index + 1}${el ? ` (${TYPE_NAMES[el.type] || el.type})` : ""}`;
  return prop ? `${what}, ${PROP_NAMES[prop] || prop}` : what;
}

// --- canvas -------------------------------------------------------------------------------

function layoutStage() {
  const stage = $("stage");
  const { width, height } = state.draft.size;
  const pad = 24;
  const scale = Math.min((stage.clientWidth - 2 * pad) / width, (stage.clientHeight - 2 * pad) / height);
  state.scale = Math.max(0.05, scale);
  tagEl.style.width = px(width);
  tagEl.style.height = px(height);
  $("canvas-info").textContent =
    `${state.draft.name || state.draft.id} · ${fmt(width)} × ${fmt(height)} ${unitLabel()}` +
    (state.isNew ? " · новый, ещё не сохранён" : "");
}

function renderCanvas() {
  if (!state.draft) return;
  layoutStage();
  tagEl.replaceChildren(...state.draft.elements.map(renderElement));
  for (const node of tagEl.querySelectorAll("[data-fit]")) fitText(node);
  for (const node of tagEl.querySelectorAll(".el-stack")) fitStack(node);
}

function renderElement(el, index) {
  const [w, hgt] = elementSize(el);
  const node = h("div", {
    class: `el el-${el.type}`,
    "data-index": index,
    title: `${index + 1}. ${TYPE_NAMES[el.type] || el.type}`,
  });
  Object.assign(node.style, { left: px(el.x), top: px(el.y), width: px(w), height: px(hgt) });
  node.classList.toggle("selected", index === state.selected);
  node.classList.toggle("has-error", errorsForElement(index).length > 0);

  const product = selectedProduct();
  if (el.type === "text") {
    node.style.justifyContent = { top: "flex-start", center: "center", bottom: "flex-end" }[el.valign || "top"];
    const text = h("div", { class: "text" });
    applyTextStyle(text, el);
    text.append(...renderSegments(el.content, product));
    text.dataset.fit = "1";
    node.append(text);
  } else if (el.type === "stack") {
    renderStack(node, el, product);
  } else if (el.type === "image") {
    node.append(imageNode(el));
  } else if (el.type === "qr") {
    node.append(qrNode(el, product));
  } else if (el.type === "rect" || el.type === "ellipse") {
    applyShape(node, el);
  }
  node.addEventListener("pointerdown", (event) => startDrag(event, index));
  return node;
}

function applyTextStyle(node, style) {
  Object.assign(node.style, {
    fontSize: `${ptToPx(style.font_size_pt)}px`,
    fontWeight: style.bold ? "700" : "400",
    color: style.color || "#000000",
    textAlign: style.align || "left",
    lineHeight: String(style.line_height ?? 1.2),
    whiteSpace: style.overflow === "wrap" ? "pre-wrap" : "pre",
    overflowWrap: style.overflow === "wrap" ? "anywhere" : "normal",
  });
}

function renderSegments(content, product) {
  return segmentsOf(content).map((segment) => {
    if ("text" in segment) return document.createTextNode(segment.text);
    const name = FIELD_NAMES[segment.field] || segment.field;
    const value = product ? productValue(product, segment.field) : undefined;
    if (value === undefined || value === null) {
      return h("span", { class: "field missing", title: `Нет значения: ${name}` }, `‹${name}›`);
    }
    return h("span", { class: "field", title: `Поле: ${name}` }, formatValue(value, segment.format));
  });
}

/** Shrinks the font in 0.25 pt steps down to min_font_size_pt, like the PDF renderer. */
function fitText(textNode) {
  const box = textNode.parentElement;
  const el = state.draft.elements[Number(box.dataset.index)];
  const minimum = el.min_font_size_pt ?? el.font_size_pt;
  const lineHeight = el.line_height ?? 1.2;
  const fits = () => {
    if (el.overflow === "wrap") {
      const maxLines = el.max_lines;
      const lineCap = maxLines ? maxLines * lineHeight * parseFloat(textNode.style.fontSize) + 1 : Infinity;
      return textNode.scrollHeight <= Math.min(box.clientHeight + 1, lineCap);
    }
    return textNode.scrollWidth <= box.clientWidth + 1;
  };
  let size = el.font_size_pt;
  for (let i = 0; i < 400 && !fits() && size - 0.25 >= minimum - 1e-9; i++) {
    size -= 0.25;
    textNode.style.fontSize = `${ptToPx(size)}px`;
  }
  box.classList.toggle("overflowing", !fits());
}

function renderStack(node, el, product) {
  Object.assign(node.style, {
    justifyContent: { left: "flex-start", center: "center", right: "flex-end" }[el.align || "left"],
    alignItems: { top: "flex-start", center: "center", bottom: "flex-end" }[el.valign || "center"],
    gap: px(el.gap || 0),
  });
  for (const child of el.children) {
    if (child.type === "image") {
      const img = imageNode(child);
      Object.assign(img.style, { width: px(child.width), height: px(child.height) });
      node.append(img);
    } else {
      const text = h("div", { class: "stack-text" });
      applyTextStyle(text, child);
      if (child.width) text.style.width = px(child.width);
      text.dataset.size = child.font_size_pt;
      text.dataset.min = child.min_font_size_pt ?? child.font_size_pt;
      text.dataset.wrap = child.overflow === "wrap" ? "1" : "";
      text.append(...renderSegments(child.content, product));
      node.append(text);
    }
  }
}

/** Single-line texts of a group shrink by one common factor until the group fits its box. */
function fitStack(node) {
  const texts = [...node.querySelectorAll(".stack-text")].filter((t) => !t.dataset.wrap);
  if (!texts.length) return;
  const floor = Math.max(...texts.map((t) => Number(t.dataset.min) / Number(t.dataset.size)));
  const tooWide = () => node.scrollWidth > node.clientWidth + 1;
  let factor = 1;
  while (tooWide() && factor - 0.01 >= floor - 1e-9) {
    factor -= 0.01;
    for (const t of texts) t.style.fontSize = `${ptToPx(Number(t.dataset.size) * factor)}px`;
  }
  node.classList.toggle("overflowing", tooWide());
}

function imageNode(el) {
  const img = h("img", { src: `/assets/${el.src.split("/").map(encodeURIComponent).join("/")}`, alt: "", draggable: "false" });
  img.style.objectFit = el.fit === "fill" ? "fill" : "contain";
  return img;
}

function qrNode(el, product) {
  const field = el.field || "qr_data";
  const value = product ? productValue(product, field) : undefined;
  if (value === undefined || value === null || value === "") {
    return h("div", { class: "qr-missing" }, `QR: нет «${FIELD_NAMES[field] || field}»`);
  }
  const background = "background" in el && el.background === null ? "none" : (el.background || "#FFFFFF");
  const params = new URLSearchParams({
    data: String(value),
    error_correction: el.error_correction || "M",
    quiet_zone_modules: String(el.quiet_zone_modules ?? 4),
    color: el.color || "#000000",
    background,
  });
  return h("img", { src: `/api/qr.svg?${params}`, alt: "QR", draggable: "false" });
}

function applyShape(node, el) {
  node.style.background = el.fill || "transparent";
  if (el.stroke) {
    const width = Math.max(ptToPx(el.stroke_width_pt ?? 0.5), 0.75);
    node.style.border = `${width}px ${el.dash_pt ? "dashed" : "solid"} ${el.stroke}`;
  }
  node.style.borderRadius = el.type === "ellipse" ? "50%" : px(el.corner_radius || 0);
}

// --- selection and dragging ---------------------------------------------------------------

function select(index) {
  state.selected = index;
  for (const node of tagEl.children) node.classList.toggle("selected", Number(node.dataset.index) === index);
  renderElementList();
  renderProps();
}

function clampInside(el, x, y) {
  if (!CONTAINED.has(el.type)) return [x, y];
  const [w, hgt] = elementSize(el);
  const { width, height } = state.draft.size;
  const s = step();
  const maxX = Math.floor((width - w) / s + 1e-6) * s;
  const maxY = Math.floor((height - hgt) / s + 1e-6) * s;
  if (maxX >= 0) x = Math.min(Math.max(x, 0), Number(maxX.toFixed(4)));
  if (maxY >= 0) y = Math.min(Math.max(y, 0), Number(maxY.toFixed(4)));
  return [x, y];
}

function startDrag(event, index) {
  if (event.button !== 0) return;
  event.preventDefault();
  event.stopPropagation();
  const node = event.currentTarget;
  if (state.selected !== index) select(index);
  const el = state.draft.elements[index];
  const start = { cx: event.clientX, cy: event.clientY, x: el.x, y: el.y };
  let moved = false;
  node.setPointerCapture(event.pointerId);

  const onMove = (e) => {
    if (!moved && Math.hypot(e.clientX - start.cx, e.clientY - start.cy) < 3) return;
    moved = true;
    // Screen pixels → template units with the current scale; only x and y change.
    const x = roundToStep(start.x + (e.clientX - start.cx) / state.scale);
    const y = roundToStep(start.y + (e.clientY - start.cy) / state.scale);
    [el.x, el.y] = clampInside(el, x, y);
    node.style.left = px(el.x);
    node.style.top = px(el.y);
    syncGeometryInputs();
  };
  const onEnd = () => {
    node.removeEventListener("pointermove", onMove);
    node.removeEventListener("pointerup", onEnd);
    node.removeEventListener("pointercancel", onEnd);
    if (moved) changed();
  };
  node.addEventListener("pointermove", onMove);
  node.addEventListener("pointerup", onEnd);
  node.addEventListener("pointercancel", onEnd);
}

function nudge(dx, dy) {
  const el = state.draft.elements[state.selected];
  [el.x, el.y] = clampInside(el, roundToStep(el.x + dx), roundToStep(el.y + dy));
  const node = tagEl.querySelector(`[data-index="${state.selected}"]`);
  if (node) {
    node.style.left = px(el.x);
    node.style.top = px(el.y);
  }
  syncGeometryInputs();
  changed();
}

function syncGeometryInputs() {
  for (const key of ["x", "y"]) {
    const input = $("props").querySelector(`input[data-key="${key}"]`);
    const el = state.draft.elements[state.selected];
    if (input && el && document.activeElement !== input) input.value = el[key];
  }
}

// --- element list -------------------------------------------------------------------------

function elementLabel(el) {
  const summary = (content) => segmentsOf(content)
    .map((s) => ("text" in s ? s.text : `‹${FIELD_NAMES[s.field] || s.field}›`)).join("").replace(/\s+/g, " ").trim();
  if (el.type === "text") return summary(el.content) || "Текст";
  if (el.type === "stack") {
    return el.children.map((c) => (c.type === "image" ? "🖼" : summary(c.content))).join(" ") || "Группа";
  }
  if (el.type === "qr") return `QR · ${FIELD_NAMES[el.field || "qr_data"] || el.field}`;
  if (el.type === "image") return el.src;
  return TYPE_NAMES[el.type];
}

function renderElementList() {
  const list = $("element-list");
  list.replaceChildren(...state.draft.elements.map((el, index) => {
    const count = errorsForElement(index).length;
    return h("li", {
      class: index === state.selected ? "selected" : "",
      onclick: () => select(index),
      title: TYPE_NAMES[el.type],
    },
    h("span", { class: "num" }, `${index + 1}.`),
    h("span", { class: "label" }, `${TYPE_NAMES[el.type]}: ${elementLabel(el)}`),
    count ? h("span", { class: "badge", title: "Ошибки" }, String(count)) : null);
  }));
}

// --- properties panel ---------------------------------------------------------------------

function errorNote(path) {
  const errors = errorsAt(path);
  return errors.length ? h("p", { class: "error" }, errors.map((e) => translate(e.message)).join("; ")) : null;
}

function markInvalid(input, path) {
  if (errorsAt(path).length) input.classList.add("invalid");
  return input;
}

/** Number input bound to obj[key]. Optional fields are removed when cleared, so the default applies. */
function numberField(label, obj, key, path, { optional = false, placeholder, stepValue, min, onChange } = {}) {
  const input = markInvalid(h("input", {
    type: "number", step: stepValue ?? "any", min, "data-key": key, placeholder,
    value: obj[key] ?? "",
  }), path);
  input.addEventListener("input", () => {
    if (input.value === "" && optional) delete obj[key];
    else {
      const value = Number(input.value);
      if (input.value === "" || !Number.isFinite(value)) return;
      obj[key] = value;
    }
    (onChange || edited)();
  });
  return h("label", {}, label, input, errorNote(path));
}

function selectField(label, obj, key, path, options, { defaultValue, onChange } = {}) {
  const current = obj[key] ?? defaultValue;
  const sel = markInvalid(h("select", {}, options.map(([value, text]) =>
    h("option", { value, selected: value === current }, text))), path);
  sel.addEventListener("change", () => {
    obj[key] = sel.value;
    (onChange || edited)();
  });
  return h("label", {}, label, sel, errorNote(path));
}

function checkField(label, obj, key, path) {
  const box = h("input", { type: "checkbox", checked: Boolean(obj[key]) });
  box.addEventListener("change", () => {
    obj[key] = box.checked;
    edited();
  });
  return h("div", {}, h("label", { class: "check" }, box, label), errorNote(path));
}

function colorField(label, obj, key, path, { optional = false, defaultValue = "#000000", placeholder } = {}) {
  const value = obj[key] ?? "";
  const hint = placeholder ?? (optional ? "нет" : defaultValue);
  const text = markInvalid(h("input", { value, placeholder: hint, maxlength: 9 }), path);
  const picker = h("input", { type: "color", value: /^#[0-9a-f]{6}/i.test(value) ? value.slice(0, 7) : defaultValue });
  text.addEventListener("input", () => {
    if (text.value === "" && optional) delete obj[key];
    else obj[key] = text.value;
    if (/^#[0-9a-f]{6}/i.test(text.value)) picker.value = text.value.slice(0, 7);
    edited();
  });
  picker.addEventListener("input", () => {
    text.value = picker.value.toUpperCase();
    obj[key] = text.value;
    edited();
  });
  return h("label", {}, label, h("div", { class: "color-input" }, text, picker), errorNote(path));
}

function geometryFields(el, base) {
  const u = unitLabel();
  const s = step();
  const fields = [h("div", { class: "row" },
    numberField(`X, ${u}`, el, "x", `${base}.x`, { stepValue: s }),
    numberField(`Y, ${u}`, el, "y", `${base}.y`, { stepValue: s }))];
  if (el.type === "qr") {
    fields.push(numberField(`Размер (с полями), ${u}`, el, "size", `${base}.size`, { stepValue: s, min: 0 }));
  } else {
    fields.push(h("div", { class: "row" },
      numberField(`Ширина, ${u}`, el, "width", `${base}.width`, { stepValue: s, min: 0 }),
      numberField(`Высота, ${u}`, el, "height", `${base}.height`, { stepValue: s, min: 0 })));
  }
  return fields;
}

const ALIGN_OPTIONS = [["left", "Слева"], ["center", "По центру"], ["right", "Справа"]];
const VALIGN_OPTIONS = [["top", "Сверху"], ["center", "По центру"], ["bottom", "Снизу"]];

function contentEditor(el, base) {
  if (typeof el.content === "string") el.content = segmentsOf(el.content);
  const path = `${base}.content`;
  const rows = el.content.map((segment, i) => {
    const segPath = `${path}[${i}]`;
    const remove = h("button", {
      type: "button", class: "link danger", title: "Убрать часть", "aria-label": "Убрать часть",
      onclick: () => { el.content.splice(i, 1); edited(); renderProps(); },
      disabled: el.content.length === 1,
    }, "✕");
    if (typeof segment === "string") el.content[i] = segment = { text: segment };
    if ("text" in segment) {
      const area = markInvalid(h("textarea", { rows: 1 }), segPath);
      area.value = segment.text;
      area.addEventListener("input", () => { segment.text = area.value; edited(); });
      return h("div", { class: "segment" },
        h("div", { class: "row" }, h("span", { class: "kind" }, "Текст"), remove), area, errorNote(segPath));
    }
    const fieldSel = markInvalid(h("select", {}, state.fields.map((f) =>
      h("option", { value: f.path, selected: f.path === segment.field }, FIELD_NAMES[f.path] || f.path))), `${segPath}.field`);
    const formats = [["", "Как есть"], ...state.formatters
      .filter((f) => f.kind === fieldKind(segment.field)).map((f) => [f.name, FORMAT_NAMES[f.name] || f.name])];
    const formatSel = markInvalid(h("select", {}, formats.map(([value, text]) =>
      h("option", { value, selected: value === (segment.format || "") }, text))), `${segPath}.format`);
    fieldSel.addEventListener("change", () => {
      segment.field = fieldSel.value;
      const allowed = state.formatters.filter((f) => f.kind === fieldKind(segment.field)).map((f) => f.name);
      if (segment.format && !allowed.includes(segment.format)) delete segment.format;
      edited();
      renderProps();
    });
    formatSel.addEventListener("change", () => {
      if (formatSel.value) segment.format = formatSel.value;
      else delete segment.format;
      edited();
    });
    return h("div", { class: "segment" },
      h("div", { class: "row" }, h("span", { class: "kind" }, "Значение товара"), remove),
      fieldSel, h("div", { class: "row" }, formatSel), errorNote(segPath));
  });
  const own = state.errors.filter((e) => e.path === path);
  return h("fieldset", {}, h("legend", {}, "Содержимое"),
    own.length ? h("p", { class: "error" }, own.map((e) => translate(e.message)).join("; ")) : null,
    rows,
    h("div", { class: "segment-actions" },
      h("button", { type: "button", onclick: () => { el.content.push({ text: "" }); edited(); renderProps(); } }, "+ Текст"),
      h("button", { type: "button", onclick: () => { el.content.push({ field: "name" }); edited(); renderProps(); } }, "+ Значение товара")));
}

function textFields(el, base) {
  return [
    contentEditor(el, base),
    h("div", { class: "row" },
      numberField("Шрифт, pt", el, "font_size_pt", `${base}.font_size_pt`, { stepValue: 0.1, min: 0 }),
      numberField("Мин. шрифт, pt", el, "min_font_size_pt", `${base}.min_font_size_pt`,
        { optional: true, placeholder: "не уменьшать", stepValue: 0.1, min: 0 })),
    checkField("Жирный", el, "bold", `${base}.bold`),
    colorField("Цвет", el, "color", `${base}.color`),
    h("div", { class: "row" },
      selectField("По горизонтали", el, "align", `${base}.align`, ALIGN_OPTIONS, { defaultValue: "left" }),
      el.type === "text"
        ? selectField("По вертикали", el, "valign", `${base}.valign`, VALIGN_OPTIONS, { defaultValue: "top" })
        : null),
    h("div", { class: "row" },
      selectField("Перенос", el, "overflow", `${base}.overflow`,
        [["single_line", "В одну строку"], ["wrap", "С переносом"]], { defaultValue: "single_line", onChange: () => { edited(); renderProps(); } }),
      (el.overflow === "wrap")
        ? numberField("Макс. строк", el, "max_lines", `${base}.max_lines`, { optional: true, placeholder: "без ограничения", stepValue: 1, min: 1 })
        : null),
    numberField("Межстрочный интервал", el, "line_height", `${base}.line_height`, { optional: true, placeholder: "1,2", stepValue: 0.05, min: 0 }),
  ];
}

function qrFields(el, base) {
  const textFieldsOnly = state.fields.filter((f) => f.kind === "text").map((f) => [f.path, FIELD_NAMES[f.path] || f.path]);
  const transparent = h("input", { type: "checkbox", checked: "background" in el && el.background === null });
  transparent.addEventListener("change", () => {
    if (transparent.checked) el.background = null;
    else delete el.background;
    edited();
    renderProps();
  });
  return [
    selectField("Данные из поля", el, "field", `${base}.field`, textFieldsOnly, { defaultValue: "qr_data" }),
    colorField("Цвет", el, "color", `${base}.color`),
    h("label", { class: "check" }, transparent, "Прозрачный фон"),
    el.background === null ? null : colorField("Фон", el, "background", `${base}.background`, { optional: true, defaultValue: "#FFFFFF", placeholder: "#FFFFFF" }),
    h("div", { class: "row" },
      selectField("Коррекция ошибок", el, "error_correction", `${base}.error_correction`,
        [["L", "L (7%)"], ["M", "M (15%)"], ["Q", "Q (25%)"], ["H", "H (30%)"]], { defaultValue: "M" }),
      numberField("Поля, модулей", el, "quiet_zone_modules", `${base}.quiet_zone_modules`, { optional: true, placeholder: "4", stepValue: 1, min: 4 })),
    h("p", { class: "hint" }, "QR-код строится из данных выбранного товара при каждой отрисовке; картинка не сохраняется."),
  ];
}

function shapeFields(el, base) {
  return [
    colorField("Заливка", el, "fill", `${base}.fill`, { optional: true, defaultValue: "#FFFFFF" }),
    colorField("Обводка", el, "stroke", `${base}.stroke`, { optional: true, defaultValue: "#000000" }),
    numberField("Толщина обводки, pt", el, "stroke_width_pt", `${base}.stroke_width_pt`, { optional: true, placeholder: "0,5", stepValue: 0.05, min: 0 }),
    el.type === "rect"
      ? numberField(`Скругление, ${unitLabel()}`, el, "corner_radius", `${base}.corner_radius`, { optional: true, placeholder: "0", stepValue: step(), min: 0 })
      : null,
  ];
}

function stackFields(el, base) {
  return [
    h("p", { class: "hint" }, "Группа перемещается целиком; элементы внутри выстраиваются слева направо."),
    h("div", { class: "row" },
      selectField("По горизонтали", el, "align", `${base}.align`, ALIGN_OPTIONS, { defaultValue: "left" }),
      selectField("По вертикали", el, "valign", `${base}.valign`, VALIGN_OPTIONS, { defaultValue: "center" })),
    numberField(`Отступ между элементами, ${unitLabel()}`, el, "gap", `${base}.gap`, { optional: true, placeholder: "0", stepValue: step(), min: 0 }),
    h("fieldset", {}, h("legend", {}, "Состав группы"),
      h("ol", { class: "children-list" }, el.children.map((child, j) => h("li", {},
        child.type === "image" ? `Изображение: ${child.src}` : `Текст: ${elementLabel({ type: "text", content: child.content })}`,
        errorNote(`${base}.children[${j}]`))))),
  ];
}

function imageFields(el, base) {
  return [
    h("label", {}, "Файл", h("input", { value: `assets/${el.src}`, readonly: true }), errorNote(`${base}.src`)),
    selectField("Масштаб", el, "fit", `${base}.fit`, [["contain", "Вписать"], ["fill", "Растянуть"]], { defaultValue: "contain" }),
  ];
}

function templateFields() {
  const d = state.draft;
  const nameInput = markInvalid(h("input", { value: d.name ?? "", placeholder: d.id }), "name");
  nameInput.addEventListener("input", () => {
    if (nameInput.value) d.name = nameInput.value; else delete d.name;
    changed();
    layoutStage();
  });
  const descInput = markInvalid(h("textarea", { rows: 2 }), "description");
  descInput.value = d.description ?? "";
  descInput.addEventListener("input", () => {
    if (descInput.value) d.description = descInput.value; else delete d.description;
    changed();
  });
  const general = state.errors.filter((e) => !e.path);
  return [
    general.length ? h("div", { class: "prop-errors" }, general.map((e) => h("div", {}, e.message))) : null,
    h("label", {}, "ID", h("input", { value: d.id, readonly: true }), errorNote("id")),
    h("label", {}, "Название", nameInput, errorNote("name")),
    h("label", {}, "Описание", descInput, errorNote("description")),
    h("label", {}, "Единицы", h("input", { value: unitLabel(), readonly: true })),
    h("div", { class: "row" },
      numberField(`Ширина, ${unitLabel()}`, d.size, "width", "size.width", { stepValue: step(), min: 0, onChange: () => { renderCanvas(); changed(); } }),
      numberField(`Высота, ${unitLabel()}`, d.size, "height", "size.height", { stepValue: step(), min: 0, onChange: () => { renderCanvas(); changed(); } })),
    h("p", { class: "hint" }, "Выберите элемент на ценнике или в списке, чтобы изменить его."),
  ];
}

function moveElement(index, delta) {
  const elements = state.draft.elements;
  const target = index + delta;
  if (target < 0 || target >= elements.length) return;
  [elements[index], elements[target]] = [elements[target], elements[index]];
  // Errors refer to positions; they are stale after reordering.
  state.errors = [];
  state.selected = target;
  renderAll();
  changed();
}

function deleteElement(index) {
  if (state.draft.elements.length === 1) {
    notify("В шаблоне должен остаться хотя бы один элемент.", "error");
    return;
  }
  state.draft.elements.splice(index, 1);
  state.errors = [];
  state.selected = null;
  renderAll();
  changed();
}

function renderProps() {
  const props = $("props");
  if (!state.draft) return props.replaceChildren();
  const index = state.selected;
  const el = index === null ? null : state.draft.elements[index];
  if (!el) {
    $("props-title").textContent = "Шаблон";
    props.replaceChildren(...templateFields().filter(Boolean));
    return;
  }
  const base = `elements[${index}]`;
  $("props-title").textContent = `${index + 1}. ${TYPE_NAMES[el.type] || el.type}`;
  const own = state.errors.filter((e) => e.path === base);
  const byType = {
    text: textFields, qr: qrFields, rect: shapeFields, ellipse: shapeFields, stack: stackFields, image: imageFields,
  }[el.type] || (() => []);
  props.replaceChildren(...[
    own.length ? h("div", { class: "prop-errors" }, own.map((e) => h("div", {}, translate(e.message)))) : null,
    ...geometryFields(el, base),
    ...byType(el, base),
    h("div", { class: "element-actions" },
      h("button", { type: "button", onclick: () => moveElement(index, 1), title: "Поверх следующего элемента" }, "Выше"),
      h("button", { type: "button", onclick: () => moveElement(index, -1), title: "Под предыдущий элемент" }, "Ниже"),
      h("button", { type: "button", onclick: () => select(null) }, "Снять выбор"),
      h("button", { type: "button", class: "danger", onclick: () => deleteElement(index) }, "Удалить")),
  ].filter(Boolean));
}

// --- adding elements ----------------------------------------------------------------------

function addElement(kind) {
  const { width, height } = state.draft.size;
  const margin = fromMm(2);
  const fit = (mm, limit) => roundToStep(Math.max(Math.min(fromMm(mm), limit - 2 * margin), step()));
  let el;
  if (kind === "qr") {
    const size = fit(20, Math.min(width, height));
    el = { type: "qr", x: 0, y: 0, size };
  } else {
    const w = fit(kind === "price" ? 30 : 40, width);
    const hgt = fit(kind === "price" ? 9 : 6, height);
    el = kind === "price"
      ? {
        type: "text", x: 0, y: 0, width: w, height: hgt, font_size_pt: 16, min_font_size_pt: 10, bold: true,
        align: "center", valign: "center",
        content: [{ field: "price_with_tariff", format: "thousands" }, { text: " ₸" }],
      }
      : {
        type: "text", x: 0, y: 0, width: w, height: hgt, font_size_pt: 10, min_font_size_pt: 6,
        content: [{ text: "Текст" }],
      };
  }
  const [w, hgt] = elementSize(el);
  [el.x, el.y] = clampInside(el, roundToStep((width - w) / 2), roundToStep((height - hgt) / 2));
  state.draft.elements.push(el);
  state.selected = state.draft.elements.length - 1;
  renderAll();
  changed();
}

// --- state changes ------------------------------------------------------------------------

/** After a property edit: redraw the canvas (the panel keeps focus) and update the status. */
function edited() {
  renderCanvas();
  renderElementList();
  changed();
}

function changed() {
  renderStatus();
}

function isDirty() {
  return Boolean(state.draft) && (state.isNew || draftKey() !== state.savedKey);
}

function renderStatus() {
  const status = $("save-status");
  if (!state.draft) {
    status.textContent = "";
    return;
  }
  const dirty = isDirty();
  status.textContent = state.isNew ? "Новый шаблон — ещё не сохранён" : dirty ? "Есть несохранённые изменения" : "Все изменения сохранены";
  status.className = `save-status ${dirty ? "dirty" : "saved"}`;

  const badge = $("preview-state");
  const body = document.querySelector(".preview-body");
  if (state.previewKey === null) {
    badge.textContent = "Предпросмотр ещё не создан";
    badge.className = "preview-state stale";
    body.classList.remove("stale");
  } else if (state.previewKey !== previewKeyNow()) {
    badge.textContent = "Есть изменения, которых нет в предпросмотре — нажмите «Предпросмотр»";
    badge.className = "preview-state stale";
    body.classList.add("stale");
  } else {
    badge.textContent = "Предпросмотр соответствует черновику";
    badge.className = "preview-state fresh";
    body.classList.remove("stale");
  }
}

function renderErrors() {
  const box = $("errors");
  box.hidden = state.errors.length === 0;
  $("error-list").replaceChildren(...state.errors.map((e) => {
    const index = elementIndexOf(e.path);
    const where = describePath(e.path);
    return h("li", {},
      index === null ? `${where}: ` : h("button", { type: "button", onclick: () => select(index) }, where),
      index === null ? null : ": ",
      translate(e.message));
  }));
}

function renderAll() {
  renderCanvas();
  renderElementList();
  renderProps();
  renderErrors();
  renderStatus();
}

function setErrors(errors) {
  state.errors = errors;
  renderAll();
}

// --- templates ----------------------------------------------------------------------------

function confirmDiscard() {
  return !isDirty() || window.confirm("Есть несохранённые изменения. Продолжить и потерять их?");
}

async function loadTemplateList(selectId) {
  const response = await api("GET", "/api/templates");
  const body = await response.json();
  state.templates = body.templates;
  state.unavailable = body.unavailable;
  const sel = $("template-select");
  const options = state.templates.map((t) => h("option", { value: t.id }, `${t.name || t.id} (${t.id})`));
  if (state.isNew && state.draft) {
    options.unshift(h("option", { value: state.draft.id }, `${state.draft.name || state.draft.id} — новый`));
  }
  for (const u of state.unavailable) {
    options.push(h("option", { value: "", disabled: true }, `⚠ ${u.filename} — содержит ошибки`));
  }
  sel.replaceChildren(...options);
  if (selectId) sel.value = selectId;
}

async function openTemplate(id) {
  const response = await api("GET", `/api/templates/${encodeURIComponent(id)}`);
  if (!response.ok) {
    notify(`Не удалось открыть шаблон «${id}»: ${errorsFrom(await readError(response)).map((e) => e.message).join("; ")}`, "error");
    return;
  }
  state.draft = await response.json();
  state.isNew = false;
  state.savedKey = draftKey();
  state.selected = null;
  state.errors = [];
  resetPreview();
  $("template-select").value = id;
  history.replaceState(null, "", `#${encodeURIComponent(id)}`);
  renderAll();
}

function resetPreview() {
  state.previewKey = null;
  if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
  state.previewUrl = null;
  $("preview-frame").hidden = true;
  $("preview-frame").removeAttribute("src");
  $("preview-empty").hidden = false;
}

function formInput(form, name) {
  return form.elements.namedItem(name);
}

function openCreateDialog() {
  if (!confirmDiscard()) return;
  const form = $("create-form");
  form.reset();
  $("create-error").hidden = true;
  $("create-dialog").showModal();
  formInput(form, "id").focus();
}

function createFromDialog(event) {
  event.preventDefault();
  const form = $("create-form");
  // form.id and form.name are the form's own attributes, so inputs are looked up by name.
  const id = formInput(form, "id").value.trim();
  const width = Number(formInput(form, "width").value);
  const height = Number(formInput(form, "height").value);
  const problem =
    !ID_PATTERN.test(id) ? "ID: только строчные латинские буквы, цифры и дефис, начиная с буквы или цифры, до 64 символов."
      : RESERVED_IDS.has(id) ? "Этот ID зарезервирован системой, выберите другой."
        : state.templates.some((t) => t.id === id) ? "Шаблон с таким ID уже существует."
          : !(width > 0 && height > 0) ? "Ширина и высота должны быть больше нуля." : null;
  if (problem) {
    $("create-error").textContent = problem;
    $("create-error").hidden = false;
    return;
  }
  const unitValue = formInput(form, "unit").value;
  const mm = (v) => v / MM_PER_UNIT[unitValue];
  const margin = Math.min(mm(2), width / 10);
  state.draft = {
    schema_version: 1,
    id,
    name: formInput(form, "name").value.trim() || id,
    unit: unitValue,
    size: { width, height },
    elements: [{
      type: "text", x: margin, y: margin,
      width: Number((width - 2 * margin).toFixed(4)), height: Number(Math.min(mm(8), height - 2 * margin).toFixed(4)),
      overflow: "wrap", max_lines: 2, font_size_pt: 9, min_font_size_pt: 6, bold: true,
      content: [{ field: "name" }],
    }],
  };
  state.isNew = true;
  state.savedKey = null;
  state.selected = null;
  state.errors = [];
  resetPreview();
  $("create-dialog").close();
  loadTemplateList(id).catch(() => {});
  history.replaceState(null, "", "#");
  renderAll();
  notify("Черновик создан. Добавьте элементы и нажмите «Сохранить».");
}

async function save() {
  if (!state.draft) return;
  const button = $("save-btn");
  button.disabled = true;
  $("save-status").textContent = "Сохранение…";
  const creating = state.isNew;
  try {
    const response = creating
      ? await api("POST", "/api/templates", state.draft)
      : await api("PUT", `/api/templates/${encodeURIComponent(state.draft.id)}`, state.draft);
    if (response.ok) {
      state.draft = await response.json();
      state.isNew = false;
      state.savedKey = draftKey();
      state.errors = [];
      await loadTemplateList(state.draft.id);
      history.replaceState(null, "", `#${encodeURIComponent(state.draft.id)}`);
      renderAll();
      notify(creating ? "Шаблон создан и сохранён." : "Изменения сохранены.", "success");
      return;
    }
    const detail = await readError(response);
    if (response.status === 409) {
      setErrors([{ path: "id", message: "Шаблон с таким ID уже существует. Создайте шаблон с другим ID." }]);
    } else if (response.status === 404) {
      state.isNew = true;
      setErrors([{ path: "", message: "Шаблон не найден на сервере (возможно, удалён). Нажмите «Сохранить», чтобы создать его заново." }]);
    } else if (response.status === 422) {
      setErrors(errorsFrom(detail));
    } else {
      setErrors([{ path: "", message: `Сервер ответил ошибкой ${response.status}.` }]);
    }
    notify("Не сохранено: исправьте ошибки. Черновик остаётся открытым.", "error");
  } catch (error) {
    if (!(error instanceof SignedOut)) notify("Сервер недоступен — черновик не сохранён, но остаётся открытым.", "error");
  } finally {
    button.disabled = false;
    renderStatus();
  }
}

async function preview() {
  if (!state.draft) return;
  const productId = $("product-select").value;
  if (!productId) {
    notify("Выберите товар для предпросмотра.", "error");
    return;
  }
  const button = $("preview-btn");
  button.disabled = true;
  const key = previewKeyNow();
  try {
    const response = await api("POST", "/api/preview", { template: state.draft, product_id: productId });
    if (response.ok) {
      const blob = await response.blob();
      if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
      state.previewUrl = URL.createObjectURL(blob);
      const frame = $("preview-frame");
      // The viewer's own toolbar stays visible: it can save or print the preview.
      frame.src = `${state.previewUrl}#view=Fit&navpanes=0`;
      frame.hidden = false;
      $("preview-empty").hidden = true;
      state.previewKey = key;
      setErrors([]);
      return;
    }
    setErrors(response.status === 422 ? errorsFrom(await readError(response))
      : [{ path: "", message: `Сервер ответил ошибкой ${response.status}.` }]);
    notify("Предпросмотр не построен: исправьте ошибки.", "error");
  } catch (error) {
    if (!(error instanceof SignedOut)) notify("Сервер недоступен — предпросмотр не построен.", "error");
  } finally {
    button.disabled = false;
    renderStatus();
  }
}

/** Downloads an A4 PDF of the saved template through the normal print API. */
async function downloadPdf() {
  if (!state.draft) return;
  if (state.isNew) {
    notify("Сначала сохраните шаблон: PDF печатается по сохранённой версии.", "error");
    return;
  }
  if (isDirty() && !window.confirm(
    "Есть несохранённые изменения. PDF будет по последней сохранённой версии шаблона. Продолжить?")) {
    return;
  }
  const productId = $("product-select").value;
  const copies = Math.trunc(Number($("copies-input").value));
  if (!(copies >= 1 && copies <= 5000)) {
    notify("Количество копий — от 1 до 5000.", "error");
    return;
  }
  const button = $("download-btn");
  button.disabled = true;
  try {
    const response = await fetch("/api/print", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ template_id: state.draft.id, items: [{ product_id: productId, copies }] }),
    });
    if (!response.ok) {
      setErrors(response.status === 422 ? errorsFrom(await readError(response))
        : [{ path: "", message: `Сервер ответил ошибкой ${response.status}.` }]);
      notify("PDF не создан: исправьте ошибки и сохраните шаблон.", "error");
      return;
    }
    const url = URL.createObjectURL(await response.blob());
    const link = h("a", { href: url, download: `price-tags-${state.draft.id}.pdf` });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
    notify(`PDF скачан: ${copies} шт., файл price-tags-${state.draft.id}.pdf в папке «Загрузки».`, "success");
  } catch {
    notify("Сервер недоступен — PDF не создан.", "error");
  } finally {
    button.disabled = false;
  }
}

// --- start --------------------------------------------------------------------------------

function restoreStash() {
  const raw = sessionStorage.getItem(STASH_KEY);
  if (!raw) return false;
  sessionStorage.removeItem(STASH_KEY);
  try {
    const stash = JSON.parse(raw);
    state.draft = stash.draft;
    state.isNew = stash.isNew;
    state.savedKey = stash.savedKey;
    return Boolean(state.draft);
  } catch {
    return false;
  }
}

function bindEvents() {
  $("template-select").addEventListener("change", (event) => {
    const id = event.target.value;
    if (!confirmDiscard()) {
      event.target.value = state.draft ? state.draft.id : "";
      return;
    }
    if (state.isNew) {
      state.isNew = false;
      state.draft = null;
      loadTemplateList(id).catch(() => {});
    }
    openTemplate(id).catch(() => {});
  });
  $("product-select").addEventListener("change", () => {
    renderCanvas();
    renderStatus();
  });
  $("create-btn").addEventListener("click", openCreateDialog);
  $("create-form").addEventListener("submit", createFromDialog);
  $("create-cancel").addEventListener("click", () => $("create-dialog").close());
  $("preview-btn").addEventListener("click", preview);
  $("save-btn").addEventListener("click", save);
  $("download-btn").addEventListener("click", downloadPdf);
  $("logout-btn").addEventListener("click", async () => {
    if (!confirmDiscard()) return;
    window.onbeforeunload = null;
    await fetch("/api/auth/logout", { method: "POST" });
    window.location.replace("/login");
  });
  for (const button of document.querySelectorAll("[data-add]")) {
    button.addEventListener("click", () => state.draft && addElement(button.dataset.add));
  }
  $("stage").addEventListener("pointerdown", (event) => {
    if (!event.target.closest(".el")) select(null);
  });
  document.addEventListener("keydown", (event) => {
    if (state.selected === null || !state.draft) return;
    if (event.target.closest("input, textarea, select, dialog")) return;
    const s = step() * (event.shiftKey ? 10 : 1);
    const moves = { ArrowLeft: [-s, 0], ArrowRight: [s, 0], ArrowUp: [0, -s], ArrowDown: [0, s] };
    if (moves[event.key]) {
      event.preventDefault();
      nudge(...moves[event.key]);
    } else if (event.key === "Escape") {
      select(null);
    }
  });
  window.addEventListener("beforeunload", (event) => {
    if (isDirty()) event.preventDefault();
  });
  new ResizeObserver(() => renderCanvas()).observe($("stage"));
}

async function init() {
  bindEvents();
  try {
    const me = await (await api("GET", "/api/auth/me")).json();
    $("user-name").textContent = me.username;
    const [schema, products] = await Promise.all([
      api("GET", "/api/editor/fields").then((r) => r.json()),
      api("GET", "/api/products").then((r) => r.json()),
    ]);
    state.fields = schema.fields;
    state.formatters = schema.formatters;
    state.products = products;
    $("product-select").replaceChildren(...products.map((p) => h("option", { value: p.id }, p.name || p.id)));

    if (restoreStash()) {
      await loadTemplateList(state.draft.id);
      renderAll();
      notify("Восстановлен черновик, который не успел сохраниться до окончания сеанса.");
      return;
    }
    await loadTemplateList();
    const fromHash = decodeURIComponent(location.hash.slice(1));
    const first = state.templates.find((t) => t.id === fromHash) || state.templates[0];
    if (first) await openTemplate(first.id);
    else notify("Шаблонов пока нет — нажмите «Создать».");
  } catch (error) {
    if (!(error instanceof SignedOut)) notify("Не удалось загрузить данные редактора. Обновите страницу.", "error");
  }
}

init();
