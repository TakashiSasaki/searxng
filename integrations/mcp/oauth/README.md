# SearXNG MCP と Pocket ID の OAuth 接続例

[日本語の接続手順](ChatGPT.md) · [公開メタデータ](examples/) · [認可サーバーの配備例](https://github.com/TakashiSasaki/pocket-id-deploy)

2026 年 12 月 29 日に ChatGPT から接続を確認した構成です。1 つの [MCP サーバー](../server.py) に 2 つの入口があり、認証条件を Caddy のパスで分けています。実際のドメインを記載しています。この例を自分の環境に配備するときは、認可サーバーも MCP サーバーも自分が管理するホストに置き換えてください。

| Streamable HTTP の URL | 利用条件 |
| --- | --- |
| `https://searxng.moukaeritai.work/mcp` | 既存の接続元 IP 制限を適用。許可された接続元は OAuth 不要 |
| `https://searxng.moukaeritai.work/oauth/mcp` | 接続元にかかわらず Pocket ID のアクセストークン、利用者の許可、`searxng:read` が必要 |

```text
ChatGPT ── 認可コード + PKCE (S256) ──▶ auth.moukaeritai.work (Pocket ID)
   │                                     ▲ パスキーでログイン・同意
   │ Bearer アクセストークン               │
   ▼                                     │ 公開鍵 (JWKS)
Caddy /oauth/mcp ──▶ OAuth ゲートウェイ ──┘
                         │ 検証後に MCP リクエストを転送
                         ▼
Caddy /mcp ─ IP 制限 ─▶ 127.0.0.1:8781/mcp
```

## 自動検出を確認する

ログインせずに次の 2 つを実行できます。最初の応答は `401` で、`WWW-Authenticate` がメタデータの URL とスコープを示します。2 番目は `200` でリソース識別子と認可サーバーが返ります。

```sh
curl -sS -i https://searxng.moukaeritai.work/oauth/mcp
curl -fsS https://searxng.moukaeritai.work/.well-known/oauth-protected-resource/oauth/mcp
```

| 役割 | 公開 URL | 取得例 |
| --- | --- | --- |
| MCP が通知するリソースと権限 | [保護リソースのメタデータ](https://searxng.moukaeritai.work/.well-known/oauth-protected-resource/oauth/mcp) | [oauth-protected-resource.json](examples/oauth-protected-resource.json) |
| Pocket ID の認可・トークン発行先と CIMD 対応 | [OAuth 認可サーバー](https://auth.moukaeritai.work/.well-known/oauth-authorization-server) | [oauth-authorization-server.json](examples/oauth-authorization-server.json) |
| Pocket ID の OIDC、UserInfo、公開鍵の取得先 | [OpenID Connect Discovery](https://auth.moukaeritai.work/.well-known/openid-configuration) | [openid-configuration.json](examples/openid-configuration.json) |
| ChatGPT が公開するクライアント ID とリダイレクト先 | [OpenAI の CIMD](https://chatgpt.com/oauth/client.json) | [chatgpt-cimd.json](examples/chatgpt-cimd.json) |

上の JSON は同日の公開応答を整形した照合用資料です。認可サーバーと OIDC の応答はこの版の Pocket ID では同じ内容です。`searxng:read` は保護リソースが通知する API 権限です。OIDC の `scopes_supported` は別に確認します。CIMD はクライアントが配信します。運用時には各サービスが返す最新の文書を使い、鍵の更新にも追従してください。

## 実装とテスト

- [gateway.go](gateway.go) が 401 チャレンジ、メタデータ、経路の分離、転送するヘッダーの選択を担当します。Bearer トークンや Cookie を検索サービスに送りません。
- [verify.go](verify.go) は固定の issuer の [JWKS](https://auth.moukaeritai.work/.well-known/jwks.json) で RS256 署名とアクセストークンの型、宛先、有効期間、利用者、権限などを検証します。ID トークンは拒否します。署名鍵のキャッシュは最長 5 分です。
- [tools.go](tools.go) は OAuth 経路の `tools/list` 応答に `_meta.securitySchemes` を加えます。現在の 2 ツールは同じ権限で利用できます。書き込みツールを追加する場合は、公開前に権限の分割と呼び出し時の検証を見直してください。

`integrations/mcp/oauth` は独立した [Go モジュール](go.mod) です。以下はこのディレクトリで実行します。テストは一時的なテスト鍵を生成し、公開例とハンドラーの応答を照合します。実ユーザーのトークンは使いません。

```sh
go mod verify
go vet ./...
go test -race -count=1 ./...
CGO_ENABLED=0 go build -trimpath -buildvcs=true -o mcp-oauth-gateway .
./mcp-oauth-gateway --version
```

[追加の結合テスト](integration_test.go) は隔離した Pocket ID とローカルの MCP がある場合に限り、`go test -tags=integration -c -o gateway.test` でビルドします。`TestIsolatedGrant` はテスト用の `JWKS`、`Subject`、`Token`、`IDToken` を含む JSON を標準入力から受け取ります。使い捨ての値を匿名パイプで渡してください。

## 自分のホストで再現する

1. [Pocket ID の配備例](https://github.com/TakashiSasaki/pocket-id-deploy) を参照し、管理者のパスキーとクライアントの許可先を設定します。[登録例](deploy/registration.json) の `api.resource` は MCP の完全な URL です。この値を `verify.go` の `origin + endpoint`、`gateway.go` のホスト検査、クライアントに登録する接続先と一致させます。`issuer` は Pocket ID の公開 URL と完全に一致させます。
2. Pocket ID の [API 設定](https://pocket-id.org/docs/guides/apis) で SearXNG MCP を登録し、署名方式に `RS256` を指定します。`searxng:read` を作り、許可する CIMD クライアントにはこの権限だけを付与します。[provision.py](deploy/provision.py) は当ホストで初回に使った任意の補助処理です。`HOST` とパスを合わせ、バックアップ後、専用の `pocket-id.service` 内で一度だけ `ExecStartPre` として実行します。停止中の DB を使い、非公開の一時ソケットとプロセス内で生成した API キーで登録します。既存リソースがあれば終了するので、常設しないでください。
3. 利用を許す Pocket ID ユーザーの `sub` を 1 行 1 UUID で、Git 管理外の `/etc/mcp-oauth-gateway/searxng.subjects` に保存します。所有者は root、モードは `0600` です。空のリストや不正な形式なら起動に失敗します。
4. テスト済みコミットからビルドします。バイナリと `deploy/` を `/usr/local/lib/mcp-oauth-gateway/releases/<commit>/` に配置し、`current` から参照します。[service](deploy/searxng-oauth.service) と [socket](deploy/searxng-oauth.socket) を `/etc/systemd/system/` に置き、ソケットのグループを Caddy の実行環境に合わせます。ユニットを検証して systemd に再読み込みし、両方を有効化して起動します。
5. [Caddy の断片](deploy/searxng.caddy) を SearXNG のサイト内で既存の包括的な `handle` より前に読み込みます。`/mcp` の IP 制限と `/healthz` を維持します。Caddy の設定を検証し、再読み込み後に両経路の許可と拒否を確認します。

この例では TLS 終端の Caddy、ゲートウェイ、MCP が同じホストにあります。公開鍵の取得先は `127.0.0.1:443` に固定し、TLS 証明書は認可サーバーのホスト名で検証します。認可サーバーを別ホストに移す場合は `localIssuer` と systemd の `IPAddressAllow` も見直してください。トークンの内容から鍵の取得先を決めないでください。

## 利用停止と記録

許可リストを変更したら `searxng-oauth.service` を再起動します。署名済みトークンは Pocket ID で失効操作をした後も有効期限まで通る場合があります。緊急時は OAuth 用のソケットとサービスを両方停止します。経路を撤去する場合は OAuth 用の import を外し、Caddy の検証と再読み込みを行います。

この例は OAuth のアクセスログを抑制します。既存の検索バックエンドのログやキャッシュには別の保持設定があります。ユーザー ID 一覧、秘密鍵、コード、トークン、Cookie、DB、実際の認可リクエストやログは公開しません。

実稼働ゲートウェイの元コミットは `53f196087df630d07b1a45948d7b00e46f610ab4` です。このディレクトリの Go 実装、元のテスト、モジュール定義と `deploy/` はその配備物と照合済みです。収録版は公開文書、[照合テスト](examples_test.go)、説明を追加しています。ゲートウェイには [MIT ライセンス](LICENSE) を適用します。

関連仕様は [MCP の認可](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)、[RFC 9728](https://www.rfc-editor.org/rfc/rfc9728.html)、[OpenAI の認証ガイド](https://developers.openai.com/plugins/build/auth) を参照してください。
