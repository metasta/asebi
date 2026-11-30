> [!IMPORTANT]
> このリポジトリは馬酔木明朝の旧版です。新版は [metasta/asebi-mincho](https://github.com/metasta/asebi-mincho) で配布中です。

# 馬酔木明朝 Asebi Mincho

フォント本体は[馬酔木明朝のサイト](https://metasta.github.io/asebi/)からダウンロードできます

## Build

1. 必要なもの
  - `sh`, `tr`, `sort`, `awk` などの基本 UNIX コマンド群
  - Adobe Font Development Kit for Opentype ([www.adobe.com](http://www.adobe.com/jp/devnet/opentype/afdko.html))
  - Python 3 と FontTools（`python3 -m pip install fonttools`）
  - IPAmj の縮小には、提供終了した AFDKO `IS` の代わりに FontTools による座標変換を使用します。旧 `IS` の字形と完全に一致するとは限りません。
2. `src` ディレクトリに以下のフォントを入れる
  - sammin.otf ([三番明朝 - www.akenotsuki.com](http://www.akenotsuki.com/eyeben/font/sammin.html))
  - otagi.otf ([愛宕明朝 - www.akenotsuki.com](http://www.akenotsuki.com/eyeben/font/otagi.html))
  - ipamjm.ttf ([IPAmj明朝 - mojikiban.ipa.go.jp](http://mojikiban.ipa.go.jp/1300.html))
3. `kyuji-map-*.txt` を適宜改訂する。以下を駆使する
  - [新字源字形表](https://github.com/metasta/shinjigen-glyph)
  - [IPA MJ 文字情報検索システム(簡易版)](http://mojikiban.ipa.go.jp/search/)
  - [glyphwiki](http://glyphwiki.org/)
4. `make` して完成

        % make

## License

この馬酔木明朝作成用プログラムを MIT ライセンスのもとで公開します

（フォント本体には [IPA フォントライセンス v1.0](http://ipafont.ipa.go.jp/ipa_font_license_v1.html) が適用されます）
