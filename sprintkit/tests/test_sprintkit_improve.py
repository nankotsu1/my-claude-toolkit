# -*- coding: utf-8 -*-
"""改善キューの道具（sprintkit/improve.py）のテスト。`gh` は run_gh を差し替える。

    python3 -m unittest discover sprintkit/tests
"""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "sprintkit" / "improve.py"
sys.path.insert(0, str(ROOT / "sprintkit"))
_spec = importlib.util.spec_from_file_location("sprintkit_improve_test", TOOL)
Q = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = Q          # dataclass が読み込みの途中でモジュールを引くため
_spec.loader.exec_module(Q)

VALUES = """\
# sprintkit の値

| 項目 | 値 | 説明 |
| :--- | :--- | :--- |
| 改善キューの置き場 | `queue/`（git の外） | |
| 改善キューの番号の頭 | `ABC` | |
| 改善キューのラベル | `harness`、`codebase`、`process` | |
"""

# queue.md の2章の例と同じ形（知らない項目「担当の案」と、知らない節「メモ」を足してある）
SAMPLE = """\
# ABC-003 ログインのテストの揺れ

- 優先: Middle
- 状態: 未着手
- ラベル: codebase
- 規模: 小
- 出どころ: PR 128 のレトロ
- 登録: 6/5
- 担当の案: Test-main

## 中身

困っていること: ログインのテストが、流し直すと通ることが週に2回ある。
案: 待ち時間の決め打ちをやめ、画面の準備ができたかを見て進める。

## 経緯

- 6/5 登録（S041-main）

## メモ

- 道具の知らない節
"""


def summary(number, open_, body, title=None):
    return {"number": number, "title": title or f"改善: スプリント{number}",
            "state": "OPEN" if open_ else "CLOSED", "body": body}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".claude").mkdir()
        (self.root / ".claude" / "sprintkit.md").write_text(VALUES, encoding="utf-8")
        self.cfg = Q.config(root=str(self.root))
        self._gh = Q.run_gh
        self.gh_out = "[]"
        Q.run_gh = lambda args: self.gh_out

    def tearDown(self):
        Q.run_gh = self._gh
        self.tmp.cleanup()

    def add(self, name="テストの揺れ", **kw):
        args = dict(name=name, labels=["codebase"], priority="High", size="小", source="PR 1 のレトロ",
                    body="困っていること: x\n案: y", by="S001-main", date="6/5")
        args.update(kw)
        return Q.add(self.cfg, **args)

    def write(self, iid, text):
        os.makedirs(self.cfg.dir, exist_ok=True)
        Path(self.cfg.dir, f"{iid}.md").write_text(text, encoding="utf-8")

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = Q.main(["--root", str(self.root), *argv])
        return code, out.getvalue(), err.getvalue()


class TestConfig(Base):
    def test_values(self):
        self.assertEqual(self.cfg.prefix, "ABC")
        self.assertEqual(self.cfg.labels, ["harness", "codebase", "process"])
        self.assertEqual(Path(self.cfg.dir), (self.root / "queue").resolve())

    def test_missing_values(self):
        (self.root / ".claude" / "sprintkit.md").write_text("# 空\n", encoding="utf-8")
        with self.assertRaises(Q.QueueError) as cm:
            Q.config(root=str(self.root))
        self.assertIn("改善キューの置き場", str(cm.exception))
        self.assertIn("改善キューの番号の頭", str(cm.exception))

    def test_worktree_uses_main_root(self):
        """worktree の中から動かしても、置き場はもとの作業ツリーの直下から辿る。"""
        main = self.root / "main"
        main.mkdir()
        run = lambda *a, cwd=main: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)
        run("init", "-q")
        (main / ".claude").mkdir()
        (main / ".claude" / "sprintkit.md").write_text(VALUES, encoding="utf-8")
        run("add", ".")
        run("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")
        run("worktree", "add", "-q", str(main / "wt"))
        cfg = Q.config(root=str(main / "wt"))
        self.assertEqual(Path(cfg.dir).resolve(), (main / "queue").resolve())


class TestAdd(Base):
    def test_first_and_next(self):
        a = self.add()
        b = self.add(name="次の件")
        self.assertEqual((a.id, b.id), ("ABC-001", "ABC-002"))
        self.assertTrue(Path(self.cfg.dir, "ABC-002.md").is_file())

    def test_after_existing_max(self):
        self.write("ABC-007", SAMPLE.replace("ABC-003", "ABC-007"))
        self.write("XYZ-050", "# XYZ-050 ほかの頭\n")
        self.assertEqual(self.add().id, "ABC-008")

    def test_format(self):
        it = self.add(labels=["codebase", "process"])
        text = Path(it.path).read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# ABC-001 テストの揺れ\n\n- 優先: High\n- 状態: 未着手\n"
                                        "- ラベル: codebase、process\n- 規模: 小\n- 出どころ: PR 1 のレトロ\n- 登録: 6/5\n"
                                        "- 対応 Issue: —\n\n"))
        self.assertIn("## 中身\n\n困っていること: x\n案: y\n", text)
        self.assertIn("## 経緯\n\n- 6/5 登録（S001-main）\n", text)
        back = Q.parse_item(text)
        self.assertEqual(back.labels, ["codebase", "process"])
        self.assertEqual(back.get("状態"), "未着手")
        self.assertEqual(back.issues, [])
        Q.update(self.cfg, it.id, issue=140, date="6/6")              # 「—」は置き換える
        self.assertIn("- 対応 Issue: #140\n", Path(it.path).read_text(encoding="utf-8"))

    def test_concurrent_processes_do_not_collide(self):
        """同じ頃に複数のプロセスが登録しても番号が重ならない。"""
        procs = [subprocess.Popen([sys.executable, str(TOOL), "--root", str(self.root), "add", "--name", f"件{i}",
                                   "--label", "codebase", "--priority", "Low", "--size", "小", "--source", "思いつき",
                                   "--body", "中身"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for i in range(8)]
        ids = []
        for p in procs:
            out, err = p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0, err)
            ids.append(out.split("\t")[0])
        self.assertEqual(sorted(ids), [f"ABC-{n:03d}" for n in range(1, 9)])
        names = {Q.parse_item(Path(self.cfg.dir, f"{i}.md").read_text(encoding="utf-8")).name for i in ids}
        self.assertEqual(len(names), 8)

    def test_rejects(self):
        for kw, word in ((dict(name="あ" * 21), "20 字"), (dict(labels=["security"]), "値の表にないラベル"),
                         (dict(labels=[]), "ラベル"), (dict(priority="Top"), "優先"), (dict(size="特大"), "規模"),
                         (dict(body=" "), "中身"), (dict(source=""), "出どころ")):
            with self.subTest(kw=kw), self.assertRaises(Q.QueueError) as cm:
                self.add(**kw)
            self.assertIn(word, str(cm.exception))
        self.assertFalse(os.path.isdir(self.cfg.dir) and os.listdir(self.cfg.dir))

    def test_cli_add(self):
        code, out, _ = self.cli("add", "--name", "名前", "--label", "harness、process", "--priority", "Middle",
                                "--size", "中", "--source", "人の思いつき", "--body", "一行目\\n二行目", "--date", "7/1")
        self.assertEqual(code, 0)
        iid, path = out.strip().split("\t")
        it = Q.parse_item(Path(path).read_text(encoding="utf-8"))
        self.assertEqual((iid, it.labels, it.get("登録")), ("ABC-001", ["harness", "process"], "7/1"))
        self.assertIn("一行目\n二行目", "\n".join(it.lines))
        self.assertIn("- 7/1 登録", it.lines)

    def test_cli_error(self):
        code, _, err = self.cli("add", "--name", "x", "--label", "nope", "--priority", "Low", "--size", "小",
                                "--source", "s", "--body", "b")
        self.assertEqual(code, 2)
        self.assertIn("値の表にないラベル", err)


class TestUpdate(Base):
    def setUp(self):
        super().setUp()
        self.write("ABC-003", SAMPLE)

    def read(self):
        return Path(self.cfg.dir, "ABC-003.md").read_text(encoding="utf-8")

    def test_keeps_unknown_and_appends_history(self):
        Q.update(self.cfg, "ABC-003", priority="High", issue=140, note="スプリントのレトロ", by="Dev-main", date="6/6")
        text = self.read()
        self.assertIn("- 優先: High\n", text)
        self.assertIn("- 担当の案: Test-main\n- 対応 Issue: #140\n\n## 中身", text)   # 知らない項目は残し、足す項目はその後
        self.assertIn("## メモ\n\n- 道具の知らない節\n", text)
        self.assertIn("- 6/5 登録（S041-main）\n- 6/6 High に、対応 Issue に #140。スプリントのレトロ（Dev-main）\n\n## メモ", text)

    def test_issue_numbers_without_notes(self):
        """対応 Issue は # 付きの番号だけ（添え書きの数字は番号でない）。"""
        for text, want in (("#3（2026年に持ち越し）", [3]), ("#3 2026年に持ち越し", [3]), ("#3（持ち越し 2026 回目）", [3]),
                           ("#3(6/20 から)、#5", [3, 5]), ("#3 20 日に持ち越し", [3]), ("#140（x（y）、20 、z）", [140]),
                           ("—", []), ("", []), ("—（2026年に見送り）", []),
                           ("#140、#152", [140, 152]), ("#140, #152 #160", [140, 152, 160]),    # 持ち越しで足した番号
                           ("#3（2026年）、#5（2027年）", [3, 5]), ("#5（#3 から持ち越し）", [5, 3]),
                           ("＃140", [140]), ("140、152", [])):                  # 全角の # は読む。# のない番号は読まない
            with self.subTest(text):
                self.assertEqual(Q.Item(id="ABC-001", name="", lines=[], fields={"対応 Issue": text}).issues, want)

    def test_issue_same_as_number_in_note(self):
        """添え書きの数字と同じ番号のまとめ Issue も、対応 Issue に足せる。"""
        self.write("ABC-003", SAMPLE.replace("- 担当の案", "- 対応 Issue: #3（20 日に持ち越し）\n- 担当の案"))
        Q.update(self.cfg, "ABC-003", issue=20, date="6/20")
        self.assertIn("- 対応 Issue: #3（20 日に持ち越し）、#20\n", self.read())

    def test_empty_name_is_error(self):
        """空の名前は誤り。ほかの項目と一緒でも、何も書き換えない。"""
        before = self.read()
        for name in ("", "  ", "\u3000"):
            for more in ({"note": "n"}, {"priority": "High"}, {}):
                with self.subTest(name=name, **more):
                    with self.assertRaisesRegex(Q.QueueError, "名前"):
                        Q.update(self.cfg, "ABC-003", name=name, date="6/6", **more)
                    self.assertEqual(self.read(), before)

    def test_issue_appended(self):
        Q.update(self.cfg, "ABC-003", issue=140, date="6/6")
        Q.update(self.cfg, "ABC-003", issue=152, note="持ち越し", date="6/20")
        Q.update(self.cfg, "ABC-003", issue=152, note="同じ番号は足さない", date="6/21")
        self.assertIn("- 対応 Issue: #140、#152\n", self.read())

    def test_states(self):
        with self.assertRaises(Q.QueueError):
            Q.update(self.cfg, "ABC-003", state="進行中")
        with self.assertRaises(Q.QueueError):
            Q.update(self.cfg, "ABC-003", state="見送り")
        Q.update(self.cfg, "ABC-003", state="見送り", note="仕組みで防げた", date="6/6")
        self.assertIn("- 状態: 見送り\n", self.read())
        self.assertIn("- 6/6 見送りに。仕組みで防げた\n", self.read())

    def test_nothing_to_change(self):
        with self.assertRaises(Q.QueueError):
            Q.update(self.cfg, "ABC-003", priority="Middle")
        with self.assertRaises(Q.QueueError):
            Q.update(self.cfg, "ABC-404", priority="High")

    def test_rename_without_heading(self):
        self.write("ABC-005", "- 優先: Low\n- 状態: 未着手\n")
        Q.update(self.cfg, "ABC-005", name="新しい名前", date="6/6")
        self.assertTrue(Path(self.cfg.dir, "ABC-005.md").read_text(encoding="utf-8").startswith(
            "# ABC-005 新しい名前\n\n- 優先: Low\n"))

    def test_unreadable_files_are_errors(self):
        Path(self.cfg.dir, "ABC-006.md").write_bytes(b"\xff\xfe# ABC-006\n")
        with self.assertRaises(Q.QueueError):
            Q.find(self.cfg, "ABC-006")
        code, _, err = self.cli("add", "--name", "x", "--label", "codebase", "--priority", "Low", "--size", "小",
                                "--source", "s", "--body-file", str(self.root / "ない.md"))
        self.assertEqual(code, 2)
        self.assertIn("読めません", err)

    def test_history_section_created(self):
        self.write("ABC-004", "# ABC-004 古い形\n\n- 優先: Low\n- 状態: 未着手\n")
        Q.update(self.cfg, "ABC-004", state="棚上げ", date="6/6")
        self.assertTrue(Path(self.cfg.dir, "ABC-004.md").read_text(encoding="utf-8").endswith(
            "- 状態: 棚上げ\n\n## 経緯\n\n- 6/6 棚上げに\n"))


class TestSummary(Base):
    def test_checks(self):
        body = "前置き\n- [ ] ABC-001 一つ目\n- [x] ABC-002 二つ目\n* [X] ABC-003\n  - [ ] ABC-004 字下げ\n" \
               "- [ ] XYZ-001 ほかの頭\n- ABC-005 チェックなしの行\n- [ ] ABC-001 二度目\n"
        self.assertEqual(Q.summary_checks(body, "ABC"),
                         {"ABC-001": False, "ABC-002": True, "ABC-003": True, "ABC-004": False})

    def test_checks_every_list_marker(self):
        """GitHub がチェックとして描く印（- * + と 1. 1)）は、どれも読む。"""
        body = "- [x] ABC-001 a\n* [ ] ABC-002 b\n+ [x] ABC-003 c\n1. [X] ABC-004 d\n  12) [ ] ABC-005 e\n"
        self.assertEqual(Q.summary_checks(body, "ABC"),
                         {"ABC-001": True, "ABC-002": False, "ABC-003": True, "ABC-004": True, "ABC-005": False})
        self.assertEqual(Q.summary_checks("[x] ABC-001\n1 [x] ABC-002\n1.[x] ABC-003\n文中の 1. [x] ABC-004\n"
                                          "１. [x] ABC-005\n1234567890. [x] ABC-006", "ABC"), {})

    def test_checks_japanese_right_after_number(self):
        """番号のすぐあとに空白なしで日本語が続いても読む（\\b は漢字の前で境目にならない）。"""
        self.assertEqual(Q.summary_checks("- [x] ABC-003ログインの揺れ\n- [ ] ABC-0041桁多い", "ABC"),
                         {"ABC-003": True, "ABC-0041": False})

    def test_fetch(self):
        self.gh_out = json.dumps([summary(10, False, "- [x] ABC-001"), summary(12, True, "- [ ] ABC-001"),
                                  {"number": 11, "title": "改善の案を集める", "state": "OPEN", "body": "- [ ] ABC-001"},
                                  {"number": 13, "title": "改善：全角", "state": "OPEN", "body": ""}])
        got = Q.fetch_summaries("ABC")
        self.assertEqual([(s.number, s.open) for s in got], [(10, False), (12, True), (13, True)])

    def test_fetch_failure(self):
        for out in (None, "not json"):
            self.gh_out = out
            self.assertIsNone(Q.fetch_summaries("ABC"))

    def items(self, *specs):
        out = []
        for iid, state, issues in specs:
            out.append(Q.parse_item(f"# {iid} 名前\n\n- 優先: High\n- 状態: {state}\n- ラベル: codebase\n"
                                    f"- 対応 Issue: {issues}\n"))
        return out

    def test_resolve(self):
        sums = [Q.Summary(10, "改善: 前", False, {"ABC-001": True, "ABC-002": False, "ABC-003": False}),
                Q.Summary(12, "改善: 今", True, {"ABC-002": False, "ABC-004": True})]
        items = self.items(("ABC-001", "未着手", "#10"), ("ABC-002", "未着手", "#10、#12"),
                           ("ABC-003", "棚上げ", "#10"), ("ABC-004", "未着手", "#12"), ("ABC-005", "未着手", ""))
        rows, notes = Q.resolve(items, sums)
        self.assertEqual([r.state for r in rows], ["完了", "進行中", "棚上げ", "完了", "未着手"])
        self.assertEqual(notes, [])

    def test_ordinary_issue(self):
        """題が「改善:」で始まるだけの Issue は、まとめ Issue とみなさない（どの件の対応 Issue にも番号がない）。"""
        sums = [Q.Summary(12, "改善: 今", True, {"ABC-001": False}),
                Q.Summary(13, "改善: 検索を速く", True, {}),
                Q.Summary(14, "改善: 表示を速く", True, {"ABC-002": True, "ABC-009": True, "ABC-003": False})]
        items = self.items(("ABC-001", "未着手", "#12"), ("ABC-002", "未着手", ""), ("ABC-003", "棚上げ", ""))
        rows, notes = Q.resolve(items, sums)
        self.assertEqual([(r.state, r.issues) for r in rows], [("進行中", [12]), ("未着手", []), ("棚上げ", [])])
        self.assertEqual(notes, ["「改善:」の #14 に ABC-002、ABC-003 が並んでいるが、並ぶ件のどれの対応 Issue にも #14 がない"
                                 "（まとめ Issue とみなさない。まとめ Issue なら対応 Issue に足す）",
                                 "「改善:」の #14 の ABC-009 に当たるファイルがない"])

    def test_linked_but_not_listed(self):
        """機能や不具合の Issue（題が「改善:」）を対応 Issue に書いた件: 並んでいなければ、まとめ Issue とみなさない。"""
        sums = [Q.Summary(13, "改善: 検索を速く", True, {}), Q.Summary(14, "改善: 表示", True, {"ABC-002": True})]
        rows, notes = Q.resolve(self.items(("ABC-001", "未着手", "#13、#14"), ("ABC-002", "未着手", "")), sums)
        self.assertEqual([r.state for r in rows], ["未着手", "未着手"])
        self.assertEqual(len(notes), 3)
        self.assertIn("「改善:」の #13 は ABC-001 の対応 Issue にあるが、並んでいない", notes[0])
        self.assertIn("「改善:」の #14 に ABC-002 が並んでいるが", notes[1])
        self.assertIn("「改善:」の #14 は ABC-001 の対応 Issue にあるが、並んでいない", notes[2])

    def test_feature_issue_beside_summary(self):
        """まとめ Issue に並ぶ件の対応 Issue に、機能の Issue（題が「改善:」）もあるのは正しい使い方。何も出さない。"""
        sums = [Q.Summary(13, "改善: 検索を速く", True, {}), Q.Summary(14, "改善: 今", True, {"ABC-001": False})]
        rows, notes = Q.resolve(self.items(("ABC-001", "未着手", "#13、#14")), sums)
        self.assertEqual((rows[0].state, notes), ("進行中", []))

    def test_unlinked_is_not_silent(self):
        """みなさなかった Issue が、まとめ Issue の書きまちがいかもしれないときは、黙らずに出す。"""
        items = self.items(("ABC-001", "未着手", "#12"))
        for opened, checks in ((True, {}), (True, {"ABC-091": False}), (False, {"ABC-091": False})):
            rows, notes = Q.resolve(items, [Q.Summary(12, "改善: 今", opened, checks)])
            self.assertEqual(rows[0].state, "未着手")
            self.assertIn("「改善:」の #12 は ABC-001 の対応 Issue にあるが、並んでいない", notes[0])
        self.assertEqual(Q.resolve(items, [Q.Summary(12, "改善: 検索を速く", False, {})])[1], [])   # 済んだふつうの Issue
        # 持ち越した件: 閉じた前のまとめ Issue に並んでいても、新しいほうに並んでいなければ出す
        carried = self.items(("ABC-001", "未着手", "#10、#12"))
        sums = [Q.Summary(10, "改善: 前", False, {"ABC-001": False}), Q.Summary(12, "改善: 今", True, {})]
        self.assertIn("「改善:」の #12 は ABC-001 の対応 Issue にあるが", "\n".join(Q.resolve(carried, sums)[1]))
        # 2つの書きまちがいと、知っている番号に混ざった知らない番号も、片方だけにしない
        two = self.items(("ABC-001", "未着手", "#14"), ("ABC-002", "未着手", ""))
        text = "\n".join(Q.resolve(two, [Q.Summary(14, "改善: 今", True, {"ABC-002": False, "ABC-009": False})])[1])
        for want in ("#14 に ABC-002 が並んでいるが", "#14 は ABC-001 の対応 Issue にあるが", "#14 の ABC-009 に当たるファイルがない"):
            self.assertIn(want, text)
        typo = Q.Summary(12, "改善: 今", True, {"ABC-091": False})
        self.assertIn("「改善:」の #12 の ABC-091 に当たるファイルがない", "\n".join(Q.resolve(items, [typo])[1]))
        # 閉じたものの知らない番号と、どこからも指されず件も並ばないものは、ふつうの Issue として黙る
        self.assertEqual(Q.resolve(items, [Q.Summary(10, "改善: 前", False, {"ABC-091": True})])[1], [])
        self.assertEqual(Q.resolve(items, [Q.Summary(13, "改善: 検索を速く", True, {})])[1], [])

    def test_half_linked(self):
        """1件でも互いに書いてあれば、まとめ Issue。まだ対応 Issue に書いていない件も、並んでいれば数える。"""
        sums = [Q.Summary(12, "改善: 今", True, {"ABC-001": False, "ABC-002": True})]
        rows, notes = Q.resolve(self.items(("ABC-001", "未着手", "#12"), ("ABC-002", "未着手", "")), sums)
        self.assertEqual([r.state for r in rows], ["進行中", "完了"])
        self.assertEqual(notes, ["ABC-002: まとめ Issue #12 に並んでいるが、対応 Issue に #12 がない"])

    def test_closed_ordinary_issue(self):
        """閉じたふつうの Issue のチェックで、完了にしない。"""
        sums = [Q.Summary(10, "改善: 表示を速く", False, {"ABC-001": True})]
        rows, _ = Q.resolve(self.items(("ABC-001", "未着手", "")), sums)
        self.assertEqual(rows[0].state, "未着手")

    def test_mismatches(self):
        sums = [Q.Summary(12, "改善: 今", True, {"ABC-002": False, "ABC-006": False, "ABC-009": False}),
                Q.Summary(13, "改善: もう1つ", True, {"ABC-006": False})]
        items = self.items(("ABC-001", "未着手", "#12"), ("ABC-002", "見送り", ""), ("ABC-003", "完了", ""),
                           ("ABC-004", "未着手", "#99"), ("ABC-006", "未着手", "#12、#13"))
        items[0].fields["ラベル"] = "security"
        rows, notes = Q.resolve(items, sums, ["codebase"])
        text = "\n".join(notes)
        self.assertIn("開いたまとめ Issue が 2 つ", text)
        self.assertIn("まとめ Issue #12 の ABC-009 に当たるファイルがない", text)
        self.assertIn("ABC-001: 対応 Issue に #12 があるが、開いたまとめ Issue #12 に並んでいない", text)
        self.assertIn("ABC-001: 値の表にないラベル security", text)
        self.assertIn("ABC-002: 状態は見送りだが、まとめ Issue #12 に並んでいる", text)
        self.assertIn("ABC-002: まとめ Issue #12 に並んでいるが、対応 Issue に #12 がない", text)
        self.assertIn("ABC-003: 状態に「完了」と書いてある", text)
        self.assertNotIn("#99", text)               # まとめ Issue でない番号（機能や不具合の Issue）は見ない
        self.assertEqual(rows[0].state, "未着手")

    def test_unreachable(self):
        items = self.items(("ABC-001", "未着手", ""), ("ABC-002", "見送り", ""), ("ABC-003", "棚上げ", ""))
        rows, notes = Q.resolve(items, None)
        self.assertEqual([r.state for r in rows], [Q.UNKNOWN, "見送り", Q.UNKNOWN])
        self.assertEqual([r.item.id for r in Q.select(rows, states=["未着手"])], ["ABC-001"])


class TestList(Base):
    def setUp(self):
        super().setUp()
        self.add(name="一", priority="Low")
        self.add(name="二", priority="High", labels=["harness"])
        self.add(name="三", priority="Middle", labels=["process", "codebase"])
        self.add(name="四", priority="High")

    def test_list_and_filters(self):
        Q.update(self.cfg, "ABC-002", issue=20)
        self.gh_out = json.dumps([summary(20, True, "- [ ] ABC-002 二\n- [x] ABC-004 四")])
        code, out, _ = self.cli("list")
        self.assertEqual(code, 0)
        lines = [ln for ln in out.splitlines() if ln.startswith("| ABC")]
        self.assertEqual([ln.split(" | ")[0] for ln in lines], ["| ABC-002", "| ABC-004", "| ABC-003", "| ABC-001"])
        self.assertIn("| ABC-002 | 二 | High | 進行中 | harness | 小 | #20 |", out)
        self.assertIn("食い違い:", out)                     # 並んでいるのに対応 Issue に書いていない
        _, out, _ = self.cli("list", "--priority", "High", "--state", "完了")
        self.assertEqual([ln for ln in out.splitlines() if ln.startswith("| ABC")],
                         ["| ABC-004 | 四 | High | 完了 | codebase | 小 | #20 |"])
        _, out, _ = self.cli("list", "--label", "codebase")
        self.assertEqual(len([ln for ln in out.splitlines() if ln.startswith("| ABC")]), 3)
        _, out, _ = self.cli("list", "--state", "棚上げ")
        self.assertIn("当たる件はない", out)

    def test_list_unreachable(self):
        self.gh_out = None
        _, out, _ = self.cli("list", "--state", "未着手")
        self.assertTrue(out.startswith("GitHub に問い合わせられない"))
        self.assertEqual(out.count(f"| {Q.UNKNOWN} |"), 4)


if __name__ == "__main__":
    unittest.main()
