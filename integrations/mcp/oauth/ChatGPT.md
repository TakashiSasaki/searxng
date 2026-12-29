# SearXNG MCP を ChatGPT に接続する

表は実稼働例です。自分で配備した場合は [構築手順](SETUP.md) で設定した認証ホストと検索ホストに読み替えます。`chatgpt.com` の URL はクライアントが提供する値です。

| 接続先 | 使える条件 |
| --- | --- |
| `https://searxng.moukaeritai.work/oauth/mcp` | Pocket ID で許可した本人の有効な OAuth アクセストークン。許可済み IP からも必須 |
| `https://searxng.moukaeritai.work/mcp` | 従来の接続元 IP 制限で許可された場合にログイン不要 |

## ChatGPT での登録

2026 年 12 月 29 日に接続を確認した設定です。[構成と公開 JSON](README.md) も参照してください。利用には、このサービスの管理者によるアカウントと利用権限の付与が必要です。

1. 既存の接続と併用する場合は「SearXNG（OAuth）」など区別しやすい名前を付ける。カスタム MCP サーバーのサーバー URL に `https://searxng.moukaeritai.work/oauth/mcp` を入力する。
2. 認証には「OAuth」を選び、「OAuth の詳細設定」を開く。検出できない場合は URL を確認し、管理者が [自動検出の確認](DISCOVERY.md) で正常な応答を確かめてから「検出を再試行」を押す。
3. 登録方法は「クライアント識別子メタデータドキュメント（CIMD）」。デフォルトのスコープは `searxng:read` を選ぶ。この構成では基本スコープと動的クライアント登録（DCR）用の登録 URL は空欄のままでよい。クライアント ID やシークレットの手入力は不要。
4. OIDC は有効のまま利用できる。プロフィールやメールアドレスなど、求められる権限は同意画面で確認する。サポートされている OIDC スコープの一覧は全項目を要求する設定を意味しない。
5. プラグインを作成して「接続」を選ぶ。認証の画面は **auth.moukaeritai.work** であることを確認して、登録したパスキーを使う。既存のログイン状態でも同意画面に進むことがある。CIMD を使うと「管理者が登録していないアプリ」と表示されることがある。要求元が **chatgpt.com**、対象が **SearXNG MCP**、権限に **Search the web** が含まれることを確認する。
6. Pocket ID の同意画面で許可して ChatGPT に戻り、「SearXNG に接続しました」と表示されたら「SearXNG の searxng_list_engines を使って利用可能な検索エンジンを3つ挙げて」と頼めば、検索語を外部に送らず動作確認できる。

## 自動検出結果と照合する値

| 項目 | 期待値 |
| --- | --- |
| リソース識別子 | `https://searxng.moukaeritai.work/oauth/mcp` |
| 認可サーバーのベース URL | `https://auth.moukaeritai.work` |
| 認可 URL | `https://auth.moukaeritai.work/authorize` |
| トークン URL | `https://auth.moukaeritai.work/api/oidc/token` |
| OIDC 設定 URL | `https://auth.moukaeritai.work/.well-known/openid-configuration` |
| UserInfo | `https://auth.moukaeritai.work/api/oidc/userinfo` |
| ChatGPT の CIMD | `https://chatgpt.com/oauth/client.json` |
| ChatGPT のコールバック URL | `https://chatgpt.com/connector_platform_oauth_redirect` |

[保護対象のメタデータ](https://searxng.moukaeritai.work/.well-known/oauth-protected-resource/oauth/mcp)と[認可サーバーのメタデータ](https://auth.moukaeritai.work/.well-known/oauth-authorization-server)はブラウザからも確認できる。MCP の URL 自体をブラウザで開いて 401 が返るのは、トークンがない場合の想定動作。

[OpenAI の認証仕様](https://developers.openai.com/plugins/build/auth)と [Pocket ID の CIMD の説明](https://pocket-id.org/docs/guides/client-id-metadata-documents)に対応する。新しいアプリを追加する際は、アプリの識別子とコールバックの信頼設定を確認する。許可済みのアプリ間で接続先やパスキーを切り替える必要はない。
