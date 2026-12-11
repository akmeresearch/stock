"""웹페이지 게시판 감시: 새 글이 올라오면 텔레그램으로 알린다 (펩트론 공지 등).

 설정: data/site_watch.json  [{id, name, url, link_re(글 링크 정규식, 그룹1=글 id), base}]
 상태: data/site_watch_state.json  {id: {"seen": [...], "init": true}}
 첫 실행은 기존 글을 모두 '본 것'으로 등록만 하고 알리지 않는다.

실행: python scripts/site_watch.py
환경변수: TELEGRAM_BOT_TOKEN
"""
import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CONF = DATA / "site_watch.json"
STATE = DATA / "site_watch_state.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36", "Accept-Language": "ko-KR,ko;q=0.9"}
KST = timezone(timedelta(hours=9))


def load(p, d):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return d


def text_of(html: str) -> str:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S)
    t = re.sub(r"<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"&nbsp;", " ", t).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
    t = re.sub(r"[ \t\xa0]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n", t).strip()


def fetch(url: str) -> str:
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    enc = r.apparent_encoding if (r.encoding or "").lower() in ("iso-8859-1", "ascii", "") else r.encoding
    return r.content.decode(enc or "utf-8", errors="replace")


def posts(site: dict, html: str) -> list[dict]:
    out, seen = [], set()
    for m in re.finditer(r"<a[^>]+href=['\"]([^'\"]*" + site["link_re"] + r"[^'\"]*)['\"][^>]*>(.*?)</a>", html, re.S | re.I):
        href, inner = m.group(1), m.group(2 + site.get("groups", 1))
        pid = m.group(2)
        title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", inner)).strip().replace("&#39;", "'").replace("&quot;", '"').replace("&amp;", "&")
        if not title or pid in seen:
            continue
        if site.get("title_re") and not re.search(site["title_re"], title, re.I):
            continue
        seen.add(pid)
        link = href if href.startswith("http") else (site["url"] + href if href.startswith("?") else site.get("base", "") + href)
        # 같은 행의 날짜
        row = html[m.end(): m.end() + 1500]
        dm = re.search(r"(20\d\d[-./]\d\d[-./]\d\d)", row)
        km = re.match(r"(20\d\d)(\d\d)(\d\d)\d{4}", pid)
        out.append({"id": pid, "title": title, "link": link.replace("&amp;", "&"), "date": dm.group(1) if dm else (f"{km.group(1)}-{km.group(2)}-{km.group(3)}" if km else "")})
    return out


def faq_posts(site: dict, html: str) -> list[dict]:
    """irupsite FAQ: <li><button class="trigger">…<div class="date">D</div></button><div class="target">…<p class="desc">…</p>. 글 id = 날짜+본문 해시."""
    import hashlib
    out = []
    for m in re.finditer(r'<button class="trigger".*?<strong class="tit">(.*?)</strong>.*?<div class="date">\s*([\d.-]+)\s*</div>.*?<p class="desc">(.*?)</p>', html, re.S):
        title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1))).strip()
        date = m.group(2).strip()
        body = text_of(m.group(3))
        pid = f"{date}-{hashlib.sha1(re.sub(r'\s+', '', body).encode()).hexdigest()[:8]}"
        qs = [re.sub(r"\s+", " ", q).strip() for q in re.findall(r"(Q\d+\.[^\n]{3,140})", body)]
        intro = re.sub(r"\s+", " ", body.split("Q1.")[0]).strip()[:300]
        ex = (intro + ("\n\n" if intro else "") + "\n".join(f"• {q[:110]}" for q in qs[:8]) + (f"\n… 외 {len(qs) - 8}개" if len(qs) > 8 else "")).strip() or body[:600]
        out.append({"id": pid, "title": f"{title} ({len(qs)}문항)" if qs else title, "link": site["url"] + site.get("anchor", ""), "date": date, "excerpt": ex, "body": body})
    return out


def excerpt(site: dict, link: str, title: str) -> str:
    try:
        t = text_of(fetch(link))
    except Exception as e:
        print(f"  detail: {e}", file=sys.stderr); return ""
    i = t.find(title[:20])
    body = t[i + len(title):] if i >= 0 else t
    body = re.sub(r"^(최고관리자|관리자|작성자|작성일자?|조회|첨부|목록|이전글|다음글|[\d\-.: ]+)\s*", "", body.strip())
    for cut in ("이전글", "다음글", "목록보기", "Copyright", "COPYRIGHT"):
        j = body.find(cut)
        if j > 200:
            body = body[:j]
    return re.sub(r"\s+", " ", body).strip()[:600]


def tg(text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    st = load(DATA / "notify.json", {})
    ids = [c["id"] if isinstance(c, dict) else c for c in st.get("chat_ids", [])] or ([st["chat_id"]] if st.get("chat_id") else [])
    if not token or not ids:
        print("  telegram not configured", file=sys.stderr); return False
    ok = False
    for cid in ids:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", json={"chat_id": cid, "text": text, "parse_mode": "HTML", "disable_web_page_preview": False}, timeout=30)
        if not r.ok:
            print(f"  telegram {cid} {r.status_code}: {r.text[:200]}", file=sys.stderr)
        ok = ok or r.ok
    return ok


def esc(s) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main() -> int:
    conf = load(CONF, {"sites": []})
    state = load(STATE, {})
    changed = False
    for site in conf["sites"]:
        st = state.setdefault(site["id"], {"seen": [], "init": False})
        try:
            html = fetch(site["url"])
        except Exception as e:
            print(f"{site['name']}: fetch FAIL {e}", file=sys.stderr); continue
        ps = faq_posts(site, html) if site.get("mode") == "irup_faq" else posts(site, html)
        if not ps:
            print(f"{site['name']}: 글 목록을 찾지 못함 (페이지 구조 변경?)", file=sys.stderr)
            for a in re.findall(r"<a[^>]+href=[^>]*c=view[^>]*>.{0,200}", html, re.S)[:3]:
                print("   sample:", re.sub(r"\s+", " ", a)[:300], file=sys.stderr)
            print("   len", len(html), "has no=", html.count("no="), "view", html.count("c=view"), file=sys.stderr)
            continue
        seen = set(st["seen"])
        new = [p for p in ps if p["id"] not in seen]
        print(f"{site['name']}: {len(ps)} posts, {len(new)} new")
        if not st["init"]:
            st["seen"] = sorted({p["id"] for p in ps}, key=lambda x: int(x) if x.isdigit() else x)
            st["init"] = True; st["initAt"] = datetime.now(KST).isoformat(timespec="minutes"); changed = True
            print("  initialized (no alerts for existing posts)"); continue
        for p in sorted(new, key=lambda x: int(x["id"]) if x["id"].isdigit() else x["id"]):
            ex = p.get("excerpt") or excerpt(site, p["link"], p["title"])
            # 같은 날짜 글의 내용이 바뀐 경우(FAQ 수정)는 '수정'으로 표시
            kind = "수정" if site.get("mode") == "irup_faq" and any(x.startswith(p["date"] + "-") for x in seen) else "새 글"
            msg = f"📢 <b>{esc(site['name'])} {kind}</b>\n<b>{esc(p['title'])}</b>{(' · ' + esc(p['date'])) if p['date'] else ''}\n\n{esc(ex)}{'…' if len(ex) >= 600 and not p.get('excerpt') else ''}\n\n<a href=\"{esc(p['link'])}\">원문 보기</a>"
            ok = tg(msg)
            print(f"  ALERT {p['id']} {p['title'][:50]} sent={ok}")
            st.setdefault("alerts", []).append({"id": p["id"], "title": p["title"], "date": p["date"], "link": p["link"], "at": datetime.now(KST).isoformat(timespec="minutes"), "sent": ok})
            st["alerts"] = st["alerts"][-100:]
            if ok:
                st["seen"].append(p["id"]); changed = True
        st["seen"] = st["seen"][-500:]
        st["checkedAt"] = datetime.now(KST).isoformat(timespec="minutes")
    if changed:
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print("state saved")
    return 0


if __name__ == "__main__":
    sys.exit(main())
