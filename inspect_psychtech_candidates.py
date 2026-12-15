
import asyncio
import httpx

from app.ojs import OJSCrawler


JOURNAL_URL = (
    "https://www.psychtech-journal.com/"
    "index.php/psychTech/issue/view/16"
)


async def main():
    crawler = OJSCrawler()

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=30,
        headers={
            "User-Agent": "Mozilla/5.0 Chrome/120 Safari/537.36"
        },
    ) as client:

        # Discover articles from the issue page
        response = await client.get(JOURNAL_URL)
        print("ISSUE STATUS:", response.status_code)
        print("ISSUE URL:", response.url)

        # Inspect the crawler's actual candidate collection method
        articles = await crawler.discover_articles(
            JOURNAL_URL,
            client
        )

        print("\nARTICLES FOUND:", len(articles))

        for index, article in enumerate(articles, 1):
            print(f"\nARTICLE {index}: {article}")

            article_url = (
                article if isinstance(article, str)
                else article.get("url", "")
            )

            if not article_url:
                continue

            page = await client.get(article_url)

            print("ARTICLE STATUS:", page.status_code)

            candidates = await crawler.collect_pdf_candidates(
                str(page.url),
                page.text
            )

            for candidate in candidates:
                if isinstance(candidate, dict):
                    candidate_url = (
                        candidate.get("url")
                        or candidate.get("pdf_url")
                        or ""
                    )
                else:
                    candidate_url = str(candidate)

                if not candidate_url:
                    continue

                try:
                    result = await client.get(candidate_url)

                    content = result.content
                    is_pdf = content.startswith(b"%PDF-")

                    print("\n  CANDIDATE:", candidate_url)
                    print("  STATUS:", result.status_code)
                    print("  FINAL URL:", result.url)
                    print(
                        "  CONTENT TYPE:",
                        result.headers.get("content-type")
                    )
                    print(
                        "  CONTENT LENGTH:",
                        len(content)
                    )
                    print(
                        "  PDF SIGNATURE:",
                        is_pdf
                    )
                    print(
                        "  CONTENT DISPOSITION:",
                        result.headers.get("content-disposition")
                    )

                except Exception as exc:
                    print("\n  CANDIDATE:", candidate_url)
                    print("  REQUEST ERROR:", repr(exc))


if __name__ == "__main__":
    asyncio.run(main())
