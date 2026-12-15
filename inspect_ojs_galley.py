import httpx
from bs4 import BeautifulSoup
from urllib.parse import urljoin

urls = [
    "https://demo.ojs.keep.pt/index.php/tj4/article/view/26/22",
    "https://demo.ojs.keep.pt/index.php/tj4/article/view/34/29",
]

with httpx.Client(
    follow_redirects=True,
    timeout=30,
    headers={"User-Agent": "Mozilla/5.0"}
) as client:

    for url in urls:
        response = client.get(url)
        soup = BeautifulSoup(response.text, "lxml")

        print("\n" + "=" * 75)
        print("GALLEY:", url)
        print("STATUS:", response.status_code)

        print("\nPDF METADATA:")
        for meta in soup.select('meta[name="citation_pdf_url"]'):
            print("PDF URL:", meta.get("content"))

        print("\nLINKS:")
        for a in soup.find_all("a", href=True):
            href = urljoin(str(response.url), a["href"])
            text = a.get_text(" ", strip=True)
            print(text[:100], "->", href)

        print("\nEMBEDDED DOCUMENTS:")
        for tag in soup.select("iframe[src], embed[src], object[data]"):
            print(tag.name, tag.get("src") or tag.get("data"))

        print("\nFORMS:")
        for form in soup.find_all("form"):
            print("ACTION:", urljoin(str(response.url), form.get("action", "")))
            print("METHOD:", form.get("method", "GET"))
