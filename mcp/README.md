# CASC Unpacker — MCP server（给 LLM 用的 API）

让 LLM（Claude / Cursor / 任意 MCP 客户端）直接浏览 Warcraft III 资源库，
并**实时操作正在运行的 CASC Unpacker 窗口**（显示模型 / 切动画 / 播放暂停 …）。

```
C:\Users\25654\Desktop\CASC\mcp\
  server.py         MCP 服务器（stdio，15 个工具）
  _selftest.py      自测：起 server 走一遍 initialize / tools/list / tools/call
  run.bat           用当前 python 启动 server.py（供 MCP 客户端配置用）
  README.md
```

## 接入（MCP 客户端配置）

```json
{
  "mcpServers": {
    "casc-unpacker": {
      "command": "C:\\Users\\25654\\.dsh\\dsh-runtimes\\dsh-primary-runtime\\dependencies\\python\\python.exe",
      "args": ["C:\\Users\\25654\\Desktop\\CASC\\mcp\\server.py"]
    }
  }
}
```

或者 `command`: `C:\\Users\\25654\\Desktop\\CASC\\mcp\\run.bat`（无需 args）。
需要该 python 里装有 `mcp` 包（已装）；`wc3files` 也复用它。

## 工具一览（17 个）

| 工具 | 作用 |
|---|---|
| `viewer_status()` | 总状态：库文件数、CASC、**窗口是否在运行 + 端口** |
| `describe_library()` | **整库结构地图**：根含义、一级目录计数、种族/类型分布、路径约定、示例（先看这个） |
| `resolve_path(path)` | **路径容错解析**：大小写 / 缺 `War3.w3mod/` 前缀 / 反斜杠 / 没扩展名 / 后缀 → 真实候选 |
| `list_folders(path="")` | 列子文件夹（逐级浏览，例 `list_folders("War3.w3mod/Units")`） |
| `list_files(path="")` | 列文件夹里的文件（name / size / kind: model/text/image/audio/video/other） |
| `search_files(query, kind="", limit=50, root="sd")` | 按文件名搜；`root`: `sd`(默认) / `hd` / `de` / `all`；同名多套（SD/_HD/_DE/_Teen）自动折叠成一条，`variants` 给出套数 |
| `file_info(path)` | 属性：绝对路径、大小、修改时间、类型 |
| `read_text(path, max_chars=200000)` | 读文本文件（txt/slk/fdf/j/lua/ai/json …） |
| `get_image(path)` | 把 dds/blp/tga/png 转成图片返回（LLM 能直接“看”贴图） |
| `model_info(path)` | 解析 MDX：序列/时长、骨骼数、挂点、几何体（保留/丢弃）、贴图、三角面 |
| `convert_to_gltf(path, out_dir="")` | **导出 glTF 文件夹**（`.gltf + .bin + textures/*.png`，默认 `CASC\exports\`） |
| `export_file(path, dest_dir="")` | 原样复制文件到目标文件夹 |
| `open_in_viewer(path="", wait=True)` | 启动 CASC Unpacker（已在运行则复用）并显示该文件 |
| `viewer_show(path)` | 让正在运行的窗口立刻显示/预览某文件（mdx→3D，其它按类型） |
| `viewer_open_folder(path)` | 让窗口的文件列表切到某文件夹 |
| `viewer_set_animation(name_or_index)` | 切动画：`"Walk"` / `"Attack"` / `0` / `1` … |
| `viewer_command(command)` | `play` `pause` `reset` `close_preview` `skeleton on\|off` `rotate on\|off` `speed 0.5` |

所有 `path` 参数都做了**容错解析**（内部先 exact → 补 `War3.w3mod/` → 大小写不敏感 → 后缀 → 文件名模糊），
所以这些都行：
`War3.w3mod/Units/Undead/Acolyte/Acolyte.mdx`、
`War3.w3mod:Units/Undead/Acolyte/Acolyte.mdx`（CASC 原样）、
`units\undead\acolyte\acolyte.mdx`、甚至 `acolyte`。不确定时调 `resolve_path(path)` 看候选列表。

> **结构地图**：见 `mcp/library.md`（`python mcp/gen_library_md.py` 重新生成）或直接调 `describe_library()`。
> 速记：根 `War3.w3mod` = SD 经典（默认）/ `_HD.w3mod` = 高清 / `_DE.w3mod` `_Locales` = 本地化 / `x86_64` = 程序文件；
> 单位在 `Units/<Race>/<Name>/<name>.mdx`，`Units` 下有 Human Orc NightElf Undead Creeps Critters Demon Naga Other；
> 类型：.mdx 模型 / .dds .blp .tga 贴图 / .ogg .mp3 .flac 音频 / .slk .txt 数据表 / .pkb 粒子包。

> 数据是**直接读 CASC** 的（不再有 extracted 文件夹）：文件列表 175,345 条来自 `CascStorage.files()`，
> 读取时按需 BLTE 解码。安装目录取自 `casc_unpacker.json`，窗口里也能「切换魔兽争霸目录…」。

## 典型流程

```
describe_library()                            # 先看整库地图
search_files("acolyte", kind="model")         # → [{'rel': 'War3.w3mod/Units/Undead/Acolyte/Acolyte.mdx', 'variants': 4}, ...]
resolve_path("units\\undead\\acolyte")        # 容错：→ War3.w3mod/Units/Undead/Acolyte/Acolyte.mdx
open_in_viewer("War3.w3mod/Units/Undead/Acolyte/Acolyte.mdx")   # 起窗口并显示 3D
viewer_set_animation("Walk")                                     # 切到行走
viewer_command("speed 0.5")                                      # 慢放
model_info("War3.w3mod/Units/Undead/Acolyte/Acolyte.mdx")        # 看结构
convert_to_gltf(".../Acolyte.mdx")                               # → CASC\exports\Acolyte\Acolyte.gltf
get_image("War3.w3mod/Textures/Acolyte.dds")                     # 看贴图
```

## 工作原理

- MCP 进程**直接复用** `viewer_core.py / viewer_server.py / gltf_export.py`（同一套 MDX→glTF、贴图查找、目录读取）。
- 控制窗口走本地 HTTP：`POST /api/remote {action, ...}` 把命令放进队列，
  页面每 0.7s `GET /api/remote/poll` 取走执行（show / folder / animation / play / pause / speed / reset / skeleton / rotate / close_preview）。
- 找窗口端口：读 `%TEMP%\casc_unpacker_port.txt`，再用 `/api/health` 校验（避免拿到过期端口）。
- `viewer_status()` 里 `viewer_running=false` 时，先 `open_in_viewer()` 启动窗口。

## 直接走 HTTP 也可以

窗口运行时 `http://127.0.0.1:<port>`（端口见 `%TEMP%\casc_unpacker_port.txt`）暴露了 REST：

```
GET  /api/tree?path=…     GET /api/find?q=…       GET /api/info?path=…
GET  /api/text?path=…     GET /api/image?path=…   GET /api/raw?path=…
POST /api/convert_file?path=…   POST /api/export_gltf?path=…
POST /api/open?path=…&mode=default|choose        POST /api/remote  {action, path, value}
GET  /api/remote/poll     GET /api/health
```

## 自测

```powershell
$py = "C:\Users\25654\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
& $py C:\Users\25654\Desktop\CASC\mcp\_selftest.py
```
