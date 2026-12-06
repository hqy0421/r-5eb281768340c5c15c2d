"""Pair mid-process witness tiles with the finished tile from the same group.

A group may be registered before either reading exists. A witness reading
records where the tile was held back; it never participates in finished-tile
comparisons because witness observations carry their own ``kind``.
"""

from graintrace.archive import identifier, label, object_body, choice, SLOTS, integer


def _link_request(body):
    object_body(body)
    group = identifier(body.get("group"))
    batch = identifier(body.get("batch"))
    slot = choice(body.get("slot"), SLOTS, "slot")
    return group, batch, slot


def register_group(store, db, body):
    object_body(body)
    code = identifier(body.get("code"))
    name = label(body.get("label"))
    held_step = integer(body.get("held_step"), 0, 12)
    store.create_witness_group(db, code, name, held_step)
    return {"code": code, "label": name, "held_step": held_step}


def link_witness(store, db, body):
    group, batch, slot = _link_request(body)
    return store.attach_witness(db, group, batch, slot)


def link_final(store, db, body):
    group, batch, slot = _link_request(body)
    return store.attach_final(db, group, batch, slot)


def group_index(store, db):
    groups = store.witness_groups(db)
    rows = []
    for group in groups:
        missing = []
        if group["witness"] is None:
            missing.append("witness")
        if group["final"] is None:
            missing.append("final")
        rows.append({
            "code": group["code"],
            "label": group["label"],
            "held_step": group["held_step"],
            "witness": group["witness"],
            "final": group["final"],
            "missing": missing,
            "complete": not missing,
        })
    return {
        "groups": rows,
        "total": len(rows),
        "complete": sum(1 for row in rows if row["complete"]),
        "awaiting": sum(1 for row in rows if row["missing"]),
    }
