# AI System Trading

AIモデルとテクニカル分析指標を利用し、複数の取引所にまたがる取引を管理するためのプロジェクトです。

> [!WARNING]
> 現在は開発初期段階です。実際の資金を使った取引には使用しないでください。

> ドキュメントの案内は [docs/README.md](docs/README.md)(全体の説明・売買ロジック・システム仕様・API/DBリファレンス)。

## 開発環境

- Python 3.13
- Node.js 22
- PostgreSQL 16以上
- Git

Windows・Linux で動きます(CI でテストしています)。macOS 向けの起動スクリプトもありますが、CI では確かめていません(`docs/plans/cross-platform.md`)。
このREADMEのコマンドは PowerShell で書いています。macOS / Linux(bash・zsh)では、次のように読み替えてください。

| Windows(PowerShell) | macOS / Linux |
|---|---|
| `python -m venv .venv313` | `python3.13 -m venv .venv` |
| `.\.venv313\Scripts\Activate.ps1` | `source .venv/bin/activate` |
| `.\.venv313\Scripts\python.exe -c "..."` | `python -c "..."`(仮想環境を有効にした状態) |
| `Copy-Item .env.example .env` | `cp .env.example .env` |
| `Set-Location frontend` | `cd frontend` |
| `start-local.bat` | `./start-local.sh` |

前提のインストール例(macOS / Homebrew): `brew install python@3.13 node@22 postgresql@16`。
Linux は、ディストリビューションのパッケージか公式の配布で、Python 3.13・Node.js 22・PostgreSQL 16以上を用意してください。
macOS / Linux では、起動スクリプトが `.venv` → `.venv313` の順で、`bin/python` を探します。

```powershell
python -m venv .venv313
.\.venv313\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]" -c requirements-lock.txt
```

`.env.example`を`.env`へコピーし、ローカルPostgreSQLの接続情報を設定します。実際のパスワードやAPIキーはコミットしないでください。

```powershell
Copy-Item .env.example .env
python -m alembic upgrade head
python -m uvicorn app.main:app --reload
```

`Copy-Item`だけではDB接続は完了しません。`.env`の`DATABASE_URL`にある`trade_bot_user`と`change-me`は例示値なので、pgAdminで実際に接続できるユーザー名とパスワードへ変更してください。まず既存環境を確認する場合は、次の形式で設定します。

```dotenv
DATABASE_URL=postgresql+psycopg://postgres:実際のパスワード@localhost:5432/general_system_db
```

パスワードに`@`、`:`、`/`、`#`、`%`などが含まれる場合はURLエンコードが必要です。

セッションCookie署名鍵とローカル暗号化Secret Storeには、それぞれ別のランダム値を設定します。次のコマンドで値を生成し、表示された値を`.env`の`SESSION_SIGNING_SECRET`と`SECRET_ENCRYPTION_KEY`へ設定してください。値はコミット、チャット送信、スクリーンショット共有をしないでください。

```powershell
.\.venv313\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
.\.venv313\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

```dotenv
SESSION_SIGNING_SECRET=1つ目のコマンドで生成した値
SECRET_ENCRYPTION_KEY=2つ目のコマンドで生成した値
SECRET_STORE_PATH=.secrets
```

ログインには外部OIDC IdP(Auth0、Okta、Microsoft Entra ID等)が必要です。`.env`の`OIDC_ISSUER`/`OIDC_CLIENT_ID`/`OIDC_CLIENT_SECRET`をそのIdPの値に設定し、`OIDC_REDIRECT_URI`(既定値`http://localhost:8000/api/v1/auth/callback`)をそのIdP側のRedirect URI許可リストへ登録してください。未設定の間は`/auth/login`が503を返します(認証以外のAPI動作確認には影響しません)。

FastAPIサーバーを起動する際には以下のコマンドで起動します。
```powershell
fastapi dev app/main.py
```

既に`postgresql_schema_v0.1.sql`を適用済みのDBでは、内容を確認したうえで`python -m alembic stamp head`を使い、同じDDLを再実行しないでください。

別のターミナルでフロントエンドを起動します。

```powershell
Set-Location frontend
npm install
npm run dev
```

- React: `http://localhost:5173`
- FastAPI docs: `http://localhost:8000/docs`
- API health: `http://localhost:8000/api/v1/health`
- DB health: `http://localhost:8000/api/v1/health/db`

### まとめて起動・再起動(Windows / macOS / Linux)

初回セットアップ後は、Windowsではプロジェクト直下の **`start-local.bat` をダブルクリック**、macOS / Linuxでは端末で **`./start-local.sh`** を実行してください(以下、`start-local.bat`と書く箇所は、macOS / Linuxでは`./start-local.sh`です。端末の起動操作のキーも同じです)。
バックエンド・フロントエンドと、3つのWorker(市場データ・トレーディング・通知)を1つのウィンドウで起動し、
準備ができたらブラウザーを開きます。`.env`の`OIDC_ISSUER`が開発用ログインサーバー(`http://127.0.0.1:9000`)の
場合は、それも一緒に起動します(実際のIdPを設定しているときは起動しません)。

- 起動ウィンドウで **R**: API/画面だけを再起動（Enter不要）。市場データWorkerには触れないので、
  進行中の取得を止めずにバックエンド/フロントエンドのコード変更を反映できます。
- **A**: Worker含む全プロセスを停止して再起動。
- **Q** または **Ctrl+C**: この起動操作で開始したプロセスを停止して終了。
- ウィンドウの×や強制終了ではなく、Qで終了してください。
- macOS / Linuxでは、端末が無い環境(サービスとして起動など)ではキー操作は無効で、SIGTERM/Ctrl+Cで停止します。Worker停止の警告はダイアログではなく、端末のベルとタイトルで知らせます。
- `start-local.bat --check`: 環境・ポート・DBのマイグレーションの状態を確認し、起動しません。
- `start-local.bat --no-browser`: ブラウザーを自動で開かず起動します。
- `start-local.bat --no-trading-worker`: トレーディングWorkerを起動しません。ログオン時の自動起動
  (Windows: `scripts/windows/register_trading_worker_task.ps1`、macOS / Linux: `scripts/unix/run_trading_worker.sh`を
  systemd・launchd・tmuxなどから起動)で動かしているPCで使います。二重に動いても
  評価は足ごとに冪等なので害はありませんが、処理とログが倍になります。

PostgreSQLはあらかじめ起動してください。依存関係のインストール、DBマイグレーション、
`.env`や資格情報の書き換えは自動では行いません。ただし起動時にDBのマイグレーションが最新かを
読み取りで確認し、古い・未適用・確認できない場合は`[WARN]`を表示します(適用は
`alembic upgrade head`で手動で行います。未適用のままだと画面やWorkerが失敗することがあります)。実行可能なプロジェクト内のPython 3.13環境を
`.venv` → `.venv313` の順で選択します。壊れた仮想環境はREADMEの手順で再作成してください。

8000/5173番ポートが使用中なら起動を中止します。以前の手動起動サーバーは、そのターミナルで
停止してからbatを起動してください。他のプロセスを勝手に終了したり、別ポートへ変更したりしません。
すべてローカルPCだけに公開します。バックエンドの自動リロードは使わず、Rで再起動します。
起動準備完了時の`Ready:`表示にWorkerの状態（稼働中/停止・要確認）も表示されます。
Workerが単独で終了した場合（例: 必須DBリビジョン未適用）は`[WARN]`が表示され、
API/画面は継続します。`A`キーでWorkerを再起動できます。

市場データの自動取得は独立したWorkerプロセスが行います。
DBのマイグレーションがコードの最新と一致しない場合、Workerだけが起動直後に
終了し、API・画面は通常どおり使えます（自動取得だけが止まります）。Workerの状態は、画面の
「システム状態」ページでも確認できます。

### 接続トラブルの確認順

1. `http://localhost:8000/api/v1/health`が開かなければFastAPIを起動する
2. APIは開くが`health/db`が503なら`.env`の`DATABASE_URL`を確認する
3. PostgreSQL側で`general_system_db`、接続ユーザー、パスワード、5432番ポートを確認する
4. 既にDDL適用済みなら、接続成功後に`python -m alembic stamp head`を実行する

## API

全エンドポイントと権限は [API リファレンス](docs/design/api/reference.md)(コードから自動生成)。起動後は
`http://localhost:8000/docs`(Swagger UI)でも確認できます。認証と認可、秘密情報の扱いは
[システム仕様書 §10](docs/design/system-specification.md)。

## 開発する

| 知りたいこと | 文書 |
|---|---|
| テスト・lint・型検査の実行、Docker でのテスト | [docs/development/testing.md](docs/development/testing.md) |
| 依存の更新、CI の対応、main の保護、リリース | [docs/development/dependencies-and-release.md](docs/development/dependencies-and-release.md) |
| ログイン後の画面の確認、バックテスト用データの取得 | [docs/development/local-data.md](docs/development/local-data.md) |
| 文書全体の案内 | [docs/README.md](docs/README.md) |

## ディレクトリ構成

```text
app/                         # FastAPIバックエンドの実行コード（唯一の配布パッケージ）
  api/                       # HTTP入出力
  connections/application/   # 接続管理ユースケース
  exchanges/                 # OANDA Practice / Binance Testnetクライアント
  market_data/               # 市場データ（domain/application/infrastructure/worker。Durable Worker含む）
  notifications/             # Outbox配信・汎用SMTPアダプタ・Notification Worker
  security/                  # OIDCログイン・セッション・RBAC・API資格情報の暗号化保存(secret_store.py)
  trading/application/       # 注文実行・リスク判定・trading halt・backtest replay
  trading/worker/            # Bot execution Worker（実行ループ）
  monitoring/                # システム状態とイベントログ
frontend/                    # Reactフロントエンド
scripts/                     # 起動・ペーパートレードの用意と確認・データ取得
  research/                  # 戦略検証用の比較スクリプト(結果はdocs/plans/に記録)
tests/                       # 自動テスト
```

コードの配置と処理の流れは [システム仕様書](docs/design/system-specification.md)、守るべき依存の向きは
[設計の原則](docs/architecture/current-and-target.md) を参照してください。

取引所APIキーなどの秘密情報はコミットせず、ローカルでは`.env`、CI/CDではGitHub ActionsのRepository Secretsを使用してください。
