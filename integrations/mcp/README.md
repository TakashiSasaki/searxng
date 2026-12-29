# SearXNG MCP（STDIO・Streamable HTTP）

公式Python MCP SDKの`FastMCP`と`httpx.AsyncClient`を使用し、ローカルSearXNGのJSON APIを`searxng_search`・`searxng_list_engines`ツールとして提供します。既定で有効にした検索サービスは、外部APIキーやAPI契約なしで実検索を確認しています。MCPメッセージだけを標準出力へ送り、診断ログは標準エラー出力へ送ります。

## Pocket ID による OAuth 接続

**自分のドメインで構築する場合**は [2つのリポジトリを取得する手順](oauth/SETUP.md) から始めます。
[外部接続なしの結合試験](oauth/tests/README.md) では公開サイトや実アカウントを使わずに両経路を比較できます。
[OAuth 自動検出の確認](oauth/DISCOVERY.md) では、登録前にトークンなしで両ホストの公開設定を照合できます。

ChatGPT などから OAuth で使う場合は `https://searxng.moukaeritai.work/oauth/mcp` に接続します。
利用には許可された Pocket ID アカウントと `searxng:read` が必要です。
従来の `/mcp` は接続元 IP 制限を維持し、STDIO とトンネルも引き続き利用できます。

[ChatGPT の設定手順](oauth/ChatGPT.md)と[実稼働の構成例](oauth/README.md)には、
ゲートウェイの Go ソース、Caddy と systemd の設定、[自動検出用の公開 JSON](oauth/examples/)、
[認可サーバーの配備例](https://github.com/TakashiSasaki/pocket-id-deploy)をまとめています。

## 調査向けの検索応答

`searxng_search` は全件を1つのJSONテキストブロックにまとめ、構造化応答でも
従来の `result` 配列を維持します。`search_info` に要求件数・返却件数・バックエンドの
候補数、選定方法、指定/観測エンジン、エンジン障害、キャッシュの元取得時刻を添えます。
`max_results` は上限です。候補不足は `shortfall: true` と案内を返します。
保存済みの少数結果を更新したい場合は `force_refresh: true` を指定できます。

日本語の一般検索で `engines` を省略した場合、現在のカタログで有効な
`bing`・`brave`・`duckduckgo web`・`yahoo` を優先します。明示的なエンジン指定、
翻訳形式、検索ショートカット、専門カテゴリは維持します。カタログを取得できない場合や
対象エンジンがない場合はカテゴリ既定へ戻し、その旨を通知します。

バージョンは、固定バックエンドの `2026.12.4-e734a72f5` を残して
`+local.<commit>[.dirty]` を付け、MCP initialize・healthz・起動ログに表示します。
配備用の `build-version.txt` があればその版を使います。Git 履歴も版ファイルもない展開物では `+local.archive` と表示します。

## このホストでの構築結果

- ソースの配置先は `/data/searxng/codex/local-enhancements/integrations/mcp/` です。
- Python 3.12.3、MCP SDK 1.30.0、httpx 0.28.1で検証。
- `localhost:8080`は既存のInfisicalが使用していたため、SearXNGを`http://127.0.0.1:8081`で起動。
- サーバーコードの既定値は指示どおり`http://localhost:8080`。このホストでは設定JSONの`SEARXNG_URL`で8081を指定します。
- SearXNG：`2026.12.4-e734a72f5`。ダイジェスト固定の公式マルチアーキテクチャイメージを基に、永続キャッシュを接続する起動モジュールを加えた派生イメージをDocker Composeで起動します。公式の初期化後に追加モジュールを読み込みます。Dockerfile は DuckDuckGo Web の初回リクエスト互換性とエラー診断の差分も適用します。公開ポートはIPv4ループバックだけにバインドします。
- 検索結果は実際に外部の検索エンジンから取得します。検索語はSearXNG経由でそれらのエンジンへ送信されます。
- 検索エンジンの選択肢を261→329種類、既定で有効なエンジンを81→198種類へ拡張。画像・動画・ニュースの別モードをそれぞれ1種類として数えています。

## Gitワークツリーと開発場所

MCP ブリッジは [TakashiSasaki/searxng の codex/local-enhancements ブランチ](https://github.com/TakashiSasaki/searxng/tree/codex/local-enhancements/integrations/mcp) の `integrations/mcp/` に統合されています。このホストでは共有ベアリポジトリ `/data/searxng/.bare/` と、ブランチ別のワークツリーを使用します。以下の実行例は `integrations/mcp/` が作業ディレクトリです。以前の独立したリポジトリ用の設定例には旧パスが残っているため、利用時は実際の配置先に合わせてください。

運用・キャッシュ保持方針のエージェントスキルも [skills/searxng-mcp](skills/searxng-mcp/SKILL.md) に保存しています。

`.venv/`、`logs/`、`searxng/secret.env`、キャッシュDB、移行前の設定スナップショットはGit管理から除外します。実際のトンネルIDと秘密ファイルへの参照を含む稼働用プロファイルはリポジトリ外に保持します。`searxng/settings.yml`と設定例には秘密値を入れません。別ホストへ導入する場合は、設定例の絶対パスを配置先へ変更してください。

## セットアップと実行

以下は `integrations/mcp` で実行します。再現には Python 3.12 と [requirements.lock](requirements.lock) の固定版を使います。
[requirements.txt](requirements.txt) は直接依存だけを指定しており、解決される版が変わることがあります。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip check
```

JSON API が利用可能な SearXNG がすでにある場合は再利用できます。新規に Docker Compose で起動する場合は次の手順でローカル秘密鍵ファイルを生成します。既存の秘密鍵は維持します。

```bash
.venv/bin/python - <<'PY'
import os
import secrets
from pathlib import Path

path = Path('searxng/secret.env')
if not path.exists():
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as stream:
        stream.write('SEARXNG_SECRET=' + secrets.token_hex(32) + '\n')
PY
(
  set -e
  test -z "$(git status --porcelain)"
  sudo docker compose build --build-arg SOURCE_REVISION="$(git rev-parse --short=12 HEAD)" searxng
  sudo docker compose up -d --no-build --wait searxng
)
```

JSON 応答を確認します。この例の検索語 `test` は外部検索エンジンに送信されます。

```bash
curl -fsS 'http://127.0.0.1:8081/search?q=test&format=json'
```

設定は`searxng/settings.yml`です。JSON形式を明示的に有効にしています。設定変更後はコンテナを再起動します。JSON形式が無効な場合、SearXNGは403を返します。[公式Search API](https://docs.searxng.org/dev/search_api.html)

```yaml
search:
  formats:
    - html
    - json
```

```bash
sudo docker compose restart searxng
sudo docker compose ps
sudo docker compose logs --tail 50 searxng
```

MCPサーバーを直接起動する場合：

```bash
SEARXNG_URL=http://127.0.0.1:8081 .venv/bin/python server.py
```

起動後はSTDIOからのMCP接続を待ちます。通常はクライアントがプロセスを自動起動するため、手動常駐は不要です。

SearXNGの停止・再開：

```bash
sudo docker compose stop searxng
sudo docker compose start searxng
```

別のホストポートを使う場合は、次のように指定します。MCPクライアント側の`SEARXNG_URL`も同じポートへ変更してください。

```bash
sudo env SEARXNG_PORT=8082 docker compose up -d
```

## ツール仕様

| 引数 | 型・既定値 | 説明 |
| --- | --- | --- |
| `query` | 必須の文字列 | 検索語。空文字・空白のみはエラー |
| `categories` | `list[str]`、`["general"]` | `general`、`it`、`news`、`science`など。利用可否はインスタンス依存 |
| `language` | 文字列、`"ja-JP"` | `"all"`も指定可能 |
| `time_range` | `null` | `day`、`week`、`month`、`year` |
| `max_results` | 整数、`5` | 1〜50。検索結果の先頭ページから最大件数まで返す |
| `engines` | `list[str]`または`null`、`null` | エンジン名を直接指定。指定時は`categories`に優先。名前は`searxng_list_engines`で取得 |
| `force_refresh` | 真偽値、`false` | 保存済みの検索結果を使わず再検索し、キャッシュを更新 |
| `organic_only` | 真偽値、`false` | `true`ならSearXNGの通常の検索結果だけを返し、直接回答と情報ボックスを除く |

`week`は導入したSearXNGで動作検証済みです。期間指定の適用方法は検索エンジンによって異なります。古いインスタンスがパラメーターを拒否した場合はMCPエラーになります。

`search_info.language_applied`は、言語ショートカットや`auto`を解決した後のSearXNGの検索言語です。従来のキャッシュや対応していないSearXNGからの応答では`null`です。`all`はSearXNGで言語を絞らずに検索する指定です。`duckduckgo web`のように言語指定に対応しないエンジンでは、上流側の言語や地域の適用を保証する値ではありません。

検索成功時は`isError: false`です。`structuredContent.result`に検索結果の配列、`structuredContent.search_info`に件数・エンジン選択・障害・キャッシュ情報を返します。`content[0].text`にも同じオブジェクトをJSONで返します。検索結果のHTML強調タグを除去し、`engine`がない場合は`engines`の一覧を使用します。[MCPの構造化出力仕様](https://modelcontextprotocol.io/specification/2025-11-25/server/tools#structured-content)

翻訳・辞書・天気などの`answers`と、Wikidataなどの`infoboxes`も同じ4フィールドへ変換します。回答に出典URLがない場合は、設定したローカルSearXNGで同じ検索を開くリンクを返します。翻訳は`en-ja hello`のように言語ペアを検索語の先頭へ付けます。

DuckDuckGoのWeb検索には `engines: ["duckduckgo web"]` を指定してください。このMCPではCAPTCHAが繰り返し発生したHTMLエンジン `duckduckgo` を一覧とカテゴリ検索から除外します。`engines: ["duckduckgo"]` や検索語の `!ddg`、`!duckduckgo` は送信前に拒否し、`ENGINE_UNSUPPORTED` と `replacement_engine: "duckduckgo web"` を返します。DuckDuckGoの画像・ニュース・動画などはそれぞれの名前で指定できます。

正常な0件は`result: []`です。`search_info.outcome`は`success`（結果あり・障害報告なし）、`partial`（結果あり・一部エンジン障害）、`empty`（0件・障害報告なし）、`unknown`（結果はあるが`unresponsive_engines`診断が欠落し上流障害の有無が不明）を区別します。複数エンジンの検索で障害があっても利用できる結果がある場合は成功とし、`search_info.unresponsive_engines`に報告された障害のみを記録します。`observed_engines`に含まれないことや`unknown`であることからエンジン障害を推定しないでください。`duckduckgo web`だけを指定してそのエンジンの障害が報告された場合は、補足回答があってもツールエラーです。明示指定ではカテゴリ既定への切替を行いません。検索語内の`!`によるエンジン指定はSearXNG側で優先される場合があります。

`duckduckgo web`の入口ページに検索結果のURLがない場合、単独指定では `UPSTREAM_ENGINE_FAILURE` が返ります。SearXNGが解釈した検索語が499文字を超える場合は `QUERY_TOO_LONG` が返るので、検索語を短縮してください。

DuckDuckGoのJSON応答に `results` がない場合は、エンジン診断に `MISSING_RESULTS` が付きます。単独指定では `UPSTREAM_ENGINE_FAILURE` と欠落の説明が返り、`result._meta["searxng.moukaeritai.work/error"].engine_error_codes` で理由を取得できます。DuckDuckGo Webの上流障害ではエラー本文と同じ `guidance` をメタデータでも返します。項目欠落やタイムアウトの場合は少し待って1回再試行し、CAPTCHAやレート制限の場合は即時の再試行を避けるよう案内します。別のエンジンが使えるタスクではクライアントが明示的に選びます。

入力の不備、上流の障害や不正な応答は`isError: true`で返します。HTTP 200でも本文の`isError`を確認してください。`result._meta["searxng.moukaeritai.work/error"]`に`code`、`request_id`、`unresponsive_engines`を含めます。同じIDをエラー本文とブリッジのstderrに記録します。

| `code` | 意味 |
| --- | --- |
| `UPSTREAM_TIMEOUT` | ブリッジからのHTTP要求、または上流エンジンのタイムアウト |
| `UPSTREAM_RATE_LIMITED` | HTTP 429、またはエンジンが報告したレート制限 |
| `UPSTREAM_CAPTCHA` | エンジンが報告したCAPTCHA |
| `UPSTREAM_ENGINE_FAILURE` | エンジンの障害。理由が特定できない場合や複数種の障害を含む |
| `ENGINE_UNAVAILABLE` | 明示指定したエンジンがSearXNGの一覧にない |
| `ENGINE_UNSUPPORTED` | DuckDuckGoのHTML経路はMCPのサポート対象外。代替名は `replacement_engine` |
| `INVALID_ARGUMENTS` | MCP検索引数の形式や値が不正 |
| `QUERY_TOO_LONG` | DuckDuckGo Webの入力が長すぎる。検索語を499文字以下に短縮する |
| `BACKEND_UNAVAILABLE` | SearXNGへの接続またはHTTP通信に失敗 |
| `BACKEND_HTTP_ERROR` | SearXNGからその他のエラーHTTPステータスを受信 |
| `BACKEND_CONFIGURATION` | MCPブリッジのSearXNG接続設定が不正 |
| `INVALID_BACKEND_RESPONSE` | 不正なJSON、応答項目の不足、利用できる形式の結果がないなど |

| 環境変数 | 既定値 |
| --- | --- |
| `SEARXNG_URL` | `http://localhost:8080` |
| `SEARXNG_TIMEOUT` | `30`（HTTP処理のタイムアウト秒数、接続は最大5秒） |

URLにはHTTP(S)のベースURLを指定します。末尾の`/search`、認証情報、クエリ文字列は付けません。サブパス付きのベースURLにも対応しています。

MCPプロセスは検証できたエンジン一覧を10秒間保持し、検索時のエンジン選択と `searxng_list_engines` で共有します。有効期間を過ぎると次の呼び出しが `/config` を取得します。検索結果のキャッシュは独立しています。

## HTTP と STDIO の起動

STDIOが既定のトランスポートです。既存のクライアントJSONも使用できます。トンネル用の起動ファイルは[run.sh](run.sh)です。仮想環境のPythonを使い、`SEARXNG_URL`が未指定ならこのホストの`http://127.0.0.1:8081`へ接続します。

```bash
./run.sh
```

HTTPはStreamable HTTPで、`/mcp`がMCPエンドポイントです。状態を保持するMCPセッションを必要としない設定にしています。

```bash
./run.sh --transport streamable-http --host 127.0.0.1 --port 8781
```

別のターミナルから両方式を確認できます。

```bash
.venv/bin/python test_client.py --transport stdio --url http://127.0.0.1:8081 --query searxng --engines github --language all --require-results
.venv/bin/python test_client.py --transport http --mcp-url http://127.0.0.1:8781/mcp --query searxng --engines github --language all --require-results
curl -fsS http://127.0.0.1:8781/healthz
```

HTTP側の`SEARXNG_URL`はサーバー起動時に設定します。`test_client.py --url`はSTDIOの子プロセス専用です。HTTPサーバーの設定は変更しません。

[MCP の自動テスト](tests/) で両方式の初期化、同一のツール一覧・入力スキーマ・検索結果、エラー後の復帰、HTTPでの不正なHost拒否を確認しています。実際のSearXNGに対する検索も両方式で成功しました。

IP 制限付き `/mcp` と `/oauth/mcp` には `127.0.0.1:8781` の HTTP サーバーが必要です。常駐用のユーザーサービス例は[searxng-mcp-http.service.example](configs/searxng-mcp-http.service.example)です。既定では `~/searxng/integrations/mcp` から起動します。別の配置先を使う場合は `WorkingDirectory` と `ExecStart` の両方を合わせてください。

## OpenAI Secure MCP Tunnel の運用記録（STDIO）

STDIO のトンネルは `run.sh` を直接起動します。HTTP 経由の OAuth 構築ではこの節を省略できます。

このホストには`tunnel-client 0.0.18`が導入済みです。コマンド名は`tunnel-client`です。SearXNG用には独立した`searxng`プロファイルを使用します。[OpenAI公式ガイド](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)

`tunnel-client dev proxy`のローカル制御プレーンを使い、STDIO・HTTP双方をトンネル経由でも検証しました。検索結果を実際に受信できています。この検証はOpenAIクラウドへの接続ではなく、実際のトンネルID・APIキーは使用していません。ログ内の`tunnel_2222...`はローカルテスト用の固定値で、実際の接続には使いません。

実際のOpenAIトンネルも接続済みです。2026-10-31の検証では、認証されたポーリングが成功し、`live=true`・`ready=true`、systemdで単一プロセスが稼働していることを確認しました。ユーザーサービスの自動起動が有効で、ホストのユーザーlingerも有効です。

同日、ユーザーからChatGPTでBing・arXivなどを使った実検索の成功報告を受けました。サーバー側でもMCP初期化の成功とクラウドへの応答受理を確認し、ChatGPTからの実利用まで検証済みとしました。確認時点の応答受理は26件で、検索以外のプロトコル要求も含みます。個別の検索エンジンの成功はユーザー報告に基づきます。

| 項目 | 設定 |
| --- | --- |
| トンネルID | 稼働用プロファイルで管理（Gitには保存しない） |
| プロファイル | `~/.config/tunnel-client/searxng.yaml` |
| 常駐サービス | `tunnel-client@searxng.service`（ユーザーサービス） |
| MCPトランスポート | STDIO、`run.sh`を起動 |
| ヘルスURL保存先 | `~/.local/state/tunnel-client/health/searxng.url` |
| トンネルログ | `~/.local/state/tunnel-client/logs/searxng.log` |

当時の一時プロセスは停止済みです。現在の HTTP 接続では同じ MCP をループバックで常駐させ、Caddy から転送します。

再構築時のプロファイル例は[tunnel-searxng.yaml.example](configs/tunnel-searxng.yaml.example)です。設定例のプレースホルダーをローカルの絶対パスへ変更し、APIキーは値を転記せず、秘密ファイルへの参照で渡します。実際のプロファイルは上記のパスに作成済みです。

新規構築では、利用する組織・ChatGPTワークスペースへ関連付けたトンネルIDを、[Platformのトンネル設定](https://platform.openai.com/settings/organization/tunnels)で取得します。次のネイティブCLIでプロファイルを作成し、`doctor`で検証できます。今回の初期化と検証は実行済みです。下記の`SEARXNG_TUNNEL_ID`は実際の値へ設定してから使用します。

```bash
tunnel-client init --sample sample_mcp_stdio_local --profile searxng --tunnel-id "$SEARXNG_TUNNEL_ID" --mcp-command /data/searxng/codex/local-enhancements/integrations/mcp/run.sh --control-plane-api-key-ref "file:$HOME/.config/tunnel-client/secrets/runtime-api-key" --health-listen-addr 127.0.0.1:0
tunnel-client doctor --profile searxng --explain
```

このホストでは既存の`tunnel-client@.service`テンプレートがユーザーサービスとして管理されています。SearXNGも一つのプロセスで管理するため、プロファイル検証後に専用インスタンスを有効化します。

```bash
systemctl --user enable --now tunnel-client@searxng.service
systemctl --user status tunnel-client@searxng.service --no-pager
```

同じプロファイルをsystemdで稼働させた状態で、`tunnel-client runtimes connect`からもう一つ起動しないでください。既存の`agy`・`hermes`・`opencode`プロファイルは別サービスです。

接続後は、トンネルの健全性・ポーリングと、OpenAIクラウド側からのツール一覧取得・実際の`searxng_search`呼び出しを別々に確認します。ChatGPTでは接続方式Tunnelに同じIDを指定します。ローカル検証の成功だけではクラウド側の接続完了とは判断しません。

## 永続キャッシュ

MCPサーバーはホストの`server.py`、検索サーバーはDockerのSearXNGです。検索結果のキャッシュはSearXNG側の追加モジュールで実行します。このため、MCP以外からのJSON API検索も同じキャッシュを共有します。対象は`GET /search?format=json`と`GET /?format=json`です。

保存にはSearXNG標準の`ExpireCacheSQLite`を拡張した`RetainedCache`を使います。内部エンジン用の`EngineCache`も同じ永続DBへ接続します。検索結果の期限なし保存と、自動清掃を停止する保持モードを追加しています。キャッシュ用の外部サービスや追加Python依存はありません。[SearXNGのEngineCache仕様](https://docs.searxng.org/dev/engines/enginelib.html#searx.enginelib.EngineCache)

設定ファイルは[searxng/cache.yml](searxng/cache.yml)です。

| 設定 | このホストの設定 | 意味 |
| --- | ---: | --- |
| `search_ttl_seconds` | `null` | 一般検索は期限なしで再利用 |
| `news_ttl_seconds` | `null` | ニュース・`time_range=day`も期限なし |
| `weather_ttl_seconds` | `null` | 天気・通貨も期限なし |
| `empty_ttl_seconds` | `null` | エラーのない0件の検索も期限なし |
| `retain_expired_entries` | `true` | 自動削除を停止し、期限切れの内部情報もDBに保持 |
| `engine_default_ttl_seconds` | 604800 | 内部情報の更新判定の既定期間は7日。エンジン指定が優先。期限が過ぎても保持モード中は行を削除しない |
| `maintenance_seconds` | 300 | 自動削除を有効にした場合の清掃間隔。保持モード中は清掃を実行しない |
| `enabled` | `true` | 検索JSON全体のキャッシュを有効化 |

2026-11-03のユーザー指定により、検索結果は期限なし・キャッシュの自動削除なしで運用します。
検索用TTLの`null`は期限なし、`0`はその種類の保存・再利用の無効化、正の整数は秒数です。
未指定時の有限TTLも引き続きサポートします。設定変更後はコンテナの再起動で反映します。
期限なしへ移行するときは、まだDBに残っている検索応答の期限をSQLの`NULL`へ変更し、本文と取得時刻は保持します。
内部情報は期限切れ後に必要に応じて再取得し、同じキーの値を更新します。古い内部情報を期限切れだけで自動削除することはありません。
検索結果も`force_refresh: true`で明示的に更新できます。取得失敗時は以前の保存内容を保持します。

保存先はコンテナ内の`/var/cache/searxng/persistent-cache/cache.sqlite`です。既存の名前付きボリューム`searxng-mcp-local_searxng-data`へ保存されるため、MCP終了、SearXNG再起動、コンテナ再作成後も残ります。ボリュームを削除する`docker compose down -v`はキャッシュも削除します。

キャッシュキーには検索語、言語、カテゴリ、エンジン、期間、ページ、セーフサーチ等のHTTPパラメーターとSearXNG設定の識別子を含めます。MCPの`organic_only`と`max_results`は返却時に適用します。一度2件を要求した検索でも、次回5件を要求すると保存済みのページ全体から返せます。同時に来た同じ検索も再利用します。

MCPのカテゴリ検索でDuckDuckGoのHTML経路を除外するときは、その条件をキャッシュキーにも含めます。同じ条件で取得した応答を再利用します。

HTTPエラー、結果が0件でエンジン障害がある応答、不正JSONは保存しません。CookieやAuthorizationを持つリクエストと`Cache-Control: no-store`は共有キャッシュを使いません。

検索結果・直接回答・情報ボックスがすべて空の旧キャッシュは、初回の再利用時に再検索します。正常な空応答が確認できれば保存し、再検索が失敗した場合は旧レコードを保持します。

結果には従来の4項目に加え、元の取得時刻`retrieved_at`と`cache_status`を返します。`cache_status`は`MISS`（初回検索）、`HIT`（再利用）、`REFRESH`（強制更新）です。取得元が追加キャッシュ情報を返さない場合は`null`です。HTTPから直接確認する場合は`X-SearXNG-Cache`と`Age`ヘッダー、JSON内の`_cache`も使用できます。

最新の結果を明示的に取得するMCP入力：

```json
{"query": "searxng", "engines": ["github"], "language": "all", "force_refresh": true}
```

CLIからの強制更新：

```bash
.venv/bin/python test_client.py --url http://127.0.0.1:8081 --query searxng --engines github --language all --refresh
```

使用量の確認、明示的な検索結果削除、メンテナンス操作：

```bash
sudo docker compose exec -T searxng /usr/local/searxng/.venv/bin/python /opt/searxng-cache/cache_admin.py status
sudo docker compose exec -T searxng /usr/local/searxng/.venv/bin/python /opt/searxng-cache/cache_admin.py clear-searches
sudo docker compose exec -T searxng /usr/local/searxng/.venv/bin/python /opt/searxng-cache/cache_admin.py maintenance
```

保持モード中は`maintenance`も自動清掃を実行しません。`clear-searches`は明示的な削除命令です。
ご指定により、キャッシュ全体の容量上限も実装していません。SQLite本体には空き領域なども含まれます。

DockerサービスはOS起動時の自動起動が有効です。SearXNGコンテナは`restart: unless-stopped`で起動します。手動停止したコンテナは、停止状態を維持します。OS再起動そのものは検証目的では実行していません。

## トップページのキャッシュ統計

`web/index.html` がトップページです。SearXNGコンテナ内の追加モジュール
`native_cache/cache_stats.py` が、`GET /api/cache-stats` へ読み取り専用の集計を返します。
`native_cache/cached_app.py` で既存のFlaskアプリに登録し、新しい常駐サービスは追加しません。
Caddyでは `/` にHTMLを配信し、`/api/cache-stats` だけをバックエンドの
`127.0.0.1:8081` へ転送します。MCPのアクセス制限は別に維持します。

表示する情報は次のとおりです。

- 保存レコード総数と、検索結果JSON・検索エンジン内部情報などの種類別件数。
- DBの期限による期限内・期限切れ・期限なし件数。期限なしの検索応答は`expire IS NULL`で記録します。期限内件数は検索条件や設定まで一致するキャッシュヒットの保証ではありません。
- 直列化された保存値のバイト数と、SQLite本体・WAL・SHMのファイル容量・合計。
- 現在のキャッシュ保持期間の設定と、統計の最終集計時刻。

検索語・保存キー・結果の本文・URL・内部パスは統計APIに含めません。
保存値の復号・デシリアライズも行いません。読み取り用のSQLite接続を使用し、
統計の取得で期限切れ清掃、チェックポイント、検索リクエストを実行しません。
DBが利用できない場合は503を返し、空キャッシュの0件と区別します。

HTMLと統計APIは `Cache-Control: no-store` で配信します。
ページ表示中は10秒ごとに再取得し、タブへ戻った際と手動ボタンでも更新できます。
更新に失敗した場合は前回の値を残して、その集計が古いことを表示します。
現在の期限なし・自動削除停止の方針と、容量上限を設けない方針を表示します。

Brave Web は既定検索で無効です。エンジンを明示すれば利用でき、画像・動画・ニュースは個別の既定設定に従います。
`cache.yml` の `previous_settings_tags` に登録した設定の保存済み応答は、同じ検索引数で元の取得時刻のまま再利用できます。更新要求は現行設定のキーへ保存します。
Wikipedia・Wikidata・OpenStreetMap を有効にするには、運用者が許可した連絡先を
`searxng/secret.env` の `SEARXNG_CONTACT_URL` に設定します。上流エンジンへのリクエストに使われます。

派生コンテナのビルド時は `SOURCE_REVISION` にGitの短縮コミットを渡します。
未コミット変更がある場合は `.dirty` を付けます。イメージのラベルと起動ログは
上流の `2026.12.4-e734a72f5` に `+local.<revision>` を付けて識別します。
追加ラベルは `work.moukaeritai.searxng-cache.*` を使用し、上流イメージのラベルも保持します。
引数のないビルドは `+local.archive` と表示されます。

```bash
sudo docker compose build --build-arg SOURCE_REVISION="$(git rev-parse --short=12 HEAD)" searxng
sudo docker compose up -d --no-build searxng
```

## 利用できる検索サービス

2026-10-31（UTC）に、このホストから各エンジンを個別に呼び出して検査しました。最初に328種類を検査し、0件だった37種類はサービスに合った検索語でも確認しました。設定不足だったPipedの音楽モードも修正して検査しています。

| 状態 | 種類数 |
| --- | ---: |
| 登録済み・名前を指定して選択可能 | 329 |
| 結果または回答を確認し、既定で有効化 | 198 |
| 登録済み・今回エラー（手動選択で再試行可能） | 105 |
| 登録済み・今回0件（手動選択で再試行可能） | 26 |
| APIキー・別バックエンドなどの条件があり未登録 | 23 |
| 同梱設定の全エンジン定義 | 352 |

198種類の内訳は通常結果を取得した193種類と、回答・情報ボックスを取得した5種類です。画像・動画・ニュースの別モードを別々に数えており、独立した企業数とは異なります。結果は検査時点の観測です。0件という結果だけでは、そのサービスが故障しているとは判断していません。

全352定義の名称、URL（定義にある場合）、カテゴリ、登録状態、既定設定、実行した検索語、検査時刻、エラー理由を[engine-catalog.csv](engine-catalog.csv)と[engine-catalog.json](engine-catalog.json)へ保存しています。

動作を確認した主なサービス：

| 分野 | サービス例 |
| --- | --- |
| 一般Web | Bing、DuckDuckGo、Brave、Google CSE、Yahoo、Yandex、Naver、MWMBL、Wiby |
| 開発・コード | GitHub、GitLab、Codeberg、Gitea、Stack Overflow、MDN、Microsoft Learn、Hacker News |
| AI・データセット | Hugging Faceモデル・Datasets・Spaces |
| 学術 | arXiv、PubMed、Crossref、Semantic Scholar、OpenAlex、Europe PMC、OpenAIRE |
| パッケージ | npm、crates.io、pub.dev、Packagist、pkg.go.dev、Hoogle |
| ニュース | Bing News、DuckDuckGo News、Brave News、Naver News、Tagesschau、ANSA |
| 画像・動画 | Bing、DuckDuckGo、Brave、Pixabay、Flickr、Pexels、YouTube、Dailymotion |
| 音楽 | SoundCloud、Deezer、Mixcloud、Piped Music、Radio Browser |
| 百科事典・辞書・翻訳 | Wikipedia、Wikidata、Jisho、Duden、MyMemory |
| 地図・天気 | OpenStreetMap、Apple Maps、Photon、Open-Meteo |

Google本体、Google Scholar、Startpage、Qwantなどは、このホストからの検査で拒否・CAPTCHAなどになったため、名前を指定したときに試行する設定です。Google CSEは通常検索・画像検索の両方で結果を確認しました。APIキー必須のBrave API、Exa、DeepLなどは、認証情報を追加せず未登録にしています。

Mojeekの3モードは同梱実装が重いProof-of-Work CAPTCHAを解くため未登録を維持しました。ChinaSoは公式文書が追跡用URLの問題を明示しているため未登録を維持しました。Torが必要なAhmia・Torch、接続先が未設定のElasticsearch・Torznabも条件を一覧に記録しています。[公式エンジン設定](https://docs.searxng.org/admin/settings/settings_engines.html)、[ChinaSoの公式説明](https://docs.searxng.org/dev/engines/online/chinaso.html)

SearXNGの`disabled: true`は既定検索からの除外を意味し、エンジン自体の削除ではありません。このMCPでは既定で無効のエンジンも`engines`引数で選べます。存在しない名前はエラーにし、ほかの検索先への意図しない切り替えを防ぎます。`engines`指定時は、SearXNGが既定カテゴリの検索先も追加しないように、HTTPリクエストから`categories`を省きます。[公式のdisabled / inactiveの区別](https://docs.searxng.org/admin/settings/settings_engines.html)

一覧ツールの入力例：

```json
{"category": "science", "enabled_only": true}
```

`searxng_list_engines`は`category`、`name_contains`、`enabled_only`で絞り込めます。返す項目は`name`、`categories`、`enabled_by_default`、`shortcut`、`language_support`、`time_range_support`です。

検索先を選ぶ入力例（`searxng_search`）：

```json
{
  "query": "quantum computing",
  "engines": ["arxiv", "pubmed", "crossref"],
  "language": "all",
  "max_results": 10
}
```

`query`内の`!bang`はSearXNG固有の検索先指定です。`engines`引数で検索先を選ぶ場合は、通常の検索語を渡してください。MCPクライアントを再起動すると追加したツールを読み込めます。

```bash
.venv/bin/python test_client.py --url http://127.0.0.1:8081 --list-engines --engine-filter google
.venv/bin/python test_client.py --url http://127.0.0.1:8081 --query python --engines github --language all --require-results
.venv/bin/python test_client.py --url http://127.0.0.1:8081 --query 'en-ja hello' --engines 'mymemory translated' --language all --require-results
```

再調査用の読み取り専用スクリプトは`probe_engines.py`です。全エンジンへ各1回検索するため、通常の動作確認には`test_client.py`を使用します。検査結果を出力しても設定は自動変更しません。

```bash
.venv/bin/python probe_engines.py --engines bing duckduckgo 'google cse' --output logs/engine-recheck.json
```

このホストの拡張前の設定は、Git管理外の`searxng/settings.before-engine-expansion.yml`に保存しています。

## クライアント設定

以下の JSON は元の Ubuntu ホスト上での例です。`configs/*.json` の `/absolute/path/to/searxng` は自分のチェックアウトの絶対パスに置き換えます。仮想環境を有効化するシェル処理は不要です。既存設定がある場合は`mcpServers`内へ`searxng`のエントリーを追加してください。

### Claude Desktop

Developer設定の「Edit Config」で開く`claude_desktop_config.json`へ、[configs/claude-desktop.json](configs/claude-desktop.json)の内容を追加し、アプリを再起動します。[公式ローカルサーバー接続ガイド](https://modelcontextprotocol.io/docs/2026-07-28/develop/connect-local-servers)

```json
{
  "mcpServers": {
    "searxng": {
      "command": "/data/searxng/codex/local-enhancements/integrations/mcp/.venv/bin/python",
      "args": ["/data/searxng/codex/local-enhancements/integrations/mcp/server.py"],
      "env": {
        "SEARXNG_URL": "http://127.0.0.1:8081",
        "SEARXNG_TIMEOUT": "30"
      }
    }
  }
}
```

### Cursor / Claude Code

Cursorはプロジェクトの`.cursor/mcp.json`または`~/.cursor/mcp.json`へ、[configs/cursor.json](configs/cursor.json)を追加します。[Cursor公式設定](https://cursor.com/docs/mcp)

Claude Codeはプロジェクトルートの`.mcp.json`へ、[configs/claude-code.json](configs/claude-code.json)を追加します。両者の設定JSONは同じです。[Claude Code公式設定](https://code.claude.com/docs/en/mcp)

```json
{
  "mcpServers": {
    "searxng": {
      "type": "stdio",
      "command": "/data/searxng/codex/local-enhancements/integrations/mcp/.venv/bin/python",
      "args": ["/data/searxng/codex/local-enhancements/integrations/mcp/server.py"],
      "env": {
        "SEARXNG_URL": "http://127.0.0.1:8081",
        "SEARXNG_TIMEOUT": "30"
      }
    }
  }
}
```

## 検証とログ

[新規サイト用の Caddy 設定](oauth/deploy/Caddyfile.example) は両 MCP 経路のアクセスログを抑止します。以下の Caddy ログとの照合は、別途ログを設定したサイト向けです。

`searxng_search` はHTTPとSTDIOの両方で、呼び出しごとに `search_completed` を1行のJSONとしてstderrに記録します。所要時間、結果区分、返却件数、エンジン名、バックエンドHTTPステータス、キャッシュ状態を含みます。成功時の照合IDは `search_info.request_id`、エラー時は上記のエラー情報にあります。照合IDはSearXNGにも渡され、コンテナの `mcp_backend_completed` ログで同じIDのHTTP処理を確認できます。検索語・結果本文・応答ヘッダーの認証情報はこれらのログ項目に含めません。

`initialize`、`tools/list`、`tools/call` はSDKが受信した時点で `mcp_request` に記録します。HTTPのPOST応答は照合IDを `X-Request-ID` にも返します。Caddyでは各MCP用 `reverse_proxy` に [MCPのプロキシヘッダー](deploy/mcp-proxy-headers.caddy) の `searxng_mcp_proxy_headers` を読み込み、MCP側の `ingress: "caddy"` とCaddyのJSONアクセスログの応答ヘッダーを使って照合します。Secure MCP TunnelのSTDIO呼び出しは `tunnel-client@searxng.service` のジャーナルで確認できます。

疎通試験は `test_client.py --probe` を使います。MCPリクエストの `params._meta` に `"searxng.moukaeritai.work/probe": true` を指定すると、完了ログの `traffic` が `probe` になります。その他の検索は `unlabeled` です。試験を除いた集計例は次のとおりです。

```sh
journalctl --user -u searxng-mcp-http.service -u tunnel-client@searxng.service --since today -o cat |
  jq -R 'fromjson? | objects | select(.event == "search_completed" and .traffic == "unlabeled")'
```

2026-10-31（UTC）の検証結果を残しています。検索内容を含むログは非公開です。再試験には次節のコマンドと [OAuth 結合試験](oauth/tests/README.md) を使えます。

| 検証 | 結果 |
| --- | --- |
| MCPの単体・両トランスポート | 24テスト成功 |
| ChatGPTからの実検索 | Bing・arXivなどの成功をユーザーが確認。サーバー側でもMCP初期化・クラウドへの応答受理を観測 |
| 実検索のHTTP・STDIO確認 | 両方で3件を取得 |
| tunnel-clientのローカル中継 | 両方式で検索成功 |
| SearXNG標準SQLiteを使うキャッシュ | 16テスト成功 |
| 別MCPプロセスで再利用 | 2件取得後、保存済み応答から5件を返却 |
| コンテナ再作成後の再利用 | 元の取得時刻を保った`HIT` |
| 使用量・期限設定 | 永続DBを確認 |
| 拡張後の既定検索 | 5件取得 |
| GitHubを指定したMCP検索 | 3件取得 |
| Wikidataの情報ボックス | Pythonの説明を取得 |
| Open-Meteoの天気 | 気温・体感温度・湿度・風速を取得 |
| MyMemoryの翻訳回答 | `hello : こんにちは`を取得 |
| 個別エンジン検査 | 一次328種類・追加38種類 |
| 実検索：`SearXNG`、`ja-JP` | 5件取得 |
| 実検索：`Python`、`all`、`week` | 3件取得 |
| 接続不能・HTML応答 | `isError=true`、終了コード1を確認 |
| 3クライアントの設定JSON | すべてMCP初期化・ツール一覧取得成功 |
| JSON APIの直接確認 | HTTP 200、JSON、35件取得 |


### 外部検索を伴わないテスト

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m pip check
```

自動テストで、入力・URL検証、HTTPパラメーター、件数制限、HTML整形、不正JSON、400/403/429/503、接続不能、タイムアウト、エンジン一覧・絞り込み、検索先の指定、未登録名の拒否、翻訳・回答・情報ボックスの変換、強制更新と取得時刻の引き継ぎ、HTTPとSTDIOでの同等の動作を確認します。実際のSTDIO子プロセスとローカルHTTPテストサーバーを使い、MCPの初期化、ツール一覧、`isError`、エラー後の検索成功も検証します。

キャッシュ・統計側のテストは、Docker 内の SearXNG 標準 SQLite 実装と Flask テストアプリを使用します。有限 TTL と期限なし、期限切れ行の保持、検索応答の移行、取得時刻の維持、同時検索の再利用、強制更新と失敗時の保全、統計 API の読み取り・秘匿性、DuckDuckGo Web の制限応答を検証します。テスト時に外部ネットワークは使いません。

```bash
sudo docker run --rm --network none --entrypoint /usr/local/searxng/.venv/bin/python --workdir /opt/searxng-cache searxng-mcp-cache:2026.12.4 -m unittest discover -s tests -v
```

### 派生イメージとフォーク本体の同期

Docker のビルドコンテキストは `integrations/mcp` に限定しています。[Dockerfile](Dockerfile) は固定イメージ内のファイルに [DuckDuckGo Web の差分](native_cache/duckduckgo_web.patch) を適用し、古いバイトコードを除きます。[整合性テスト](tests/test_docker_engine.py) は完全なツリーと Git があれば、浅いクローンでも差分の宛先と [フォークの実装](../../searx/engines/duckduckgo_web.py) を照合します。

メンテナーがエンジンを変更した場合だけ、次のコマンドで差分を作り直します。`integrations/mcp` から実行し、変更がコミット済みで、固定イメージに対応する上流のコミットが手元に必要です。イメージ更新時は比較元も見直します。差分を確認してから再ビルドし、上のキャッシュ側テストも実行してください。

```bash
(
  set -eu
  tmp=$(mktemp)
  trap 'rm -f -- "$tmp"' EXIT
  git -C ../.. -c diff.suppressBlankEmpty=true diff --no-color --no-ext-diff \
    --no-renames --full-index e734a72f5e87de5ab424006fb40b745c93dc9bbe HEAD \
    -- searx/engines/duckduckgo_web.py > "$tmp"
  git -C ../.. apply --check --reverse "$tmp"
  install -m 0644 "$tmp" native_cache/duckduckgo_web.patch
)
```

### 実際の SearXNG を STDIO から検索する

```bash
.venv/bin/python test_client.py --url http://127.0.0.1:8081 --query SearXNG --require-results
.venv/bin/python test_client.py --url http://127.0.0.1:8081 --query Python --language all --time-range week --max-results 3 --require-results
```

`test_client.py`はMCP初期化、ツール登録、構造化応答、必須4フィールド、件数上限を検証します。成功は終了コード0、MCPエラーや`--require-results`指定時の0件は終了コード1です。

ローカルクライアントは設定 JSON のコマンドで初期化とツール一覧取得を検証しました。ChatGPT からの OAuth 登録は [別の手順](oauth/ChatGPT.md) で確認しています。

## ファイル構成

以下はワークツリーからの相対パスです。

```text
AGENTS.md                    開発・検証手順
server.py                    MCPサーバー（STDIO・Streamable HTTP）
run.sh                       仮想環境を使用する起動スクリプト
test_client.py               MCP接続と実検索の確認
requirements.lock            検証用に固定した Python 依存
requirements.txt             MCP サーバーの直接依存
oauth/                       Pocket ID 連携・Caddy・ゲートウェイ・結合試験
Dockerfile                   SearXNGの永続キャッシュ統合
compose.yaml                 SearXNGの起動・ボリューム設定
native_cache/                SearXNG標準SQLiteを使う追加モジュールとテスト
searxng/settings.yml         検索エンジン設定（秘密値を含めない）
searxng/cache.yml            キャッシュ期間・保存場所
configs/                     MCPクライアント・トンネル・HTTPサービスの設定例
tests/                       MCPサーバーと両トランスポートのテスト
probe_engines.py             検索エンジンの個別検査
engine-catalog.csv           検査時点の公開エンジン一覧
engine-catalog.json          同一覧のJSON
```

`searxng/secret.env`、`.venv/`、`logs/`と移行前の設定スナップショットはローカルに保持し、Gitには保存しません。検索キャッシュ本体はDockerの名前付きボリュームに保持します。

## Service icon

The original artwork is `web/favicon.svg`; PNG and maskable exports are in
`web/icons/`, with a real multi-size `web/favicon.ico` for legacy browsers.
`web/server-icons.json` contains the public MCP implementation icon metadata,
with PNG first and SVG as a scalable alternative. Keep its version queries in
sync with changes to the artwork. The icon images are public static assets;
MCP and application access policies are configured separately.

`deploy/icons.caddy` provides the `searxng_mcp_icons` snippet. Import its
file and then invoke the snippet with the absolute `web/` directory inside the
existing site block. Preserve the existing MCP and application access rules.

[新規ホストへの導入](oauth/SETUP.md)と、元ホスト専用の [ネイティブ配備](deploy/native-mcp/README.md)・[共同配備](deploy/rootfs/README.md) は別の手順です。
