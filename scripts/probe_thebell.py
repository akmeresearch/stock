import re, requests
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36", "Accept-Language": "ko-KR,ko;q=0.9"}
r = requests.get("https://www.thebell.co.kr/", headers=UA, timeout=30); t = r.content.decode('utf-8', errors='replace')
print("home", r.status_code, len(t))
hrefs = sorted(set(re.findall(r"href=\"([^\"]*\.asp[^\"]*)\"", t)))
pats = sorted(set(re.sub(r"=[^&]*", "=X", h) for h in hrefs))
print("\n".join(pats[:60]))
forms = re.findall(r"<form[^>]*>", t, re.I); print("forms:", forms[:5])
inputs = re.findall(r"<input[^>]*search[^>]*>", t, re.I); print("search inputs:", inputs[:5])
# 기사 페이지의 관련기사 블록 구조
r2 = requests.get("https://www.thebell.co.kr/front/newsview.asp?code=00&key=202612101431036800106760", headers=UA, timeout=30); t2 = r2.content.decode('utf-8', errors='replace')
i = t2.find("202612031507071880107473"); print("\n관련기사 문맥:", re.sub(r"\s+"," ",t2[max(0,i-1500):i+200])[:1700])
m = re.search(r"<meta name=\"keywords\" content=\"([^\"]*)\"", t2); print("keywords:", m.group(1) if m else None)
for pat in [r"tag[^\"']*\.asp[^\"']*", r"keyword=[^\"'&]*", r"company[^\"']*\.asp[^\"']*"]:
    print(pat, sorted(set(re.findall(pat, t2)))[:5])
