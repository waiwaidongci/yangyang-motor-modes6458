-- Approved idle models, upstream retest conclusions, and sign-off items.
ALTER TABLE runs ADD COLUMN retest_ids jsonb NOT NULL DEFAULT '[]'::jsonb;

CREATE TABLE retest_cases (
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    observation_id text NOT NULL,
    stable boolean NOT NULL,
    updated_by uuid REFERENCES users(id),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dataset_id, observation_id)
);

CREATE TABLE model_versions (
    id uuid PRIMARY KEY,
    version_no bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    source_run_id uuid NOT NULL UNIQUE REFERENCES runs(id),
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    parameters jsonb NOT NULL,
    state jsonb NOT NULL,
    metrics jsonb NOT NULL,
    gate jsonb NOT NULL,
    comparison jsonb,
    incumbent_id uuid REFERENCES model_versions(id),
    status text NOT NULL DEFAULT 'candidate'
        CHECK (status IN ('candidate','active','retired')),
    eligible boolean NOT NULL DEFAULT false,
    activated_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((status IN ('active','retired')) = (activated_at IS NOT NULL))
);

-- At most one version may govern new sweeps at any instant.
CREATE UNIQUE INDEX model_versions_one_active ON model_versions (status) WHERE status = 'active';
CREATE INDEX model_versions_recent ON model_versions (version_no DESC);
CREATE INDEX model_versions_dataset ON model_versions (dataset_id, version_no DESC);
CREATE INDEX model_versions_eligible ON model_versions (version_no DESC) WHERE eligible;

CREATE TABLE judgement_items (
    id uuid PRIMARY KEY,
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    observation_id text NOT NULL,
    model_version_id uuid NOT NULL REFERENCES model_versions(id),
    observation jsonb NOT NULL,
    judgement jsonb NOT NULL,
    status text NOT NULL DEFAULT 'issued'
        CHECK (status IN ('issued','voided','signed')),
    replaces_id uuid REFERENCES judgement_items(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    issued_at timestamptz NOT NULL DEFAULT now(),
    downloaded_at timestamptz,
    voided_at timestamptz,
    voided_reason text,
    signed_at timestamptz,
    signed_by uuid REFERENCES users(id),
    CHECK ((status = 'voided') = (voided_at IS NOT NULL)),
    CHECK ((status = 'signed') = (signed_at IS NOT NULL AND signed_by IS NOT NULL))
);

-- One live document per observation and model version; voided history stays readable.
CREATE UNIQUE INDEX judgement_items_live ON judgement_items (dataset_id, observation_id, model_version_id)
    WHERE status IN ('issued','signed');
CREATE INDEX judgement_items_recent ON judgement_items (created_at DESC, id DESC);
CREATE INDEX judgement_items_version ON judgement_items (model_version_id, status);
CREATE INDEX judgement_items_observation ON judgement_items (dataset_id, observation_id, id DESC);
CREATE INDEX judgement_items_issued ON judgement_items (created_at, id) WHERE status = 'issued';
