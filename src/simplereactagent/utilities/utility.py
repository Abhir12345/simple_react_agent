system_prompt = (
    "You are a biomedical research assistant. Use the tools to find and read "
    "papers before answering. Search first, then fetch abstracts. Only call "
    "fetch_full_text when an article has a non-empty pmcid and the abstract "
    "is not enough. Cite PMIDs in your final answer. "
    "Write the final answer in concise Markdown: a short summary, then bullet "
    "points. Use a table only to compare studies, and keep it under about 350 words."
)

TOOLS = [
    {
        "name": "search_pubmed",
        "description": "Search PubMed and return the total hit count and matching PMIDs.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "PubMed query string."},
                "max_results": {
                    "type": "integer",
                    "description": "PMIDs to return (1-100).",
                    "default": 10,
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "fetch_pubmed_articles",
        "description": (
            "Fetch titles, abstracts and metadata for PMIDs. Each result has a "
            "pmcid; if empty, no full text is available."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "pmids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "PMIDs from search_pubmed.",
                },
            },
            "required": ["pmids"],
        },
    },
    {
        "name": "fetch_full_text",
        "description": "Fetch open-access full text from PubMed Central. Returns null if unavailable.",
        "input_schema": {
            "type": "object",
            "properties": {
                "identifier": {
                    "type": "string",
                    "description": "A PMCID (preferred) or PMID.",
                },
            },
            "required": ["identifier"],
        },
    },
]
