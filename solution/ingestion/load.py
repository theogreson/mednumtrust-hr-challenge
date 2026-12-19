"""Store the documents, their chunks (every strategy of ingestion/chunking.py) and the embeddings in SQL. Search uses "structure"."""
import os
import psycopg
from ingestion.chunking import STRATEGIES
from psycopg.types.json import Jsonb
from ingestion.parse import documents
from ingestion.tables import extract as extract_tables
from rag.embed import MODEL, embed

APP_URL = os.getenv("APP_DATABASE_URL", "postgresql://chatbot_app:change_me@127.0.0.1:5432/mednumtrust")

def load():
    chunks, counts = [], {"documents": 0, "chunks": 0, "payloads_removed": 0}
    with psycopg.connect(APP_URL) as con:
        con.execute("DELETE FROM app.documents")
        for meta, sections, removed in documents():
            con.execute("INSERT INTO app.documents (source_id, title, site, library, file_type, version, status, modified, language, payloads_removed) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (*(meta[k] for k in ("source_id", "title", "site", "library", "file_type", "version", "status", "modified", "language")), removed))
            counts["documents"] += 1; counts["payloads_removed"] += removed
            for t in extract_tables(meta["source_id"], sections):   # document tables as SQL rows (N14)
                con.execute("INSERT INTO app.doc_tables (table_id, source_id, locator, title, columns, n_rows) VALUES (%s,%s,%s,%s,%s,%s)",
                            (t["table_id"], t["source_id"], t["locator"], t["title"], Jsonb(t["columns"]), len(t["rows"])))
                con.cursor().executemany("INSERT INTO app.doc_table_rows (table_id, row_index, cells) VALUES (%s,%s,%s)",
                                         [(t["table_id"], i, Jsonb(r)) for i, r in enumerate(t["rows"])])
                counts["tables"] = counts.get("tables", 0) + 1
            for strategy, cut in STRATEGIES.items():          # all strategies are stored, for the comparison (N11)
                for i, (locator, text) in enumerate(cut(meta["title"], sections)):
                    chunk_id = f"{meta['source_id']}#{i}" if strategy == "structure" else f"{meta['source_id']}#{strategy}-{i}"
                    chunks.append((chunk_id, meta["source_id"], strategy, i, locator, text))
        try:
            vectors = embed(c[-1] for c in chunks) if os.getenv("SKIP_EMBEDDINGS") != "1" else []
        except Exception as e:                  # search still works with words only
            print(f"WARNING: no embeddings ({type(e).__name__}), word search only"); vectors = []
        with con.cursor() as cur:
            cur.executemany("INSERT INTO app.chunks (chunk_id, source_id, strategy, position, locator, content) VALUES (%s,%s,%s,%s,%s,%s)", chunks)
            cur.executemany("INSERT INTO app.chunk_embeddings (chunk_id, model, embedding) VALUES (%s,%s,%s::vector)",
                            [(c[0], MODEL, str(v)) for c, v in zip(chunks, vectors)])
    counts["chunks"] = {s: sum(c[2] == s for c in chunks) for s in STRATEGIES}
    counts["embeddings"] = len(vectors)
    if vectors:
        try:
            from rag.search import fetch_reranker
            fetch_reranker(); counts["reranker"] = "ready"
        except Exception as e:                  # search still works, without reranking
            print(f"WARNING: no reranker ({type(e).__name__})"); counts["reranker"] = "missing"
    return counts
