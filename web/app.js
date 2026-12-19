"use strict";
const $ = (id) => document.getElementById(id);
const el = (tag, text) => {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  return node;
};
const offline = location.protocol === "file:";
let info = {},
  author = {},
  list = {},
  mode = "",
  busy = false,
  page = "start";
let selected = new Set(),
  visible = [];
const metrics = ["喜欢", "点赞／推荐", "评论", "转发"];
function millis(t) {
  if (!t) return 0;
  if (typeof t === "string" && !/^\d+$/.test(t)) return Date.parse(t) || 0;
  return Number(t) * (Number(t) < 1e11 ? 1000 : 1);
}
function time(t) {
  const stamp = millis(t);
  if (!stamp || !Number.isFinite(stamp) || Math.abs(stamp) > 8e15) return "";
  return new Date(stamp + 28800000)
    .toISOString()
    .slice(0, 16)
    .replace("T", " ");
}
const duration = (t) =>
  t
    ? Math.floor(t / 60) + ":" + String(Math.floor(t) % 60).padStart(2, "0")
    : "—";
function value(r, k) {
  const v = r.指标?.[k];
  if (!Number.isSafeInteger(v) || v < 0) return null;
  if (metrics.slice(0, 2).includes(k) && [100001, 100002].includes(v))
    return "10万+";
  return v;
}
function metricNode(r, k) {
  const v = value(r, k),
    raw = r.指标?.[k];
  const node = el(
    "span",
    v?.toLocaleString("zh-CN") ?? (k === "收藏" ? "待核验" : "—"),
  );
  node.className = "metricValue";
  const captured = time(r.采集时间);
  node.title =
    v == null
      ? k === "收藏"
        ? "收藏公开总数尚未核验，不计作零。"
        : "该项数据未采集。"
      : (v === "10万+"
          ? "上游原值 " + raw + "，疑似 10万+ 标记，不能当作精确人数。"
          : "线上计数 " + v + "。") +
        (captured ? "采集于 " + captured + "（北京时间）" : "采集时间未知");
  return node;
}
let filter = "全部",
  number = 1,
  jobKey = "",
  polling = false;
const pageSize = 50;
const isResult = () => mode !== "live";
const rowKey = (r) => (r.job ? r.job + "/" + r.id : r.id);
const hiddenKey = "zhuque.hidden.v1";
let hiddenRows = new Set();
try {
  hiddenRows = new Set(JSON.parse(localStorage.getItem(hiddenKey) || "[]"));
} catch {}
const state = (r) =>
  r.状态 === "已归档" && r.已归档 === false
    ? "文件缺失"
    : {
        下载中: "下载中",
        归档中: "下载中",
        提交中: "等待中",
        待提交: "等待中",
        待下载: "等待中",
        暂停: "暂停",
        下载失败: "失败",
        归档失败: "失败",
        已取消: "已取消",
        已跳过: "已跳过",
        已归档: "已完成",
      }[r.状态] || (r.已归档 ? "已完成" : "文件缺失");
function resetSelection() {
  selected.clear();
  number = 1;
}
async function api(url, body = {}) {
  if (offline) throw Error("当前为离线预览。请运行启动脚本后再使用本机服务。");
  const res = await fetch("/" + url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Zhuque": "1" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw Error(data.error || "请从启动脚本打开采集台");
  return data;
}
function action(fn) {
  return async (e) => {
    e?.preventDefault();
    if (busy) return;
    busy = true;
    $("msg").textContent = "处理中…";
    try {
      await fn();
      $("msg").textContent = "";
    } catch (err) {
      $("msg").textContent =
        err instanceof TypeError
          ? "未连接到采集台。请重新启动本机程序。"
          : err.message;
    } finally {
      busy = false;
    }
  };
}
function button(title, fn) {
  const b = el("button", title);
  b.onclick = action(fn);
  return b;
}
function show(next) {
  page = next;
  for (const id of ["start", "data"])
    $(id).hidden = next !== id && !(id === "data" && next === "jobs");
  $("search").hidden = next === "jobs";
  $("browse").classList.toggle("current", next !== "jobs" && mode !== "local");
  $("tasks").classList.toggle("current", next === "jobs");
  $("matches").replaceChildren();
}
async function check() {
  info = offline ? {} : await api("status");
  $("status").textContent = offline
    ? "离线预览"
    : info.微信已连接
      ? "微信已连接"
      : info.运行中
        ? "请打开视频号"
        : "下载器未连接";
  $("status").classList.toggle("ok", !!info.微信已连接);
  $("native").hidden = !info.朱雀下载页;
  $("native").onclick = () => {
    if (info.朱雀下载页)
      window.open(info.朱雀下载页, "_blank", "noopener,noreferrer");
  };
  $("status").title =
    info.运行中 && !info.朱雀下载页
      ? "当前下载器未识别为朱雀版。微信内仍会显示原有界面。"
      : "重新检测连接";

  const lib = $("library");
  lib.replaceChildren();
  for (const a of info.博主 || []) {
    const b = button(a.名称, async () =>
      setData(a, await api("catalog", { author: a.id }), "local"),
    );
    b.title = a.名称 + " · " + a.id.slice(-6);
    if (info.博主.filter((x) => x.名称 === a.名称).length > 1)
      b.textContent = b.title;
    lib.append(b);
  }
  if (!lib.children.length) lib.append(el("small", "还没有保存的博主"));
  if (page === "data" || page === "jobs") controls();
}
function setData(a, data, type) {
  author = a;
  list = data;
  mode = type;
  filter = "全部";
  resetSelection();
  if (type === "demo" || (type === "live" && $("sort").value === "downloaded"))
    $("sort").value = "";
  show(type === "jobs" ? "jobs" : "data");
  window.scrollTo(0, 0);
  render();
}
async function load(a, more = false) {
  const data = await api("inventory", {
    author: a.id,
    inventory: more ? list.清单ID : "",
  });
  if (more) {
    list = data;
    render();
  } else setData(a, data, "live");
}
async function search(query, marker = "") {
  $("matches").replaceChildren();
  const data = await api("search", { query, marker });
  const matches = $("matches");
  matches.replaceChildren();
  for (const a of data.博主) {
    const b = button(a.名称, async () => {
      const result = await api("register", { candidate: a.候选ID });
      await check();
      await load(result.博主);
    });
    b.append(el("small", a.简介 || "无简介"));
    matches.append(b);
  }
  if (!data.博主.length)
    matches.append(el("p", "没找到博主，试试更短的名称。"));
  if (data.下一页)
    matches.append(button("下一页博主", () => search(query, data.下一页)));
}
function chosenRows() {
  return visible.filter((r) => !selected.size || selected.has(rowKey(r)));
}
function currentRows() {
  return isResult()
    ? visible.slice((number - 1) * pageSize, number * pageSize)
    : visible;
}
function controls() {
  const n = selected.size;
  $("chosen").textContent = n
    ? "已选 " + n + " 条"
    : "导出全部 " + visible.length + " 条";
  $("clear").hidden = !n;
  const subset = currentRows(),
    ticks = subset.filter((r) => selected.has(rowKey(r))).length;
  const box = $(isResult() ? "pageAll" : "all");
  box.checked = !!ticks && ticks === subset.length;
  box.indeterminate = !!ticks && ticks !== subset.length;
  box.disabled = !subset.length;
  $("csv").disabled = $("json").disabled = !visible.length;
  const pending = visible.filter(
    (r) => selected.has(rowKey(r)) && !r.已归档,
  ).length;
  $("download").hidden = isResult();
  $("download").disabled = !pending || pending > 200 || !info.媒体核验;
  $("download").textContent = pending
    ? "下载并归档 " + pending + " 条"
    : "下载并归档";
  $("hint").textContent =
    mode === "demo"
      ? "示例作品与封面为虚构，可试用筛选、排序和导出。"
      : mode === "local"
        ? "本地归档快照。点击「读取最新作品」重新查询。"
        : mode === "jobs"
          ? "刷新只读取本机任务和归档，不会重新采集微信数据。"
          : !info.媒体核验
            ? "未发现 ffprobe。导出可用，下载归档需先安装 FFmpeg 并重启。"
            : pending > 200
              ? "请分批勾选，每次最多下载 200 条。"
              : "只下载你有权保存的作品。已归档视频自动跳过。";
  const scope = chosenRows();
  $("pause").disabled = !scope.some((r) => r.状态 === "下载中");
  $("resume").disabled = !scope.some((r) => r.状态 === "暂停");
  $("pause").textContent = n ? "暂停所选" : "全部暂停";
  $("resume").textContent = n ? "继续所选" : "全部继续";
  $("hide").textContent = n ? "清除所选" : "清除记录";
  $("hide").disabled = !scope.some(finished);
  $("restore").hidden = !hiddenRows.size;
}
const finished = (r) =>
  ["已完成", "已取消", "已跳过", "失败", "文件缺失"].includes(state(r));
function render() {
  $("name").textContent = author.名称;
  $("kind").textContent = {
    demo: "示例",
    live: "视频号",
    local: "本地资料",
    jobs: "",
  }[mode];
  $("reload").hidden = !["live", "local"].includes(mode);
  $("more").hidden = !list.还有更多;
  $("batch").hidden = mode !== "jobs";
  $("resultHead").hidden = $("dateSort").hidden = !isResult();
  $("liveHead").hidden = isResult();
  $("rows").closest("table").classList.toggle("results", isResult());
  const data = list.作品.filter(
    (r) => mode !== "jobs" || !hiddenRows.has(rowKey(r)),
  );
  $("filters").hidden = !isResult();
  $("filters").replaceChildren();
  if (isResult()) {
    for (const name of [
      "全部",
      "下载中",
      "暂停",
      "等待中",
      "已完成",
      "失败",
      "已取消",
      "已跳过",
      "文件缺失",
    ]) {
      const count =
        name === "全部"
          ? data.length
          : data.filter((r) => state(r) === name).length;
      if (
        !count &&
        name !== filter &&
        (mode === "local" || ["已取消", "已跳过", "文件缺失"].includes(name))
      )
        continue;
      const b = button(name, () => {
        filter = name;
        resetSelection();
        render();
      });
      b.setAttribute("aria-pressed", String(name === filter));
      b.append(el("b", count));
      $("filters").append(b);
    }
  }
  const key = $("sort").value;
  const rank = (r) =>
    key === "downloaded"
      ? millis(r.下载时间 || r.提交时间 || r.归档时间)
      : !key
        ? millis(r.发布时间戳)
        : value(r, key) == null
          ? -1
          : r.指标[key];
  visible = data
    .filter((r) => filter === "全部" || state(r) === filter)
    .sort((a, b) => rank(b) - rank(a));
  const possible = new Set(visible.map(rowKey));
  selected = new Set([...selected].filter((k) => possible.has(k)));
  const seen = new Set(),
    times = [];
  for (const r of data) {
    if (metrics.some((k) => value(r, k) != null)) {
      seen.add((r.博主ID || author.id) + "/" + r.id);
      if (millis(r.采集时间)) times.push(millis(r.采集时间));
    }
  }
  const latest = times.reduce((max, t) => Math.max(max, t), 0);
  $("count").textContent =
    (isResult()
      ? ""
      : "已读取 " +
        data.length +
        " 条作品" +
        (list.还有更多 ? " · 还有下一页" : "") +
        " · ") +
    (latest ? "最近采集于 " + time(latest) + "（北京时间）" : "采集时间未知") +
    " · 已对应 " +
    seen.size +
    " 条视频 · 收藏总数待核验";
  $("warning").hidden = !list.提示?.length;
  $("warning").replaceChildren();
  if (list.提示?.length)
    $("warning").append(list.提示.join("，") + " ", button("重试", refresh));
  $("pager").replaceChildren();
  if (isResult()) renderResults();
  else renderLive();
  controls();
}
function renderLive() {
  const max = visible.reduce((v, r) => Math.max(v, r.指标.转发 || 0), 1);
  const rows = $("rows");
  rows.replaceChildren();
  for (const r of visible) {
    const tr = el("tr"),
      box = el("input"),
      cell = el("td");
    box.type = "checkbox";
    box.checked = selected.has(r.id);
    box.setAttribute("aria-label", "选择 " + (r.描述 || r.id));
    tr.classList.toggle("picked", box.checked);
    box.onchange = () => {
      if (box.checked) selected.add(r.id);
      else selected.delete(r.id);
      tr.classList.toggle("picked", box.checked);
      controls();
    };
    tr.onclick = (e) => {
      if (e.target !== box && !window.getSelection().toString()) box.click();
    };
    cell.append(box);
    const title = el("td", r.描述 || "无描述");
    title.title = r.id;
    title.append(
      el(
        "small",
        (time(r.发布时间戳) || "发布时间未知") + (r.已归档 ? " · 已归档" : ""),
      ),
    );
    tr.append(cell, title, el("td", duration(r.时长秒)));
    for (const k of metrics) {
      const v = value(r, k);
      const td = el("td");
      td.append(metricNode(r, k));
      if (k === "转发" && v != null) {
        const meter = el("meter");
        meter.max = max;
        meter.value = v;
        meter.setAttribute("aria-label", "转发数相对本页最高值");
        td.append(meter);
      }
      tr.append(td);
    }
    rows.append(tr);
  }
}
function exportData(ext) {
  const data = visible
    .filter((r) => !selected.size || selected.has(rowKey(r)))
    .map((r) => ({
      来源: mode === "demo" ? "虚构示例" : "视频号",
      博主: r.博主名称 || author.名称,
      博主编号: r.博主ID || author.id,
      作品ID: r.id,
      作品描述: r.描述,
      发布时间_北京: time(r.发布时间戳),
      时长秒: r.时长秒 ?? null,
      ...Object.fromEntries(metrics.map((k) => [k, value(r, k)])),
      播放量: null,
      收藏: value(r, "收藏"),
      下载时间_北京: time(r.下载时间),
      提交时间_北京: time(r.提交时间),
      归档时间_北京: time(r.归档时间),
      状态:
        mode === "live"
          ? r.已归档
            ? "已归档"
            : ""
          : state(r) === "文件缺失"
            ? "文件缺失"
            : r.状态 || "已归档",
      文件字节: r.字节数 ?? null,
      采集时间: r.采集时间 ?? null,
    }));
  if (!data.length) return;
  function quote(v) {
    let s = String(v ?? "");
    if (/^[\s\u0000-\u001f]*[=+@\-＝＋＠－]/.test(s) || /^\d{15,}$/.test(s))
      s = "'" + s;
    return '"' + s.replaceAll('"', '""') + '"';
  }
  const csv = ext === "csv";
  const content = csv
    ? "\ufeff" +
      [Object.keys(data[0]), ...data.map(Object.values)]
        .map((row) => row.map(quote).join(","))
        .join("\r\n")
    : JSON.stringify(data, null, 2);
  const a = el("a");
  a.href = URL.createObjectURL(
    new Blob([content], {
      type: csv ? "text/csv;charset=utf-8" : "application/json",
    }),
  );
  a.download =
    "朱雀AI-" +
    author.名称.replace(/[^\p{L}\d_-]/gu, "_").slice(0, 40) +
    "-" +
    Date.now() +
    "." +
    ext;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
function preview(r) {
  $("videoName").textContent = r.描述 || r.id;
  $("videoNote").textContent =
    "编号 " + r.id + " · " + (r.封面地址 ? "原始封面" : "未取得原封面");
  const player = $("player");
  player.poster = r.封面地址 || "";
  player.src = r.视频地址;
  player.onerror = () => {
    $("videoNote").textContent = "浏览器无法播放，请在文件夹中打开原片。";
  };
  $("preview").showModal();
}
$("dismiss").onclick = () => $("preview").close();
$("preview").onclose = () => {
  const v = $("player");
  v.onerror = null;
  v.pause();
  v.removeAttribute("src");
  v.load();
};
function formatSize(n) {
  if (!n) return "";
  return n >= 1048576
    ? (n / 1048576).toFixed(1) + " MB"
    : Math.ceil(n / 1024) + " KB";
}
function thumb(r) {
  const wrap = el("div");
  wrap.className = "cover";
  if (r.示例) {
    wrap.classList.add("poster" + r.示例);
    wrap.append(
      el("b", ["午市", "雨天", "菜单", "熟客", "带人", "外卖"][r.示例 - 1]),
      el("span", "小店观察"),
    );
  } else if (r.封面地址) {
    const img = el("img");
    img.alt = "原封面";
    img.loading = "lazy";
    img.src = r.封面地址;
    img.onerror = () => wrap.replaceChildren("无封面");
    wrap.append(img);
  } else wrap.textContent = "无封面";
  return wrap;
}
function resultRow(r) {
  const tr = el("tr"),
    key = rowKey(r),
    cell = el("td"),
    box = el("input");
  box.type = "checkbox";
  box.checked = selected.has(key);
  box.setAttribute("aria-label", "选择 " + (r.描述 || r.id));
  tr.className = "task";
  tr.classList.toggle("picked", box.checked);
  box.onchange = () => {
    if (box.checked) selected.add(key);
    else selected.delete(key);
    tr.classList.toggle("picked", box.checked);
    controls();
  };
  tr.onclick = (e) => {
    if (
      !e.target.closest("button,input,details,summary") &&
      !window.getSelection().toString()
    )
      box.click();
  };
  cell.append(box);
  const work = el("td"),
    body = el("div"),
    text = el("div"),
    title = el("div", r.描述 || r.id);
  body.className = "work";
  text.className = "detail";
  title.className = "title";
  title.title = (r.描述 || "无描述") + " · " + r.id;
  const meta = el("div");
  meta.className = "meta";
  const status = el(
    "span",
    (r.状态 || state(r)) +
      (r.状态 === "下载中" && r.进度 != null
        ? " " + Math.round(r.进度) + "%"
        : ""),
  );
  status.className =
    state(r) === "已完成" ? "done" : state(r) === "失败" ? "failed" : "";
  if (r.状态 === "已归档" && r.已归档 === false) {
    status.textContent = "文件缺失";
    status.className = "failed";
  }
  meta.append(status);
  const extras = [
    r.博主名称,
    formatSize(r.字节数),
    r.时长秒 ? duration(r.时长秒) : "",
    r.封面状态 && r.封面状态 !== "已归档" ? "封面 · " + r.封面状态 : "",
  ].filter(Boolean);
  if (extras.length) meta.append(" · " + extras.join(" · "));
  const stats = el("div");
  stats.className = "stats";
  for (const k of [...metrics, "收藏"]) {
    const pair = el("span", k + " ");
    const v = metricNode(r, k);
    pair.title = v.title;
    pair.append(v);
    stats.append(pair);
  }
  text.append(title, meta, stats);
  if (r.说明) text.append(el("small", r.说明));
  if (r.错误) {
    const error = el("small", r.错误);
    error.className = "failed";
    text.append(error);
  }
  body.append(thumb(r), text);
  work.append(body);
  const dates = el("td", time(r.发布时间戳) || "未采集");
  const date = r.下载时间
    ? "下载 " + time(r.下载时间)
    : r.提交时间
      ? "提交 " + time(r.提交时间)
      : r.归档时间
        ? "归档 " + time(r.归档时间)
        : "下载时间未知";
  dates.append(el("small", date));
  dates.title =
    "作品发布时间（北京时间） · " +
    date +
    " · 采集 " +
    (time(r.采集时间) || "未采集");
  const ops = el("td"),
    actions = el("div");
  actions.className = "ops";
  function add(label, op) {
    actions.append(
      button(label, async () => {
        if (op === "cancel" && !confirm("停止本条归档？已有文件会保留。"))
          return;
        await control(r, op);
        await jobs(false, true);
      }),
    );
  }
  if (r.视频地址) {
    actions.append(
      button("预览", () => preview(r)),
      button("定位", () =>
        api("reveal", { author: r.博主ID || author.id, day: r.日期, id: r.id }),
      ),
    );
  }
  if (mode === "jobs") {
    if (r.状态 === "下载中") add("暂停", "pause");
    if (r.状态 === "暂停") add("继续", "resume");
    if (state(r) === "失败") add("重试", "retry");
    if (["待提交", "下载中", "暂停"].includes(r.状态)) add("取消", "cancel");
    if (finished(r)) {
      const remove = button("×", () => hideRecords([r]));
      remove.title = "清除此条记录，可恢复";
      remove.setAttribute("aria-label", "清除此条记录");
      actions.append(remove);
    }
  }
  if (!actions.children.length)
    actions.append(el("small", r.示例 ? "示例" : "—"));
  ops.append(actions);
  tr.append(cell, work, dates, ops);
  return tr;
}
function renderResults() {
  const last = Math.max(1, Math.ceil(visible.length / pageSize));
  number = Math.min(number, last);
  const rows = $("rows");
  rows.replaceChildren(...currentRows().map(resultRow));
  if (!visible.length) {
    const tr = el("tr"),
      td = el(
        "td",
        filter === "全部" ? "暂无记录" : "暂无「" + filter + "」记录",
      );
    td.colSpan = 4;
    td.className = "empty";
    tr.append(td);
    rows.append(tr);
  }
  const pager = $("pager");
  pager.append(
    el(
      "small",
      "第 " +
        (visible.length ? (number - 1) * pageSize + 1 : 0) +
        "–" +
        Math.min(visible.length, number * pageSize) +
        " 条，共 " +
        visible.length +
        " 条",
    ),
  );
  if (last === 1) return;
  function link(label, to) {
    const btn = button(label, () => {
      number = to;
      render();
      $("data").scrollIntoView();
    });
    btn.disabled = to < 1 || to > last;
    btn.classList.toggle("current", number === to);
    pager.append(btn);
  }
  link("上一页", number - 1);
  let previous = 0;
  for (let i = 1; i <= last; i++) {
    if (i !== 1 && i !== last && Math.abs(i - number) > 1) continue;
    if (previous && i > previous + 1) pager.append("…");
    link(i, i);
    previous = i;
  }
  link("下一页", number + 1);
}
async function jobs(open = false, force = false) {
  const seq = ++revision;
  polling = true;
  try {
    const data = await api("jobs");
    if (seq !== revision || (!open && page !== "jobs")) return;
    const signature = JSON.stringify(data);
    if (!open && !force && signature === jobKey) return;
    const records = data.任务.flatMap((j) =>
      j.条目.map((item) => ({
        ...item,
        job: j.id,
        博主ID: j.博主ID,
        博主名称: j.博主名称,
        提交时间: item.提交时间 || j.创建时间,
      })),
    );
    $("active").textContent = records.filter((r) => !finished(r)).length || "";
    const next = { 作品: records, 提示: data.提示 };
    if (open) {
      $("sort").value = "downloaded";
      setData({ 名称: "下载结果" }, next, "jobs");
    } else {
      list = next;
      render();
    }
    jobKey = signature;
  } finally {
    if (seq === revision) polling = false;
  }
}
let revision = 0;
const control = (r, op) =>
  api("control", { job: r.job, ids: [r.id], action: op });
async function batch(op) {
  const items = chosenRows().filter(
    (r) => r.状态 === (op === "pause" ? "下载中" : "暂停"),
  );
  if (
    !items.length ||
    !confirm(
      (op === "pause" ? "暂停" : "继续") +
        "当前范围内的 " +
        items.length +
        " 条任务？",
    )
  )
    return;
  const errors = [];
  for (const r of items) {
    try {
      await control(r, op);
    } catch (err) {
      errors.push(err.message);
    }
  }
  await jobs(false, true);
  if (errors.length) throw Error(errors.length + " 条未成功。" + errors[0]);
}
function saveHidden(next) {
  try {
    localStorage.setItem(hiddenKey, JSON.stringify([...next]));
  } catch {
    throw Error("浏览器未能保存记录，请检查本机存储权限。");
  }
  hiddenRows = next;
  resetSelection();
  render();
}
function hideRecords(items) {
  const keys = items.filter(finished).map(rowKey);
  if (
    keys.length &&
    confirm(
      "从本浏览器隐藏 " +
        keys.length +
        " 条已结束记录？文件和数据会保留，可点「恢复记录」找回。",
    )
  )
    saveHidden(new Set([...hiddenRows, ...keys]));
}
async function refresh() {
  if (mode === "jobs") return jobs(false, true);
  if (mode === "local") {
    list = await api("catalog", { author: author.id });
    render();
  }
}
$("refresh").onclick = action(refresh);
$("pause").onclick = action(() => batch("pause"));
$("resume").onclick = action(() => batch("resume"));
$("hide").onclick = action(() => hideRecords(chosenRows()));
$("restore").onclick = action(() => {
  filter = "全部";
  saveHidden(new Set());
});
$("browse").onclick = action(() => {
  mode = "";
  show("start");
  $("query").focus();
});
$("tasks").onclick = action(() => {
  return jobs(true);
});
$("folder").onclick = action(() => api("folder"));
$("form").onsubmit = action(() => search($("query").value.trim()));
$("check").onclick = $("status").onclick = action(check);
$("guide").onclick = () => $("help").showModal();
$("close").onclick = () => $("help").close();
$("more").onclick = action(() => load(author, true));
$("reload").onclick = action(() => load(author));
$("all").onchange = () => {
  selected = new Set($("all").checked ? visible.map((r) => r.id) : []);
  render();
};
$("sort").onchange = () => {
  number = 1;
  render();
};
$("pageAll").onchange = () => {
  for (const r of currentRows())
    if ($("pageAll").checked) selected.add(rowKey(r));
    else selected.delete(rowKey(r));
  render();
};
$("clear").onclick = () => {
  selected.clear();
  render();
};
$("csv").onclick = () => exportData("csv");
$("json").onclick = () => exportData("json");
$("download").onclick = action(async () => {
  const ids = visible
    .filter((r) => selected.has(r.id) && !r.已归档)
    .map((r) => r.id);
  if (
    !ids.length ||
    !confirm("确认已获授权，下载并归档这 " + ids.length + " 条作品？")
  )
    return;
  await api("submit", { inventory: list.清单ID, ids });
  await jobs(true);
});
$("demo").onclick = action(() => {
  const now = "2026-09-18T12:30:00+08:00";
  const examples = [
    ["一间只有十二个座位的店，怎么安排午高峰？", 84, 1386, 452, 98, 326],
    ["下雨天，门口那把伞能多留住几位客人？", 58, 862, 215, 67, 148],
    ["把菜单从四页减到一页之后", 105, 3640, 961, 231, 812],
    ["老客人为什么每周三都来？", 72, 972, 381, 57, 219],
    ["店里最忙的两小时，我让新同事只做一件事", 97, 2178, 892, 126, 612],
    ["第一笔外卖订单，算完还剩多少钱？", 119, 1584, 650, 133, 488],
  ];
  setData(
    { 名称: "巷口小店观察", id: "demo" },
    {
      采集时间: now,
      作品: examples.map(([描述, 时长秒, 喜欢, 赞, 评论, 转发], i) => ({
        id: "9000000000000000000" + i,
        描述,
        状态: "已归档",
        示例: i + 1,
        下载时间: Date.parse(now) / 1000 - 120 * i - 200,
        字节数: (i + 3) * 765432,
        时长秒,
        发布时间戳: Date.parse(now) / 1000 - 86400 * (i + 1),
        采集时间: now,
        指标: { 喜欢, "点赞／推荐": 赞, 评论, 转发 },
      })),
    },
    "demo",
  );
});
show("start");
// 启动探测只读状态。慢响应不应阻止用户先打开本地下载结果。
check().catch(() => {
  $("status").textContent = "连接检查失败，点此重试";
});
if (!offline)
  setInterval(() => {
    if (
      !busy &&
      !polling &&
      page === "jobs" &&
      !document.hidden &&
      !$("preview").open &&
      list.作品.some((r) => !finished(r))
    )
      jobs().catch(
        () => ($("msg").textContent = "无法更新任务，请检查本机服务。"),
      );
  }, 3000);
