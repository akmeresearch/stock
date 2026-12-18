"""딜 감시: 지정 기업의 인수·기술이전(라이선스)·공동개발·지분투자 뉴스를 감지해 텔레그램으로 알린다.

 소스: 구글뉴스 RSS (영문·한글 검색), SEC 8-K (Item 1.01 중요 계약 / 2.01 인수 완료) — 공개 소스만.
 흐름: 새 헤드라인 → 정규식 1차 필터 → Claude 가 딜 여부·유형·상대·금액 판정 → 같은 딜(상대방 기준) 1회만 알림
 설정: data/deal_watch.json   상태: data/deals.json (seen, alerts)

실행: python scripts/deal_watch.py [--days 3] [--dry-run]
환경변수: ANTHROPIC_API_KEY, TELEGRAM_BOT_TOKEN
"""
import argparse
import hashlib
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, KST, clean_markdown, load_json, now_iso, save_json  # noqa: E402

CONF = DATA / "deal_watch.json"
STATE = DATA / "deals.json"
MODEL = os.environ.get("REPORT_MODEL", "claude-sonnet-5-5")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
PRE = re.compile(r"acqui|buy|buys|bought|purchas|licens|collaborat|partner|deal|agreement|option|stake|merger|takeover|invest|alliance|"
                 r"인수|기술이전|기술 이전|라이선스|라이센스|계약|협력|파트너|도입|옵션|합병|투자|M&A|딜|손잡|체결", re.I)
TYPES = {"인수": "🏢", "기술이전·라이선스": "🧬", "공동개발·협력": "🤝", "지분투자": "💰", "기타": "📌"}


def parse_rss(content: bytes, default_src: str = "") -> list[dict]:
    root = ET.fromstring(content); out = []
    for it in root.findall(".//item"):
        title = (it.findtext("title") or "").strip(); link = (it.findtext("link") or "").strip()
        src = it.find("{https://news.google.com/rss}source"); src = src.text if src is not None else ""
        if not src and " - " in title:
            title, src = title.rsplit(" - ", 1)
        try:
            ts = parsedate_to_datetime(it.findtext("pubDate") or "")
        except Exception:
            continue
        out.append({"title": title.strip(), "link": link, "source": (src or default_src).strip(), "ts": ts.astimezone(timezone.utc).isoformat()})
    return out


def fetch_rss(url: str, default_src: str = "", tries: int = 3) -> list[dict]:
    import time
    for i in range(tries):
        try:
            r = requests.get(url, headers=UA, timeout=30)
            if r.status_code == 200:
                return parse_rss(r.content, default_src)
            print(f"  rss {r.status_code}: {url[:70]}", file=sys.stderr)
        except Exception as e:
            print(f"  rss: {e}", file=sys.stderr)
        time.sleep(4 * (i + 1))
    return []


def google_news(query: str, lang: str) -> list[dict]:
    hl, gl, ceid = ("ko", "KR", "KR:ko") if lang == "ko" else ("en-US", "US", "US:en")
    got = fetch_rss(f"https://news.google.com/rss/search?q={quote_plus(query)}&hl={hl}&gl={gl}&ceid={ceid}")
    if got:
        return got
    # 구글이 막히면 빙 뉴스 RSS
    mkt = "ko-KR" if lang == "ko" else "en-US"
    return fetch_rss(f"https://www.bing.com/news/search?q={quote_plus(query)}&format=rss&setlang={mkt[:2]}&cc={mkt[-2:]}", "Bing News")


def yahoo_news(ticker: str) -> list[dict]:
    try:
        import yfinance as yf
        out = []
        for n in (yf.Ticker(ticker).news or [])[:40]:
            c = n.get("content") or n
            title = c.get("title") or ""; link = ((c.get("canonicalUrl") or {}).get("url")) or c.get("link") or ""
            pub = c.get("pubDate") or c.get("providerPublishTime")
            ts = datetime.fromisoformat(pub.replace("Z", "+00:00")) if isinstance(pub, str) else datetime.fromtimestamp(pub or 0, tz=timezone.utc)
            src = ((c.get("provider") or {}).get("displayName")) or n.get("publisher") or "Yahoo Finance"
            if title:
                out.append({"title": title, "link": link, "source": src, "ts": ts.astimezone(timezone.utc).isoformat()})
        return out
    except Exception as e:
        print(f"  yahoo {ticker}: {e}", file=sys.stderr); return []


def sec_8k(cik: str, days: int) -> list[dict]:
    """최근 8-K 중 Item 1.01 / 2.01 — 헤드라인 형태로 변환."""
    try:
        from curl_cffi import requests as cffi
        j = cffi.get(f"https://data.sec.gov/submissions/CIK{cik}.json", impersonate="chrome", timeout=30).json()
    except Exception as e:
        print(f"  sec {cik}: {e}", file=sys.stderr); return []
    rc = j.get("filings", {}).get("recent", {}); out = []
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    for i, form in enumerate(rc.get("form", [])):
        if form != "8-K" or rc["filingDate"][i] < cutoff:
            continue
        items = (rc.get("items") or [""] * len(rc["form"]))[i]
        if not re.search(r"\b(1\.01|2\.01)\b", items or ""):
            continue
        acc = rc["accessionNumber"][i].replace("-", "")
        link = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/{rc['primaryDocument'][i]}"
        out.append({"title": f"SEC 8-K (Items {items}) filed {rc['filingDate'][i]}", "link": link, "source": "SEC EDGAR",
                    "ts": datetime.fromisoformat(rc["filingDate"][i]).replace(tzinfo=timezone.utc).isoformat()})
    return out


def counterparty_history(company: dict, counterparty: str, days: int) -> dict:
    """상대방 이름으로 재검색: 최근 N일 기사와 그 이전 기사(과거 협력 이력)를 나눠 돌려준다."""
    if not counterparty:
        return {"recent": [], "older": []}
    q = f'"{company["name"].split()[-1]}" "{counterparty.split("(")[0].strip()}"'
    heads = google_news(q, "en") + google_news(q, "ko")
    cut = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    seen, uniq = set(), []
    for h in sorted(heads, key=lambda x: x["ts"], reverse=True):
        k = norm_key(h["title"])
        if k in seen:
            continue
        seen.add(k); uniq.append(h)
    return {"recent": [h for h in uniq if h["ts"] >= cut], "older": [h for h in uniq if h["ts"] < cut]}


def verify_new(company: dict, d: dict, hist: dict) -> tuple[bool, str]:
    """과거 협력 이력이 있는 상대라도 '지금 새로 발표된 계약(확대 포함)'이면 True. Claude 가 최근·과거 헤드라인을 보고 판단."""
    recent, older = hist["recent"], hist["older"]
    if not older:
        return True, ""                      # 과거 언급이 전혀 없으면 신규
    if not recent:
        return False, "최근 기사 없음"        # 최근 보도 자체가 없으면 재언급
    try:
        from anthropic import Anthropic
        client = Anthropic()
        rec = "\n".join(f"- {h['ts'][:10]} [{h['source']}] {h['title']}" for h in recent[:12])
        old = "\n".join(f"- {h['ts'][:10]} [{h['source']}] {h['title']}" for h in older[:12])
        prompt = f"""{company['name']} 와 {d.get('counterparty')} 사이의 딜 기사들이다.
[최근 기사]\n{rec}\n\n[과거 기사]\n{old}

질문: 최근 기사는 **지금 새로 발표된 계약**(기존 협력의 확대·추가 계약·지분투자 포함)을 다루는가, 아니면 과거 계약을 다시 언급·분석한 기사인가?
JSON 만: {{"new": true|false, "note": "한국어 한 줄 — 예: '2021년 협력의 확대 계약, 지분투자 추가' 또는 '2022년 계약 재언급'"}}"""
        resp = client.messages.create(model=MODEL, max_tokens=2000, messages=[{"role": "user", "content": prompt}])
        txt = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        m = re.search(r"\{.*\}", txt, re.S)
        j = json.loads(m.group(0)) if m else {}
        return bool(j.get("new")), j.get("note") or ""
    except Exception as e:
        print(f"  verify_new: {e}", file=sys.stderr)
        return len(recent) >= 2, ""          # 판단 실패 시: 최근 보도가 2건 이상이면 신규로 본다


_RESOLVE_CACHE: dict = {}


def _decode_gnews(link: str) -> str | None:
    """구글뉴스 /rss/articles/<id> 링크를 실제 기사 URL 로 복호화 (batchexecute 방식)."""
    m = re.search(r"/articles/([^/?#]+)", link)
    if not m:
        return None
    art = m.group(1)
    r = requests.get(f"https://news.google.com/rss/articles/{art}", headers=UA, timeout=15)
    sg = re.search(r'data-n-a-sg="([^"]+)"', r.text); ts = re.search(r'data-n-a-ts="([^"]+)"', r.text)
    if not (sg and ts):
        return None
    payload = json.dumps([[["Fbv4je", json.dumps(["garturlreq", [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1], "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0], art, ts.group(1), sg.group(1)]), None, "generic"]]])
    r2 = requests.post("https://news.google.com/_/DotsSplashUi/data/batchexecute", headers={**UA, "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
                       data={"f.req": payload}, timeout=15)
    for line in r2.text.splitlines():
        if '"Fbv4je"' in line:
            try:
                inner = json.loads(json.loads(line)[0][2])
                url = inner[1]
                if isinstance(url, str) and url.startswith("http"):
                    return url
            except Exception:
                pass
    return None


def resolve(link: str) -> str:
    """구글뉴스 리다이렉트 링크 → 실제 기사 URL. 실패하면 원래 링크(그래도 클릭은 된다). 빈 값은 절대 돌려주지 않는다."""
    if not link:
        return ""
    if "news.google.com" not in link:
        return link
    if link in _RESOLVE_CACHE:
        return _RESOLVE_CACHE[link]
    out = link
    try:
        real = _decode_gnews(link)
        if real:
            out = real
        else:
            r = requests.get(link, headers=UA, timeout=12, allow_redirects=True)
            if r.url and "google." not in r.url and r.url.startswith("http"):
                out = r.url
            else:
                m = re.search(r'data-n-au="(https?://[^"]+)"', r.text)
                if m and "google." not in m.group(1):
                    out = m.group(1)
    except Exception as e:
        print(f"  resolve: {e}", file=sys.stderr)
    _RESOLVE_CACHE[link] = out or link
    return out or link


def norm_key(title: str) -> str:
    return hashlib.sha1(re.sub(r"\W+", "", title.lower())[:80].encode()).hexdigest()[:16]


def classify(company: dict, heads: list[dict], known: list[str]) -> list[dict]:
    from anthropic import Anthropic
    client = Anthropic()
    lines = "\n".join(f"{i + 1}. [{h['source']}] {h['title']}" for i, h in enumerate(heads))
    known_txt = ", ".join(known[:40]) or "없음"
    system = f"""너는 제약·바이오 딜 분석가다. 아래 뉴스 헤드라인이 {company['name']}({company.get('ko', '')})가 당사자인 **새로운 기업 인수, 기술이전(라이선스 인·아웃), 공동개발·협력 계약, 지분투자** 체결 소식인지 판정한다.
- 딜이 아닌 것: 실적·가이던스, 임상 결과, 승인, 가격 정책, 소송, 인사, 공장 투자(설비), 과거 딜의 재언급·분석 기사, 추측("논의 중" 보도는 is_deal=true 로 하되 status="보도·추측").
- 같은 딜을 다룬 여러 헤드라인은 같은 counterparty 로 묶는다. counterparty 는 영문 공식 표기(예: "LoQus23 Therapeutics").
- **이미 알려진 딜(알리지 않음, is_deal=false)**: {known_txt}. 이 회사들과의 딜을 다시 다루는 기사, 여러 딜을 묶어 정리한 기사("two buyouts", "deal spree", "pads pipeline", 신용등급·실적과 함께 다룬 기사)는 모두 false.
- 헤드라인에 **상대 회사 이름이 없으면 is_deal=false**. counterparty 에 "미확인"·"확인 불가" 같은 값을 넣지 않는다.
JSON 배열만 출력: [{{"n": 1, "is_deal": true, "type": "인수|기술이전·라이선스|공동개발·협력|지분투자|기타", "counterparty": "...", "asset": "자산·모달리티·적응증 한 줄(한국어)", "value": "최대 7.25억달러 (없으면 null)", "status": "체결|완료|보도·추측", "summary": "한국어 한 문장", "kr_relevance": "한국 상장사 연관 있으면 한 줄, 없으면 null"}}]
is_deal 이 false 면 {{"n": k, "is_deal": false}} 만."""
    with client.messages.stream(model=MODEL, max_tokens=16000, system=system, messages=[{"role": "user", "content": lines}]) as stream:
        for _ in stream.text_stream:
            pass
        resp = stream.get_final_message()
    txt = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    print(f"  classify: {len(heads)} heads → {len(txt)} chars, stop={resp.stop_reason}"); print("  " + txt[:1200].replace("\n", " "))
    m = re.search(r"\[.*\]", re.sub(r"^```(?:json)?|```$", "", txt.strip(), flags=re.M), re.S)
    try:
        arr = json.loads(re.sub(r",\s*([}\]])", r"\1", m.group(0))) if m else []
    except json.JSONDecodeError:
        print("  classify: JSON parse failed", file=sys.stderr); print(txt[:800]); return []
    out = []
    for a in arr:
        try:
            h = heads[int(a["n"]) - 1]
        except Exception:
            continue
        cp = (a.get("counterparty") or "").strip()
        if a.get("is_deal") and cp and not re.search(r"미확인|불가|미기재|unknown|n/a|undisclosed|unnamed", cp, re.I):
            out.append({**h, **{k: a.get(k) for k in ("type", "counterparty", "asset", "value", "status", "summary", "kr_relevance")}})
    return out


def tg(text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    st = load_json(DATA / "notify.json", {})
    ids = [c["id"] if isinstance(c, dict) else c for c in st.get("chat_ids", [])] or ([st["chat_id"]] if st.get("chat_id") else [])
    if not token or not ids:
        print("  telegram not configured", file=sys.stderr); return False
    ok = False
    for cid in ids:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", json={"chat_id": cid, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=30)
        ok = ok or r.ok
    return ok


def esc(s) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    conf = load_json(CONF, {"companies": []})
    state = load_json(STATE, {"seen": {}, "alerts": []})
    seen = state["seen"]
    since = datetime.now(timezone.utc) - timedelta(days=args.days)
    cutoff_seen = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
    seen = {k: v for k, v in seen.items() if v >= cutoff_seen}
    cutoff_year = (datetime.now(timezone.utc) - timedelta(days=365)).isoformat()
    alerted_keys = {(a["company"], re.sub(r"\W+", "", (a.get("counterparty") or "").lower())) for a in state["alerts"] if a.get("at", "") >= cutoff_year}
    sent = 0
    for c in conf["companies"]:
        heads = []
        recent = f" when:{args.days}d"   # 관련도순 100건 한계 → 최근 기사만
        for q in c.get("queries_en", []):
            heads += google_news(q + recent, "en")
        for q in c.get("queries_ko", []):
            heads += google_news(q + recent, "ko")
        if c.get("ticker"):
            heads += yahoo_news(c["ticker"])
        if c.get("cik"):
            heads += sec_8k(c["cik"], args.days)
        fresh, keys = [], set()
        for h in heads:
            k = norm_key(h["title"])
            if h["ts"] < since.isoformat() or k in seen or k in keys:
                continue
            if not (PRE.search(h["title"]) or h["source"] == "SEC EDGAR"):
                seen[k] = h["ts"]; continue
            keys.add(k); fresh.append(h)
        print(f"{c['name']}: {len(heads)} headlines, {len(fresh)} new candidates")
        if not fresh:
            continue
        if args.dry_run:
            for h in fresh:
                print("   ", h["ts"][:10], h["source"], "|", h["title"][:100])
            continue
        for h in fresh:
            print("   ", h["ts"][:10], h["source"], "|", h["title"][:90])
        known_names = sorted({v.get("counterparty") for v in state.get("known", {}).values() if v.get("company") == c["id"] and v.get("counterparty")} |
                             {a.get("counterparty") for a in state["alerts"] if a.get("company") == c["id"] and a.get("counterparty")})
        deals = classify(c, fresh[:60], known_names) if os.environ.get("ANTHROPIC_API_KEY") else []
        print(f"  deals: {len(deals)}")
        for h in fresh:
            seen[norm_key(h["title"])] = h["ts"]
        # 상대방 기준 묶기
        groups = {}
        for d in deals:
            ck = re.sub(r"\W+", "", (d.get("counterparty") or d["title"]).lower())
            groups.setdefault(ck, []).append(d)
        for ck, ds in groups.items():
            if (c["id"], ck) in alerted_keys or ck in state.get("known", {}):
                print(f"  already known: {ds[0].get('counterparty')}"); continue
            d = max(ds, key=lambda x: len(x.get("summary") or ""))
            # 신규 딜 검증: 상대방 이름으로 재검색. 과거 이력이 있어도 '지금 새 계약'이면 알린다 (기존 파트너와의 확대 계약 등)
            hist = counterparty_history(c, d.get("counterparty") or "", args.days)
            is_new, note = verify_new(c, d, hist)
            if not is_new:
                first = min((h["ts"][:10] for h in hist["older"]), default="")
                print(f"  old deal (first reported {first}): {d.get('counterparty')} — skip ({note})")
                state.setdefault("known", {})[ck] = {"company": c["id"], "counterparty": d.get("counterparty"), "first": first, "at": now_iso()}
                continue
            if note:
                d["summary"] = f"{d.get('summary') or ''} ({note})"
            icon = TYPES.get(d.get("type"), "📌")
            links = "\n".join(f"· <a href=\"{esc(resolve(x['link']))}\">{esc(x['source'] or '기사')}</a> {esc(x['title'][:80])}" for x in ds[:4])
            text = (f"{icon} <b>{esc(c.get('ko') or c['name'])} 딜 알림 — {esc(d.get('type'))}</b>\n"
                    f"<b>{esc(d.get('counterparty'))}</b>{(' · ' + esc(d['value'])) if d.get('value') else ''} · {esc(d.get('status'))}\n"
                    f"{esc(d.get('asset'))}\n\n{esc(d.get('summary'))}"
                    f"{('\n\n🇰🇷 ' + esc(d['kr_relevance'])) if d.get('kr_relevance') else ''}\n\n{links}")
            ok = tg(text); sent += ok
            state["alerts"].append({"company": c["id"], "at": now_iso(), "type": d.get("type"), "counterparty": d.get("counterparty"), "value": d.get("value"),
                                    "asset": d.get("asset"), "status": d.get("status"), "summary": d.get("summary"), "kr_relevance": d.get("kr_relevance"),
                                    "articles": [{"title": x["title"], "link": x["link"], "source": x["source"], "ts": x["ts"]} for x in ds[:6]], "sent": ok})
            print(f"  ALERT {d.get('type')} {d.get('counterparty')} {d.get('value')} sent={ok}")
    state["seen"] = seen
    state["alerts"] = state["alerts"][-300:]
    state["updatedAt"] = now_iso()
    if not args.dry_run:
        save_json(STATE, state)
    print(f"sent {sent}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
