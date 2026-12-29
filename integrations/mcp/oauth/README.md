# SearXNG MCP と Pocket ID の OAuth 接続例

[自分のドメインで構築する](SETUP.md) · [外部接続なしで検証する](tests/README.md) · [ChatGPT の接続手順](ChatGPT.md) · [公開メタデータ](examples/) · [認可サーバーの配備例](https://github.com/TakashiSasaki/pocket-id-deploy)

2026 年 12 月 29 日に ChatGPT から接続を確認した構成です。1 つの [MCP サーバー](../server.py) に 2 つの入口があり、認証条件を Caddy のパスで分けています。実際のドメインを記載しています。自分の環境に配備するときは [configure.py](configure.py) で認証ホストと検索ホストを一括で設定できます。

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

登録前に [トークン不要の確認ツールとエラーの見分け方](DISCOVERY.md) を使うと、MCP と認証ホストの設定を一度に照合できます。`401` と遮断の関係、既存サイトに追加したときのログの違いも説明しています。

公開例の MCP 側だけを手元で確認する場合は次の 2 つを実行できます。最初の応答は `401` で、`WWW-Authenticate` がメタデータの URL とスコープを示します。2 番目は `200` でリソース識別子と認可サーバーが返ります。

```sh
curl -q -sS -i https://searxng.moukaeritai.work/oauth/mcp
curl -q -fsS https://searxng.moukaeritai.work/.well-known/oauth-protected-resource/oauth/mcp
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
python3 -IB -m unittest discover -s tests -v
go mod download
go mod verify
go vet ./...
go test -race -count=1 ./...
CGO_ENABLED=0 go build -trimpath -buildvcs=true -o mcp-oauth-gateway .
./mcp-oauth-gateway --version
```

[結合試験の手順](tests/README.md) は [integration_test.go](integration_test.go) に必要なデータを使い捨ての認証環境で生成し、匿名パイプで渡します。

## 自分のホストで再現する

[構築手順](SETUP.md) に、必要なブランチと依存関係、初回パスキーの登録、利用者 UUID の入手方法、権限の登録、配備・検証コマンドをまとめています。[新規サイト全体の例](deploy/Caddyfile.example) と [既存サイトに追加する OAuth 専用の断片](deploy/searxng.caddy) を使い分けます。

### 他の MCP に応用するとき

- この例は認証ホスト、Caddy、ゲートウェイ、MCP が同居します。公開鍵は `127.0.0.1:443` 固定で取得し、認証ホスト名で TLS を検証します。別ホストへの移設では `localIssuer` と `IPAddressAllow` の両方を見直します。
- 同じ利用権限なら同じツールを提供します。各 MCP のリソース URL、権限名、同意画面、利用者一覧はサービス単位で設定します。この例は検索と一覧の2ツールをまとめて許可します。書き込みや計算実行がある MCP では影響範囲を同意画面に明記し、相応の権限を検証してください。
- [検証処理](verify.go) は RS256 署名付きの JWT アクセストークンを前提とします。`typ` は `at+jwt` または `application/at+jwt` です。ほかの発行元や opaque token を使う場合は形式と検証方法を先に確認します。
- [ツール別のメタデータ付与](tools.go) は `200` かつ `application/json` で、圧縮されておらず長さが既知の 256 KiB 以下の応答が対象です。SSE、長さが不明な応答、大きな一覧はそのまま転送します。認可はこれに先立って要求ごとに検証されます。転用先でも両経路の `tools/list` と代表的な `tools/call` を確認してください。

## 利用停止と記録

許可リストを変更したら `searxng-oauth.service` を再起動します。署名済みトークンは Pocket ID で失効操作をした後も有効期限まで通る場合があります。緊急時は OAuth 用のソケットとサービスを両方停止します。経路を撤去する場合は OAuth 用の import を外し、Caddy の検証と再読み込みを行います。

この例は OAuth のアクセスログを抑制します。既存の検索バックエンドのログやキャッシュには別の保持設定があります。ユーザー ID 一覧、秘密鍵、コード、トークン、Cookie、DB、実際の認可リクエストやログは公開しません。

2026 年 12 月 29 日に稼働を確認したゲートウェイは [`7d61d94053ad`](https://github.com/TakashiSasaki/searxng/commit/7d61d94053adf5eac7507ddecaa2d8ba7f66be99) からビルドしました。既存のサイトに OAuth 用の経路を追加した構成です。[新規サイトの設定例](deploy/Caddyfile.example) は別途、隔離試験で検証しています。このゲートウェイは [MIT ライセンス](LICENSE) です。

関連仕様は [MCP の認可](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)、[RFC 9728](https://www.rfc-editor.org/rfc/rfc9728.html)、[OpenAI の認証ガイド](https://developers.openai.com/plugins/build/auth) を参照してください。
