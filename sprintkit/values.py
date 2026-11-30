#!/usr/bin/env python3
r"""sprintkit の値の表（`.claude/sprintkit.md`）を読む。標準ライブラリだけ。

sprintkit は teamkit がなくても動くので、teamkit の値の表（`.claude/teamkit.md`）と部品には頼らず、自分の値の表を読む。
読み方は teamkit の値の表と同じ:

- 見出しの行の1列目が「項目」の表だけを読む。1列目が項目、2列目が値（3列目からは説明で、読まない）
- 値はコードの書き方（`…`）で囲む。いくつもあるときは「、」で並べる（`a`、`b`）。コードの外の文と、全角の括弧（…）の中は説明
- 値の中の「|」は「\|」と書く
- コードの書き方がひとつもないセルは、セルの文をそのまま1つの値とする
- 空のセルと「—」は、値がない

    python3 sprintkit/values.py                       # 全部の項目と値。値の表か必須の項目（REQUIRED）がなければ、終了コード 1
    python3 sprintkit/values.py 改善キューの置き場    # その項目の値（1行に1つ）。ないときは何も出さず終了コード 1
    python3 sprintkit/values.py 改善キューの置き場 --root <リポジトリ直下>
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

PATH = ".claude/sprintkit.md"

# 道具が名前で読む項目（名前を変えるときは、ここと値の表のひな形を合わせる）
ROADMAP = "ロードマップ"
JOURNEY = "開発記録"
REPORTS = "スプリントレポート"
QUEUE_DIR = "改善キューの置き場"
QUEUE_PREFIX = "改善キューの番号の頭"
QUEUE_LABELS = "改善キューのラベル"
KEYS = (ROADMAP, JOURNEY, REPORTS, QUEUE_DIR, QUEUE_PREFIX, QUEUE_LABELS)
REQUIRED = (QUEUE_DIR, QUEUE_PREFIX)        # ないと改善キューの道具が動かない項目（ほかは「—」でもよい）

_CODE = re.compile(r"`([^`]+)`")
_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _cells(line: str) -> list[str]:
    """表の行のセル。「\\|」はセルの中の「|」。"""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", s)]


def _drop_notes(cell: str) -> str:
    """全角の括弧（…）の中（説明）を外す。入れ子も外側ごと。コードの書き方の中の括弧は残す。"""
    out, depth, code = [], 0, False
    for ch in cell:
        if ch == "`" and depth == 0:
            code = not code
        if not code and ch == "（":
            depth += 1
            continue
        if not code and ch == "）" and depth:
            depth -= 1
            continue
        if depth == 0:
            out.append(ch)
    return "".join(out)


def parse(md: str) -> dict[str, str]:
    """項目 → 値のセル（生の文字）。見出しの1列目が「項目」の表だけを読む。表の外の行とコードブロックの中は読まない。
    同じ項目は最初のもの。新しい表は「見出しの行のすぐ下に区切りの行」で始まり、区切りの行がない表の行は前の表の続き。"""
    out: dict[str, str] = {}
    lines = md.splitlines()
    fence = False
    inside = False
    skip = -1
    for i, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        if fence or not line.lstrip().startswith("|") or i == skip:
            continue
        cells = _cells(line)
        if i + 1 < len(lines) and _SEP.match(lines[i + 1]):
            inside = bool(cells) and cells[0].strip("* ") == "項目"
            skip = i + 1
            continue
        if not inside or len(cells) < 2:
            continue
        key, val = cells[0].strip("* "), cells[1]
        if not key or re.fullmatch(r":?-{2,}:?", key):
            continue
        out.setdefault(key, val)
    return out


def items(cell: str | None) -> list[str]:
    """セルの値の並び。コードの書き方があればその中身、なければセルの文1つ。空と「—」は []。"""
    if cell is None:
        return []
    bare = _drop_notes(cell)
    codes = _CODE.findall(bare)
    if codes:
        return [c.strip() for c in codes if c.strip()]
    if bare.strip() in ("", "—", "-"):
        return []
    return [cell.strip()]


def _git(args: list[str], cwd: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def repo_root(start: str = ".") -> str:
    """値の表を探すリポジトリ直下（git の作業ツリーの直下。git の外なら start）。"""
    return _git(["rev-parse", "--show-toplevel"], start) or os.path.abspath(start)


def main_root(start: str = ".") -> str:
    """worktree をいくつ作っても1つに決まる直下（もとの作業ツリーの直下）。git の外なら start。
    改善キューのような git の外の置き場は、どの worktree から登録しても同じ所に置くため、ここから辿る。"""
    common = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], start)
    if common and os.path.basename(common.rstrip("/")) == ".git":
        return os.path.dirname(common.rstrip("/"))
    return repo_root(start)


def load(root: str | None = None, path: str | None = None) -> dict[str, list[str]]:
    """値の表を読んで、項目 → 値の並び。値の表がなければ空。"""
    p = path or os.path.join(root or repo_root(), PATH)
    try:
        with open(p, encoding="utf-8") as fh:
            md = fh.read()
    except OSError:
        return {}
    return {k: items(v) for k, v in parse(md).items() if items(v)}


def first(values: dict[str, list[str]], key: str, default: str | None = None) -> str | None:
    """その項目の最初の値（なければ default）。"""
    got = values.get(key) or []
    return got[0] if got else default


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="sprintkit の値の表（.claude/sprintkit.md）を読む")
    ap.add_argument("key", nargs="?", help="項目（なければ全部）")
    ap.add_argument("--root", help="リポジトリ直下（既定: いまの git の作業ツリーの直下）")
    ap.add_argument("--file", help=f"値の表のファイル（既定: <リポジトリ直下>/{PATH}）")
    a = ap.parse_args(argv)
    values = load(a.root, a.file)
    if a.key:
        got = values.get(a.key) or []
        for v in got:
            print(v)
        return 0 if got else 1
    for k, vs in values.items():
        print(f"{k}: {'、'.join(vs)}")
    missing = [k for k in REQUIRED if not values.get(k)]
    if missing:
        where = a.file or os.path.join(a.root or repo_root(), PATH)
        what = f"に {'・'.join(f'「{k}」' for k in missing)} がありません" if os.path.isfile(where) else "がありません"
        print(f"values.py: 値の表 {where} {what}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
