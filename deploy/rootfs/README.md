# arm のルートファイルシステムへのデプロイ

`/data/searxng-mcp/main` と `/data/crawl4ai-mcp/main` を更新したうえで実行します。
Caddy を共有するため、準備と切り替えは Crawl4AI 側の共通ドライバーが行います。

```sh
./deploy/rootfs/rollout stage
./deploy/rootfs/rollout activate /home/ubuntu/.local/share/mcp-deploy/releases/<出力された名前>
```

このリポジトリのコミットから MCP、`requirements.lock`、Dockerfile、Compose、
設定、Web 静的ファイルを展開します。Compose プロジェクトは
`searxng-mcp-local` で、既存の名前付きキャッシュボリュームとシークレットを
引き継ぎます。稼働中の HTTP とトンネルの起動先、設定ファイルの bind mount は
ルートファイルシステム側を指します。

準備・検証・切り戻しは共通手順を参照してください。
[共通のデプロイ手順](https://github.com/TakashiSasaki/crawl4ai-mcp/blob/main/deploy/rootfs/README.md)
