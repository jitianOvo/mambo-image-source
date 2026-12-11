# 开发说明

## 项目结构

| 文件 / 目录 | 用途 |
| --- | --- |
| `app.py`、`launch.pyw`、`start.bat` | 图形界面和启动入口 |
| `xiaomi_ui.py`、`xiaomi_worker.py` | 多品牌目录界面、后台任务，保留原文件名 |
| `catalog.py`、`presentation.py` | 目录解析、机型分组与搜索 |
| `brand_catalog.py` | 紫罗兰开放目录、联想 MTM、OPUSROM 公开目录适配 |
| `cache_store.py` | 有有效期的本地缓存 |
| `source_health.py`、`downloader.py` | 线路检查、故障冷却和切换 |
| `aria_engine.py`、`setup_aria2.py` | aria2 分区数据桥接与校验安装 |
| `ui_theme.py`、`download_status.py` | 现代主题与两页共用的进度文案 |
| `direct_links.py`、`extractor.py`、`zstd_codec.py` | 直链处理和分区提取 |
| `app_icons.py`、`assets/` | 窗口身份和图标 |
| `tests/` | 自动检查及必要的测试样本 |

运行后生成的 `cache/`、`outputs/` 不提交到 Git。开发工作台里可能还有 `archive/`，它是本地旧备份，不是程序运行所需文件，也不在公开仓库里。

## 本地运行

```powershell
python -m pip install -r requirements.txt
python setup_aria2.py
python app.py
python -m unittest discover -s tests -v
```

主要验证环境为 Windows、Python 3.11、Tk 8.6。测试需有可用桌面，会启动真实 Tk 窗口和工作子进程。通常不需要外网；HTTP 行为使用回环地址上的本地服务。Windows 图标测试在其他系统会跳过。

## 提取方式

服务器需要支持 HTTP Range。先读取 ZIP 目录，找到未加密、未整体压缩的 `payload.bin`，再读取清单和目标分区的数据块。结果按包内 SHA-256 校验，并复核落盘文件。它不是完整 OTA 厂商签名认证。

目前只提供 `boot`、`init_boot`，支持 REPLACE、BZIP2、XZ、Zstandard、ZERO 等已实现的还原操作。需要旧分区数据的增量操作会报不支持，不会猜测或补出镜像。服务器忽略 Range 时，不改为下载整包。

## aria2 引擎

索引和清单仍由原来的 Range 读取器负责。选中分区后，将其操作块映射成一个本地虚拟文件，监听随机回环端口和不可预测的任务路径。aria2 只接触这个虚拟文件，以最多 4 路连接读取；桥接层将每段映射到固件中的精确位置，单次上游请求最多 1 MiB，核对 206、Content-Range、文件大小和 ETag。它不是开放代理，也没有向 aria2 暴露整包 URL、临时签名或 RPC。

并发请求在发出前共享预留流量预算，失败和重复请求已经接收的数据也计入流量。主界面的目标进度统计虚拟分区数据，另列本次总接收量；后者还包含清单和重试数据，两者不是同一个数字。aria2 结束后仍须通过原有操作块、分区和落盘哈希校验。

Windows 优先使用 `tools/aria2/aria2c.exe`，其次查 PATH。可用 `MAMBO_ARIA2` 指定绝对路径，设为 `disabled` 可验证内置引擎。缺少 aria2 时明确显示内置引擎，不后台安装。安装脚本固定官方 1.37.0 x64 包并核对 Microsoft winget 清单中的 SHA-256；二进制不进入 Git。

临时文件位于 `cache/aria2/job-*`，只清理当前任务明确创建的目录。Windows 停止任务使用所属进程树；aria2 还启用 `--stop-with-process`，避免父进程意外退出后持续下载。进程强制结束或整机异常仍可能留下临时目录，不把它们当成已完成镜像。

真实 aria2 测试需要安装引擎，或设置 `MAMBO_ARIA2`。未安装时相应测试明确跳过，不能把跳过结果当作引擎验证通过。常规回归的上游使用本地 HTTP 服务，不下载真实固件。

## 分区与主题

`PartitionUnavailable` 独立于网络错误处理。它只在读取实际清单后产生，界面显示缺失分区和可选项，不自动下载另一个分区，也不按 ROM 名称、Android 升级版本或猜测的内核号禁用 `init_boot`。

主题依赖 `sv-ttk==2.6.1`，采用浅色磨砂视觉；Windows 11 尝试启用系统 Mica 标题栏和圆角，不改变全窗口透明度，不保证 Tk 的不透明内容区域具有真实背景模糊。按钮保留键盘焦点与导航，只移除虚线布局元素。

命令行也可以使用：

```powershell
python extractor.py "完整OTA直链" -p init_boot -o "outputs/my-phone"
python extractor.py "完整OTA直链" -p boot -o "outputs/my-phone-boot"
```

## 缓存和线路

目录 HTML 及解析结果保存 6 小时；成功的线路检查保存 5 分钟。只缓存元信息和小样本检查结果，不缓存完整 ROM。手动刷新跳过相应缓存，旧缓存回退不续期。派生目录和线路探测缓存分别保留最多 512 条磁盘记录，每个缓存对象最多 128 条内存记录。

普通任务复用近期检查，或只检查到第一个可用源；显式复检才检查全部候选。每源最多读取 192 KiB 样本。切源时核对大小和头尾样本，实际分区读取继续检查范围、ETag 和哈希。

默认源顺序来自开发时的小样本检查，不代表所有网络下的速度排名。失败源会按既有规则暂时冷却；「重新检查」可以恢复。

其他品牌通过 `FirmwareCatalog` 分派，不改变小米目录的数据和缓存契约。切换品牌只读取当前品牌机型，选手机后才读取版本，不全量扫描所有机型的固件。OPUSROM 的公开数据按品牌共用一次下载，派生版本缓存沿用该数据的获取时间，避免层层缓存延长有效期。

紫罗兰下载链接和联想当前包在点击时重新获取，不写入六小时目录缓存。选择记录会与当前目录核对，不能让界面传入的型号覆盖来源查询；联想只接受匹配 MTM 的结果，版本变化要求刷新。签名查询串保持原样，中文路径仅做 URL 编码。

下载请求头只接受 `User-Agent` 和 `Referer`，拒绝换行、Cookie、Authorization 等未支持的字段；Referer 去除片段。小样本检查和实际分区请求使用同一组请求头，线路缓存也按请求头隔离。测速可识别 ZIP、GZIP、7z、RAR；这不表示分区提取支持这些所有格式。

OPUSROM 仅解码已观察到的静态 JavaScript JSON 包装，不执行脚本，不实现其登录、人机验证或 `/api/resolve` 流程。对应版本标记 `website_only`，界面禁用分区按钮并提供网站入口。来源和接入边界见 [目录来源](SOURCES.md)。

测试或独立运行时可用以下环境变量隔离状态：

- `MAMBO_CATALOG_CACHE`：目录缓存位置。
- `MAMBO_SOURCE_HEALTH`：线路健康记录文件；同目录保存线路检查缓存。

## 提交前

跑受影响的测试；修改下载或界面公共路径时跑完整测试。不要提交 `outputs`、缓存、私钥、账号信息、完整临时签名链接或本机运行日志。真实包测试记录可以留在本地，公开测试只保留所需样本。

## 1.0.0 单文件与更新

`entry.py` 分派 GUI、提取工作进程和独立更新助手；冻结环境下使用同一个 EXE，不调用外部 Python。`runtime_paths.py` 区分程序目录、内嵌资源和持久缓存。

`output_layout.py` 统一输出名称；目录选择来自已选固件，直链来自 OTA 元数据。`app_services.py` 提供署名、帮助和更新 UI；网络与下载使用后台线程，Tk 只在主线程刷新。

`updates.py` 读取 GitHub 正式 Release，验证 Ed25519 清单后按清单限制下载字节数，并核对 SHA-256。`update_install.py` 的助手副本等待原进程退出，用同目录临时文件替换；新进程回传 nonce、版本和哈希后才删除旧版。超时或启动失败时尝试原子恢复。清理仅允许此次任务的固定文件名，不递归删除程序目录、缓存或输出。

构建和发布步骤见 [RELEASING.md](RELEASING.md)。签名私钥不进入 Git；仓库仅保存公钥。更新失败会保留恢复材料；磁盘断电等中断不等同于已完成自动回滚，可从同目录 `.MamboImageSource.exe.rollback-job-*` 恢复旧 EXE。
