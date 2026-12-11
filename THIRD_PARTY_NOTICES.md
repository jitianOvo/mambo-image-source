# 第三方素材与数据

代码许可证只覆盖本项目代码与项目自行编写的文档，不覆盖下面的第三方素材和数据。

- `assets/icon-source.jpg`：维护者提供的图标原图。`icon.ico`、`icon.png`、`logo.png` 是它的等比缩放/格式转换版本；这里不额外授予该图片的许可。界面截图也包含此图标。
- `tests/fixtures/xiaomirom/`：来自 XiaomiROM 公共页面的测试快照，用于检查机型与版本解析，不是实时目录。目录来源为 https://xiaomirom.com/series/ ，具体机型与版本页面链接保留在快照中。
- `tests/fixtures/allawn/`、`tests/fixtures/vivo/`：从公开固件中取得、供解析测试使用的清单或元数据。它们不是完整固件，也不是镜像文件；没有包含真实临时下载凭据。
- `zstandard`：通过 `requirements.txt` 安装的第三方依赖，按其自身许可证使用，源码仓库不提交其二进制；单文件 Release 会包含运行所需组件及其许可文本。
- `sv-ttk 2.6.1`：来自 [rdbende/Sun-Valley-ttk-theme](https://github.com/rdbende/Sun-Valley-ttk-theme)，MIT 许可证，通过依赖安装，提供现代 ttk 控件。配色与布局调整位于 `ui_theme.py`。
- `aria2 1.37.0`：来自 [aria2/aria2](https://github.com/aria2/aria2)，GPL-2.0-or-later。可通过 `setup_aria2.py` 从官方 Release 安装，安装时保留包内 COPYING；二进制不提交到本仓库。源码和构建说明可在上游对应 Release 获取。

软件从固件目录和提供的下载链接读取内容，不附带厂商 ROM，也不是手机厂商的官方工具。

## 目录适配参考

`brand_catalog.py` 中的紫罗兰公开 API 调用契约、联想 MTM 查询方式和四个 Y700 型号映射，参考 [Smart-Paocai/VioletToolBox](https://github.com/Smart-Paocai/VioletToolBox) 的 `RomDownload.cs`，版本固定为 `3ad0c3177118fe7badce738da041c24552dc2747`。上游采用 GPL-3.0-or-later。本项目以 Python 实现适配，继续以 GPL-3.0-only 发布；未打包上游 EXE，也未复制其旧接口凭据或签名逻辑。

OPUSROM 的机型与版本在运行时从其公开静态目录读取，不在仓库内附带整个目录或网站脚本。相关请求路径和范围见 [目录来源](docs/SOURCES.md)。

## 单文件发布依赖

- `cryptography 51.0.1`：用于 Ed25519 发布签名校验，按 Apache-2.0 / BSD-3-Clause 双许可使用，并包含其上游依赖许可。
- `PyInstaller 6.22.3`：用于打包；其 bootloader 分发例外按上游许可执行。
- Python、Tcl/Tk、cffi、zstandard、sv-ttk 的运行组件随单文件程序打包；构建脚本收集已安装包的许可证到内部 `third-party-licenses`。
- aria2 的 COPYING 随程序打包；上游对应源码为 https://github.com/aria2/aria2/tree/release-1.37.0 。

本项目源码、构建入口和固定的直接依赖版本公开保留，见 `requirements-build.txt` 和 `build_release.py`。
