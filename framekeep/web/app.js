const $ = id => document.getElementById(id);
const STATUS = {all: "全部照片", unpicked: "未选", keep: "留用", maybe: "待定", reject: "淘汰"};
const PHOTO_BATCH = 60;
const GRID_GAP = 13;
const OVERSCAN_ROWS = 3;
const MAX_CACHED_BATCHES = 8;
const FLIP_INTERVAL = 150;
const ICONS = {
  focus: 'M9 4H4v5m11-5h5v5M4 15v5h5m11-5v5h-5M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z',
  layers: 'm12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5m-18 4 9 5 9-5',
  grid: 'M4 4h6v6H4zm10 0h6v6h-6zM4 14h6v6H4zm10 0h6v6h-6z',
  folder: 'M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z',
  folderplus: 'M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zm9 3v6m-3-3h6',
  export: 'M12 16V3m-5 5 5-5 5 5M4 14v5a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-5',
  undo: 'm9 6-5 5 5 5m-5-5h10a5 5 0 0 1 5 5v2',
  keyboard: 'M3 6h18v12H3zm4 4h1m3 0h1m3 0h2m-9 4h8',
  settings: 'M4 7h16M4 17h16M8 4v6m8 4v6',
  image: 'M4 4h16v16H4zm0 12 5-5 4 4 2-2 5 5m-4-9h.01',
  check: 'm5 12 4 4L19 6', dot: 'M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10Z',
  clock: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 4v5l3 2',
  close: 'm6 6 12 12M18 6 6 18',
  left: 'm15 6-6 6 6 6', up: 'M12 19V5m-6 6 6-6 6 6', right: 'm9 6 6 6-6 6',
  tag: 'M3 4h8l9 9-7 7-10-10V4zm4 4h.01',
  shield: 'm12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6zm-3 9 2 2 4-4',
};
const statusIcon = {all: "grid", unpicked: "dot", keep: "check", maybe: "clock", reject: "close"};

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.75");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

document.querySelectorAll("[data-icon]").forEach(item => item.append(icon(item.dataset.icon)));

function element(tag, cls, value) {
  const item = document.createElement(tag);
  if (cls) item.className = cls;
  if (value != null) item.textContent = value;
  return item;
}

function button(label, handler, cls, symbol) {
  const item = element("button", cls, label);
  item.type = "button";
  if (symbol) item.prepend(icon(symbol));
  item.addEventListener("click", handler);
  return item;
}

function options(select, first, rows, current) {
  select.replaceChildren(new Option(first, ""), ...rows.map(([id, name]) => new Option(name, id)));
  select.value = current ?? "";
}

let currentProject = null;
const PROJECT_KEY = "framekeep.project";
const QUICK_START_KEY = "framekeep.quickStartSeen";

async function api(path, method = "GET", data) {
  const headers = {};
  if (currentProject) headers["X-Framekeep-Project"] = currentProject.id;
  if (data) headers["Content-Type"] = "application/json";
  const result = await fetch("/api/" + path, {
    method, headers,
    ...(data ? {body: JSON.stringify(data)} : {}),
  });
  if (!result.ok) {
    const problem = await result.json();
    throw new Error(typeof problem.detail === "string" ? problem.detail : "请检查输入格式");
  }
  return result.json();
}

const panel = $("panel");
const viewer = $("viewer");
let library = {sources: [], counts: {}, event_counts: {}, photographers: [], events: [], tags: [], files: 0, extensions: []};
let filters = {};
let selected = new Set();
let active = null;
let anchor = null;
let activeIndex = null;
let selectionRequest = 0;
let selectingAll = false;
let heldArrow = null;
let flipTimer;
let total = 0;
let currentIndex = 0;
let viewerPhoto = null;
let largePreviewRequest = 0;
let largePreviewPending = false;
let changing = false;
let photoGeneration = 0;
let refreshingPhotos = false;
let frame = 0;
let loadTimer;
let blocksInView = [];
const photoBatches = new Map();
const pendingBatches = new Map();
const mountedCards = new Map();
const gallery = $("grid");
const galleryWindow = $("gridWindow");
let layout = {columns: 1, rowHeight: 180, stride: 193};
let toastTimer;
let exportTimer;
let scanTimer;
let previewJobTimer;
let previewJobState = "idle";
let previewJobStarting = false;
let menuAnchor = null;
let exportVersion = 0;

function notify(message) {
  const container = panel.open ? panel : viewer.open ? viewer : document.body;
  const toast = $("toast");
  if (toast.parentElement !== container) container.append(toast);
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 3500);
}

function safe(action) {
  return (...args) => Promise.resolve().then(() => action(...args)).catch(error => notify(error.message));
}

function photoQuery(start, limit) {
  return "photos?" + new URLSearchParams({...filters, offset: start, limit});
}

async function refreshLibrary() {
  library = await api("library");
  renderSidebar();
  clearTimeout(scanTimer);
  if (library.sources.some(source => source.scan_state === "scanning")) {
    scanTimer = setTimeout(safe(pollScan), 550);
  }
}

async function pollScan() {
  if (changing) {
    scanTimer = setTimeout(safe(pollScan), 550);
    return;
  }
  await refreshLibrary();
  await refreshPhotos();
}

function renderSidebar() {
  const sum = Object.values(library.counts).reduce((a, b) => a + b, 0);
  const status = filters.status || "all";
  $("statuses").replaceChildren(...Object.entries(STATUS).map(([key, label]) => {
    const item = button("", safe(() => changeFilter("status", key === "all" ? "" : key)), "nav-button", statusIcon[key]);
    item.append(element("span", "", label), element("small", "", key === "all" ? sum : library.counts[key] || 0));
    item.setAttribute("aria-current", key === status);
    return item;
  }));
  const eventStates = [["tagged", "已标记事件", "check"], ["untagged", "未标记事件", "dot"]];
  $("eventStatuses").replaceChildren(...eventStates.map(([key, label, symbol]) => {
    const chosen = filters.event_presence === key;
    const item = button("", safe(() => changeFilter("event_presence", chosen ? "" : key)), "nav-button", symbol);
    item.append(element("span", "", label), element("small", "", library.event_counts?.[key] ?? 0));
    item.setAttribute("aria-pressed", chosen);
    item.disabled = !currentProject;
    return item;
  }));
  const sourceList = [];
  if (library.sources.length > 1) {
    const all = button("", safe(() => changeFilter("source", "")), "nav-button", "layers");
    all.append(element("span", "", "所有来源"));
    all.setAttribute("aria-current", !filters.source);
    sourceList.push(all);
  }
  for (const source of library.sources) {
    const item = button("", safe(() => changeFilter("source", filters.source === source.id ? "" : source.id)), "nav-button", "folder");
    item.append(element("span", "", source.photographer), element("small", "", source.scan_state === "offline" ? "离线" : source.groups_found));
    item.title = source.path;
    item.setAttribute("aria-current", filters.source === source.id);
    sourceList.push(item);
  }
  if (!sourceList.length) sourceList.push(element("p", "source-note", "尚未添加来源"));
  $("sources").replaceChildren(...sourceList);
  options($("photographer"), "全部摄影师", library.photographers.map(name => [name, name]), filters.photographer);
  options($("eventFilter"), "全部事件", library.events.map(event => [event.id, event.name]), filters.event);
  options($("tagFilter"), "全部标签", library.tags.map(tag => [tag.id, tag.name]), filters.tag);
  $("clearFilters").hidden = !Object.keys(filters).length;
  const scans = library.sources.filter(source => source.scan_state === "scanning");
  $("scanbar").hidden = !scans.length;
  $("scanbar").textContent = scans.map(s => `正在扫描 ${s.photographer} · 已找到 ${s.groups_found} 组 / ${s.files_found} 个文件`).join("　");
  const eventState = eventStates.find(([key]) => key === filters.event_presence);
  $("heading").textContent = eventState
    ? (status === "all" ? eventState[1] : `${STATUS[status]} · ${eventState[1]}`) : STATUS[status];
}

async function changeFilter(key, value) {
  if (!currentProject || changing) return;
  if (key && value !== "") filters[key] = value;
  else if (key) delete filters[key];
  else filters = {};
  selectionRequest++;
  selected.clear();
  active = activeIndex = anchor = null;
  renderSidebar();
  await refreshPhotos(true);
}

function batchStart(index) {
  return Math.floor(Math.max(0, index) / PHOTO_BATCH) * PHOTO_BATCH;
}

function cachedPhoto(index) {
  const start = batchStart(index);
  return photoBatches.get(start)?.[index - start] ?? null;
}

function cachePhotos(start, items) {
  photoBatches.delete(start);
  photoBatches.set(start, items);
  while (photoBatches.size > MAX_CACHED_BATCHES) {
    photoBatches.delete(photoBatches.keys().next().value);
  }
}

function scrollIndex() {
  const {columns, stride} = layout;
  const top = Math.max(0, -gallery.getBoundingClientRect().top);
  return Math.floor(top / stride) * columns;
}

async function refreshPhotos(reset = false) {
  const generation = ++photoGeneration;
  clearTimeout(loadTimer);
  loadTimer = undefined;
  refreshingPhotos = true;
  if (reset) {
    window.scrollTo({top: 0, behavior: "instant"});
    photoBatches.clear();
    renderWindow();
  }
  const start = reset ? 0 : batchStart(Math.min(scrollIndex(), Math.max(0, total - 1)));
  try {
    const result = await api(photoQuery(start, PHOTO_BATCH));
    if (generation !== photoGeneration) return;
    total = result.total;
    photoBatches.clear();
    cachePhotos(start, result.items);
  } finally {
    if (generation === photoGeneration) {
      refreshingPhotos = false;
      updateGallerySummary();
      renderWindow();
    }
  }
}

async function loadPhotoBatch(start) {
  if (photoBatches.has(start)) return photoBatches.get(start);
  const generation = photoGeneration;
  const pending = pendingBatches.get(start);
  if (pending?.generation === generation) return pending.promise;
  const promise = api(photoQuery(start, PHOTO_BATCH)).then(result => {
    if (generation !== photoGeneration || refreshingPhotos) return [];
    cachePhotos(start, result.items);
    scheduleWindow();
    return result.items;
  }).finally(() => {
    if (pendingBatches.get(start)?.generation === generation) pendingBatches.delete(start);
  });
  pendingBatches.set(start, {generation, promise});
  return promise;
}

function scheduleWindow() {
  if (!frame) frame = requestAnimationFrame(() => {
    frame = 0;
    renderWindow();
  });
}

function renderWindow() {
  const width = gallery.clientWidth;
  if (!width) return;
  const columns = window.innerWidth <= 460 ? 2 : Math.max(1, Math.floor((width + GRID_GAP) / (160 + GRID_GAP)));
  const cardWidth = (width - (columns - 1) * GRID_GAP) / columns;
  const rowHeight = Math.ceil((cardWidth - 2) * 0.75) + 58;
  const stride = rowHeight + GRID_GAP;
  const rows = Math.ceil(total / columns);
  const oldTop = gallery.getBoundingClientRect().top;
  const oldIndex = scrollIndex();
  const columnsChanged = layout.columns !== columns || layout.stride !== stride;
  const previousHeight = gallery.offsetHeight;
  layout = {columns, rowHeight, stride};
  // The gallery keeps the full scroll height while the inner grid renders nearby rows.
  galleryWindow.style.setProperty("--columns", columns);
  galleryWindow.style.setProperty("--card-height", `${rowHeight}px`);
  gallery.style.height = rows ? `${rows * stride - GRID_GAP}px` : "0px";
  if (columnsChanged && oldTop < 0 && -oldTop < previousHeight && oldIndex < total) {
    const top = window.scrollY + oldTop + Math.floor(oldIndex / columns) * stride;
    window.scrollTo({top, behavior: "instant"});
  }
  const top = gallery.getBoundingClientRect().top;
  const firstVisible = Math.min(rows, Math.max(0, Math.floor(-top / stride)));
  const lastVisible = Math.min(rows, Math.max(0, Math.ceil((window.innerHeight - top) / stride)));
  const firstRow = Math.max(0, firstVisible - OVERSCAN_ROWS);
  const lastRow = Math.min(rows, lastVisible + OVERSCAN_ROWS);
  const start = firstRow * columns;
  const end = Math.min(total, lastRow * columns);
  galleryWindow.style.top = `${firstRow * stride}px`;

  const focused = document.activeElement?.dataset.photo;
  for (const [index, entry] of mountedCards) {
    if (index >= start && index < end && entry.photo === cachedPhoto(index)) continue;
    entry.node.remove();
    mountedCards.delete(index);
  }
  let cursor = galleryWindow.firstChild;
  for (let index = start; index < end; index++) {
    const photo = cachedPhoto(index);
    let entry = mountedCards.get(index);
    if (!entry) {
      const node = photo ? createPhotoCard(photo, index) : element("div", "card-placeholder");
      if (!photo) node.setAttribute("aria-hidden", "true");
      entry = {node, photo};
      mountedCards.set(index, entry);
    }
    if (entry.node !== cursor) galleryWindow.insertBefore(entry.node, cursor);
    cursor = entry.node.nextSibling;
  }
  if (focused && document.activeElement === document.body) {
    galleryWindow.querySelector(`[data-photo="${focused}"]`)?.focus({preventScroll: true});
  }

  blocksInView = [];
  if (refreshingPhotos || end <= start) return;
  for (let batch = batchStart(start); batch < end; batch += PHOTO_BATCH) {
    if (!photoBatches.has(batch)) blocksInView.push(batch);
  }
  if (blocksInView.length && !loadTimer) {
    loadTimer = setTimeout(safe(() => {
      loadTimer = undefined;
      return Promise.all(blocksInView.map(loadPhotoBatch));
    }), 75);
  }
}

new ResizeObserver(scheduleWindow).observe(gallery);
window.addEventListener("scroll", scheduleWindow, {passive: true});
window.addEventListener("resize", scheduleWindow);

const previewJobTitle = {
  running: "正在生成选片预览",
  done: "选片预览已就绪",
  partial: "部分选片预览未生成",
  interrupted: "选片预览生成已中断，可以继续",
};

function updatePreviewJobButton() {
  const button = $("generatePreviews");
  button.disabled = previewJobState === "running" || previewJobStarting
    || !Object.values(library.counts).some(Boolean);
  const label = previewJobTitle[previewJobState];
  button.title = label || "为项目中的照片预先生成网格缩略图和大图预览";
}

function showPreviewJob(job) {
  clearTimeout(previewJobTimer);
  const completed = previewJobState === "running" && job.state !== "running";
  previewJobState = job.state;
  updatePreviewJobButton();
  $("previewJob").hidden = job.state === "idle";
  if (job.state === "idle") return;
  const worked = job.generated + job.reused + job.failed;
  $("previewJobTitle").textContent = previewJobTitle[job.state];
  const counts = `${worked.toLocaleString()} / ${job.total.toLocaleString()} 组 · 新生成 ${job.generated} · 已缓存 ${job.reused} · 失败 ${job.failed}`;
  if ($("previewJobCounts").textContent !== counts) $("previewJobCounts").textContent = counts;
  const progress = $("previewJobProgress");
  progress.max = Math.max(1, job.total);
  progress.value = worked;
  $("previewJobDetails").hidden = !job.errors.length;
  $("previewJobErrors").replaceChildren(...job.errors.map(error =>
    element("li", "", `${error.photo} · ${error.reason}`)));
  if (job.state === "running") {
    previewJobTimer = setTimeout(safe(pollPreviewJob), 900);
  } else if (completed) {
    for (const {node, photo} of mountedCards.values()) {
      node.querySelector(".photo-fallback")?.replaceWith(thumbnail(photo));
    }
    if (viewer.open && viewerPhoto && !largePreviewPending && $("largeImage").querySelector(".photo-fallback")) {
      displayLargePreview(viewerPhoto);
    }
  }
}

async function pollPreviewJob() {
  try {
    showPreviewJob(await api("preview-job"));
  } catch (error) {
    if (previewJobState === "running") previewJobTimer = setTimeout(safe(pollPreviewJob), 2500);
    throw error;
  }
}

async function startPreviewJob() {
  if (previewJobStarting || previewJobState === "running") return;
  previewJobStarting = true;
  updatePreviewJobButton();
  try {
    showPreviewJob(await api("preview-job", "POST"));
  } finally {
    previewJobStarting = false;
    updatePreviewJobButton();
  }
}

function previewURL(photo, size) {
  const version = [library.preview_revision, photo.path, ...photo.files.flatMap(file => [file.relative, file.mtime, file.bytes, file.present])];
  return `/api/photos/${photo.id}/preview?` + new URLSearchParams({size, version: JSON.stringify(version), project: currentProject.id});
}

function fallback(photo, message) {
  const item = element("span", "photo-fallback");
  item.append(icon("image"), element("strong", "", photo.files[0]?.relative.split("/").at(-1) || photo.stem),
    element("span", "", message));
  return item;
}

async function previewError(photo, url) {
  let reason = "预览不可用";
  try {
    const failed = await fetch(url);
    if (!failed.ok) reason = (await failed.json()).detail;
  } catch { /* The local service may have restarted. */ }
  const placeholder = fallback(photo, reason);
  placeholder.title = reason;
  return placeholder;
}

function thumbnail(photo) {
  const image = document.createElement("img");
  image.loading = "lazy";
  image.decoding = "async";
  image.alt = photo.stem;
  const url = previewURL(photo, "thumb");
  image.addEventListener("error", async () => {
    image.replaceWith(await previewError(photo, url));
  }, {once: true});
  image.src = url;
  return image;
}

function setLargePreviewPending(pending, photo) {
  largePreviewPending = pending;
  $("largeImage").setAttribute("aria-busy", String(pending));
  $("viewerLoading").textContent = pending ? `正在加载 ${photo.stem}` : "";
  for (const button of viewer.querySelectorAll(".viewer-actions button")) button.disabled = pending;
}

async function displayLargePreview(photo) {
  const request = ++largePreviewRequest;
  const canvas = $("largeImage");
  const url = previewURL(photo, "large");
  if (canvas.firstElementChild?.dataset.previewUrl === url) {
    setLargePreviewPending(false);
    return;
  }

  setLargePreviewPending(true, photo);
  const image = new Image();
  image.alt = photo.stem;
  image.dataset.previewUrl = url;
  image.src = url;
  let next = image;
  try {
    await image.decode();
  } catch {
    if (request !== largePreviewRequest) return;
    next = await previewError(photo, url);
  }
  if (request !== largePreviewRequest) return;
  canvas.replaceChildren(next);
  setLargePreviewPending(false);
}

function updateGallerySummary() {
  $("stats").textContent = `${total.toLocaleString()} 组匹配 · 项目共 ${library.files.toLocaleString()} 个文件`;
  $("empty").hidden = total !== 0;
  $("emptyTitle").textContent = !currentProject ? "创建一个项目"
    : library.sources.length ? "当前没有匹配照片" : "导入第一批照片";
  $("emptyHelp").textContent = !currentProject ? "为一次活动创建独立的照片库。"
    : library.sources.length ? "调整筛选条件，或扫描新的来源目录。" : "添加摄影师的照片目录，开始选片。";
  $("emptyAction").hidden = library.sources.length > 0;
  $("largeView").disabled = !total;
  updatePreviewJobButton();
  renderSelection();
}

function createPhotoCard(photo, index) {
  const item = element("button", "card");
  item.type = "button";
  item.dataset.photo = photo.id;
  item.setAttribute("aria-pressed", selected.has(photo.id));
  item.title = photo.files.map(file => file.relative + (file.present ? "" : "（缺失）")).join("\n");
  const media = element("span", "card-media");
  media.append(thumbnail(photo), element("span", "badge", photo.badge));
  if (photo.status !== "unpicked") media.append(element("span", `card-state status-${photo.status}`, STATUS[photo.status]));
  const details = [photo.photographer, photo.ambiguous ? "配对歧义" : "",
    {offline: "来源离线", missing: "文件缺失"}[photo.availability],
    ...photo.events.map(event => event.name),
    ...photo.tags.map(tag => "#" + tag.name)].filter(Boolean).join(" · ");
  const info = element("span", "card-info");
  info.append(element("strong", "", photo.stem), element("small", "", details || "未加标签"));
  item.append(media, info);
  item.addEventListener("click", safe(event => {
    if (event.detail === 0) return openViewer(index);
    return selectPhoto(event, photo, index);
  }));
  item.addEventListener("contextmenu", event => {
    event.preventDefault();
    if (event.ctrlKey && /Mac/.test(navigator.platform)) {
      safe(() => selectPhoto(event, photo, index))();
      return;
    }
    const bounds = item.getBoundingClientRect();
    openPhotoMenu(photo, index, item,
      event.clientX || bounds.left, event.clientY || bounds.bottom);
  });
  item.addEventListener("keydown", event => {
    if (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) {
      event.preventDefault();
      const bounds = item.getBoundingClientRect();
      openPhotoMenu(photo, index, item, bounds.left, bounds.bottom);
      return;
    }
    const movement = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -layout.columns, ArrowDown: layout.columns};
    const delta = movement[event.key];
    if (!delta || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    activeIndex = Math.max(0, Math.min(total - 1, index + delta));
    safe(focusGrid)();
  });
  item.addEventListener("dblclick", safe(event => {
    if (!event.shiftKey && !event.metaKey && !event.ctrlKey) return openViewer(index);
  }));
  return item;
}

function renderSelection() {
  $("selectAll").disabled = !total || selectingAll || refreshingPhotos;
  $("batchbar").hidden = !selected.size;
  $("selectedCount").textContent = `已选 ${selected.size} 组`;
  for (const {node, photo} of mountedCards.values()) {
    if (photo) node.setAttribute("aria-pressed", selected.has(photo.id));
  }
}

async function selectAllPhotos() {
  if (!total || changing || refreshingPhotos || selectingAll) return;
  const request = ++selectionRequest;
  selectingAll = true;
  renderSelection();
  try {
    const {ids} = await api("photos/range?" + new URLSearchParams(filters));
    if (request !== selectionRequest) return;
    selected = new Set(ids);
    anchor = null;
  } finally {
    selectingAll = false;
    renderSelection();
  }
}

async function selectPhoto(event, photo, index) {
  const request = ++selectionRequest;
  const generation = photoGeneration;
  active = photo.id;
  activeIndex = index;
  if (event.shiftKey && anchor !== null) {
    const first = Math.min(anchor, index);
    const last = Math.max(anchor, index);
    const ids = [];
    for (let i = first; i <= last; i++) {
      const row = cachedPhoto(i);
      if (!row) break;
      ids.push(row.id);
    }
    const range = ids.length === last - first + 1 ? ids : (await api("photos/range?" +
      new URLSearchParams({...filters, offset: first, limit: last - first + 1}))).ids;
    if (request !== selectionRequest || generation !== photoGeneration) return;
    if (!event.metaKey && !event.ctrlKey) selected.clear();
    range.forEach(id => selected.add(id));
  } else if (event.metaKey || event.ctrlKey) {
    if (selected.has(photo.id)) selected.delete(photo.id);
    else selected.add(photo.id);
    anchor = index;
  } else {
    selected = new Set([photo.id]);
    anchor = index;
  }
  renderSelection();
}

const photoMenu = $("photoMenu");
const photoSubmenu = $("photoSubmenu");
let submenuTrigger = null;

function closeSubmenu(restoreFocus = false) {
  photoSubmenu.hidden = true;
  if (submenuTrigger) {
    submenuTrigger.setAttribute("aria-expanded", "false");
    if (restoreFocus) submenuTrigger.focus({preventScroll: true});
  }
  submenuTrigger = null;
}

function menuItem(label, handler, symbol, style) {
  const item = button(label, handler, style, symbol);
  item.setAttribute("role", "menuitem");
  item.tabIndex = -1;
  return item;
}

function openSubmenu(trigger, type, ids, photo, focusItem = false) {
  if (submenuTrigger === trigger && !photoSubmenu.hidden) {
    if (focusItem) photoSubmenu.querySelector("button")?.focus();
    return;
  }
  closeSubmenu();
  submenuTrigger = trigger;
  trigger.setAttribute("aria-expanded", "true");
  const event = type === "event";
  const label = event ? "事件" : "标签";
  const rows = event ? library.events : library.tags;
  const prop = event ? "event_names" : "tag_names";
  photoSubmenu.setAttribute("aria-label", `已有${label}`);
  const wrap = element("div", "photo-submenu-items");
  wrap.setAttribute("role", "presentation");
  for (const entry of rows) {
    wrap.append(menuItem(entry.name, safe(async () => {
      closePhotoMenu(true);
      await saveEdit(ids, {[prop]: [entry.name]});
    })));
  }
  const add = menuItem(`添加新${label}…`, () => {
    closePhotoMenu(true);
    (event ? eventPanel : tagPanel)(ids, photo);
  }, "folderplus", "photo-submenu-add");
  photoSubmenu.replaceChildren(...(rows.length ? [wrap] : []), add);
  photoSubmenu.hidden = false;

  const main = photoMenu.getBoundingClientRect();
  const row = trigger.getBoundingClientRect();
  const width = photoSubmenu.offsetWidth;
  const height = photoSubmenu.offsetHeight;
  const opensRight = main.right + width <= window.innerWidth - 8;
  const opensLeft = main.left - width >= 8;
  const left = opensRight ? main.right - 2 : opensLeft ? main.left - width + 2
    : Math.min(main.left + 16, window.innerWidth - width - 8);
  const top = !opensRight && !opensLeft ? row.bottom : row.top - 4;
  photoSubmenu.style.left = `${Math.max(8, left)}px`;
  photoSubmenu.style.top = `${Math.max(8, Math.min(top, window.innerHeight - height - 8))}px`;
  if (focusItem) photoSubmenu.querySelector("button")?.focus();
}

function singleSelected() {
  if (selected.size !== 1) return null;
  const id = selected.values().next().value;
  for (const rows of photoBatches.values()) {
    const match = rows.find(photo => photo.id === id);
    if (match) return match;
  }
  return null;
}

function closePhotoMenu(restoreFocus = false) {
  if (photoMenu.hidden) return;
  closeSubmenu();
  photoMenu.hidden = true;
  if (restoreFocus) menuAnchor?.focus({preventScroll: true});
  menuAnchor = null;
}

function openPhotoMenu(photo, index, card, x, y) {
  active = photo.id;
  activeIndex = index;
  if (!selected.has(photo.id)) {
    selected = new Set([photo.id]);
    anchor = index;
  }
  renderSelection();
  const ids = [...selected];
  const single = ids.length === 1 ? photo : null;
  menuAnchor = card;
  const branch = (label, type, iconName) => {
    const item = menuItem(label, () => openSubmenu(item, type, ids, single, true), iconName, "photo-menu-branch");
    item.dataset.menuType = type;
    item.append(icon("right"));
    item.setAttribute("aria-haspopup", "menu");
    item.setAttribute("aria-controls", "photoSubmenu");
    item.setAttribute("aria-expanded", "false");
    item.addEventListener("pointerenter", () => openSubmenu(item, type, ids, single));
    return item;
  };
  const markings = ["keep", "maybe", "reject", "unpicked"].map(status => {
    const item = menuItem(status === "unpicked" ? "恢复未选" : STATUS[status], safe(async () => {
      closePhotoMenu(true);
      await saveEdit(ids, {status});
    }), statusIcon[status], `menu-${status}`);
    item.addEventListener("pointerenter", event => {
      if (event.pointerType !== "touch") closeSubmenu();
    });
    return item;
  });
  const divider = element("hr");
  divider.setAttribute("role", "separator");
  const count = element("div", "photo-menu-count", `已选 ${ids.length} 组照片`);
  count.setAttribute("role", "presentation");
  photoMenu.replaceChildren(count, branch("添加标签", "tag", "tag"),
    branch("添加事件", "event", "layers"), divider, ...markings);
  photoMenu.hidden = false;
  photoMenu.style.left = `${Math.max(8, Math.min(x, window.innerWidth - photoMenu.offsetWidth - 8))}px`;
  photoMenu.style.top = `${Math.max(8, Math.min(y, window.innerHeight - photoMenu.offsetHeight - 8))}px`;
  photoMenu.querySelector("button")?.focus({preventScroll: true});
}

function moveMenuFocus(menu, event) {
  const items = [...menu.querySelectorAll("button")];
  const current = items.indexOf(document.activeElement);
  const positions = {ArrowDown: (current + 1) % items.length,
    ArrowUp: (current + items.length - 1) % items.length, Home: 0, End: items.length - 1};
  if (!Object.hasOwn(positions, event.key)) return false;
  event.preventDefault();
  items[positions[event.key]]?.focus();
  return true;
}

photoMenu.addEventListener("keydown", event => {
  if (event.key === "Escape" || event.key === "Tab") {
    if (event.key === "Escape") event.preventDefault();
    closePhotoMenu(true);
  } else if (event.key === "ArrowRight" && event.target.dataset.menuType) {
    event.preventDefault();
    event.target.click();
  } else if (moveMenuFocus(photoMenu, event)) {
    closeSubmenu();
  }
});

photoSubmenu.addEventListener("keydown", event => {
  if (event.key === "Escape" || event.key === "ArrowLeft") {
    event.preventDefault();
    closeSubmenu(true);
  } else if (event.key === "Tab") {
    closePhotoMenu(true);
  } else {
    moveMenuFocus(photoSubmenu, event);
  }
});

document.addEventListener("pointerdown", event => {
  if (!photoMenu.contains(event.target) && !photoSubmenu.contains(event.target)) closePhotoMenu();
});
window.addEventListener("resize", () => closePhotoMenu(true));
window.addEventListener("scroll", () => closePhotoMenu(true), {passive: true});

async function photoAt(index) {
  if (index < 0 || index >= total) return null;
  const cached = cachedPhoto(index);
  if (cached) return cached;
  const start = batchStart(index);
  return (await loadPhotoBatch(start))[index - start] ?? null;
}

async function openViewer(index, requireOpen = false) {
  if (index < 0 || index >= total) return;
  const photo = await photoAt(index);
  if (!photo || (requireOpen && !viewer.open)) return;
  currentIndex = index;
  active = photo.id;
  activeIndex = index;
  viewerPhoto = photo;
  $("viewerName").textContent = photo.stem;
  $("viewerMeta").textContent = [photo.photographer, photo.parent === "." ? "" : photo.parent, photo.badge].filter(Boolean).join(" · ");
  $("viewerIndex").textContent = `${index + 1} / ${total}`;
  displayLargePreview(photo);
  $("previousPhoto").disabled = index === 0;
  $("nextPhoto").disabled = index + 1 >= total;
  for (const item of viewer.querySelectorAll("[data-mark]")) {
    item.setAttribute("aria-pressed", item.dataset.mark === photo.status);
  }
  $("viewerInfo").textContent = [
    photo.ambiguous ? "配对歧义" : "",
    {offline: "来源离线", missing: "文件缺失"}[photo.availability],
    ...photo.events.map(event => event.name + (photo.primary_event === event.id || photo.events.length === 1 ? "（主事件）" : "")),
    ...photo.tags.map(tag => "#" + tag.name),
  ].filter(Boolean).join(" · ") || "未加事件标签";
  $("gridView").setAttribute("aria-pressed", "false");
  $("largeView").setAttribute("aria-pressed", "true");
  if (!viewer.open) viewer.showModal();
  const previous = currentIndex;
  const nearby = await Promise.all([photoAt(index - 1), photoAt(index + 1)]);
  if (viewer.open && previous === currentIndex) {
    for (const item of nearby.filter(Boolean)) new Image().src = previewURL(item, "large");
  }
}

async function navigate(delta) {
  if (changing) return;
  changing = true;
  try { await openViewer(currentIndex + delta, true); }
  finally { changing = false; }
}

function stopFlip() {
  heldArrow = null;
  clearTimeout(flipTimer);
}

function startFlip(key) {
  stopFlip();
  const press = {key, delta: key === "ArrowLeft" ? -1 : 1};
  heldArrow = press;
  const flip = safe(async delay => {
    if (heldArrow !== press || !viewer.open || panel.open) return;
    await navigate(press.delta);
    const next = currentIndex + press.delta;
    if (heldArrow === press && viewer.open && !panel.open && next >= 0 && next < total) {
      flipTimer = setTimeout(() => flip(FLIP_INTERVAL), delay);
    }
  });
  flip(FLIP_INTERVAL);
}

document.addEventListener("keyup", event => {
  if (event.key === heldArrow?.key) stopFlip();
});
window.addEventListener("blur", stopFlip);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) stopFlip();
});

async function focusGrid() {
  if (!total) {
    $("gridView").focus();
    return;
  }
  const index = Math.min(activeIndex ?? scrollIndex(), total - 1);
  const photo = cachedPhoto(index) ?? await photoAt(index);
  if (!photo || viewer.open || panel.open) return;
  active = photo.id;
  activeIndex = index;
  const {columns, stride} = layout;
  const rowTop = gallery.getBoundingClientRect().top + Math.floor(index / columns) * stride;
  const safeTop = selected.size ? $("batchbar").offsetHeight + 20 : 12;
  if (rowTop < safeTop || rowTop + layout.rowHeight > window.innerHeight) {
    window.scrollBy({top: rowTop - safeTop, behavior: "instant"});
  }
  renderWindow();
  galleryWindow.querySelector(`[data-photo="${photo.id}"]`)?.focus({preventScroll: true});
}

viewer.addEventListener("cancel", stopFlip);
viewer.addEventListener("close", safe(async () => {
  stopFlip();
  largePreviewRequest++;
  setLargePreviewPending(false);
  $("gridView").setAttribute("aria-pressed", "true");
  $("largeView").setAttribute("aria-pressed", "false");
  await focusGrid();
}));

async function saveEdit(ids, changes, advance = false) {
  if (!ids.length || changing) return;
  changing = true;
  try {
    const before = viewerPhoto?.id;
    const formerPosition = activeIndex ?? scrollIndex();
    await api("photos", "PATCH", {ids, ...changes});
    const leavesEventQueue = filters.event_presence === "untagged" &&
      (changes.event_names?.length > 0 || changes.primary_event != null);
    const moveGridFocus = !viewer.open && (changes.status || leavesEventQueue);
    if (moveGridFocus) {
      if (changes.status) selected.clear();
      else ids.forEach(id => selected.delete(id));
      anchor = null;
    }
    await Promise.all([refreshLibrary(), refreshPhotos()]);
    if (viewer.open && total) {
      const remains = (await photoAt(currentIndex))?.id === before;
      const next = currentIndex + (advance && remains ? 1 : 0);
      await openViewer(Math.min(next, total - 1));
    } else if (viewer.open) {
      viewer.close();
    } else if (moveGridFocus) {
      activeIndex = total ? Math.min(formerPosition, total - 1) : null;
      await focusGrid();
    }
    if (!advance) notify(`已保存 ${ids.length} 组照片`);
  } finally {
    changing = false;
  }
}

async function undoEdit() {
  if (changing) return;
  changing = true;
  try {
    const restored = await api("undo", "POST");
    if (!restored.ids.length) {
      notify("没有可撤销的修改");
      return;
    }
    await Promise.all([refreshLibrary(), refreshPhotos()]);
    const preferredId = active && restored.ids.includes(active) ? active : restored.ids[0];
    const {index} = await api("photos/position?" + new URLSearchParams({...filters, photo_id: preferredId}));
    if (index !== null) {
      active = preferredId;
      activeIndex = index;
    }
    if (viewer.open && total) {
      await openViewer(index ?? Math.min(currentIndex, total - 1));
    } else if (!panel.open) {
      await focusGrid();
    }
    notify(`已撤销对 ${restored.ids.length} 组照片的修改`);
  } finally {
    changing = false;
  }
}

function showPanel(title, ...content) {
  stopFlip();
  clearTimeout(exportTimer);
  exportVersion++;
  $("panelTitle").textContent = title;
  $("panelBody").replaceChildren(...content);
  if (!panel.open) panel.showModal();
}

function labeled(label, control, help) {
  const field = element("label", "field", label);
  field.append(control);
  if (help) field.append(element("small", "", help));
  return field;
}

function input(id, placeholder, value = "") {
  const control = element("input");
  control.id = id;
  control.placeholder = placeholder;
  control.value = value;
  control.autocomplete = "off";
  return control;
}

function formWith(label, fields, apply, extra = []) {
  const form = element("form");
  const submit = element("button", "primary", label);
  submit.type = "submit";
  const error = element("div", "error");
  error.setAttribute("role", "alert");
  const actions = element("div", "modal-actions");
  actions.append(...extra, submit);
  form.append(...fields, error, actions);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    error.textContent = "";
    submit.disabled = true;
    try { await apply(); }
    catch (problem) { error.textContent = problem.message; }
    finally { submit.disabled = false; }
  });
  return form;
}

function switchProject(project) {
  localStorage.setItem(PROJECT_KEY, project.id);
  window.location.reload();
}

function projectForm(project = null) {
  const name = input("editProjectName", "例如 2026 秋季运动会", project?.name);
  name.required = true;
  name.maxLength = 80;
  const form = formWith(project ? "保存名称" : "创建项目", [labeled("项目名称", name)], async () => {
    if (project) {
      const updated = await api(`projects/${project.id}`, "PATCH", {name: name.value});
      if (currentProject?.id === project.id) {
        currentProject = updated;
        $("projectName").textContent = updated.name;
      }
      await projectMenu();
    } else {
      switchProject(await api("projects", "POST", {name: name.value}));
    }
  });
  showPanel(project ? "重命名项目" : "新建项目", form);
  name.focus();
}

async function projectMenu() {
  const projects = await api("projects");
  const rows = projects.map(project => {
    const row = element("div", "project-row");
    const name = element("strong", "", project.name);
    const available = project.id !== currentProject?.id;
    const actions = element("div", "modal-actions");
    const open = available ? button("打开项目", () => switchProject(project)) : element("small", "muted", "当前项目");
    actions.append(open, button("重命名", () => projectForm(project), "quiet"));
    row.append(name, actions);
    return row;
  });
  const actions = element("div", "modal-actions");
  actions.append(button("新建项目", () => projectForm(), "primary", "folderplus"));
  showPanel("项目管理", ...rows, actions);
}

const guideSteps = [
  ["layers", "新建项目", "一个项目可以对应一次活动。点左侧项目名称，可新建、切换或重命名项目。"],
  ["folderplus", "导入照片", "点「导入来源」，浏览到存放照片的文件夹，再填写摄影师。同名 JPG 和 RAW 会自动成组。"],
  ["image", "生成选片预览", "导入后可以点「生成选片预览」提前做缓存。生成期间也可以继续浏览和选片。"],
  ["tag", "选片和分类", "双击打开大图，左右键翻图，1 留用、2 待定、3 淘汰。右击照片可添加事件或标签。"],
  ["export", "复制导出", "挑完后点「复制导出」，选目标目录并核对文件名，再确认复制。原片留在来源目录。"],
];

function showQuickStart(step = 0) {
  localStorage.setItem(QUICK_START_KEY, "1");
  const [symbol, heading, description] = guideSteps[step];
  const content = element("div", "guide-content");
  const graphic = element("div", "guide-icon");
  graphic.append(icon(symbol));
  const title = element("h3", "", heading);
  title.tabIndex = -1;
  const progress = element("small", "muted", `第 ${step + 1} / ${guideSteps.length} 步`);
  content.append(graphic, progress, title, element("p", "", description));
  const actions = element("div", "modal-actions");
  actions.append(button("跳过", () => panel.close(), "quiet"));
  if (step > 0) actions.append(button("上一步", () => showQuickStart(step - 1)));
  if (step + 1 < guideSteps.length) {
    actions.append(button("下一步", () => showQuickStart(step + 1), "primary"));
  } else {
    actions.append(button(currentProject ? "完成" : "去新建项目",
      () => currentProject ? panel.close() : projectForm(), "primary"));
  }
  showPanel("快速入门", content, actions);
  title.focus();
}

async function loadProject() {
  const projects = await api("projects");
  const remembered = localStorage.getItem(PROJECT_KEY);
  currentProject = projects.find(project => project.id === remembered) || projects[0] || null;
  const emptyAction = $("emptyAction");
  emptyAction.replaceChildren(icon(currentProject ? "folderplus" : "layers"),
    document.createTextNode(currentProject ? "导入来源" : "新建项目"));
  for (const id of ["import", "export", "undo", "sourceSettings", "settings", "photographer",
    "eventFilter", "tagFilter"]) {
    $(id).disabled = !currentProject;
  }
  if (!currentProject) {
    $("projectName").textContent = "未创建项目";
    renderSidebar();
    updateGallerySummary();
    if (!localStorage.getItem(QUICK_START_KEY)) showQuickStart();
    return;
  }
  localStorage.setItem(PROJECT_KEY, currentProject.id);
  $("projectName").textContent = currentProject.name;
  await Promise.all([pollScan(), pollPreviewJob()]);
}

function datalist(id, values) {
  const list = element("datalist");
  list.id = id;
  list.append(...values.map(value => new Option(value, value)));
  return list;
}

const directoryPicker = $("directoryPicker");
let directoryRequest = 0;
let directoryResult = null;
const lastDirectory = {source: "", export: ""};

async function listDirectory(path, {fallback = false, focusPath = false} = {}) {
  const version = ++directoryRequest;
  const params = new URLSearchParams({show_hidden: $("directoryHidden").checked});
  if (path) params.set("path", path);
  const status = $("directoryStatus");
  const folders = $("directoryFolders");
  folders.setAttribute("aria-busy", "true");
  status.classList.remove("error");
  status.textContent = "正在读取目录…";
  $("directoryConfirm").disabled = true;
  $("directoryParent").disabled = true;
  try {
    const result = await api("directories?" + params);
    if (!directoryPicker.open || version !== directoryRequest) return;
    directoryResult = result;
    $("directoryPath").textContent = result.path;
    $("directoryPlaces").replaceChildren(...result.places.map(place => {
      const shortcut = button(place.label, () => listDirectory(place.path, {focusPath: true}), "quiet");
      if (place.path === result.path) shortcut.setAttribute("aria-current", "location");
      return shortcut;
    }));
    folders.replaceChildren(...result.folders.map(folder => {
      const row = button(folder.label, () => listDirectory(folder.path, {focusPath: true}), "directory-row", "folder");
      row.append(icon("right"));
      return row;
    }));
    folders.scrollTop = 0;
    status.textContent = result.folders.length ? "" : "此目录下没有可显示的子目录。";
    if (focusPath) $("directoryPath").focus();
  } catch (error) {
    if (!directoryPicker.open || version !== directoryRequest) return;
    if (fallback && path) {
      await listDirectory();
      return;
    }
    status.classList.add("error");
    status.textContent = "无法打开该目录。它可能已离线，或当前账户没有读取权限。";
  } finally {
    if (version === directoryRequest) {
      folders.setAttribute("aria-busy", "false");
      $("directoryParent").disabled = !directoryResult?.parent;
      $("directoryConfirm").disabled = !directoryResult;
    }
  }
}

function openDirectoryPicker(control, purpose) {
  $("directoryPickerTitle").textContent = purpose === "export" ? "选择导出目标目录" : "选择来源目录";
  directoryResult = null;
  $("directoryPath").textContent = "";
  $("directoryFolders").replaceChildren();
  $("directoryPlaces").replaceChildren();
  $("directoryHidden").checked = false;
  $("directoryHidden").onchange = () => listDirectory(directoryResult?.path);
  $("directoryParent").onclick = () => listDirectory(directoryResult.parent, {focusPath: true});
  $("directoryConfirm").onclick = () => {
    control.value = directoryResult.path;
    lastDirectory[purpose] = purpose === "source" ? directoryResult.parent || directoryResult.path : directoryResult.path;
    directoryPicker.close();
    control.focus();
  };
  directoryPicker.showModal();
  listDirectory(control.value.trim() || lastDirectory[purpose], {fallback: true});
}

$("closeDirectoryPicker").onclick = () => directoryPicker.close();

function directoryField(label, control, purpose, help) {
  const field = element("div", "field");
  const name = element("label", "", label);
  name.htmlFor = control.id;
  const actions = element("div", "path-actions");
  actions.append(control, button("浏览目录", () => openDirectoryPicker(control, purpose), "", "folder"));
  field.append(name, actions);
  if (help) field.append(element("small", "", help));
  return field;
}

function sourceForm(source) {
  const directory = input("sourcePath", "/Volumes/运动会/摄影师A", source?.path || "");
  directory.required = true;
  const photographer = input("sourcePhotographer", "输入姓名或选择已有摄影师");
  photographer.required = true;
  photographer.maxLength = 120;
  photographer.setAttribute("list", "names");
  const fields = [directoryField("本地目录", directory, "source")];
  if (!source) fields.push(labeled("摄影师", photographer), datalist("names", library.photographers));
  const form = formWith(source ? "定位并重扫" : "开始扫描", fields, async () => {
    const body = {path: directory.value.trim()};
    if (!source) body.photographer = photographer.value.trim();
    await api(source ? `sources/${source.id}/relocate` : "sources", "POST", body);
    panel.close();
    await pollScan();
    notify("已开始扫描来源");
  });
  showPanel(source ? "重新定位来源" : "导入来源", form);
  directory.focus();
}

const scanState = {ready: "已就绪", scanning: "扫描中", offline: "离线", partial: "部分读取失败", interrupted: "已中断"};

function manageSources() {
  const rows = library.sources.map(source => {
    const row = element("div", "source-row");
    const actions = element("div", "modal-actions left");
    const rescan = button("重新扫描", safe(async () => {
      await api(`sources/${source.id}/scan`, "POST");
      panel.close();
      await pollScan();
    }));
    const move = button("重新定位", () => sourceForm(source));
    rescan.disabled = move.disabled = source.scan_state === "scanning";
    actions.append(rescan, move);
    row.append(element("strong", "", `${source.photographer} · ${scanState[source.scan_state]}`),
      element("p", "", source.path),
      element("p", "", `${source.groups_found} 组 / ${source.files_found} 个文件`),
      ...(source.message ? [element("p", "error", source.message)] : []), actions);
    return row;
  });
  showPanel("来源目录", ...rows, button("添加来源", () => sourceForm(), "primary", "folderplus"));
}

function confirmClearPreviews() {
  const form = formWith("确认清空", [
    element("p", "", `清空「${currentProject.name}」的缩略图和大图缓存。原片、选片、标签和导出记录会保留。`),
    element("p", "", "下次浏览时会按需生成，也可以重新批量生成。"),
  ], async () => {
    const result = await api("preview-cache", "DELETE");
    showPreviewJob({state: "idle"});
    const size = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 1}).format(result.bytes / 1048576);
    showPanel("预览缓存已清空",
      element("p", "", `已移除 ${result.removed.toLocaleString()} 个缓存文件，释放约 ${size} MB。`),
      button("完成", () => panel.close(), "primary"));
  }, [button("取消", settingsPanel, "quiet")]);
  showPanel("清空预览缓存", form);
}

function settingsPanel() {
  const suffix = input("rawSuffixes", ".abc, .xyz", library.extensions.join(", "));
  const form = formWith("保存设置", [
    labeled("额外 RAW 后缀", suffix, "用逗号或空格分隔。保存后重新扫描来源即可生效。"),
  ], async () => {
    await api("settings", "PUT", {extensions: suffix.value.split(/[\s,，]+/).filter(Boolean)});
    await refreshLibrary();
    panel.close();
    notify("已保存 RAW 后缀设置");
  });
  const section = element("div", "source-row");
  section.append(element("strong", "", "预览缓存"),
    element("p", "", "项目结束后可清理本机预览，释放磁盘空间。"),
    button("清空预览缓存", confirmClearPreviews));
  showPanel("项目设置", form, section);
}

function tagPanel(ids, photo = null) {
  const tagInput = input("editTag", "搜索已有标签，或输入新标签");
  tagInput.maxLength = 150;
  const suggestions = element("div", "suggestions");
  const queued = element("div", "suggestions");
  const pending = new Set();
  const existing = element("div", "tags");
  for (const tag of photo?.tags ?? []) existing.append(element("span", "", tag.name));

  function update() {
    const query = tagInput.value.trim();
    const matches = library.tags.filter(tag => !pending.has(tag.name)
      && tag.name.toLocaleLowerCase().includes(query.toLocaleLowerCase())).slice(0, 12);
    suggestions.replaceChildren(...matches.map(tag => button(tag.name, () => add(tag.name))));
    if (query && !pending.has(query) && !library.tags.some(tag => tag.name === query)) {
      suggestions.append(button(`创建「${query}」`, () => add(query), "quiet"));
    }
    queued.replaceChildren(...Array.from(pending, name => {
      const remove = button(name, () => {
        pending.delete(name);
        update();
        tagInput.focus();
      }, "tag-pending");
      remove.setAttribute("aria-label", `取消添加 ${name}`);
      remove.append(icon("close"));
      return remove;
    }));
  }

  function add(name) {
    if (pending.size >= 30) {
      notify("每次最多添加 30 个标签");
      return;
    }
    pending.add(name);
    tagInput.value = "";
    update();
    tagInput.focus();
  }

  tagInput.addEventListener("input", update);
  tagInput.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.isComposing && tagInput.value.trim()) {
      event.preventDefault();
      add(tagInput.value.trim());
    }
  });
  const form = formWith("保存标签", [
    ...(photo?.tags.length ? [element("small", "muted", "已有标签"), existing] : []),
    labeled("通用标签", tagInput), suggestions, queued,
  ], async () => {
    const entry = tagInput.value.trim();
    const names = [...new Set([...pending, ...(entry ? [entry] : [])])];
    if (!names.length) throw new Error("请选择已有标签或输入新标签");
    if (names.length > 30) throw new Error("每次最多添加 30 个标签");
    await saveEdit(ids, {tag_names: names});
    panel.close();
  });
  update();
  showPanel(`为 ${ids.length} 组照片添加标签`, form);
  tagInput.focus();
}

function eventPanel(ids, photo = null) {
  const photographer = input("editPhotographer", "输入或选择摄影师", photo?.photographer);
  photographer.setAttribute("list", "editNames");
  photographer.maxLength = 120;
  const eventInput = input("editEvent", "输入关键词，例如 跳远");
  eventInput.maxLength = 150;
  eventInput.setAttribute("aria-describedby", "eventHint");
  const eventHint = element("small", "muted", "点选已有事件，或直接保存输入的名称以创建事件。");
  eventHint.id = "eventHint";
  const suggestions = element("div", "suggestions");
  const primary = element("select");
  primary.id = "primaryEvent";
  const primaryChoices = library.events.map(item => [item.id, item.name]);
  options(primary, "保持当前设置", [["auto", "自动使用唯一事件"], ...primaryChoices]);
  const tags = element("div", "tags");
  if (photo) tags.append(...photo.events.map(item => element("span", "", item.name)));
  eventInput.addEventListener("input", () => {
    const keyword = eventInput.value.trim().toLocaleLowerCase();
    const matches = keyword ? library.events.filter(item => item.name.toLocaleLowerCase().includes(keyword)).slice(0, 8) : [];
    suggestions.replaceChildren(...matches.map(item => button(item.name, () => {
      eventInput.value = item.name;
      suggestions.replaceChildren();
      eventInput.focus();
    })));
  });
  const form = formWith("保存事件", [
    labeled("添加事件", eventInput), eventHint, suggestions, tags,
    labeled("主事件", primary, photo?.primary_event
      ? `当前：${photo.events.find(item => item.id === photo.primary_event)?.name || "已指定"}。选择新主事件会自动添加到照片。`
      : "只有一个事件时自动使用。选择主事件会自动把该事件加入所选照片。"),
    labeled("摄影师", photographer, photo ? "" : "留空时保留各张照片的摄影师。"),
    datalist("editNames", library.photographers),
  ], async () => {
    const changes = {};
    if (photographer.value.trim() && photographer.value.trim() !== photo?.photographer) {
      changes.photographer = photographer.value.trim();
    }
    if (eventInput.value.trim()) changes.event_names = [eventInput.value.trim()];
    if (primary.value) changes.primary_event = primary.value === "auto" ? null : Number(primary.value);
    if (Object.keys(changes).length) await saveEdit(ids, changes);
    panel.close();
  });
  showPanel(`为 ${ids.length} 组照片添加事件`, form);
  eventInput.focus();
}

const planState = {draft: "待确认", running: "复制中", done: "已完成", partial: "部分失败", interrupted: "已中断"};

function exportForm() {
  const target = input("exportTarget", "/Volumes/交付盘/运动会精选", lastDirectory.export);
  target.required = true;
  const scope = element("select");
  scope.id = "exportScope";
  options(scope, "整个项目中的留用照片", [["filtered", "当前筛选结果中的留用照片"]]);
  const form = formWith("生成导出预览", [
    directoryField("目标目录", target, "export", "请选择已存在且位于所有来源目录之外的目录。"),
    labeled("导出范围", scope),
  ], async () => {
    const activeFilters = {...filters};
    if (scope.value === "filtered" && activeFilters.status && activeFilters.status !== "keep") {
      throw new Error("当前状态筛选没有留用照片。请切换到「留用」或「全部照片」。");
    }
    const result = await api("exports", "POST", {target: target.value.trim(), filters: scope.value ? activeFilters : {}});
    lastDirectory.export = result.target;
    renderExport(result);
  }, [button("导出记录", safe(showHistory))]);
  showPanel("复制导出", form);
}

async function showHistory() {
  const items = await api("exports");
  const rows = items.map(item => {
    const row = element("div", "export-row");
    row.append(element("strong", "", `${planState[item.state]} · ${item.photo_count} 组`),
      element("p", "", item.target),
      button("查看计划", safe(async () => renderExport(await api(`exports/${item.id}`)))));
    return row;
  });
  showPanel("导出记录", ...(rows.length ? rows : [element("p", "", "暂无已确认的导出计划。")]),
    button("返回新建导出", exportForm, "quiet"));
}

function renderExport(result, page = 0, polling = false) {
  const stack = element("div", "form-stack");
  const summary = element("div", "export-summary");
  summary.append(element("strong", "", `${result.photo_count} 组照片 · ${result.total} 个文件`),
    element("p", "", result.target),
    element("p", "", `${planState[result.state]} · 已完成 ${result.counts.done || 0} · 失败 ${result.counts.failed || 0}`));
  stack.append(summary);
  if (result.issues.length) {
    const issues = element("div", "export-files error");
    issues.setAttribute("role", "alert");
    issues.append(element("strong", "", `${result.issues.length} 项问题，请处理后重新生成预览`),
      ...result.issues.map(item => element("div", "export-file", item)));
    stack.append(issues);
  }
  const files = element("div", "export-files");
  for (const file of result.files) {
    const row = element("div", "export-file");
    row.append(element("small", "", file.initial_source), element("strong", "", "→ " + file.name));
    if (file.state === "done") row.append(element("small", "", "已复制"));
    if (file.error) row.append(element("small", "error", file.error));
    files.append(row);
  }
  stack.append(files);
  const actions = element("div", "modal-actions");
  const openPage = safe(async index => renderExport(await api(`exports/${result.id}?offset=${index * 40}`), index));
  const previous = button("上一页", () => openPage(page - 1));
  const next = button("下一页", () => openPage(page + 1));
  previous.disabled = page === 0;
  next.disabled = (page + 1) * 40 >= result.total;
  if (result.total > 40) actions.append(previous, next);
  actions.append(button("返回", result.state === "draft" ? exportForm : safe(showHistory), "quiet"));
  if (!result.issues.length && ["draft", "partial", "interrupted"].includes(result.state)) {
    const execute = button(result.state === "draft" ? "确认复制" : "重试未完成文件", safe(async () => {
      execute.disabled = true;
      try {
        await api(`exports/${result.id}/run`, "POST");
        await openPage(page);
      } finally {
        execute.disabled = false;
      }
    }), "primary");
    actions.append(execute);
  }
  stack.append(actions);
  if (polling && panel.open) {
    const currentScroll = $("panelBody").querySelector(".export-files")?.scrollTop;
    $("panelBody").replaceChildren(stack);
    if (currentScroll) files.scrollTop = currentScroll;
  } else {
    showPanel(result.state === "draft" ? "导出预览" : "复制进度", stack);
  }
  if (result.state === "running") {
    const version = exportVersion;
    exportTimer = setTimeout(safe(async () => {
      const updated = await api(`exports/${result.id}?offset=${page * 40}`);
      if (panel.open && version === exportVersion) renderExport(updated, page, true);
    }), 450);
  }
}

function shortcuts() {
  const definitions = [
    ["方向键", "网格中移动焦点，大图中按住左右键快速翻图"],
    ["1 / 2 / 3 / 0", "留用、待定、淘汰、未选，标记后自动前进"],
    ["Shift + 点击", "连选一段照片"],
    ["右键 / Shift + F10", "打开照片操作菜单"],
    ["⌘ / Ctrl + 点击", "添加或取消一张照片"],
    ["⌘ / Ctrl + A", "全选当前筛选匹配的照片"],
    ["Enter", "打开当前照片"],
    ["⌘ / Ctrl + Z", "撤销最近一次标记或标签修改"],
    ["Esc", "关闭对话框"],
  ];
  showPanel("快捷键", ...definitions.map(([key, label]) => {
    const row = element("div", "source-row");
    row.append(element("kbd", "", key), document.createTextNode("　" + label));
    return row;
  }));
}

function forActive() {
  return Math.min(activeIndex ?? scrollIndex(), Math.max(0, total - 1));
}

$("projects").onclick = safe(projectMenu);
$("import").onclick = () => sourceForm();
$("emptyAction").onclick = () => currentProject ? sourceForm() : projectForm();
$("sourceSettings").onclick = safe(async () => {
  await refreshLibrary();
  manageSources();
});
$("settings").onclick = settingsPanel;
$("quickStart").onclick = () => showQuickStart();
$("shortcuts").onclick = shortcuts;
$("generatePreviews").onclick = safe(startPreviewJob);
$("closePanel").onclick = () => panel.close();
panel.addEventListener("close", () => { clearTimeout(exportTimer); exportVersion++; });
$("export").onclick = exportForm;
$("undo").onclick = safe(undoEdit);
$("photographer").onchange = safe(event => changeFilter("photographer", event.target.value));
$("eventFilter").onchange = safe(event => changeFilter("event", Number(event.target.value) || ""));
$("tagFilter").onchange = safe(event => changeFilter("tag", Number(event.target.value) || ""));
$("clearFilters").onclick = safe(() => changeFilter());
$("gridView").onclick = () => viewer.close();
$("largeView").onclick = safe(() => openViewer(forActive()));
$("closeViewer").onclick = () => viewer.close();
$("previousPhoto").onclick = safe(() => navigate(-1));
$("nextPhoto").onclick = safe(() => navigate(1));
$("batchTags").onclick = () => tagPanel([...selected], singleSelected());
$("batchEvents").onclick = () => eventPanel([...selected], singleSelected());
$("viewerTags").onclick = () => tagPanel([viewerPhoto.id], viewerPhoto);
$("viewerEvents").onclick = () => eventPanel([viewerPhoto.id], viewerPhoto);
$("selectAll").onclick = safe(selectAllPhotos);
$("clearSelection").onclick = () => {
  selectionRequest++;
  selected.clear();
  anchor = null;
  renderSelection();
};
for (const [id, status] of Object.entries({
  batchKeep: "keep", batchMaybe: "maybe", batchReject: "reject", batchReset: "unpicked",
})) {
  $(id).onclick = safe(() => saveEdit([...selected], {status}));
}
for (const item of viewer.querySelectorAll("[data-mark]")) {
  item.onclick = safe(() => saveEdit([viewerPhoto.id], {status: item.dataset.mark}, true));
}

document.addEventListener("keydown", event => {
  if (!currentProject || event.isComposing || panel.open ||
      event.target.closest("input, textarea, [contenteditable]")) return;
  const modified = event.metaKey || event.ctrlKey;
  const command = event.key.toLowerCase();
  if (modified && !event.altKey && !event.shiftKey && command === "a" && !viewer.open) {
    event.preventDefault();
    if (!event.repeat) safe(selectAllPhotos)();
    return;
  }
  if (modified && !event.shiftKey && command === "z") {
    event.preventDefault();
    if (!event.repeat) safe(undoEdit)();
    return;
  }
  if (!viewer.open || modified || event.altKey) return;
  if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
    event.preventDefault();
    if (!event.repeat) startFlip(event.key);
    return;
  }
  const status = {"0": "unpicked", "1": "keep", "2": "maybe", "3": "reject"}[event.key];
  if (status && !event.repeat) {
    event.preventDefault();
    stopFlip();
    if (!largePreviewPending) safe(() => saveEdit([viewerPhoto.id], {status}, true))();
  }
});

$("quitDesktop").onclick = safe(async () => {
  const quit = button("退出 Framekeep", safe(async () => {
    const result = await fetch("/api/desktop/quit", {
      method: "POST", headers: {"X-Framekeep-Desktop": "1"},
    });
    if (!result.ok) throw new Error("无法退出 Framekeep");
    quit.disabled = true;
    $("panelTitle").textContent = "Framekeep 正在退出";
    $("panelBody").replaceChildren(element("p", "", "可以关闭此页面。双击应用即可再次打开。"));
  }), "primary");
  showPanel("退出 Framekeep", element("p", "", "如有正在运行的扫描、预览生成或导出，重新打开后可检查进度。"), quit);
});

await Promise.all([safe(loadProject)(), safe(async () => {
  $("quitDesktop").hidden = !(await api("app-status")).desktop;
})()]);
