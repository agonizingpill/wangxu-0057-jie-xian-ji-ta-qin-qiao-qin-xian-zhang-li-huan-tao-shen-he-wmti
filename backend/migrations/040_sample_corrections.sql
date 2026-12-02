-- Bench sample corrections keep the original sample code (bench_histories.code).
-- Every applied correction writes a full value revision and advances the bridge
-- corpus version; prediction sheets pin the version and the exact sample rows
-- they were trained on so the estimation API can trace what was used at issue.

ALTER TABLE bench_histories ADD COLUMN IF NOT EXISTS revision integer NOT NULL DEFAULT 1;
ALTER TABLE bench_histories ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

-- One monotonically increasing corpus version per bridge class. Version 0 is
-- the original seeded workbench corpus.
CREATE TABLE IF NOT EXISTS bench_corpus (
    bridge_type text PRIMARY KEY CHECK (bridge_type IN ('fixed','floating')),
    version bigint NOT NULL DEFAULT 0 CHECK (version >= 0),
    updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO bench_corpus(bridge_type, version) VALUES ('fixed', 0), ('floating', 0)
ON CONFLICT (bridge_type) DO NOTHING;

-- Full-value snapshot of every revision of a bench sample. The sample code is
-- never replaced by a correction; only the revision number advances.
CREATE TABLE IF NOT EXISTS bench_sample_revisions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sample_code text NOT NULL REFERENCES bench_histories(code),
    revision integer NOT NULL CHECK (revision >= 1),
    bridge_type text NOT NULL CHECK (bridge_type IN ('fixed','floating')),
    scale_mm integer NOT NULL,
    gauge_index real NOT NULL,
    alloy_index real NOT NULL,
    baseline_action real NOT NULL,
    tension real NOT NULL,
    action real NOT NULL,
    correction_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (sample_code, revision)
);

-- Idempotent correction ledger. A client-supplied correction_id (or the
-- Idempotency-Key header) makes retries return the original outcome without
-- applying the change twice or dispatching duplicate recompute jobs.
CREATE TABLE IF NOT EXISTS sample_corrections (
    correction_id text PRIMARY KEY,
    sample_code text NOT NULL REFERENCES bench_histories(code),
    bridge_type text NOT NULL CHECK (bridge_type IN ('fixed','floating')),
    revision integer NOT NULL,
    corpus_version bigint NOT NULL,
    changes jsonb NOT NULL,
    resulting jsonb NOT NULL,
    recompute_job_ids bigint[] NOT NULL DEFAULT ARRAY[]::bigint[],
    attached_job_id bigint,
    actor text,
    created_at timestamptz NOT NULL DEFAULT now(),
    applied_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS sample_corrections_sample ON sample_corrections(sample_code, created_at);

-- Durable estimate submissions (one per POST /orders/{code}/predict). The jobs
-- table remains the execution queue; this registry is the set of estimates that
-- a bridge correction must reconcile while they have no issued prediction yet.
CREATE TABLE IF NOT EXISTS estimate_requests (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_code text NOT NULL REFERENCES work_orders(code),
    bridge_type text NOT NULL CHECK (bridge_type IN ('fixed','floating')),
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','done','superseded','failed')),
    generation bigint NOT NULL DEFAULT 1,
    job_id bigint REFERENCES jobs(id),
    prediction_id bigint REFERENCES fit_predictions(id),
    corpus_version bigint,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS estimate_requests_open_bridge
    ON estimate_requests(bridge_type) WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS estimate_requests_order ON estimate_requests(order_code, id);

-- Prediction sheets record the corpus version and the exact sample values used.
ALTER TABLE fit_predictions ADD COLUMN IF NOT EXISTS corpus_version bigint;
ALTER TABLE fit_predictions ADD COLUMN IF NOT EXISTS sample_revisions jsonb;
ALTER TABLE fit_predictions ADD COLUMN IF NOT EXISTS sample_snapshot jsonb;
ALTER TABLE fit_predictions ADD COLUMN IF NOT EXISTS estimate_id bigint
    REFERENCES estimate_requests(id);

-- Preserve the original readings as revision 1 for corpora that predate the
-- correction ledger (fresh demos get their revision-1 rows from seed instead).
INSERT INTO bench_sample_revisions
    (sample_code, revision, bridge_type, scale_mm, gauge_index, alloy_index,
     baseline_action, tension, action, correction_id)
SELECT code, revision, bridge_type, scale_mm, gauge_index, alloy_index,
       baseline_action, tension, action, NULL
FROM bench_histories
ON CONFLICT (sample_code, revision) DO NOTHING;
