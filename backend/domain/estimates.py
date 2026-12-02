"""Durable estimate submissions and version-fenced asynchronous calculation.

An estimate is created together with its ``fit_string_set`` queue job. When a
sample correction advances the bridge corpus version, every still-open estimate
of that bridge gets a recompute job tagged with the new version. A fit that
crosses a correction mid-calculation discards its stale sheet (the worker job
records a ``superseded`` marker) and the correction's recompute job issues the
sheet built from the corrected samples; jobs that start after the correction
simply load the new rows.
"""
from core.errors import DomainError
from core.jobs import enqueue
from domain import bridge_book, corpus, history, orders, pls_model, predictions


def submit(conn, order_code, *, reason="estimate"):
    """Create an estimate registry row and its queued fit job."""
    order = orders.get(conn, order_code)
    guitar = bridge_book.guitar(conn, order["instrument"])
    bridge = guitar["bridge_type"]
    version = corpus.version(conn, bridge)
    estimate = conn.execute(
        "INSERT INTO estimate_requests(order_code,bridge_type,status,generation,corpus_version) "
        "VALUES(%s,%s,'queued',1,%s) RETURNING *",
        (order_code, bridge, version),
    ).fetchone()
    job = enqueue(conn, "fit_string_set", {
        "order": order_code,
        "estimate_id": estimate["id"],
        "corpus_version": version,
        "reason": reason,
    })
    conn.execute("UPDATE estimate_requests SET job_id=%s WHERE id=%s", (job["id"], estimate["id"]))
    estimate["job_id"] = job["id"]
    job["estimate_id"] = estimate["id"]
    return estimate, job


def get(conn, ident):
    row = conn.execute("SELECT * FROM estimate_requests WHERE id=%s", (ident,)).fetchone()
    if row is None:
        raise DomainError(404, "Estimate request not found")
    return row


def open_for_bridge(conn, bridge):
    return conn.execute(
        "SELECT * FROM estimate_requests WHERE bridge_type=%s AND status='queued' ORDER BY id",
        (bridge,),
    ).fetchall()


def _superseded(payload, version):
    return {
        "superseded": True,
        "order": payload.get("order"),
        "estimate_id": payload.get("estimate_id"),
        "corpus_version": version,
        "reason": "newer_sample_version",
    }


def execute(conn, payload):
    """Run one fit job inside the worker transaction.

    The samples are read first; the corpus version observed with them is the
    version this fit is based on. If the corpus advances while the fit is in
    flight (a correction lands halfway through), the stale sheet is discarded
    and the correction's version-pinned recompute job issues the new sheet.
    Jobs that start after a correction simply load the corrected rows.
    """
    order_code = payload["order"]
    estimate_id = payload.get("estimate_id")

    order = orders.get(conn, order_code, lock=True)
    if order["state"] != "planned":
        raise DomainError(409, "Bench plan has already been consumed")
    guitar = bridge_book.guitar(conn, order["instrument"])
    kit = bridge_book.kit(conn, order["kit"])
    bridge = guitar["bridge_type"]

    samples = history.load(conn, bridge)
    version_loaded = corpus.version(conn, bridge)

    prediction, digest = pls_model.infer({**kit, **guitar}, samples)

    version_finished = corpus.version(conn, bridge)
    if version_finished > version_loaded:
        # A correction committed after these samples were loaded (the fit was
        # already halfway). Do not issue a stale sheet; the correction's
        # recompute job for this estimate recalculates with corrected samples.
        return _superseded(payload, version_finished)

    sheet = predictions.insert_sheet(
        conn, order_code, prediction, digest,
        corpus_version=version_finished, samples=samples, estimate_id=estimate_id,
    )
    if estimate_id is not None:
        conn.execute(
            "UPDATE estimate_requests SET status='done', prediction_id=%s, "
            "corpus_version=%s, updated_at=now() WHERE id=%s",
            (sheet["id"], version_finished, estimate_id),
        )
    return sheet
