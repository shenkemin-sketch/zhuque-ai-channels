"""只读取当前资料库的本地索引。视频号的长 ID 始终作为文本。"""

import json
import re
from pathlib import Path

AUTHOR_ROOT = Path("博主资料")
AUTHOR_INDEX = AUTHOR_ROOT / "博主索引.json"


def read_json(path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def authors(project):
    records = read_json(project / AUTHOR_INDEX, {}).get("博主", [])
    return {"博主": [{key: a[key] for key in ("id", "名称", "平台")} for a in records]}


def author_info(project, author):
    records = read_json(project / AUTHOR_INDEX, {}).get("博主", [])
    info = next((a for a in records if a["id"] == author), None)
    if (
        not info
        or (project / info["目录"]).resolve().parent
        != (project / AUTHOR_ROOT).resolve()
    ):
        raise ValueError("请重新选择博主")
    return info


def checked_file(project, folder, cid, raw, kind):
    """仅接受本程序写出的原视频和封面，拒绝跨作品路径与符号链接。"""
    if not re.fullmatch(r"[0-9]{1,25}", cid) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}", folder.name
    ):
        return None
    prefix, suffix = (
        ("原始视频", r"(?:-[a-f0-9]{8})?\.mp4")
        if kind == "video"
        else ("原始封面", r"\.(?:jpg|png|webp)")
    )
    rel = Path(raw)
    if rel.parent != Path(prefix) or not re.fullmatch(cid + suffix, rel.name):
        return None
    f = folder / rel
    if f.is_file() and f.resolve() == f and f.is_relative_to(project / AUTHOR_ROOT):
        return f
    return None


def media_path(project, author, day, cid, kind):
    if kind not in ("video", "cover") or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day
    ):
        raise ValueError("未知媒体")
    folder = project / author_info(project, author)["目录"] / day
    if folder.resolve() != folder:
        raise ValueError("目录无效")
    name, key = (
        ("入库清单.json", "文件")
        if kind == "video"
        else ("视频封面对应清单.json", "封面")
    )
    for row in reversed(read_json(folder / name, {}).get(key, [])):
        if row.get("内容ID") == cid:
            path = checked_file(project, folder, cid, row.get("文件", ""), kind)
            if path:
                return path
    raise ValueError("本地媒体已移动或未归档")


def catalog(project, author):
    base = project / author_info(project, author)["目录"]
    works = {}
    warnings = []

    def load(path, key):
        try:
            return read_json(path, {}).get(key, [])
        except (OSError, ValueError, AttributeError):
            warnings.append("无法读取" + path.name)
            return []

    for manifest in sorted(base.glob("*/入库清单.json")):
        folder = manifest.parent
        if folder.resolve() != folder:
            continue
        metrics = {
            m["内容ID"]: m
            for m in load(folder / "作品互动数据/作品互动数据.json", "作品")
        }
        covers = {
            m["内容ID"]: m["文件"]
            for m in load(folder / "视频封面对应清单.json", "封面")
        }
        for f in load(manifest, "文件"):
            cid = f["内容ID"]
            m = metrics.get(cid, {})
            video = checked_file(project, folder, cid, f["文件"], "video")
            row = works.setdefault(cid, {"id": cid, "视频": [], "已归档": False})
            row["视频"].append({"存在": bool(video)})
            if not video and row["已归档"]:
                continue
            url = f"/media/{author}/{folder.name}/{cid}/"
            cover = checked_file(project, folder, cid, covers.get(cid, ""), "cover")
            row.update(
                {
                    "描述": f["文件名文字"],
                    "发布时间戳": m.get("发布时间戳"),
                    "采集时间": m.get("采集时间"),
                    "时长秒": f.get("时长秒"),
                    "字节数": f.get("字节数"),
                    "归档时间": f.get("归档时间"),
                    "提交时间": f.get("提交时间"),
                    "下载时间": f.get("下载时间"),
                    "日期": folder.name,
                    "已归档": bool(video),
                    "视频地址": url + "video" if video else None,
                    "封面地址": url + "cover" if cover else None,
                    "指标": {
                        k: m.get(v)
                        for k, v in [
                            ("喜欢", "喜欢数"),
                            ("点赞／推荐", "点赞推荐数"),
                            ("转发", "转发数"),
                            ("评论", "评论数"),
                            ("播放量", "已核验播放量"),
                            ("收藏", "已核验收藏数"),
                        ]
                    },
                }
            )
    return {
        "作品": list(works.values()),
        "提示": list(dict.fromkeys(warnings)),
        "统计": {
            "作品": len(works),
            "视频文件": sum(len(r["视频"]) for r in works.values()),
        },
    }


def results(manager):
    """对旧任务也按博主和完整作品编号补齐归档信息，不更改任务原件。"""
    data = manager.jobs()
    catalogs = {}
    notes = set()
    for job in data["任务"]:
        author = job["博主ID"]
        if author not in catalogs:
            try:
                catalog_data = catalog(manager.project, author)
                catalogs[author] = {r["id"]: r for r in catalog_data["作品"]}
                notes.update(catalog_data["提示"])
            except (OSError, ValueError, KeyError, TypeError):
                catalogs[author] = {}
                notes.add("部分本地索引无法读取，已保留任务数据")
        for row in job["条目"]:
            item = catalogs[author].get(row["id"])
            row["提交时间"] = job["创建时间"]
            if item and row["状态"] == "已归档":
                for k in (
                    "日期",
                    "时长秒",
                    "字节数",
                    "视频地址",
                    "封面地址",
                    "已归档",
                    "下载时间",
                    "归档时间",
                    "发布时间戳",
                ):
                    if item.get(k) is not None:
                        row[k] = item[k]
                # 若知识库后来更新，始终采用同一份较新的完整互动快照。
                if (item.get("采集时间") or "") > (row.get("采集时间") or ""):
                    row["指标"] = item["指标"]
                    row["采集时间"] = item["采集时间"]
    data["提示"] = sorted(notes)
    return data
