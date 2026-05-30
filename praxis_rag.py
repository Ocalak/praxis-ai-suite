"""
praxis_rag.py — local Retrieval-Augmented Generation for the practice website

Single responsibility: scrape a practice website, build a local vector index
from its content, and retrieve relevant chunks at query time. Knows nothing
about FastAPI; called from app.py.

Two public functions:
  - rebuild_index(...)  → crawl + chunk + embed + store (slow: seconds-minutes)
  - retrieve(...)       → fast nearest-neighbor lookup (< 200ms)

Storage: ChromaDB persistent collection on disk (rag_db/ by default).
Embeddings: Ollama's /api/embeddings endpoint, model from config.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import httpx
from bs4 import BeautifulSoup
import chromadb


COLLECTION_NAME = "praxis_website"


# ── Crawl + extract ─────────────────────────────────────────────────────────
@dataclass
class Page:
    url: str
    title: str
    text: str


# ── Schema.org JSON-LD extraction ──────────────────────────────────────────
# Many modern websites embed structured data as JSON-LD inside <script type=
# "application/ld+json"> blocks (great for SEO). For SPAs that ship empty
# bodies, this data is often the only useful content available without a
# headless browser. We parse it before stripping scripts.

# Map English Schema.org day names → German for human-readable output
_DAY_DE = {
    "Monday": "Montag", "Tuesday": "Dienstag", "Wednesday": "Mittwoch",
    "Thursday": "Donnerstag", "Friday": "Freitag", "Saturday": "Samstag",
    "Sunday": "Sonntag",
}


def _format_clinic_schema(item: dict, base_url: str) -> list[Page]:
    """Flatten a MedicalClinic / LocalBusiness / Organization schema into
    SEVERAL focused, conversational German prose pages — one per concern
    (location, contact, hours, services, ratings). Dense retrieval ranks
    much better when each chunk reads like a natural answer rather than a
    label:value list."""
    pages: list[Page] = []
    schema_type = item.get("@type", "Praxis")
    name = item.get("name", "Die Praxis")

    # ── Page A: name + description + location ──────────────────────────
    parts_loc: list[str] = []
    if (alt := item.get("alternateName")) and alt != name:
        parts_loc.append(f"Die Praxis heißt {name}, auch bekannt als {alt}.")
    else:
        parts_loc.append(f"Die Praxis heißt {name}.")

    if desc := item.get("description"):
        parts_loc.append(desc)

    if (addr := item.get("address")) and isinstance(addr, dict):
        street = addr.get("streetAddress", "")
        plz_city = f"{addr.get('postalCode', '')} {addr.get('addressLocality', '')}".strip()
        if street and plz_city:
            parts_loc.append(
                f"Die Adresse der Praxis lautet {street}, {plz_city}. "
                f"Hier finden Sie uns und können Termine wahrnehmen."
            )

    if parts_loc:
        pages.append(Page(
            url=f"{base_url}#schema-{schema_type}-location",
            title=f"Standort und Adresse — {name}",
            text=" ".join(parts_loc),
        ))

    # ── Page B: contact (phone, email, website) ────────────────────────
    parts_contact: list[str] = []
    if tel := item.get("telephone"):
        parts_contact.append(
            f"Sie erreichen die Praxis telefonisch unter {tel}."
        )
    if email := item.get("email"):
        parts_contact.append(f"Per E-Mail können Sie uns unter {email} kontaktieren.")
    if url := item.get("url"):
        parts_contact.append(f"Mehr Informationen finden Sie auf der Website {url}.")

    if parts_contact:
        pages.append(Page(
            url=f"{base_url}#schema-{schema_type}-contact",
            title=f"Kontakt und Telefon — {name}",
            text=f"So nehmen Sie Kontakt mit uns auf. " + " ".join(parts_contact),
        ))

    # ── Page C: opening hours (per-day natural sentences) ─────────────
    if hours := item.get("openingHoursSpecification"):
        hours_list = hours if isinstance(hours, list) else [hours]
        hour_sentences: list[str] = []
        for spec in hours_list:
            days = spec.get("dayOfWeek", [])
            days_list = days if isinstance(days, list) else [days]
            days_de = [_DAY_DE.get(d, d) for d in days_list]
            opens = spec.get("opens", "")
            closes = spec.get("closes", "")
            if not (days_de and opens and closes):
                continue
            if len(days_de) == 1:
                days_phrase = f"am {days_de[0]}"
            elif len(days_de) == 2:
                days_phrase = f"am {days_de[0]} und {days_de[1]}"
            else:
                days_phrase = "am " + ", ".join(days_de[:-1]) + f" und {days_de[-1]}"
            hour_sentences.append(
                f"Die Praxis ist {days_phrase} von {opens} bis {closes} Uhr geöffnet."
            )

        if hour_sentences:
            pages.append(Page(
                url=f"{base_url}#schema-{schema_type}-hours",
                title=f"Öffnungszeiten — {name}",
                text=(
                    "Hier sind die Öffnungszeiten der Praxis. Wann haben wir geöffnet? "
                    "Wann können Sie zum Termin kommen? "
                    + " ".join(hour_sentences)
                ),
            ))

    # ── Page D: specialties + ratings ──────────────────────────────────
    parts_extra: list[str] = []
    if specs := item.get("medicalSpecialty"):
        specs_list = specs if isinstance(specs, list) else [specs]
        # Translate Schema.org English terms to common German practice terms
        de_map = {
            "Orthopedic": "Orthopädie",
            "SportsMedicine": "Sportmedizin",
            "Physiotherapy": "Physiotherapie",
            "Dentist": "Zahnmedizin",
        }
        specs_de = [de_map.get(str(s), str(s)) for s in specs_list]
        parts_extra.append(
            "Die Praxis hat folgende medizinische Fachgebiete und Spezialisierungen: "
            + ", ".join(specs_de) + "."
        )

    if rating := item.get("aggregateRating"):
        if isinstance(rating, dict):
            val = rating.get("ratingValue")
            cnt = rating.get("reviewCount") or rating.get("ratingCount")
            if val and cnt:
                parts_extra.append(
                    f"Die Praxis hat eine durchschnittliche Bewertung von {val} von 5 Sternen, "
                    f"basierend auf {cnt} Bewertungen."
                )

    if parts_extra:
        pages.append(Page(
            url=f"{base_url}#schema-{schema_type}-services",
            title=f"Leistungen und Bewertungen — {name}",
            text=" ".join(parts_extra),
        ))

    return pages


def _format_faq_schemas(item: dict, base_url: str) -> list[Page]:
    """Emit one Page per Q&A pair — naturally sized, perfectly chunked."""
    out: list[Page] = []
    main = item.get("mainEntity", [])
    if isinstance(main, dict):
        main = [main]

    for i, q in enumerate(main):
        if not isinstance(q, dict) or q.get("@type") != "Question":
            continue
        question = (q.get("name") or "").strip()
        answer_obj = q.get("acceptedAnswer", {})
        answer = ""
        if isinstance(answer_obj, dict):
            answer = (answer_obj.get("text") or "").strip()
        if not question or not answer:
            continue
        out.append(Page(
            url=f"{base_url}#faq-{i}",
            title=f"FAQ: {question[:80]}",
            text=f"Frage: {question}\n\nAntwort: {answer}",
        ))
    return out


def _format_generic_schema(item: dict, base_url: str) -> Page | None:
    """Catch-all for other schema types — name + description if available."""
    name = item.get("name") or ""
    desc = item.get("description") or ""
    schema_type = item.get("@type", "Schema")
    if not (name or desc):
        return None
    text = "\n".join(p for p in [f"{schema_type}: {name}".strip(), desc] if p)
    return Page(
        url=f"{base_url}#schema-{schema_type}-{name[:30]}",
        title=f"{schema_type}: {name}",
        text=text,
    )


def _extract_json_ld_pages(soup: BeautifulSoup, base_url: str) -> list[Page]:
    """Find all JSON-LD blocks in the page and turn them into Page objects."""
    pages: list[Page] = []
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = tag.string or tag.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        # Schema.org allows a single dict or a list of dicts
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            t = item.get("@type", "")
            if t in ("MedicalClinic", "LocalBusiness", "Organization", "Dentist", "Physician"):
                pages.extend(_format_clinic_schema(item, base_url))
            elif t == "FAQPage":
                pages.extend(_format_faq_schemas(item, base_url))
            else:
                if p := _format_generic_schema(item, base_url):
                    pages.append(p)
    return pages


def _crawl(start_url: str, max_pages: int) -> Iterator[Page]:
    """Breadth-first crawl from start_url, following only same-domain links.
    Stops after max_pages. Yields Page objects with cleaned text content."""
    seen: set[str] = set()
    queue: list[str] = [start_url]
    start_domain = urllib.parse.urlparse(start_url).netloc

    with httpx.Client(
        timeout=15,
        follow_redirects=True,
        headers={"User-Agent": "PraxisRAG/1.0 (+local website indexer)"},
    ) as client:
        while queue and len(seen) < max_pages:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)

            try:
                r = client.get(url)
            except Exception:
                continue
            if r.status_code != 200:
                continue
            if "text/html" not in r.headers.get("content-type", ""):
                continue

            soup = BeautifulSoup(r.text, "html.parser")

            # FIRST: harvest schema.org JSON-LD blocks before they get stripped.
            # On SPAs (Vite/React, CRA, etc.) this is often the only real content
            # present in the initial HTML — without it we'd index an empty shell.
            for schema_page in _extract_json_ld_pages(soup, url):
                yield schema_page

            # Strip stuff that's never content
            for tag in soup(["script", "style", "noscript", "iframe"]):
                tag.decompose()

            title = ""
            if soup.title and soup.title.string:
                title = soup.title.string.strip()

            # Prefer main/article over the full body — less navigation noise
            main = soup.find("main") or soup.find("article") or soup.body or soup
            text = main.get_text(" ", strip=True)
            text = re.sub(r"\s+", " ", text).strip()

            # Skip mostly-empty pages (cookie banners, redirects, etc.)
            if len(text) > 100:
                yield Page(url=url, title=title, text=text)

            # Discover same-domain links to queue next
            for a in soup.find_all("a", href=True):
                absolute = urllib.parse.urljoin(url, a["href"])
                clean = absolute.split("#")[0]  # drop fragment
                parsed = urllib.parse.urlparse(clean)
                if (
                    parsed.netloc == start_domain
                    and parsed.scheme in ("http", "https")
                    and clean not in seen
                    and clean not in queue
                ):
                    queue.append(clean)


# ── Chunking ────────────────────────────────────────────────────────────────
def _chunk(text: str, max_chars: int, overlap: int) -> list[str]:
    """Split text into ~max_chars chunks with `overlap` chars of overlap
    between consecutive chunks. Tries to break at word boundaries."""
    if not text:
        return []
    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = start + max_chars
        if end >= n:
            chunks.append(text[start:].strip())
            break
        # Try to break at a space within the last 50 chars (cleaner cuts)
        candidate = text.rfind(" ", end - 50, end)
        if candidate > start:
            end = candidate
        chunks.append(text[start:end].strip())
        start = max(end - overlap, start + 1)
    return [c for c in chunks if c]


# ── Embedding via Ollama ────────────────────────────────────────────────────
def _embed_one(ollama_url: str, model: str, text: str) -> list[float]:
    """Call Ollama's embedding endpoint, return one vector."""
    r = httpx.post(
        f"{ollama_url}/api/embeddings",
        json={"model": model, "prompt": text},
        timeout=60,
    )
    r.raise_for_status()
    return r.json()["embedding"]


# ── Public: rebuild_index ───────────────────────────────────────────────────
def rebuild_index(*, ollama_url: str, rag_cfg: dict) -> dict:
    """Crawl the configured website, embed all chunks, store in ChromaDB.
    Completely replaces any existing index (full rebuild semantics).
    Returns {pages_crawled, chunks_indexed} for the caller to surface."""

    db_path = Path(rag_cfg["db_path"])
    db_path.mkdir(parents=True, exist_ok=True)

    client = chromadb.PersistentClient(path=str(db_path))

    # Drop existing collection so a re-index isn't additive (which would
    # leave stale chunks lying around from pages that no longer exist).
    try:
        client.delete_collection(COLLECTION_NAME)
    except Exception:
        pass
    collection = client.create_collection(
        COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},  # cosine distance for text embeddings
    )

    model = rag_cfg["embedding_model"]
    chunk_chars = int(rag_cfg.get("chunk_chars", 500))
    overlap = int(rag_cfg.get("chunk_overlap", 100))
    max_pages = int(rag_cfg.get("max_pages", 30))

    pages: list[Page] = list(_crawl(rag_cfg["website_url"], max_pages))
    total_chunks = 0

    for page in pages:
        chunks = _chunk(page.text, chunk_chars, overlap)
        if not chunks:
            continue

        # Embed all chunks for this page in sequence
        embeddings = [_embed_one(ollama_url, model, c) for c in chunks]

        ids = [f"{page.url}#{i}" for i in range(len(chunks))]
        metadatas = [
            {"url": page.url, "title": page.title[:200]} for _ in chunks
        ]
        collection.add(
            ids=ids,
            embeddings=embeddings,
            documents=chunks,
            metadatas=metadatas,
        )
        total_chunks += len(chunks)

    return {
        "pages_crawled": len(pages),
        "chunks_indexed": total_chunks,
    }


# ── Public: retrieve ────────────────────────────────────────────────────────
def retrieve(*, ollama_url: str, rag_cfg: dict, query: str) -> list[dict]:
    """Find the top-k chunks most relevant to `query`.
    Returns a list of {text, url, title, distance} dicts.
    Returns empty list (not an error) if the index doesn't exist or is empty —
    caller treats that as 'no RAG context to add'."""

    db_path = Path(rag_cfg["db_path"])
    if not db_path.exists():
        return []

    try:
        client = chromadb.PersistentClient(path=str(db_path))
        collection = client.get_collection(COLLECTION_NAME)
    except Exception:
        return []

    n = collection.count()
    if n == 0:
        return []

    k = min(int(rag_cfg.get("top_k", 3)), n)
    query_emb = _embed_one(
        ollama_url, rag_cfg["embedding_model"], query
    )

    res = collection.query(query_embeddings=[query_emb], n_results=k)

    out: list[dict] = []
    docs = (res.get("documents") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    dists = (res.get("distances") or [[]])[0]
    for doc, meta, dist in zip(docs, metas, dists):
        out.append({
            "text": doc,
            "url": (meta or {}).get("url", ""),
            "title": (meta or {}).get("title", ""),
            "distance": float(dist),
        })
    return out
