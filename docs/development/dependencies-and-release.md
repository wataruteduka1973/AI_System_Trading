# 依存の更新・CI の対応・リリース

CI と定期検査の構成は [システム仕様書 §11](../design/system-specification.md)。ここは、そのときに行う手順。

## 依存関係の更新

ライブラリの版は `requirements-lock.txt` に固定しています(`pip install ... -c requirements-lock.txt` で使う制約ファイル)。
`pyproject.toml` の範囲は「コードが動作を許す範囲」、ロックは「実際に使う版」です。ロックが無いと、CIが毎回その時点の最新を取得し、
上流の変更(例: SQLAlchemy 2.1の型の変更)で、手元で通っていたコードがCIだけ落ちます。

`pyproject.toml` の依存を足す・範囲を変えるときは、ロックを作り直してください(`uv`は生成にだけ使うツールで、プロジェクトの依存ではありません)。

```powershell
python -m pip install uv
uv pip compile pyproject.toml --extra dev --universal --python-version 3.13 -o requirements-lock.txt
```

作り直したら、[確認とテストの手順](testing.md)のチェックと `python -m pip_audit --skip-editable` を実行してからコミットします。`pyproject.toml` の範囲外の版がロックに残っていると、インストールがエラーになります。
`pyproject.toml` に足した依存がロックに無い場合はエラーにならず、その依存だけ範囲内の最新で入るので、ロックの作り直しを忘れないでください。

Dependabot が週次で GitHub Actions と Python の依存を確認し、PR を作ります。CI が緑であることを確かめてから
マージします。脆弱性のスキャン(`dependency-audit`)が失敗したら、`requirements-lock.txt` の該当の版を上げます。

## 秘密情報の履歴スキャンで指摘が出たとき

値を確かめ、**本物なら、まず無効化(ローテーション)します。**

確認済みで、secretではないもの(テスト用のダミー値が過去のコミットに残っている、など)は、`.gitleaksignore` にフィンガープリントで記録します。
行を足すのは、値を確かめて、何であるかを書いてからにしてください。
手元で再現するには: `docker run --rm -v "$PWD:/repo" zricethezav/gitleaks:v8.30.1 detect --source=/repo --config=/repo/.gitleaks.toml --redact -v`(Git Bashでは先頭に`MSYS_NO_PATHCONV=1`)。

## main の保護

`main`のCIが赤いままマージされ、約半日壊れたままになったことがあります(2026-11-08)。
次の成功をマージの条件として設定しています(Settings → Branches、または`gh api`で変更):
`backend`、`worker-storage`、`frontend`、`secret-scan`、`cross-platform (windows-latest)`。
`dependency-audit`は、条件に含めません。

## リリース

`v1.0.0`のようなタグをPushすると、`release.yml`がPythonパッケージのビルド、
SPDX形式SBOM生成（`anchore/sbom-action`）、GitHub Release作成（パッケージ + SBOM添付）を行います。

```powershell
git tag v0.1.0
git push origin v0.1.0
```

取引所APIキーなどの秘密情報はコミットせず、ローカルでは`.env`、CI/CDではGitHub ActionsのRepository Secretsを使用してください。
