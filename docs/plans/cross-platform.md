# Windows・macOS・Linux で同じように動かす

Status: `[x]` 実装済み(2026-11-08)。サーバー(Linux)へのデプロイの前提。macOS の CI は 2026-12-24 に削除した(末尾)。

## 目的

開発環境が Windows のため、起動のしくみ(`start-local.bat`、対話キー、プロセス停止、自動起動)が
Windows 専用になっている。macOS の PC と、デプロイ先の Linux(EC2 など)でも、同じ手順で動かせるようにする。
アプリ本体(API・Worker・DB・フロントエンド)は、すでに OS に依存しない(CI は Linux で全テストを通している)。
依存が残るのは起動まわりと、ファイル権限だけ。

## 調査の結果(Windows 依存の箇所)

| 箇所 | Windows 専用の部分 | 対応 |
|---|---|---|
| `scripts/start_local.py` | 対話キー(`msvcrt`)。POSIX では「Windows が必要」と終了する | `termios`/`select` で、同じキー(R/A/Q)を読む。標準入力が端末でないときは、キー操作なしで動かす |
| 同上 | ポートの占有確認(`SO_EXCLUSIVEADDRUSE`)、ウィンドウタイトル、警告ダイアログ、プロセスグループ(`CREATE_NEW_PROCESS_GROUP`) | POSIX は `SO_REUSEADDR`(LISTEN 中のポートは拒否、TIME_WAIT は許す)、エスケープシーケンスのタイトルとベル、`start_new_session` |
| 同上 | Node.js の探索が `C:\Program Files\nodejs` だけ | OS ごとの慣例の場所(Homebrew など)も探す |
| `start-local.bat` | Python 環境を `.venv\Scripts\python.exe` で探す | 同じ探索をする `start-local.sh` を追加 |
| `scripts/windows/` | ログオン時の自動起動(タスクスケジューラ)と再起動ループ | 再起動ループの `scripts/unix/run_trading_worker.sh` を追加(systemd・launchd・tmux から呼ぶ) |
| `app/security/secret_store.py` | 暗号化した秘密ファイルが、umask 任せの権限(通常 0644)で作られる。Windows では ACL が既定で保護される | POSIX では、ディレクトリを 0700、ファイルを 0600 で作る |
| `README.md` | PowerShell のコマンドだけ | macOS / Linux の手順を併記 |

Worker の終了シグナル(`SIGTERM`/`SIGBREAK`)、DB・取引所・暗号化の各コードは、すでに両対応。

## 変えないこと

- アプリのロジック・API・DB スキーマ。
- 本番取引の制限(paper/testnet 限定)。
- Windows の起動方法(`start-local.bat` のダブルクリック)。

## 検証の方針

- 単体テスト: 起動スクリプトの POSIX 分岐を、Windows 上でも OS を差し替えて検査する。
- **CI で 3 つの OS を動かす**: 既存の Linux に加え、macOS と Windows で pytest(DB 不要分)とフロントエンドの
  lint・test・build を実行する(`cross-platform` ジョブ)。手元に macOS・Linux が無いので、これが実機での検証になる。
- 手元の Windows: 全テスト、ruff、mypy(`--platform win32` も)。

## Dockerでの Linux 検証(2026-11-08)

手元の Windows から、CI と同じ版の Linux + PostgreSQL でテストを流せるようにした(`scripts/test_in_docker.py`、
`docker-compose.test.yml`、`docker/test.Dockerfile`)。使い方は README。デプロイ用のイメージではない。

初回の実行で、CI では見つからなかった問題が 2 つ見つかった(どちらも、DB を使うテストと使わないテストが
**同じセッション**で動くと起きる。CI は両者を別のジョブで流すため、露見しなかった)。

- `alembic/env.py` の `fileConfig` が、既存のロガーをすべて無効にし、以降のテストのログ出力が消えた
  (ログのテスト 4 件が失敗)。`disable_existing_loggers=False` にした(`docs/knowledge/alembic-fileconfig-silences-loggers.md`)。
- `test_the_launcher_starts_the_trading_worker_unless_told_not_to` が、実行する PC に Node.js があることを
  前提にしていた(CI のランナーには入っている)。Node.js の探索を差し替えた。

結果: 1162 件成功、1 件スキップ(Windows 専用の `SIGBREAK`)。CI で skip されている DB 必須の 131 件も含む。

## 検証できないこと(記録)

- macOS・Linux での対話的な起動(キー入力、ブラウザの自動オープン)は、CI では確認できない
  (端末が無い)。利用者の Mac / 実際のサーバーで、初回に確認する。
- systemd・launchd への登録手順は、このリポジトリでは用意しない(サーバーの準備と一緒に行う)。
  再起動ループのスクリプトだけを、どちらからも呼べる形で置く。

## macOS の CI を外した(2026-12-24)

GitHub の macOS の実行機が確保できず、`cross-platform (macos-latest)` が打ち切られて失敗表示になることが
続いた。利用者の判断で、まず `main` の必須チェックから外し、その後ジョブ自体を削除した。

- macOS 向けのコード(`start-local.sh`、`scripts/unix/`、`start_local.py` の POSIX 分岐)は残す。POSIX の
  分岐は Linux の CI で実行される。
- **macOS での動作は、以後どこでも確かめていない。** Mac で使う前に、手元で `python -m pytest` と
  `./start-local.sh --check` を実行する。
- 戻す場合は、`ci.yml` の matrix に `macos-latest` を足す。

