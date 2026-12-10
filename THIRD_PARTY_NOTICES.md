# 第三方素材与数据

代码许可证只覆盖本项目代码与项目自行编写的文档，不覆盖下面的第三方素材和数据。

- `assets/icon-source.jpg`：维护者提供的图标原图。`icon.ico`、`icon.png`、`logo.png` 是它的等比缩放/格式转换版本；这里不额外授予该图片的许可。界面截图也包含此图标。
- `tests/fixtures/xiaomirom/`：来自 XiaomiROM 公共页面的测试快照，用于检查机型与版本解析，不是实时目录。目录来源为 https://xiaomirom.com/series/ ，具体机型与版本页面链接保留在快照中。
- `tests/fixtures/allawn/`、`tests/fixtures/vivo/`：从公开固件中取得、供解析测试使用的清单或元数据。它们不是完整固件，也不是镜像文件；没有包含真实临时下载凭据。
- `zstandard`：通过 `requirements.txt` 安装的第三方依赖，按其自身许可证使用，不在仓库内打包其源码或二进制。

软件从固件目录和提供的下载链接读取内容，不附带厂商 ROM，也不是手机厂商的官方工具。
