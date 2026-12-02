"""Submit fit predictions and add or correct raw workbench history."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import corrections, estimates, history, predictions

router=APIRouter(tags=["Bench PLS regression"])


@router.post("/histories",status_code=201)
def reference(body:history.Sample,actor=Depends(allow("admin"))):
    with transaction() as conn:
        existing=conn.execute("SELECT code FROM bench_histories WHERE code=%s",(body.code,)).fetchone()
        if existing is None:
            return history.add(conn,body)
        # Re-submitting the original sample number with corrected readings is
        # the same correction flow: code stays, version advances, open
        # estimates of the bridge are reconciled.
        return corrections.apply(conn,body.code,body.model_dump(),actor=actor["username"])


@router.post("/orders/{code}/predict",status_code=202)
def predict(code:str,_actor=Depends(allow("operator","admin"))):
    with transaction() as conn:
        _estimate,job=estimates.submit(conn,code)
        return job


@router.get("/predictions/{ident}")
def get(ident:int,_actor=Depends(allow())):
    with transaction() as conn:
        return predictions.get(conn,ident)
