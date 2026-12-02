"""Measured bench histories for a known bridge class."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from domain.bridge_book import Bridge, Code

INPUTS=("scale_mm","gauge_index","alloy_index","baseline_action")
OUTPUTS=("tension","action")
SAMPLE_FIELDS=("bridge_type",*INPUTS,*OUTPUTS)
NUMERIC_FIELDS=(*INPUTS,*OUTPUTS)


class Sample(BaseModel):
    code: str = Field(pattern=Code)
    bridge_type: Bridge
    scale_mm: int = Field(ge=500,le=750)
    gauge_index: float = Field(ge=5,le=25,allow_inf_nan=False)
    alloy_index: float = Field(ge=0,le=1,allow_inf_nan=False)
    baseline_action: float = Field(ge=.5,le=6,allow_inf_nan=False)
    tension: float = Field(gt=0,le=1200,allow_inf_nan=False)
    action: float = Field(gt=0,le=10,allow_inf_nan=False)


def add(conn,item):
    row=conn.execute(
        "INSERT INTO bench_histories"
        "(code,bridge_type,scale_mm,gauge_index,alloy_index,baseline_action,tension,action) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        [item.code,item.bridge_type,*[getattr(item,k) for k in (*INPUTS,*OUTPUTS)]],
    ).fetchone()
    conn.execute(
        "INSERT INTO bench_sample_revisions"
        "(sample_code,revision,bridge_type,scale_mm,gauge_index,alloy_index,"
        "baseline_action,tension,action,correction_id) "
        "VALUES(%s,1,%s,%s,%s,%s,%s,%s,%s,NULL) ON CONFLICT (sample_code,revision) DO NOTHING",
        (item.code,item.bridge_type,item.scale_mm,item.gauge_index,item.alloy_index,
         item.baseline_action,item.tension,item.action),
    )
    return row


def get(conn,code,*,lock=False):
    row=conn.execute(
        "SELECT * FROM bench_histories WHERE code=%s"+(" FOR UPDATE" if lock else ""),(code,),
    ).fetchone()
    if row is None:
        raise DomainError(404,"Bench sample not found")
    return row


def load(conn,bridge):
    return conn.execute("SELECT * FROM bench_histories WHERE bridge_type=%s ORDER BY code",(bridge,)).fetchall()


def all_rows(conn):
    return conn.execute("SELECT * FROM bench_histories ORDER BY bridge_type, code").fetchall()
