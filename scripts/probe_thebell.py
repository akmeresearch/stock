import re, requests, urllib.parse as up
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36", "Accept-Language": "ko-KR,ko;q=0.9"}
def get(url):
    r = requests.get(url, headers=UA, timeout=30); return r.status_code, r.content.decode('utf-8', errors='replace')
st, t2 = get("https://www.thebell.co.kr/front/newsview.asp?code=00&key=202612101431036800106760")
kw = sorted(set(re.findall(r"href=[\"']([^\"']*keyword=[^\"']*)[\"']", t2))); print("keyword hrefs:", kw[:6])
comp = sorted(set(re.findall(r"href=[\"']([^\"']*company\.asp[^\"']*)[\"']", t2))); print("company hrefs:", comp[:6])
cands = []
if kw:
    base = kw[0].split("keyword=")[0]
    cands.append(("kwsearch", "https://www.thebell.co.kr" + base + "keyword=" + up.quote("펩트론")))
for c in comp[:2]:
    cands.append(("company", "https://www.thebell.co.kr" + c if c.startswith("/") else c))
for name, url in cands:
    st, t = get(url)
    links = re.findall(r"href=[\"']([^\"']*newsview\.asp\?code=\w+&(?:amp;)?key=\d+)[\"'][^>]*>(.*?)</a>", t, re.S)
    print(f"\n##### {name} {url} -> {st} {len(t):,} links={len(links)} 펩트론={t.count('펩트론')}")
    for h, inner in links[:10]: print("   ", re.sub(r"\s+"," ",re.sub(r"<[^>]+>","",inner))[:70], "|", h[-32:])
