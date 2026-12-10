# 开发说明

## 项目结构

| 文件 / 目录 | 用途 |
| --- | --- |
| `app.py`、`launch.pyw`、`start.bat` | 图形界面和启动入口 |
| `xiaomi_ui.py`、`xiaomi_worker.py` | 小米目录界面、后台任务 |
| `catalog.py`、`presentation.py` | 目录解析、机型分组与搜索 |
| `cache_store.py` | 有有效期的本地缓存 |
| `source_health.py`、`downloader.py` | 线路检查、故障冷却和切换 |
| `direct_links.py`、`extractor.py`、`zstd_codec.py` | 直链处理和分区提取 |
| `app_icons.py`、`assets/` | 窗口身份和图标 |
| `tests/` | 自动检查及必要的测试样本 |

运行后生成的 `cache/`、`outputs/` 不提交到 Git。开发工作台里可能还有 `archive/`，它是本地旧备份，不是程序运行所需文件，也不在公开仓库里。

## 本地运行

```powershell
python -m pip install -r requirements.txt
python app.py
python -m unittest discover -s tests -v
```

主要验证环境为 Windows、Python 3.11、Tk 8.6。测试需有可用桌面，会启动真实 Tk 窗口和工作子进程。通常不需要外网；HTTP 行为使用回环地址上的本地服务。Windows 图标测试在其他系统会跳过。

## 提取方式

服务器需要支持 HTTP Range。先读取 ZIP 目录，找到未加密、未整体压缩的 `payload.bin`，再读取清单和目标分区的数据块。结果按包内 SHA-256 校验，并复核落盘文件。它不是完整 OTA 厂商签名认证。

目前只提供 `boot`、`init_boot`，支持 REPLACE、BZIP2、XZ、Zstandard、ZERO 等已实现的还原操作。需要旧分区数据的增量操作会报不支持，不会猜测或补出镜像。服务器忽略 Range 时，不改为下载整包。

命令行也可以使用：

```powershell
python extractor.py "完整OTA直链" -p init_boot -o "outputs/my-phone"
python extractor.py "完整OTA直链" -p boot -o "outputs/my-phone-boot"
```

## 缓存和线路

目录 HTML 及解析结果保存 6 小时；成功的线路检查保存 5 分钟。只缓存元信息和小样本检查结果，不缓存完整 ROM。手动刷新跳过相应缓存，旧缓存回退不续期。派生目录和线路探测缓存分别保留最多 512 条磁盘记录，每个缓存对象最多 128 条内存记录。

普通任务复用近期检查，或只检查到第一个可用源；显式复检才检查全部候选。每源最多读取 192 KiB 样本。切源时核对大小和头尾样本，实际分区读取继续检查范围、ETag 和哈希。

默认源顺序来自开发时的小样本检查，不代表所有网络下的速度排名。失败源会按既有规则暂时冷却；「重新检查」可以恢复。

测试或独立运行时可用以下环境变量隔离状态：

- `MAMBO_CATALOG_CACHE`：目录缓存位置。
- `MAMBO_SOURCE_HEALTH`：线路健康记录文件；同目录保存线路检查缓存。

## 提交前

跑受影响的测试；修改下载或界面公共路径时跑完整测试。不要提交 `outputs`、缓存、私钥、账号信息、完整临时签名链接或本机运行日志。真实包测试记录可以留在本地，公开测试只保留所需样本。
