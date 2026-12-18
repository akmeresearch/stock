import sys; sys.path.insert(0, "scripts")
from deal_watch import google_news, resolve
heads = google_news("펩트론 when:1d", "ko")
print(len(heads), "items")
for h in heads[:6]:
    print("\n-", h["source"], "|", h["title"][:70]); print("  raw :", h["link"][:110]); 
    try: print("  rsl :", resolve(h["link"])[:140])
    except Exception as e: print("  rsl ERR", e)
