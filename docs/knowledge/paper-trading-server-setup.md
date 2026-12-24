# ペーパートレード環境の準備(Unit 0、利用者の作業)

[計画書](../plans/paper-trading-server.md)の Unit 0 の手順。画面の名前は 2026-12-24 に公式ドキュメントで確認した(実際の画面では未確認)。

**パスワード・接続文字列・確認コードは、チャットにもリポジトリにも書かない。** パスワード管理ソフトに保存する。

## 1. AWS アカウント

1. [AWS の無料利用枠のページ](https://aws.amazon.com/free/)からアカウントを作る。既にあれば、それを使う。
2. プランは **Paid(有料)** を選ぶ。Free(無料)プランは、6か月たつかクレジットを使い切るとアカウントが閉じ、6か月〜1年の検証が途中で止まる。Paid でも、無料枠の範囲なら請求は出ない見込み。

## 2. ルートユーザーの MFA

1. ルートユーザーでサインインし、右上のアカウント名 → **Security credentials**。
2. **Assign MFA device** → 名前を入れ、**Passkey or Security Key** か **Authenticator app** を選んで登録する。

## 3. 請求の通知

1. **Billing and Cost Management** → **Budgets** → **Create budget**。
2. **Use a template (simplified)** → **Monthly cost budget**。金額は **5 USD**、通知先は自分のメールアドレス。

通知だけで、利用は自動では止まらない。

## 4. 作業用のユーザー

ルートユーザーは普段使わない。

1. **IAM** でユーザーを1つ作り、コンソールへのサインインを許可する。
2. ポリシー `AdministratorAccess` と `SignInLocalDevelopmentAccess` を付ける。
3. このユーザーにも MFA を登録する。**アクセスキーは作らない**(次の `aws login` で足りる)。

## 5. AWS CLI

1. [Windows 用インストーラー](https://awscli.amazonaws.com/AWSCLIV2-User.msi)を実行する(管理者権限は不要)。
2. ターミナルを開き直し、`aws --version` が 2.32.0 以上であることを確かめる。
3. `aws login` を実行し、開いたブラウザーで**作業用のユーザー**としてサインインする。リージョンを聞かれたら `ap-northeast-1`。
4. `aws sts get-caller-identity` の `Arn` が `user/` を含み、`root` でないことを確かめる。

サインインは最長12時間で切れる。切れたら `aws login` をやり直す。

## 6. Neon

1. [console.neon.tech](https://console.neon.tech) で登録する(Free プラン、カード不要)。
2. **New Project** → Region は **AWS / Singapore(`aws-ap-southeast-1`)**、Postgres version は **18**。リージョンは後から変えられない。
3. **Connect** を開き、**Connection pooling を OFF** にした接続文字列をパスワード管理ソフトに保存する。ホスト名に `-pooler` が入っていなければ正しい。
4. **SQL Editor** で `select version();` を実行し、PostgreSQL 18 と表示されることを確かめる。

## 完了の確認

- [ ] AWS は Paid プランで、ルートと作業用の両方に MFA がある
- [ ] 月 5 USD の予算の通知がある
- [ ] `aws sts get-caller-identity` が作業用のユーザーを返す
- [ ] Neon が PostgreSQL 18・シンガポールで、直接接続の文字列を保存した
- [ ] 停止を知らせるメールの宛先を決めた(登録は Unit 3)

## 出典

[AWS のプラン](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html)・[ルートの MFA](https://docs.aws.amazon.com/IAM/latest/UserGuide/enable-mfa-for-root.html)・[予算](https://docs.aws.amazon.com/cost-management/latest/userguide/budget-templates.html)・[`aws login`](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html)・[CLI の導入](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)・[Neon のプロジェクト](https://neon.com/docs/manage/projects)・[Neon への接続](https://neon.com/docs/connect/connect-from-any-app)
