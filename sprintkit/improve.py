#!/usr/bin/env python3
r"""改善キューの道具（形は `sprintkit/docs/queue.md`）。標準ライブラリと `gh` だけ。

改善キューは git の外の置き場に1件1ファイルで置く。置き場・番号の頭・ラベルは値の表（`.claude/sprintkit.md`）の
「改善キューの置き場」「改善キューの番号の頭」「改善キューのラベル」。置き場が相対のパスなら、worktree の中から動かしても
もとの作業ツリーの直下から辿る（どの worktree から登録しても同じ置き場になる）。

    # 登録: 次の番号を振って1件を作る（状態は未着手）。番号とファイルのパスを出す
    python3 sprintkit/improve.py add --name "ログインのテストの揺れ" --label codebase --priority High --size 小 \
        --source "PR 128 のレトロ" --body "困っていること: …\n案: …" --by S041-main

    # 一覧: 優先度・状態・ラベルで絞って表で出す。進行中と完了は、まとめ Issue のチェックから求める
    python3 sprintkit/improve.py list --priority High --state 未着手

    # 書き換え（仕分け）: 優先度・状態・規模・ラベル・対応 Issue を変え、経緯に1行足す。知らない項目と節はそのまま
    python3 sprintkit/improve.py set IMP-003 --priority High --issue 140 --note "スプリントのレトロ" --by Dev-main

- 状態の「進行中」「完了」はファイルに書かない（まとめ Issue が正）。書けるのは未着手・棚上げ・見送り
- まとめ Issue とみなすのは、題が「改善:」で始まり、並んでいる件のどれかの対応 Issue にその番号があるものだけ
  （「改善: 検索を速く」のような、ふつうの Issue と取り違えないため）
- GitHub に問い合わせられないときは、一覧の状態を「確かめられない」と出す（見送りはファイルのまま）
- 食い違い（開いたまとめ Issue に並ばないのに対応 Issue に書いてある、など）は、一覧の下に「食い違い:」で出す
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import values as V  # noqa: E402

PRIORITIES = ("High", "Middle", "Low")
SIZES = ("小", "中", "大")
WRITTEN_STATES = ("未着手", "棚上げ", "見送り")      # 手で書く状態
DERIVED_STATES = ("進行中", "完了")                  # まとめ Issue から求める状態
UNKNOWN = "確かめられない"
STATES = WRITTEN_STATES + DERIVED_STATES
FIELDS = ("優先", "状態", "ラベル", "規模", "出どころ", "登録", "対応 Issue")
NAME_MAX = 20
SUMMARY_TITLE = re.compile(r"^\s*改善\s*[:：]")
_FIELD = re.compile(r"^- ([^:：]+?)\s*[:：]\s?(.*)$")


class QueueError(Exception):
    """利用者に見せるまちがい（引数や値の表）。"""


# ---- 値の表 ----

@dataclass
class Config:
    dir: str
    prefix: str
    labels: list[str]


def config(root: str | None = None, values_file: str | None = None, queue_dir: str | None = None) -> Config:
    """値の表から置き場・番号の頭・ラベル。queue_dir を渡せば置き場はそれ。"""
    start = root or "."
    vals = V.load(root=V.repo_root(start), path=values_file)
    where = V.PATH if not values_file else values_file
    d = queue_dir or V.first(vals, V.QUEUE_DIR)
    prefix = V.first(vals, V.QUEUE_PREFIX)
    labels = vals.get(V.QUEUE_LABELS, [])
    missing = [k for k, v in ((V.QUEUE_DIR, d), (V.QUEUE_PREFIX, prefix)) if not v]
    if missing:
        raise QueueError(f"値の表 {where} に {'・'.join(f'「{k}」' for k in missing)} がありません")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", prefix):
        raise QueueError(f"番号の頭は英字で始まる英数字にしてください: {prefix}")
    d = os.path.expanduser(d)
    if not os.path.isabs(d):
        d = os.path.join(V.main_root(start), d)
    return Config(dir=os.path.normpath(d), prefix=prefix, labels=labels)


# ---- 1件の読み書き ----

@dataclass
class Item:
    id: str
    name: str
    lines: list[str]                      # ファイルの全部の行（書き換えはこの行を直す。知らない行は残る）
    path: str = ""
    fields: dict[str, str] = field(default_factory=dict)

    def get(self, key: str) -> str:
        return self.fields.get(key, "").strip()

    @property
    def labels(self) -> list[str]:
        return split_list(self.get("ラベル"))

    @property
    def issues(self) -> list[int]:
        """対応 Issue の番号。# 付きだけを読む（添え書きの年や日付の数字は番号でない）。"""
        return [int(n) for n in re.findall(r"[#＃](\d+)", self.get("対応 Issue"))]


def split_list(text: str) -> list[str]:
    return [s for s in re.split(r"[、,，\s]+", text.strip()) if s]


def parse_item(text: str, path: str = "") -> Item:
    """1件のファイルを読む。見出しの番号と名前、最初の節（## ）までの「- 項目: 値」の行。"""
    lines = text.splitlines()
    head = next((ln for ln in lines if ln.startswith("# ")), "")
    m = re.match(r"^# (\S+)\s*(.*)$", head)
    iid, name = (m.group(1), m.group(2).strip()) if m else (os.path.splitext(os.path.basename(path))[0], "")
    fields: dict[str, str] = {}
    for ln in lines:
        if ln.startswith("## "):
            break
        fm = _FIELD.match(ln)
        if fm:
            fields.setdefault(fm.group(1).strip(), fm.group(2))
    return Item(id=iid, name=name, lines=lines, path=path, fields=fields)


def render_new(iid: str, name: str, fields: dict[str, str], body: str, history: str) -> str:
    out = [f"# {iid} {name}", ""]
    out += [f"- {k}: {fields[k]}" for k in FIELDS if k in fields]
    out += ["", "## 中身", "", body.strip(), "", "## 経緯", "", history, ""]
    return "\n".join(out)


def set_field(item: Item, key: str, value: str) -> None:
    """項目の値を変える。なければ項目の行の並びの最後に足す（最初の節より前）。"""
    stop = next((i for i, ln in enumerate(item.lines) if ln.startswith("## ")), len(item.lines))
    last = None
    for i in range(stop):
        fm = _FIELD.match(item.lines[i])
        if fm:
            last = i
            if fm.group(1).strip() == key:
                item.lines[i] = f"- {key}: {value}"
                item.fields[key] = value
                return
    at = last + 1 if last is not None else min(2, stop)
    item.lines.insert(at, f"- {key}: {value}")
    item.fields[key] = value


def add_history(item: Item, line: str) -> None:
    """経緯の節の最後に1行足す。節がなければ末尾に作る。"""
    lines = item.lines
    start = next((i for i, ln in enumerate(lines) if ln.strip() == "## 経緯"), None)
    if start is None:
        while lines and not lines[-1].strip():
            lines.pop()
        lines += ["", "## 経緯", "", line]
        return
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    at = end
    while at > start + 1 and not lines[at - 1].strip():
        at -= 1
    if at == start + 1:                     # 節が空なら見出しのあとに空行を1つ
        lines.insert(at, "")
        at += 1
    lines.insert(at, line)


def save(item: Item) -> None:
    text = "\n".join(item.lines).rstrip("\n") + "\n"
    tmp = item.path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, item.path)


# ---- 置き場 ----

def _id_re(prefix: str) -> re.Pattern:
    return re.compile(rf"^{re.escape(prefix)}-(\d+)\.md$")


def load_all(cfg: Config) -> list[Item]:
    if not os.path.isdir(cfg.dir):
        return []
    pat = _id_re(cfg.prefix)
    out = []
    for fn in os.listdir(cfg.dir):
        if pat.match(fn):
            p = os.path.join(cfg.dir, fn)
            out.append(parse_item(_read(p), p))
    return sorted(out, key=lambda it: number(it.id))


def number(iid: str) -> int:
    m = re.search(r"-(\d+)$", iid)
    return int(m.group(1)) if m else 0


def _read(p: str) -> str:
    try:
        with open(p, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError) as e:
        raise QueueError(f"読めません: {p}（{e}）") from e


def find(cfg: Config, iid: str) -> Item:
    p = os.path.join(cfg.dir, f"{iid}.md")
    if not os.path.isfile(p):
        raise QueueError(f"{iid} がありません（{cfg.dir}）")
    return parse_item(_read(p), p)


def today() -> str:
    d = _dt.date.today()
    return f"{d.month}/{d.day}"


def check_labels(cfg: Config, labels: list[str]) -> None:
    if not labels:
        raise QueueError("ラベルを1つ以上付けてください")
    if cfg.labels:
        bad = [lb for lb in labels if lb not in cfg.labels]
        if bad:
            raise QueueError(f"値の表にないラベル: {'、'.join(bad)}（使えるのは {'、'.join(cfg.labels)}）")


def add(cfg: Config, *, name: str, labels: list[str], priority: str, size: str, source: str, body: str,
        by: str = "", date: str | None = None) -> Item:
    """次の番号を振って1件を作る。番号はファイルを排他で作って決めるので、同じ頃に登録しても重ならない。"""
    name = name.strip()
    if not name:
        raise QueueError("名前が空です")
    if len(name) > NAME_MAX:
        raise QueueError(f"名前は {NAME_MAX} 字までです（{len(name)} 字）: {name}")
    if priority not in PRIORITIES:
        raise QueueError(f"優先は {'・'.join(PRIORITIES)} のどれかです: {priority}")
    if size not in SIZES:
        raise QueueError(f"規模は {'・'.join(SIZES)} のどれかです: {size}")
    if not source.strip():
        raise QueueError("出どころが空です")
    if not body.strip():
        raise QueueError("中身が空です")
    check_labels(cfg, labels)
    date = date or today()
    os.makedirs(cfg.dir, exist_ok=True)
    pat = _id_re(cfg.prefix)
    n = max([int(m.group(1)) for fn in os.listdir(cfg.dir) if (m := pat.match(fn))] or [0]) + 1
    fields = {"優先": priority, "状態": "未着手", "ラベル": "、".join(labels), "規模": size,
              "出どころ": source.strip(), "登録": date, "対応 Issue": "—"}
    history = f"- {date} 登録" + (f"（{by}）" if by else "")
    while True:
        iid = f"{cfg.prefix}-{n:03d}"
        p = os.path.join(cfg.dir, f"{iid}.md")
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            n += 1
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(render_new(iid, name, fields, body, history))
        with open(p, encoding="utf-8") as fh:
            return parse_item(fh.read(), p)


def update(cfg: Config, iid: str, *, priority: str | None = None, state: str | None = None, size: str | None = None,
           labels: list[str] | None = None, issue: int | None = None, name: str | None = None,
           note: str = "", by: str = "", date: str | None = None) -> Item:
    """項目を変えて経緯に1行足す。知らない項目と節は触らない。"""
    item = find(cfg, iid)
    changes = []
    if priority is not None:
        if priority not in PRIORITIES:
            raise QueueError(f"優先は {'・'.join(PRIORITIES)} のどれかです: {priority}")
        if priority != item.get("優先"):
            set_field(item, "優先", priority)
            changes.append(f"{priority} に")
    if size is not None:
        if size not in SIZES:
            raise QueueError(f"規模は {'・'.join(SIZES)} のどれかです: {size}")
        if size != item.get("規模"):
            set_field(item, "規模", size)
            changes.append(f"規模 {size} に")
    if state is not None:
        if state in DERIVED_STATES:
            raise QueueError(f"{state} は書きません（まとめ Issue のチェックから求めます）。書けるのは {'・'.join(WRITTEN_STATES)}")
        if state not in WRITTEN_STATES:
            raise QueueError(f"状態は {'・'.join(WRITTEN_STATES)} のどれかです: {state}")
        if state == "見送り" and not note.strip():
            raise QueueError("見送りにするときは、理由を --note に書いてください")
        if state != item.get("状態"):
            set_field(item, "状態", state)
            changes.append(f"{state}に")
    if labels is not None:
        check_labels(cfg, labels)
        if labels != item.labels:
            set_field(item, "ラベル", "、".join(labels))
            changes.append(f"ラベル {'、'.join(labels)} に")
    if issue is not None:
        if issue not in item.issues:
            cur = item.get("対応 Issue")
            cur = "" if cur in ("—", "-") else cur
            set_field(item, "対応 Issue", f"{cur}、#{issue}" if cur else f"#{issue}")
            changes.append(f"対応 Issue に #{issue}")
    if name is not None and not name.strip():
        raise QueueError("名前が空です")
    if name is not None and name.strip() != item.name:
        if len(name.strip()) > NAME_MAX:
            raise QueueError(f"名前は {NAME_MAX} 字までです（{len(name.strip())} 字）: {name}")
        idx = next((i for i, ln in enumerate(item.lines) if ln.startswith("# ")), None)
        if idx is None:
            item.lines[:0] = [f"# {item.id} {name.strip()}", ""]
        else:
            item.lines[idx] = f"# {item.id} {name.strip()}"
        item.name = name.strip()
        changes.append("名前を変えた")
    if not changes and not note.strip():
        raise QueueError("変える項目がありません")
    what = "、".join(changes) if changes else ""
    text = "。".join(s for s in (what, note.strip()) if s)
    add_history(item, f"- {date or today()} {text}" + (f"（{by}）" if by else ""))
    save(item)
    return item


# ---- まとめ Issue ----

@dataclass
class Summary:
    number: int
    title: str
    open: bool
    checks: dict[str, bool]               # 番号 → チェックが付いたか


def summary_checks(body: str, prefix: str) -> dict[str, bool]:
    """まとめ Issue の本文のチェックの行（`- [ ] IMP-003 …`）。同じ番号が2行あれば、どれかにチェックがあれば付いた。"""
    pat = re.compile(rf"^\s*(?:[-*+]|[0-9]{{1,9}}[.)])\s+\[([ xX])\]\s+({re.escape(prefix)}-\d+)(?!\d)")
    out: dict[str, bool] = {}
    for ln in (body or "").splitlines():
        m = pat.match(ln)
        if m:
            out[m.group(2)] = out.get(m.group(2), False) or m.group(1) in "xX"
    return out


def run_gh(args: list[str]) -> str | None:
    """`gh` を動かして標準出力。動かせない・失敗したら None（テストではここを差し替える）。"""
    try:
        p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout if p.returncode == 0 else None


def fetch_summaries(prefix: str, repo: str | None = None) -> list[Summary] | None:
    """まとめ Issue の候補（題が「改善:」で始まる）を開いたものも閉じたものも。問い合わせられなければ None。

    ふつうの Issue も混ざる。まとめ Issue だけにするのは is_summary。"""
    args = ["issue", "list", "--state", "all", "--limit", "1000", "--search", "改善 in:title",
            "--json", "number,title,state,body"]
    if repo:
        args += ["--repo", repo]
    out = run_gh(args)
    if out is None:
        return None
    try:
        rows = json.loads(out or "[]")
    except json.JSONDecodeError:
        return None
    got = [Summary(number=int(r["number"]), title=r.get("title", ""), open=str(r.get("state", "")).upper() == "OPEN",
                   checks=summary_checks(r.get("body", ""), prefix))
           for r in rows if SUMMARY_TITLE.match(r.get("title", ""))]
    return sorted(got, key=lambda s: s.number)


def is_summary(s: Summary, items: list[Item]) -> bool:
    """まとめ Issue か: 並んでいる件のどれかの対応 Issue に、その番号がある。

    機能や不具合の Issue を対応 Issue に書き、その Issue の題が「改善:」で、本文のチェックの行に件の番号もあると、
    見分けられない（queue.md は、対応 Issue に機能の Issue を並べることを許している）。"""
    return any(it.id in s.checks and s.number in it.issues for it in items)


@dataclass
class Row:
    item: Item
    state: str
    issues: list[int]                     # 並んでいるまとめ Issue


def resolve(items: list[Item], summaries: list[Summary] | None, labels: list[str] | None = None
            ) -> tuple[list[Row], list[str]]:
    """件ごとの状態と、食い違いの一覧。summaries が None なら問い合わせられなかった。"""
    rows: list[Row] = []
    notes: list[str] = []
    known = {it.id for it in items}
    if summaries is not None:
        real = [s for s in summaries if is_summary(s, items)]
        for s in summaries:
            if s in real:
                continue
            # みなさなかったものが、まとめ Issue の書きまちがいかもしれないときは、黙らずに出す
            here = [iid for iid in s.checks if iid in known]
            lost = [it.id for it in items if s.number in it.issues and not any(r.open and it.id in r.checks for r in real)]
            if here:
                notes.append(f"「改善:」の #{s.number} に {'、'.join(here)} が並んでいるが、並ぶ件のどれの対応 Issue にも "
                             f"#{s.number} がない（まとめ Issue とみなさない。まとめ Issue なら対応 Issue に足す）")
            if lost and (s.open or s.checks):
                notes.append(f"「改善:」の #{s.number} は {'、'.join(lost)} の対応 Issue にあるが、並んでいない"
                             "（まとめ Issue とみなさない。まとめ Issue なら本文に行を足す。ふつうの Issue ならこのままでよい）")
            if s.open:
                notes += [f"「改善:」の #{s.number} の {iid} に当たるファイルがない" for iid in s.checks if iid not in known]
        summaries = real
        opened = [s for s in summaries if s.open]
        if len(opened) > 1:
            notes.append(f"開いたまとめ Issue が {len(opened)} つある（スプリントに1つ）: "
                         + "、".join(f"#{s.number}" for s in opened))
        for s in summaries:
            for iid in s.checks:
                if iid not in known:
                    notes.append(f"まとめ Issue #{s.number} の {iid} に当たるファイルがない")
    for it in items:
        written = it.get("状態")
        if written in DERIVED_STATES:
            notes.append(f"{it.id}: 状態に「{written}」と書いてある（進行中と完了はまとめ Issue から求める）")
        elif written not in WRITTEN_STATES:
            notes.append(f"{it.id}: 状態「{written}」は使えない（{'・'.join(WRITTEN_STATES)}）")
        if it.get("優先") not in PRIORITIES:
            notes.append(f"{it.id}: 優先「{it.get('優先')}」は使えない（{'・'.join(PRIORITIES)}）")
        if labels:
            bad = [lb for lb in it.labels if lb not in labels]
            if bad:
                notes.append(f"{it.id}: 値の表にないラベル {'、'.join(bad)}")
        if summaries is None:
            rows.append(Row(it, written if written == "見送り" else UNKNOWN, []))
            continue
        listed = [s for s in summaries if it.id in s.checks]
        nums = [s.number for s in listed]
        if any(s.checks[it.id] for s in listed):
            state = "完了"
        elif any(s.open for s in listed):
            state = "進行中"
        else:
            state = written
        if state in DERIVED_STATES and written in ("棚上げ", "見送り"):
            notes.append(f"{it.id}: 状態は{written}だが、まとめ Issue " + "、".join(f"#{n}" for n in nums) + " に並んでいる")
        summary_nums = {s.number for s in summaries}
        for n in it.issues:
            if n in summary_nums and n not in nums:
                s = next(x for x in summaries if x.number == n)
                notes.append(f"{it.id}: 対応 Issue に #{n} があるが、{'開いた' if s.open else '閉じた'}まとめ Issue #{n} に並んでいない")
        for n in nums:
            if n not in it.issues:
                notes.append(f"{it.id}: まとめ Issue #{n} に並んでいるが、対応 Issue に #{n} がない")
        rows.append(Row(it, state, nums))
    return rows, notes


def select(rows: list[Row], priorities: list[str] | None = None, states: list[str] | None = None,
           labels: list[str] | None = None) -> list[Row]:
    """絞り込み。状態は、確かめられないときはファイルに書いた状態で当てる。"""
    out = []
    for r in rows:
        if priorities and r.item.get("優先") not in priorities:
            continue
        if states:
            st = r.item.get("状態") if r.state == UNKNOWN else r.state
            if st not in states:
                continue
        if labels and not set(labels) & set(r.item.labels):
            continue
        out.append(r)
    order = {p: i for i, p in enumerate(PRIORITIES)}
    return sorted(out, key=lambda r: (order.get(r.item.get("優先"), len(order)), number(r.item.id)))


def render(rows: list[Row], notes: list[str], reachable: bool) -> str:
    out = []
    if not reachable:
        out.append(f"GitHub に問い合わせられない: 進行中と完了は{UNKNOWN}")
        out.append("")
    if not rows:
        out.append("当たる件はない")
    else:
        out.append("| 番号 | 名前 | 優先 | 状態 | ラベル | 規模 | 対応 Issue |")
        out.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for r in rows:
            it = r.item
            nums = sorted(set(it.issues) | set(r.issues))
            out.append(f"| {it.id} | {it.name} | {it.get('優先')} | {r.state} | {'、'.join(it.labels)} | "
                       f"{it.get('規模')} | {'、'.join(f'#{n}' for n in nums) or '—'} |")
    if notes:
        out += ["", "食い違い:"] + [f"- {n}" for n in notes]
    return "\n".join(out)


# ---- 入口 ----

def _labels_arg(vals: list[str] | None) -> list[str] | None:
    if vals is None:
        return None
    return [x for v in vals for x in split_list(v)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="改善キューの道具（登録・一覧・書き換え）")
    ap.add_argument("--root", help="リポジトリ直下（既定: いまの git の作業ツリーの直下）")
    ap.add_argument("--values", help=f"値の表のファイル（既定: <リポジトリ直下>/{V.PATH}）")
    ap.add_argument("--dir", help="改善キューの置き場（既定: 値の表の「改善キューの置き場」）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a_add = sub.add_parser("add", help="1件を登録する（次の番号を振る）")
    a_add.add_argument("--name", required=True, help=f"名前（{NAME_MAX}字まで）")
    a_add.add_argument("--label", action="append", required=True, help="ラベル（何度でも。「、」で並べてもよい）")
    a_add.add_argument("--priority", required=True, choices=PRIORITIES, help="優先の案")
    a_add.add_argument("--size", required=True, choices=SIZES, help="規模の案")
    a_add.add_argument("--source", required=True, help="出どころ（どのレトロ・レポートか、誰の思いつきか）")
    g = a_add.add_mutually_exclusive_group(required=True)
    g.add_argument("--body", help="中身（困っていることと、改善の案）。\\n は改行")
    g.add_argument("--body-file", help="中身のファイル（- なら標準入力）")
    a_add.add_argument("--by", default="", help="登録した持ち手（経緯に書く）")
    a_add.add_argument("--date", help="登録した日（既定: 今日。M/D）")

    a_list = sub.add_parser("list", help="一覧を表で出す")
    a_list.add_argument("--priority", action="append", choices=PRIORITIES)
    a_list.add_argument("--state", action="append", choices=STATES)
    a_list.add_argument("--label", action="append")
    a_list.add_argument("--repo", help="まとめ Issue のリポジトリ（既定: gh がいまの場所から決める）")

    a_set = sub.add_parser("set", help="項目を変え、経緯に1行足す")
    a_set.add_argument("id")
    a_set.add_argument("--priority", choices=PRIORITIES)
    a_set.add_argument("--state", choices=WRITTEN_STATES)
    a_set.add_argument("--size", choices=SIZES)
    a_set.add_argument("--label", action="append", help="ラベルを置き換える（何度でも）")
    a_set.add_argument("--issue", type=int, help="対応 Issue に足す番号")
    a_set.add_argument("--name")
    a_set.add_argument("--note", default="", help="理由（経緯に書く。見送りには要る）")
    a_set.add_argument("--by", default="")
    a_set.add_argument("--date", help="日（既定: 今日。M/D）")

    a = ap.parse_args(argv)
    try:
        cfg = config(a.root, a.values, a.dir)
        if a.cmd == "add":
            if a.body_file:
                body = sys.stdin.read() if a.body_file == "-" else _read(a.body_file)
            else:
                body = a.body.replace("\\n", "\n")
            it = add(cfg, name=a.name, labels=_labels_arg(a.label), priority=a.priority, size=a.size,
                     source=a.source, body=body, by=a.by, date=a.date)
            print(f"{it.id}\t{it.path}")
        elif a.cmd == "list":
            items = load_all(cfg)
            sums = fetch_summaries(cfg.prefix, a.repo)
            rows, notes = resolve(items, sums, cfg.labels)
            print(render(select(rows, a.priority, a.state, _labels_arg(a.label)), notes, sums is not None))
        else:
            it = update(cfg, a.id, priority=a.priority, state=a.state, size=a.size, labels=_labels_arg(a.label),
                        issue=a.issue, name=a.name, note=a.note, by=a.by, date=a.date)
            print(f"{it.id}\t{it.path}")
    except QueueError as e:
        print(f"improve.py: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
