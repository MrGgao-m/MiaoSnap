# 妙截 MiaoSnap

Windows 上的截图、标注、贴图、文字识别和翻译工具。识别和翻译默认都在本机完成，不需要联网。

**[下载安装包](https://github.com/MrGgao-m/MiaoSnap/releases/latest)**：双击安装，不用装 Python，支持 Windows 10/11 64 位。

**框选英文，译文直接盖在原来的位置**（左边是原图，右边是离线翻译的结果）：

![截图翻译](docs/images/translate.png)

**截图后标注、打码、贴图、转表格，都在一排图标里**：

![截图和标注](docs/images/capture.png)

> 早期版本，产品设计和测试由 MrGao 完成，代码由 AI 编写。欢迎试用、反馈问题，也欢迎一起改进。

## 主要功能

- **截图**：自动框选窗口和表格，精确到像素的选区，固定区域一键重复截图，延时截图，截图历史。
- **标注**：矩形、箭头、画笔、文字、序号、马赛克、聚光灯、放大镜等，画完还能再改；单键切换工具。
- **自动打码**：找出手机号、身份证号、邮箱、姓名等内容并遮住，也可以自己指定。结果请人工检查。
- **长截图**：自动滚动并拼接，支持纵向和横向。
- **贴图**：把截图钉在屏幕上，可以缩放、旋转、继续标注，一键全部隐藏。
- **提取文字和表格**：表格可以修改，能复制到 Excel、WPS 或导出 xlsx。
- **翻译**：中英互译，译文盖在原图上或显示在旁边。离线模型和大模型接口二选一。
- **录制**：导出 MP4、GIF、WebP，可以剪辑，显示鼠标和按键。
- **其他**：图片拼接、截图美化、二维码识别、水印、存为 PDF。

| 自动打码 | 表格识别 |
|---|---|
| ![自动打码](docs/images/redact.png) | ![表格识别](docs/images/table.png) |

详细用法见 [使用手册](使用手册.md)。

## 安装

### 直接安装（推荐）

1. 打开[发布页](https://github.com/MrGgao-m/MiaoSnap/releases/latest)，下载 `MiaoSnap-Setup-版本号.exe`。
2. 双击安装，不需要管理员权限。安装包没有代码签名，Windows 可能会提示风险，确认是从本项目发布页下载的，再点“更多信息 → 仍要运行”。
3. 程序在任务栏右侧的托盘里，按 `F1` 截图。

### 从源代码运行

需要 Windows 10/11 和 64 位 Python 3.10～3.14（安装时保留 `py` 启动器）。

1. 下载源代码并解压。
2. 双击 `install.bat`：安装依赖，并从 Argos Translate 下载离线翻译模型。
3. 双击 `run.bat`，程序在任务栏右侧的托盘里，按 `F1` 截图。

安装日志在 `logs/`。复制项目到别的电脑时不要带 `.venv`。

## 隐私

- 截图、文字识别、离线翻译和自动打码都在本机完成。
- 只有在设置里选了**大模型接口**，识别出的文字才会发送到你填写的地址。
- 截图历史只放在内存里，退出程序就清空。
- 设置在 `%APPDATA%\MiaoSnap\config.json`，其中 API Key 是**明文**；运行日志不记录截图里的文字。

## 开发和打包

`python scripts/tasks.py test` 运行测试。用法见 `使用手册.md`。

打包：双击 `build.bat`。它会打包、做成安装程序，再真正试装一遍并自检（提取文字、翻译、录制编码等各跑一遍），全部通过才生成 `dist/妙截-安装-版本号.exe`。**只发这一个文件**，对方双击安装，不用装 Python，也不需要管理员权限。包里不含你自己的设置和 API Key。
   - 卸载：Windows 设置里的“已安装的应用”，或程序的“设置 → 通用 → 卸载”。
   - 安装文件夹里有 `第三方许可.txt`，打包时由 `scripts/third_party.py` 按实际组件生成。其中 FFmpeg、x264、x265 是 GPL，**分发安装包时要同时提供对应的源代码**：运行 `python scripts/sources.py dist/MiaoSnap-third-party-sources-版本号.zip` 生成，和安装包放在同一个发布页。组件版本固定在 `third_party.py` 的 `SOURCES` 里。
   - 静默安装：`妙截-安装-版本号.exe --silent --dir D:\MiaoSnap`，加 `--startup` 开机自动启动，日志在 `%TEMP%\MiaoSnap-install.log`。
   - `dist/MiaoSnap/` 是没有做成安装程序的版本，要整个文件夹一起拷贝。

目录：`capture.py` 截图遮罩，`annotate.py` 标注，`history.py` 截图历史，`redact.py` 自动打码，`long_editor.py` 长截图裁剪，`menu.py` 菜单样式，`beauty.py` 美化，`pdf.py` 存为 PDF，`joiner.py` 图片拼接，`source_editor.py` 修改原文，`barcode.py` 二维码，`table.py` 表格识别，`table_window.py` 表格窗口，`xlsx.py` Excel 导出，`autostart.py` 开机自启，`pin.py` 贴图，`winmove.py` 跨屏拖动，`ocr.py` 识别和分段，`translate.py` 翻译，`render.py` 译文回填，`windetect.py` 窗口识别，`install.py` 安装和卸载，`setup_window.py` 安装程序窗口，`selftest.py` 自检，`logo.py` 程序图标，`keys.py` 单键快捷键，`areas.py` 固定区域，`regions.py` 从画面里找表格，`uia.py` 网页区块，`stitch.py` 长图拼接，`recorder.py` 长截图和录制界面，`record_core.py` 录制采集，`record_render.py` 回放合成和导出，`record_editor.py` 回放窗口，`app.py` 托盘和流程。

## 许可证

Copyright (C) 2026 MrGao

本项目按 [GNU 通用公共许可证第 3 版](LICENSE)或（由你选择）更新的版本发布，不提供任何担保。

用到的第三方组件各有自己的许可证，打包时会生成 `第三方许可.txt`。其中录制功能用到的 FFmpeg、x264、x265 是 GPL。离线翻译模型由 OPUS-MT 训练（CC BY 4.0），经 Argos Translate 转换，由安装脚本下载，不包含在本仓库里。
