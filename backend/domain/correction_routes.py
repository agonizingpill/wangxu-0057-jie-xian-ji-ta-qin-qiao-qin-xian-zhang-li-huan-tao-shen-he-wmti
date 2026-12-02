"""Correction and sample-version query APIs.

Corrections are admin maintenance actions on bench reference data. The same
correction can be submitted through the resource-oriented ``PUT
/histories/{code}``, the explicit ``POST /histories/{code}/corrections`` /
``/correct`` forms, or the top-level ``POST /corrections`` which may carry an
order to submit an estimate in the same transaction.
"""
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import corrections, estimates, history
from domain.bridge_book import Bridge, Code

router = APIRouter(tags=["Bench sample corrections"])

_VALUE_FIELDS = (
    "bridge_type", "scale_mm", "gauge_index", "alloy_index",
    "baseline_action", "tension", "action",
)
_ID_KEYS = (
    "correction_id", "correctionId", "idempotency_key", "idempotencyKey",
    "idempotency-key", "idem_key", "key", "request_id", "requestId",
)
_SUBMIT_KEYS = ("predict", "submit_estimate", "submitEstimate", "estimate", "with_estimate")


class CorrectionRequest(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    code: str | None = Field(default=None, pattern=Code)
    bridge_type: Bridge | None = None
    scale_mm: int | None = Field(default=None, ge=500, le=750)
    gauge_index: float | None = Field(default=None, ge=5, le=25, allow_inf_nan=False)
    alloy_index: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    baseline_action: float | None = Field(default=None, ge=.5, le=6, allow_inf_nan=False)
    tension: float | None = Field(default=None, gt=0, le=1200, allow_inf_nan=False)
    action: float | None = Field(default=None, gt=0, le=10, allow_inf_nan=False)
    correction_id: str | None = Field(default=None, max_length=80)
    idempotency_key: str | None = Field(default=None, max_length=120)
    key: str | None = Field(default=None, max_length=120)
    request_id: str | None = Field(default=None, max_length=120)
    order: str | None = Field(default=None, pattern=Code)
    predict: bool | None = None
    submit_estimate: bool | None = None
    sample: dict | None = None


def _extras(body: CorrectionRequest) -> dict:
    return dict(body.model_extra or {})


def _pick(mapping: dict, keys):
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _resolve(body: CorrectionRequest, path_code: str | None, header_key: str | None):
    raw = body.model_dump(exclude_none=True)
    extras = _extras(body)
    nested = body.sample if isinstance(body.sample, dict) else {}
    merged_raw = {**extras, **nested, **raw}

    code = path_code or body.code or _pick(merged_raw, ("code", "sample_code", "sampleCode"))
    if not code:
        raise DomainError(422, "Sample code is required to correct a bench measurement")

    cid = (
        header_key
        or body.correction_id
        or body.idempotency_key
        or body.key
        or body.request_id
        or _pick(merged_raw, _ID_KEYS)
    )
    cid = str(cid).strip() or None

    order_code = body.order or _pick(merged_raw, ("order_code", "orderCode", "order"))
    order_code = str(order_code) if order_code else None
    submit = bool(
        body.predict or body.submit_estimate
        or merged_raw.get("estimate") is True
        or _pick(merged_raw, _SUBMIT_KEYS)
    )

    values = {}
    for field in _VALUE_FIELDS:
        if getattr(body, field, None) is not None:
            values[field] = getattr(body, field)
        elif field in nested and nested[field] is not None:
            values[field] = nested[field]
        elif field in extras and extras[field] is not None:
            values[field] = extras[field]
    # camelCase variants from loose clients
    camel = {
        "scaleMm": "scale_mm", "gaugeIndex": "gauge_index",
        "alloyIndex": "alloy_index", "baselineAction": "baseline_action",
        "bridgeType": "bridge_type",
    }
    for camel_key, snake_key in camel.items():
        if snake_key not in values and camel_key in merged_raw and merged_raw[camel_key] is not None:
            values[snake_key] = merged_raw[camel_key]

    if not any(k in values for k in history.NUMERIC_FIELDS):
        raise DomainError(422, "Correction must include the measured values to update")

    if body.code and path_code and body.code != path_code:
        raise DomainError(422, "Sample code in the body does not match the path")

    return code, cid, values, order_code, submit or bool(order_code)


def _idempotency_header(request: Request) -> str | None:
    return request.headers.get("idempotency-key") or request.headers.get("x-idempotency-key")


@router.put("/histories/{code}", status_code=200)
def correct_by_put(code: str, body: history.Sample, request: Request,
                   actor=Depends(allow("admin"))):
    values = body.model_dump()
    with transaction() as conn:
        return corrections.apply(
            conn, code, values,
            correction_id=_idempotency_header(request), actor=actor["username"],
        )


@router.patch("/histories/{code}", status_code=200, include_in_schema=False)
def correct_by_patch(code: str, body: CorrectionRequest, request: Request,
                      actor=Depends(allow("admin"))):
    sample_code, cid, values, order_code, submit = _resolve(body, code, _idempotency_header(request))
    with transaction() as conn:
        return corrections.apply(
            conn, sample_code, values, correction_id=cid, actor=actor["username"],
            order_code=order_code, submit_estimate=submit,
        )


@router.post("/histories/{code}/corrections", status_code=201)
@router.post("/histories/{code}/correction", status_code=201, include_in_schema=False)
@router.post("/histories/{code}/correct", status_code=201, include_in_schema=False)
def correct_path(code: str, body: CorrectionRequest, request: Request,
                  actor=Depends(allow("admin"))):
    sample_code, cid, values, order_code, submit = _resolve(body, code, _idempotency_header(request))
    with transaction() as conn:
        return corrections.apply(
            conn, sample_code, values, correction_id=cid, actor=actor["username"],
            order_code=order_code, submit_estimate=submit,
        )


@router.post("/corrections", status_code=201)
def create_correction(body: CorrectionRequest, request: Request,
                      actor=Depends(allow("admin"))):
    sample_code, cid, values, order_code, submit = _resolve(
        body, None, _idempotency_header(request))
    with transaction() as conn:
        return corrections.apply(
            conn, sample_code, values, correction_id=cid, actor=actor["username"],
            order_code=order_code, submit_estimate=submit,
        )


@router.get("/corrections")
def list_corrections(limit: int = 50, _actor=Depends(allow())):
    with transaction() as conn:
        return corrections.list_corrections(conn, min(limit, 200))


@router.get("/corrections/{correction_id}")
def get_correction(correction_id: str, _actor=Depends(allow())):
    with transaction() as conn:
        return corrections.detail(conn, correction_id)


@router.get("/histories")
def list_histories(_actor=Depends(allow())):
    with transaction() as conn:
        return history.all_rows(conn)


@router.get("/histories/{code}")
def get_history(code: str, _actor=Depends(allow())):
    with transaction() as conn:
        return history.get(conn, code)


@router.get("/histories/{code}/revisions")
def sample_revisions(code: str, _actor=Depends(allow())):
    with transaction() as conn:
        history.get(conn, code)
        return conn.execute(
            "SELECT * FROM bench_sample_revisions WHERE sample_code=%s ORDER BY revision",
            (code,),
        ).fetchall()


@router.get("/estimates/{ident}")
def get_estimate(ident: int, _actor=Depends(allow())):
    with transaction() as conn:
        return estimates.get(conn, ident)
