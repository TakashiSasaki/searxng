# MCP の OAuth 自動検出を確認する

**この構成では、トークンを付けずに `/oauth/mcp` に接続したときの最初の `401` は正常です。** 同時に返る `WWW-Authenticate` が、必要な権限と次に読む文書を知らせます。`401` という数字だけでは、正常な認証開始とトークンの検証エラーを区別できません。

## 接続を追加する前に

[構築手順](SETUP.md) で設定した 2 つのホスト名を使います。次の例では `search.example.org` と `id.example.org` を自分が管理するホスト名に置き換えます。HTTPS の既定ポートに直接接続できる端末から実行してください。

```bash
# searxng/integrations/mcp/oauth ディレクトリで実行
python3 -IB check_discovery.py \
  --mcp-host search.example.org --auth-host id.example.org
```

[確認ツール](check_discovery.py) は Python 標準ライブラリだけで動きます。API 権限の既定値は `searxng:read` です。同じゲートウェイ構成をほかの MCP に適用した場合は `--scope example:full` のように期待する権限を 1 つ明示します。この指定は応答との照合用です。権限を付与したり、サーバーの設定を変えたりしません。

| 順番 | 宛先とリクエスト | この配備例で期待する応答 |
| --- | --- | --- |
| 1 | MCP の `POST /oauth/mcp` で `initialize` | `401`。Bearer の `resource_metadata` は次の URL を指し、`scope` が期待値に一致する |
| 2 | MCP の `GET /.well-known/oauth-protected-resource/oauth/mcp` | `200`。`resource` は `https://search.example.org/oauth/mcp`、`authorization_servers` は認証ホスト。API 権限と Bearer の送信方法も一致する |
| 3 | 認証ホストの `GET /.well-known/oauth-authorization-server` | `200`。`issuer`、認可・トークン・公開鍵の URL、CIMD、PKCE の `S256`、認可コード応答、公開クライアントへの対応を確認 |
| 4 | 認証ホストの `GET /.well-known/openid-configuration` | `200`。同じ項目を Pocket ID の OIDC 文書でも確認 |

4 件すべて通れば `Discovery passed.` で始まる行が表示され、終了コードは `0` です。不一致や通信エラーではその段階で停止して `1`、引数エラーは `2` です。実際のクライアントの問い合わせ順序や回数は異なる場合があります。両方の認可サーバー文書と固定した URL を調べるのは [この Pocket ID 配備例](https://github.com/TakashiSasaki/pocket-id-deploy) に合わせた検査です。

- 証明書を検証し、トークンや Cookie を送りません。転送先や応答に書かれた任意の URL を追跡せず、入力した 2 ホストだけに接続します。自動再試行はありません。
- ログイン、同意、実際の CIMD 取得、トークン発行、ツール実行は別の確認項目です。自分の端末で成功しても、外部クライアントから到達できるかは別途確認します。

## 止まった段階から調べる

| 現象 | 次に確認すること |
| --- | --- |
| 最初の `POST` が `403` または `404` | IP 制限用の `/mcp` を登録していないか。Caddy に [OAuth の経路](deploy/searxng.caddy) を読み込んだか。`/oauth/mcp` の末尾に `/` がないか |
| 最初の `POST` が `200`、ログイン画面への転送、または案内のない `401` | OAuth を必須にした入口に到達したか。手前のプロキシで `WWW-Authenticate` を削除・置換していないか |
| 保護リソース文書で止まる | URL の末尾に `/oauth/mcp` があるか。文書の `resource` と登録 URL、認証ホスト、API 権限が一致するか |
| 認証ホストで止まる | DNS、証明書、`issuer`、CIMD と PKCE の設定を [公開 JSON の例](examples/) と照合する。API 権限は手順 2 の文書で確認する |
| `429` やタイムアウト | 連打を止め、`Retry-After` があれば従う。経路、レート制限、送信元ごとの遮断を確認する |
| 検出成功後に接続が止まる | [ChatGPT の接続手順](ChatGPT.md) で CIMD と同意内容を確認する。トークン付きの `401` は有効期限・発行元・対象リソース、`403` は利用者の許可と権限も確認する |

**登録 URL の空欄は、CIMD を選んでいる場合は正常です。** この欄は動的クライアント登録（DCR）用です。CIMD 文書はクライアントが公開します。

## 同じ操作で複数の拒否が記録される理由

例えば、経路の準備中に `POST /oauth/mcp` が `404` を返すと、クライアントは別の候補 URL から認証設定を探すことがあります。候補の文書も未設置なら、画面上の操作が 1 回でも複数の `403` や `404` が生じます。過去のログから候補文書への問い合わせを除外して再集計しても、入口への `POST` の拒否は残ります。**この残りを、設定完了後の検出 1 回当たりの失敗数に換算することはできません。**

[この例の Caddy 設定](deploy/searxng.caddy) は `/oauth/mcp` と上表の保護リソース文書に [`log_skip`](https://caddyserver.com/docs/caddyfile/directives/log_skip) を適用します。[認証ホスト](https://github.com/TakashiSasaki/pocket-id-deploy/blob/main/auth.caddy) でもアクセスログを抑制します。この経路の通常の検出は、これらの Caddy アクセスログを読む Fail2Ban の集計には入りません。**無効なトークン等のエラーも同じ経路のアクセスログには残りません。** 必要に応じて、機密情報を収集しない件数監視を別途用意します。

[新規サイト全体の例](deploy/Caddyfile.example) は IP 制限側にも `log_skip` を指定します。既存サイトに OAuth の断片だけを追加した場合、従来の `/mcp` の記録方法はそのサイトの設定に従います。ほかのプロキシ、アプリのログや別の監視ルールにも注意してください。

### アクセスログで Fail2Ban を運用する場合

1. 対象の jail が読むログと、実際に失敗として数える行を確認します。複数サイトが同じ jail を使うと、同じ送信元の拒否が合算されることがあります。[`findtime` と `maxretry`](https://manpages.ubuntu.com/manpages/noble/man5/jail.conf.5.html) はこの集計に適用されます。
2. 判定を見直すときはメソッド、対象ホスト、正確なパス、ステータスを区別します。公開メタデータの探索、IP 制限による拒否、認証エラーを分けてください。`/.well-known/` 全体、すべての `401`、クライアント事業者の全 IP を一括で除外すると、ほかのエラーも監視から外れます。
3. 合成データで、想定した探索だけが対象外になり、通常の拒否が引き続き検出されることを確かめます。本番で遮断条件を満たすまで試さないでください。共有する診断結果は段階とステータスに絞り、実ログ、認可 URL、コード、トークン、Cookie は添付しません。

[隔離した結合試験](tests/README.md) では自動検出を 12 回実行し、MCP サイトのアクセスログに前後の確認用リクエストだけが残ることを検査します。これで Caddy の記録範囲を再現できます。各環境の Fail2Ban 設定や ChatGPT の操作は試験に含まれません。

仕様とクライアントの動作は [MCP の認可仕様](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)、[保護リソースメタデータの RFC 9728](https://www.rfc-editor.org/rfc/rfc9728.html)、[OpenAI の認証ガイド](https://developers.openai.com/plugins/build/auth) を参照してください。
