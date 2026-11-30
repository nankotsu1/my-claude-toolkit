# -*- coding: utf-8 -*-
"""数字の道具（sprintkit/metrics.py）のテスト。見本の会話ログと、差し替えた `gh` の PR・CI・まとめ Issue の一覧から数える。

    python3 -m unittest discover sprintkit/tests
"""
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sprintkit"))
_spec = importlib.util.spec_from_file_location("sprintkit_metrics_test", ROOT / "sprintkit" / "metrics.py")
M = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = M
_spec.loader.exec_module(M)

JST = dt.timezone(dt.timedelta(hours=9))


def title(name):
    return {"type": "custom-title", "customTitle": name}


def reply(mid, ts, cwd, inp=0, create=0, read=0, out=0, ask=None):
    content = [{"type": "text", "text": "…"}]
    if ask:
        content = [{"type": "tool_use", "id": f"tu-{mid}", "name": "AskUserQuestion",
                    "input": {"questions": [{"header": h, "question": q, "options": []} for h, q in ask]}}]
    return {"type": "assistant", "timestamp": ts, "cwd": cwd,
            "message": {"id": mid, "role": "assistant", "content": content,
                        "usage": {"input_tokens": inp, "cache_creation_input_tokens": create,
                                  "cache_read_input_tokens": read, "output_tokens": out,
                                  "server_tool_use": {"web_search_requests": 0}}}}


class Logs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = str(self.base / "repo")
        os.makedirs(self.root)
        self.logs = self.base / "logs"
        self.logs.mkdir()
        r = self.root
        self.write("s1", [
            {"type": "user", "cwd": r, "timestamp": "2026-10-14T01:00:00Z"},
            title("要求分析部"),
            # 1つの応答が3行に分かれて残る（同じ message.id）。出力は途中の行ほど小さい
            reply("m1", "2026-10-14T01:00:00Z", r, inp=3, create=100, read=1000, out=5),
            reply("m1", "2026-10-14T01:00:01Z", r, inp=3, create=100, read=1000, out=40),
            reply("m1", "2026-10-14T01:00:02Z", r, inp=3, create=100, read=1000, out=20),
            reply("m2", "2026-10-14T02:00:00Z", r, read=500, out=10,
                  ask=[("マージ", "PR 12 をマージしてよいですか？"), ("直す範囲", "どこまで直しますか？"),
                       ("片付け", "worktree を消してよいですか？")]),
            title("Req-main"),                                  # 名前が変わった。最後の名前で数える
        ])
        self.write("s2", [                                    # /clear のあとの同じ名前のセッション
            title("Req-main"),
            reply("m3", "2026-10-20T03:00:00Z", r + "/.worktrees/Req", inp=1, read=200, out=7,
                  ask=[("作業単位", "4つに分けてよいですか？")]),
        ])
        self.write("s3", [                                    # 名前のないセッション
            reply("m4", "2026-10-13T15:30:00Z", r, inp=2, out=3),      # 日本では 10/14 0:30（期間の中）
            reply("m5", "2026-10-28T15:30:00Z", r, inp=9, out=9),      # 日本では 10/29 0:30（期間の外）
            reply("m6", "2026-10-13T14:59:59Z", r, inp=9, out=9),      # 日本では 10/13（期間の外）
        ])
        self.write("s4", [title("ほかのリポジトリ"), reply("m7", "2026-10-15T00:00:00Z", "/elsewhere", inp=50, out=50)])
        self.write("s5", [title("期間の外だけ"), reply("m8", "2026-11-01T00:00:00Z", r, inp=1, out=1)])
        sub = self.logs / "s1" / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-a.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in [
            title("サブの名前は使わない"),
            reply("m9", "2026-10-15T00:00:00Z", r, inp=10, create=0, read=300, out=4),
            reply("m1", "2026-10-14T01:00:00Z", r, inp=3, create=100, read=1000, out=40),   # 別のファイルでも同じ id は1つ
        ]) + "\n", encoding="utf-8")
        (self.logs / "broken.jsonl").write_text("{not json\n\n", encoding="utf-8")
        # 再開で前の会話の行が別のセッションのファイルに写る（同じ message.id・同じ tool_use の id）
        self.write("s6", [title("Req-main"), reply("m2", "2026-10-14T02:00:00Z", r, read=500, out=10,
                                                   ask=[("マージ", "PR 12 をマージしてよいですか？")])])
        # usage のない行の、id のない問い
        self.write("s7", [title("Req-main"), {"type": "assistant", "timestamp": "2026-10-16T00:00:00Z", "cwd": r,
                                              "message": {"content": [{"type": "tool_use", "name": "AskUserQuestion",
                                                                       "input": {"questions": [{"header": "名前", "question": "どれに？"}]}}]}}])
        self.p = M.Period(dt.date(2026, 10, 14), dt.date(2026, 10, 28), JST)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, sid, rows):
        (self.logs / f"{sid}.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n",
                                                encoding="utf-8")

    def count(self, by_name=True, **kw):
        return M.count_logs(M.read_sessions([str(self.logs)]), self.p, by_name, self.root, **kw)


class TestLogs(Logs):
    def test_by_name(self):
        got = self.count()
        self.assertEqual(set(got["持ち手"]), {"Req-main", "s3"})
        req = got["持ち手"]["Req-main"]
        # m1（重複を除き、出力は大きいほう 40）＋ m2 ＋ m3 ＋ サブの m9
        self.assertEqual((req["キャッシュの読み出し"], req["それ以外の入力"], req["出力"]),
                         (1000 + 500 + 200 + 300, 103 + 0 + 1 + 10, 40 + 10 + 7 + 4))
        self.assertEqual(req["セッション"], 3)                       # s1・s2・s7（s6 は写っただけで、新しい行がない）
        self.assertEqual(got["持ち手"]["s3"]["合計"], 5)               # 期間の境目: m4 だけ
        self.assertEqual(got["トークン"]["合計"], req["合計"] + 5)

    def test_by_session(self):
        got = self.count(by_name=False)
        self.assertEqual(set(got["持ち手"]), {"Req-main（s1）", "Req-main（s2）", "Req-main（s7）", "s3"})

    def test_questions(self):
        got = self.count()
        self.assertEqual((got["上流"], got["下流"]), (3, 2))         # s6 に写った問いは数えない。s7 の問いは数える
        got = self.count(downstream=("マージ",))
        self.assertEqual((got["上流"], got["下流"]), (4, 1))

    def test_outside_root_and_period(self):
        got = self.count()
        self.assertNotIn("ほかのリポジトリ", got["持ち手"])
        self.assertNotIn("期間の外だけ", got["持ち手"])

    def test_log_dirs(self):
        base = self.base / "conf" / "projects"
        for n in (M.encode(self.root), M.encode(self.root) + "--worktrees-S1", "other"):
            (base / n).mkdir(parents=True)
        old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.base / "conf")
        try:
            got = [os.path.basename(d) for d in M.log_dirs(self.root)]
        finally:
            if old is None:
                os.environ.pop("CLAUDE_CONFIG_DIR")
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = old
        self.assertEqual(got, [M.encode(self.root), M.encode(self.root) + "--worktrees-S1"])


class TestUsage(unittest.TestCase):
    def test_merge_mixed_fields(self):
        """同じ応答の行ごとに usage の項目の組が違っても落ちない。数は大きいほう、数でない項目は新しいほう。"""
        a = {"output_tokens": 1, "cache_creation": {"ephemeral_1h_input_tokens": 5}, "service_tier": "standard"}
        b = {"output_tokens": 50, "input_tokens": 3}
        self.assertEqual(M._merge_usage(a, b), {"output_tokens": 50, "input_tokens": 3,
                                                "cache_creation": {"ephemeral_1h_input_tokens": 5},
                                                "service_tier": "standard"})
        self.assertEqual(M._merge_usage(b, a)["output_tokens"], 50)


class TestPeriod(unittest.TestCase):
    def test_text(self):
        p = M.Period(dt.date(2026, 10, 14), dt.date(2026, 10, 28))
        self.assertEqual(M.period_text(p, None), "10/14〜10/28（15日）")
        self.assertEqual(M.period_text(p, dt.date(2026, 11, 4)), "10/14〜10/28（15日）。完了目標 11/4 より 7日早い")
        self.assertEqual(M.period_text(p, dt.date(2026, 10, 28)), "10/14〜10/28（15日）。完了目標 10/28 どおり")
        self.assertEqual(M.period_text(p, dt.date(2026, 10, 26)), "10/14〜10/28（15日）。完了目標 10/26 より 2日遅い")

    def test_local_date(self):
        self.assertEqual(M.local_date("2026-10-28T15:00:00Z", JST), dt.date(2026, 10, 29))
        self.assertEqual(M.local_date("2026-10-28T14:59:59.999Z", JST), dt.date(2026, 10, 28))
        self.assertIsNone(M.local_date("", JST))
        self.assertIsNone(M.local_date("きのう", JST))


PRS = [
    {"number": 10, "title": "SBI-041: ログインを作る", "mergedAt": "2026-10-14T00:00:00Z", "headRefName": "SBI-041"},
    {"number": 11, "title": "SBI-041: 直し", "mergedAt": "2026-10-20T00:00:00Z", "headRefName": "SBI-041-fix"},
    {"number": 12, "title": "REQ-1: 文書", "mergedAt": "2026-10-21T00:00:00Z", "headRefName": "REQ-1"},
    {"number": 13, "title": "SBI-041-1：番号の子", "mergedAt": "2026-10-22T00:00:00Z", "headRefName": "x"},
    {"number": 9, "title": "前の期間", "mergedAt": "2026-10-13T14:00:00Z", "headRefName": "old"},
    {"number": 14, "title": "あとの期間", "mergedAt": "2026-10-28T15:00:00Z", "headRefName": "new"},
]
RUNS = [
    {"databaseId": 1, "attempt": 1, "headBranch": "SBI-041", "createdAt": "2026-10-15T00:00:00Z", "workflowName": "test"},
    {"databaseId": 2, "attempt": 3, "headBranch": "SBI-041", "createdAt": "2026-10-15T00:00:00Z", "workflowName": "test"},
    {"databaseId": 3, "attempt": 2, "headBranch": "main", "createdAt": "2026-10-29T00:00:00Z", "workflowName": "test"},
]


class TestGitHub(Logs):
    def setUp(self):
        super().setUp()
        self._gh, self._qgh = M.run_gh, M.Q.run_gh
        self.calls = []
        self.answers = {"pr": json.dumps(PRS), "run": json.dumps(RUNS), "issue": "[]"}

        def fake(args):
            self.calls.append(args)
            return self.answers.get(args[0])
        M.run_gh = fake
        M.Q.run_gh = fake
        (Path(self.root) / ".claude").mkdir()
        (Path(self.root) / ".claude" / "sprintkit.md").write_text(
            "| 項目 | 値 |\n| :--- | :--- |\n| 改善キューの置き場 | `q/` |\n| 改善キューの番号の頭 | `ABC` |\n"
            "| 改善キューのラベル | `codebase` |\n", encoding="utf-8")
        self.cfg = M.Q.config(self.root)
        for n, pri in ((1, "High"), (2, "High"), (3, "Middle"), (4, "High")):
            M.Q.add(self.cfg, name=f"件{n}", labels=["codebase"], priority=pri, size="小", source="s", body="b")

    def tearDown(self):
        M.run_gh, M.Q.run_gh = self._gh, self._qgh
        super().tearDown()

    def collect(self, **kw):
        args = dict(goal=dt.date(2026, 11, 4), root=self.root, dirs=[str(self.logs)], by_name=True, cfg=self.cfg)
        args.update(kw)
        return M.collect(self.p, **args)

    def test_prs_and_redo(self):
        r = self.collect()
        self.assertEqual(r["PR"]["番号"], [10, 11, 12, 13])
        self.assertEqual(r["やり直しの候補"]["CI の流し直し"], 2)
        self.assertEqual([x["databaseId"] for x in r["やり直しの候補"]["CI の流し直しの一覧"]], [2])
        self.assertEqual(r["やり直しの候補"]["同じ仕事への追加の PR"], {"SBI-041": [10, 11]})
        self.assertEqual(r["トークン"]["PR 1本あたり"], r["トークン"]["合計"] // 4)
        pr_call = next(c for c in self.calls if c[0] == "pr")
        self.assertIn("merged:2026-10-13..2026-10-29", pr_call)       # 1日ずつ広げて取り、日付で切り直す

    def test_recovery(self):
        for n in (30, 31):
            M.Q.update(self.cfg, "ABC-001", issue=n)
        self.answers["issue"] = json.dumps([
            {"number": 30, "title": "改善: 前の前", "state": "CLOSED", "body": "- [ ] ABC-001"},
            {"number": 31, "title": "改善: 今", "state": "OPEN",
             "body": "- [x] ABC-001 件1\n- [ ] ABC-002 件2\n- [x] ABC-003 件3\n- [x] ABC-004 件4"},
        ])
        r = self.collect()
        self.assertEqual(r["改善の回収"]["値"], "2/3")                  # Middle の ABC-003 は数えない
        self.assertEqual(r["改善の回収"]["まとめ Issue"], 31)
        self.assertIn("2/3（#31）。残り ABC-002", M.render(r))
        self.assertEqual(self.collect(summary=30)["改善の回収"]["値"], "0/1")
        self.answers["issue"] = "[]"
        self.assertEqual(self.collect()["改善の回収"]["値"], "—")
        self.assertEqual(self.collect(cfg=None)["改善の回収"]["値"], "—")

    def test_recovery_ordinary_issue(self):
        """ふつうの「改善: …」の Issue があとから立っていても、まとめ Issue の回収を数える。"""
        M.Q.update(self.cfg, "ABC-001", issue=31)
        sums = [{"number": 31, "title": "改善: 今", "state": "OPEN", "body": "- [x] ABC-001\n- [ ] ABC-002"}]
        ordinary = {"number": 40, "title": "改善: 検索を速く", "state": "OPEN", "body": "ABC-004 と合わせて直す"}
        self.answers["issue"] = json.dumps(sums + [ordinary])
        self.assertEqual(self.collect()["改善の回収"], {"値": "1/2", "まとめ Issue": 31, "完了": ["ABC-001"],
                                                 "残り": ["ABC-002"]})
        self.answers["issue"] = json.dumps(sums + [dict(ordinary, body="- [ ] ABC-004 と合わせて")])
        self.assertIn("件の並ぶ「改善:」の Issue が 2 つ開いている", self.collect()["改善の回収"]["理由"])   # 選ばない
        self.answers["issue"] = json.dumps([ordinary])
        self.assertEqual(self.collect()["改善の回収"]["値"], "—")

    def test_recovery_never_falls_back_to_closed(self):
        """いまのまとめ Issue に対応 Issue がまだなくても、閉じた前のまとめ Issue の回収を黙って出さない。"""
        M.Q.update(self.cfg, "ABC-001", issue=30)
        self.answers["issue"] = json.dumps([
            {"number": 30, "title": "改善: 前", "state": "CLOSED", "body": "- [x] ABC-001"},
            {"number": 31, "title": "改善: 今", "state": "OPEN", "body": "- [ ] ABC-002"}])
        got = self.collect()["改善の回収"]
        self.assertEqual(got["値"], "—")
        self.assertIn("#31 は並ぶ件の対応 Issue に番号がない", got["理由"])
        self.assertEqual(self.collect(summary=31)["改善の回収"]["値"], "0/1")
        self.assertIn("#99 が「改善:」の Issue に見つからない", self.collect(summary=99)["改善の回収"]["理由"])
        # 前のものが開いたままでも、並ぶ開いた Issue がほかにあれば選ばない
        self.answers["issue"] = self.answers["issue"].replace("CLOSED", "OPEN")
        self.assertIn("2 つ開いている（#30、#31）", self.collect()["改善の回収"]["理由"])
        self.answers["issue"] = "[]"
        self.assertEqual(self.collect()["改善の回収"]["理由"],
                         "件の並ぶ、開いた「改善:」の Issue がない。まとめ Issue があれば --summary で番号を渡す")

    def test_recovery_two_open(self):
        """開いたまとめ Issue が2つ以上あれば、選ばずに番号を渡すよう知らせる。"""
        for n in (30, 31):
            M.Q.update(self.cfg, "ABC-001", issue=n)
        self.answers["issue"] = json.dumps([
            {"number": n, "title": "改善: 今", "state": "OPEN", "body": "- [x] ABC-001"} for n in (30, 31)])
        got = self.collect()["改善の回収"]
        self.assertEqual(got["値"], "—")
        self.assertIn("2 つ開いている（#30、#31）", got["理由"])
        self.assertIn("| 改善の回収 | —（件の並ぶ「改善:」の Issue が 2 つ開いている（#30、#31）。--summary で番号を渡す） |",
                      M.render(self.collect()))
        self.assertEqual(self.collect(summary=30)["改善の回収"]["値"], "1/1")

    def test_recovery_given_number(self):
        """番号を渡したら、件のない立てたばかりのまとめ Issue も、互いに書いていないものも数える。"""
        self.answers["issue"] = json.dumps([{"number": 31, "title": "改善: 今", "state": "OPEN", "body": ""},
                                            {"number": 30, "title": "改善: 前", "state": "CLOSED", "body": "- [x] ABC-001"}])
        self.assertEqual(self.collect(summary=31)["改善の回収"]["値"], "0/0")
        self.assertEqual(self.collect(summary=30)["改善の回収"]["値"], "1/1")

    def test_unreachable(self):
        self.answers = {}
        r = self.collect()
        self.assertIsNone(r["PR"]["数"])
        self.assertEqual(r["改善の回収"]["値"], M.UNKNOWN)
        text = M.render(r)
        self.assertIn(f"| PR | {M.UNKNOWN} |", text)
        self.assertIn(f"CI の流し直し {M.UNKNOWN}", text)
        self.assertIn("PR 1本あたり —", text)
        self.assertIn("| 持ち手 | 2 |", text)                          # 会話ログの数字は出る

    def test_render(self):
        text = M.render(self.collect())
        self.assertIn("| 期間 | 10/14〜10/28（15日）。完了目標 11/4 より 7日早い |", text)
        self.assertIn("| PR | 4 |", text)
        self.assertIn("| 人への問い | 上流 3・下流 2 |", text)
        self.assertIn("| やり直し | 候補: CI の流し直し 2・同じ仕事への追加の PR 1 |", text)
        self.assertIn("| Req-main | 3 |", text)
        self.assertIn("- 同じ仕事への追加の PR: SBI-041（PR 10、PR 11）", text)
        self.assertIn("- CI の流し直し: run 2（SBI-041、test、3 回目）", text)
        no_teamkit = M.render(self.collect(by_name=False))
        self.assertIn("| 持ち手 | 4（セッション） |", no_teamkit)

    def test_teamkit_detection(self):
        self.assertEqual(self.collect(by_name=None)["持ち手"]["数え方"], "セッション")
        (Path(self.root) / ".claude" / "teamkit.md").write_text("# teamkit\n", encoding="utf-8")
        self.assertEqual(self.collect(by_name=None)["持ち手"]["数え方"], "セッション名")

    def test_cli(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = M.main(["--since", "2026-10-14", "--until", "2026-10-28", "--root", self.root,
                           "--logs", str(self.logs), "--holders", "name", "--json"])
        self.assertEqual(code, 0)
        got = json.loads(out.getvalue())
        local = M.Period(dt.date(2026, 10, 14), dt.date(2026, 10, 28))     # CLI はこの PC の時刻で切る
        self.assertEqual(got["PR"]["数"], len([r for r in PRS if local.has(r["mergedAt"])]))
        self.assertEqual(got["持ち手"]["数え方"], "セッション名")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(M.main(["--since", "2026-10-28", "--until", "2026-10-14", "--root", self.root]), 2)
            self.assertEqual(M.main(["--since", "10/14", "--until", "2026-10-28", "--root", self.root]), 2)


if __name__ == "__main__":
    unittest.main()
