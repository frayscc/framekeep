# Framekeep · 本地照片选片

Framekeep 是单人使用的本地选片工作台。使用 Python、FastAPI、SQLite 和原生 HTML、CSS、JavaScript。照片通过浏览器查看，原文件始终留在原来的目录，淘汰状态可恢复。

## 下载与双击启动

在 [GitHub Releases](https://github.com/frayscc/framekeep/releases) 获取桌面版。macOS Apple Silicon 下载 DMG，将 Framekeep 拖进「应用程序」后双击打开。Windows x64 下载 EXE 后双击打开。两者都内置 Python、Web 服务和 RAW 预览依赖，会在服务就绪后打开默认浏览器，通常使用 `http://127.0.0.1:8765`。再次打开会复用已运行的本地服务。桌面版可以从侧栏「退出 Framekeep」停止服务。

更新 macOS 版时，先退出 Framekeep，再从新 DMG 将应用拖进「应用程序」并选择替换。项目数据继续从原应用数据目录读取。

当前版本使用 macOS 临时签名，未做 Apple 公证，Windows 版也未做商业签名。系统可能要求确认来源。下载页提供 SHA-256 校验文件和依赖许可说明。

## 照片、缓存与内存

- 原片留在导入的源硬盘。应用的数据目录保存照片索引、标签和选片记录，以及批量生成的 JPEG 预览。
- 浏览器按批读取照片记录，每批 60 组，仅渲染视口附近的图卡。生成预览时，应用最多同时解码两张源片，因此照片总数主要影响磁盘占用。超高像素 JPG 或 RAW 的解码仍可能产生短暂的内存峰值。
- 批量生成会读取已索引照片的文件记录作为任务清单。大图与缩略图在磁盘缓存生成后，可直接读取 JPEG；复制导出沿用原片的字节。

## 从源码运行

建议使用 Python 3.11 或更新版本。已在 Apple Silicon macOS 上用 Python 3.14 验证。下面的安装包含 RAW 预览依赖。

**macOS**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-raw.txt
.venv/bin/python -m uvicorn framekeep.app:app --host 127.0.0.1 --port 8765
```

如果系统的 `python3` 版本较旧，可以用已安装的 `python3.14` 创建虚拟环境。

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-raw.txt
.\.venv\Scripts\python.exe -m uvicorn framekeep.app:app --host 127.0.0.1 --port 8765
```

打开 [本机工作台](http://127.0.0.1:8765)。保持运行服务的终端打开。Windows 路径可填写为 `E:\运动会\摄影师A`，macOS 路径可填写为 `/Volumes/照片盘/运动会/摄影师A`。

## 项目管理

第一次打开空工作台时会显示可跳过的「快速入门」，介绍建项目、导入、预览、选片和导出，之后也可在侧栏重看。首次使用时可手动新建项目。点击左侧项目名称可新建、切换或重命名项目。各项目独立保存照片来源、选片、标签、预览和导出计划。升级前已经导入照片的单项目工作区会显示为「原有照片库」，可以直接重命名。

## 导入、选片与导出

1. **导入来源**。点击「浏览目录」，从用户目录、常用位置或挂载磁盘进入照片文件夹并选择该目录。也可以手动填写绝对路径。选择摄影师并开始扫描后，会显示已发现的照片组数和实际文件数。来源 ID、相对父目录和去除最后一个扩展名后的完整文件名共同决定配对。网格标出待识别格式、配对歧义和缺失文件。可在项目设置追加 RAW 后缀，再重新扫描。
2. **选片与标签**。网格可连续滚动。应用按批次读取照片记录，只渲染视口附近的行，缩略图按需加载。双击或按 Enter 打开大图，按住左右方向键连续翻图。按 `1` 留用、`2` 待定、`3` 淘汰、`0` 恢复未选，标记后自动前进。支持 Shift 连选、⌘/Ctrl 多选和 ⌘/Ctrl+Z 撤销。点击「全选当前结果」或按 ⌘/Ctrl+A，可选中当前筛选匹配的全部照片。右击已选照片可对整个选区批量操作，也可用 Shift+F10 打开菜单。悬停在「添加标签」或「添加事件」可直接选择已有项，菜单底部可新建。通用标签和事件分别筛选。侧栏「已标记事件」和「未标记事件」可与留用状态、摄影师及具体事件组合。添加标签和事件会保留已有内容。照片只有一个事件时自动用于命名，为多张照片设置主事件时会同时补上该事件。
3. **复制导出**。点击「浏览目录」选择已存在的目标目录，也可以手动输入绝对路径。检查范围、编号和路径后确认复制。默认使用整个项目的留用照片，可切换到当前筛选结果中的留用照片。相同主事件及摄影师下优先使用拍摄时间，缺少时间的照片排在有时间的照片之后，再以来源 ID 和相对路径稳定排序。JPG 和 RAW 共用编号并保留各自原扩展名。配对中有多个文件时，计划包含全部文件。同后缀或清理后重名会阻止确认，预览会列出冲突。
4. **继续中断的导出**。在「复制导出 → 导出记录」打开原计划，选择「重试未完成文件」。先恢复源盘或目标盘，或处理冲突，继续使用原计划的目标和编号。应用先复制到目标目录内的隐藏临时文件，再以不覆盖原目标的方式提交。已成功的文件会跳过，未完成的配对可从原计划补齐。

## 数据位置与项目恢复

| 系统 | 默认应用数据目录 |
|---|---|
| macOS | `~/Library/Application Support/Framekeep` |
| Windows | `%LOCALAPPDATA%\Framekeep` |
| Linux | `${XDG_DATA_HOME:-~/.local/share}/framekeep` |

`projects.sqlite3` 保存项目清单，每个新项目在 `projects/<项目 ID>/` 下使用自己的 `framekeep.sqlite3` 和 `previews/`。前者保存来源、文件索引、选片、撤销及导出计划，后者存放可重建的预览缓存。升级后的「原有照片库」继续使用应用数据目录中原来的数据库和缓存。启动前可用环境变量 `FRAMEKEEP_DATA_DIR` 指定其他数据目录。

重启时应用会打开原数据目录。备份或迁移项目时，先停止服务，再复制整个应用数据目录。移动硬盘的盘符或挂载路径改变后，在左侧「来源目录」管理界面为原来源选择「重新定位」。浏览或输入对应的新目录并重扫，保持原相对目录和文件名即可复用原状态、标签和导出计划中的来源记录。

## 生成选片预览

导入后点击「生成选片预览」，后台会为当前项目已索引的照片生成长边最多 480 像素的缩略图和最多 1920 像素的大图预览。处理中可以继续选片或切换项目。网格与大图会直接使用生成的本机缓存，目标导出仍逐文件读取原始字节。

进度区域会显示新生成、已缓存和失败的组数。断开源盘会影响还没生成的预览，已生成的预览可继续浏览。重新连接或补装依赖后点击同一按钮即可补齐，任务跳过能复用现有缓存的照片。项目结束后可在「项目设置 → 清空预览缓存」删除当前项目缓存，项目记录与原片照常保留。

## RAW 预览

- 配对时优先使用 JPG。纯 RAW 依次尝试 rawpy / LibRaw 内嵌预览、ExifTool 内嵌 JPEG、rawpy 解码。后两条在前一条失败时启用。预览失败会显示原因，仍可标记、打标和复制源文件。
- macOS 可用 `brew install exiftool` 安装 ExifTool。Windows 可安装 ExifTool 并将 `exiftool.exe` 所在目录加入 PATH。安装后重启服务。ExifTool 也用于读取额外的 RAW 拍摄时间元数据。
- 如果 rawpy 在本机 Python 环境缺少可用的构建，可先用 `requirements.txt` 安装基础依赖。此时 JPG、可由 ExifTool 提取的 RAW 预览、选片和复制导出仍可使用。通用 `.RAW` 通过 LibRaw 识别，待识别文件独立显示。

## 验收

```sh
.venv/bin/python -m pip install -r requirements-test.txt
.venv/bin/python -m playwright install chromium
FRAMEKEEP_TEST_3FR=/absolute/path/to/sample.3FR .venv/bin/python -m pytest -q -s
```

机器已安装 Chrome 时，可通过 `FRAMEKEEP_TEST_BROWSER=chrome` 使用现有浏览器。未设置 `FRAMEKEEP_TEST_3FR` 时，真实样片用例会跳过。测试使用临时 SQLite 和照片目录。

- 四个测试来源共 8 组、11 个文件，覆盖跨来源和跨子目录同名、纯 JPG、纯 RAW、RAW＋JPG、重复配对成员、待识别 RAW、追加后缀、重扫保留标记和重新定位。
- Chrome 端到端验证了导入、快捷键选片、淘汰列表焦点、撤销、Shift 和 ⌘ 多选、标签搜索复用、组合筛选、预览、复制和服务重启恢复。检查了 375、768、1024 和 1440 像素视口的页面宽度。
- 两个事件及两位摄影师的导出验证了独立起号、拍摄时间排序、中文文件名、RAW＋JPG 同编号、冲突和已存在目标检查，以及源文件名和字节保留。分别在提交前和提交后、结果入库前注入中断，验证原计划重试及已完成文件跳过。
- 真实哈苏 CFV 样片验证了纯 `.3FR` 内嵌预览、强制走 LibRaw 解码的预览回退、同名 JPG 优先、共享选片与标签、同编号复制和字节一致性。样片来自公开样片库，同名配对的 JPG 由同一张 RAW 解码生成。 [raw.pixls.us 样片库](https://raw.pixls.us/) · [CFV 样片](https://raw.pixls.us/getfile.php/709/nice/Hasselblad%20-%20CFV.3FR)
- 用 9000 条模拟照片和文件记录检查了 SQLite 索引、组合筛选、浏览器连续滚动、跨批次连选、大图翻图和列表末尾。规模测试中的浏览器缩略图使用同一张测试 JPG。运动会实际照片、移动硬盘吞吐、不同哈苏机型和 Windows 运行仍需在对应数据和设备上确认。


## 构建桌面版

在对应的 macOS 或 Windows 环境执行 `python -m pip install -r requirements-build.txt`，然后运行 `python packaging/build.py`。构建产物和校验文件在 `dist/`，第三方许可证会随安装包提供。Windows x64 也由 GitHub Actions 构建并运行独立 EXE 启动测试。

macOS 可用 `python packaging/smoke_test.py dist/Framekeep.app/Contents/MacOS/Framekeep --raw-sample /path/to/sample.3FR` 验证打包结果。Windows 将首个参数换成构建后的 EXE。
