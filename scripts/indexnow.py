#!/usr/bin/env python3
"""
indexnow.py — 公開・更新した記事の URL を IndexNow に知らせる(GT の scripts/indexnow.py と同じ作り。2026-12-16)

Google は IndexNow に対応していないが、Bing・Yandex・Seznam・Naver が対応しており、
Bing の索引は ChatGPT の検索・Copilot・DuckDuckGo にも使われる。サイトマップの巡回を待つより早く載る。

    python scripts/indexnow.py             # 直近2日に公開・更新した記事(既定)
    python scripts/indexnow.py --all       # 全部の記事
    python scripts/indexnow.py --dry-run   # 送らずに対象だけ出す

鍵は .indexnow-key。build.py が public/<鍵>.txt として出し、IndexNow 側がそれを読んで持ち主を確かめる。
通知に失敗しても公開は止めない。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--days", type=int, default=2)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    kf = ROOT / ".indexnow-key"
    if not kf.exists():
        print("! .indexnow-key が無いので知らせない")
        return 0
    key = kf.read_text(encoding="ascii").strip()
    base = yaml.safe_load((ROOT / "config" / "site.yaml").read_text(encoding="utf-8"))["site"]["base_url"].rstrip("/")
    host = base.split("//", 1)[1]
    cutoff = (datetime.now(JST) - timedelta(days=a.days)).strftime("%Y-%m-%d")

    urls = []
    for f in sorted((ROOT / "content" / "p").glob("*.md")):
        m = re.match(r"^---\n(.*?)\n---\n", f.read_text(encoding="utf-8").replace("\r\n", "\n"), re.S)
        if not m:
            continue
        fm = yaml.safe_load(m.group(1))
        # checked(週1の点検で日付だけ進む)は見ない。中身が変わった日(date・modified)だけ
        last = max(str(fm.get("date", "")), str(fm.get("modified") or ""))
        if a.all or last >= cutoff:
            urls.append(f"{base}/p/{fm['slug']}/")
    if not urls:
        print("■ 知らせる記事なし")
        return 0
    urls = [f"{base}/", f"{base}/llms.txt"] + urls
    print(f"■ 対象 {len(urls)} 件")
    for u in urls:
        print("   ", u)
    if a.dry_run:
        return 0

    body = json.dumps({"host": host, "key": key, "keyLocation": f"{base}/{key}.txt", "urlList": urls}).encode()
    req = urllib.request.Request("https://api.indexnow.org/indexnow", data=body, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:
        print(f"! 送れなかった: {e}")
        return 0
    why = {400: "送った形が不正", 403: "鍵を確かめられない", 422: "URL とホストが合わない", 429: "送りすぎ"}.get(code, "")
    print(f"■ IndexNow: HTTP {code} {'(受け付けた)' if code in (200, 202) else why}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
