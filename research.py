"""只读取当前资料库的本地索引。视频号的长 ID 始终作为文本。"""

import json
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


def catalog(project, author):
    base = project / author_info(project, author)["目录"]
    works = {}
    for manifest in sorted(base.glob("*/入库清单.json")):
        folder = manifest.parent
        metrics = read_json(folder / "作品互动数据/作品互动数据.json", {}).get(
            "作品", []
        )
        metrics = {m["内容ID"]: m for m in metrics}
        for f in read_json(manifest)["文件"]:
            cid = f["内容ID"]
            m = metrics.get(cid, {})
            row = works.setdefault(
                cid,
                {
                    "id": cid,
                    "描述": f["文件名文字"],
                    "发布时间戳": m.get("发布时间戳"),
                    "采集时间": m.get("采集时间"),
                    "时长秒": f["时长秒"],
                    "视频": [],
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
                },
            )
            row["视频"].append({"存在": (folder / f["文件"]).is_file()})
            row["已归档"] = any(v["存在"] for v in row["视频"])
    return {
        "作品": list(works.values()),
        "统计": {
            "作品": len(works),
            "视频文件": sum(len(r["视频"]) for r in works.values()),
        },
    }
