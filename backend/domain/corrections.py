"""Correct a mis-recorded bench measurement without changing its sample code.

A correction updates the existing ``bench_histories`` row in place (the original
sample number stays the identity), appends a full revision, advances the bridge
corpus version, and reconciles every still-open estimate of the same bridge by
enqueueing version-pinned recompute jobs.

The correction ledger is idempotent: retries carrying the same correction id
(or an identical value set) return the original outcome and never dispatch a
second round of work or write the sample back to its old values.
"""
from datetime import date, datetime

from psycopg.types.json import Jsonb

from core.errors import DomainError
from core.jobs import enqueue
from domain import corpus, estimates, history


def _jsonable(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _same_numbers(a, b):
    return all(float(a[k]) == float(b[k]) for k in history.NUMERIC_FIELDS if k in a or k in b)


def _jobs_for_ids(conn, ids):
    ids = list(ids or [])
    if not ids:
        return []
    rows = conn.execute(
        "SELECT id, kind, status, created_at, completed_at FROM jobs WHERE id = ANY(%s) ORDER BY id",
        (ids,),
    ).fetchall()
    return [_jsonable(dict(row)) for row in rows]


def _envelope(conn, *, sample, ledger, replayed, recompute_jobs=None, attached_job=None):
    if recompute_jobs is None:
        recompute_jobs = _jobs_for_ids(conn, ledger["recompute_job_ids"])
    if attached_job is None and ledger.get("attached_job_id"):
        rows = _jobs_for_ids(conn, [ledger["attached_job_id"]])
        attached_job = rows[0] if rows else None
    envelope = {**dict(sample), "correction_id": ledger["correction_id"], "replayed": replayed,
                "changes": dict(ledger["changes"]) if ledger.get("changes") is not None else {},
                "corpus_version": int(ledger["corpus_version"]),
                "revision": int(sample["revision"]),
                "recompute_jobs": recompute_jobs,
                "job": attached_job}
    return _jsonable(envelope)


def get_ledger(conn, correction_id):
    row = conn.execute("SELECT * FROM sample_corrections WHERE correction_id=%s", (correction_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Sample correction not found")
    return row


def detail(conn, correction_id):
    ledger = get_ledger(conn, correction_id)
    sample = history.get(conn, ledger["sample_code"])
    return _envelope(conn, sample=sample, ledger=ledger, replayed=False)


def list_corrections(conn, limit=50):
    rows = conn.execute(
        "SELECT correction_id, sample_code, bridge_type, revision, corpus_version, "
        "changes, actor, created_at, applied_at FROM sample_corrections "
        "ORDER BY created_at DESC, correction_id DESC LIMIT %s", (limit,),
    ).fetchall()
    return _jsonable([dict(row) for row in rows])


def _replay(conn, ledger):
    sample = history.get(conn, ledger["sample_code"])
    return _envelope(conn, sample=sample, ledger=ledger, replayed=True)


def apply(conn, code, values, *, correction_id=None, actor=None,
          order_code=None, submit_estimate=False):
    """Apply a correction for sample ``code``.

    ``values`` may contain any subset of the sample fields; omitted fields keep
    their current recorded value. Returns a JSON-safe response envelope that is
    also the HTTP response body.
    """
    cid = (correction_id or "").strip() or None

    # Explicit idempotency key: the same correction is replayed verbatim.
    if cid:
        prior = conn.execute(
            "SELECT * FROM sample_corrections WHERE correction_id=%s", (cid,),
        ).fetchone()
        if prior is not None:
            return _replay(conn, prior)

    sample = history.get(conn, code, lock=True)
    bridge = sample["bridge_type"]

    if values.get("bridge_type") is not None and values["bridge_type"] != bridge:
        raise DomainError(409, "A bench sample cannot change bridge class while keeping its sample number")

    merged = {key: sample[key] for key in history.SAMPLE_FIELDS}
    for key in history.SAMPLE_FIELDS:
        if key in values and values[key] is not None:
            merged[key] = values[key]

    changed = {
        key: merged[key]
        for key in history.NUMERIC_FIELDS
        if float(merged[key]) != float(sample[key])
    }

    # Content-level idempotency for retries that resend the same corrected
    # record without an explicit correction id.
    if not changed:
        latest = conn.execute(
            "SELECT * FROM sample_corrections WHERE sample_code=%s ORDER BY revision DESC LIMIT 1",
            (code,),
        ).fetchone()
        if latest is not None and _same_numbers(dict(latest["resulting"]), merged):
            return _replay(conn, latest)
        # The record already matches the submitted values and no correction was
        # ever applied: nothing to do and no work to dispatch.
        return _jsonable({
            **dict(sample), "correction_id": cid, "replayed": True, "changed": False,
            "changes": {}, "corpus_version": corpus.version(conn, bridge),
            "revision": int(sample["revision"]), "recompute_jobs": [], "job": None,
        })

    new_revision = int(sample["revision"]) + 1

    # In-place correction: same primary key (original sample number), new values.
    conn.execute(
        "UPDATE bench_histories SET scale_mm=%s, gauge_index=%s, alloy_index=%s, "
        "baseline_action=%s, tension=%s, action=%s, revision=%s, updated_at=now() "
        "WHERE code=%s",
        (merged["scale_mm"], merged["gauge_index"], merged["alloy_index"],
         merged["baseline_action"], merged["tension"], merged["action"], new_revision, code),
    )
    updated = conn.execute("SELECT * FROM bench_histories WHERE code=%s", (code,)).fetchone()

    conn.execute(
        "INSERT INTO bench_sample_revisions"
        "(sample_code,revision,bridge_type,scale_mm,gauge_index,alloy_index,"
        "baseline_action,tension,action,correction_id) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (code, new_revision, bridge, merged["scale_mm"], merged["gauge_index"],
         merged["alloy_index"], merged["baseline_action"], merged["tension"],
         merged["action"], cid),
    )

    new_version = corpus.advance(conn, bridge)

    # Recompute every estimate of the same bridge that has no issued sheet yet.
    # Queued jobs load the new corpus when the worker reaches them; running jobs
    # fence on the corpus version and stand down in favour of these tagged jobs.
    recompute_jobs = []
    for estimate in estimates.open_for_bridge(conn, bridge):
        job = enqueue(conn, "fit_string_set", {
            "order": estimate["order_code"],
            "estimate_id": estimate["id"],
            "corpus_version": new_version,
            "reason": "sample_correction",
            "correction_id": cid,
            "sample_code": code,
        })
        recompute_jobs.append(dict(job))
        conn.execute(
            "UPDATE estimate_requests SET generation=generation+1, updated_at=now() WHERE id=%s",
            (estimate["id"],),
        )

    attached_job = None
    if order_code and submit_estimate:
        _attached_estimate, job = estimates.submit(conn, order_code, reason="correction_submission")
        attached_job = dict(job)

    correction_id = cid or f"CORR-{code}-{new_revision}-{datetime.utcnow().strftime('%Y%m%d%H%M%S%f')}"
    ledger = conn.execute(
        "INSERT INTO sample_corrections"
        "(correction_id,sample_code,bridge_type,revision,corpus_version,changes,resulting,"
        "recompute_job_ids,attached_job_id,actor) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (
            correction_id, code, bridge, new_revision, new_version,
            Jsonb(changed), Jsonb({key: merged[key] for key in history.SAMPLE_FIELDS}),
            [job["id"] for job in recompute_jobs],
            attached_job["id"] if attached_job else None,
            actor,
        ),
    ).fetchone()

    return _envelope(
        conn, sample=updated, ledger=ledger, replayed=False,
        recompute_jobs=recompute_jobs, attached_job=attached_job,
    )


def run_job(conn, payload):
    """Worker entry point for an explicitly queued sample_correction job."""
    return apply(
        conn,
        payload["code"],
        payload.get("values") or {},
        correction_id=payload.get("correction_id"),
        actor=payload.get("actor", "worker"),
        order_code=payload.get("order"),
        submit_estimate=bool(payload.get("submit_estimate")),
    )
