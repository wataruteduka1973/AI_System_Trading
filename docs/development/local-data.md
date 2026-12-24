# 手元で画面を確かめる準備とデータ

## ログイン後の画面を手動で確認する

OIDCログインは外部IdPを前提としており、`.env`にIdPを設定しない限り「ログインが
必要です」より先の画面（Workspace選択・Bot管理等）は確認できません。外部IdP
アカウントを用意せずに一通り確認したい場合、`scripts/mock_oidc_server.py`
（Authorization Code + PKCE + Discoveryを実装したローカル専用の簡易OIDC
プロバイダ、固定の1テストユーザーを自動承認するだけでログイン画面は無い）を
使えます。**本番や共有環境では絶対に使わないでください**（誰でもセッションを
取得できます）。

`.env`に次を設定します。

```text
OIDC_ISSUER=http://127.0.0.1:9000
OIDC_CLIENT_ID=local-test-client
OIDC_CLIENT_SECRET=local-test-secret
SESSION_SIGNING_SECRET=<python -c "import secrets; print(secrets.token_urlsafe(32))" の出力>
```

`OIDC_ISSUER`がちょうど`http://127.0.0.1:9000`のときだけ、`start-local.bat`が
このmockを他のプロセスと一緒に起動します（実際のIdPを設定していれば起動しません）。
`start-local.bat`を使わない場合は、別ターミナルで`python scripts/mock_oidc_server.py`を
実行してください。IdPに接続できないときは、ログインボタンを押すとログイン画面に
理由が表示されます。

ログイン後は所属Workspaceが無い状態で始まるため、`POST /api/v1/workspaces`を
自分で叩くか、フロントエンドに将来Workspace作成UIが追加されるまでは
ブラウザの開発者ツール等から`fetch`で作成してください（作成者が自動的に
Ownerになります）。取引口座・Bot管理画面を試すには、取引所接続
（`POST /workspaces/{id}/connections`）と、必要なら`Instrument`/
`WorkspaceAccountSelection`行も用意する必要があります（`GET
/workspaces/{id}/instruments`は選択済み口座がある取引所の銘柄のみを返すため）。

## バックテスト検証用データの取得(`binance_public`)

Binance Spot Testnetの実データは薄い（短時間足では95%以上が値動きゼロ・
出来高ゼロ）ため、戦略のBacktest検証には使えません。代わりに、認証不要の
Binance本番公開履歴API（`GET /api/v3/klines`）から取得した実データを、
`binance_public`という別のExchange・`Instrument`（Testnetの取引用instrumentとは
別のid、`Candle`テーブル上で混ざりません）に保存して使います。発注・約定には
一切使いません。

```powershell
python scripts/fetch_binance_public_history.py --symbol BTCJPY --days 365
```

初回実行時に`binance_public`配下のInstrument行を自動作成します。全7時間足を
順に取得するため数分〜十数分かかります（Binanceのレート制限を避けるため
リクエスト間隔を空けています）。取得した`Instrument`はどのWorkspaceからも
`GET /workspaces/{id}/research-instruments`で参照でき、フロントエンドの
Backtestフォームでは「検証用」として選択できます。
