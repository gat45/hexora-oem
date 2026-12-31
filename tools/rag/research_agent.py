"""Recursive agentic web/arXiv/OpenAlex researcher feeding the local RAG.

- Persistent frontier + seen sets in OUT_DIR (resumable).
- Each task searches OpenAlex (search / cites / refs), arXiv for recent work,
  extracts caveats ("however", "limitation", ...) and enqueues recursive
  citation/keyword tasks up to max_depth.
- Writes sources.jsonl, frontier.json, seen.json and sources/research_<date>.md
  then rebuilds the RAG (optional).
No authentication, no PDFs, no weights, no private data.
"""
import argparse, json, re, sys, time, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

OUT = Path(r"I:\hexora\hx_knowledge\research")
SOURCES_DIR = Path(r"I:\hexora\hx_knowledge\sources")
UA = {"User-Agent": "hexora-research-agent/1.0 (local RAG; mailto:local@example.invalid)"}
ARXIV_NS = {"a": "http://www.w3.org/2005/Atom"}


def get_json(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception as e:
            last = e
            time.sleep(1.2 * (i + 1))
    raise last


def get_text(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=25) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            last = e
            time.sleep(1.2 * (i + 1))
    raise last


def abstract_of(w):
    inv = w.get("abstract_inverted_index") or {}
    if not inv:
        return w.get("title") or ""
    pos = []
    for word, idxs in inv.items():
        for i in idxs:
            pos.append((i, word))
    return " ".join(word for _, word in sorted(pos))


def caveats(text):
    sents = re.split(r"(?<=[.!?])\s+", text)
    keys = ("however", "limitation", "overhead", "bottleneck", "challenge", "but ", "yet ", "fail", "trade-off", "not suitable", "assume")
    return [s.strip() for s in sents if any(k in s.lower() for k in keys)][:3]


def arxiv_search(query, max_results=3):
    url = "http://export.arxiv.org/api/query?" + urllib.parse.urlencode(
        {"search_query": "all:" + query, "start": 0, "max_results": max_results, "sortBy": "relevance"})
    try:
        root = ET.fromstring(get_text(url))
    except Exception:
        return []
    out = []
    for e in root.findall("a:entry", ARXIV_NS):
        title = " ".join(e.findtext("a:title", "", ARXIV_NS).split())
        summ = " ".join(e.findtext("a:summary", "", ARXIV_NS).split())
        link = e.findtext("a:id", "", ARXIV_NS)
        pub = (e.findtext("a:published", "", ARXIV_NS) or "")[:10]
        authors = [a.findtext("a:name", "", ARXIV_NS) for a in e.findall("a:author", ARXIV_NS)]
        out.append(dict(id=link, source="arxiv", title=title, year=pub[:4], date=pub,
                        authors=authors[:8], url=link, abstract=summ, doi="",
                        caveats=caveats(summ)))
    return out


def openalex_work(w, source="openalex", origin=""):
    ab = abstract_of(w)
    doi = (w.get("doi") or "").replace("https://doi.org/", "")
    loc = ((w.get("primary_location") or {}).get("source") or {}).get("display_name") or ""
    authors = [a.get("author", {}).get("display_name", "") for a in (w.get("authorships") or [])][:8]
    concepts = [c.get("display_name", "") for c in (w.get("concepts") or [])][:6]
    return dict(id=w.get("id") or "", source=source, title=w.get("display_name") or w.get("title") or "",
                year=str(w.get("publication_year") or ""), date=str(w.get("publication_date") or ""),
                authors=authors, venue=loc, url=w.get("doi") or w.get("id") or "",
                doi=doi, cited_by_count=w.get("cited_by_count", 0),
                concepts=concepts, abstract=ab, caveats=caveats(ab),
                referenced_works=w.get("referenced_works") or [], origin=origin)


def canonical(rec):
    if rec.get("doi"):
        return "doi:" + rec["doi"].lower()
    if rec.get("id"):
        return rec["id"]
    return "title:" + re.sub(r"\W+", "", (rec.get("title") or "").lower())[:120]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", action="append", default=[])
    ap.add_argument("--max-depth", type=int, default=2)
    ap.add_argument("--max-tasks", type=int, default=18)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--sources-dir", type=Path, default=SOURCES_DIR)
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--no-rag", action="store_true")
    args = ap.parse_args()
    seeds = args.seed or [
        "speculative decoding efficiency acceptance rate adaptive draft length",
        "mixture of experts expert offloading cache SSD inference",
        "heterogeneous NPU GPU CPU scheduling LLM inference",
        "on-device LLM Snapdragon Hexagon NPU inference",
        "deterministic greedy speculative decoding batch size numerical rounding",
    ]
    args.out.mkdir(parents=True, exist_ok=True)
    args.sources_dir.mkdir(parents=True, exist_ok=True)
    fpath, spath, kpath = args.out / "frontier.json", args.out / "seen.json", args.out / "sources.jsonl"
    if args.reset:
        for p in (fpath, spath, kpath):
            p.unlink(missing_ok=True)
    frontier = json.loads(fpath.read_text(encoding="utf-8")) if fpath.exists() else []
    seen = json.loads(spath.read_text(encoding="utf-8")) if spath.exists() else {}
    if not frontier and not seen:
        for s in seeds:
            frontier.append(dict(kind="search", query=s, depth=0, origin="seed"))
    processed = 0
    while frontier and processed < args.max_tasks:
        task = frontier.pop(0)
        processed += 1
        depth = int(task.get("depth", 0))
        origin = task.get("origin", "")
        print(f"[{processed}/{args.max_tasks}] depth={depth} {task.get('kind')} {task.get('query') or task.get('work_id')}", flush=True)
        recs = []
        try:
            if task.get("kind") == "search":
                q = task["query"]
                u = ("https://api.openalex.org/works?search=" + urllib.parse.quote(q) +
                     "&per-page=4&sort=cited_by_count:desc")
                data = get_json(u)
                recs = [openalex_work(w, origin="search:" + q) for w in data.get("results", [])[:4]]
                if depth < args.max_depth:
                    recs += arxiv_search(q, 2)
            elif task.get("kind") == "cites":
                wid = task["work_id"].rsplit("/", 1)[-1]
                u = ("https://api.openalex.org/works?filter=cites:" + wid +
                     "&per-page=3&sort=cited_by_count:desc")
                data = get_json(u)
                recs = [openalex_work(w, origin="cites:" + wid) for w in data.get("results", [])[:3]]
            elif task.get("kind") == "refs":
                ids = task.get("ids") or []
                if ids:
                    ids = [x.rsplit("/", 1)[-1] for x in ids][:4]
                    u = "https://api.openalex.org/works?filter=openalex_id:" + "|".join(ids) + "&per-page=4"
                    data = get_json(u)
                    recs = [openalex_work(w, origin="refs:" + task.get("work_id", "")) for w in data.get("results", [])]
        except Exception as e:
            print("  fetch error:", e, flush=True)
        new_count = 0
        for rec in recs:
            if not rec.get("title"):
                continue
            key = canonical(rec)
            if key in seen:
                continue
            rec["depth"] = depth
            rec["origin_chain"] = origin
            seen[key] = {"title": rec["title"], "depth": depth}
            with kpath.open("a", encoding="utf-8") as fp:
                fp.write(json.dumps(rec, ensure_ascii=False) + "\n")
            new_count += 1
            # recursive expansion: citations + references of the strongest works
            if depth < args.max_depth and rec.get("id", "").startswith("https://openalex.org/W") and new_count <= 2:
                frontier.append(dict(kind="cites", work_id=rec["id"], depth=depth + 1,
                                     origin=origin + " -> cites(" + rec["title"][:60] + ")"))
                if rec.get("referenced_works"):
                    frontier.append(dict(kind="refs", work_id=rec["id"], ids=rec["referenced_works"][:4],
                                         depth=depth + 1, origin=origin + " -> refs(" + rec["title"][:60] + ")"))
        print(f"  new={new_count} frontier={len(frontier)} seen={len(seen)}", flush=True)
        fpath.write_text(json.dumps(frontier, ensure_ascii=False, indent=1), encoding="utf-8")
        spath.write_text(json.dumps(seen, ensure_ascii=False, indent=1), encoding="utf-8")
        time.sleep(0.5)
    # Rebuild human-readable sourced digest for RAG indexing
    allrecs = []
    if kpath.exists():
        for line in kpath.read_text(encoding="utf-8").splitlines():
            try:
                allrecs.append(json.loads(line))
            except Exception:
                pass
    lines = ["# Agent de recherche récursif — sources (RAG local)", "",
             f"Date: {date.today().isoformat()} ; sources: {len(allrecs)} ; tâches traitées: {processed}", "",
             "Résultats externes = pistes à auditer, pas des mesures CPH2747.", ""]
    for i, r in enumerate(sorted(allrecs, key=lambda x: (-int(x.get("cited_by_count") or 0), x.get("title") or "")), 1):
        lines += [f"## {i}. {r.get('title')}",
                  f"- source: {r.get('source')} ; année: {r.get('year')} ; cité: {r.get('cited_by_count', 0)} ; depth: {r.get('depth')}",
                  f"- auteurs: {', '.join(r.get('authors') or [])}",
                  f"- url: {r.get('url')} ({r.get('doi') or ''})",
                  f"- origine: {r.get('origin_chain')}",
                  f"- champs: {', '.join(r.get('concepts') or [])}",
                  f"- résumé: {(r.get('abstract') or '')[:1100]}"]
        if r.get("caveats"):
            lines.append("- limites/alertes: " + " | ".join(r["caveats"]))
        lines.append("")
    md = args.sources_dir / "research_agent_digest.md"
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"WROTE {md} ({len(allrecs)} records) frontier_left={len(frontier)}", flush=True)
    if not args.no_rag:
        import subprocess
        subprocess.run([sys.executable, "-B", "-u", "-X", "utf8",
                        str(Path(__file__).with_name("build_rag.py"))], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
