# BASSWIESN 6.0.0 · 🇹🇼 繁體中文

[🌐 全部 28 種語言](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

**明天早上，只要按一下喇叭上的 1 號鍵，就能聽到喜歡的電台。** 今天先用手機瀏覽器開啟 BASSWIESN，把電台存到 Bose SoundTouch 機身的六個預設鍵上。手機不必另外安裝 App。

BASSWIESN 是獨立專案，與 Bose 沒有隸屬關係。它在家裡的 Raspberry Pi 或 Linux 電腦上執行。聽音樂時，這台裝置要保持開機，手機瀏覽器則可以關閉。

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="三個房間的範例畫面"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="已儲存六個電台的手機遙控器"></a>
</p>

## 平常可以怎麼用？

- **Easy：** 把手機當成遙控器，選擇房間、切換電台、調整音量。
- **Multiroom：** 把廚房和客廳的喇叭設為同一群組，兩個房間就能一起聽同一個節目。設定後請再確認各個房間的音量。
- **喇叭螢幕：** 如果機型支援，可以選擇顯示歌名、歌手或時鐘等資訊。
- **自己的音樂：** 如果家裡的網路儲存裝置（NAS）裡有歌曲，可以在 **Standard → 媒體/NAS** 啟用 [DLNA](../DLNA_GUIDE.md) 媒體庫，連上媒體伺服器，再將歌曲逐首加入電台清單。只要媒體庫維持啟用，就能在 Easy 模式下從清單播放這些歌曲。檔案仍保留在 NAS 上。

## 第一次安裝

請將手機、喇叭和電腦連到同一個家用網路。安裝軟體和收聽網路電台時需要連上網際網路。

**[已經安裝了嗎？](../../SETUP_READ_HERE.md#updating-an-existing-installation)** 請勿啟動第二個執行個體。先停止現有服務，備份 `.env` + `data/`，再依連結中的升級說明操作。

<details>
<summary>在 Raspberry Pi 或電腦上安裝：準備工作與指令</summary>

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · 至少 2 GiB 可用磁碟空間 · Bash, curl, tar, sha256sum

將伺服器和收音機連到同一個私人網路。請勿對外開放連接埠。下載套件和建置 Docker 映像檔需要網際網路連線。將下方整段指令貼入 Bash。程式會先驗證檔案再解壓縮，實驗性的更新服務則維持停用。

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
<summary>我的喇叭可以設定嗎？</summary>

若要變更喇叭的重要設定，機型和韌體版本必須完全相符：SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`。尚未確認的組合只能查看資訊，無法變更設定。

</details>

## 試著儲存第一個電台

1. 用手機瀏覽器開啟安裝了 BASSWIESN 的裝置網址，例如 `http://192.168.1.50:1328`。把範例中的 IP 位址換成 Raspberry Pi 或電腦的 IP 位址，別填喇叭的位址。
2. 在設定精靈中開始搜尋，確認找到的是您要設定的房間裡的喇叭。
3. 支援的機型預設會勾選變更螢幕顯示和開機標誌。若想讓所有選取的喇叭維持現有韌體，請選擇 **不安裝修補程式**。之前做過的變更也會保留。
4. 先預覽要變更的項目，再確認執行。等喇叭重新啟動後，逐一查看每台裝置的驗證結果。
5. 在 **Easy** 模式下確認音量，選個電台試聽。喜歡的話，就把它存到尚未使用的預設鍵上。

**聽不到聲音？** 請確認選對了房間，檢查是否開啟靜音，再試試別的電台。找不到喇叭時，請檢查網路連線並重新搜尋。點選 **?** 可查看目前頁面的說明。

**LAB：** [AirPlay 2](../airplay-timed-runtime.md) 僅供限時測試，無法讓喇叭成為隨時可用的 AirPlay 2 接收器。透過瀏覽器安裝更新的功能也還在測試中。

[更新紀錄](../../CHANGELOG.md) · [設定指南](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
