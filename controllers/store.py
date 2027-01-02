import asyncio
from collections.abc import AsyncIterator, Collection, Sequence
from datetime import UTC, date, datetime, time, timedelta
from enum import Enum

import structlog
from pydantic import BaseModel
from pymongo import ASCENDING, UpdateOne
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import OperationFailure, PyMongoError
from pymongo.operations import SearchIndexModel

from config import Settings
from models.section import (
    Act,
    DateWindow,
    LinkType,
    ScheduleRow,
    SearchFilter,
    Section,
    SectionLink,
    SectionStatus,
)

log = structlog.get_logger()

VECTOR_INDEX = "law_chunks_vector"
TEXT_INDEX = "law_chunks_text"
SEARCH_INDEXES = (VECTOR_INDEX, TEXT_INDEX)
DATED_STATUSES = (SectionStatus.IN_FORCE.value, SectionStatus.REPEALED.value)
MAX_PAGE = 100
MAX_LINKS = 300
RRF_CONSTANT = 60
HIT_FIELDS = ("chunk_id", "section_id", "provision_id", "act_id")
USAGE_DAYS = 35
FILTER_FIELDS = ("variant", "dense_model", "act_id", "state", "status", "kind")
DATE_FIELDS = ("effective_from", "effective_to")


def _to_mongo(value: object) -> object:
    """Turn dates into UTC datetimes and enums into plain values, because BSON has neither."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {key: _to_mongo(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_mongo(item) for item in value]
    if isinstance(value, date) and not isinstance(value, datetime):
        return datetime.combine(value, time.min, tzinfo=UTC)
    return value


def as_document(model: BaseModel) -> dict:
    """Turn a model into a document that MongoDB can store."""
    return _to_mongo(model.model_dump(mode="python"))


async def ensure_indexes(db: AsyncDatabase) -> None:
    """Create the ordinary indexes. Safe to run at every start.

    Args:
        db: The application database.
    """
    await db.acts.create_index("act_id", unique=True)
    await db.sections.create_index(
        [(name, ASCENDING) for name in ("act_id", "number", "state", "version")],
        unique=True,
    )
    await db.sections.create_index([("act_id", ASCENDING), ("sort_key", ASCENDING)])
    await db.sections.create_index("number")
    await db.sections.create_index("section_id")
    await db.sections.create_index("provisions.provision_id")
    await db.section_links.create_index(
        [("from_id", ASCENDING), ("to_id", ASCENDING), ("type", ASCENDING)], unique=True
    )
    await db.section_links.create_index("to_id")
    await db.offence_schedule.create_index("row_id", unique=True)
    await db.offence_schedule.create_index([("act_id", ASCENDING), ("provision_id", ASCENDING)])
    await db.search_contexts.create_index("chunk_id", unique=True)
    await db.law_chunks.create_index(
        [("chunk_id", ASCENDING), ("variant", ASCENDING), ("dense_model", ASCENDING)], unique=True
    )
    await db.law_chunks.create_index("act_id")
    await db.usage_counters.create_index(
        [("provider", ASCENDING), ("model", ASCENDING), ("day", ASCENDING)], unique=True
    )
    await db.usage_counters.create_index("expires_at", expireAfterSeconds=0)


async def search_index_states(db: AsyncDatabase) -> dict[str, str]:
    """Report each search index as ready, building or missing."""
    states = dict.fromkeys(SEARCH_INDEXES, "missing")
    cursor = await db.law_chunks.list_search_indexes()
    async for index in cursor:
        if index["name"] in states:
            states[index["name"]] = "ready" if index.get("queryable") else "building"
    return states


async def check_health(db: AsyncDatabase, seconds: float) -> dict:
    """Check MongoDB and the search indexes inside one time limit.

    Args:
        db: The application database.
        seconds: The most seconds the whole check may take.

    Returns:
        The overall status, the MongoDB state and the state of each search index.
    """
    report = {
        "status": "down",
        "mongodb": "down",
        "search_indexes": dict.fromkeys(SEARCH_INDEXES, "unknown"),
    }
    try:
        async with asyncio.timeout(seconds):
            await db.command("ping")
            report["mongodb"] = "up"
            report["status"] = "degraded"
            report["search_indexes"] = await search_index_states(db)
    except (PyMongoError, TimeoutError) as error:
        log.warning("health_check_failed", error_type=type(error).__name__)
        return report
    if all(state == "ready" for state in report["search_indexes"].values()):
        report["status"] = "ok"
    return report


async def upsert_act(db: AsyncDatabase, act: Act) -> None:
    """Create or replace the details of one act."""
    await db.acts.update_one({"act_id": act.act_id}, {"$set": as_document(act)}, upsert=True)


async def get_act(db: AsyncDatabase, act_id: str) -> Act | None:
    """Read one act."""
    document = await db.acts.find_one({"act_id": act_id}, {"_id": 0})
    return Act.model_validate(document) if document else None


async def upsert_sections(db: AsyncDatabase, act_id: str, sections: Sequence[Section]) -> None:
    """Save section versions and remove numbers the act no longer has.

    A section keeps its verified_at only while its text stays the same.

    Args:
        db: The application database.
        act_id: The act all the sections belong to.
        sections: The complete list of sections of the act.
    """
    if not sections:
        return
    fields = {"number": 1, "state": 1, "version": 1, "content_hash": 1}
    cursor = db.sections.find({"act_id": act_id}, fields)
    known = {(d["number"], d["state"], d["version"]): d["content_hash"] async for d in cursor}
    updates = []
    for section in sections:
        document = as_document(section)
        key = {name: document[name] for name in ("act_id", "number", "state", "version")}
        if known.get((section.number, section.state, section.version)) == section.content_hash:
            document.pop("verified_at")
        updates.append(UpdateOne(key, {"$set": document}, upsert=True))
    await db.sections.bulk_write(updates, ordered=False)
    numbers = [section.number for section in sections]
    await db.sections.delete_many({"act_id": act_id, "number": {"$nin": numbers}})


async def get_section(db: AsyncDatabase, act_id: str, number: str, on: date) -> Section | None:
    """Read the version of a section that applied on a date.

    Args:
        db: The application database.
        act_id: The act.
        number: The section number, such as 41A.
        on: The date. The first and last day of a version both count as in force.

    Returns:
        The section, or None when no version was in force on that date.
    """
    day = _to_mongo(on)
    query = {
        "act_id": act_id,
        "number": number,
        "state": "IN",
        "status": {"$in": list(DATED_STATUSES)},
        "effective_from": {"$lte": day},
        "$or": [{"effective_to": None}, {"effective_to": {"$gte": day}}],
    }
    cursor = db.sections.find(query, {"_id": 0}).sort("version", -1).limit(1)
    documents = await cursor.to_list(1)
    return _read_section(documents[0]) if documents else None


def _read_section(document: dict) -> Section:
    """Turn a stored section back into a model."""
    for name in ("effective_from", "effective_to"):
        if document.get(name):
            document[name] = document[name].date()
    return Section.model_validate(document)


async def section_exists(db: AsyncDatabase, act_id: str, number: str) -> bool:
    """Tell whether an act has a section number in any version."""
    found = await db.sections.find_one({"act_id": act_id, "number": number}, {"_id": 1})
    return found is not None


async def list_sections(
    db: AsyncDatabase, act_id: str, after: str = "", limit: int = 50
) -> tuple[list[Section], str | None]:
    """Read one page of the sections of an act, in printed order.

    Args:
        db: The application database.
        act_id: The act.
        after: The cursor from the previous page, or an empty string for the first page.
        limit: The page size. It is capped at 100.

    Returns:
        The sections, and the cursor for the next page or None at the end.
    """
    size = max(1, min(limit, MAX_PAGE))
    query = {"act_id": act_id, "version": 1, "sort_key": {"$gt": after}}
    cursor = db.sections.find(query, {"_id": 0}).sort("sort_key", ASCENDING).limit(size + 1)
    documents = await cursor.to_list(size + 1)
    sections = [_read_section(document) for document in documents[:size]]
    return sections, sections[-1].sort_key if len(documents) > size else None


async def replace_links(db: AsyncDatabase, links: Sequence[SectionLink]) -> None:
    """Save the links between old and new sections."""
    updates = []
    for link in links:
        document = as_document(link)
        key = {name: document[name] for name in ("from_id", "to_id", "type")}
        updates.append(UpdateOne(key, {"$set": document}, upsert=True))
    if updates:
        await db.section_links.bulk_write(updates, ordered=False)


async def replace_schedule(db: AsyncDatabase, act_id: str, rows: Sequence[ScheduleRow]) -> None:
    """Save the First Schedule of an act and remove rows that are gone."""
    if not rows:
        return
    updates = [UpdateOne({"row_id": r.row_id}, {"$set": as_document(r)}, upsert=True) for r in rows]
    await db.offence_schedule.bulk_write(updates, ordered=False)
    row_ids = [row.row_id for row in rows]
    await db.offence_schedule.delete_many({"act_id": act_id, "row_id": {"$nin": row_ids}})


async def list_acts(db: AsyncDatabase) -> list[Act]:
    """Read every loaded act."""
    documents = await db.acts.find({}, {"_id": 0}).sort("act_id", ASCENDING).to_list(MAX_PAGE)
    return [Act.model_validate(document) for document in documents]


async def each_section(db: AsyncDatabase, act_id: str) -> AsyncIterator[Section]:
    """Read all versions of the sections of an act, one at a time."""
    cursor = db.sections.find({"act_id": act_id}, {"_id": 0}).sort("sort_key", ASCENDING)
    async for document in cursor:
        yield _read_section(document)


async def older_sections(db: AsyncDatabase) -> dict[str, list[str]]:
    """Read which older sections each new provision replaced."""
    older: dict[str, list[str]] = {}
    cursor = db.section_links.find({"type": "replaced_by"}, {"from_id": 1, "to_id": 1})
    async for link in cursor.sort("from_id", ASCENDING):
        older.setdefault(link["to_id"], []).append(link["from_id"])
    return older


async def create_search_indexes(db: AsyncDatabase, dimensions: int) -> None:
    """Create the vector index and the text index when they are missing.

    Args:
        db: The application database.
        dimensions: The length of the stored vectors.
    """
    vector = {"type": "vector", "path": "vector", "numDimensions": dimensions}
    filters = [{"type": "filter", "path": name} for name in (*FILTER_FIELDS, *DATE_FIELDS)]
    exact = {name: {"type": "token"} for name in FILTER_FIELDS}
    dates = {name: {"type": "date"} for name in DATE_FIELDS}
    words = {"search_text": {"type": "string", "analyzer": "lucene.english"}}
    definitions = {
        VECTOR_INDEX: ("vectorSearch", {"fields": [vector | {"similarity": "cosine"}, *filters]}),
        TEXT_INDEX: ("search", {"mappings": {"dynamic": False, "fields": words | exact | dates}}),
    }
    states = await search_index_states(db)
    for name, (kind, definition) in definitions.items():
        if states[name] == "missing":
            model = SearchIndexModel(definition=definition, name=name, type=kind)
            await db.law_chunks.create_search_index(model)


async def chunk_hashes(db: AsyncDatabase, variant: str, dense_model: str) -> dict[str, str]:
    """Read the hash of each chunk that already has a vector in one variant and model."""
    query = {"variant": variant, "dense_model": dense_model}
    cursor = db.law_chunks.find(query, {"chunk_id": 1, "content_hash": 1})
    return {document["chunk_id"]: document["content_hash"] async for document in cursor}


async def save_chunks(db: AsyncDatabase, documents: Sequence[dict]) -> None:
    """Create or update search chunks. Fields that are not given stay as they are.

    Args:
        db: The application database.
        documents: The fields to set. Each one holds chunk_id, variant and dense_model.
    """
    updates = []
    for document in documents:
        key = {name: document[name] for name in ("chunk_id", "variant", "dense_model")}
        updates.append(UpdateOne(key, {"$set": _to_mongo(document)}, upsert=True))
    if updates:
        await db.law_chunks.bulk_write(updates, ordered=False)


async def delete_old_chunks(db: AsyncDatabase, current: Collection[str]) -> int:
    """Remove chunks of every variant whose section version no longer exists."""
    stored = {document["chunk_id"] async for document in db.law_chunks.find({}, {"chunk_id": 1})}
    old = sorted(stored.difference(current))
    if not old:
        return 0
    await db.search_contexts.delete_many({"chunk_id": {"$in": old}})
    return (await db.law_chunks.delete_many({"chunk_id": {"$in": old}})).deleted_count


async def delete_variant(db: AsyncDatabase, variant: str) -> int:
    """Remove every chunk of one variant."""
    return (await db.law_chunks.delete_many({"variant": variant})).deleted_count


async def read_contexts(db: AsyncDatabase) -> dict[str, dict]:
    """Read every saved search context by chunk ID."""
    cursor = db.search_contexts.find({}, {"_id": 0})
    return {document["chunk_id"]: document async for document in cursor}


async def save_contexts(db: AsyncDatabase, documents: Sequence[dict]) -> None:
    """Create or replace search contexts."""
    updates = [UpdateOne({"chunk_id": d["chunk_id"]}, {"$set": d}, upsert=True) for d in documents]
    if updates:
        await db.search_contexts.bulk_write(updates, ordered=False)


def _usage_key(provider: str, model: str) -> dict:
    """Build the key of today's counter, by the UTC date."""
    return {"provider": provider, "model": model, "day": datetime.now(UTC).date().isoformat()}


async def _add_usage(db: AsyncDatabase, provider: str, model: str, amounts: dict) -> None:
    """Add to today's counter in one atomic update."""
    change = {"$inc": amounts, "$set": {"expires_at": datetime.now(UTC) + timedelta(USAGE_DAYS)}}
    await db.usage_counters.update_one(_usage_key(provider, model), change, upsert=True)


async def count_request(db: AsyncDatabase, provider: str, model: str) -> None:
    """Count one request that is about to be sent."""
    await _add_usage(db, provider, model, {"requests": 1, "tokens": 0})


async def count_tokens(db: AsyncDatabase, provider: str, model: str, tokens: int) -> None:
    """Count the tokens of a finished request."""
    await _add_usage(db, provider, model, {"requests": 0, "tokens": tokens})


async def requests_today(db: AsyncDatabase, provider: str, model: str) -> int:
    """Read how many requests were sent to a model today."""
    found = await db.usage_counters.find_one(_usage_key(provider, model), {"requests": 1})
    return found["requests"] if found else 0


async def find_sections(db: AsyncDatabase, number: str, act_id: str | None) -> list[Section]:
    """Read every version of a section number, in one act or in all acts.

    Args:
        db: The application database.
        number: The exact section number, such as 41A.
        act_id: The act, or None for every act.

    Returns:
        The sections, sorted by act and then by version.
    """
    query = {"number": number} | ({"act_id": act_id} if act_id else {})
    cursor = db.sections.find(query, {"_id": 0})
    cursor = cursor.sort([("act_id", ASCENDING), ("version", ASCENDING)]).limit(MAX_PAGE)
    return [_read_section(document) for document in await cursor.to_list(MAX_PAGE)]


async def read_sections(db: AsyncDatabase, ids: Collection[str]) -> list[Section]:
    """Read every version of the sections that have or hold one of these IDs."""
    if not ids:
        return []
    wanted = {"$in": sorted(ids)}
    query = {"$or": [{"section_id": wanted}, {"provisions.provision_id": wanted}]}
    cursor = db.sections.find(query, {"_id": 0})
    cursor = cursor.sort([("section_id", ASCENDING), ("version", ASCENDING)]).limit(MAX_PAGE)
    return [_read_section(document) for document in await cursor.to_list(MAX_PAGE)]


async def replace_text_links(db: AsyncDatabase, act_id: str, links: Sequence[SectionLink]) -> None:
    """Save the links read from the text of an act and remove those that are gone.

    Args:
        db: The application database.
        act_id: The act whose text holds the references.
        links: The complete list of links from this act.
    """
    await replace_links(db, links)
    current = {(link.from_id, link.to_id, link.type.value) for link in links}
    query = {"source": "text", "from_id": {"$regex": f"^{act_id}-"}}
    stored = [d async for d in db.section_links.find(query, {"from_id": 1, "to_id": 1, "type": 1})]
    for document in stored:
        key = {name: document[name] for name in ("from_id", "to_id", "type")}
        if tuple(key.values()) not in current:
            await db.section_links.delete_many(key)


async def read_links(db: AsyncDatabase, from_ids: Collection[str]) -> list[SectionLink]:
    """Read the links that leave these provisions, except the links from old to new law."""
    if not from_ids:
        return []
    query = {"from_id": {"$in": sorted(from_ids)}, "type": {"$ne": LinkType.REPLACED_BY.value}}
    cursor = db.section_links.find(query, {"_id": 0})
    cursor = cursor.sort([("from_id", ASCENDING), ("to_id", ASCENDING)]).limit(MAX_LINKS)
    return [SectionLink.model_validate(d) for d in await cursor.to_list(MAX_LINKS)]


def _vector_filter(
    lane: dict[str, DateWindow], search: SearchFilter, variant: str, dense_model: str
) -> dict:
    """Write the filter of one lane for vector search."""
    acts = [
        {
            "$and": [
                {"act_id": act_id},
                {"effective_from": {"$lte": _to_mongo(window.end)}},
                {"effective_to": {"$gte": _to_mongo(window.start)}},
            ]
        }
        for act_id, window in lane.items()
    ]
    return {
        "$and": [
            {"variant": variant},
            {"dense_model": dense_model},
            {"state": {"$in": search.states}},
            {"status": {"$in": _to_mongo(list(search.statuses))}},
            {"$or": acts},
        ]
    }


def _text_filter(
    lane: dict[str, DateWindow], search: SearchFilter, variant: str, dense_model: str
) -> list[dict]:
    """Write the same filter of one lane for full-text search."""
    acts = [
        {
            "compound": {
                "filter": [
                    {"equals": {"path": "act_id", "value": act_id}},
                    {"range": {"path": "effective_from", "lte": _to_mongo(window.end)}},
                    {"range": {"path": "effective_to", "gte": _to_mongo(window.start)}},
                ]
            }
        }
        for act_id, window in lane.items()
    ]
    return [
        {"equals": {"path": "variant", "value": variant}},
        {"equals": {"path": "dense_model", "value": dense_model}},
        {"in": {"path": "state", "value": search.states}},
        {"in": {"path": "status", "value": _to_mongo(list(search.statuses))}},
        {"compound": {"should": acts, "minimumShouldMatch": 1}},
    ]


def search_pipelines(
    lane: dict[str, DateWindow],
    search: SearchFilter,
    texts: Sequence[str],
    vectors: Sequence[Sequence[float]],
    settings: Settings,
) -> dict[str, list[dict]]:
    """Write one vector pipeline and one text pipeline for each query, with the same filter.

    Args:
        lane: The acts to search, with the days on which each one must have been in force.
        search: The states and statuses.
        texts: The queries for full-text search.
        vectors: The queries as vectors.
        settings: The application settings.

    Returns:
        The pipelines by name.
    """
    names = (settings.search_variant, settings.dense_model)
    limit = settings.search_limit
    pipelines: dict[str, list[dict]] = {}
    for number, vector in enumerate(vectors):
        stage = {
            "index": VECTOR_INDEX,
            "path": "vector",
            "queryVector": list(vector),
            "numCandidates": settings.search_candidates,
            "limit": limit,
            "filter": _vector_filter(lane, search, *names),
        }
        pipelines[f"vector_{number}"] = [{"$vectorSearch": stage}]
    for number, text in enumerate(texts):
        words = {"text": {"query": text, "path": "search_text"}}
        compound = {"must": [words], "filter": _text_filter(lane, search, *names)}
        stage = {"index": TEXT_INDEX, "compound": compound}
        pipelines[f"text_{number}"] = [{"$search": stage}, {"$limit": limit}]
    return pipelines


async def run_search(
    db: AsyncDatabase, pipelines: dict[str, list[dict]], timeout_ms: int
) -> tuple[list[dict], str]:
    """Run the pipelines and fuse their results by rank.

    MongoDB fuses them in one request. If the cluster rejects that stage, the pipelines run one
    after the other and are fused here with the same formula.

    Args:
        db: The application database.
        pipelines: The output of search_pipelines.
        timeout_ms: The most time one database request may take.

    Returns:
        The chunks, best first, and where they were fused: mongodb or python. Each chunk has its
        IDs, its score, and under found_by the rank and own score in each pipeline.

    Raises:
        PyMongoError: The database failed.
    """
    if not pipelines:
        return [], "none"
    try:
        return await _fuse_in_mongodb(db, pipelines, timeout_ms), "mongodb"
    except OperationFailure as error:
        if error.timeout:
            raise
        log.warning("rank_fusion_rejected", error_code=error.code)
    return await _fuse_in_python(db, pipelines, timeout_ms), "python"


async def _fuse_in_mongodb(
    db: AsyncDatabase, pipelines: dict[str, list[dict]], timeout_ms: int
) -> list[dict]:
    """Run all pipelines in one $rankFusion stage."""
    fields = {name: 1 for name in HIT_FIELDS} | {"_id": 0}
    scores = {"score": {"$meta": "score"}, "score_details": {"$meta": "scoreDetails"}}
    stages = [
        {"$rankFusion": {"input": {"pipelines": pipelines}, "scoreDetails": True}},
        {"$project": fields | scores},
    ]
    cursor = await db.law_chunks.aggregate(stages, maxTimeMS=timeout_ms)
    hits = await cursor.to_list(None)
    for hit in hits:
        details = hit.pop("score_details", None) or {}
        hit["found_by"] = {
            item["inputPipelineName"]: (item["rank"], item.get("value"))
            for item in details.get("details", [])
            if isinstance(item.get("rank"), int) and item["rank"] > 0
        }
    return _best_first(hits)


async def _fuse_in_python(
    db: AsyncDatabase, pipelines: dict[str, list[dict]], timeout_ms: int
) -> list[dict]:
    """Run the pipelines one by one and add up 1 / (60 + rank) for each chunk."""
    fields = {name: 1 for name in HIT_FIELDS} | {"_id": 0}
    hits: dict[str, dict] = {}
    for name, stages in pipelines.items():
        kind = "vectorSearchScore" if name.startswith("vector") else "searchScore"
        project = {"$project": fields | {"own_score": {"$meta": kind}}}
        cursor = await db.law_chunks.aggregate([*stages, project], maxTimeMS=timeout_ms)
        for rank, found in enumerate(await cursor.to_list(None), start=1):
            own_score = found.pop("own_score", None)
            hit = hits.setdefault(found["chunk_id"], found | {"score": 0.0, "found_by": {}})
            hit["score"] += 1 / (RRF_CONSTANT + rank)
            hit["found_by"][name] = (rank, own_score)
    return _best_first(list(hits.values()))


def _best_first(hits: list[dict]) -> list[dict]:
    """Sort by score, and by ID when scores are equal, so that the order never changes."""
    return sorted(hits, key=lambda hit: (-hit["score"], hit["chunk_id"]))
