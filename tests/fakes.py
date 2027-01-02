import copy
import re
from types import SimpleNamespace

from pymongo.errors import OperationFailure

OPERATORS = {
    "$lte": lambda value, limit: value is not None and value <= limit,
    "$gte": lambda value, limit: value is not None and value >= limit,
    "$gt": lambda value, limit: value is not None and value > limit,
    "$lt": lambda value, limit: value is not None and value < limit,
    "$in": lambda value, options: value in options,
    "$nin": lambda value, options: value not in options,
    "$ne": lambda value, other: value != other,
    "$regex": lambda value, pattern: re.search(pattern, value or "") is not None,
}


def _values(document, name):
    first, _, rest = name.partition(".")
    value = document.get(first)
    if not rest:
        return [value]
    return [found for item in value or [] for found in _values(item, rest)]


def _matches(document, query):
    for name, wanted in query.items():
        if name == "$or":
            if not any(_matches(document, option) for option in wanted):
                return False
        elif name == "$and":
            if not all(_matches(document, option) for option in wanted):
                return False
        elif isinstance(wanted, dict) and any(key.startswith("$") for key in wanted):
            values = _values(document, name)
            if not all(any(OPERATORS[op](v, arg) for v in values) for op, arg in wanted.items()):
                return False
        elif wanted not in _values(document, name):
            return False
    return True


def _clause_matches(document, clause):
    (kind, options), *rest = clause.items()
    assert not rest
    if kind == "equals":
        return document.get(options["path"]) == options["value"]
    if kind == "in":
        return document.get(options["path"]) in options["value"]
    if kind == "range":
        limits = {f"${name}": value for name, value in options.items() if name != "path"}
        return _matches(document, {options["path"]: limits})
    assert kind == "compound"
    required = all(_clause_matches(document, item) for item in options.get("filter", []))
    optional = options.get("should", [])
    found = sum(_clause_matches(document, item) for item in optional)
    return required and found >= options.get("minimumShouldMatch", 0)


def _vector_search(documents, stage):
    scored = []
    for document in documents:
        if "vector" in document and _matches(document, stage["filter"]):
            pairs = zip(document["vector"], stage["queryVector"], strict=True)
            scored.append((sum(a * b for a, b in pairs), document))
    return sorted(scored, key=lambda pair: -pair[0])[: stage["limit"]]


def _text_search(documents, stage):
    compound = stage["compound"]
    words = set(compound["must"][0]["text"]["query"].lower().split())
    scored = []
    for document in documents:
        if all(_clause_matches(document, clause) for clause in compound["filter"]):
            score = len(words & set(document["search_text"].lower().split()))
            if score:
                scored.append((float(score), document))
    return sorted(scored, key=lambda pair: -pair[0])


def _run_pipeline(documents, stages):
    first = stages[0]
    if "$vectorSearch" in first:
        scored = _vector_search(documents, first["$vectorSearch"])
    else:
        scored = _text_search(documents, first["$search"])
    for stage in stages[1:]:
        scored = scored[: stage["$limit"]]
    return scored


def _run_fusion(documents, stage):
    fused = {}
    for name, stages in stage["input"]["pipelines"].items():
        for rank, (score, document) in enumerate(_run_pipeline(documents, stages), start=1):
            entry = fused.setdefault(document["chunk_id"], [0.0, document, []])
            entry[0] += 1 / (60 + rank)
            entry[2].append({"inputPipelineName": name, "rank": rank, "value": score})
    absent = {"inputPipelineName": "other", "rank": "NA"}
    return [
        {**document, "score": score, "score_details": {"details": [*details, absent]}}
        for score, document, details in fused.values()
    ]


def _project(document, fields):
    copied = copy.deepcopy(document)
    wanted = [name for name, keep in (fields or {}).items() if keep]
    if wanted:
        return {name: copied[name] for name in wanted if name in copied}
    return copied


def _apply(document, change):
    document.update(copy.deepcopy(change.get("$set", {})))
    for name, amount in change.get("$inc", {}).items():
        document[name] = document.get(name, 0) + amount


def fake_cursor(documents):
    state = {"documents": documents}

    async def walk():
        for document in state["documents"]:
            yield document

    async def to_list(length=None):
        return state["documents"][:length]

    def sort(key, direction=1):
        pairs = key if isinstance(key, list) else [(key, direction)]
        for name, order in reversed(pairs):
            state["documents"].sort(key=lambda item, n=name: item[n], reverse=order < 0)
        return cursor

    def limit(size):
        state["documents"] = state["documents"][:size]
        return cursor

    class_free = SimpleNamespace(sort=sort, limit=limit, to_list=to_list)
    cursor = _iterable(class_free, walk)
    return cursor


def _iterable(namespace, walk):
    kind = type("FakeCursor", (SimpleNamespace,), {"__aiter__": lambda self: walk()})
    return kind(**vars(namespace))


def fake_collection(search_indexes=None):
    documents = []
    indexes = search_indexes if search_indexes is not None else []
    calls = []

    async def create_index(*args, **kwargs):
        calls.append(("create_index", args, kwargs))

    async def create_search_index(model):
        indexes.append({"name": model.document["name"], "queryable": True})

    async def list_search_indexes():
        return fake_cursor(list(indexes))

    async def update_one(query, change, upsert=False):
        for document in documents:
            if _matches(document, query):
                _apply(document, change)
                return
        if upsert:
            created = {k: v for k, v in query.items() if not isinstance(v, dict)}
            _apply(created, change)
            documents.append(created)

    async def find_one_and_update(query, change, upsert=False, **_):
        await update_one(query, change, upsert)
        return await find_one(query)

    async def bulk_write(operations, ordered=True):
        for operation in operations:
            await update_one(operation._filter, operation._doc, operation._upsert)

    async def find_one(query, fields=None):
        for document in documents:
            if _matches(document, query):
                return _project(document, fields)
        return None

    def find(query=None, fields=None):
        return fake_cursor([_project(d, fields) for d in documents if _matches(d, query or {})])

    async def delete_many(query):
        kept = [d for d in documents if not _matches(d, query)]
        removed = len(documents) - len(kept)
        documents[:] = kept
        return SimpleNamespace(deleted_count=removed)

    async def aggregate(stages, maxTimeMS=None):
        assert maxTimeMS
        calls.append(("aggregate", stages))
        fields = [name for name, keep in stages[-1]["$project"].items() if keep == 1]
        if "$rankFusion" in stages[0]:
            if collection.rejects_fusion:
                raise OperationFailure("Unrecognized pipeline stage", 40324)
            found = _run_fusion(documents, stages[0]["$rankFusion"])
            fields += ["score", "score_details"]
        else:
            scored = _run_pipeline(documents, stages[:-1])
            found = [{**document, "own_score": score} for score, document in scored]
            fields.append("own_score")
        return fake_cursor([{name: item[name] for name in fields} for item in found])

    async def count_documents(query):
        return sum(_matches(d, query) for d in documents)

    collection = SimpleNamespace(
        documents=documents,
        calls=calls,
        rejects_fusion=False,
        aggregate=aggregate,
        search_indexes=indexes,
        create_index=create_index,
        create_search_index=create_search_index,
        list_search_indexes=list_search_indexes,
        update_one=update_one,
        find_one_and_update=find_one_and_update,
        bulk_write=bulk_write,
        find_one=find_one,
        find=find,
        delete_many=delete_many,
        count_documents=count_documents,
    )
    return collection


COLLECTIONS = (
    "acts",
    "sections",
    "section_links",
    "offence_schedule",
    "search_contexts",
    "law_chunks",
    "usage_counters",
)


def fake_db(search_indexes=None):
    async def command(name):
        return {"ok": 1, "command": name}

    collections = {name: fake_collection() for name in COLLECTIONS}
    collections["law_chunks"] = fake_collection(search_indexes)
    return SimpleNamespace(command=command, **collections)
