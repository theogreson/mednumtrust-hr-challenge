"""Store the documents, their sections and the embeddings in SQL. Strategy "structure": one chunk per titled section."""
import os
import psycopg
from ingestion.parse import documents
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
            for i, s in enumerate(sections):
                chunks.append((f"{meta['source_id']}#{i}", meta["source_id"], "structure", i, s["locator"], f"{meta['title']} > {s['title']}\n{s['text']}"))
        try:
            vectors = embed(c[-1] for c in chunks) if os.getenv("SKIP_EMBEDDINGS") != "1" else []
        except Exception as e:                  # search still works with words only
            print(f"WARNING: no embeddings ({type(e).__name__}), word search only"); vectors = []
        with con.cursor() as cur:
            cur.executemany("INSERT INTO app.chunks (chunk_id, source_id, strategy, position, locator, content) VALUES (%s,%s,%s,%s,%s,%s)", chunks)
            cur.executemany("INSERT INTO app.chunk_embeddings (chunk_id, model, embedding) VALUES (%s,%s,%s::vector)",
                            [(c[0], MODEL, str(v)) for c, v in zip(chunks, vectors)])
    counts["chunks"], counts["embeddings"] = len(chunks), len(vectors)
    return counts
