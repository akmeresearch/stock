import sys; sys.path.insert(0, "scripts")
from deal_watch import google_news, resolve
heads = google_news("펩트론 when:1d", "ko")
print(len(heads), "items")
for h in heads[:6]:
    print("-", h["source"], "|", h["title"][:60]); print("  ->", resolve(h["link"])[:150])
