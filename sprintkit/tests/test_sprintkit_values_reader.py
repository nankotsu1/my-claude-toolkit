# -*- coding: utf-8 -*-
"""sprintkit の値の表を読む部品（sprintkit/values.py）のテスト。読み方は teamkit/values.py と同じ。

    python3 -m unittest discover sprintkit/tests
"""
import contextlib
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("sprintkit_values_test", ROOT / "sprintkit/values.py")
V = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V)

MD = """\
# sprintkit の値

| 項目 | 値 | 説明 |
| :--- | :--- | :--- |
| ロードマップ | `docs/roadmap.md` | |
| 改善キューの置き場 | `.worktrees/queue/`（git の外） | |
| 改善キューのラベル | `harness`、`context`、`codebase` | |
| 開発記録 | — | |
| 空 |  | |

| 持ち手 | 置き場所 |
| :--- | :--- |
| 項目 | `読まない表` |

```markdown
| 項目 | 値 |
| :--- | :--- |
| ロードマップ | `コードブロックの中` |
```
"""


class TestValues(unittest.TestCase):
    def test_parse(self):
        vals = {k: V.items(v) for k, v in V.parse(MD).items()}
        self.assertEqual(vals["ロードマップ"], ["docs/roadmap.md"])
        self.assertEqual(vals["改善キューの置き場"], [".worktrees/queue/"])
        self.assertEqual(vals["改善キューのラベル"], ["harness", "context", "codebase"])
        self.assertEqual(vals["開発記録"], [])
        self.assertEqual(vals["空"], [])
        self.assertNotIn("項目", vals)

    def test_load_and_cli(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".claude").mkdir()
            (Path(d) / ".claude" / "sprintkit.md").write_text(MD, encoding="utf-8")
            self.assertEqual(V.first(V.load(d), V.QUEUE_DIR), ".worktrees/queue/")
            self.assertNotIn("開発記録", V.load(d))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(V.main([V.QUEUE_LABELS, "--root", d]), 0)
            self.assertEqual(out.getvalue().split(), ["harness", "context", "codebase"])
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(V.main([V.JOURNEY, "--root", d]), 1)
        self.assertEqual(V.load("/nonexistent"), {})

    def test_cli_all_needs_required(self):
        """全部を出すとき、値の表がないか、必須の項目がなければ、標準エラーに1行と終了コード 1（読めた値は出す）。"""
        row = "| 項目 | 値 |\n| :--- | :--- |\n"
        place, head = f"| {V.QUEUE_DIR} | `q/` |\n", f"| {V.QUEUE_PREFIX} | `ABC` |\n"
        for name, md, code, words in (("表なし", None, 1, [V.PATH]), ("表が空", row, 1, [V.QUEUE_DIR, V.QUEUE_PREFIX]),
                                      ("頭がない", row + place, 1, [V.QUEUE_PREFIX]),
                                      ("頭が —", row + place + f"| {V.QUEUE_PREFIX} | — |\n", 1, [V.QUEUE_PREFIX]),
                                      ("使わない項目は —", row + place + head + f"| {V.JOURNEY} | — |\n", 0, [])):
            with self.subTest(name), tempfile.TemporaryDirectory() as d:
                if md is not None:
                    (Path(d) / ".claude").mkdir()
                    (Path(d) / V.PATH).write_text(md, encoding="utf-8")
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(V.main(["--root", d]), code)
                for w in words:
                    self.assertIn(w, err.getvalue())
                self.assertEqual(len(err.getvalue().splitlines()), 1 if code else 0)
                self.assertEqual(f"{V.QUEUE_DIR}: q/" in out.getvalue(), bool(md) and place in md)

    def test_same_reading_as_teamkit(self):
        """teamkit があれば、同じ表を同じに読む（sprintkit は teamkit に頼らないが、読み方はそろえる）。"""
        path = ROOT / "teamkit" / "values.py"
        if not path.is_file():
            self.skipTest("teamkit がない")
        spec = importlib.util.spec_from_file_location("teamkit_values_cmp", path)
        T = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(T)
        self.assertEqual(V.parse(MD), T.parse(MD))
        for cell in ("`a`、`b`（説明）", "—（使わない）", "文の値（添え書き）", "`x \\| y`", ""):
            self.assertEqual(V.items(cell), T.items(cell))

    def test_template_has_keys(self):
        """ひな形があれば、道具が名前で読む項目がそろっている。"""
        tpl = ROOT / "sprintkit" / "templates" / "sprintkit.template.md"
        if not tpl.is_file():
            self.skipTest("ひな形がまだない")
        keys = V.parse(tpl.read_text(encoding="utf-8"))
        self.assertEqual([k for k in V.KEYS if k not in keys], [])


if __name__ == "__main__":
    unittest.main()
