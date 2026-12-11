# 发布新版（给作者）

软件作者：**BY:jitian　QQ:2097004227**。发布目标为 `jitianOvo/mambo-image-source`。

## 一次性准备

1. 公开仓库 `jitianOvo/mambo-image-source` 已建立，工程包含 `.github/workflows/release.yml`。仓库存在不等于已经发布更新：还需要建立正式 Release 并准备签名附件。
2. 妥善备份本次生成的发布私钥。它保存在本机 `.git/lifecycle-manager/release-signing/jitian-release-key.pem`，不在 Git 历史内，也不会随源码 ZIP 走。**不要提交、发群或贴进 Issue。** 克隆仓库不会带回它。
3. GitHub 仓库 Settings → Secrets and variables → Actions，添加 `MAMBO_RELEASE_SIGNING_KEY_B64`。值为上述 PEM 文件原始字节的 Base64，不是公钥。不在终端打印密钥；可由本地脚本直接交给 `gh secret set` 的标准输入。
4. `release_trust.py` 是对应公钥，所有后续版本继续用同一密钥签名。丢失密钥后旧客户端无法信任新的发布者，不能只重新生成密钥就假装无缝更新。

本地构建不需要 GitHub Secret；默认读取上述私钥。也可以用环境变量 `MAMBO_SIGNING_KEY_FILE` 指向另存的私钥文件。

已安装并登录 GitHub CLI 时，可在工程根目录执行下面的命令设置 Secret（这是写入你指定仓库的操作，不会打印私钥内容）：

```powershell
$keyPath = Join-Path (Get-Location) '.git/lifecycle-manager/release-signing/jitian-release-key.pem'
$key = [Convert]::ToBase64String([IO.File]::ReadAllBytes($keyPath))
$key | gh secret set MAMBO_RELEASE_SIGNING_KEY_B64 --repo jitianOvo/mambo-image-source
Remove-Variable key
```


## 平时发布一次新版

1. 修改 `app_info.py` 的 `VERSION`，例如 `1.0.1`；更新 `docs/CHANGELOG.md`。
2. 提交代码，用同样的版本建 Tag，例如 `v1.0.1`。
3. 在 GitHub 创建正式 Release，选择这个 Tag，把本次变化写进 Release 正文。这段正文就是软件中显示的更新日志。
4. 可先在本机构建、测试，将四个附件上传到草稿 Release，核验后再发布。已带齐附件的 Release 不会重复触发构建；缺少附件时 Actions 才自动构建，需要配置签名 Secret。
5. 确认四个附件齐全后，用旧版「检查更新」验收。

必须是正式 Release，不要勾选 Pre-release。旧版只读取 GitHub 的 Latest 正式发布；维护者应确认此版本被设为 Latest。不支持仅上传 EXE 而省略签名附件。

需要的附件：

- `MamboImageSource.exe`：使用者只需下载这个文件。
- `update-manifest.json`：版本、文件大小、SHA-256 等信息。
- `update-manifest.sig`：作者私钥对清单的 Ed25519 签名。
- `SHA256SUMS.txt`：便于手动核对。

前三个附件就绪后才允许旧版下载更新。附件未上传完时显示“安装文件尚未准备完成”。不要覆盖已经发布的同版本 EXE；修改后提升版本重新发布。源码 Tag 必须对应生成该 EXE 的源码。

## 本机构建

在 Windows 64 位、Python 3.11 环境中执行：

```powershell
python -m venv .venv-build
.\.venv-build\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv-build\Scripts\python.exe setup_aria2.py
.\.venv-build\Scripts\python.exe -m unittest discover -s tests -v
.\.venv-build\Scripts\python.exe build_release.py
```

产物位于 `release/v版本号/`。构建器先检查私钥是否匹配内置公钥，再生成 EXE，最后对实际生成文件的哈希签名。已有同版本本地产物会先保存到 `build/previous/`，不默默丢掉唯一副本。

本地发布可以把四个文件作为同一个 Release 的附件上传。workflow_dispatch 也可为已存在的 Release 补构建，但不覆盖同名附件。

## 署名究竟证明什么

界面、EXE 属性和说明书负责让人看见作者；公钥签名负责让旧版识别同一发布者的新版文件。它不阻止别人修改开源软件或移除文字，也不是 Windows Authenticode 证书。镜像输出不附加记录文件，不修改镜像内容。

自动替换使用“下载 → 签名/哈希校验 → 确认重启 → 同路径替换 → 新版启动确认 → 清理旧版”。输出、缓存、私钥和工程文件不参与旧程序清理。断电等中断可能保留 `.MamboImageSource.exe.rollback-job-*`；必要时退出程序，把该恢复文件改回原 EXE 文件名。

**重要：0.9.0 没有更新器。第一步必须手动安装 1.0.0，之后的新版才会在软件里通知。**

当前内置发布公钥的 SHA-256 指纹：`4cf95b8e845a70bdaf744c01136ae3a2842ea6a8c5fcb685c07781dc7adaa6fb`。私钥不在此文档中。
