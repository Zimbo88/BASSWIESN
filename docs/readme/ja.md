# BASSWIESN 6.0.0 · 🇯🇵 日本語

[🌐 全28言語](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

**明日の朝は、ラジオの「1」を押すだけで、いつもの番組を。** BASSWIESN なら、スマホのブラウザーから Bose SoundTouch 本体の 6 つのボタンに、好きな放送局を登録できます。スマホに専用アプリを入れる必要はありません。

BASSWIESN は Bose とは独立したプロジェクトです。自宅の Raspberry Pi または Linux パソコンにインストールして使います。音楽を聴く間はその機器の電源を入れておいてください。スマホのブラウザーは閉じてもかまいません。

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="3つの部屋を表示した例"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="6局を登録したスマートフォンのリモコン"></a>
</p>

## こんな使い方ができます

- **Easy：** スマホをリモコン代わりに、部屋を選んで放送局や音量を変えられます。
- **Multiroom：** キッチンとリビングで同じ番組を一緒に流せます。グループを作ったら、各部屋の音量を確認してください。
- **本体の画面：** 対応機種では、曲名やアーティスト名、時計など、表示する内容を選べます。
- **自宅の音楽：** ネットワーク上の保存機器（NAS）にある曲も聴けます。**Standard → メディア/NAS** で [DLNA](../DLNA_GUIDE.md) ライブラリを有効にし、メディアサーバーに接続して放送局一覧に曲を 1 曲ずつ追加します。ライブラリが有効な間は Easy からも再生できます。ファイルは NAS に残ります。

## 初めて使うとき

スマホ、ラジオ、パソコンを同じホームネットワークに接続します。インストールとインターネットラジオの受信にはインターネット接続が必要です。

**[すでにお使いの場合](../../SETUP_READ_HERE.md#updating-an-existing-installation)** 2つ目のサーバーは起動しないでください。既存のサービスを停止し、`.env` + `data/` をバックアップしてから、リンク先の更新手順に従います。

<details>
<summary>Raspberry Pi またはパソコンへのインストール：必要なものとコマンド</summary>

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ディスクの空き容量 2 GiB 以上 · Bash, curl, tar, sha256sum

サーバーとラジオを同じプライベートネットワークに接続し、ポートをインターネットに公開しないでください。ダウンロードと Docker イメージの作成にはインターネット接続が必要です。次のブロックをまとめて Bash に貼り付けます。展開前にファイルを検証し、試験的な更新サービスは無効のままにします。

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
<summary>自分の機種で設定を変更できますか？</summary>

本体の重要な設定を変更するには、機種とファームウェアの組み合わせが次の条件に一致する必要があります：SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`。未確認の組み合わせでは、情報の表示のみ可能です。

</details>

## 最初の放送局を登録する

1. スマホのブラウザーで BASSWIESN を入れた機器のアドレスを開きます。例：`http://192.168.1.50:1328`。例の IP アドレスは、ラジオではなく Raspberry Pi またはパソコンのものに置き換えてください。
2. 初期設定画面で検索を開始し、設定したい部屋のラジオを選びます。
3. 対応機種では、画面表示と起動ロゴの変更に最初からチェックが入っています。選択したすべてのラジオで今のファームウェアをそのまま使う場合は、**パッチなし** を選んでください。以前に加えた変更も残ります。
4. 変更内容を確認してから実行します。再起動が終わったら、ラジオごとに確認結果を見てください。
5. **Easy** で音量を確認し、放送局を選んで聴いてみましょう。気に入った局は空いているボタンに登録します。

**音が出ないときは？** 選んだ部屋と消音設定を確認し、別の放送局も試してください。ラジオが一覧にない場合は、ネットワーク接続を確認して再検索します。**?** を押すと、その画面の説明が開きます。

**LAB：** [AirPlay 2](../airplay-timed-runtime.md) は時間を区切って試す機能です。常時使える受信機にはなりません。ブラウザーからの更新も試験段階です。

[変更履歴](../../CHANGELOG.md) · [設定ガイド](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
