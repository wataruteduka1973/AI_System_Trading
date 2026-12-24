# 確認とテストの手順

何をどこまで確かめるか(テストの方針と CI の構成)は [システム仕様書 §11](../design/system-specification.md)、
完了の条件は [Definition of Done](../quality/definition-of-done.md)。ここは手元で実行する手順。

## 静的解析とテスト

プロジェクトのPython 3.13環境を有効にして、開発用ツールを更新します。

```powershell
python -m pip install -e ".[dev]" -c requirements-lock.txt
```

```powershell
ruff check .
ruff format --check .
python -m mypy
python -m pytest
```

整形エラーは `ruff format .` で修正してから、上記チェックを再実行してください。
Ruffは `pyproject.toml` で版を固定し、ローカルとCIで整形結果がずれないようにしています。
型検査は `pyproject.toml` で `app`・`scripts` を対象にしています。
型定義のないBinance/OANDA SDK以外のエラーは無効化しません。
Windows用分岐も確認する場合は `python -m mypy --platform win32` を実行します
(macOS / Linuxの分岐は、既定の実行で検査されます)。
テストやmigration自身の厳格な型付けは対象外ですが、整形・lint・実行テストは継続します。

フロントエンドは次のとおり。

```powershell
Set-Location frontend
npm run lint
npm run test
npm run build
```

## Dockerで、Linux + PostgreSQL のテストを流す

CIと同じ版のLinux環境で、DBが必要なテストも含め、手元で全テストを流せます(Docker Desktopが必要)。
Windows・macOSの端末からでも、サーバー(Linux)に近い環境を確かめられます。

```powershell
python scripts/test_in_docker.py              # 全テスト(約1分。初回はイメージの取得とビルドが加わる)
python scripts/test_in_docker.py -k ledger -x # pytestの引数を渡せる
```

- `docker-compose.test.yml`(PostgreSQL 16 + テスト用イメージ `docker/test.Dockerfile`)を使います。DBは実行ごとに空で作り、終了時に消します
  (DBテストは、空でないDBを拒否するため)。ホストのPostgreSQLとは、ポートも中身も衝突しません。
- 依存は`requirements-lock.txt`の版で入ります。`.env`や秘密情報はイメージに入りません(`.dockerignore`)。
- 他のコマンドも、同じ環境で流せます: `docker compose -f docker-compose.test.yml run --rm --build tests ruff check .`
- macOSは、Dockerでは確かめられません(Dockerが動かすのはLinuxです)。CIでも実行していないので、Macで使う前には手元で確かめてください。

## 実 PostgreSQL を使うテスト(Docker を使わない場合)

試験は **空の専用PostgreSQLデータベース**（名前は `worker_test_` で始める）で実行します。
運用の `DATABASE_URL` は使わず、`WORKER_TEST_DATABASE_URL` に専用DBの接続先を設定して、`python -m pytest` を実行します
(CIの`worker-storage`ジョブと同じです。DBの無い環境でも、上の「Dockerで」の方法なら準備は要りません)。

各テストファイルは、空のDBを受け取り、終了時にスキーマごと削除して空に戻すので、続けて何度でも実行できます
(途中で強制終了した場合は、DBを作り直してください)。表があるDBや、名前が `worker_test_` で始まらないDBは拒否します。
`test_worker_runner_postgres.py` は、指定したDBの名前に `_runner_<乱数>` を付けた使い捨てDBを、テストごとに作って削除します。
共通の準備は `tests/postgres_support.py` にあります。
環境変数がない場合、PostgreSQL統合試験はskipされます（合格を意味しません）。
Worker本体の単体試験（signal処理、リビジョン確認、公平な巡回ロジック）は
`tests/test_worker_main.py` / `tests/test_worker_runner.py` にあり、DB不要で通常の
`python -m pytest` に含まれます。
