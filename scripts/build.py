"""Wearable Mania を組み立てる。

    python scripts/build.py           # public/ を作り直す
    python scripts/build.py --serve   # http://localhost:8792 で確かめる

content/p/*.md(1記事1製品) + config/site.yaml → public/
「日本で使える？」の欄・仕様表・買うボタン・代わり・出典は front matter から作る。
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import shutil
import sys
import urllib.parse
from pathlib import Path

import markdown
import yaml

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "public"
CFG = yaml.safe_load((ROOT / "config" / "site.yaml").read_text(encoding="utf-8"))
SITE = CFG["site"]


# 紹介リンク(rel に sponsored が付いた a)が押されたら、ページ・ストア・置き場所・商品を送る(2026-12-05〜 本人「入れる」)。
# もしもの報告はサイト別までで、どのページのどの商品かが分からないため。GT の click_beacon と同じ作りで、
# 受け口は x-poster の関数 gtClick(Origin でサイトを見分け、Firestore の siteClicks・siteClickDays に数える)。
# 商品はリンク先の URL から取る(Amazon の探す言葉 k=・/dp/ の番号・楽天の探す言葉や商品ページ・Yahoo の p=)。
# リンクの href は書き換えない(Amazon の規約で転送・偽装リンクを避ける)。site.yaml の click_beacon_url が空なら何も出さない。
CLICK_BEACON_JS = r"""<script>(function(){var U=__URL__;
function key(h){var u=h,i=h.search(/(url|a8ejpredirect)=http/);if(i>=0)u=h.slice(h.indexOf('http',i));
for(var n=0;n<2;n++){try{u=decodeURIComponent(u)}catch(x){}}var m;
if(m=u.match(/[?&]k=([^&#]+)/))return m[1].replace(/\+/g,' ');if(m=u.match(/\/dp\/([A-Z0-9]{10})/))return m[1];
if(m=u.match(/search\/mall\/([^\/?#]+)/))return m[1].replace(/\+/g,' ');if(m=u.match(/[?&]p=([^&#]+)/))return m[1].replace(/\+/g,' ');
if(m=u.match(/item\.rakuten\.co\.jp\/([^?#]+)/))return m[1];return u.replace(/^https?:\/\//,'').split(/[?#]/)[0];}
function f(e){var a=e.target.closest&&e.target.closest('a[rel~="sponsored"]');if(!a||!navigator.sendBeacon)return;
var h=a.href,d=h;try{d=decodeURIComponent(h)}catch(x){}
var st=/amazon\./.test(d)?'amazon':/rakuten\./.test(d)?'rakuten':/yahoo\./.test(d)?'yahoo':'other';
var wh=a.getAttribute('data-where')||'body';
try{navigator.sendBeacon(U,JSON.stringify({p:location.pathname,s:st,w:String(wh).toLowerCase().replace(/[^a-z0-9-]/g,'-').slice(0,24),i:key(h).slice(0,120)}))}catch(x){}}
document.addEventListener('click',f,true);document.addEventListener('auxclick',function(e){if(e.button===1)f(e)},true);
})();</script>"""


def click_beacon() -> str:
    url = str(SITE.get("click_beacon_url") or "").strip()
    return CLICK_BEACON_JS.replace("__URL__", json.dumps(url)) if url else ""
PARTS = CFG["parts"]
PART = {p["slug"]: p for p in PARTS}
STATUS = CFG["status"]
BASE = SITE["base_url"].rstrip("/")


def absurl(u: str) -> str:
    """サイトの中に置いた画像(/img/...)は、共有用・構造化データ用に完全な URL にする"""
    return BASE + u if u.startswith("/") else u
E = html.escape

JP_ROWS = [("giteki", "技適"), ("buy", "国内で買えるか"), ("app", "アプリ"),
           ("health", "健康の機能"), ("pay", "決済"), ("lang", "言語")]
MARK = {"ok": "○", "q": "△", "ng": "×", "none": "－"}
GITEKI_BADGE = {"ok": ("ok", "技適あり"), "q": ("q", "技適 未確認"), "none": ("none", "技適の対象外")}
STORES = [
    ("rakuten", "楽天で見る", "https://search.rakuten.co.jp/search/mall/{q}/"),
    ("amazon", "Amazon で見る", "https://www.amazon.co.jp/s?k={q}"),
    ("yahoo", "Yahoo!ショッピングで見る", "https://shopping.yahoo.co.jp/search?p={q}"),
]

# 線の絵(部位)。24x24
ICON = {
    "wrist": '<rect x="7" y="6" width="10" height="12" rx="3"/><path d="M9 6V2h6v4M9 18v4h6v-4M12 10v2.5l1.5 1"/>',
    "finger": '<circle cx="12" cy="14" r="6"/><path d="M9.5 6.5 12 3l2.5 3.5"/>',
    "face": '<circle cx="7" cy="13" r="3.5"/><circle cx="17" cy="13" r="3.5"/><path d="M10.5 13h3M3.5 13 2 9M20.5 13 22 9"/>',
    "ear": '<path d="M4 14v-2a8 8 0 0 1 16 0v2"/><rect x="3" y="14" width="4" height="6" rx="1.5"/><rect x="17" y="14" width="4" height="6" rx="1.5"/>',
    "neck": '<path d="M6 3c0 6 3 9 6 9s6-3 6-9"/><circle cx="12" cy="16" r="3"/>',
    "body": '<path d="M3 17h13l5 2v2H3zM3 17V9l5 1 3 4"/>',
    "weird": '<path d="M12 3v4M12 17v4M3 12h4M17 12h4"/><circle cx="12" cy="12" r="4"/>',
}
# 6項目の色(○△× と 機能なし)。カードの線と札で使う
JUDGE = {"ok": "使える", "q": "未確認", "ng": "使えない", "none": "機能なし"}
SHORT = {"giteki": "技適", "buy": "国内販売", "app": "アプリ", "health": "健康", "pay": "決済", "lang": "言語"}

# 書体は太さをまとめた形(400..900)で読むと CSS が軽い。media="print" で読み始め、届いたら効かせるので、最初の表示を待たせない(2026-12-28)
FONT_CSS = ("https://fonts.googleapis.com/css2?family=Noto+Sans+JP:wght@400..900&family=Lexend:wght@200..800"
            "&family=JetBrains+Mono:wght@500&display=swap")
FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
         f'<link href="{html.escape(FONT_CSS)}" rel="stylesheet" media="print" onload="this.media=\'all\'">'
         f'<noscript><link href="{html.escape(FONT_CSS)}" rel="stylesheet"></noscript>')


def fail(msg: str) -> None:
    sys.stderr.reconfigure(encoding="utf-8")
    print(f"NG: {msg}", file=sys.stderr)
    sys.exit(1)


def figures(body: str) -> str:
    """本文の写真 ![説明](URL "出典") を、説明と出典つきの枠にする。写真はメーカー公式の画像だけ(ホットリンク)。"""
    def one(m: re.Match) -> str:
        tag = m.group(1)
        alt = re.search(r'alt="([^"]*)"', tag)
        src = re.search(r'src="([^"]*)"', tag)
        title = re.search(r'title="([^"]*)"', tag)
        if not src:
            return m.group(0)
        cap = alt.group(1) if alt else ""
        cr = f'<span class="fcredit">画像: {title.group(1)}</span>' if title else ""
        url, _, frag = src.group(1).partition("#crop=")
        if frag:  # ![説明](URL#crop=左,上,右,下,画像の幅 "出典") → その範囲だけを見せる(画像は加工しない)
            c = [int(v) for v in frag.split(",")]
            img = (f'<div class="cropbox" style="aspect-ratio:{c[2] - c[0]}/{c[3] - c[1]}"><img src="{url}" alt="{cap}"'
                   f'{crop_style(c)} loading="lazy" referrerpolicy="no-referrer"></div>')
        else:
            img = f'<img src="{url}" alt="{cap}" loading="lazy" referrerpolicy="no-referrer">'
        return f'<figure class="shot">{img}<figcaption>{cap}{cr}</figcaption></figure>'
    return re.sub(r"<p>(<img [^>]+>)</p>", one, body)


def scroll_tables(body: str) -> str:
    """列の多い比べ表は、ページごと横に動かさず、表の中だけを横に送れるようにする(スマホ、2026-12-28)"""
    return body.replace("<table>", '<div class="tw" tabindex="0" role="region" aria-label="比べ表"><table>').replace("</table>", "</table></div>")


def card_src(u: str) -> str:
    """一覧のカードは小さいので、幅を選べる公式の画像(?width=1200)は小さいほうを出す"""
    return re.sub(r"([?&]width=)1[0-9]{3}\b", r"\g<1>700", u)


def load_posts() -> list[dict]:
    posts = []
    for f in sorted((ROOT / "content" / "p").glob("*.md")):
        txt = f.read_text(encoding="utf-8").replace("\r\n", "\n")
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", txt, re.S)
        if not m:
            fail(f"{f.name}: front matter がない")
        fm = yaml.safe_load(m.group(1))
        for k in ("title", "slug", "date", "part", "summary", "status", "get", "jp", "sources"):
            if not fm.get(k):
                fail(f"{f.name}: {k} がない")
        if fm["part"] not in PART:
            fail(f"{f.name}: part {fm['part']} は site.yaml に無い")
        if fm["status"] not in STATUS:
            fail(f"{f.name}: status {fm['status']} は site.yaml に無い")
        for k in ("giteki", "buy", "app", "lang"):
            if k not in fm["jp"]:
                fail(f"{f.name}: jp.{k} がない")
        for k, _ in JP_ROWS:
            v = fm["jp"].get(k)
            if v and v.get("mark") not in MARK:
                fail(f"{f.name}: jp.{k}.mark は ok/q/ng/none のどれか")
        if fm["jp"]["giteki"]["mark"] == "ng":
            fail(f"{f.name}: 技適は ng にしない(見つからなければ q)")
        if re.search(r"[!！]", (fm["title"] + m.group(2)).replace("Yahoo!", "").replace("![", "[")):
            fail(f"{f.name}: 感嘆符を使っている")
        fm["date"] = str(fm["date"])
        fm["modified"] = str(fm.get("modified") or fm["date"])
        # checked: 週1の点検(wearable-availability-check)で販売・技適を確かめ直した日。変化が無ければ modified は動かさず、ここだけ進める
        fm["checked"] = str(fm.get("checked") or fm["modified"])
        fm["body_html"] = scroll_tables(figures(markdown.markdown(m.group(2), extensions=["tables"])))
        posts.append(fm)
    slugs = [p["slug"] for p in posts]
    if len(slugs) != len(set(slugs)):
        fail("slug が重なっている")
    posts.sort(key=lambda p: (p["date"], p["slug"]), reverse=True)
    return posts


def store_url(key: str, q: str) -> str:
    tpl = next(t for k, _, t in STORES if k == key)
    url = tpl.format(q=urllib.parse.quote(q))
    aff = (CFG.get("affiliate") or {}).get(key) or ""
    return aff.format(url=urllib.parse.quote(url, safe="")) if aff else url


def has_aff() -> bool:
    return any((CFG.get("affiliate") or {}).values())


def buy_buttons(q: str) -> str:
    rel = ' rel="sponsored noopener"' if has_aff() else ' rel="noopener"'
    return '<div class="buy">' + "".join(
        f'<a href="{E(store_url(k, q))}" target="_blank"{rel} data-store="{k}">{E(label)}</a>' for k, label, _ in STORES
    ) + "</div>"


def badges(p: dict) -> str:
    out = []
    g = p["jp"]["giteki"]["mark"]
    cls, label = GITEKI_BADGE[g]
    out.append(f'<span class="b {cls}">{label}</span>')
    if p["status"] == "japan":
        out.append('<span class="b buy">国内で買える</span>')
    else:
        out.append(f'<span class="b q">{E(STATUS[p["status"]])}</span>')
    return '<div class="badges">' + "".join(out) + "</div>"


def page(title: str, body: str, *, desc: str, path: str, og_image: str = "", jsonld: dict | list | None = None, og_type="website", noindex: bool = False) -> str:
    url = BASE + path
    full = f"{SITE['title']} | {SITE['title_ja']}" if title == SITE["title"] else f"{title} | {SITE['title']}"
    ga = ""
    if SITE.get("analytics_id"):
        gid = SITE["analytics_id"]
        ga = (f'<script async src="https://www.googletagmanager.com/gtag/js?id={gid}"></script>'
              f"<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments)}}gtag('js',new Date());gtag('config','{gid}');"
              "document.addEventListener('click',e=>{const a=e.target.closest('[data-store]');if(a)gtag('event','buy_click',{store:a.dataset.store,page:location.pathname})});</script>")
    ld = "".join(f'<script type="application/ld+json">{json.dumps(j, ensure_ascii=False)}</script>'
                 for j in (jsonld if isinstance(jsonld, list) else [jsonld] if jsonld else []))
    og_image = og_image or f"{BASE}/ogp-1200x630.png"  # 写真の無いページは共有用の画像(make_brand_images.py)
    og = f'<meta property="og:image" content="{E(og_image)}"><meta name="twitter:card" content="summary_large_image">'
    # 記事の無い部位のページなど、中身の薄いページは検索に出さない(リンクはたどってよい)
    if noindex:
        og += '<meta name="robots" content="noindex,follow">'
    # Search Console の所有権の確認(HTML タグの方式)。site.yaml に content の値だけを入れる
    if SITE.get("search_console_verification"):
        og += f'<meta name="google-site-verification" content="{E(SITE["search_console_verification"])}">'
    year = dt.date.today().year
    years = f"{SITE['copyright_from']}" if year == SITE["copyright_from"] else f"{SITE['copyright_from']}–{year}"
    return f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(full)}</title><meta name="description" content="{E(desc)}"><link rel="canonical" href="{E(url)}">
<meta property="og:title" content="{E(full)}"><meta property="og:description" content="{E(desc)}"><meta property="og:url" content="{E(url)}">
<meta property="og:type" content="{og_type}"><meta property="og:site_name" content="{E(SITE['title'])}">{og}
<link rel="icon" href="/favicon.ico" sizes="any"><link rel="icon" href="/favicon-192.png" type="image/png" sizes="192x192"><link rel="apple-touch-icon" href="/apple-touch-icon.png"><link rel="alternate" type="application/rss+xml" href="/feed.xml">
{FONTS}<link rel="stylesheet" href="/wear.css">{ga}{ld}</head><body>
<div class="aur" aria-hidden="true"><i></i><i></i><i></i></div>
{header(path)}
<main class="wrap">{body}</main>
<footer class="site"><div class="wrap">
<p><a href="/about/">このサイトの確かめ方</a><a href="/privacy/">プライバシーと広告</a><a href="https://gadgetterminal.com/">Gadget Terminal</a><a href="https://charge.gadgetterminal.com/">充電沼</a></p>
<p>© {years} {E(SITE['author'])}</p></div></footer>
{CLIP_JS}
{click_beacon()}
</body></html>"""


def header(path: str) -> str:
    cur = path.strip("/").split("/")
    on = cur[1] if len(cur) > 1 and cur[0] == "part" else ("" if path == "/" else None)
    nav = f'<a class="{"on" if on == "" else ""}" href="/">ぜんぶ</a>' + "".join(
        f'<a class="{"on" if on == p["slug"] else ""}" href="/part/{p["slug"]}/">{E(p["name"])}</a>' for p in PARTS)
    return (f'<header class="site"><div class="wrap hd"><a class="logo" href="/"><img class="mark" src="/logo-mark.png" alt="" width="61" height="22">'
            f'{E(SITE["title"])}<small>{E(SITE["title_ja"])}</small></a><nav>{nav}</nav></div></header>')


# 動く映像(メーカー公式 YouTube の3秒・音なし。GT と同じ決まり、2026-11-19 本人「GT のように動く画像に」)。
# 画面に入ったときだけ読み込んで再生し、外れたら止める。動きを減らす設定の人には止めた絵だけ出す
CLIP_JS = """<script>(function(){var vs=document.querySelectorAll('video[data-clip]');if(!vs.length)return;
var calm=window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches;if(calm)return;
function load(v){if(!v.src){v.src=v.dataset.clip;}}
if(!('IntersectionObserver' in window)){vs.forEach(function(v){load(v);v.play();});return;}
var io=new IntersectionObserver(function(es){es.forEach(function(e){var v=e.target;
if(e.isIntersecting){load(v);var r=v.play();if(r&&r.catch)r.catch(function(){});}else{v.pause();}});},{rootMargin:'200px 0px'});
vs.forEach(function(v){io.observe(v);});})();</script>"""


def clip_tag(p: dict, cls: str = "") -> str:
    c = p["clip"]
    return (f'<video class="clip {cls}" muted loop playsinline preload="none" poster="/clips/{E(c["poster"])}" '
            f'data-clip="/clips/{E(c["file"])}" aria-label="{E(p.get("model") or p["title"])}"></video>')


def meter(p: dict) -> str:
    return '<div class="meter" aria-hidden="true">' + "".join(
        f'<i class="{(p["jp"].get(k) or {}).get("mark", "none")}"></i>' for k, _ in JP_ROWS) + "</div>"


CELL = {"giteki": "技適", "buy": "販売", "app": "アプリ", "health": "健康", "pay": "決済", "lang": "言語"}


def cells(p: dict) -> str:
    """一覧のカードの「日本で使える？」。3列×2行のバッジに、色の点と項目名を出す(本人が3案から B を選び、バッジにした)
    (2026-11-26 本人「色の線だけだと初見の人は意味がわからない」)"""
    out = []
    for k, _ in JP_ROWS:
        mk = (p["jp"].get(k) or {}).get("mark", "none")
        out.append(f'<span class="cl {mk}" title="{CELL[k]}: {JUDGE[mk]}">{CELL[k]}</span>')
    return '<div class="cells" aria-label="日本で使える？">' + "".join(out) + "</div>"


def chips(p: dict) -> str:
    out = []
    for k, _ in JP_ROWS:
        mk = (p["jp"].get(k) or {}).get("mark", "none")
        out.append(f'<span class="chip {mk}">{SHORT[k]} {JUDGE[mk]}</span>')
    return '<div class="chips">' + "".join(out) + "</div>"


def focus(p: dict) -> str:
    """thumbnail_crop: [左, 上, 右, 下, 画像の幅](px)があれば、公式の画像のその範囲だけを枠いっぱいに見せる。
    画像は加工せず、表示の位置と大きさだけを変える(枠を container にして cqw/cqh で計算する)"""
    c = p.get("thumbnail_crop")
    if not c:
        return ""
    return crop_style(c)


def crop_style(c: list) -> str:
    x0, y0, x1, y1, w = c
    return f' class="crop" style="--x0:{x0};--y0:{y0};--cw:{x1 - x0};--ch:{y1 - y0};--w:{w}"'


def crop_box(p: dict) -> str:
    """記事の頭の枠の縦横比を、切り出す範囲の縦横比に合わせる"""
    c = p.get("thumbnail_crop")
    return f' class="cropbox" style="aspect-ratio:{c[2] - c[0]}/{c[3] - c[1]}"' if c else ""


def alt_image(a: dict) -> str:
    """代わりの製品の画像(メーカー公式の画像をホットリンク)。image_credit に出典"""
    if not a.get("image"):
        return ""
    c = a.get("image_crop")  # [左, 上, 右, 下, 画像の幅]。製品が小さく写っているときにその範囲だけを見せる
    img = f'<img src="{E(a["image"])}" alt="{E(a["name"])}"{crop_style(c) if c else ""} loading="lazy" referrerpolicy="no-referrer">'
    if c:
        img = f'<div class="cropbox">{img}</div>'
    return (f'<div class="aim">{img}'
            f'<span>{E(a.get("image_credit", ""))}</span></div>')


def card(p: dict, feat: bool = False) -> str:
    img = (f'<img src="{E(card_src(p["thumbnail"]))}" alt="{E(p.get("model") or p["title"])}"{focus(p)}{"" if feat else " loading=\"lazy\""} referrerpolicy="no-referrer">'
           if p.get("thumbnail") else f'<svg class="noimg" viewBox="0 0 24 24">{ICON.get(p["part"], "")}</svg>')
    if feat and p.get("thumbnail"):
        # 一番大きいカードは縦に長いので、切り出すと拡大されすぎる。写真全体を収め、余りは同じ写真をぼかして敷く
        src = E(p["thumbnail"])
        img = (f'<img class="bg" src="{src}" alt="" aria-hidden="true" referrerpolicy="no-referrer">'
               f'<img class="whole" src="{src}" alt="{E(p.get("model") or p["title"])}" referrerpolicy="no-referrer">')
    if feat and p.get("clip"):
        img = clip_tag(p) + f'<span class="vcredit">映像: {E(p["clip"]["credit"])}</span>'
    st = "japan" if p["status"] == "japan" else "away"
    # 小さいカードには6項目の札を出さない(2026-11-28 本人 A案。答えは右上の札1つで足り、詳しくは記事の JAPAN CHECK)
    judge = chips(p) if feat else ""
    tag = "h2" if feat else "h3"
    return (f'<a class="card{" feat" if feat else ""}" href="/p/{p["slug"]}/">' + ('<span class="new">NEW</span>' if feat and not p.get("pinned") else "") +
            f'<div class="im">{img}</div><div class="tx"><div class="top"><span class="mono">{E(PART[p["part"]]["name"])} · {p["date"][5:].replace("-", ".")}</span>'
            f'<span class="st {st}">{E(STATUS[p["status"]])}</span></div><{tag}>{E(p["title"])}</{tag}>{judge}</div></a>')


def home_order(posts: list[dict]) -> list[dict]:
    """トップの先頭(一番大きいカード)に出す記事を決める。ほかは新しい順のまま。
    1. 動く映像(clip)のある記事のうち、いちばん新しい物(2026-11-22 本人「動画の動きがある新作は1つ目に出してよい」)
    2. 映像のある記事が無ければ site.yaml の feature
    3. それも無ければ最新の1本"""
    clips = [p for p in posts if p.get("clip")]
    pin = clips[0]["slug"] if clips else (SITE.get("feature") or "")
    first = [dict(p, pinned=True) for p in posts if p["slug"] == pin and p is not posts[0]]  # 最新でなければ NEW の札を出さない
    if not first:
        return posts
    return first + [p for p in posts if p["slug"] != pin]


def grid(posts: list[dict], feature_first: bool = False) -> str:
    if not posts:
        return '<p class="empty">まだ記事がありません。</p>'
    return '<div class="grid">' + "".join(card(p, feature_first and i == 0) for i, p in enumerate(posts)) + "</div>"


def parts_links() -> str:
    return '<div class="parts">' + "".join(
        f'<a href="/part/{p["slug"]}/"><svg viewBox="0 0 24 24">{ICON.get(p["slug"], "")}</svg>{E(p["name"])}' + (f'<span>{E(p["sub"])}</span>' if p["sub"] else "") + "</a>"
        for p in PARTS) + "</div>"


def product_name(p: dict) -> str:
    mk, md = p.get("maker", ""), p.get("model", "")
    return md if mk.lower() in md.lower() else f"{mk} {md}".strip() or p["title"]


# JAPAN CHECK の6項目を、AI 検索と検索エンジンが読める Q&A にする。ページの表と同じ文だけを使う
JP_QUESTIONS = {"giteki": "{n}は技適を取っている？", "buy": "{n}は日本で買える？", "app": "{n}のアプリは日本で使える？",
                "health": "{n}の健康の機能は日本で使える？", "pay": "{n}の決済は日本で使える？", "lang": "{n}は日本語に対応している？"}


def faq_ld(p: dict) -> dict:
    n = product_name(p)
    qa = []
    for k, _ in JP_ROWS:
        v = p["jp"].get(k)
        if not v or not v.get("text"):
            continue
        qa.append({"@type": "Question", "name": JP_QUESTIONS[k].format(n=n),
                   "acceptedAnswer": {"@type": "Answer", "text": f'{JUDGE[v["mark"]]}。{v["text"]}'}})
    if p["jp"].get("verdict"):
        qa.append({"@type": "Question", "name": f"{n}は日本で使える？",
                   "acceptedAnswer": {"@type": "Answer", "text": p["jp"]["verdict"]}})
    return {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": qa}


def build_llms(posts: list[dict]) -> str:
    """AI 向けのサイト案内(llmstxt.org の形)。人が読むページと同じ事実だけを並べる(2026-12-16)"""
    out = [f"# {SITE['title']}({SITE['title_ja']})", "", f"> {SITE['description']}", "",
           "1記事で1製品を扱います。どの記事にも「JAPAN CHECK」の欄があり、技適(総務省の技術基準適合証明等を受けた機器の検索で確かめる)・"
           "国内で買えるか・アプリ・健康の機能・決済・言語の6項目に答えています。数字はメーカー公式と出典の記事にある物だけで、実機は使っていません。"
           f"販売と技適は毎週確かめ直し、確かめた日を各記事に書いています。確かめ方は {BASE}/about/ にあります。", ""]
    for pt in PARTS:
        sub = [p for p in posts if p["part"] == pt["slug"]]
        if not sub:
            continue
        out += [f"## {pt['name']}" + (f"({pt['sub']})" if pt["sub"] else ""), ""]
        for p in sub:
            line = f"- [{p['title']}]({BASE}/p/{p['slug']}/): {p['summary'].rstrip('。')}。販売: {STATUS[p['status']]}。"
            if p["jp"].get("verdict"):
                line += f"日本で: {p['jp']['verdict'].rstrip('。')}。"
            out.append(line + f"(確かめた日 {max(p['checked'], p['modified'])})")
        out.append("")
    out += ["## このサイトについて", "", f"- [このサイトの確かめ方]({BASE}/about/)", f"- [プライバシーと広告]({BASE}/privacy/)", ""]
    return "\n".join(out)


def article(p: dict) -> str:
    part = PART[p["part"]]
    hero = ""
    if p.get("clip"):
        c = p["clip"]
        hero = (f'<div class="hero has-clip">{clip_tag(p)}</div>'
                f'<div class="credit">映像: <a href="{E(c["source"])}" target="_blank" rel="nofollow noopener">{E(c["credit"])}</a></div>')
    elif p.get("thumbnail"):
        hero = (f'<div class="hero"><div{crop_box(p)}><img src="{E(p["thumbnail"])}" alt="{E(p.get("model") or p["title"])}"{focus(p)} referrerpolicy="no-referrer"></div></div>'
                f'<div class="credit">画像: {E(p.get("thumbnail_credit", ""))}</div>')
    # 一覧のカードのバッジと同じ6項目を同じ順で出す。書いていない項目(健康・決済)は「機能なし」の行にする
    # (2026-11-28 本人「カードは6つなのに記事には4つしか出てない」)
    NO_FEATURE = {"health": "この製品には健康の機能が無い", "pay": "この製品には決済の機能が無い"}
    def jp_row(k: str, label: str) -> str:
        v = p["jp"].get(k) or {"mark": "none", "text": NO_FEATURE.get(k, "")}
        return f'<tr><td>{label}</td><td><span class="mk {v["mark"]}">{JUDGE[v["mark"]]}</span>{E(str(v["text"]))}</td></tr>'
    rows = "".join(jp_row(k, label) for k, label in JP_ROWS)
    verdict = f'<div class="verdict">結論: {E(p["jp"]["verdict"])}</div>' if p["jp"].get("verdict") else ""
    jp = (f'<div class="jp" id="jp"><div class="jp-h"><div><b class="jc">JAPAN CHECK</b><small>日本で使うときの6項目(技適・販売・アプリ・健康・決済・言語)</small></div><span class="mono">{max(p["checked"], p["modified"]).replace("-", ".")} 時点</span></div>'
          f'<table>{rows}</table>{verdict}</div>')
    # 頭は「手に入れ方」(get:)の1行だけにして、JAPAN CHECK の欄は本文のあとへ下げる
    # (2026-11-28 本人「冒頭でいきなり買えないと書いてあると読者はどう思うか」。Orrorin で試し、同じ日に全記事へ)
    get, top_jp, after_jp = "", jp, ""
    if p.get("get"):
        to_buy = '<a href="#buy">買えるところ ↓</a>' if (p.get("stores") or {}).get("query") else ""
        get = (f'<div class="get"><b>手に入れ方</b><span>{E(p["get"])}</span>'
               f'<div class="jump">{to_buy}<a href="#jp">JAPAN CHECK ↓</a></div></div>')
        top_jp, after_jp = "", jp
    specs = ""
    sp = list(p.get("specs") or [])
    if p.get("price"):
        sp.append(["価格", p["price"]])
    if sp:
        specs = '<h2>仕様</h2><table class="spec">' + "".join(f"<tr><th>{E(str(a))}</th><td>{E(str(b))}</td></tr>" for a, b in sp) + "</table>"
        specs += '<p class="note">メーカー公式と出典の記事にある数字だけを載せています。</p>'
    buy = ""
    if (p.get("stores") or {}).get("query"):
        # 買うボタンの横にもその製品の画像を出す(2026-11-28 本人「アフィリエイトの項目に商品画像がない」)。
        # stores.image が無ければ記事のサムネイル(と thumbnail_crop)を使う
        st = p["stores"]
        mk, md = p.get("maker", ""), p.get("model", "")
        own = {"name": md if mk.lower() in md.lower() else f"{mk} {md}".strip(),
               "image": st.get("image") or p.get("thumbnail"),
               "image_crop": st.get("image_crop") if st.get("image") else p.get("thumbnail_crop"),
               "image_credit": st.get("image_credit") if st.get("image") else p.get("thumbnail_credit", "")}
        buy = ('<h2 id="buy">買えるところ</h2>'
               f'<div class="alt own{" has-im" if own["image"] else ""}">' + alt_image(own) +
               f'<div class="at"><b>{E(own["name"])}</b>' + (f'<p>{E(p["price"])}</p>' if p.get("price") else "") +
               buy_buttons(st["query"]) + "</div></div>")
    alts = ""
    if p.get("alternatives"):
        alts = "<h2>日本で買える代わり</h2>" + "".join(
            f'<div class="alt{" has-im" if a.get("image") else ""}">' + alt_image(a) +
            f'<div class="at"><b>{E(a["name"])}</b><p>{E(a.get("why", ""))}</p>' + (buy_buttons(a["query"]) if a.get("query") else "") + "</div></div>"
            for a in p["alternatives"])
    ad = '<p class="note">このページには広告(紹介リンク)を含みます。</p>' if (buy or alts) and has_aff() else ""
    if buy or alts:
        ad += '<p class="note">価格と在庫は掲載時点のものです。</p>'
    src = '<h2>出典</h2><ul class="src">' + "".join(
        f'<li><a href="{E(s["url"])}" target="_blank" rel="noopener">{E(s["title"])}</a>({E(s.get("publisher", ""))})</li>' for s in p["sources"]) + "</ul>"
    return (f'<article><div class="crumb"><a href="/">ホーム</a> › <a href="/part/{part["slug"]}/">{E(part["name"])}</a></div>'
            f'<h1>{E(p["title"])}</h1><p class="meta mono">{p["date"].replace("-", ".")} 公開' + (f'・{p["modified"]} 更新' if p["modified"] != p["date"] else "") +
            f'</p>{hero}{get}{top_jp}<div class="body">{p["body_html"]}</div>{after_jp}{specs}{buy}{alts}{ad}{src}</article>')


def related(p: dict, posts: list[dict], n: int = 4) -> str:
    """記事の下に出す「ほかの記事」。同じ部位の新しい順、足りなければほかの部位の新しい順"""
    others = [q for q in posts if q["slug"] != p["slug"]]
    pick = ([q for q in others if q["part"] == p["part"]] + [q for q in others if q["part"] != p["part"]])[:n]
    if not pick:
        return ""
    return '<section class="more"><h2 class="sec">ほかの<b>記事</b></h2>' + grid(pick) + "</section>"


def write(path: str, text: str) -> None:
    f = OUT / path.lstrip("/") / "index.html" if path.endswith("/") else OUT / path.lstrip("/")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


def static_page(name: str, path: str) -> None:
    txt = (ROOT / "content" / "pages" / f"{name}.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", txt, re.S)
    fm, body = yaml.safe_load(m.group(1)), m.group(2)
    ads = ("このサイトの買うボタンの一部は、もしもアフィリエイトを通じた紹介リンクです(楽天市場・Amazon・Yahoo!ショッピング)。リンクから買い物があると、運営者に紹介料が入ります。紹介料の有無で、載せる製品や書き方は変えていません。"
           if has_aff() else "今は広告を載せていません。買うボタンは、ふつうの検索ページへのリンクです。もしもアフィリエイト(楽天市場・Amazon・Yahoo!ショッピング)との提携が始まったら、買うボタンの一部を紹介リンクにします。")
    ads += "<br>Amazonのアソシエイトとして、当メディアは適格販売により収入を得ています。"
    ana = ("Google アナリティクス(GA4)で、ページの閲覧と買うボタンが押された回数を数えています。Cookie を使いますが、個人を特定する情報は集めていません。"
           if SITE.get("analytics_id") else "")
    if SITE.get("click_beacon_url"):  # 2026-12-05〜 紹介リンクのクリック計測(click_beacon)
        ana += "紹介リンクが押されたときは、どのページのどの商品のリンクか(ページの場所・ストアの種類・リンク先の商品名)だけを運営者のサーバーに送り、回数を数えています。個人を特定する情報は送りません。"
    body = body.replace("{{ads}}", ads).replace("{{analytics}}", ana).replace("{{author}}", SITE["author"]).replace("{{contact}}", SITE["contact_email"])
    write(path, page(fm["title"], f'<div class="page"><h1>{E(fm["title"])}</h1>{markdown.markdown(body, extensions=["tables"])}</div>', desc=fm["summary"], path=path))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--serve", action="store_true")
    a = ap.parse_args()

    posts = load_posts()
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    shutil.copy(ROOT / "assets" / "wear.css", OUT / "wear.css")
    for name in ("logo-mark.png", "favicon.ico", "favicon-32.png", "favicon-48.png", "favicon-192.png", "apple-touch-icon.png", "ogp-1200x630.png"):
        shutil.copy(ROOT / "assets" / name, OUT / name)
    if (ROOT / "content" / "clips").exists():
        shutil.copytree(ROOT / "content" / "clips", OUT / "clips")
    if (ROOT / "content" / "img").exists():  # 中国のサーバーなど、日本から遅い公式画像の写し(docs/WRITING.md)
        shutil.copytree(ROOT / "content" / "img", OUT / "img")
    (OUT / "CNAME").write_text(urllib.parse.urlparse(BASE).netloc + "\n", encoding="utf-8")

    home = ('<section class="intro"><h1><span class="eb mono">Wearable Mania · ウェアラブルガジェット専門</span>wear<b>able</b> future.</h1>'
            '<p><span>腕・指・顔・耳につける新しいガジェットを1つずつ。</span><span>どれも<b>技適</b>と<b>日本で使えない機能</b>まで確かめています。</span></p></section>'
            + grid(home_order(posts), feature_first=True) + '<h2 class="sec">部位で<b>探す</b></h2>' + parts_links())
    write("/", page(SITE["title"], home, desc=SITE["description"], path="/",
                    jsonld=[{"@context": "https://schema.org", "@type": "WebSite", "name": SITE["title"], "alternateName": SITE["title_ja"],
                             "url": BASE + "/", "description": SITE["description"], "inLanguage": "ja",
                             "publisher": {"@type": "Organization", "name": SITE["author"]}},
                            {"@context": "https://schema.org", "@type": "Organization", "name": SITE["title"], "url": BASE + "/",
                             "logo": BASE + "/logo-mark.png", "parentOrganization": {"@type": "Organization", "name": SITE["author"]},
                             "sameAs": ["https://gadgetterminal.com/", "https://charge.gadgetterminal.com/"]}]))
    for pt in PARTS:
        sub = [p for p in posts if p["part"] == pt["slug"]]
        name = pt["name"] + (f"({pt['sub']})" if pt["sub"] else "")
        body = (f'<section class="intro"><h1 class="small">{E(pt["name"])}<b>につける</b></h1><p>{E(pt["sub"] or pt["name"])}のウェアラブル。技適と日本で使えない機能まで確かめています。</p></section>'
                + grid(sub) + '<h2 class="sec">ほかの部位</h2>' + parts_links())
        write(f"/part/{pt['slug']}/", page(f"{name}のウェアラブル", body, desc=f"{name}につけるウェアラブルガジェットの新製品。技適と日本で使えない機能まで。",
                                           path=f"/part/{pt['slug']}/", noindex=not sub))
    for p in posts:
        path = f"/p/{p['slug']}/"
        ld = {"@context": "https://schema.org", "@type": "Article", "headline": p["title"], "datePublished": p["date"],
              "dateModified": p["modified"], "description": p["summary"], "inLanguage": "ja",
              "author": {"@type": "Organization", "name": SITE["author"], "url": BASE + "/about/"},
              "publisher": {"@type": "Organization", "name": SITE["title"], "url": BASE + "/",
                            "logo": {"@type": "ImageObject", "url": BASE + "/logo-mark.png"}},
              "mainEntityOfPage": BASE + path}
        if p.get("thumbnail"):
            ld["image"] = [absurl(p["thumbnail"])]
        # AI 検索が「何の製品の記事か」「どこから取った数字か」を拾えるように(2026-12-16 本人「AI検索対策したい」)
        ld["about"] = {"@type": "Thing", "name": product_name(p)}
        ld["citation"] = [{"@type": "CreativeWork", "name": s["title"], "url": s["url"]} for s in p["sources"]]
        part = PART[p["part"]]
        crumb = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "ホーム", "item": BASE + "/"},
            {"@type": "ListItem", "position": 2, "name": part["name"], "item": f"{BASE}/part/{part['slug']}/"},
            {"@type": "ListItem", "position": 3, "name": p["title"]}]}
        write(path, page(p["title"], article(p) + related(p, posts), desc=p["summary"], path=path,
                         og_image=absurl(p.get("thumbnail", "")), jsonld=[ld, crumb, faq_ld(p)], og_type="article"))
    static_page("about", "/about/")
    static_page("privacy", "/privacy/")
    write("/404.html", page("ページが見つかりません", '<div class="page"><h1>ページが見つかりません</h1><p><a href="/">トップへ戻る</a></p></div>', desc="", path="/404.html", noindex=True))

    has = {p["part"] for p in posts}
    urls = ["/"] + [f"/part/{pt['slug']}/" for pt in PARTS if pt["slug"] in has] + [f"/p/{p['slug']}/" for p in posts] + ["/about/", "/privacy/"]
    mod = {f"/p/{p['slug']}/": p["modified"] for p in posts}
    if posts:
        mod["/"] = max(p["modified"] for p in posts)
        for pt in has:
            mod[f"/part/{pt}/"] = max(p["modified"] for p in posts if p["part"] == pt)
    sm = "".join(f"<url><loc>{BASE}{u}</loc>" + (f"<lastmod>{mod[u]}</lastmod>" if u in mod else "") + "</url>" for u in urls)
    write("/sitemap.xml", f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{sm}</urlset>')
    write("/robots.txt", f"User-agent: *\nAllow: /\nSitemap: {BASE}/sitemap.xml\n")
    write("/llms.txt", build_llms(posts))
    key_file = ROOT / ".indexnow-key"  # IndexNow(Bing など)が持ち主を確かめるための鍵。秘密ではなく、公開して使う物
    if key_file.exists():
        key = key_file.read_text(encoding="ascii").strip()
        write(f"/{key}.txt", key)
    items = "".join(
        f"<item><title>{E(p['title'])}</title><link>{BASE}/p/{p['slug']}/</link><guid>{BASE}/p/{p['slug']}/</guid>"
        f"<pubDate>{dt.datetime.fromisoformat(p['date']).strftime('%a, %d %b %Y 06:00:00 +0900')}</pubDate><description>{E(p['summary'])}</description></item>"
        for p in posts[:20])
    write("/feed.xml", f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{E(SITE["title"])}</title><link>{BASE}/</link>'
                       f'<description>{E(SITE["description"])}</description><language>ja</language>{items}</channel></rss>')
    n = sum(1 for _ in OUT.rglob("*.html"))
    print(f"OK: 記事 {len(posts)} 本 / ページ {n} 枚 -> public/")

    if a.serve:
        import functools
        import http.server
        h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(OUT))
        print("http://localhost:8792")
        http.server.ThreadingHTTPServer(("127.0.0.1", 8792), h).serve_forever()


if __name__ == "__main__":
    main()
