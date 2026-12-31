"""Build local BM25/FTS5 RAG over Hexora docs/tools, all discovered git repos,
skills, oracles/profilers, reverse folders, memoirMd/ToRc/Inkling and sourced notes.

DB lives outside Git: I:/hexora/hx_knowledge/rag.sqlite
Usage: python tools/rag/build_rag.py [--db PATH] [--extra-dir DIR ...]
"""
import argparse, hashlib, json, os, re, sqlite3, subprocess, sys, time
from pathlib import Path

DEFAULT_DB = Path(r"I:\hexora\hx_knowledge\rag.sqlite")
ROOT = Path(r"I:\hexora")
REPO_SCAN_ROOTS = [Path(r"I:\hexora"), Path(r"E:\ToRc-Android")]
SKILL_SCAN_ROOTS = [
    Path(r"C:\Users\videl\.agents\skills"),
    Path(r"C:\Users\videl\.config\opencode\skills"),
    Path(r"C:\Users\videl\.claude\skills"),
    Path(r"I:\hexora\hexora-hx54\.opencode\skills"),
]
DOC_EXT = {".md", ".txt", ".rst"}
CODE_EXT = {".py", ".ps1", ".sh", ".blood", ".kt", ".java", ".cpp", ".h", ".hpp", ".json", ".jsonl", ".toml", ".yml", ".yaml"}
REPO_DOC_GLOBS = ["README*", "readme*", "AGENTS.md", "CLAUDE.md", "SPEC.md", "TODO*", "GUIDE.md"]
REPO_DIRS = ["docs", "reports", "report", "skills", ".opencode/skills", ".agents/skills"]
REPO_TOOL_DIRS = ["tools", "scripts"]
SKIP_PARTS = {"__pycache__", ".git", "node_modules", ".gradle", "build", ".cxx", ".kotlin", "raw", "third_party", "vendor", ".venv", "venv"}
MAX_FILE = 1_000_000
MAX_CHUNKS_PER_DOC = 400

# explicit high-value docs/tools (also included even if not under a git repo)
EXPLICIT_ROOTS = [
    (Path(r"I:\hexora\hexora-hx54\docs"), "hexora-hx54-docs", "docs"),
    (Path(r"I:\hexora\hexora-hx53\docs"), "hexora-hx53-docs", "docs"),
    (Path(r"I:\hexora\hexora-hx55-a\docs"), "hexora-hx55-a-docs", "docs"),
    (Path(r"I:\hexora\hexora-hx55-b\docs"), "hexora-hx55-b-docs", "docs"),
    (Path(r"I:\hexora\hexora-npu-gpu\docs"), "hexora-npu-gpu-docs", "docs"),
    (Path(r"I:\hexora\hexora-hx54\tools"), "hexora-hx54-tools", "tool"),
    (Path(r"I:\hexora\hexora-hx54\tools\rag"), "rag-tools", "rag"),
    (Path(r"I:\hexora\hexora-hx54\tools\hx57"), "hexora-hx57", "tool"),
    (Path(r"I:\hexora\hexora-hx54\tools\blood_oracle"), "blood-oracle", "oracle"),
    (Path(r"I:\hexora\reverse-mobiinfer-0.5.15\analysis"), "reverse-mobiinfer-0515", "reverse"),
    (Path(r"I:\hexora\reverse-mobiinfer-0.5.15\README.md"), "reverse-mobiinfer-0515", "reverse"),
    (Path(r"I:\hexora\reverse-mobiinfer-0.5.15-debug\README.md"), "reverse-mobiinfer-0515-debug", "reverse"),
    (Path(r"I:\hexora\inkling-2-mini-master\reports"), "inkling-reports", "docs"),
    (Path(r"I:\hexora\inkling-2-mini-master\README.md"), "inkling", "docs"),
    (Path(r"I:\hexora\inkling-2-mini-master\PLAN_INKLING_20261206.md"), "inkling", "docs"),
    (Path(r"I:\hexora\inkling-2-mini-master\PLAN_ORDONNE_20261206.md"), "inkling", "docs"),
    (Path(r"E:\ToRc-Android\AGENTS.md"), "torc", "docs"),
    (Path(r"E:\ToRc-Android\GUIDE.md"), "torc", "docs"),
    (Path(r"E:\ToRc-Android\SPEC.md"), "torc", "docs"),
    (Path(r"E:\ToRc-Android\TODO_SM8850.md"), "torc", "docs"),
    (Path(r"E:\ToRc-Android\docs"), "torc-docs", "docs"),
    (Path(r"E:\memoirMd-main\rapports\PLAN_RUNTIME_GOVERNOR_20260825.md"), "memoirMd", "docs"),
    (Path(r"E:\memoirMd-main\rapports\PROFILE_Q5_K_M_SM8850_COMPLETE.md"), "memoirMd", "docs"),
    (Path(r"E:\memoirMd-main\rapports\PROFILING_Q4_VS_Q5_2026-08-23.md"), "memoirMd", "docs"),
    (Path(r"E:\memoirMd-main\rapports\SYNTHESE_PROFILAGE_V81_QAIRT_248.md"), "memoirMd", "docs"),
    (Path(r"E:\memoirMd-main\rapports\geniex_harness\docs_onesplus"), "memoirMd-onesplus", "docs"),
    (Path(r"E:\memoirMd-main\pipeline-indexation\governor"), "memoirMd-governor", "tool"),
    (Path(r"E:\memoirMd-main\rapports\tools\STAIR.md"), "memoirMd", "docs"),
    (Path(r"E:\memoirMd-main\rapports\reverse_npu"), "reverse_npu", "oracle"),
    (Path(r"E:\memoirMd-main\rapports\oracle-skill-lab"), "oracle-skill-lab", "oracle"),
    (Path(r"E:\memoirMd-main\rapports\profiler-v3-repo"), "profiler-v3", "profiler"),
    (Path(r"E:\memoirMd-main\rapports\profiler_v3_complet_2026-09-19"), "profiler-v3", "profiler"),
    (Path(r"C:\Users\videl\.agents\skills"), "agents-skills", "skill"),
    (Path(r"C:\Users\videl\.config\opencode\skills"), "opencode-skills", "skill"),
    (Path(r"I:\hexora\hexora-hx54\.opencode\skills"), "hexora-skills", "skill"),
    (Path(r"I:\hexora\hx_knowledge\sources"), "knowledge-sources", "docs"),
]


def sha(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def chunk_markdown(text, target=1400, overlap=120):
    lines = text.splitlines()
    chunks, cur, size = [], [], 0
    for line in lines:
        if line.startswith("#") and cur and size > target * 0.5:
            chunks.append("\n".join(cur)); cur, size = [], 0
        cur.append(line); size += len(line) + 1
        if size >= target:
            chunks.append("\n".join(cur)); cur, size = [], 0
    if cur:
        chunks.append("\n".join(cur))
    out = []
    for c in chunks:
        c = c.strip()
        if not c:
            continue
        if len(c) > target * 2:
            for i in range(0, len(c), target):
                part = c[i:i + target + overlap].strip()
                if part:
                    out.append(part)
        else:
            out.append(c)
    return out[:MAX_CHUNKS_PER_DOC]


def title_of(text, fallback):
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("#") and not s.startswith("---"):
            t = s.lstrip("#").strip()
            if t:
                return t[:160]
    return fallback


def parse_frontmatter(text, fallback):
    name, desc = fallback, ""
    if text.startswith("---"):
        m = re.match(r"---\s*\n(.*?)\n---", text, re.S)
        if m:
            fm = m.group(1)
            mn = re.search(r"^\s*name:\s*(.+)$", fm, re.M)
            md = re.search(r"^\s*description:\s*(.+)$", fm, re.M | re.S)
            if mn:
                name = mn.group(1).strip().strip('"\'')
            if md:
                desc = " ".join(md.group(1).split())[:500]
    return name, desc


def iter_files(root):
    if root.is_file():
        if root.suffix.lower() in DOC_EXT | CODE_EXT and root.stat().st_size <= MAX_FILE:
            yield root
        return
    if not root.is_dir():
        return
    for p in sorted(root.rglob("*")):
        try:
            if not p.is_file() or p.suffix.lower() not in (DOC_EXT | CODE_EXT):
                continue
            if p.stat().st_size > MAX_FILE:
                continue
            if any(part in SKIP_PARTS for part in p.parts):
                continue
            yield p
        except OSError:
            continue


def discover_repos():
    repos = {}
    for root in REPO_SCAN_ROOTS:
        if not root.exists():
            continue
        for base, dirs, files in os.walk(root):
            depth = len(Path(base).relative_to(root).parts)
            if depth > 4:
                dirs[:] = []
                continue
            if any(d in SKIP_PARTS for d in Path(base).parts):
                dirs[:] = []
                continue
            if ".git" in dirs or ".git" in files:
                p = Path(base)
                try:
                    top = subprocess.run(["git", "-C", str(p), "rev-parse", "--show-toplevel"],
                                         capture_output=True, text=True, timeout=10).stdout.strip()
                    if not top:
                        continue
                    tp = Path(top).resolve()
                    if str(tp) in repos:
                        dirs[:] = []
                        continue
                    br = subprocess.run(["git", "-C", str(tp), "rev-parse", "--abbrev-ref", "HEAD"],
                                        capture_output=True, text=True, timeout=10).stdout.strip()
                    commit = subprocess.run(["git", "-C", str(tp), "rev-parse", "--short", "HEAD"],
                                            capture_output=True, text=True, timeout=10).stdout.strip()
                    date = subprocess.run(["git", "-C", str(tp), "log", "-1", "--format=%cI"],
                                          capture_output=True, text=True, timeout=10).stdout.strip()
                    remote = subprocess.run(["git", "-C", str(tp), "remote", "get-url", "fork"],
                                            capture_output=True, text=True, timeout=10).stdout.strip()
                    if not remote:
                        remote = subprocess.run(["git", "-C", str(tp), "remote", "get-url", "origin"],
                                                capture_output=True, text=True, timeout=10).stdout.strip()
                    remote = re.sub(r"https?://[^@/]+@", "https://", remote)
                    repos[str(tp)] = dict(path=str(tp), name=tp.name, branch=br, commit=commit,
                                          date=date, remote=remote)
                    dirs[:] = []
                except Exception:
                    pass
    return repos


def collect_repo_files(repo_path):
    rp = Path(repo_path)
    out = []
    for pat in REPO_DOC_GLOBS:
        out += list(rp.glob(pat))
    for d in REPO_DIRS:
        dd = rp / d
        if dd.is_dir():
            for p in dd.rglob("*"):
                if p.is_file() and p.suffix.lower() in (DOC_EXT | CODE_EXT) and p.stat().st_size <= MAX_FILE:
                    if not any(part in SKIP_PARTS for part in p.parts):
                        out.append(p)
    for d in REPO_TOOL_DIRS:
        dd = rp / d
        if dd.is_dir():
            for p in dd.rglob("*"):
                if p.is_file() and p.suffix.lower() in (DOC_EXT | CODE_EXT) and p.stat().st_size <= MAX_FILE:
                    if not any(part in SKIP_PARTS for part in p.parts):
                        out.append(p)
    return out


def discover_skills():
    found = {}
    roots = list(SKILL_SCAN_ROOTS)
    for r in [Path(r"I:\hexora"), Path(r"E:\ToRc-Android")]:
        if not r.exists():
            continue
        for base, dirs, files in os.walk(r):
            depth = len(Path(base).relative_to(r).parts)
            if depth > 4:
                dirs[:] = []
                continue
            for d in list(dirs):
                if d in (".opencode", ".agents"):
                    cand = Path(base) / d / "skills"
                    if cand.is_dir():
                        roots.append(cand)
            dirs[:] = [d for d in dirs if d not in ("node_modules", "build", ".cxx", "vendor", "third_party", ".gradle")]
    for root in roots:
        if not root.is_dir():
            continue
        for p in root.rglob("SKILL.md"):
            if any(part in SKIP_PARTS for part in p.parts):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            name, desc = parse_frontmatter(text, p.parent.name)
            key = str(p.resolve())
            found[key] = dict(name=name, desc=desc, path=str(p), root=str(root))
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = ap.parse_args()
    db = args.db
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.exists():
        db.unlink()
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE catalog(id INTEGER PRIMARY KEY, kind TEXT, name TEXT, path TEXT, description TEXT, meta TEXT, sha TEXT)")
    con.execute("CREATE TABLE docs(id INTEGER PRIMARY KEY, source TEXT, kind TEXT, path TEXT, title TEXT, sha TEXT, size INTEGER, catalog_kind TEXT, catalog_name TEXT, repo TEXT)")
    con.execute("CREATE VIRTUAL TABLE chunks USING fts5(doc_id UNINDEXED, source UNINDEXED, path UNINDEXED, kind UNINDEXED, catalog_kind UNINDEXED, catalog_name UNINDEXED, repo UNINDEXED, title, content, tokenize='unicode61 remove_diacritics 2')")
    seen_docs = set()
    seen_chunks = set()
    stats = {"docs": 0, "chunks": 0}
    catalog_seen = set()

    def add_catalog(kind, name, path, desc="", meta=None, sha_val=""):
        key = (kind, name, str(path))
        if key in catalog_seen:
            return
        catalog_seen.add(key)
        con.execute("INSERT INTO catalog(kind,name,path,description,meta,sha) VALUES(?,?,?,?,?,?)",
                    (kind, name, str(path), desc[:800], json.dumps(meta or {}, ensure_ascii=False), sha_val))

    def index_file(p, source, catalog_kind, catalog_name, repo="", title_override=None):
        try:
            p = Path(p).resolve()
            if not p.is_file() or p.stat().st_size > MAX_FILE:
                return
            if any(part in SKIP_PARTS for part in p.parts):
                return
            text = p.read_text(encoding="utf-8", errors="replace")
            if not text.strip():
                return
            h = sha(text)
            if (h, source) in seen_docs:
                return
            seen_docs.add((h, source))
            title = title_override or title_of(text, p.stem)
            cur = con.execute("INSERT INTO docs(source,kind,path,title,sha,size,catalog_kind,catalog_name,repo) VALUES(?,?,?,?,?,?,?,?,?)",
                              (source, p.suffix.lstrip("."), str(p), title, h, len(text), catalog_kind, catalog_name, repo))
            doc_id = cur.lastrowid
            n = 0
            for chunk in chunk_markdown(text):
                ch = sha(chunk)
                # keep duplicate provenance out of FTS but allow same text in another doc
                if (ch, source) in seen_chunks:
                    continue
                seen_chunks.add((ch, source))
                con.execute("INSERT INTO chunks(doc_id,source,path,kind,catalog_kind,catalog_name,repo,title,content) VALUES(?,?,?,?,?,?,?,?,?)",
                            (doc_id, source, str(p), p.suffix.lstrip("."), catalog_kind, catalog_name, repo, title, chunk))
                n += 1
            stats["docs"] += 1; stats["chunks"] += n
        except Exception as e:
            pass

    # 1. explicit docs/tools/skills/reverse
    seen_paths = set()
    for root, source, ckind in EXPLICIT_ROOTS:
        if not root.exists():
            continue
        if ckind == "skill" and root.name == "skills":
            for sp in sorted(root.rglob("SKILL.md")):
                try:
                    txt = sp.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue
                name, desc = parse_frontmatter(txt, sp.parent.name)
                add_catalog("skill", name, str(sp), desc, {"root": str(root)}, sha(txt))
                for f in iter_files(sp.parent):
                    rp = str(f.resolve())
                    if rp in seen_paths: continue
                    seen_paths.add(rp)
                    index_file(f, source, "skill", name, title_override=name if f.name == "SKILL.md" else None)
            continue
        for p in iter_files(root):
            rp = str(p.resolve())
            if rp in seen_paths: continue
            seen_paths.add(rp)
            index_file(p, source, ckind, source)

    # 2. skills registry + docs (frontmatter catalog)
    skills = discover_skills()
    for spath, meta in skills.items():
        txt = Path(spath).read_text(encoding="utf-8", errors="replace")
        add_catalog("skill", meta["name"], spath, meta["desc"], {"root": meta["root"]}, sha(txt))
        for f in iter_files(Path(spath).parent):
            rp = str(f.resolve())
            if rp in seen_paths: continue
            seen_paths.add(rp)
            index_file(f, "skills", "skill", meta["name"], title_override=meta["name"] if f.name == "SKILL.md" else None)
    print(f"skills catalog={len(skills)}", flush=True)

    # 3. all git repos: metadata + key docs/tools; repo files get catalog_kind=repo
    repos = discover_repos()
    for path, meta in sorted(repos.items()):
        add_catalog("repo", meta["name"], path, f"git {meta['branch']} {meta['commit']} {meta['date']} {meta['remote']}", meta)
        for f in collect_repo_files(path):
            rp = str(f.resolve())
            if rp in seen_paths: continue
            seen_paths.add(rp)
            index_file(f, "git-repo", "repo", meta["name"], repo=path)
    print(f"repos catalog={len(repos)}", flush=True)

    # 4. explicit oracles/tools catalog (files in tools dirs + reverse dirs)
    oracle_files = []
    for base in [Path(r"I:\hexora\hexora-hx54\tools"), Path(r"E:\memoirMd-main\rapports\reverse_npu"),
                 Path(r"E:\memoirMd-main\rapports\oracle-skill-lab"), Path(r"E:\memoirMd-main\rapports\profiler-v3-repo")]:
        if base.is_dir():
            for p in base.rglob("*"):
                if p.is_file() and p.suffix.lower() in (".py", ".ps1", ".blood", ".md", ".sh", ".json") and p.stat().st_size <= MAX_FILE:
                    if not any(part in SKIP_PARTS for part in p.parts):
                        oracle_files.append(p)
    for p in oracle_files:
        txt = ""
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            pass
        first = ""
        for line in txt.splitlines()[:8]:
            s = line.strip().strip('"\'#')
            if s and not s.startswith("import ") and not s.startswith("from "):
                first = s[:300]; break
        kind = "oracle" if any(k in p.name.lower() or k in str(p.parent).lower() for k in ("oracle", "blood", "verify", "probe", "efficiency", "cache_")) else "tool"
        if "profiler" in str(p).lower(): kind = "profiler"
        if "reverse_npu" in str(p): kind = "oracle"
        add_catalog(kind, p.name, str(p), first, {"dir": str(p.parent)})

    # 5. reverse folders discovery (catalog + docs)
    rev_dirs = []
    for base, dirs, files in os.walk(ROOT):
        depth = len(Path(base).relative_to(ROOT).parts)
        if depth > 2:
            dirs[:] = []; continue
        if "reverse" in Path(base).name.lower():
            rev_dirs.append(Path(base)); dirs[:] = []
    for rd in rev_dirs:
        add_catalog("reverse", rd.name, str(rd), "dossier de reverse engineering")
        for f in iter_files(rd):
            rp = str(f.resolve())
            if rp in seen_paths: continue
            seen_paths.add(rp)
            index_file(f, "reverse", "reverse", rd.name)
    print(f"reverse_dirs={len(rev_dirs)} total docs={stats['docs']} chunks={stats['chunks']}", flush=True)
    con.commit()
    con.close()
    print(f"DONE db={db} docs={stats['docs']} chunks={stats['chunks']} catalog={len(catalog_seen)}", flush=True)


if __name__ == "__main__":
    main()
