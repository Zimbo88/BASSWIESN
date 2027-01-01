# BASSWIESN 6.0.0 · 🇨🇳 简体中文

[🌐 全部 28 种语言](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

**明早按一下音箱上的 1 号键，就能听到喜欢的电台。** 今天只要打开手机浏览器，就可以用 BASSWIESN 把电台存到 Bose SoundTouch 机身的六个预设键上。手机不用安装专门的应用。

BASSWIESN 是独立项目，与 Bose 没有隶属关系。它运行在家里的树莓派（Raspberry Pi）或 Linux 电脑上。听音乐时，这台设备需要保持开机，手机浏览器可以关掉。

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="三个房间的示例画面"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="已保存六个电台的手机遥控器"></a>
</p>

## 平时怎么用

- **Easy：** 把手机当遥控器，选择房间、切换电台、调节音量。
- **Multiroom：** 把厨房和客厅的音箱组成一组，在两个房间听同一个节目。组好后请再检查各个房间的音量。
- **音箱屏幕：** 如果机型支持，可以选择显示歌名、歌手或时钟等信息。
- **自己的音乐：** 如果家里的网络存储设备（NAS）里有歌曲，可以在 **Standard → 媒体/NAS** 中启用 [DLNA](../DLNA_GUIDE.md) 媒体库，连接媒体服务器，再把歌曲逐首添加到电台列表。只要媒体库保持启用，就能在 Easy 模式下从列表播放这些歌曲。文件仍在 NAS 上。

## 第一次安装

让手机、音箱和电脑连接到同一个家庭网络。安装软件和收听网络电台时需要连接互联网。

**[已经安装？](../../SETUP_READ_HERE.md#updating-an-existing-installation)** 不要启动第二个实例。先停止现有服务，备份 `.env` + `data/`，然后按照链接中的升级说明操作。

<details>
<summary>在树莓派或电脑上安装：准备工作和命令</summary>

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · 至少 2 GiB 可用磁盘空间 · Bash, curl, tar, sha256sum

将服务器和收音机连接到同一个专用网络。不要向互联网开放端口。下载软件包和构建 Docker 镜像需要联网。将下面的整段命令粘贴到 Bash 中。程序会先验证文件，再解压。实验性更新服务默认保持关闭。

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

</details>

<details>
<summary>我的音箱可以设置吗？</summary>

要更改音箱的关键设置，机型和固件版本必须完全匹配：SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`。未确认的组合只能查看信息，不能更改设置。

</details>

## 试着保存第一个电台

1. 用手机浏览器打开安装了 BASSWIESN 的设备地址，例如 `http://192.168.1.50:1328`。把示例中的 IP 地址换成树莓派或电脑的 IP 地址，不要填音箱的地址。
2. 在设置向导中启动搜索，确认找到的是目标房间里的音箱。
3. 在支持的机型上，更改屏幕显示和开机标志这两个选项默认已勾选。如果想让所有选中的音箱保留现有固件，请选择 **不安装补丁**。之前做过的修改也会保留。
4. 先预览要更改的内容，再确认。等待音箱重启，逐台查看验证结果。
5. 在 **Easy** 模式下检查音量，选一个电台试听。喜欢的话，把它存到一个空闲的预设键上。

**没有声音？** 确认选对了房间，检查是否静音，再试试其他电台。如果找不到音箱，请检查网络连接后重新搜索。点 **?** 可查看当前页面的帮助。

**LAB：** [AirPlay 2](../airplay-timed-runtime.md) 只用于限时测试，不会让音箱变成随时可用的 AirPlay 2 接收器。通过浏览器安装更新的功能也还在试验中。

[更新记录](../../CHANGELOG.md) · [设置指南](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
