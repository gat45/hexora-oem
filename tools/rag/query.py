"""Query the local FTS5 RAG or list the skills/oracles/repos catalog.

Usage:
  python tools/rag/query.py "question" [--top 6] [--type skill|oracle|repo|reverse|tool|profiler|docs]
  python tools/rag/query.py --catalog [skill|oracle|repo|reverse|all] [filtre]
"""
import argparse, re, sqlite3, sys
from pathlib import Path

DEFAULT_DB = Path(r"I:\hexora\hx_knowledge\rag.sqlite")


def tokens(q):
    return [t.lower() for t in re.findall(r"[\w\u00C0-\u017F-]{2,}", q)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="?", default="")
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--top", type=int, default=6)
    ap.add_argument("--type", dest="ctype", default=None)
    ap.add_argument("--catalog", nargs="?", const="all", default=None)
    args = ap.parse_args()
    if not args.db.exists():
        print("missing db; run tools/rag/build_rag.py", file=sys.stderr); return 2
    con = sqlite3.connect(args.db)
    if args.catalog:
        kind = None if args.catalog == "all" else args.catalog
        q = "SELECT kind,name,path,description FROM catalog WHERE 1=1"
        params = []
        if kind:
            q += " AND kind=?"; params.append(kind)
        if args.query:
            q += " AND (name LIKE ? OR description LIKE ? OR path LIKE ?)"
            like = "%" + args.query + "%"; params += [like, like, like]
        q += " ORDER BY kind,name LIMIT 500"
        rows = con.execute(q, params).fetchall()
        print(f"# catalog kind={args.catalog} filtre={args.query!r} rows={len(rows)}")
        for k, n, p, d in rows:
            print(f"- [{k}] {n}  {p}\n    {(d or '')[:220]}")
        return 0
    if not args.query:
        print("missing query"); return 2
    toks = tokens(args.query)
    q_and = " AND ".join('"' + t.replace('"', '""') + '"' for t in toks)
    q_or = " OR ".join('"' + t.replace('"', '""') + '"' for t in toks)
    rows = []
    for expr, mode in ((q_and, "AND"), (q_or, "OR")):
        sql = ("SELECT path, title, catalog_kind, catalog_name, repo, snippet(chunks, 8, '«', '»', ' … ', 18), bm25(chunks) "
               "FROM chunks WHERE chunks MATCH ?")
        params = [expr]
        if args.ctype:
            sql += " AND catalog_kind = ?"; params.append(args.ctype)
        sql += " ORDER BY bm25(chunks) LIMIT ?"; params.append(args.top)
        try:
            rows = con.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            rows = []
        if rows:
            print(f"# mode={mode} type={args.ctype or 'all'} query={args.query!r} hits={len(rows)}")
            break
    if not rows:
        print("no hits")
        return 1
    for i, (path, title, ck, cn, repo, snip, score) in enumerate(rows, 1):
        print(f"\n[{i}] {title}  ({ck}:{cn})  score={score:.3f}\n    {path}\n    {snip}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
