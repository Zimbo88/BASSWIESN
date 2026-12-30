# BASSWIESN 6.0.0 · 🇹🇼 繁體中文

[🌐 全部 28 種語言](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

用手機或電腦操作 Bose SoundTouch 收音機。BASSWIESN 在家用網路中執行。請讓伺服器保持開機，瀏覽器則可以關閉。本專案與 Bose 無隸屬關係。

## 全新安裝

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

將伺服器和收音機連到同一個私人網路。請勿對外開放連接埠。下載套件和建置 Docker 映像檔需要網際網路連線。將下方整段指令貼入 Bash。程式會先驗證檔案再解壓縮，實驗性的更新服務則維持停用。

**[已經安裝了嗎？](../../SETUP_READ_HERE.md#updating-an-existing-installation)** 請勿啟動第二個執行個體。先停止現有服務，備份 `.env` + `data/`，再依連結中的升級說明操作。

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

## 設定第一台收音機

1. 啟動後，在瀏覽器開啟類似 `http://192.168.1.50:1328` 的網址。請將範例中的 IP 換成伺服器的位址，而非收音機的位址。
2. 在設定精靈中手動開始搜尋，確認房間和裝置設定檔。重要變更需要機型與韌體完全相符：SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`。未知的組合僅供讀取。
3. 螢幕配置和開機標誌都是選用項目，但相容機型預設會勾選。若要保留目前的韌體，請取消這兩個選項。這不會復原先前的變更。
4. 檢查預覽，確認後等待每台收音機的驗證結果。送出指令不代表變更已生效。

## 播放音樂

**Easy：** 在遙控器中選擇房間，確認音量後播放電台。你可以為六個預設鍵指定電台，也可以使用 Multiroom 將多個房間組成群組。建立群組後請再次確認各裝置的音量。

**Standard → 媒體/NAS：** 啟用 [DLNA](../DLNA_GUIDE.md) 媒體庫，連接媒體伺服器，將歌曲加入電台清單。只要媒體庫維持啟用，即可在 Easy 模式下從清單播放歌曲。檔案仍存放在 NAS 上。

**LAB：** [AirPlay 2](../airplay-timed-runtime.md) 僅提供有時間限制的測試，不會建立常駐接收器。透過瀏覽器安裝更新也屬於實驗性功能。

找不到收音機？檢查網路後重新搜尋。若聽不到聲音，請先檢查音量和音源。按下 **?** 即可查看目前頁面的說明。

[更新紀錄](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
