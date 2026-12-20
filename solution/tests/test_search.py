"""Chunking strategies (N11) and reranking (N6)."""
import sys
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
from ingestion import chunking as C
from rag import search as S

SECTIONS = [{"locator": "p.1 §1", "title": "1. Congés", "text": "Mot " * 150 + "fin.\nLigne: a | Valeur: 1"},
            {"locator": "p.2 §2", "title": "2. RTT", "text": "Dix jours de RTT par an."}]

def test_structure_is_one_chunk_per_section():
    assert [l for l, _ in C.structure("Politique", SECTIONS)] == ["p.1 §1", "p.2 §2"]

def test_small_chunks_keep_their_title_and_stay_short():
    chunks = C.small("Politique", SECTIONS)
    assert len(chunks) > 2 and all(t.startswith("Politique > ") for _, t in chunks)
    assert all(len(t.split("\n", 1)[1].split()) <= C.SMALL + 1 for _, t in chunks)
    assert any("Ligne: a | Valeur: 1" in t for _, t in chunks)              # table rows are never cut

def test_fixed_windows_overlap_and_cover_everything():
    chunks = C.fixed("Politique", SECTIONS)
    body = [t.split("\n", 1)[1].split() for _, t in chunks]
    assert all(len(b) <= C.FIXED for b in body) and body[0][-C.OVERLAP:] == body[1][:C.OVERLAP]
    assert "RTT" in " ".join(" ".join(b) for b in body) and chunks[0][0] == "p.1 §1"

def test_every_strategy_is_stored_and_production_uses_structure():
    for strategy in C.STRATEGIES:
        assert S._index(strategy)[0], strategy
    assert all("#small" not in h["chunk_id"] and "#fixed" not in h["chunk_id"] for h in S.search("indemnité de télétravail", 10))

def test_archived_page_is_never_found_with_any_strategy():
    for strategy in C.STRATEGIES:
        assert all("v2" not in h["source_id"] for h in S.search("télétravail 2 jours par semaine 2,50 €", 30, strategy, reranker="none"))

HITS = [{"chunk_id": str(i), "source_id": f"d{i}", "content": f"passage {i}", "score": 0.1} for i in range(12)]

def test_rerank_reorders_only_the_first_passages(monkeypatch):
    class Fake:
        def rerank(self, q, docs): return [float(d.split()[1]) for d in docs]     # the higher the number, the better
    monkeypatch.setattr(S, "_cross_encoder", lambda name, download=False: Fake())
    out = S.rerank("q", HITS, "fake")
    assert [h["chunk_id"] for h in out[:S.RERANK_DEPTH]] == [str(i) for i in range(S.RERANK_DEPTH - 1, -1, -1)]
    assert out[S.RERANK_DEPTH:] == HITS[S.RERANK_DEPTH:]

def test_missing_reranker_keeps_the_order_and_is_not_tried_again(monkeypatch):
    calls = []
    def broken(name, download=False): calls.append(name); raise OSError("not in cache")
    monkeypatch.setattr(S, "_cross_encoder", broken); monkeypatch.setattr(S, "_missing", set())
    assert S.rerank("q", HITS, "absent/model") == HITS and S.rerank("q", HITS, "absent/model") == HITS
    assert calls == ["absent/model"]

def test_reranker_can_be_turned_off():
    assert S.rerank("q", HITS, "none") == HITS

def test_a_slow_machine_reranks_fewer_passages(monkeypatch):
    assert (S.depth_for(0.9), S.depth_for(3), S.depth_for(5.3), S.depth_for(6.5), S.depth_for(20), S.depth_for(30)) == \
        (S.RERANK_DEPTH, S.RERANK_DEPTH // 2, S.RERANK_DEPTH // 2, S.RERANK_DEPTH // 2, S.RERANK_DEPTH // 4, 0)
    class Reverse:
        def rerank(self, q, docs): return [float(i) for i in range(len(docs))]
    monkeypatch.setattr(S, "_cross_encoder", lambda name, download=False: Reverse())
    monkeypatch.setattr(S, "_depth", 4)
    assert [h["chunk_id"] for h in S.rerank("q", HITS, "fake")] == [HITS[i]["chunk_id"] for i in (3, 2, 1, 0)] + [h["chunk_id"] for h in HITS[4:]]
    monkeypatch.setattr(S, "_depth", 0)
    assert S.rerank("q", HITS, "fake") == HITS

def test_english_questions_also_search_french_words():
    from rag.search import search, with_french, words
    assert words("mariage")[0] in with_french("How many days off do I get for my wedding?")
    assert words("formation")[0] in with_french("Which training course is mandatory?")
    french = "Les frais de course en taxi, car il est tard"  # "course" and "car" are French words here: nothing added
    assert with_french(french) == words(french)
    assert any(h["chunk_id"].endswith("Politique_Conges_Absences_2026.pdf#4") for h in search("How many days off do I get for my wedding?", 6))

# R14: RERANK_DEPTH in .env fixes the depth, so a machine busy at startup cannot choose 0.
def _counting(monkeypatch, seconds):
    timed = []
    monkeypatch.setattr(S, "_depth", S._depth); monkeypatch.setattr(S, "_depth_source", S._depth_source)   # restored after the test
    def fake_rerank(question, hits, model=None):
        timed.append(1); clock.append(clock[-1] + seconds); return hits
    clock = [0.0]
    monkeypatch.setattr(S, "search", lambda q, k=10, *a, **kw: [{**HITS[0], "reranked": True}] + HITS[1:k])
    monkeypatch.setattr(S, "rerank", fake_rerank)
    monkeypatch.setattr(S.time, "perf_counter", lambda: clock[-1])
    return timed

def test_rerank_depth_setting_skips_the_timing(monkeypatch):
    timed = _counting(monkeypatch, 58.6)                    # the busy startup of R14 would choose 0
    monkeypatch.setenv("RERANK_DEPTH", "4")
    S.warm_up()
    assert (S._depth, S._depth_source, timed) == (4, "setting", [])

@pytest.mark.parametrize("value", ["", "  ", "5", "huit"])
def test_empty_or_wrong_rerank_depth_keeps_the_timing(monkeypatch, value):
    timed = _counting(monkeypatch, 58.6)
    monkeypatch.setenv("RERANK_DEPTH", value)
    S.warm_up()
    assert (S._depth, S._depth_source, len(timed)) == (0, "timed", 2)

def test_rerank_depth_zero_is_a_valid_setting(monkeypatch):
    timed = _counting(monkeypatch, 0.5)
    monkeypatch.setenv("RERANK_DEPTH", "0")
    S.warm_up()
    assert (S._depth, S._depth_source, timed) == (0, "setting", [])

def test_no_setting_and_fast_machine_reads_8(monkeypatch):
    timed = _counting(monkeypatch, 0.5)
    monkeypatch.delenv("RERANK_DEPTH", raising=False)
    S.warm_up()
    assert (S._depth, S._depth_source, len(timed)) == (8, "timed", 2)
