# BASSWIESN 6.0.0 · 🇯🇵 日本語

[🌐 全28言語](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

スマートフォンやパソコンから Bose SoundTouch を操作できます。BASSWIESN は家庭内のネットワークで動作します。サーバーは起動したままにしてください。ブラウザーは閉じても構いません。Bose とは独立したプロジェクトです。

## 新規インストール

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

サーバーとラジオを同じプライベートネットワークに接続し、ポートをインターネットに公開しないでください。ダウンロードと Docker イメージの作成にはインターネット接続が必要です。次のブロックをまとめて Bash に貼り付けます。展開前にファイルを検証し、試験的な更新サービスは無効のままにします。

**[すでにお使いの場合](../../SETUP_READ_HERE.md#updating-an-existing-installation)** 2つ目のサーバーは起動しないでください。既存のサービスを停止し、`.env` + `data/` をバックアップしてから、リンク先の更新手順に従います。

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

## 最初のラジオを設定する

1. 起動後に `http://192.168.1.50:1328` などを開きます。例の IP アドレスは、ラジオではなくサーバーのアドレスに置き換えてください。
2. 初期設定画面で検索を開始し、部屋と機器のプロファイルを確認します。重要な変更には完全一致が必要です：SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`。未確認の組み合わせは読み取り専用です。
3. 画面レイアウトと起動ロゴの変更は任意ですが、対応機種では初期状態で選択されています。現在のファームウェアを維持するには両方のチェックを外します。過去の変更は元に戻りません。
4. プレビューを確認して実行し、ラジオごとの結果を待ちます。コマンドを送信しただけでは変更の完了を確認できません。

## 音楽を聴く

**Easy：** リモコンで部屋を選び、音量を確認してから放送局を選びます。6個のプリセットボタンに局を登録したり、Multiroom で複数の部屋をまとめたりできます。グループ作成後は各機器の音量を再確認してください。

**Standard → メディア/NAS：** [DLNA](../DLNA_GUIDE.md) ライブラリを有効にし、メディアサーバーに接続して曲を放送局一覧に追加します。有効な間は Easy でも一覧から再生できます。ファイルは NAS に残ります。

**LAB：** [AirPlay 2](../airplay-timed-runtime.md) は時間制限のあるテスト用です。常時利用できる受信機にはなりません。ブラウザーからの更新プログラムのインストールも試験段階です。

ラジオが見つからない場合は、ネットワークを確認して再検索します。音が出ない場合は、音量と入力ソースを確認してください。**?** で現在の画面のヘルプを開けます。

[変更履歴](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
