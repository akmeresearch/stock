import re, requests
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36", "Accept-Language": "ko-KR,ko;q=0.9", "Referer": "https://www.thebell.co.kr/"}
for url in ["https://www.thebell.co.kr/front/newsview.asp?code=00&key=202612101431036800106760",
            "https://www.thebell.co.kr/free/content/Search.asp?keyword=%ED%8E%A9%ED%8A%B8%EB%A1%A0",
            "https://www.thebell.co.kr/free/content/search.asp?page=1&keyword=%ED%8E%A9%ED%8A%B8%EB%A1%A0",
            "https://www.thebell.co.kr/front/search.asp?keyword=%ED%8E%A9%ED%8A%B8%EB%A1%A0",
            "https://www.thebell.co.kr/front/searchResult.asp?keyword=%ED%8E%A9%ED%8A%B8%EB%A1%A0"]:
    try:
        r = requests.get(url, headers=UA, timeout=30); t = r.text
        enc = r.apparent_encoding if r.encoding in (None, 'ISO-8859-1') else r.encoding
        t = r.content.decode(enc or 'utf-8', errors='replace')
        print(f"\n##### {url[:95]} -> {r.status_code} {len(t):,} enc={enc}")
        m = re.search(r"<title>(.*?)</title>", t, re.S); print("  title:", m.group(1).strip()[:120] if m else None)
        links = re.findall(r"href=\"([^\"]*newsview\.asp\?code=\w+&key=\d+)\"[^>]*>(.*?)</a>", t, re.S)
        print("  newsview links:", len(links))
        for h, inner in links[:8]: print("   ", re.sub(r"\s+"," ",re.sub(r"<[^>]+>","",inner))[:80], "|", h[-40:])
        i = t.find("펩트론"); print("  첫 펩트론 문맥:", re.sub(r"\s+"," ",re.sub(r"<[^>]+>"," ",t[max(0,i-300):i+300])) if i>0 else "없음")
    except Exception as e:
        print(f"\n##### {url[:95]} ERR {e}")
