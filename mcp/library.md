# Warcraft III Reforged 资源库结构地图

> 自动生成：2026-12-17 19:04 · 总条目 **175,345** （数据直读 CASC，无解包目录）

## 根目录

| 根 | 条目数 | 说明 |
|---|---:|---|
| `War3.w3mod` | 175,056 | SD 经典美术 + 数据（默认用这个） |
| `x86_64` | 289 | 程序 exe/dll（与模型无关） |

## War3.w3mod 下的一级目录（按条目数 Top 20）

| 目录 | 条目数 |
|---|---:|
| `_Locales` | 60,689 |
| `_HD.w3mod` | 45,853 |
| `_DE.w3mod` | 45,082 |
| `WebUI` | 7,395 |
| `ReplaceableTextures` | 3,754 |
| `Doodads` | 2,275 |
| `UI` | 2,160 |
| `Units` | 2,049 |
| `Abilities` | 935 |
| `Textures` | 696 |
| `_Tilesets` | 671 |
| `Sound` | 668 |
| `Buildings` | 424 |
| `_Deprecated.w3mod` | 406 |
| `Scripts` | 362 |
| `Maps` | 273 |
| `Campaign` | 219 |
| `PathTextures` | 209 |
| `TerrainArt` | 204 |
| `Objects` | 166 |

## 变体 / 本地化目录

| 目录 | 说明 |
|---|---|
| `_HD.w3mod` | 重制高清（内部目录同构，如 _HD.w3mod/Units/Orc/Grunt/grunt.mdx） |
| `_DE.w3mod` | 德语本地化资源 |
| `_Locales` | 多语言音频/文本 |
| `_Teen.w3mod` | 青少年版（在 _HD.w3mod 下） |
| `_Deprecated.w3mod` | 旧版弃用资源 |

## Units 下的种族（按条目数）

| 种族 | 条目数 |
|---|---:|
| `Creeps` | 865 |
| `NightElf` | 218 |
| `Undead` | 208 |
| `Human` | 187 |
| `Orc` | 157 |
| `Critters` | 152 |
| `Demon` | 115 |
| `Other` | 51 |
| `Naga` | 44 |

## 常见扩展名（Top 15）

| 扩展名 | 条目数 |
|---|---:|
| `.ogg` | 64,013 |
| `.dds` | 55,954 |
| `.animset_ingame` | 15,269 |
| `.mdx` | 15,090 |
| `.png` | 7,136 |
| `.flac` | 6,610 |
| `.mp3` | 4,896 |
| `.pkb` | 2,233 |
| `.blp` | 700 |
| `.txt` | 599 |
| `.facefx_ingame` | 499 |
| `.w3x` | 375 |
| `.ai` | 282 |
| `.fdf` | 235 |
| `.tga` | 212 |

## 类型图例

| kind | 扩展名 |
|---|---|
| `model` | `.mdx` |
| `image` | `.dds .blp .tga .png .jpg` |
| `audio` | `.ogg .mp3 .flac .wav` |
| `video` | `.mp4 .webm .avi …` |
| `text` | `.txt .slk .fdf .j .lua .ai .json .xml …` |

## 路径约定

- 单位: War3.w3mod/Units/<Race>/<Name>/<name>.mdx（Race: Human Orc NightElf Undead Creeps Critters Demon Naga Other）
- 建筑: War3.w3mod/Buildings/<Race>/<Name>/<name>.mdx
- 装饰/地形: War3.w3mod/Doodads/…、War3.w3mod/Environment/…
- 血花/生成特效: War3.w3mod/Objects/Spawnmodels/<Race>/<Type>/<name>.mdx
- 贴图: War3.w3mod/Textures/<name>.dds、War3.w3mod/ReplaceableTextures/…
- 语音: War3.w3mod/Units/<Race>/<Name>/*.ogg；多语言在 War3.w3mod/_Locales/…
- 数据表: War3.w3mod/Units/*.slk / *.txt（unitdata.slk 等）

## 示例

- `War3.w3mod/Units/Undead/Acolyte/Acolyte.mdx`
- `War3.w3mod/Units/Human/Footman/Footman.mdx`
- `War3.w3mod/Units/Human/Knight/Knight.mdx`
- `War3.w3mod/Units/Orc/Grunt/grunt.mdx`
- `War3.w3mod/Buildings/Human/TownHall/TownHall.mdx`
- `War3.w3mod/Doodads/…`

## 搜索/解析提示

- search_files('grunt', kind='model') → 默认只搜 SD、同名折叠（variants 给其它版本）
- 要高清: search_files('grunt', kind='model', root='hd')；全库: root='all'
- 不确定路径写法: resolve_path('units\\undead\\acolyte\\acolyte.mdx') 或 resolve_path('acolyte')
- 看结构: model_info(path)；看贴图: get_image(path)；导出: convert_to_gltf(path)；显示: viewer_show(path)

## 工具

`describe_library` `resolve_path` `list_folders` `list_files` `search_files(query, kind, root)` `file_info` `read_text` `get_image` `model_info` `convert_to_gltf` `export_file` `open_in_viewer` `viewer_show` `viewer_open_folder` `viewer_set_animation` `viewer_command`
