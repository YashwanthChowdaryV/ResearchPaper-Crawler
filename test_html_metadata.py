
from app.html_metadata_extractor import extract_html_metadata


sample_html = """

<html>
<head>
    <meta name="citation_title"
          content="An Example Research Article">


<meta name="citation_author"
          content="Alice Smith">

<meta name="citation_author"
          content="Robert Johnson">

<meta name="citation_doi"
          content="10.1234/example.2026.001">

<meta name="citation_publication_date"
          content="2026/05/20">

<meta name="citation_journal_title"
          content="International Journal of Research">

<meta name="citation_abstract"
          content="This study examines an example research problem and presents its findings.">

<meta name="citation_keywords"
          content="machine learning, research">

<link rel="canonical"
          href="https://example.org/article/view/123">

</head>
<body>
    <h1>An Example Research Article</h1>
</body>
</html>
"""


result = extract_html_metadata(
sample_html,
"https://example.org/article/view/123",
)

print("TITLE:", result["title"])
print("DOI:", result["doi"])
print("AUTHORS:", result["authors"])
print("ABSTRACT:", result["abstract"])
print("YEAR:", result["publication_year"])
print("KEYWORDS:", result["keywords"])
print("FIELDS:", result["fields"])
