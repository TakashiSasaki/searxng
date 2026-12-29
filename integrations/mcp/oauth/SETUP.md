# 自分のドメインに SearXNG MCP と Pocket ID を構築する

1 台の Linux ホストで **同じ MCP の同じツール**を、接続元 IP を限定した `/mcp` と、OAuth 必須の `/oauth/mcp` から利用します。新規ホスト向けの手順です。外部に公開する前に動作を見たい方は [隔離した結合試験](tests/README.md) から始められます。

| 接続先 | 誰が使えるか | 転送先 |
| --- | --- | --- |
| 認証ホスト | 事前に用意した Pocket ID ユーザー。セットアップは非公開 | `/run/pocket-id.sock` |
| 検索ホストの `/mcp` | Caddy が直接確認した許可 IP。初期状態は IPv4 ループバックのみ | `127.0.0.1:8781/mcp` |
| 検索ホストの `/oauth/mcp` | 有効なアクセストークン、許可した利用者 ID、`searxng:read` がそろった場合 | `/run/searxng-oauth.sock` → `127.0.0.1:8781/mcp` |
| 検索ホストの `/.well-known/oauth-protected-resource/oauth/mcp` | 認証前のクライアントも参照可能 | OAuth ゲートウェイ |

ここでの IP 制限は接続元を信頼する運用です。許可した共有ネットワークの利用者やホスト上のローカルプロセスも利用できます。利用者ごとの識別が必要な場合は OAuth 経路を使います。両経路で同じ `searxng_list_engines` と `searxng_search` を実行できる設計です。

## 1. 必要なものと取得先

- 管理する 2 つの DNS 名と HTTPS。例では Caddy が外部からの TLS とローカルの `127.0.0.1:443` の両方を受けます。ゲートウェイは認証ホスト名で証明書を検証して同じホストの Caddy から JWKS を取得します。時計の同期も確認してください。
- 検証環境は Linux arm64、Bash、Git、Python 3.12 と venv、systemd 255 と D-Bus、Go 1.27.5、C コンパイラ（`-race` 用）です。Caddy は [log_skip](https://caddyserver.com/docs/caddyfile/directives/log_skip) が使える 2.8 以降を使用します。2.8.4 と 2.11.9 で構文確認済みです。2.6.2 はこの設定を受け付けません。
- 既存の SearXNG JSON API、または Docker と Compose v2。公開側は Caddy だけです。`8081` と `8781` はループバックに限定します。Crawl4AI、トンネル、Google Cloud プロジェクトは不要です。

**Ubuntu 24.04 の場合**、[標準の Go](https://packages.ubuntu.com/noble/golang-go) は 1.22 系、[標準の Caddy](https://packages.ubuntu.com/noble/caddy) は 2.6.2 系です。[go.mod](go.mod) の最低要件は **Go 1.27.5** です。[公式配布](https://go.dev/doc/install) または [ツールチェーンの自動選択](https://go.dev/doc/toolchain) で対応版を用意します。Caddy は [公式パッケージ](https://caddyserver.com/docs/install) などで 2.8 以上を用意します。Ubuntu の最小構成では `python3.12-venv`、`build-essential`、`curl`、`openssl`、`ca-certificates`、`git` も確認してください。

**SearXNG は `codex/local-enhancements` ブランチを指定します。** `integrations/mcp` 以下の配置も維持します。下の例は空の作業場所を想定しています。

```bash
cd "$HOME"
git clone --single-branch --branch main https://github.com/TakashiSasaki/pocket-id-deploy.git
git clone --single-branch --branch codex/local-enhancements https://github.com/TakashiSasaki/searxng.git
export PID_REPO="$HOME/pocket-id-deploy"
export MCP="$HOME/searxng/integrations/mcp"
cd "$MCP/oauth"
go env GOVERSION GOTOOLCHAIN
caddy version
systemctl show caddy.service -p User -p Group -p SupplementaryGroups
id "$(systemctl show caddy.service -p User --value)"
```

## 2. 公開例を自分の設定に変える

[configure.py](configure.py) は **新規の 2 つのコピー**を対象にします。初回は変更予定のパスを表示するだけです。予約ドメイン `id.example.org` と `search.example.org` は結合試験用です。実際の配備では自分が管理するホスト名を入力します。スキーム、ポート、末尾の `/` は入れません。プロキシグループは実際に Caddy が所属する専用グループに合わせます。

```bash
read -r -p 'Pocket ID hostname: ' AUTH_HOST
read -r -p 'SearXNG hostname: ' MCP_HOST
read -r -p 'Caddy group: ' PROXY_GROUP
args=(--pocket-id "$PID_REPO" --auth-host "$AUTH_HOST" --mcp-host "$MCP_HOST"
      --proxy-group "$PROXY_GROUP" --app-name "$AUTH_HOST Auth")
python3 -IB configure.py "${args[@]}"
```

```bash
python3 -IB configure.py "${args[@]}" --apply
python3 -IB configure.py "${args[@]}" --check
git -C "$PID_REPO" diff
git -C "$MCP" diff
```

| 連動する値 | 照合する場所 |
| --- | --- |
| 認証ホスト | `APP_URL`、認証用 Caddy、初期化・コード発行、[issuer](verify.go)、[登録処理](deploy/provision.py) |
| 検索ホスト | [Caddy のサイト名](deploy/Caddyfile.example)、[mcpHost](verify.go)、[API の resource](deploy/registration.json)、[MCP の websiteUrl](../server.py)、[アイコン URL](../web/server-icons.json) |
| 表示名と接続権 | `APP_NAME`、認証 SVG のタイトル、両ソケットの `SocketGroup` |

[実稼働時の JSON](examples/)、ドキュメント中の実例、ChatGPT のクライアント ID・リダイレクト先、既存の `_meta` キーは保持します。`--check` は設定の対応箇所を点検します。既存 DB の移行や登録済みパスキーの変更は行いません。手動編集で想定と異なる内容になった場合は、差分を保管して新しいコピーで実行してください。

## 3. テストして配備元を固定する

```bash
(
  set -e
  cd "$PID_REPO"
  python3 -IB -m unittest discover -s tests -v
  cd "$MCP"
  python3 -m venv .venv
  .venv/bin/python -m pip install -r requirements.lock
  .venv/bin/python -m pip check
  .venv/bin/python -m unittest discover -s tests -v
  cd oauth
  python3 -IB -m unittest discover -s tests -v
  go mod download
  go mod verify
  go vet ./...
  go test -race -count=1 ./...
)
```

次の 2 コマンドは、この手順だけを行った新規クローンで、上の差分を確認してから実行します。自分の Git の署名者情報を設定しておきます。ローカルコミットで配備物を識別できます。鍵、DB、ユーザー ID、ログなどの追加や GitHub への送信は不要です。

```bash
git -C "$PID_REPO" commit -am 'Configure the local Pocket ID site'
git -C "$MCP" commit -am 'Configure the local SearXNG MCP site'
```

## 4. 認証サーバーを初回起動する

[Pocket ID の初回導入ガイド](https://github.com/TakashiSasaki/pocket-id-deploy/blob/main/INSTALL.md) に進みます。リポジトリは手元の `$PID_REPO`、設定変更は完了済みです。管理者のパスキーを登録し、別セッションからサインインできたら、ここに戻ります。`/etc/pocket-id/owner` に入るのは管理者のユーザー名です。

## 5. 検索バックエンドと MCP の起動

`cd "$MCP"` で戻り、[セットアップと実行](../README.md#セットアップと実行) に従って `127.0.0.1:8081` に SearXNG を用意します。Python 仮想環境は手順 3 で作成済みです。下の確認は検索語を送信しません。既存の HTTP サービスがある場合は重複起動せず、待ち受け先だけを確認してください。

```bash
cd "$MCP"
(
  set -e
  unit="$HOME/.config/systemd/user/searxng-mcp-http.service"
  test ! -e "$unit" && test ! -L "$unit" || exit 1
  install -d "$HOME/.config/systemd/user"
  install -m 0644 configs/searxng-mcp-http.service.example "$unit"
)
```

インストールした [ユーザーサービス例](../configs/searxng-mcp-http.service.example) は `%h/searxng/integrations/mcp` を想定しています。別の場所に取得した場合は、開始前に `WorkingDirectory` と `ExecStart` の両方を変更します。既存の API を使う場合は `SEARXNG_URL` と以下の `/config` の URL を合わせます。

```bash
curl -fsS http://127.0.0.1:8081/config | python3 -c 'import json,sys; assert json.load(sys.stdin)["engines"]'
systemctl --user daemon-reload
systemctl --user enable --now searxng-mcp-http.service
curl --retry 8 --retry-connrefused -fsS http://127.0.0.1:8781/healthz
```

ログアウト後や再起動後も常駐させる場合は `loginctl show-user "$USER" -p Linger` を確認し、その方針に合うホストで `sudo loginctl enable-linger "$USER"` を実行します。

## 6. ゲートウェイのビルドと配置

```bash
cd "$MCP/oauth"
(
  set -euo pipefail
  test -z "$(git status --porcelain)"
  revision=$(git rev-parse HEAD)
  CGO_ENABLED=0 go build -trimpath -buildvcs=true -o mcp-oauth-gateway .
  ./mcp-oauth-gateway --version 2>&1 | grep -Fx "v1.0.0+local.${revision:0:12}"
  prefix=/usr/local/lib/mcp-oauth-gateway
  release="$prefix/releases/$revision"
  sudo test ! -e "$prefix/current"
  sudo test ! -e "$release"
  sudo install -d -m 0755 "$release/deploy" "$release/web/icons"
  sudo install -m 0755 mcp-oauth-gateway "$release/"
  sudo install -m 0644 deploy/{provision.py,registration.json,searxng.caddy,Caddyfile.example} \
    ../deploy/icons.caddy "$release/deploy/"
  sudo install -m 0644 ../web/{favicon.ico,favicon.svg,server-icons.json} "$release/web/"
  sudo install -m 0644 ../web/icons/* "$release/web/icons/"
  sudo ln -sT "$release" "$prefix/current"
)
```

履歴のない展開物の版は `unversioned` になる場合があります。上の手順は Git からビルドし、表示とコミットが一致した場合だけ配備します。

## 7. API と権限の登録

標準の方法は [Pocket ID の管理画面](https://pocket-id.org/docs/guides/apis) での登録です。[registration.json](deploy/registration.json) は入力値を示します。署名方式、CIMD の許可も個別に設定します。

1. 管理画面の「設定」→「機能」で API と [クライアント ID メタデータドキュメント](https://pocket-id.org/docs/guides/client-id-metadata-documents) の有効状態を確認します。許可する文書の URL は `pocket-id.env` の `CIMD_URL_ALLOWLIST` にあります。
2. 「API」で `SearXNG MCP` を追加します。リソース URI は `https://<検索ホスト>/oauth/mcp` です。末尾のスラッシュは付けません。登録後に変更できないため、先に `registration.json` と突き合わせます。
3. アクセストークン署名方式を `RS256` にし、権限キー `searxng:read`、表示名 `Search the web`、説明は JSON の `description` を設定して保存します。
4. この API のメタデータドキュメント向けアクセスを有効にして、その権限だけを許可します。CIMD の対象に Pocket ID 自身の管理 API を含める必要はありません。

<details>
<summary>初回に限り、管理画面の代わりに補助プログラムを使う場合</summary>

[provision.py](deploy/provision.py) は新規の専用サーバーで、管理者作成後かつ API 登録前に使います。DB と復旧用の鍵を暗号化して保管した上で、利用者がいない時間に実行してください。Pocket ID を再起動します。稼働中の DB に別プロセスで接続しません。

```bash
(
  set -euo pipefail
  dir=/run/systemd/system/pocket-id.service.d
  conf="$dir/50-register-searxng.conf"
  sudo mkdir -p "$dir"
  sudo test ! -e "$conf"
  trap 'sudo rm -f -- "$conf"; sudo systemctl daemon-reload' EXIT
  printf '%s\n' '[Service]' 'Restart=no' \
    'ExecStartPre=/usr/bin/python3 -IB /usr/local/lib/mcp-oauth-gateway/current/deploy/provision.py' |
    sudo install -m 0644 /dev/stdin "$conf"
  sudo systemctl daemon-reload
  sudo systemctl restart pocket-id.service
)
```

この一時設定は起動前検査の後、通常のプロセスが立ち上がる前に実行されます。一時ソケットの `GET /healthz` が `503` なら少し待ちます。登録要求を自動再送しません。既に同じリソースがある場合は終了します。失敗時には設定断片が外れたことと管理画面の登録状態を確認してください。補助処理を常設しないでください。

</details>

## 8. 許可する利用者とゲートウェイの起動

Pocket ID v3.5.0 の管理画面の「ユーザー」で対象者を開き、右上の「…」から [ユーザー ID をコピー](https://github.com/pocket-id/pocket-id/blob/v3.5.0/frontend/src/routes/settings/admin/users/%5Bid%5D/%2Bpage.svelte#L145-L157) します。確認した構成ではこの値が UserInfo の `sub` と一致しました。ここでは **小文字の UUID を 1 行に 1 人**、ヘッダーやコメントなしで記入します。管理者のユーザー名、メール、クライアント ID は使えません。

```bash
cd "$MCP/oauth"
sudo install -d -m 0700 /etc/mcp-oauth-gateway
sudoedit /etc/mcp-oauth-gateway/searxng.subjects
sudo chown root:root /etc/mcp-oauth-gateway/searxng.subjects
sudo chmod 0600 /etc/mcp-oauth-gateway/searxng.subjects
sudo install -m 0644 deploy/searxng-oauth.{service,socket} /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/searxng-oauth.{service,socket}
sudo systemctl daemon-reload
sudo systemctl enable --now searxng-oauth.socket searxng-oauth.service
sudo systemctl is-active searxng-oauth.socket searxng-oauth.service
```

許可リストは Git の外に置きます。変更後は `sudo systemctl restart searxng-oauth.service` が必要です。空や形式不正では起動しません。

## 9. Caddy で 2 つの入口を設定する

**新規サイト**では、以下の 4 ファイルを同じディレクトリに置きます。[Caddyfile.example](deploy/Caddyfile.example) は認証サイトも読み込みます。手順 4 でメインの設定に追加した `import /usr/local/lib/pocket-id/current/auth.caddy` を `import /etc/caddy/mcp-example/Caddyfile` に置き換え、同じサイトを二重に定義しないようにします。既存サイトを含むメインの設定全体は上書きしません。

```bash
(
  set -e
  dir=/etc/caddy/mcp-example
  files=/usr/local/lib/mcp-oauth-gateway/current/deploy
  sudo test ! -e "$dir"
  sudo install -d -m 0755 "$dir"
  sudo install -m 0644 /usr/local/lib/pocket-id/current/auth.caddy \
    "$files"/{searxng.caddy,icons.caddy} "$dir/"
  sudo install -m 0644 "$files/Caddyfile.example" "$dir/Caddyfile"
)
sudoedit /etc/caddy/mcp-example/Caddyfile
sudoedit /etc/caddy/Caddyfile
```

`@denyMCP` の `not remote_ip 127.0.0.1/32` に、信頼する接続元の CIDR だけを空白区切りで追記します。`@denyHealth` はローカル限定のままです。CDN や他のプロキシを通すと、Caddy から見える接続元が変わります。そのプロキシの IP を一律に許可すると、その経由の利用者全員が通るため、この例は直接接続を前提とします。

**既存サイト**では、認証サイトの import を維持し、検索サイトの既存の包括的な `handle` の前に [searxng.caddy](deploy/searxng.caddy) だけを import します。`/mcp` の既存の IP 判定と `/healthz` の制限を残します。アイコン用の [スニペット](../deploy/icons.caddy) も必要に応じて利用できます。

- `/mcp` は MCP SDK に合わせて `Host` を `127.0.0.1:8781` に置換します。公開ホスト名のまま渡すと、確認した SDK では `421` が返りました。
- `/oauth/mcp` はゲートウェイが受け取る公開 `Host` を維持します。認可後にゲートウェイが内部用の `Host` に変え、Bearer トークンと Cookie を落として同じ MCP に転送します。
- `log_skip` は Caddy のアクセスログに適用されます。MCP の診断ログやバックエンドの検索履歴・キャッシュには、それぞれの保持設定が適用されます。

```bash
sudo caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy
```

## 10. 接続を確認する

設定したホスト名を使います。以下は本番のトークンが不要な確認です。最初の 2 件はローカルの Caddy に直接接続し、実際の証明書を検証します。最後の [自動検出の確認](DISCOVERY.md) は通常の DNS で両ホストに接続します。外部からの到達性も確認する場合は、同じスクリプトを外部の端末で実行します。

```bash
curl -q -fsS --noproxy '*' --resolve "$AUTH_HOST:443:127.0.0.1" "https://$AUTH_HOST/.well-known/jwks.json" -o /dev/null -w '%{http_code}\n'
curl -q -fsS --noproxy '*' --resolve "$MCP_HOST:443:127.0.0.1" "https://$MCP_HOST/healthz"
python3 -IB "$MCP/oauth/check_discovery.py" --mcp-host "$MCP_HOST" --auth-host "$AUTH_HOST"
```

次に、ホスト自身から IP 制限側を確認します。以下はステートレスな HTTP 設定用です。サーバー情報とツール名を表示し、実際の検索は行いません。

```bash
(
  set -euo pipefail
  rpc=(curl -q -fsS --max-time 15 --noproxy '*' --resolve "$MCP_HOST:443:127.0.0.1"
       -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream'
       "https://$MCP_HOST/mcp")
  "${rpc[@]}" --data '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"local-check","version":"1"}}}' |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["result"]["serverInfo"]["name"])'
  rpc+=(-H 'MCP-Protocol-Version: 2025-11-25')
  "${rpc[@]}" --data '{"jsonrpc":"2.0","method":"notifications/initialized"}' -o /dev/null
  "${rpc[@]}" --data '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' |
    python3 -c 'import json,sys; print(sorted(t["name"] for t in json.load(sys.stdin)["result"]["tools"]))'
)
```

`searxng_list_engines` と `searxng_search` が表示されます。

| チェック | 期待結果 |
| --- | --- |
| 認証ホストの公開鍵、検索ホストのローカルヘルスチェック | どちらも `200` |
| トークンなしの `/oauth/mcp` | IP 許可内でも `401`。`WWW-Authenticate` が `resource_metadata` と `searxng:read` を通知 |
| 保護リソース文書 | `200`。`resource` は完全な OAuth 用 URL、`authorization_servers` は自分の認証ホスト |
| 許可 IP からの `/mcp` への MCP POST | `initialize`、`tools/list` が `200`。許可外の接続元では `403` |
| OAuth | ID トークンや無効なトークンは `401`、未許可ユーザーや権限不足は `403`。許可済みなら `/mcp` と同じツールが呼べる |

[ChatGPT の登録手順](ChatGPT.md) の URL を自分のものに読み替え、OAuth、CIMD、`searxng:read` を選びます。CIMD では DCR 用の登録 URL は空欄です。承認画面のクライアント、リソース、権限を確認します。新しい接続を選択して「`searxng_list_engines` でエンジンを 3 つ挙げて」と頼めば、実検索を行わずにツール呼び出しまで確認できます。

### つまずいたとき

| 現象 | 最初の確認先 |
| --- | --- |
| 自動検出が進まない | 再試行前に [失敗した段階と応答](DISCOVERY.md) を確認。`/mcp` と `/oauth/mcp` を区別し、認証先の案内を伴う最初の `401` を確認する |
| `421` | 2 経路の `Host` 処理。OAuth ゲートウェイは公開ホスト名またはその `:443` のみ受け付ける |
| `403` | 接続元 IP、`sub` 一覧、権限、`Origin`。OAuth 経路では `Origin` を送る場合に検索ホストの HTTPS origin と完全一致が必要 |
| `502` | ユニット、両 Unix ソケットのグループ、Caddy の所属グループ、`127.0.0.1:8781/healthz` |
| `503` | 認証ホストの起動、ローカルの JWKS と TLS の到達性。認証ホストを別マシンに置く場合は [localIssuer](verify.go) と [IPAddressAllow](deploy/searxng-oauth.service) も変更する |
| CIMD 取得に失敗 | 許可 URL、専用の名前解決、`pocket-id-cimd.socket` と中継先の外向き DNS・TLS。別のクライアントを追加するときは中継先と許可 URL の両方を確認 |

コード、アクセストークン、リフレッシュトークン、Cookie、認可 URL のクエリを共有せず、まず HTTP ステータスと失敗した段階で切り分けます。[隔離試験](tests/README.md) は同意画面、更新後の再アクセス、2 経路の比較まで自動で確認します。停止と取り消しは [運用上の注意](README.md#利用停止と記録) を参照してください。
