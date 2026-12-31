"""Fetch arXiv search results into sourced markdown notes (no PDFs, no weights).

Usage: python tools/rag/fetch_arxiv.py --out I:/hexora/hx_knowledge/sources
"""
import argparse, json, re, time, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from pathlib import Path

QUERIES = [
    ("speculative decoding efficiency acceptance", 'all:"speculative decoding" AND (all:efficiency OR all:acceptance)'),
    ("MoE expert offloading cache LLM inference", 'all:"mixture of experts" AND (all:offloading OR all:cache) AND all:inference'),
    ("heterogeneous NPU GPU CPU LLM inference scheduling", '(all:NPU OR all:"Snapdragon") AND all:LLM AND (all:inference OR all:scheduling)'),
    ("on-device LLM inference mobile NPU", 'all:"on-device" AND all:"large language model" AND (all:NPU OR all:mobile)'),
    ("speculative decoding verification tree draft", 'all:"speculative decoding" AND (all:tree OR all:verification OR all:draft)'),
]
NS = {"a": "http://www.w3.org/2005/Atom"}


def fetch(q, max_results=6):
    url = "http://export.arxiv.org/api/query?" + urllib.parse.urlencode(
        {"search_query": q, "start": 0, "max_results": max_results, "sortBy": "relevance"})
    req = urllib.request.Request(url, headers={"User-Agent": "hexora-rag/1.0"})
    data = urllib.request.urlopen(req, timeout=40).read()
    root = ET.fromstring(data)
    out = []
    for e in root.findall("a:entry", NS):
        title = " ".join(e.findtext("a:title", "", NS).split())
        summ = " ".join(e.findtext("a:summary", "", NS).split())
        link = e.findtext("a:id", "", NS)
        pub = (e.findtext("a:published", "", NS) or "")[:10]
        authors = [a.findtext("a:name", "", NS) for a in e.findall("a:author", NS)]
        out.append(dict(title=title, summary=summ, url=link, published=pub, authors=authors[:5]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path(r"I:\hexora\hx_knowledge\sources"))
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    seen = set()
    lines = ["# Veille arXiv (RAG local)", "", "Collecte automatique via export.arxiv.org/api/query. "
             "Résultats externes = pistes à auditer, pas des mesures CPH2747.", ""]
    for label, q in QUERIES:
        lines.append(f"## Requête : {label}")
        lines.append(f"`{q}`")
        try:
            items = fetch(q)
        except Exception as e:
            lines.append(f"- erreur fetch: {e}")
            continue
        for it in items:
            if it["url"] in seen:
                continue
            seen.add(it["url"])
            lines.append(f"\n### {it['title']}")
            lines.append(f"- {it['published']} — {', '.join(it['authors'])}")
            lines.append(f"- {it['url']}")
            lines.append(f"- Résumé: {it['summary'][:900]}")
        time.sleep(1.2)
    (args.out / "arxiv_veille_20261231.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote", args.out / "arxiv_veille_20261231.md", "items", len(seen))


if __name__ == "__main__":
    main()
