"""Generate mcp/library.md — a static snapshot of the CASC library structure.

    python mcp/gen_library_md.py
"""
from __future__ import annotations

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CASC = os.path.dirname(HERE)
if CASC not in sys.path:
    sys.path.insert(0, CASC)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import server as S  # noqa: E402


def main():
    d = S.describe_library()
    lines = [
        "# Warcraft III Reforged 资源库结构地图",
        "",
        f"> 自动生成：{time.strftime('%Y-%m-%d %H:%M')} · 总条目 **{d['total']:,}** "
        "（数据直读 CASC，无解包目录）",
        "",
        "## 根目录",
        "",
        "| 根 | 条目数 | 说明 |",
        "|---|---:|---|",
    ]
    for k, v in d["roots"].items():
        lines.append(f"| `{k}` | {v:,} | {d['root_hint'].get(k, '')} |")

    lines += ["", "## War3.w3mod 下的一级目录（按条目数 Top 20）", "",
              "| 目录 | 条目数 |", "|---|---:|"]
    for k, v in d["war3_children_top"].items():
        lines.append(f"| `{k}` | {v:,} |")

    lines += ["", "## 变体 / 本地化目录", "", "| 目录 | 说明 |", "|---|---|"]
    for k, v in d["variants"].items():
        lines.append(f"| `{k}` | {v} |")

    lines += ["", "## Units 下的种族（按条目数）", "", "| 种族 | 条目数 |", "|---|---:|"]
    for k, v in d["units_races"].items():
        lines.append(f"| `{k}` | {v:,} |")

    lines += ["", "## 常见扩展名（Top 15）", "", "| 扩展名 | 条目数 |", "|---|---:|"]
    for k, v in d["ext_top"].items():
        lines.append(f"| `{k}` | {v:,} |")

    lines += ["", "## 类型图例", "", "| kind | 扩展名 |", "|---|---|"]
    for k, v in d["kind_legend"].items():
        lines.append(f"| `{k}` | `{v}` |")

    lines += ["", "## 路径约定", ""]
    for p in d["path_patterns"]:
        lines.append(f"- {p}")

    if d.get("examples"):
        lines += ["", "## 示例", ""]
        for e in d["examples"]:
            lines.append(f"- `{e}`")

    lines += ["", "## 搜索/解析提示", ""]
    for t in d["tips"]:
        lines.append(f"- {t}")

    lines += ["", "## 工具", "",
              "`describe_library` `resolve_path` `list_folders` `list_files` `search_files(query, kind, root)` "
              "`file_info` `read_text` `get_image` `model_info` `convert_to_gltf` `export_file` "
              "`open_in_viewer` `viewer_show` `viewer_open_folder` `viewer_set_animation` `viewer_command`", ""]

    out = os.path.join(HERE, "library.md")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    print("wrote", out, len(lines), "lines")


if __name__ == "__main__":
    main()
