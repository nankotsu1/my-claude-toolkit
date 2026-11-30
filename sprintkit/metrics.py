#!/usr/bin/env python3
r"""スプリントの数字の道具（項目は `sprintkit/docs/cycle.md` の5章）。標準ライブラリと `gh` だけ。

期間を渡すと、git・GitHub・会話ログ（Claude Code が残すセッションの記録）から数えて、スプリントレポートと開発記録に
貼れる表で出す。分けるのに判断が要るもの（やり直しの種類）は、道具が候補を出し、レトロで数える。

    python3 sprintkit/metrics.py --since 2026-06-01 --until 2026-06-14 --goal 2026-06-15
    python3 sprintkit/metrics.py --since 2026-06-01 --until 2026-06-14 --json     # 同じ中身を JSON で

- 期間: 始めた日と閉じた日（両端を含む。日付はこの PC の時刻で切る）。完了目標との差は --goal から
- PR: マージした PR の数（`gh pr list`）
- 持ち手: 期間に動いた持ち手の数。持ち手はセッション名（/rename の名前。最後の名前）で束ね、/clear で別になった
  同じ名前のセッションは1つ。名前のないセッションは1つずつ。サブエージェントは呼んだセッションに入れる。
  teamkit がなければ（`.claude/teamkit.md` がなければ）、名前で束ねずセッションごとに数える（--holders で変えられる）
- 人への問い: AskUserQuestion の問いを1つずつ数える。見出しか問いの文に下流の言葉（既定「マージ」「片付け」「許可」
  「削除」。--downstream で変えられる）があれば下流（マージや片付けの許可）、ほかは上流（作る前に決める問い）
- やり直しの候補: CI の流し直し（`gh run list` の attempt が2以上）と、同じ仕事への追加の PR（題の頭の番号が同じ
  PR が期間に2本以上）。設計からのやり直し・点検からの直し・出したあとの小さな直しは、この候補からレトロで数える
- トークン: 会話ログの assistant の行の `message.usage` から。`message.id` が同じ行は1つに数える（1つの応答が
  何行にも分かれて残るため）。合計、内訳（キャッシュの読み出し・それ以外の入力・出力）、PR 1本あたり、持ち手ごと
- 改善の回収: まとめ Issue の、優先が High の件のうちチェックが付いた数。番号は --summary で渡す（スプリントのレトロでは
  必ず渡し、閉じる前に数える）。省くと、開いているまとめ Issue で数え、ないか2つ以上あれば選ばずに知らせる。
  何をまとめ Issue とみなすかは改善キューの道具（improve.py）と同じ

会話ログの場所は `~/.claude/projects/` の、リポジトリ直下から名付けたフォルダ（`CLAUDE_CONFIG_DIR` があればその下）。
worktree をいくつ作っても、もとの作業ツリーの直下の中で動いたセッションだけを数える。--logs で場所を渡せる。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import improve as Q  # noqa: E402
import values as V  # noqa: E402

DOWNSTREAM = ("マージ", "片付け", "許可", "削除")
UNKNOWN = "確かめられない"
_WORK = re.compile(r"^\s*([A-Za-z]+-\d+(?:-\d+)*)\s*[:：]")


# ---- 期間 ----

def to_date(text: str) -> _dt.date:
    return _dt.date.fromisoformat(text)


def local_date(ts: str, tz: _dt.tzinfo | None = None) -> _dt.date | None:
    """ISO の時刻（`…Z` も）を、この PC の時刻（tz を渡せばその時刻）の日付に。読めなければ None。"""
    if not ts:
        return None
    try:
        t = _dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=_dt.timezone.utc)
    return t.astimezone(tz).date()


@dataclass
class Period:
    since: _dt.date
    until: _dt.date
    tz: _dt.tzinfo | None = None

    def has(self, ts: str) -> bool:
        d = local_date(ts, self.tz)
        return d is not None and self.since <= d <= self.until

    @property
    def days(self) -> int:
        return (self.until - self.since).days + 1


def md(d: _dt.date) -> str:
    return f"{d.month}/{d.day}"


def period_text(p: Period, goal: _dt.date | None) -> str:
    s = f"{md(p.since)}〜{md(p.until)}（{p.days}日）"
    if goal:
        diff = (goal - p.until).days
        tail = "どおり" if diff == 0 else (f"より {diff}日早い" if diff > 0 else f"より {-diff}日遅い")
        s += f"。完了目標 {md(goal)} {tail}"
    return s


# ---- 会話ログ ----

@dataclass
class Session:
    id: str
    name: str = ""
    cwds: set = field(default_factory=set)
    usage: dict = field(default_factory=dict)              # message.id → (timestamp, usage)
    questions: dict = field(default_factory=dict)          # tool_use の id → (timestamp, [(見出し, 問い)])


def _lines(path: str):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for ln in fh:
                if "assistant" not in ln and "custom-title" not in ln and "agent-name" not in ln:
                    continue
                try:
                    d = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                if isinstance(d, dict):
                    yield d
    except OSError:
        return


def _merge_usage(old: dict | None, new: dict) -> dict:
    """同じ message.id の usage は、項目ごとに大きいほう（出力は応答の途中の行ほど小さいため）。"""
    if not old:
        return dict(new)
    out = dict(old)
    for k, v in new.items():
        o = out.get(k)
        is_num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
        out[k] = max(o, v) if is_num(o) and is_num(v) else (v if v is not None else o)
    return out


def _read_into(s: Session, path: str, name_from_file: bool) -> None:
    for d in _lines(path):
        if d.get("cwd"):
            s.cwds.add(d["cwd"])
        t = d.get("type")
        if name_from_file and t == "custom-title" and d.get("customTitle"):
            s.name = d["customTitle"]
        elif name_from_file and t == "agent-name" and d.get("agentName") and not s.name:
            s.name = d["agentName"]
        if t != "assistant":
            continue
        m = d.get("message") or {}
        ts = d.get("timestamp", "")
        mid = m.get("id") or d.get("uuid") or f"{path}:{len(s.usage)}"
        u = m.get("usage")
        if isinstance(u, dict):
            old = s.usage.get(mid)
            s.usage[mid] = (old[0] if old else ts, _merge_usage(old[1] if old else None, u))
        for c in m.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "AskUserQuestion":
                qs = (c.get("input") or {}).get("questions") or []
                s.questions[c.get("id") or f"{mid}:{len(s.questions)}"] = (
                    ts, [(str(q.get("header", "")), str(q.get("question", ""))) for q in qs if isinstance(q, dict)])


def read_sessions(dirs: list[str]) -> dict[str, Session]:
    """フォルダの中の `<セッション>.jsonl` と、`<セッション>/subagents/*.jsonl`（呼んだセッションに入れる）。"""
    out: dict[str, Session] = {}
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            p = os.path.join(d, fn)
            if fn.endswith(".jsonl") and os.path.isfile(p):
                sid = fn[:-6]
                _read_into(out.setdefault(sid, Session(sid)), p, True)
        for sid in sorted(os.listdir(d)):
            sub = os.path.join(d, sid, "subagents")
            if not os.path.isdir(sub):
                continue
            s = out.setdefault(sid, Session(sid))
            for fn in sorted(os.listdir(sub)):
                if fn.endswith(".jsonl"):
                    _read_into(s, os.path.join(sub, fn), False)
    return out


def encode(path: str) -> str:
    """Claude Code が会話ログのフォルダに付ける名前（英数字のほかを「-」に）。"""
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(path))


def log_dirs(root: str) -> list[str]:
    """直下から名付けたフォルダと、その名前で始まるフォルダ（直下の中から始めたセッション）。"""
    base = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "projects")
    enc = encode(root)
    try:
        names = os.listdir(base)
    except OSError:
        return []
    return [os.path.join(base, n) for n in sorted(names) if n == enc or n.startswith(enc + "-")]


def under(cwd: str, root: str) -> bool:
    r = os.path.abspath(root).rstrip("/")
    c = os.path.abspath(cwd)
    return c == r or c.startswith(r + "/")


# ---- 数える ----

def holder_of(s: Session, by_name: bool) -> str:
    if by_name and s.name:
        return s.name
    return f"{s.name}（{s.id[:8]}）" if s.name else s.id[:8]


def tokens(u: dict) -> tuple[int, int, int]:
    """（キャッシュの読み出し, それ以外の入力, 出力）"""
    read = int(u.get("cache_read_input_tokens") or 0)
    other = int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
    return read, other, int(u.get("output_tokens") or 0)


def count_logs(sessions: dict[str, Session], p: Period, by_name: bool, root: str | None = None,
               downstream: tuple[str, ...] = DOWNSTREAM) -> dict:
    """持ち手・トークン・人への問い。root を渡せば、その中で動いたセッションだけ。"""
    seen: set[str] = set()                 # message.id はセッションをまたいでも1つ（再開で前の会話の行が写るため）
    seen_q: set[str] = set()               # 問いの tool_use の id も同じ
    per: dict[str, list] = defaultdict(lambda: [0, 0, 0, set()])
    up = down = 0
    asked: list[dict] = []
    for s in sessions.values():
        if root and s.cwds and not any(under(c, root) for c in s.cwds):
            continue
        h = holder_of(s, by_name)
        active = False
        for mid, (ts, u) in s.usage.items():
            if mid in seen or not p.has(ts):
                continue
            seen.add(mid)
            active = True
            r, o, out = tokens(u)
            per[h][0] += r
            per[h][1] += o
            per[h][2] += out
        for qid, (ts, qs) in s.questions.items():
            if qid in seen_q or not p.has(ts):
                continue
            seen_q.add(qid)
            active = True
            for head, q in qs:
                is_down = any(w in head or w in q for w in downstream)
                down += is_down
                up += not is_down
                asked.append({"持ち手": h, "時刻": ts, "見出し": head, "下流": is_down})
        if active:
            per[h][3].add(s.id)
    holders = {h: {"キャッシュの読み出し": v[0], "それ以外の入力": v[1], "出力": v[2], "合計": sum(v[:3]),
                   "セッション": len(v[3])} for h, v in per.items() if v[3]}
    total = {k: sum(x[k] for x in holders.values()) for k in ("キャッシュの読み出し", "それ以外の入力", "出力", "合計")}
    return {"持ち手": holders, "トークン": total, "上流": up, "下流": down, "問い": asked}


def run_gh(args: list[str]) -> str | None:
    """`gh` を動かして標準出力。動かせない・失敗したら None（テストではここを差し替える）。"""
    try:
        p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout if p.returncode == 0 else None


def _gh_json(args: list[str]) -> list | None:
    out = run_gh(args)
    if out is None:
        return None
    try:
        got = json.loads(out or "[]")
    except json.JSONDecodeError:
        return None
    return got if isinstance(got, list) else None


def _wide(p: Period) -> str:
    """GitHub の検索の日付は UTC なので、1日ずつ広げて取り、この PC の日付で切り直す。"""
    return f"{p.since - _dt.timedelta(days=1)}..{p.until + _dt.timedelta(days=1)}"


def merged_prs(p: Period, repo: str | None = None) -> list[dict] | None:
    args = ["pr", "list", "--state", "merged", "--limit", "1000", "--search", f"merged:{_wide(p)}",
            "--json", "number,title,mergedAt,headRefName"]
    rows = _gh_json(args + (["--repo", repo] if repo else []))
    if rows is None:
        return None
    return sorted((r for r in rows if p.has(r.get("mergedAt", ""))), key=lambda r: r.get("number", 0))


def ci_reruns(p: Period, repo: str | None = None) -> list[dict] | None:
    args = ["run", "list", "--limit", "1000", "--created", _wide(p),
            "--json", "databaseId,attempt,headBranch,createdAt,workflowName"]
    rows = _gh_json(args + (["--repo", repo] if repo else []))
    if rows is None:
        return None
    return [r for r in rows if p.has(r.get("createdAt", "")) and int(r.get("attempt") or 1) > 1]


def repeated_work(prs: list[dict]) -> dict[str, list[int]]:
    """題の頭の番号（`ABC-12:`）が同じ PR が2本以上ある仕事。"""
    by: dict[str, list[int]] = defaultdict(list)
    for r in prs:
        m = _WORK.match(r.get("title", ""))
        if m:
            by[m.group(1)].append(int(r["number"]))
    return {k: v for k, v in by.items() if len(v) > 1}


def recovery(cfg: "Q.Config | None", number: int | None, repo: str | None = None) -> dict:
    """まとめ Issue の High の完了 n/m。"""
    if cfg is None:
        return {"値": "—", "理由": "改善キューの値の表がない"}
    sums = Q.fetch_summaries(cfg.prefix, repo)
    if sums is None:
        return {"値": UNKNOWN}
    items = Q.load_all(cfg)
    if number is not None:
        pick = next((s for s in sums if s.number == number), None)
        if pick is None:
            return {"値": "—", "理由": f"#{number} が「改善:」の Issue に見つからない"}
    else:
        # 件が並ぶものだけを見る（何も並ばないのは、ふつうの Issue）。2つ以上あるか、みなせなければ、選ばない
        opened = [s for s in sums if s.open and any(it.id in s.checks for it in items)]
        if not opened:
            return {"値": "—", "理由": "件の並ぶ、開いた「改善:」の Issue がない。まとめ Issue があれば --summary で番号を渡す"}
        nums = "、".join(f"#{s.number}" for s in opened)
        if len(opened) > 1:
            return {"値": "—", "理由": f"件の並ぶ「改善:」の Issue が {len(opened)} つ開いている（{nums}）。--summary で番号を渡す"}
        pick = opened[0]
        if not Q.is_summary(pick, items):
            return {"値": "—", "理由": f"{nums} は並ぶ件の対応 Issue に番号がない。まとめ Issue なら --summary で番号を渡す"}
    # 優先はいまのファイルの値で見る（まとめ Issue に並べたあとで変えた件は、レトロで確かめる。完了と残りの番号を返す）
    high = {it.id for it in items if it.get("優先") == "High"}
    listed = [iid for iid in pick.checks if iid in high]
    done = [iid for iid in listed if pick.checks[iid]]
    return {"値": f"{len(done)}/{len(listed)}", "まとめ Issue": pick.number, "完了": done,
            "残り": [i for i in listed if i not in done]}


# ---- まとめて出す ----

def collect(p: Period, *, goal: _dt.date | None = None, root: str | None = None, dirs: list[str] | None = None,
            by_name: bool | None = None, downstream: tuple[str, ...] = DOWNSTREAM, summary: int | None = None,
            repo: str | None = None, cfg: "Q.Config | None" = None) -> dict:
    root = root or V.main_root(".")
    if by_name is None:
        by_name = os.path.isfile(os.path.join(root, ".claude", "teamkit.md"))
    logs = count_logs(read_sessions(dirs if dirs is not None else log_dirs(root)), p, by_name, root, downstream)
    prs = merged_prs(p, repo)
    reruns = ci_reruns(p, repo)
    n = len(prs) if prs is not None else None
    total = logs["トークン"]["合計"]
    return {
        "期間": {"始め": str(p.since), "終わり": str(p.until), "日数": p.days, "完了目標": str(goal) if goal else None,
               "文": period_text(p, goal)},
        "PR": {"数": n, "番号": [r["number"] for r in prs] if prs is not None else None},
        "持ち手": {"数": len(logs["持ち手"]), "数え方": "セッション名" if by_name else "セッション",
                "一覧": logs["持ち手"]},
        "人への問い": {"上流": logs["上流"], "下流": logs["下流"], "一覧": logs["問い"]},
        "やり直しの候補": {
            "CI の流し直し": None if reruns is None else sum(int(r["attempt"]) - 1 for r in reruns),
            "CI の流し直しの一覧": reruns,
            "同じ仕事への追加の PR": None if prs is None else repeated_work(prs)},
        "トークン": dict(logs["トークン"], **{"PR 1本あたり": (total // n) if n else None}),
        "改善の回収": recovery(cfg, summary, repo),
    }


def num(n: int | None) -> str:
    return UNKNOWN if n is None else f"{n:,}"


def render(r: dict) -> str:
    t = r["トークン"]
    redo = r["やり直しの候補"]
    rep = redo["同じ仕事への追加の PR"]
    extra = None if rep is None else sum(len(v) - 1 for v in rep.values())
    rec = r["改善の回収"]
    rec_text = rec["値"] + (f"（#{rec['まとめ Issue']}）" if rec.get("まとめ Issue") else "")
    if rec.get("理由"):
        rec_text += f"（{rec['理由']}）"
    if rec.get("残り"):
        rec_text += "。残り " + "、".join(rec["残り"])
    rows = [
        ("期間", r["期間"]["文"]),
        ("PR", num(r["PR"]["数"])),
        ("持ち手", f"{r['持ち手']['数']}" + ("" if r["持ち手"]["数え方"] == "セッション名" else "（セッション）")),
        ("人への問い", f"上流 {r['人への問い']['上流']}・下流 {r['人への問い']['下流']}"),
        ("やり直し", f"候補: CI の流し直し {num(redo['CI の流し直し'])}・同じ仕事への追加の PR {num(extra)}"),
        ("トークン", f"合計 {num(t['合計'])}（キャッシュの読み出し {num(t['キャッシュの読み出し'])}・"
                  f"それ以外の入力 {num(t['それ以外の入力'])}・出力 {num(t['出力'])}）。"
                  f"PR 1本あたり {num(t['PR 1本あたり']) if t['PR 1本あたり'] is not None else '—'}"),
        ("改善の回収", rec_text),
    ]
    out = ["| 項目 | 値 |", "| :--- | :--- |"] + [f"| {k} | {v} |" for k, v in rows]
    hs = r["持ち手"]["一覧"]
    if hs:
        out += ["", "持ち手ごとのトークン:", "",
                "| 持ち手 | セッション | 合計 | キャッシュの読み出し | それ以外の入力 | 出力 |",
                "| :--- | ---: | ---: | ---: | ---: | ---: |"]
        for h, v in sorted(hs.items(), key=lambda kv: -kv[1]["合計"]):
            out.append(f"| {h} | {v['セッション']} | {num(v['合計'])} | {num(v['キャッシュの読み出し'])} | "
                       f"{num(v['それ以外の入力'])} | {num(v['出力'])} |")
    cand = []
    for x in redo["CI の流し直しの一覧"] or []:
        cand.append(f"- CI の流し直し: run {x.get('databaseId')}（{x.get('headBranch')}、{x.get('workflowName')}、"
                    f"{x.get('attempt')} 回目）")
    for k, v in (rep or {}).items():
        cand.append(f"- 同じ仕事への追加の PR: {k}（" + "、".join(f"PR {n}" for n in v) + "）")
    if cand:
        out += ["", "やり直しの候補:", ""] + cand
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="スプリントの数字（期間・PR・持ち手・人への問い・やり直し・トークン・改善の回収）")
    ap.add_argument("--since", required=True, help="始めた日（YYYY-MM-DD）")
    ap.add_argument("--until", required=True, help="閉じた日（YYYY-MM-DD。この日も含む）")
    ap.add_argument("--goal", help="完了目標（YYYY-MM-DD）")
    ap.add_argument("--root", help="リポジトリ直下（既定: もとの作業ツリーの直下）")
    ap.add_argument("--values", help=f"値の表のファイル（既定: <リポジトリ直下>/{V.PATH}）")
    ap.add_argument("--logs", action="append", help="会話ログのフォルダ（何度でも。既定: ~/.claude/projects/ の直下の名前のもの）")
    ap.add_argument("--holders", choices=("auto", "name", "session"), default="auto",
                    help="持ち手の数え方（既定 auto: teamkit があればセッション名、なければセッション）")
    ap.add_argument("--downstream", help=f"下流と読む言葉（「、」で並べる。既定 {'、'.join(DOWNSTREAM)}）")
    ap.add_argument("--summary", type=int, help="改善の回収を数えるまとめ Issue の番号（レトロでは必ず渡す。既定: 開いているもの）")
    ap.add_argument("--repo", help="GitHub のリポジトリ（既定: gh がいまの場所から決める）")
    ap.add_argument("--json", action="store_true", help="JSON で出す")
    a = ap.parse_args(argv)
    try:
        p = Period(to_date(a.since), to_date(a.until))
        goal = to_date(a.goal) if a.goal else None
    except ValueError as e:
        print(f"metrics.py: 日付は YYYY-MM-DD で: {e}", file=sys.stderr)
        return 2
    if p.until < p.since:
        print("metrics.py: --until が --since より前です", file=sys.stderr)
        return 2
    root = a.root or V.main_root(".")
    try:
        cfg = Q.config(root, a.values)
    except Q.QueueError:
        cfg = None
    by_name = {"auto": None, "name": True, "session": False}[a.holders]
    words = tuple(Q.split_list(a.downstream)) if a.downstream else DOWNSTREAM
    r = collect(p, goal=goal, root=root, dirs=a.logs, by_name=by_name, downstream=words, summary=a.summary,
                repo=a.repo, cfg=cfg)
    print(json.dumps(r, ensure_ascii=False, indent=2) if a.json else render(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
