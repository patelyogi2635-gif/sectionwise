from datetime import date

from controllers import store
from controllers.indexing import make_chunks
from models.section import Act, Provision, ProvisionKind, Section, SectionStatus

OLD = {"effective_from": date(1900, 1, 1), "effective_to": date(2024, 6, 30)}
NEW = {"effective_from": date(2024, 7, 1), "effective_to": None}
PROPERTY = {"effective_from": date(1900, 1, 1), "effective_to": None}
DATES = {"ipc": OLD, "crpc": OLD, "bns": NEW, "bnss": NEW}


def law_act(act_id):
    dates = DATES.get(act_id, PROPERTY)
    return Act.model_validate(
        {
            "act_id": act_id,
            "title": f"The {act_id} Act",
            "short": act_id.upper(),
            "group": "test",
            "state": "IN",
            "raw_file": f"{act_id}.pdf",
            "last_section": None,
            "source_url": None,
            "downloaded_on": None,
            "text_as_of": date(2020, 1, 1),
            "sha256": None,
        }
        | dates
    )


def rule(name, text, kind="subsection", parent=None, status=None, state="IN"):
    return Provision(
        provision_id=name,
        label=f"({name.rpartition('-')[2]})",
        kind=ProvisionKind(kind),
        parent_id=parent,
        text=text,
        status=SectionStatus(status or "in_force"),
        state=state,
    )


def law_section(act_id, number, text, provisions=None, **changes):
    name = f"{act_id}-{number.lower()}"
    repealed = act_id in ("ipc", "crpc")
    status = SectionStatus.REPEALED if repealed else SectionStatus.IN_FORCE
    values = {
        "section_id": name,
        "act_id": act_id,
        "number": number,
        "sort_key": number.zfill(6),
        "title": f"Title {number}",
        "chapter": "CHAPTER I KITES",
        "text": text,
        "provisions": provisions or [rule(name, text, "main", status=status)],
        "status": status,
        "source_url": None,
        "page_start": 1,
        "page_end": 1,
        "content_hash": "0",
    }
    return Section.model_validate(values | DATES.get(act_id, PROPERTY) | changes)


async def load_law(db, sections, settings, vectors=None):
    by_act = {}
    for section in sections:
        by_act.setdefault(section.act_id, []).append(section)
    for act_id, group in by_act.items():
        act = law_act(act_id)
        await store.upsert_act(db, act)
        await store.upsert_sections(db, act_id, group)
        for section in group:
            for chunk in make_chunks(act, section, {}, settings.chunk_max_tokens):
                fields = chunk.model_dump(exclude={"prefix", "text"})
                extra = {
                    "variant": settings.search_variant,
                    "dense_model": settings.dense_model,
                    "search_text": chunk.text,
                    "vector": (vectors or {}).get(chunk.provision_id, [0.1, 0.1]),
                }
                await store.save_chunks(db, [fields | extra])
