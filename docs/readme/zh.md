# BASSWIESN 6.0.0 · 🇨🇳 简体中文

[🌐 全部 28 种语言](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

用手机或电脑控制 Bose SoundTouch 收音机。BASSWIESN 在家庭网络中运行。请保持服务器开机，浏览器可以关闭。本项目独立于 Bose。

## 全新安装

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

将服务器和收音机连接到同一个专用网络。不要向互联网开放端口。下载软件包和构建 Docker 镜像需要联网。将下面的整段命令粘贴到 Bash 中。程序会先验证文件，再解压。实验性更新服务默认保持关闭。

**[已经安装？](../../SETUP_READ_HERE.md#updating-an-existing-installation)** 不要启动第二个实例。先停止现有服务，备份 `.env` + `data/`，然后按照链接中的升级说明操作。

```bash
(
set -eu
release=https://github.com/Zimbo88/BASSWIESN/releases/download/v6.0.0
archive=basswiesn-docker-release-6.0.0.tar.gz
mkdir "$HOME/basswiesn-6.0.0"
cd "$HOME/basswiesn-6.0.0"
curl -fL --retry 3 -o "$archive" "$release/$archive"
curl -fL --retry 3 -o SHA256SUMS "$release/SHA256SUMS"
sha256sum -c SHA256SUMS
tar -xzf "$archive"
cd basswiesn-release
./install.sh --no-updater
)
```

## 设置第一台收音机

1. 启动后，在浏览器中打开类似 `http://192.168.1.50:1328` 的地址。请把示例中的 IP 换成服务器的地址，而不是收音机的地址。
2. 在设置向导中手动开始搜索，核对房间和设备配置。关键更改要求型号和固件完全匹配：SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`。未知组合只能读取，不能写入。
3. 屏幕布局和开机标志都是可选项，但在兼容机型上默认已勾选。如需保留当前固件，请取消这两项。这样不会撤销以前的修改。
4. 检查预览，确认后等待每台收音机的验证结果。命令已发送不代表更改已生效。

## 播放音乐

**Easy：** 在遥控器中选择房间，检查音量后播放电台。你可以为六个预设键分配电台，也可以使用 Multiroom 将多个房间编组。编组后请再次检查各台设备的音量。

**Standard → 媒体/NAS：** 启用 [DLNA](../DLNA_GUIDE.md) 媒体库，连接媒体服务器，将曲目添加到电台列表。只要媒体库保持启用，就可以在 Easy 模式下从列表播放曲目。文件仍保存在 NAS 上。

**LAB：** [AirPlay 2](../airplay-timed-runtime.md) 仅适用于有时间限制的测试会话，不会提供常驻接收器。通过浏览器安装更新也属于实验性功能。

找不到收音机？检查网络后重新搜索。如果没有声音，请先检查音量和音源。点击 **?** 可查看当前页面的帮助。

[更新记录](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
