# 第三方素材与数据

代码许可证只覆盖本项目代码与项目自行编写的文档，不覆盖下面的第三方素材和数据。

- `assets/icon-source.jpg`：维护者提供的图标原图。`icon.ico`、`icon.png`、`logo.png` 是它的等比缩放/格式转换版本；这里不额外授予该图片的许可。界面截图也包含此图标。
- `tests/fixtures/xiaomirom/`：来自 XiaomiROM 公共页面的测试快照，用于检查机型与版本解析，不是实时目录。目录来源为 https://xiaomirom.com/series/ ，具体机型与版本页面链接保留在快照中。
- `tests/fixtures/allawn/`、`tests/fixtures/vivo/`：从公开固件中取得、供解析测试使用的清单或元数据。它们不是完整固件，也不是镜像文件；没有包含真实临时下载凭据。
- `zstandard`：通过 `requirements.txt` 安装的第三方依赖，按其自身许可证使用，不在仓库内打包其源码或二进制。

软件从固件目录和提供的下载链接读取内容，不附带厂商 ROM，也不是手机厂商的官方工具。

## 目录适配参考

`brand_catalog.py` 中的紫罗兰公开 API 调用契约、联想 MTM 查询方式和四个 Y700 型号映射，参考 [Smart-Paocai/VioletToolBox](https://github.com/Smart-Paocai/VioletToolBox) 的 `RomDownload.cs`，版本固定为 `3ad0c3177118fe7badce738da041c24552dc2747`。上游采用 GPL-3.0-or-later。本项目以 Python 实现适配，继续以 GPL-3.0-only 发布；未打包上游 EXE，也未复制其旧接口凭据或签名逻辑。

OPUSROM 的机型与版本在运行时从其公开静态目录读取，不在仓库内附带整个目录或网站脚本。相关请求路径和范围见 [目录来源](docs/SOURCES.md)。
