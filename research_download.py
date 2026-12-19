"""视频号下载桥接：冻结选片、持久任务、完成后校验并按博主/内容ID归档。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import research

API = "http://127.0.0.1:2022"
CST = timezone(timedelta(hours=8))


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("本机下载器不应重定向请求")


def now() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def atomic_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        temp.chmod(0o600)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def safe_error(error) -> str:
    message = str(error)
    if isinstance(error, (URLError, ConnectionError)):
        return "下载器暂未连接，请启动下载连接后重试"
    if re.search(
        "no session|not connected|timeout|无.*连接|not available", message, re.I
    ):
        return "微信视频号连接已失效，请在这台电脑微信中重新打开视频号页面后重试"
    return re.sub(r"https?://\S+", "[媒体地址]", message)[:240]


def upstream(path: str, body=None, timeout=20):
    request = Request(
        API + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    try:
        with build_opener(ProxyHandler({}), LocalOnly()).open(
            request, timeout=timeout
        ) as response:
            data = json.load(response)
    except HTTPError as exc:
        try:
            result = json.loads(exc.read(50000))
            raise ValueError(
                safe_error(
                    result.get("msg") or result.get("error") or "下载器接口未返回结果"
                )
            ) from None
        except json.JSONDecodeError:
            raise ValueError("下载器接口未返回有效结果") from None
    if not isinstance(data, dict):
        raise ValueError("下载器响应格式不匹配")
    if data.get("code", 0) != 0:
        raise ValueError(safe_error(data.get("msg") or "下载器接口返回错误"))
    result = data.get("data", data)
    if isinstance(result, str):
        result = json.loads(result)
    if isinstance(result, dict) and "errCode" in result:
        if result["errCode"]:
            raise ValueError(safe_error(result.get("errMsg") or "微信查询失败"))
        result = result.get("data", {})
    if isinstance(result, dict):
        base = result.get("BaseResponse") or result.get("baseResponse") or {}
        if base.get("ret", 0):
            raise ValueError("微信查询未通过，请重新打开视频号页面后重试")
    if not isinstance(result, dict):
        raise ValueError("下载器响应格式不匹配")
    return result


def public_feed(obj: dict, archived: set[str], captured: str) -> dict:
    cid = str(obj.get("id", ""))
    desc = obj.get("objectDesc") or {}
    media = (desc.get("media") or [{}])[0]
    return {
        "id": cid,
        "描述": desc.get("description") or "",
        "发布时间戳": obj.get("createtime"),
        "时长秒": media.get("videoPlayLen") or None,
        "已归档": cid in archived,
        "指标": {
            "喜欢": obj.get("likeCount"),
            "点赞／推荐": obj.get("favCount"),
            "评论": obj.get("commentCount"),
            "转发": obj.get("forwardCount"),
            "播放量": None,
            "收藏": None,
        },
        "采集时间": captured,
    }


def validate_image_url(url: str) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
        or not any(
            host == d or host.endswith("." + d)
            for d in ["qq.com", "qpic.cn", "qlogo.cn"]
        )
    ):
        raise ValueError("平台封面地址不在支持的来源内")


class ImageRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_image_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def probe(path: Path) -> dict:
    command = shutil.which("ffprobe")
    if not command:
        raise ValueError("本机缺少ffprobe，不能把未经媒体核验的文件标记为已归档")
    response = subprocess.run(
        [
            command,
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=90,
    )
    if response.returncode:
        raise ValueError("下载文件无法通过媒体核验，已保留下载记录")
    data = json.loads(response.stdout)
    video = next(
        (s for s in data.get("streams", []) if s.get("codec_type") == "video"), None
    )
    if not video or float(data.get("format", {}).get("duration", 0)) <= 0:
        raise ValueError("下载文件缺少有效视频轨道或时长")
    return {
        "时长秒": float(data["format"]["duration"]),
        "宽": video.get("width"),
        "高": video.get("height"),
        "音频轨道": sum(s.get("codec_type") == "audio" for s in data["streams"]),
    }


class Manager:
    def __init__(self, project: Path, *, worker=True):
        self.project = project.resolve()
        self.state_dir = self.project / "使用记录/博主下载"
        self.lock = threading.RLock()
        self.candidates, self.inventories = {}, {}
        self.stopped = threading.Event()
        self.recover_submissions()
        if worker:
            threading.Thread(
                target=self.watch, name="blogger-archive", daemon=True
            ).start()

    def job_path(self, jid: str) -> Path:
        if not re.fullmatch(r"download-[a-f0-9]{32}", jid):
            raise ValueError("下载任务ID无效")
        return self.state_dir / "任务" / (jid + ".json")

    def load_job(self, jid: str) -> dict:
        result = research.read_json(self.job_path(jid), None)
        if not result:
            raise ValueError("没有这个下载任务")
        return result

    def recover_submissions(self):
        for path in (self.state_dir / "任务").glob("download-*.json"):
            job = research.read_json(path)
            changed = False
            for item in job["条目"]:
                if item["状态"] not in ["待提交", "提交中"]:
                    continue
                item.update(
                    {
                        "状态": "下载失败",
                        "错误": "上次提交中断。请先在下载器核对是否已有任务，再决定是否重试。",
                    }
                )
                changed = True
            if changed:
                atomic_json(path, job)

    def jobs(self) -> dict:
        with self.lock:
            jobs = [
                research.read_json(p)
                for p in (self.state_dir / "任务").glob("download-*.json")
            ]
        return {"任务": sorted(jobs, key=lambda j: j["创建时间"], reverse=True)}

    def service(self) -> dict:
        running = connected = native = False
        try:
            status = upstream("/api/status", timeout=2)
            running = bool((status.get("api") or {}).get("listening"))
            native = running and bool(
                re.fullmatch(
                    r"v?[0-9]{6}-zhuque-[0-9]+[.][0-9]+[.][0-9]+",
                    str(status.get("version", "")),
                )
            )
            if running:
                connected = bool(
                    upstream("/api/channels/status", timeout=2).get("available")
                )
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        return {
            "运行中": running,
            "朱雀下载页": API + "/download" if native else "",
            "微信已连接": connected,
            "媒体核验": bool(shutil.which("ffprobe")),
        }

    def search(self, body: dict) -> dict:
        query = str(body.get("query", "")).strip()
        if not 1 <= len(query) <= 80:
            raise ValueError("请输入1至80字的博主名称")
        state = self.service()
        if not state["微信已连接"]:
            raise ValueError(
                "请在电脑微信中打开视频号页面后重试"
                if state.get("运行中")
                else "请先在本机启动 ltaoo 下载器，再打开电脑微信的视频号页面。"
            )
        result = upstream(
            "/api/channels/contact/search?"
            + urlencode({"keyword": query, "next_marker": str(body.get("marker", ""))})
        )
        rows = []
        with self.lock:
            for item in result.get("infoList", []):
                contact = item.get("contact") or {}
                if not contact.get("username"):
                    continue
                token = uuid.uuid4().hex
                self.candidates[token] = contact
                rows.append(
                    {
                        "候选ID": token,
                        "名称": contact.get("nickname") or "未命名博主",
                        "简介": contact.get("signature") or "",
                    }
                )
            if len(self.candidates) > 500:
                self.candidates = {
                    k: self.candidates[k] for k in list(self.candidates)[-250:]
                }
        return {
            "博主": rows,
            "下一页": result.get("lastBuff") if result.get("continueFlag") else None,
        }

    def register(self, body: dict) -> dict:
        contact = self.candidates.get(str(body.get("candidate", "")))
        if not contact:
            raise ValueError("博主候选已失效，请重新搜索")
        username = str(contact["username"])
        name = str(contact.get("nickname") or "未命名博主")[:80]
        digest = hashlib.sha256(username.encode()).hexdigest()
        with self.lock:
            index = research.read_json(
                self.project / research.AUTHOR_INDEX, {"博主": []}
            )
            old = next((x for x in index["博主"] if x.get("用户名") == username), None)
            if old:
                return {"博主": {k: old[k] for k in ["id", "名称", "平台"]}}
            aid = "wx-" + digest[:16]
            leaf = (
                re.sub(r'[\x00-\x1f/\\:*?"<>|]', "_", name).strip(" .") or "未命名博主"
            )
            directory = str(research.AUTHOR_ROOT / (leaf[:44] + "--" + digest[:16]))
            record = {
                "id": aid,
                "名称": name,
                "平台": "视频号",
                "用户名": username,
                "目录": directory,
                "登记时间": now(),
            }
            index["博主"] = [x for x in index["博主"] if x.get("id") != aid] + [record]
            atomic_json(self.project / research.AUTHOR_INDEX, index)
        return {"博主": {k: record[k] for k in ["id", "名称", "平台"]}}

    def account(self, aid: str) -> dict:
        info = dict(research.author_info(self.project, aid))
        if not info.get("用户名"):
            raise ValueError("请先搜索并选择这位博主，建立视频号来源关联")
        return info

    def inventory(self, body: dict) -> dict:
        aid = str(body.get("author", ""))
        info = self.account(aid)
        if not self.service()["微信已连接"]:
            raise ValueError("微信视频号尚未连接，请先打开一个视频号页面")
        token = str(body.get("inventory", ""))
        if token:
            inv = self.inventories.get(token)
            if not inv or inv["author"] != aid:
                raise ValueError("选片清单已失效，请重新读取博主视频")
            marker = inv.get("marker")
            if not marker:
                return self.public_inventory(token)
        else:
            token = uuid.uuid4().hex
            inv = {
                "author": aid,
                "objects": {},
                "summaries": {},
                "marker": "",
                "seen_markers": [],
                "captured": now(),
                "complete": False,
            }
            self.inventories[token] = inv
            while len(self.inventories) > 12:
                self.inventories.pop(next(iter(self.inventories)))
        result = upstream(
            "/api/channels/contact/feed/list?"
            + urlencode(
                {
                    "username": info["用户名"],
                    "next_marker": marker if body.get("inventory") else "",
                }
            )
        )
        contact = result.get("contact") or {}
        if contact.get("username") and contact["username"] != info["用户名"]:
            raise ValueError("上游返回的博主与所选博主不一致，未创建下载任务")
        archived = {
            x["id"]
            for x in research.catalog(self.project, aid)["作品"]
            if any(v["存在"] for v in x["视频"])
        }
        for obj in result.get("object", []):
            cid = str(obj.get("id", ""))
            desc = obj.get("objectDesc") or {}
            if not re.fullmatch(r"[0-9]{1,25}", cid) or desc.get("mediaType") != 4:
                continue
            owner = (obj.get("contact") or {}).get("username")
            if owner and owner != info["用户名"]:
                continue
            inv["objects"][cid] = obj
            inv["summaries"][cid] = public_feed(obj, archived, now())
        next_marker = result.get("lastBuffer") or result.get("lastBuff") or ""
        continuing = bool(result.get("continueFlag"))
        if continuing and (not next_marker or next_marker in inv["seen_markers"]):
            raise ValueError("平台分页未向前推进，请保留已有选片清单后重试")
        inv["marker"] = next_marker if continuing else ""
        inv["complete"] = not continuing
        if next_marker:
            inv["seen_markers"].append(next_marker)
        return self.public_inventory(token)

    def public_inventory(self, token: str) -> dict:
        inv = self.inventories[token]
        return {
            "清单ID": token,
            "博主ID": inv["author"],
            "作品": list(inv["summaries"].values()),
            "还有更多": bool(inv["marker"]),
            "遍历完成": inv["complete"],
            "采集时间": inv["captured"],
        }

    def submit(self, body: dict) -> dict:
        inv = self.inventories.get(str(body.get("inventory", "")))
        ids = body.get("ids")
        if (
            not inv
            or not isinstance(ids, list)
            or not ids
            or len(ids) > 200
            or not all(isinstance(x, str) and x in inv["objects"] for x in ids)
        ):
            raise ValueError("请选择当前清单中的1至200条视频")
        if len(ids) != len(set(ids)):
            raise ValueError("选片清单存在重复作品")
        aid = inv["author"]
        info = self.account(aid)
        with self.lock:
            # 重复点击复用同一个批次，未归档任务不重复提交。
            for old in self.jobs()["任务"]:
                if old.get("清单ID") == body["inventory"] and sorted(
                    x["id"] for x in old["条目"]
                ) == sorted(ids):
                    return {"任务": old, "复用": True}
            active = {
                x["id"]
                for j in self.jobs()["任务"]
                if j["博主ID"] == aid
                for x in j["条目"]
                if x["状态"]
                not in ["已归档", "已取消", "已跳过", "下载失败", "归档失败"]
            }
            if active.intersection(ids):
                raise ValueError("所选视频已有未结束的下载任务，请先查看原任务")
            existing = {
                x["id"]
                for x in research.catalog(self.project, aid)["作品"]
                if any(v["存在"] for v in x["视频"])
            }
            jid = "download-" + uuid.uuid4().hex
            job = {
                "id": jid,
                "清单ID": body["inventory"],
                "博主ID": aid,
                "博主名称": info["名称"],
                "创建时间": now(),
                "条目": [],
            }
            for cid in ids:
                summary = inv["summaries"][cid]
                item = {
                    "id": cid,
                    "描述": summary["描述"],
                    "发布时间戳": summary["发布时间戳"],
                    "时长秒": summary["时长秒"],
                    "指标": summary["指标"],
                    "采集时间": summary["采集时间"],
                    "状态": "已归档" if cid in existing else "待提交",
                    "进度": 100 if cid in existing else None,
                    "任务ID": None,
                    "错误": "",
                    "封面状态": "已有归档" if cid in existing else "待归档",
                }
                if cid in existing:
                    item["复用"] = True
                job["条目"].append(item)
            atomic_json(self.job_path(jid), job)
        threading.Thread(
            target=self.create_selected, args=(jid, dict(inv["objects"])), daemon=True
        ).start()
        return {"任务": job, "复用": False}

    def create_selected(self, jid: str, objects: dict):
        ids = [x["id"] for x in self.load_job(jid)["条目"]]
        for cid in ids:
            with self.lock:
                job = self.load_job(jid)
                item = next(x for x in job["条目"] if x["id"] == cid)
                if item["状态"] != "待提交":
                    continue
                item["状态"] = "提交中"
                atomic_json(self.job_path(jid), job)
            try:
                stage = self.state_dir / "下载中" / jid / cid
                stage.mkdir(parents=True, exist_ok=True)
                response = upstream(
                    "/api/v1/download_task/create",
                    {
                        "objects": [
                            {
                                "platform": "wxchannels",
                                "content": objects[cid],
                                "download_dir": str(stage),
                                "filename": cid,
                                "auto_start": True,
                                "config": {"existing_action": "skip"},
                            }
                        ]
                    },
                )
                result = (response.get("tasks") or [{}])[0]
                if result.get("code", 0) != 0:
                    raise ValueError(
                        safe_error(result.get("msg") or "创建下载任务失败")
                    )
                data = result.get("data") or {}
                tid = data.get("id")
                # 即使返回成功和任务号，skip 也只是在描述上游原有任务。
                if data.get("skipped") is True or data.get("action") == "skip":
                    updates = {
                        "状态": "已跳过",
                        "任务ID": None,
                        "进度": None,
                        "封面状态": "",
                        "说明": "原下载器已有该作品的任务。请在原下载器核对，本次未新建下载或归档。",
                    }
                elif type(tid) is not int or tid <= 0:
                    raise ValueError("下载器未返回有效任务ID")
                else:
                    updates = {"任务ID": tid, "状态": "下载中", "进度": 0}
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                updates = {"状态": "下载失败", "错误": safe_error(exc)}
            with self.lock:
                job = self.load_job(jid)
                item = next(x for x in job["条目"] if x["id"] == cid)
                item.update(updates)
                atomic_json(self.job_path(jid), job)

    def control(self, body: dict) -> dict:
        resubmit = None
        with self.lock:
            job = self.load_job(str(body.get("job", "")))
            action = body.get("action")
            if action not in ["pause", "resume", "retry", "cancel"]:
                raise ValueError("任务操作无效")
            selected = body.get("ids")
            if (
                not isinstance(selected, list)
                or not selected
                or not all(isinstance(x, str) for x in selected)
            ):
                raise ValueError("请选择要操作的视频")
            if not set(selected) <= set(x["id"] for x in job["条目"]):
                raise ValueError("视频不属于当前下载批次")
            for item in job["条目"]:
                if item["id"] not in selected or item["状态"] == "已归档":
                    continue
                if item["状态"] == "已跳过":
                    raise ValueError("已跳过的记录没有本批次可操作的下载任务")
                tid = item.get("任务ID")
                if item["状态"] == "提交中":
                    raise ValueError("本条正在提交，请等下载器返回任务ID后再操作")
                if item["状态"] == "归档中":
                    raise ValueError("正在校验归档文件，请等待本条归档结束")
                if tid:
                    detail = upstream(
                        "/api/v1/download_task/detail?" + urlencode({"id": tid})
                    )
                    self.verify_source(job, item, detail)
                if action == "cancel":
                    if tid and detail.get("status") not in (3, 5, 6, 7):
                        self.task_action("pause", tid)
                    item["状态"] = "已取消"
                elif action == "retry" and item["状态"] == "归档失败":
                    item.update({"状态": "归档中", "错误": ""})
                elif action == "retry" and not tid:
                    inv = self.inventories.get(job["清单ID"])
                    if not inv or item["id"] not in inv["objects"]:
                        raise ValueError(
                            "选片来源已失效，请重新读取这位博主的视频并勾选；已有下载记录会按作品ID复用"
                        )
                    item.update({"状态": "待提交", "错误": ""})
                    resubmit = dict(inv["objects"])
                elif tid:
                    route = {"pause": "pause", "resume": "resume", "retry": "retry"}[
                        action
                    ]
                    self.task_action(route, tid)
                    item.update(
                        {"状态": "暂停" if action == "pause" else "下载中", "错误": ""}
                    )
                else:
                    raise ValueError("任务尚未取得下载器ID，请重新读取清单后提交")
            atomic_json(self.job_path(job["id"]), job)
        if resubmit is not None:
            threading.Thread(
                target=self.create_selected, args=(job["id"], resubmit), daemon=True
            ).start()
        return {"任务": job}

    def task_action(self, action: str, tid: int):
        result = upstream("/api/v1/download_task/" + action, {"task_ids": [tid]})
        entries = result.get("results", [])
        if not entries or not all(x.get("success") for x in entries):
            raise ValueError(
                safe_error(
                    next(
                        (x.get("error") for x in entries if not x.get("success")),
                        "下载器未确认本次操作",
                    )
                )
            )

    def watch(self):
        while not self.stopped.wait(2):
            for job in self.jobs()["任务"]:
                for row in job["条目"]:
                    if row["状态"] not in ["下载中", "归档中", "待下载"] or not row.get(
                        "任务ID"
                    ):
                        continue
                    try:
                        detail = upstream(
                            "/api/v1/download_task/detail?"
                            + urlencode({"id": row["任务ID"]}),
                            timeout=5,
                        )
                        with self.lock:
                            current = self.load_job(job["id"])
                            item = next(
                                x for x in current["条目"] if x["id"] == row["id"]
                            )
                            if item["状态"] in ["已取消", "暂停", "已归档"]:
                                continue
                            status = detail.get("status")
                            item["进度"] = detail.get("progress")
                            if detail.get("created_at"):
                                item["下载时间"] = detail["created_at"]
                            if detail.get("size"):
                                item["字节数"] = detail["size"]
                            if status == 5:
                                item["状态"] = "归档中"
                            elif status in [6, 7]:
                                item.update(
                                    {
                                        "状态": "下载失败",
                                        "错误": safe_error(
                                            detail.get("error") or "下载器返回失败状态"
                                        ),
                                    }
                                )
                            elif status == 3:
                                item["状态"] = "暂停"
                            atomic_json(self.job_path(job["id"]), current)
                        if status == 5:
                            try:
                                self.archive(current, item, detail)
                                updates = {
                                    "状态": "已归档",
                                    "进度": 100,
                                    "错误": "",
                                    "归档时间": now(),
                                    "封面状态": item["封面状态"],
                                }
                            except (
                                OSError,
                                ValueError,
                                TypeError,
                                KeyError,
                                AttributeError,
                                subprocess.SubprocessError,
                            ) as exc:
                                updates = {"状态": "归档失败", "错误": safe_error(exc)}
                            with self.lock:
                                latest = self.load_job(job["id"])
                                target = next(
                                    x for x in latest["条目"] if x["id"] == row["id"]
                                )
                                target.update(updates)
                                atomic_json(self.job_path(job["id"]), latest)
                    except (OSError, ValueError, TypeError, KeyError, AttributeError):
                        # 离线不把任务误记为失败；相同任务ID会在服务恢复后继续核对。
                        continue

    def verify_source(self, job, item, detail):
        info = self.account(job["博主ID"])
        if detail.get("content_id") != "wxchannels:" + item["id"]:
            raise ValueError("下载器任务与作品编号不一致")
        accounts = (detail.get("content") or {}).get("accounts") or []
        if not any(x.get("external_id") == info["用户名"] for x in accounts):
            raise ValueError("无法核对任务对应的博主")
        return info

    def archive(self, job: dict, item: dict, detail: dict) -> None:
        if detail.get("status") != 5:
            raise ValueError("下载任务尚未完成")
        info = self.verify_source(job, item, detail)
        cid = item["id"]
        videos = [
            f
            for f in detail.get("files", [])
            if Path(f.get("name", "")).suffix.lower() == ".mp4" and f.get("exists")
        ]
        if not videos:
            raise ValueError("完成任务没有可归档的MP4，未用临时文件冒充完成")
        batch = self.project / info["目录"] / datetime.now(CST).strftime("%Y-%m-%d")
        batch.mkdir(parents=True, exist_ok=True)
        manifest = research.read_json(
            batch / "入库清单.json",
            {
                "版本": 1,
                "博主": info["名称"],
                "平台": "视频号",
                "批次": batch.name,
                "文件": [],
            },
        )
        entries = []
        if not re.fullmatch(r"[0-9]{1,25}", cid):
            raise ValueError("无效作品编号")
        for source in videos:
            path = Path(
                source.get("local_path") or source.get("file_path") or ""
            ).resolve()
            expected_dir = self.state_dir / "下载中" / job["id"] / cid
            if expected_dir.resolve() != expected_dir or not path.is_relative_to(
                expected_dir
            ):
                raise ValueError("下载器返回了范围外的文件，未读取")
            if (
                not path.is_file()
                or path.suffix.lower() != ".mp4"
                or path.stat().st_size <= 0
            ):
                raise ValueError("下载文件尚未完成")
            expected = source.get("size")
            if expected and path.stat().st_size != int(expected):
                raise ValueError("下载文件大小与资源记录不一致")
            technical = probe(path)
            with path.open("rb") as fh:
                digest = hashlib.file_digest(fh, "sha256").hexdigest()
            dest = batch / "原始视频" / (cid + ".mp4")
            dest.parent.mkdir(exist_ok=True)
            if dest.exists():
                with dest.open("rb") as fh:
                    same = hashlib.file_digest(fh, "sha256").hexdigest() == digest
                if not same:
                    dest = dest.with_name(cid + "-" + digest[:8] + ".mp4")
            if dest.exists():
                with dest.open("rb") as fh:
                    if hashlib.file_digest(fh, "sha256").hexdigest() != digest:
                        raise ValueError("目标文件名冲突，请核对已有文件")
            if not dest.exists():
                before = path.stat()
                temp = dest.with_name("." + dest.name + "." + uuid.uuid4().hex + ".tmp")
                try:
                    shutil.copyfile(path, temp)
                    with temp.open("rb") as fh:
                        if hashlib.file_digest(fh, "sha256").hexdigest() != digest:
                            raise ValueError("归档副本校验未通过")
                    after = path.stat()
                    if (before.st_size, before.st_mtime_ns) != (
                        after.st_size,
                        after.st_mtime_ns,
                    ):
                        raise ValueError("下载文件仍在变化，请稍后重试归档")
                    os.replace(temp, dest)
                finally:
                    temp.unlink(missing_ok=True)
            entries.append(
                {
                    "文件": str(dest.relative_to(batch)),
                    "类型": "视频",
                    "内容ID": cid,
                    "文件名文字": item["描述"],
                    "字节数": dest.stat().st_size,
                    "SHA256": digest,
                    "归档时间": now(),
                    "下载批次": job["id"],
                    "下载时间": detail.get("created_at") or item.get("下载时间"),
                    "提交时间": job.get("创建时间"),
                    "下载器任务ID": item["任务ID"],
                    **technical,
                }
            )
        existing = {x["文件"]: x for x in manifest["文件"]}
        existing.update({x["文件"]: x for x in entries})
        manifest["文件"] = list(existing.values())
        manifest["最近归档时间"] = now()
        atomic_json(batch / "入库清单.json", manifest)
        metric_file = batch / "作品互动数据/作品互动数据.json"
        metrics = research.read_json(
            metric_file, {"版本": 1, "博主": info["名称"], "作品": []}
        )
        m = item["指标"]
        record = {
            "内容ID": cid,
            "原始作品描述": item["描述"],
            "发布时间戳": item["发布时间戳"],
            "采集时间": item["采集时间"],
            "喜欢数": m["喜欢"],
            "点赞推荐数": m["点赞／推荐"],
            "评论数": m["评论"],
            "转发数": m["转发"],
            "已核验播放量": None,
            "已核验收藏数": None,
        }
        metrics["作品"] = [x for x in metrics["作品"] if str(x["内容ID"]) != cid] + [
            record
        ]
        metrics["采集结束时间"] = max(
            x["采集时间"] for x in metrics["作品"] if x.get("采集时间")
        )
        atomic_json(metric_file, metrics)
        item["封面状态"] = "未取得"
        cover_url = detail.get("cover_url")
        if cover_url:
            try:
                validate_image_url(cover_url)
                with build_opener(ProxyHandler({}), ImageRedirect()).open(
                    cover_url, timeout=15
                ) as response:
                    image = response.read(15_000_001)
                    image_type = (
                        response.headers.get("Content-Type", "").split(";")[0].strip()
                    )
                    extension = {
                        "image/jpeg": ".jpg",
                        "image/jpg": ".jpg",
                        "image/png": ".png",
                        "image/webp": ".webp",
                    }.get(image_type)
                    if len(image) > 15_000_000 or not extension:
                        raise ValueError("平台封面文件无效")
                cover = batch / "原始封面" / (cid + extension)
                cover.parent.mkdir(exist_ok=True)
                temp = cover.with_suffix(".image-tmp")
                temp.write_bytes(image)
                # 图片也由ffprobe核验，保留平台返回原始字节。
                command = shutil.which("ffprobe") or "ffprobe"
                checked = subprocess.run(
                    [
                        command,
                        "-v",
                        "error",
                        "-protocol_whitelist",
                        "file",
                        "-show_streams",
                        "-of",
                        "json",
                        str(temp),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if checked.returncode or not json.loads(checked.stdout).get("streams"):
                    temp.unlink(missing_ok=True)
                    raise ValueError("平台封面无法解码")
                if cover.exists() and cover.read_bytes() != image:
                    temp.unlink(missing_ok=True)
                    raise ValueError("已有封面不同，保留原封面等待核对")
                os.replace(temp, cover)
                covers = research.read_json(
                    batch / "视频封面对应清单.json",
                    {"版本": 1, "博主": info["名称"], "封面": []},
                )
                covers["封面"] = [
                    x for x in covers["封面"] if str(x["内容ID"]) != cid
                ] + [
                    {
                        "内容ID": cid,
                        "文件": str(cover.relative_to(batch)),
                        "来源": "平台原始封面",
                        "SHA256": hashlib.sha256(image).hexdigest(),
                    }
                ]
                atomic_json(batch / "视频封面对应清单.json", covers)
                item["封面状态"] = "已归档"
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                subprocess.SubprocessError,
            ):
                item["封面状态"] = "视频已归档，封面待补"
