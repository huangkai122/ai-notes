const $ = (id) => document.getElementById(id);
const kinds = {
  fact: { name: "事实卡", icon: "note" },
  session: { name: "会话摘要", icon: "clock-counter-clockwise" },
  topic: { name: "主题页", icon: "bookmark-simple" },
  asset: { name: "资产卡", icon: "key" },
};
const defaultTitle = "全部笔记";
const dateFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium" });
const state = {
  type: "",
  items: [],
  offset: 0,
  current: null,
  appendTo: null,
  linkFrom: null,
  tags: [],
};
let searchTimer;
let linkTimer;
let noticeTimer;
let listRequest = 0;
let readerRequest = 0;
let suggestionsRequest = 0;

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text != null) element.textContent = text;
  return element;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "/assets/icons.svg#" + name);
  svg.append(use);
  return svg;
}

function noteURL(reference) {
  return "#" + encodeURIComponent(reference);
}

function dateLabel(value) {
  return value ? dateFormat.format(new Date(value)) : "";
}

function requestPath(path, query) {
  return path + "?" + new URLSearchParams(query);
}

async function request(path, payload) {
  let response;
  try {
    response = await fetch(path, payload === undefined ? {} : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch {
    throw new Error("无法连接 AiNotes。请检查本地服务是否仍在运行。");
  }
  const result = await response.json();
  if (!response.ok) throw new Error(result.error ?? "请求失败，请重试。");
  return result;
}

function announce(text, danger = false) {
  const notice = $("notice");
  clearTimeout(noticeTimer);
  notice.textContent = text;
  notice.classList.toggle("is-error", danger);
  notice.hidden = false;
  noticeTimer = setTimeout(() => { notice.hidden = true; }, danger ? 8500 : 4200);
}

function announceSave(result, fallback) {
  const warnings = result.warnings ?? [];
  announce(warnings.join(" ") || fallback, warnings.length > 0);
}

function message(element, text, danger = false) {
  element.textContent = text;
  element.hidden = !text;
  element.classList.toggle("is-error", danger);
}

function kindBadge(type) {
  const kind = kinds[type];
  const label = node("span", "kind");
  label.append(icon(kind.icon), kind.name);
  return label;
}

function setOptions(select, values) {
  const selected = select.value;
  const defaultOption = select.options[0];
  select.replaceChildren(defaultOption, ...values.map((value) => new Option(value, value)));
  select.value = values.includes(selected) ? selected : "";
}

function refreshQuickTags() {
  const tagList = $("quick-tags");
  const selected = $("tag-filter").value;
  const buttons = state.tags.slice(0, 7).map(([tag]) => {
    const button = node("button", "quick-tag");
    button.type = "button";
    button.dataset.tag = tag;
    button.setAttribute("aria-pressed", String(tag === selected));
    button.append(icon("tag"), node("span", null, tag));
    button.addEventListener("click", () => {
      $("tag-filter").value = selected === tag ? "" : tag;
      updateLibrary();
    });
    return button;
  });
  tagList.replaceChildren(...buttons);
  $("sidebar-tags").hidden = !buttons.length;
}

async function refreshInfo() {
  const info = await request("/api/info");
  $("vault-name").textContent = info.name;
  $("vault-name").title = info.path;
  if (info.index_error) return;
  const projects = info.projects ?? [];
  state.tags = Object.entries(info.by_tag).sort((a, b) =>
    b[1] - a[1] || a[0].localeCompare(b[0], "zh-CN")
  );
  setOptions($("project-filter"), projects);
  setOptions($("tag-filter"), state.tags.map(([tag]) => tag));
  $("project-options").replaceChildren(...projects.map((project) => new Option(project)));
  refreshQuickTags();
}

function excerpt(note) {
  let text = note.snippet.replace(/^#\s+/, "");
  if (text === note.title || text.startsWith(note.title + " ")) {
    text = text.slice(note.title.length).trim();
  }
  return text.replace(/[\u0060*]/g, "").replace(/(^|\s)#{1,6}\s+/g, "$1") || "暂无正文";
}

function card(note) {
  const link = node("a", "note-card");
  link.href = noteURL(note.id);
  link.append(kindBadge(note.type), node("h2", null, note.title), node("p", null, excerpt(note)));
  const footer = node("div", "card-footer");
  const project = node("span", "card-project", note.project || "");
  const time = node("time", "card-date", dateLabel(note.modified));
  time.dateTime = note.modified;
  footer.append(project, time);
  link.append(footer);
  return link;
}

function filterParameters() {
  const params = {
    q: $("search").value.trim(),
    type: state.type,
    status: $("status-filter").value,
  };
  if ($("project-filter").value) params.project = $("project-filter").value;
  if ($("tag-filter").value) params.tag = $("tag-filter").value;
  return params;
}

async function loadCards(append = false) {
  const seq = ++listRequest;
  const params = filterParameters();
  const more = $("more");
  more.disabled = true;
  if (!append) {
    message($("library-state"), "");
    $("cards").setAttribute("aria-busy", "true");
    $("library-title").textContent = params.q ? "搜索结果" : kinds[state.type]?.name ?? defaultTitle;
    $("list-summary").textContent = "正在读取笔记";
    state.offset = 0;
  }
  try {
    const page = await request(requestPath("/api/notes", { ...params, offset: state.offset }));
    if (seq !== listRequest) return;
    state.items = append ? [...state.items, ...page.notes] : page.notes;
    state.offset += page.notes.length;
    const unique = [...new Map(state.items.map((item) => [item.id, item])).values()];
    $("cards").replaceChildren(...unique.map(card));
    const count = unique.length;
    const sort = params.q ? "按相关度排序" : "按最近修改排序";
    $("list-summary").textContent = (page.has_more ? "已显示 " : "") + count + " 篇笔记 · " + sort;
    const filtered = params.q || params.type || params.project || params.tag;
    const empty = params.status === "archived" ? "没有符合条件的归档笔记。" :
      filtered ? "没有符合条件的笔记。试试其他关键词或筛选条件。" :
      "笔记库还是空的。用「新建笔记」记录第一篇。";
    message($("library-state"), count ? "" : empty);
    more.hidden = !page.has_more;
  } catch (error) {
    if (seq !== listRequest) return;
    if (!append) {
      $("cards").replaceChildren();
      $("list-summary").textContent = "读取失败";
      more.hidden = true;
      message($("library-state"), error.message, true);
    } else {
      announce(error.message, true);
    }
  } finally {
    if (seq === listRequest) {
      more.disabled = false;
      $("cards").removeAttribute("aria-busy");
    }
  }
}

function updateLibrary() {
  clearTimeout(searchTimer);
  document.querySelectorAll(".nav-item").forEach((item) => {
    item.setAttribute("aria-pressed", String(item.dataset.type === state.type));
  });
  refreshQuickTags();
  if (location.hash) location.hash = "";
  else showRoute();
}

function goToNote(reference) {
  const url = noteURL(reference);
  if (location.hash !== url) location.hash = url;
  else showRoute();
}

function replaceWikiLinks(markdown) {
  const walker = document.createTreeWalker(markdown, NodeFilter.SHOW_TEXT);
  const targets = [];
  while (walker.nextNode()) {
    const text = walker.currentNode;
    if (text.data.includes("[[") && !text.parentElement.closest("a, code, pre")) targets.push(text);
  }
  for (const text of targets) {
    const fragment = document.createDocumentFragment();
    let previous = 0;
    for (const match of text.data.matchAll(/\[\[([^\[\]\r\n]+)\]\]/g)) {
      const [value, alias] = match[1].split("|", 2);
      const reference = value.split("#", 1)[0].trim();
      if (!reference) continue;
      fragment.append(text.data.slice(previous, match.index));
      const link = node("a", "wikilink", alias || reference);
      link.href = noteURL(reference);
      fragment.append(link);
      previous = match.index + match[0].length;
    }
    fragment.append(text.data.slice(previous));
    text.replaceWith(fragment);
  }
}

function connections(entries) {
  return entries.map((note) => {
    const listItem = node("li");
    const link = node("a");
    link.href = noteURL(note.id);
    link.append(icon("link-simple"), note.title);
    listItem.append(link);
    return listItem;
  });
}

function showDocument(note) {
  const meta = note.frontmatter;
  $("note-meta").replaceChildren(kindBadge(meta.type));
  if (meta.project) $("note-meta").append(node("span", null, meta.project));
  if (meta.status === "archived") $("note-meta").append(node("span", null, "已归档"));
  $("note-title").textContent = meta.title;
  $("note-byline").replaceChildren();
  const modified = node("time", null, "更新于 " + dateLabel(meta.modified));
  modified.dateTime = meta.modified;
  $("note-byline").append(modified);
  if (meta.source) $("note-byline").append(node("span", null, meta.source));
  $("note-tags").replaceChildren(...meta.tags.map((tag) => {
    const item = node("button", "tag-chip", tag);
    item.addEventListener("click", () => {
      state.type = "";
      $("search").value = "";
      $("project-filter").value = "";
      $("tag-filter").value = tag;
      updateLibrary();
    });
    return item;
  }));
  const asset = $("asset-meta");
  asset.replaceChildren();
  if (meta.secret_ref) asset.append(node("dt", null, "凭证引用"), node("dd", null, meta.secret_ref));
  if (meta.fingerprint) asset.append(node("dt", null, "遮盖指纹"), node("dd", null, meta.fingerprint));
  asset.hidden = !asset.children.length;
  const markdown = $("markdown");
  // The server renders CommonMark with raw HTML and image fetches disabled.
  markdown.innerHTML = note.html;
  if (!note.html.trim()) markdown.replaceChildren(node("p", "muted", "暂无正文"));
  replaceWikiLinks(markdown);
  $("outgoing").replaceChildren(...connections(note.outgoing));
  $("outgoing-section").hidden = !note.outgoing.length;
  $("backlinks").replaceChildren(...connections(note.backlinks));
  $("no-backlinks").hidden = Boolean(note.backlinks.length);
  $("archive-note").querySelector("span").textContent = meta.status === "archived" ? "恢复" : "归档";
  message($("reader-state"), "");
  $("document").hidden = false;
  $("reader-actions").hidden = false;
}

async function showRoute() {
  clearTimeout(searchTimer);
  const seq = ++readerRequest;
  const fragment = location.hash.slice(1);
  $("main").scrollTop = 0;
  $("library").hidden = Boolean(fragment);
  $("reader").hidden = !fragment;
  if (!fragment) {
    state.current = null;
    document.title = "AiNotes 笔记库";
    await loadCards();
    return;
  }
  state.current = null;
  $("reader-actions").hidden = true;
  $("document").hidden = true;
  message($("reader-state"), "正在读取笔记");
  try {
    const ref = decodeURIComponent(fragment);
    const note = await request(requestPath("/api/note", { ref }));
    if (seq !== readerRequest) return;
    state.current = note;
    showDocument(note);
    document.title = note.frontmatter.title + " · AiNotes";
    if (!document.activeElement.closest("input, textarea, select, dialog")) {
      $("note-title").focus({ preventScroll: true });
    }
  } catch (error) {
    if (seq === readerRequest) message($("reader-state"), error.message, true);
  }
}

function formField(form, name) {
  return form.elements.namedItem(name);
}

function openEditor(note = null) {
  const dialog = $("editor");
  const form = $("editor-form");
  form.reset();
  state.appendTo = note?.frontmatter ?? null;
  const meta = state.appendTo;
  $("editor-heading").textContent = meta ? "追加内容" : "新建笔记";
  $("editor-details").hidden = Boolean(meta);
  formField(form, "type").value = meta?.type || state.type || "fact";
  formField(form, "project").value = $("project-filter").value;
  formField(form, "tags").value = $("tag-filter").value;
  formField(form, "title").readOnly = Boolean(meta);
  formField(form, "title").value = meta?.title ?? "";
  formField(form, "body").required = Boolean(meta);
  $("asset-fields").hidden = formField(form, "type").value !== "asset";
  message(form.querySelector(".form-error"), "");
  dialog.showModal();
  formField(form, meta ? "body" : "title").focus();
}

async function inForm(form, operation) {
  const button = form.querySelector("button[type='submit']");
  if (button.disabled) return;
  const errorMessage = form.querySelector(".form-error");
  message(errorMessage, "");
  button.disabled = true;
  try {
    await operation();
  } catch (error) {
    message(errorMessage, error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function suggestLinks(query) {
  const seq = ++suggestionsRequest;
  try {
    const { notes } = await request(requestPath("/api/notes", { q: query }));
    if (seq !== suggestionsRequest) return;
    $("link-options").replaceChildren(...notes.filter((note) => note.id !== state.linkFrom).map((note) => {
      const option = new Option(note.title, note.id);
      option.label = note.title;
      return option;
    }));
  } catch {
    // Manual IDs and note titles still work if suggestions are unavailable.
  }
}

$("search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  if (location.hash) {
    location.hash = "";
    return;
  }
  searchTimer = setTimeout(() => {
    if (!location.hash) loadCards();
  }, 170);
});
for (const name of ["project-filter", "tag-filter", "status-filter"]) {
  $(name).addEventListener("change", updateLibrary);
}
document.querySelectorAll(".nav-item").forEach((item) => {
  item.addEventListener("click", () => {
    state.type = item.dataset.type;
    updateLibrary();
  });
});
document.querySelectorAll(".brand").forEach((brand) => {
  brand.addEventListener("click", (event) => {
    event.preventDefault();
    state.type = "";
    $("search").value = "";
    $("project-filter").value = "";
    $("tag-filter").value = "";
    $("status-filter").value = "active";
    updateLibrary();
  });
});
$("more").addEventListener("click", () => loadCards(true));
window.addEventListener("hashchange", showRoute);
document.addEventListener("keydown", (event) => {
  if (event.key !== "/" || event.ctrlKey || event.altKey || event.metaKey ||
      document.querySelector("dialog[open]") || event.target.closest("input, textarea, select")) return;
  event.preventDefault();
  $("search").focus();
});

$("new-note").addEventListener("click", () => openEditor());
$("append-note").addEventListener("click", () => {
  if (state.current) openEditor(state.current);
});
document.querySelectorAll(".close-dialog").forEach((button) => {
  button.addEventListener("click", () => button.closest("dialog").close());
});
$("editor-form").addEventListener("change", () => {
  $("asset-fields").hidden = formField($("editor-form"), "type").value !== "asset";
});
$("editor-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  inForm(form, async () => {
    const inputs = new FormData(form);
    const meta = state.appendTo;
    const title = String(inputs.get("title")).trim();
    const body = String(inputs.get("body"));
    if (meta && !body.trim()) throw new Error("请填写要追加的正文。");
    const payload = { title, body, type: meta?.type ?? inputs.get("type") };
    if (meta) {
      payload.id = meta.id;
      payload.title = meta.title;
    } else {
      payload.project = String(inputs.get("project")).trim();
      payload.tags = String(inputs.get("tags")).split(/[,，]/).map((tag) => tag.trim()).filter(Boolean);
      if (payload.type === "asset") {
        payload.secret_ref = String(inputs.get("secret_ref")).trim();
        payload.fingerprint = String(inputs.get("fingerprint")).trim();
      }
    }
    const result = await request("/api/notes", payload);
    $("editor").close();
    announceSave(result, result.action === "created" ? "笔记已创建" : "内容已保存到现有笔记");
    refreshInfo().catch((error) => announce(error.message, true));
    goToNote(result.id);
  });
});

$("link-note").addEventListener("click", () => {
  if (!state.current) return;
  const form = $("link-form");
  form.reset();
  message(form.querySelector(".form-error"), "");
  state.linkFrom = state.current.frontmatter.id;
  $("link-dialog").showModal();
  $("link-target").focus();
  suggestLinks("");
});
$("link-target").addEventListener("input", () => {
  clearTimeout(linkTimer);
  linkTimer = setTimeout(() => suggestLinks($("link-target").value.trim()), 160);
});
$("link-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  inForm(form, async () => {
    const source = state.linkFrom;
    const target = $("link-target").value.trim();
    if (!target) throw new Error("请输入目标笔记。");
    const result = await request("/api/link", { from_id: source, to_id: target });
    $("link-dialog").close();
    announceSave(result, "已添加关联");
    goToNote(source);
  });
});
$("archive-note").addEventListener("click", async (event) => {
  if (!state.current) return;
  const button = event.currentTarget;
  const meta = state.current.frontmatter;
  const status = meta.status === "archived" ? "active" : "archived";
  button.disabled = true;
  try {
    const result = await request("/api/notes", { id: meta.id, title: meta.title, type: meta.type, status });
    announceSave(result, status === "archived" ? "笔记已归档" : "笔记已恢复");
    goToNote(meta.id);
  } catch (error) {
    announce(error.message, true);
  } finally {
    button.disabled = false;
  }
});
$("reindex").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const { indexed } = await request("/api/reindex", {});
    announce("索引已重建，共 " + indexed + " 篇笔记");
    await refreshInfo();
    await showRoute();
  } catch (error) {
    announce(error.message, true);
  } finally {
    button.disabled = false;
  }
});

refreshInfo().catch((error) => announce(error.message, true));
showRoute();
