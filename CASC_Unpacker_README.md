# CASC Unpacker — Warcraft III 资源浏览 / MDX 预览 / glTF 导出

`C:\Users\25654\Desktop\CASC\CASC Unpacker.exe`（桌面快捷方式 `CASC Unpacker`）
单文件 Windows 程序，**直接读本机的 Warcraft III 重制版 CASC 仓库**，不解包到磁盘。

---

## 1. 第一次运行：选择魔兽争霸目录

- 启动时如果没有配置，会弹出「请选择 Warcraft III 安装目录（包含 `.build.info` 的文件夹）」，
  选 `D:\Battle\Warcraft III` 即可。之后会记住，写在 `casc_unpacker.json`（`{"install": "…"}`）。
- 想换目录：左栏底部 **「切换魔兽争霸目录…」**（或点未连接时那行黄字）。
- 没有 CASC 也能打开窗口，但没东西可看（提示"还没有连接魔兽争霸目录"）。

## 2. 数据来源：CASC 直读（不占磁盘）

- 以前整包解到 `extracted\`（117,755 文件 / 63 GB），现在**已删除**；
  文件列表来自 `CascStorage.files()`（175,345 条路径 → 内存里一棵虚拟目录树），
  点哪个文件才去读哪一块：索引查 EKey → `data.###` 定位 → 跳过 30 字节块头 → **BLTE 解码**。
- 启动耗时 ~2 s（打开 CASC 0.8 s + 建索引 1 s），单文件读取毫秒~几十毫秒。占盘 0。
- 读不到的：本机安装未下载的 57,590 个资源（CASC 里是 `SECTOR UNREADABLE` 占位，主要是本地化语音）。
- 还想要真实文件：`unpack_all.py`（多进程、硬链接去重、可续跑）可把 CASC 解回 `extracted\`；
  viewer 的贴图查找顺序是「拖入贴图 → extracted(若有) → CASC」。

## 3. 界面

```
┌──────┬─────────────┬────────────────────────────┐
│ 文件夹 │  该文件夹的文件  │   预览区（3D / 文本 / 图片 / 媒体） │
└──────┴─────────────┴────────────────────────────┘
```

- **左栏 = 文件夹树**（只到文件夹）：点开才请求那一层；点文件夹 → 中栏列文件。
- **中栏 = 文件列表**：图标（◆模型 ▣图片 ♪音频 ▶视频 ≡文本）+ 名称 + 大小；点文件才加载。
- **右侧 = 预览区**：`.mdx` → 3D（骨骼蒙皮 + 全部 sequence 动画 + 自动取贴图）；
  文本 / 图片（dds·blp·tga 转 png） / 音频 / 视频 直接预览；其它格式 → 信息卡片 +
  「用默认程序打开」「选择程序打开…」。
- 顶部：动画下拉、播放/暂停、速度、骨骼、自转、重置视角、打开 MDX…、导出 glTF…；搜索框按文件名搜全部 175,345 条。
- 没有网格的模型（只有灯光/粒子/镜头，如 `DNCDalaranTerrain.mdx`）→ 显示**模型信息卡**，不报错。
- 拖放：`.mdx`（可带贴图）拖进窗口即可；`.mdx` 拖到 exe 图标上；命令行 `CASC Unpacker.exe [model.mdx]`。

### 右键菜单（文件夹 / 文件 / 预览区都有）

查看大小·属性 ｜ 复制路径 ｜ 复制文件 ｜ 导出… ｜ 预览模型 ｜ **导出 glTF 文件夹…** ｜ 用默认程序打开 ｜ 选择程序打开…

- **导出 glTF 文件夹** → `模型名\模型名.gltf + 模型名.bin + textures\*.png`（Khronos 校验 0 错 0 警告）
- 所有路径/大小/修改时间都来自 CASC；导出、复制、打开时按需解到 `%TEMP%\casc_unpacker_cache`。
- 预览面板顶部也有「导出…」，媒体（mp3/ogg/…）下载带正确的 `Content-Disposition` 文件名。

---

## 4. 实现

```
CASC Unpacker.exe      打包好的单文件程序（PyInstaller onefile，约 69 MB，assets\app.ico 图标）
app.py                 入口：起本地 HTTP 服务 + pywebview(WebView2) 窗口；首次运行选目录
viewer_core.py         MDX → glTF（wc3files：蒙皮 + sequence→动画）；贴图查找；CASC 打开
viewer_server.py       CASC 直读 + 本地 HTTP 服务（/api/*），内存目录树、按需 BLTE 读取
gltf_export.py         GLB → .gltf 文件夹（.gltf + .bin + textures/*.png）
unpack_all.py          （可选）把 CASC 批量解包成普通文件
mcp/                   MCP server（casc-unpacker）：15 个工具，见 mcp\README.md
web/index.html         前端：three.js r147 + GLTFLoader + OrbitControls + 目录树/预览/右键菜单
web/lib/*              three.min.js / GLTFLoader.js / OrbitControls.js / logo.png
assets/                logo.jpeg / app.ico / logo.png —— exe 图标、窗口图标、favicon
casc_unpacker.json     已记住的 Warcraft III 路径
```

HTTP 接口（窗口运行时 `http://127.0.0.1:<port>`，端口在 `%TEMP%\casc_unpacker_port.txt`）：
`/api/health /api/tree /api/find /api/info /api/model_info /api/text /api/image /api/raw
/api/convert_file /api/convert /api/texture /api/open /api/export /api/export_gltf /api/clipboard
/api/pick_install /api/set_install /api/remote /api/remote/poll`

### 重新打包

```powershell
$py = "C:\Users\25654\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
cd C:\Users\25654\Desktop\CASC
& $py -m PyInstaller --noconfirm --clean --onefile --windowed --name "CASC Unpacker" ^
    --icon assets\app.ico --add-data "web;web" --add-data "assets\app.ico;assets" ^
    --collect-all wc3files --collect-all webview ^
    --collect-all pythonnet --collect-all clr_loader app.py
```

## 5. MCP / LLM API

`mcp\server.py`（名字 **casc-unpacker**）复用同一套代码：浏览/搜索 CASC、读文本/贴图、
解析 MDX、**导出 glTF 文件夹**，并实时操控窗口（显示文件 / 切动画 / 播放暂停…）。
共 **17 个工具**；给不认识这个库的 Agent 准备了：

- `describe_library()` —— 整库结构地图（根含义 / 一级目录计数 / 种族 / 类型图例 / 路径约定 / 示例）
- `resolve_path(path)` —— 容错解析（大小写、缺 `War3.w3mod/` 前缀、反斜杠、无扩展名、后缀）
- `search_files(query, kind, root="sd")` —— 默认只搜 SD 经典并把同名多套（SD/_HD/_DE/_Teen）折叠成一条
- `mcp\library.md` —— 结构地图的快照文档（`python mcp\gen_library_md.py` 可重新生成）

配置与工具说明见 **`mcp\README.md`**。

## 6. 已知限制

- MDX 的 geoset 可见性（KGAO）不写进 glTF：被隐藏的特效 geoset 已自动剔除，按动画显隐的部件不会出现。
- 粒子（PRE2）、飘带（RIBB）不显示；团队色（replaceable texture 1）用默认贴图代替。
- 本机未下载的资源（`SECTOR UNREADABLE`）读不到，57,590 个。
- 视频解码取决于 WebView2（mp4/webm 正常；avi/wmv 交给外部播放器）。
