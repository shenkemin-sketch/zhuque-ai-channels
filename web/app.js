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
const time = (t) =>
  t
    ? new Date(t * 1000 + 28800000).toISOString().slice(0, 16).replace("T", " ")
    : "";
const duration = (t) =>
  t
    ? Math.floor(t / 60) + ":" + String(Math.floor(t) % 60).padStart(2, "0")
    : "—";
function value(r, k) {
  const v = r.指标[k];
  if (metrics.slice(0, 2).includes(k) && [100001, 100002].includes(v))
    return "10万+";
  return v;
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
  for (const id of ["start", "data", "jobs"]) $(id).hidden = next !== id;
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
  $("location").textContent = info.目录 || "";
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
  if (page === "data") controls();
}
function setData(a, data, type) {
  author = a;
  list = data;
  mode = type;
  selected.clear();
  show("data");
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
function controls() {
  const n = selected.size;
  $("chosen").textContent = n
    ? "已选 " + n + " 条"
    : "导出全部 " + visible.length + " 条";
  $("all").checked = n > 0 && n === visible.length;
  $("all").indeterminate = n > 0 && n < visible.length;
  $("csv").disabled = $("json").disabled = !visible.length;
  const pending = visible.filter((r) => selected.has(r.id) && !r.已归档).length;
  $("download").hidden = mode !== "live";
  $("download").disabled = !pending || pending > 200 || !info.媒体核验;
  $("download").textContent = pending
    ? "下载并归档 " + pending + " 条"
    : "下载并归档";
  $("hint").textContent =
    mode === "demo"
      ? "示例数据为虚构。可试用排序、勾选和导出，不会创建真实下载。"
      : mode === "local"
        ? "本地归档快照。点击「读取最新作品」重新查询。"
        : !info.媒体核验
          ? "未发现 ffprobe。导出可用，下载归档需先安装 FFmpeg 并重启。"
          : pending > 200
            ? "请分批勾选，每次最多下载 200 条。"
            : "只下载你有权保存的作品。已归档视频自动跳过。";
}
function render() {
  $("name").textContent = author.名称;
  $("kind").textContent = { demo: "示例", live: "视频号", local: "本地资料" }[
    mode
  ];
  $("reload").hidden = mode === "demo";
  $("more").hidden = !list.还有更多;
  const key = $("sort").value;
  visible = [...list.作品].sort((a, b) =>
    key
      ? (b.指标[key] ?? -1) - (a.指标[key] ?? -1)
      : (b.发布时间戳 || 0) - (a.发布时间戳 || 0),
  );
  $("count").textContent =
    "已读取 " +
    visible.length +
    " 条作品" +
    (list.还有更多 ? " · 还有下一页" : "") +
    "　" +
    (list.采集时间
      ? "采集于 " + list.采集时间.slice(0, 19).replace("T", " ")
      : "");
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
      const td = el("td", v?.toLocaleString("zh-CN") ?? "—");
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
  controls();
}
function exportData(ext) {
  const data = visible
    .filter((r) => !selected.size || selected.has(r.id))
    .map((r) => ({
      来源: mode === "demo" ? "虚构示例" : "视频号",
      博主: author.名称,
      博主编号: author.id,
      作品ID: r.id,
      作品描述: r.描述,
      发布时间_北京: time(r.发布时间戳),
      时长秒: r.时长秒,
      ...Object.fromEntries(metrics.map((k) => [k, value(r, k)])),
      播放量: null,
      收藏: null,
      采集时间: r.采集时间,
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
async function jobs() {
  const data = await api("jobs");
  const holder = $("progress");
  let active = 0;
  const nodes = [];
  for (const job of data.任务) {
    nodes.push(
      el(
        "h2",
        job.博主名称 + " · " + job.创建时间.slice(0, 19).replace("T", " "),
      ),
    );
    for (const item of job.条目) {
      const s = item.状态;
      if (
        ["待提交", "提交中", "下载中", "归档中", "待下载", "暂停"].includes(s)
      )
        active++;
      const row = el("div"),
        label = el("div", item.描述 || item.id);
      row.className = "task";
      label.append(
        el(
          "small",
          item.错误 || (s === "已归档" ? "封面 · " + item.封面状态 : ""),
        ),
      );
      row.append(
        label,
        el(
          "span",
          s +
            (s === "下载中" && item.进度 != null
              ? " " + Math.round(item.进度) + "%"
              : ""),
        ),
      );
      function add(title, op) {
        row.append(
          button(title, async () => {
            if (op === "cancel" && !confirm("停止本条归档？已有文件将保留。"))
              return;
            await api("control", { job: job.id, ids: [item.id], action: op });
            await jobs();
          }),
        );
      }
      if (s === "下载中") add("暂停", "pause");
      if (s === "暂停") add("继续", "resume");
      if (s.endsWith("失败")) add("重试", "retry");
      if (["待提交", "下载中", "暂停"].includes(s)) add("取消", "cancel");
      nodes.push(row);
    }
  }
  $("active").textContent = active || "";
  if (page === "jobs")
    holder.replaceChildren(
      ...(nodes.length
        ? nodes
        : [el("p", "暂无任务。勾选作品后选择「下载并归档」。")]),
    );
}
$("browse").onclick = action(() => {
  mode = "";
  show("start");
  $("query").focus();
});
$("tasks").onclick = action(() => {
  show("jobs");
  return jobs();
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
$("sort").onchange = render;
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
  show("jobs");
  await jobs();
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
action(check)();
if (!offline)
  setInterval(() => {
    if (!busy && page === "jobs" && !document.hidden)
      jobs().catch(
        () => ($("msg").textContent = "无法更新任务，请检查本机服务。"),
      );
  }, 3000);
