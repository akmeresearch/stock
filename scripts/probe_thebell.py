import re, requests, html as H
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36", "Accept-Language": "ko-KR,ko;q=0.9"}
def get(url):
    r = requests.get(url, headers=UA, timeout=30); enc = r.apparent_encoding if r.encoding in (None,'ISO-8859-1') else r.encoding
    return r.status_code, r.content.decode(enc or 'utf-8', errors='replace')
tests = {
 "naver_m": "https://m.search.naver.com/search.naver?where=m_news&query=%ED%8E%A9%ED%8A%B8%EB%A1%A0&sort=1",
 "naver_pc": "https://search.naver.com/search.naver?where=news&query=%ED%8E%A9%ED%8A%B8%EB%A1%A0&sort=1",
 "daum": "https://search.daum.net/search?w=news&q=%ED%8E%A9%ED%8A%B8%EB%A1%A0&sort=recency",
 "bing_rss": "https://www.bing.com/news/search?q=%ED%8E%A9%ED%8A%B8%EB%A1%A0&format=rss&setlang=ko&cc=KR",
 "thebell_list1": "https://www.thebell.co.kr/free/content/ArticleList.asp?svccode=05",
 "thebell_list2": "https://www.thebell.co.kr/free/content/Article.asp?svccode=05",
 "thebell_rss": "https://www.thebell.co.kr/rss/rss.asp",
}
for name, url in tests.items():
    try:
        st, t = get(url)
        titles = [H.unescape(re.sub(r"<[^>]+>","",x)).strip() for x in re.findall(r"<title>(.*?)</title>", t, re.S)]
        print(f"\n##### {name} -> {st} {len(t):,} | 펩트론 count={t.count('펩트론')} | thebell={t.count('thebell')} | '빅파마 3개월'={('빅파마 3개월' in t)}")
        print("  titles:", [x[:60] for x in titles[:6]])
        for m in re.finditer(r"(https?://www\.thebell\.co\.kr/[^\"'\s<]+)", t): print("  thebell link:", m.group(1)[:120]); break
    except Exception as e:
        print(f"\n##### {name} ERR {e}")
