"""Bridge-scoped sample corpus versions.

A correction to any bench sample of a bridge advances that bridge's version.
Prediction attempts pin the version they started from and record the version
they finished with, so correction-driven recomputation can fence stale work.
"""


def version(conn, bridge: str) -> int:
    """Current committed corpus version (plain read; never takes a long lock)."""
    row = conn.execute(
        "SELECT version FROM bench_corpus WHERE bridge_type=%s", (bridge,),
    ).fetchone()
    if row is None:
        # Migration seeds both bridge classes; keep the helper self-healing.
        row = conn.execute(
            "INSERT INTO bench_corpus(bridge_type, version) VALUES(%s, 0) "
            "ON CONFLICT (bridge_type) DO NOTHING RETURNING version",
            (bridge,),
        ).fetchone()
        return int(row["version"]) if row else 0
    return int(row["version"])


def advance(conn, bridge: str) -> int:
    row = conn.execute(
        "INSERT INTO bench_corpus(bridge_type, version) VALUES(%s, 1) "
        "ON CONFLICT (bridge_type) DO UPDATE SET version=bench_corpus.version+1, "
        "updated_at=now() RETURNING version",
        (bridge,),
    ).fetchone()
    return int(row["version"])


def all_versions(conn):
    return conn.execute("SELECT bridge_type, version, updated_at FROM bench_corpus ORDER BY bridge_type").fetchall()
