"""Save scope-checked predictions tied to the selected guitar and sealed kit.

Each sheet pins the bridge corpus version and the exact bench sample rows
(revision and values) used for the fit, so the estimation API can later show
which sample version produced an issued estimate.
"""
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import history


def insert_sheet(conn, order, prediction, digest, *, corpus_version=None, samples=None, estimate_id=None):
    sample_rows = list(samples or [])
    snapshot = [{k: row[k] for k in ("code", "revision", *history.SAMPLE_FIELDS)} for row in sample_rows]
    revisions = {row["code"]: int(row["revision"]) for row in sample_rows}
    if corpus_version is not None:
        prediction = {
            **prediction,
            "corpus_version": int(corpus_version),
            "sample_version": int(corpus_version),
            "sample_revisions": revisions,
            "sample_codes": sorted(revisions),
        }
    return conn.execute(
        "INSERT INTO fit_predictions"
        "(order_code,prediction,corpus_hash,corpus_version,sample_revisions,sample_snapshot,estimate_id) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (
            order, Jsonb(prediction), digest, corpus_version,
            Jsonb(revisions), Jsonb(snapshot), estimate_id,
        ),
    ).fetchone()


def get(conn, ident):
    row = conn.execute("SELECT * FROM fit_predictions WHERE id=%s", (ident,)).fetchone()
    if row is None:
        raise DomainError(404,"String fit prediction not found")
    # Compatibility aliases for callers that read the sample version/values
    # directly from the estimation resource.
    row["version"] = row.get("corpus_version")
    row["sample_version"] = row.get("corpus_version")
    row["sample_versions"] = row.get("sample_revisions")
    row["samples"] = row.get("sample_snapshot")
    return row


def for_order(conn, code):
    return conn.execute(
        "SELECT * FROM fit_predictions WHERE order_code=%s ORDER BY id DESC", (code,),
    ).fetchall()
