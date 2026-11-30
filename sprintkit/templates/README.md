# sprintkit のひな形

回し方（`../docs/cycle.md`）と改善キュー（`../docs/queue.md`）で使うひな形。`<…>` を埋めて使う。置き場は、導入したリポジトリの値の表 `.claude/sprintkit.md` に書く。

| ひな形 | 何か | 写す先 |
| :--- | :--- | :--- |
| `sprintkit.template.md` | 値の表 | `.claude/sprintkit.md` |
| `roadmap.md` | ロードマップ（大目標・スプリント目標の表・今のスプリントの節。`cycle.md` の1章） | 値の表の「ロードマップ」 |
| `sprint_report.md` | スプリントレポート（`cycle.md` の3章） | 値の表の「スプリントレポート」の `sprint-YYYY-MM-DD.md` |
| `devlog.md` | 開発記録（`cycle.md` の4章） | 値の表の「開発記録」の `YYYY-MM-DD.md` |
| `queue_item.md` | 改善キューの1件（`queue.md` の2章）。ふつうは登録の道具が作る | 値の表の「改善キューの置き場」 |
| `queue_issue.md` | まとめ Issue の本文（`queue.md` の4章）。題は `改善: <スプリント目標>` | GitHub の Issue |

- スプリントレポートと開発記録とロードマップは、スプリントのレトロで1本の PR にまとめて出す（`cycle.md` の2章の手順の 9）
- 日付は閉じた日。スプリントレポートと開発記録は同じ日付で対にする
