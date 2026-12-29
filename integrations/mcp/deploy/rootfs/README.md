# arm のルートファイルシステムへのデプロイ

これは共有 Caddy を切り替えるホスト固有の記録です。
新規に構築する場合は [OAuth と IP 制限の手順](../../oauth/SETUP.md) を使えます。
そちらの手順は Crawl4AI や既存のトンネルを必要としません。

共同配備では `/data/searxng/codex/local-enhancements` と
`/data/crawl4ai/codex/local-enhancements` の各 `integrations/mcp` を使用します。
以下は SearXNG の `integrations/mcp` から実行し、Crawl4AI 側の共通ドライバーで切り替えます。

```sh
./deploy/rootfs/rollout stage
./deploy/rootfs/rollout activate "/home/ubuntu/.local/share/mcp-deploy/releases/${RELEASE_NAME:?stage で出力された名前を設定してください}"
```

このリポジトリのコミットから MCP、`requirements.lock`、Dockerfile、Compose、
設定、Web 静的ファイルを展開します。Compose プロジェクトは
`searxng-mcp-local` で、既存の名前付きキャッシュボリュームとシークレットを
引き継ぎます。稼働中の HTTP とトンネルの起動先、設定ファイルの bind mount は
ルートファイルシステム側を指します。

準備・検証・切り戻しは共通手順を参照してください。
[共通のデプロイ手順](https://github.com/TakashiSasaki/crawl4ai/blob/codex/local-enhancements/integrations/mcp/deploy/rootfs/README.md)
