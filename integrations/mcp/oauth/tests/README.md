# 仮想パスキーで 2 つの経路を比較する

空の DB から初回ログイン、パスキー再認証、CIMD、OAuth の同意、ツール実行、トークン更新までを確認します。実際の ChatGPT アカウント、秘密鍵、DNS 登録、Kaggle、Docker は不要です。

| 構成要素 | 試験で使うもの |
| --- | --- |
| 認証 | Pocket ID v3.5.0 の公式バイナリ、初回起動と API 登録の Python 関数、Chromium の仮想 WebAuthn 認証器 |
| サイト | `id.example.org`、`search.example.org`、`client.example.org` を隔離環境のループバックに限定。Caddy の実際のルートと一時証明書 |
| MCP | このリポジトリの Go ゲートウェイと Python MCP。`/config` と `/search` は固定データを返す HTTP サーバー |
| クライアント | ローカルの CIMD クライアント。認可コードと PKCE S256、トークン更新を実行。ChatGPT 本体と外向きの CIMD 中継は試験範囲外 |

## 準備

**新しい試験専用のコピーと、秘密情報を置いていない使い捨ての Linux 環境を使います。** 本番コピーの設定は変更しません。以下は Bash、Python 3.12、venv、Go 1.27.5、curl、OpenSSL、Chromium の実行に必要なライブラリ、Caddy 2.8 以降、`systemd-socket-activate`、iproute2、util-linux、sudo がある環境用です。事前準備にはネットワークを使います。実行者は一般ユーザーです。

Ubuntu 24.04 では `python3.12-venv` を用意します。標準の Go 1.22 と Caddy 2.6.2 は古いため、[配布先とバージョン確認](../SETUP.md#1-必要なものと取得先) を参照してください。`go.mod` の最低要件は Go 1.27.5 です。Go の自動選択はモジュールのディレクトリで確認します。試験の Caddy は一般ユーザーとして直接起動するので、サービスへの登録は不要です。

```bash
mkdir -p "$HOME/mcp-lab"
cd "$HOME/mcp-lab"
git clone --single-branch --branch main https://github.com/TakashiSasaki/pocket-id-deploy.git
git clone --single-branch --branch codex/local-enhancements https://github.com/TakashiSasaki/searxng.git
export LAB="$PWD"
bash pocket-id-deploy/fetch-binary.sh "$LAB"
cd searxng/integrations/mcp
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip check
cd oauth
python3 -m venv .venv
.venv/bin/python -m pip install 'playwright==1.66.1'
go env GOVERSION GOTOOLCHAIN
caddy version
.venv/bin/python -m playwright install-deps --dry-run chromium
```

最後のコマンドは OS 依存パッケージの確認です。不足時は一覧を確認し、使い捨て環境で必要に応じて [Playwright の依存パッケージ導入](https://playwright.dev/python/docs/browsers) を行います。`.venv/bin/python -m playwright install-deps chromium` は管理者権限を求め、OS にパッケージを追加します。

```bash
.venv/bin/python -m playwright install chromium
export CHROME=$(.venv/bin/python -c 'from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print(p.chromium.executable_path); p.stop()')
test -x "$CHROME"
go mod download
go mod verify
python3 -IB configure.py --pocket-id "$LAB/pocket-id-deploy" \
  --auth-host id.example.org --mcp-host search.example.org \
  --proxy-group caddy --app-name 'Example Auth' --apply
```

2 つの `.venv` は別です。ブラウザーが既にある場合はインストールを省き、`CHROME` に実行可能ファイルの絶対パスを指定できます。ラッパーを使うブラウザーや Snap 版では追加の名前空間が必要になる場合があります。

このテストは [Playwright の既定値](https://playwright.dev/python/docs/api/class-browsertype#browser-type-launch-option-chromium-sandbox) を使うため、Chromium 独自のサンドボックスは無効です。テスト用のローカルページだけを開きます。ホストのファイルシステム全体を隔離する仕組みではないため、秘密情報のない環境で実行してください。Ubuntu の AppArmor を無効にする必要はありません。管理ポリシーで名前空間の作成が許可されない場合は、専用の仮想マシンか下記の単体試験を使用します。

## 実行

[run-isolated.sh](run-isolated.sh) を確認の上、同じシェルで実行します。最初に `--check` で試験ドメインを確認し、ゲートウェイと [Go の結合テスト](../integration_test.go) をビルドします。次に `sudo unshare` でネットワーク、マウント、PID を分離します。ループバックの有効化、443 番の待ち受け設定、専用 tmpfs と名前解決の準備だけが管理者権限で動きます。`setpriv` で通常ユーザーに戻してから [isolated.py](isolated.py) を開始します。ホストの設定ファイル、常駐サービス、トンネルは変更しません。

```bash
cd "$LAB/searxng/integrations/mcp/oauth"
bash tests/run-isolated.sh "$LAB/pocket-id-deploy" "$LAB/pocket-id" "$(command -v caddy)" "$CHROME"
```

名前空間を作れない環境では、権限昇格なしの [単体試験](../SETUP.md#3-テストして配備元を固定する) を使ってください。隔離の検査を外して通常のホストで `isolated.py` を実行しないでください。ブラウザーは試験環境の自己署名証明書を許容します。Python、Pocket ID とゲートウェイには試験用の信頼先を渡します。

## 成功条件

- 管理者がいない DB は通常起動の検査で拒否され、初回作成後は通ります。最初のセッションが失効し、外部向けのセットアップ画面と管理用 MCP、ヘルスチェックは `404` です。
- ワンタイムコードで仮想パスキーを登録し、Cookie を消してパスキーでサインインします。管理画面でコピーした ID と UserInfo の `sub` が一致します。
- [トークン不要の確認ツール](../DISCOVERY.md) が 12 回連続で成功します。MCP サイトの一時アクセスログには前後の確認用の `200` と `404` だけが残ります。リクエスト内容と応答ヘッダーを記録から除き、試験終了時に破棄します。Fail2Ban やホストのファイアウォールは操作しません。
- IP 経路は許可元 `200`、許可外 `403`。OAuth 経路はトークンなしと ID トークンが `401`、正しいトークンでも許可リスト外なら `403` です。
- `initialize` が返すサイトとアイコンを検査します。OAuth 専用の `_meta.securitySchemes` だけを除いて `tools/list` の定義全体を比較します。両ツールで固定データに対する構造化結果を比較し、検索ごとの `request_id` は除きます。
- 更新後にも `tools/list` が成功します。試験用の `JWKS`、`Subject`、`Token`、`IDToken` は [TestIsolatedGrant](../integration_test.go) へ匿名パイプで渡します。実際のトークンを入力する必要はありません。
- 最終行は `Isolated verification passed.` です。失敗時は直前のステップと行番号を確認してください。認可画面や URL、ブラウザーの記録、トークンを貼る必要はありません。

この試験には、本番の systemd ユニットのインストール、公開 CA の証明書取得、実検索エンジン、ChatGPT の画面操作は含みません。実配備は [構築手順](../SETUP.md) で別のコピーから始めます。
