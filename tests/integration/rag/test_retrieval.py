"""Integration tests for ragcrawl.rag.retrieval (IMPLEMENTATION_PLAN.md
Task 6.1) — real Postgres + pgvector, real embedding model. This file does
NOT mock ``embed_passages``/``embed_query``: its entire point is proving
vector and keyword search have different, real blind spots that hybrid
search covers — the empirical justification for the hybrid design.
"""

import uuid

import pytest
from sqlalchemy.engine import Engine

from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import ChunkContentType, PageState
from ragcrawl.core.models import Chunk, CrawlJob, Domain, Page, PageVersion
from ragcrawl.indexing.embedder import embed_passages
from ragcrawl.rag.retrieval import hybrid_search

pytestmark = pytest.mark.integration

_CHUNKS = {
    "identifier": (
        "Product code ZQXW9931 requires firmware version 2.4 or later before installation."
    ),
    # Near-identical to "identifier" except the one token that actually
    # matters — the real illustration of "vector search blurs exact
    # identifiers" isn't that the right chunk ranks last, it's that vector
    # search can't tell these two apart, while keyword search trivially can.
    "decoy": "Product code MNBV1122 requires firmware version 2.4 or later before installation.",
    "paraphrase": "Full-time employees receive twenty paid vacation days every year.",
    "distractor_1": "Our office is located in a converted warehouse near the river.",
    "distractor_2": "The quarterly report shows revenue growth across all regions.",
    "distractor_3": "Please recycle all packaging materials after unboxing the device.",
    "distractor_4": "The hiking trail winds through a dense forest before reaching the summit.",
    "distractor_5": "Fresh basil and tomatoes make a simple, delicious summer salad.",
    "distractor_6": "The orchestra will perform three symphonies during the evening concert.",
    "distractor_7": "Local volunteers cleaned up the beach after the storm passed through.",
    "distractor_8": "The museum's new exhibit features photography from the 1960s.",
    "distractor_9": "A gentle breeze carried the scent of rain across the open field.",
    "distractor_10": "The bakery on Main Street sells fresh sourdough every morning.",
    "distractor_11": "Scientists observed unusual migration patterns in the arctic terns.",
    "distractor_12": "The city council approved funding for a new public library branch.",
    "distractor_13": "Children played in the park while their parents watched nearby.",
    "distractor_14": "The novelist spent a decade researching before writing her debut book.",
}

_PARAPHRASE_QUERY = "How much paid time off does staff receive annually?"


def _seed_corpus(engine: Engine) -> dict[str, uuid.UUID]:
    session_factory = build_session_factory(engine)
    job_id = uuid.uuid4()
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    page_id = uuid.uuid4()
    version_id = uuid.uuid4()
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="retrieval test", seed_urls=["https://x/page"]))
        session.add(Domain(host=host))
        session.commit()
    with session_factory() as session:
        session.add(
            Page(
                id=page_id,
                job_id=job_id,
                domain_id=host,
                url="https://x/page",
                canonical_url="https://x/page",
                url_hash="deadbeef",
                state=PageState.ACTIVE,
            )
        )
        session.commit()
    with session_factory() as session:
        session.add(
            PageVersion(
                id=version_id,
                page_id=page_id,
                version_no=1,
                raw_hash="r",
                clean_hash="c",
                clean_text="combined",
                is_active=True,
            )
        )
        page = session.get(Page, page_id)
        assert page is not None
        page.current_version_id = version_id
        session.commit()

    keys = list(_CHUNKS.keys())
    texts = [_CHUNKS[key] for key in keys]
    vectors = embed_passages(texts)
    chunk_ids: dict[str, uuid.UUID] = {}
    with session_factory() as session:
        for index, (key, text, vector) in enumerate(zip(keys, texts, vectors, strict=True)):
            chunk_id = uuid.uuid4()
            chunk_ids[key] = chunk_id
            session.add(
                Chunk(
                    id=chunk_id,
                    page_version_id=version_id,
                    page_id=page_id,
                    chunk_index=index,
                    chunk_hash=f"hash-{key}",
                    content_type=ChunkContentType.PROSE,
                    text=text,
                    token_count=len(text.split()),
                    embedding=vector,
                )
            )
        session.commit()
    return chunk_ids


def test_exact_identifier_disambiguated_by_keyword_blurred_by_vector(engine: Engine) -> None:
    """ "identifier" and "decoy" differ by exactly one token (the product
    code) and are otherwise word-for-word identical. Keyword search's
    exact-token match trivially tells them apart; vector search, which
    embeds the whole sentence, can't — both rank among the top results."""
    chunk_ids = _seed_corpus(engine)
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        keyword_ids = {r.chunk_id for r in hybrid_search(session, "ZQXW9931", mode="keyword", k=3)}
        vector_ids = {r.chunk_id for r in hybrid_search(session, "ZQXW9931", mode="semantic", k=3)}

    identifier_id = str(chunk_ids["identifier"])
    decoy_id = str(chunk_ids["decoy"])

    assert identifier_id in keyword_ids
    assert decoy_id not in keyword_ids  # the decoy's own, different code never matches

    assert identifier_id in vector_ids
    assert decoy_id in vector_ids  # blurred — both look equally relevant to a vector search


def test_paraphrase_found_by_vector_missed_by_keyword(engine: Engine) -> None:
    chunk_ids = _seed_corpus(engine)
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        keyword_ids = {
            r.chunk_id for r in hybrid_search(session, _PARAPHRASE_QUERY, mode="keyword", k=3)
        }
        vector_ids = {
            r.chunk_id for r in hybrid_search(session, _PARAPHRASE_QUERY, mode="semantic", k=3)
        }

    paraphrase_id = str(chunk_ids["paraphrase"])
    assert paraphrase_id in vector_ids
    assert paraphrase_id not in keyword_ids


def test_hybrid_finds_both(engine: Engine) -> None:
    chunk_ids = _seed_corpus(engine)
    session_factory = build_session_factory(engine)

    with session_factory() as session:
        identifier_hybrid = {
            r.chunk_id for r in hybrid_search(session, "ZQXW9931", mode="hybrid", k=5)
        }
        paraphrase_hybrid = {
            r.chunk_id for r in hybrid_search(session, _PARAPHRASE_QUERY, mode="hybrid", k=5)
        }

    assert str(chunk_ids["identifier"]) in identifier_hybrid
    assert str(chunk_ids["paraphrase"]) in paraphrase_hybrid
