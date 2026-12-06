"""Pair inquiry slips transferred from the east and west guard posts.

Two posts may independently receive a help request from the same touring party.
Rangers want a short list of slip pairs whose shared landmarks make the same
party likely. The recommendation rule is deliberately conservative:

* a candidate needs at least one shared landmark;
* among candidates, first maximise the number of pairs, then the total shared
  landmark count (see :mod:`service.domain.slip_matching`);
* only edges that belong to *every* optimal matching are recommended.

Rangers verify a recommended pair face to face and merge the two slips into one
handled case. A merge is kept even if a landmark correction arriving later
overturns the original match; the remaining open slips are simply re-paired.
When a correction and a verification carry the same event time they cannot both
take effect: a correction booked first makes the merge recompute and, if the
pair is no longer recommended, refuse it; a merge booked first makes the
same-time correction fail, while the merge itself is retained.
"""

import json

from ..errors import ServiceError
from . import slip_matching
from .ranger_notices import identifier, integer

POSTS = ("east", "west")
MAX_LANDMARKS = 16


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS inquiry_slip(
            slip TEXT PRIMARY KEY,
            post TEXT NOT NULL CHECK(post IN ('east','west')),
            revision INTEGER NOT NULL CHECK(revision > 0),
            landmarks TEXT NOT NULL,
            registered_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS slip_revision(
            slip TEXT NOT NULL,
            revision INTEGER NOT NULL,
            landmarks TEXT NOT NULL,
            recorded_at INTEGER NOT NULL,
            PRIMARY KEY(slip,revision),
            FOREIGN KEY(slip) REFERENCES inquiry_slip(slip)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS merged_pair(
            merge_id TEXT PRIMARY KEY,
            east_slip TEXT NOT NULL UNIQUE,
            west_slip TEXT NOT NULL UNIQUE,
            revisions TEXT NOT NULL,
            shared_landmarks TEXT NOT NULL,
            shared_count INTEGER NOT NULL,
            merged_at INTEGER NOT NULL,
            FOREIGN KEY(east_slip) REFERENCES inquiry_slip(slip),
            FOREIGN KEY(west_slip) REFERENCES inquiry_slip(slip)
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS merged_pair_time ON merged_pair(merged_at)")
    # Append-only ledger giving every state-changing event a global order. At an
    # equal event time a landmark correction always outranks a verification
    # merge, so the documented "correction booked first" rule holds regardless of
    # which transaction physically commits first under BEGIN IMMEDIATE.
    db.execute("""
        CREATE TABLE IF NOT EXISTS slip_event(
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            at INTEGER NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('register','correct','merge')),
            ref TEXT NOT NULL
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS slip_event_time ON slip_event(at,seq)")


def _last_event(db):
    return db.execute("SELECT at, kind FROM slip_event ORDER BY seq DESC LIMIT 1").fetchone()


def _assert_event_order(db, at, kind, ref):
    """Reject events inserted strictly before an event already booked.

    Same-time correction and merge are mutually exclusive: ``correct`` rejects
    when a merge at that time or later exists, and a merge recomputes the
    recommendation so a correction booked first that breaks the pair makes the
    requested pair disappear and is refused there instead.
    """
    last = _last_event(db)
    if last is not None and last["at"] > at:
        raise ServiceError(409, "event_backdated",
                           "An event at a later time is already booked")
    db.execute("INSERT INTO slip_event(at,kind,ref) VALUES (?,?,?)", (at, kind, ref))


def landmark_list(value):
    if not isinstance(value, list) or not value or len(value) > MAX_LANDMARKS:
        raise ValueError(f"landmarks must be an array of 1 to {MAX_LANDMARKS} entries")
    result = sorted({identifier(mark) for mark in value})
    if len(result) != len(value):
        raise ValueError("landmark identifiers must be unique")
    return result


def _slip(db, slip):
    row = db.execute("SELECT * FROM inquiry_slip WHERE slip=?", (slip,)).fetchone()
    if row is None:
        raise ServiceError(404, "slip_missing", "No inquiry slip with this identifier")
    return row


def _merged_lookup(db, slip):
    return db.execute(
        "SELECT merge_id FROM merged_pair WHERE east_slip=? OR west_slip=?",
        (slip, slip),
    ).fetchone()


def _public_slip(row):
    return {
        "slip": row["slip"], "post": row["post"], "revision": row["revision"],
        "landmarks": json.loads(row["landmarks"]),
        "registered_at": row["registered_at"], "updated_at": row["updated_at"],
    }


def register(db, data):
    slip = identifier(data["slip"])
    post = data["post"]
    if post not in POSTS:
        raise ValueError("post must be 'east' or 'west'")
    landmarks = landmark_list(data["landmarks"])
    at = integer(data["at"], "at")
    if db.execute("SELECT 1 FROM inquiry_slip WHERE slip=?", (slip,)).fetchone():
        raise ServiceError(409, "slip_exists", "This slip identifier is already registered")
    _assert_event_order(db, at, "register", slip)
    encoded = json.dumps(landmarks)
    db.execute("""
        INSERT INTO inquiry_slip(slip,post,revision,landmarks,registered_at,updated_at)
        VALUES (?,?,1,?,?,?)
    """, (slip, post, encoded, at, at))
    db.execute("""
        INSERT INTO slip_revision(slip,revision,landmarks,recorded_at) VALUES (?,?,?,?)
    """, (slip, 1, encoded, at))
    return _public_slip(_slip(db, slip))


def correct(db, data):
    slip = identifier(data["slip"])
    revision = integer(data["revision"], "revision", 1)
    landmarks = landmark_list(data["landmarks"])
    at = integer(data["at"], "at")
    row = _slip(db, slip)
    expected = row["revision"] + 1
    if revision != expected:
        raise ServiceError(409, "revision_conflict", f"Next slip revision is {expected}")
    if at < row["updated_at"]:
        raise ServiceError(409, "slip_backdated", "Corrections cannot move backwards in time")
    # A verification racing at the same timestamp loses to the correction, so the
    # correction must surface the conflict rather than silently coexisting with a
    # merge booked at that exact time. The merge record itself is never deleted.
    rival = db.execute(
        "SELECT merge_id FROM merged_pair "
        "WHERE (east_slip=? OR west_slip=?) AND merged_at>=? LIMIT 1",
        (slip, slip, at),
    ).fetchone()
    if rival is not None:
        raise ServiceError(409, "merge_raced_correction",
                           "A verification at or after this time was booked first under "
                           "the old landmarks; retain that merge and correct the open slips")
    _assert_event_order(db, at, "correct", slip)
    encoded = json.dumps(landmarks)
    db.execute("""
        INSERT INTO slip_revision(slip,revision,landmarks,recorded_at) VALUES (?,?,?,?)
    """, (slip, revision, encoded, at))
    db.execute("""
        UPDATE inquiry_slip SET revision=?, landmarks=?, updated_at=? WHERE slip=?
    """, (revision, encoded, at, slip))
    return _public_slip(_slip(db, slip))


def _open_slips(db, at=None):
    rows = db.execute("SELECT * FROM inquiry_slip ORDER BY slip").fetchall()
    east, west, landmarks = [], [], {}
    for row in rows:
        if at is not None and row["registered_at"] > at:
            continue
        if at is not None:
            revision = db.execute("""
                SELECT landmarks FROM slip_revision
                WHERE slip=? AND recorded_at<=? ORDER BY revision DESC LIMIT 1
            """, (row["slip"], at)).fetchone()
            if revision is None:
                continue
            marks = set(json.loads(revision["landmarks"]))
        else:
            marks = set(json.loads(row["landmarks"]))
        merged = db.execute(
            "SELECT 1 FROM merged_pair WHERE (east_slip=? OR west_slip=?) "
            + ("AND merged_at<=?" if at is not None else ""),
            (row["slip"], row["slip"], at) if at is not None else (row["slip"], row["slip"]),
        ).fetchone()
        if merged:
            continue
        if row["post"] == "east":
            east.append(row["slip"])
        else:
            west.append(row["slip"])
        landmarks[row["slip"]] = marks
    return east, west, landmarks


def recommendation(db, at=None):
    """Compute the recommendation over slips that are still open.

    With ``at`` set, the recommendation is rebuilt from landmark revisions and
    merges visible at that event time, so read-backs are stable history rather
    than a live-state leak.
    """
    east, west, landmarks = _open_slips(db, at)
    edges = slip_matching.candidate_edges(east, west, landmarks)
    mandatory, (pair_count, shared_total) = slip_matching.mandatory_pairs(east, west, edges)
    pairs = [
        {
            "east_slip": edges[index].east,
            "west_slip": edges[index].west,
            "shared_landmarks": edges[index].shared,
            "shared_count": edges[index].weight,
        }
        for index in sorted(mandatory, key=lambda i: (edges[i].east, edges[i].west))
    ]
    return {
        "optimal_pair_count": pair_count,
        "optimal_shared_total": shared_total,
        "recommended": pairs,
    }


def recommend(db, data):
    at = data.get("at")
    if at is not None:
        integer(at, "at")
    return recommendation(db, at)


def read_pairing(db, data):
    at = integer(data["at"], "at")
    current = recommendation(db, at)
    merged = [
        {
            "merge_id": row["merge_id"], "east_slip": row["east_slip"],
            "west_slip": row["west_slip"], "revisions": json.loads(row["revisions"]),
            "shared_landmarks": json.loads(row["shared_landmarks"]),
            "shared_count": row["shared_count"], "merged_at": row["merged_at"],
        }
        for row in db.execute(
            "SELECT * FROM merged_pair WHERE merged_at<=? ORDER BY merged_at,merge_id", (at,))
    ]
    return {"at": at, "recommended": current["recommended"],
            "optimal_pair_count": current["optimal_pair_count"],
            "optimal_shared_total": current["optimal_shared_total"],
            "merged": merged}


def merge_pair(db, data):
    merge_id = identifier(data["merge"])
    east_slip = identifier(data["east_slip"])
    west_slip = identifier(data["west_slip"])
    at = integer(data["at"], "at")
    east_row = _slip(db, east_slip)
    west_row = _slip(db, west_slip)
    if east_row["post"] != "east" or west_row["post"] != "west":
        raise ServiceError(422, "post_mismatch",
                           "A pair needs one east-post slip and one west-post slip")
    for slip in (east_slip, west_slip):
        if _merged_lookup(db, slip) is not None:
            raise ServiceError(409, "slip_already_merged", "One of the slips is already merged")
    _assert_event_order(db, at, "merge", merge_id)
    # The recommendation is recomputed inside the same transaction, so a
    # correction booked first simply makes the requested pair disappear here.
    current = recommendation(db)
    endorsed = {(pair["east_slip"], pair["west_slip"])
                for pair in current["recommended"]}
    if (east_slip, west_slip) not in endorsed:
        raise ServiceError(409, "pair_not_recommended",
                           "Only pairs present in every optimal matching can be merged")
    shared = sorted(set(json.loads(east_row["landmarks"]))
                    & set(json.loads(west_row["landmarks"])))
    revisions = json.dumps({"east_slip": east_row["revision"],
                            "west_slip": west_row["revision"]}, sort_keys=True)
    db.execute("""
        INSERT INTO merged_pair(merge_id,east_slip,west_slip,revisions,
            shared_landmarks,shared_count,merged_at)
        VALUES (?,?,?,?,?,?,?)
    """, (merge_id, east_slip, west_slip, revisions,
          json.dumps(shared), len(shared), at))
    row = db.execute("SELECT * FROM merged_pair WHERE merge_id=?", (merge_id,)).fetchone()
    return {
        "merge_id": row["merge_id"], "east_slip": row["east_slip"],
        "west_slip": row["west_slip"], "revisions": json.loads(row["revisions"]),
        "shared_landmarks": json.loads(row["shared_landmarks"]),
        "shared_count": row["shared_count"], "merged_at": row["merged_at"],
    }


def history(db, data):
    slip = identifier(data["slip"])
    _slip(db, slip)
    limit = integer(data.get("limit", 20), "limit", 1, 100)
    rows = db.execute("""
        SELECT revision, landmarks, recorded_at FROM slip_revision
        WHERE slip=? ORDER BY revision DESC LIMIT ?
    """, (slip, limit))
    return {"slip": slip,
            "revisions": [{"revision": row["revision"],
                           "landmarks": json.loads(row["landmarks"]),
                           "recorded_at": row["recorded_at"]} for row in rows]}
