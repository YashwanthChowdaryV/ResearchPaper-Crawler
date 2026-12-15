import httpx

base = "https://demo.ojs.keep.pt/index.php/tj4"
article_ids = [26, 27, 28, 29, 30, 32, 33, 34]

with httpx.Client(timeout=30, follow_redirects=True) as client:
    for article_id in article_ids:
        url = f"{base}/article/view/{article_id}"
        try:
            r = client.get(url)
            print(article_id, r.status_code, str(r.url))
        except Exception as e:
            print(article_id, type(e).__name__, str(e))
