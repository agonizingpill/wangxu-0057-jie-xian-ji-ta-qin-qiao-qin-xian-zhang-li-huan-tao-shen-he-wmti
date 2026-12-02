"""Run asynchronous correlated response prediction and sample corrections."""
from core.errors import DomainError
from domain import corrections, estimates


def run(conn,kind,payload):
    if kind=="fit_string_set":
        return estimates.execute(conn,payload)
    if kind=="sample_correction":
        return corrections.run_job(conn,payload)
    raise DomainError(422,"Unknown string replacement job")
