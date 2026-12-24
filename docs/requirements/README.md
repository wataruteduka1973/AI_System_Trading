# Requirements

## 現在のスコープの要件

このプロジェクトには独立した「現行スコープ用」の要件定義書を置かず、実装証拠（コード・テスト・migration）で
裏付けられた到達点を正とする。現在何を要件としているかは、以下を参照する。

- 実装されている機能と構成、既知の制約と未実装: `../design/system-specification.md`
- 個別機能の実装状態・受入条件: `../plans/` 配下の各計画書(一覧は `../plans/README.md`)
- 長期の順序と、開始条件・完了条件・承認ゲート:
  `../architecture/architecture-alignment-and-long-term-roadmap.md` の「7. 長期ロードマップ」「9. 承認ゲート」
- 守るべき構造の原則と安全境界(paper/testnet限定など): `../architecture/current-and-target.md`

## 将来構想としての要件（未確定・現在のスコープ外）

`../concept/FXtrading_rebuild/01_要件定義.md` は、OIDC認証・RBAC・戦略・リスク・取引Bot・注文執行・
通知・バックテストまで含む広いMVP要件を記述しているが、これは新規独立実装のための初版仕様（文書版0.5）であり、
現在の実装スコープではない。`docs/concept/` 配下は製品構想・候補設計の記録として保持し、個別機能の実装前には
必ず上記の仕様書と `docs/plans/` の対応計画を優先する。
