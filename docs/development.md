# 開発

## exe を作る

Python 3.12 が必要（exe の起動画面に使うので，Tcl/Tk も入れる．python.org のインストーラーは，既定で入れる）．`build.bat` をダブルクリックすると `dist\Verba.exe` ができる．ビルド用の仮想環境は，リポジトリが OneDrive の中にあっても同期されないよう，OneDrive の外（`%LOCALAPPDATA%\Verba\build-venv`）に作る．`.env` や記録は exe に含まれない．

## ソースから動かす

Python 3.12 が必要．

1. このリポジトリを取得する．

2. リポジトリの直下の `.env` に Gemini の API キーを書く（書かずに起動すれば，最初に入力画面が出る）．

   ```
   GEMINI_API_KEY=xxxxxxxxxxxxxxxx
   ```

3. `setup.bat` をダブルクリックする．

   Python の仮想環境を，リポジトリが OneDrive の中にあっても同期されないよう，OneDrive の外（`%LOCALAPPDATA%\Verba\venv`）に作り，デスクトップとスタートメニューに「Verba」のショートカットを置く．

   この場合，記録などはリポジトリの直下（`sessions/`・`settings.json`・`usage.json`・`.env`・`app.log`・`webview/`）に保存される．

4. 「Verba」のショートカットから起動する．

新しい版にするときは，先にこのリポジトリの最新の内容を取得してから，`setup.bat` をもう一度実行する（入れるパッケージが増えていることがある）．パッケージを一から入れ直したいときは，`%LOCALAPPDATA%\Verba\venv` のフォルダを消してから，`setup.bat` を実行する．ソースから動かすときは，アプリは新しい版を確かめない．

環境変数 `VERBA_DATA` にフォルダを指定して起動すると，[データフォルダ](data.md#保存されるもの)の中身（記録・設定・利用回数・API キー・`app.log` など）が，すべてそのフォルダに置かれる（exe でもソースからでも効く）．試験で，ふだんの記録と分けるときに使う．

## 構成

```
app.py              起動点（ウィンドウとローカルサーバ）
build.bat           単体の exe を作る
setup.bat           ソースから動かすための仮想環境とショートカットを作る
requirements.txt    依存パッケージ
scripts/
  build.ps1         build.bat の中身
  verba.spec        exe の作り方（build.ps1 が PyInstaller に渡す．起動画面を，表示の倍率に合う画像で出す）
  exe.manifest      exe のマニフェスト（Windows が exe の画面を表示の倍率で引き伸ばさないようにする）
  setup.ps1         setup.bat の中身
  make_icon.py      ui/icon.svg から，既定の配色の ui/icon.ico と，ほかの配色の ui/icons/*.ico を作る（build.ps1 が呼ぶ）
  make_splash.py    exe が起動の間に出す起動画面（アイコンと「Verba」，その下に「起動しています」）の画像を，既定の配色で，表示の倍率ごとに作る（build.ps1 が呼ぶ）
verba/
  config.py         パス・定数・設定（アプリの版の番号，モデル・配色・翻訳の言語の一覧を含む）
  themes.py         配色の色（ui/style.css から読む）と，その色に着替えたアイコン
  errors.py         画面にそのまま出せる文言を持つ失敗
  files.py          一時ファイルに書いてから置き換える保存（同期ソフトがファイルを掴んでいる間は待つ）
  audio.py          マイクとパソコンの音声出力の同時録音（ミュートを含む），区間の切り出し，リアルタイムの文字起こしと翻訳へ渡す音
  gemini.py         Gemini API（文字起こし・固有名詞の直し・翻訳・要約）と，モデルごとの利用回数・上限・回復の時刻（usage.json）
  realtime.py       リアルタイムの文字起こしと翻訳（Gemini Live への接続・つなぎ直し・訳の発話へのまとめ）
  transcriber.py    区間の文字起こしキュー
  speaker.py        発話の話者を，二つのトラックの音量と照らして確かめる
  echo.py           スピーカーで聞いたときの回り込みを，文字起こしとリアルタイムの訳から除く
  update.py         新しい版の確認と，exe の置き換え（Releases から）
  controller.py     録音・文字起こし（作り直し・中止・版の行き来と削除）・翻訳・要約・保存の操作
  store.py          記録の保存（session.json / transcript.md），session.json の形の説明と，前の版が書いた形からの変換
  server.py         画面向けのローカル API（127.0.0.1 のみ）
ui/                 画面（HTML / CSS / JS）とアイコン（icon.svg が正本，icon.ico と icons/ はそこから生成）
docs/               README から辿る，詳しい説明
assets/             README に載せる画像
```

## リリース

1. **版の番号を上げる**：版の番号は `verba/config.py` の `VERSION` の一か所にだけある．設定の窓・`app.log`・exe のプロパティ（`scripts/build.ps1` が読む）はここから取り，exe はこれを GitHub の最新のリリースのタグと比べる．1.0 より前は，記録の形（`verba/store.py` の `SCHEMA`）を変えた版も，二つ目の数を上げる．番号を変えるだけのコミットを，`chore(release): bump version to 0.6.1` のような題で作る．
2. **タグを付ける**：そのコミットに，注釈付きのタグ `v<版>`（例：`v0.6.1`）を付ける．タグの文は，リリースの題と同じにする．アプリは `v0.6.1` の形のタグ（`v` の無い `0.6.1` も）だけを版と見なし，`-beta` などの付いたタグは無視する．
3. **exe を作る**：`build.bat` で `dist\Verba.exe` を作る．
4. **GitHub でリリースを作る**：タグ `v<版>` から作り，題を「v0.6.1 — 話者の取り違えの直し」のように，版の番号と「 — 」と，その版の中身の短い言葉にする（更新の知らせは，題の「 — 」の後を版の名として出す）．`dist\Verba.exe` を，名を変えずに `Verba.exe` として添える．下書きや pre-release にはしない（アプリは GitHub の `releases/latest` を見る）．

アプリからの更新は，`verba/update.py` が起動のたびに最新のリリースを確かめて行う．そのリリースに `Verba.exe` が無いか，GitHub がそのファイルに付ける SHA-256 の値（`digest`）が無いと，更新を知らせない．知らせの「変更点を見る」は，リリースのページを開く．

コミットメッセージは英語で書き，リリースノートは日本語で書く．リリースノートは，次の順に並べる．

- 冒頭の 1 段落：その版の中身と，前の版で作った記録が開けるか．
- 「入手」：アプリから更新できる人（v0.4.0 以降を使っている人．「更新して再起動」と，設定の窓の左下の「<版> に更新」）と，手で `Verba.exe` を置き換える人（v0.3.0 まで）を分けて書く．
- 「前の版へ戻すとき」：戻すときに消えるもの・残るもの（記録の形を変えた版なら，残る `session.schema<番号>.json` と戻し方．[前の版に戻したとき](data.md#前の版に戻したとき)）と，設定のうち忘れられるもの．
- 「機能」「改善」「修正」：ボタンの名は画面のとおりに書き，増える Gemini の利用回数があれば書く．
- 末尾に，前の版のタグとの比較へのリンク（`**Full Changelog**: https://github.com/tomoking2004/verba/compare/v0.6.0...v0.6.1`）．
