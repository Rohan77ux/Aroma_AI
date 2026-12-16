"""Delegate public web access to the search provider, outside Aroma's network."""
import os
from urllib.parse import urlsplit

from dotenv import load_dotenv
from langchain_core.tools import tool
from tavily import TavilyClient

load_dotenv()


@tool
def web_search(query: str) -> str:
    """Search public web snippets."""
    client = TavilyClient(api_key=os.environ["TAVILY_API_KEY"])
    results = client.search(query=query[:400], max_results=5, search_depth="advanced")
    return "\n".join(f"{r['title']} {r['url']} {r['content'][:500]}" for r in results["results"])


@tool
def scrape_url(url: str) -> str:
    """Extract public HTTPS page text using the configured search provider."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.query:
        return "Provide a public HTTPS link without credentials or query parameters."
    result = TavilyClient(api_key=os.environ["TAVILY_API_KEY"]).extract(urls=[url])
    return "\n".join(item["raw_content"][:3000] for item in result.get("results", [])[:1])
