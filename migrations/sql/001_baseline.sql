CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
CREATE TABLE public.after_sales (
    id text NOT NULL,
    tenant_id text NOT NULL,
    order_id text NOT NULL,
    type text NOT NULL,
    reason text NOT NULL,
    amount_minor bigint NOT NULL,
    status text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    resolved_at timestamp with time zone,
    CONSTRAINT after_sales_amount_minor_check CHECK ((amount_minor >= 0)),
    CONSTRAINT after_sales_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'approved'::text, 'rejected'::text, 'resolved'::text]))),
    CONSTRAINT after_sales_type_check CHECK ((type = ANY (ARRAY['refund'::text, 'return'::text, 'exchange'::text])))
);
CREATE TABLE public.approvals (
    id text NOT NULL,
    tenant_id text NOT NULL,
    kind text NOT NULL,
    target_id text NOT NULL,
    payload jsonb NOT NULL,
    requested_by text NOT NULL,
    required_role text NOT NULL,
    node_id text NOT NULL,
    state text DEFAULT 'pending'::text NOT NULL,
    decided_by text,
    comment text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    decided_at timestamp with time zone,
    CONSTRAINT approvals_required_role_check CHECK ((required_role = ANY (ARRAY['leader'::text, 'boss'::text]))),
    CONSTRAINT approvals_state_check CHECK ((state = ANY (ARRAY['pending'::text, 'approved'::text, 'rejected'::text, 'stale'::text])))
);
CREATE TABLE public.audit_events (
    id bigint NOT NULL,
    tenant_id text NOT NULL,
    actor_id text,
    action text NOT NULL,
    target_id text DEFAULT ''::text NOT NULL,
    node_id text,
    level integer DEFAULT 1 NOT NULL,
    system boolean DEFAULT false NOT NULL,
    detail jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE SEQUENCE public.audit_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.audit_events_id_seq OWNED BY public.audit_events.id;
CREATE TABLE public.channels (
    id text NOT NULL,
    tenant_id text NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE public.checkpoint_blobs (
    thread_id text NOT NULL,
    checkpoint_ns text DEFAULT ''::text NOT NULL,
    channel text NOT NULL,
    version text NOT NULL,
    type text NOT NULL,
    blob bytea
);
CREATE TABLE public.checkpoint_migrations (
    v integer NOT NULL
);
CREATE TABLE public.checkpoint_writes (
    thread_id text NOT NULL,
    checkpoint_ns text DEFAULT ''::text NOT NULL,
    checkpoint_id text NOT NULL,
    task_id text NOT NULL,
    idx integer NOT NULL,
    channel text NOT NULL,
    type text,
    blob bytea NOT NULL,
    task_path text DEFAULT ''::text NOT NULL
);
CREATE TABLE public.checkpoints (
    thread_id text NOT NULL,
    checkpoint_ns text DEFAULT ''::text NOT NULL,
    checkpoint_id text NOT NULL,
    parent_checkpoint_id text,
    type text,
    checkpoint jsonb NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL
);
CREATE TABLE public.chunks (
    id text NOT NULL,
    tenant_id text NOT NULL,
    document_id text NOT NULL,
    version integer NOT NULL,
    ordinal integer NOT NULL,
    page integer DEFAULT 0 NOT NULL,
    text text NOT NULL,
    embedding public.vector(512)
);
CREATE TABLE public.conversation_digests (
    tenant_id text NOT NULL,
    owner_id text NOT NULL,
    conversation_id text NOT NULL,
    digest jsonb DEFAULT '{}'::jsonb NOT NULL,
    covered_job_ids text[] DEFAULT '{}'::text[] NOT NULL,
    digest_version integer DEFAULT 1 NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE public.document_grants (
    tenant_id text NOT NULL,
    document_id text NOT NULL,
    user_id text NOT NULL,
    effect text NOT NULL,
    can_read boolean DEFAULT true NOT NULL,
    can_download boolean DEFAULT false NOT NULL,
    can_write boolean DEFAULT false NOT NULL,
    expires_at timestamp with time zone,
    granted_by text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT document_grants_effect_check CHECK ((effect = ANY (ARRAY['allow'::text, 'deny'::text])))
);
CREATE TABLE public.document_versions (
    tenant_id text NOT NULL,
    document_id text NOT NULL,
    version integer NOT NULL,
    title text NOT NULL,
    body text NOT NULL,
    content_hash text NOT NULL,
    blob_name text,
    mime_type text DEFAULT 'text/plain'::text NOT NULL,
    created_by text NOT NULL,
    policy jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE public.documents (
    id text NOT NULL,
    tenant_id text NOT NULL,
    node_id text NOT NULL,
    creator_id text NOT NULL,
    title text NOT NULL,
    scope text NOT NULL,
    level integer NOT NULL,
    ai_allowed boolean DEFAULT false NOT NULL,
    download_allowed boolean DEFAULT false NOT NULL,
    state text NOT NULL,
    current_version integer DEFAULT 1 NOT NULL,
    acl_version bigint DEFAULT 1 NOT NULL,
    error text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    doc_kind character varying(32) DEFAULT 'business'::character varying NOT NULL,
    CONSTRAINT documents_level_check CHECK (((level >= 1) AND (level <= 3))),
    CONSTRAINT documents_scope_check CHECK ((scope = ANY (ARRAY['company'::text, 'org'::text, 'selected'::text]))),
    CONSTRAINT documents_state_check CHECK ((state = ANY (ARRAY['draft'::text, 'ingesting'::text, 'review'::text, 'published'::text, 'deleted'::text, 'failed'::text])))
);
CREATE TABLE public.embedding_cache (
    tenant_id text NOT NULL,
    model_tag text NOT NULL,
    digest text NOT NULL,
    dim integer NOT NULL,
    embedding public.vector(512) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_used_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE public.eval_audit_logs (
    audit_id text NOT NULL,
    tenant_id text NOT NULL,
    actor_id text NOT NULL,
    action text NOT NULL,
    target_id text NOT NULL,
    git_sha text,
    summary jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT eval_audit_logs_action_check CHECK ((action = ANY (ARRAY['register_dataset'::text, 'register_profile'::text, 'trigger_run'::text, 'publish_run'::text, 'set_baseline'::text, 'purge_data'::text, 'migrate_dataset_versions'::text])))
);
CREATE TABLE public.eval_baselines (
    baseline_id text NOT NULL,
    tenant_id text NOT NULL,
    eval_kind text NOT NULL,
    dataset_id text NOT NULL,
    dataset_version text NOT NULL,
    scope text NOT NULL,
    mode text NOT NULL,
    run_id text NOT NULL,
    note text DEFAULT ''::text NOT NULL,
    created_by text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    active boolean DEFAULT true NOT NULL,
    superseded_at timestamp with time zone,
    CONSTRAINT eval_baselines_eval_kind_check CHECK ((eval_kind = ANY (ARRAY['agent'::text, 'rag'::text]))),
    CONSTRAINT eval_baselines_mode_check CHECK ((mode = ANY (ARRAY['live'::text, 'synthetic_trace_regrade'::text]))),
    CONSTRAINT eval_baselines_scope_check CHECK ((scope = ANY (ARRAY['full'::text, 'quick'::text, 'retrieval'::text, 'adversarial'::text, 'behavior'::text])))
);
CREATE TABLE public.eval_case_results (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    case_id text NOT NULL,
    case_sha256 text NOT NULL,
    name text NOT NULL,
    category text,
    suite text NOT NULL,
    status text NOT NULL,
    score double precision,
    hard_failure boolean NOT NULL,
    trace_id character varying(32),
    expected jsonb NOT NULL,
    observed jsonb,
    steps_complete boolean,
    verdicts jsonb NOT NULL,
    CONSTRAINT eval_case_results_score_check CHECK (((score >= (0)::double precision) AND (score <= (1)::double precision))),
    CONSTRAINT eval_case_results_status_check CHECK ((status = ANY (ARRAY['passed'::text, 'failed'::text, 'unassessable'::text])))
);
CREATE TABLE public.eval_dataset_snapshot_cases (
    snapshot_id text NOT NULL,
    suite text NOT NULL,
    case_id text NOT NULL,
    case_sha256 text NOT NULL,
    ordinal integer DEFAULT 0 NOT NULL,
    case_payload jsonb NOT NULL
);
CREATE TABLE public.eval_dataset_snapshots (
    snapshot_id text NOT NULL,
    tenant_id text NOT NULL,
    eval_kind text NOT NULL,
    dataset_version text NOT NULL,
    primary_dataset_id text,
    bundle_sha256 text NOT NULL,
    case_count integer DEFAULT 0 NOT NULL,
    files jsonb DEFAULT '{}'::jsonb NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text
);
CREATE TABLE public.eval_datasets (
    dataset_id text NOT NULL,
    name text NOT NULL,
    source text NOT NULL,
    case_count integer NOT NULL,
    schema_version integer NOT NULL,
    first_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    eval_kind text DEFAULT 'agent'::text NOT NULL,
    version text DEFAULT 'v1'::text NOT NULL,
    description text DEFAULT ''::text NOT NULL,
    cases_payload jsonb DEFAULT '[]'::jsonb NOT NULL,
    suite text DEFAULT ''::text NOT NULL,
    content_sha256 text DEFAULT ''::text NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    archived boolean DEFAULT false NOT NULL,
    CONSTRAINT eval_datasets_case_count_check CHECK ((case_count >= 0)),
    CONSTRAINT eval_datasets_eval_kind_check CHECK ((eval_kind = ANY (ARRAY['agent'::text, 'rag'::text]))),
    CONSTRAINT eval_datasets_schema_version_check CHECK ((schema_version > 0)),
    CONSTRAINT eval_datasets_source_check CHECK ((source = ANY (ARRAY['live'::text, 'synthetic_trace_regrade'::text])))
);
CREATE TABLE public.eval_profiles (
    profile_id text NOT NULL,
    tenant_id text NOT NULL,
    eval_kind text NOT NULL,
    version_tag text NOT NULL,
    tech_stack jsonb DEFAULT '{}'::jsonb NOT NULL,
    retrieval_params jsonb DEFAULT '{}'::jsonb NOT NULL,
    prompt_snapshots jsonb DEFAULT '{}'::jsonb NOT NULL,
    prompt_sha256 text NOT NULL,
    notes text DEFAULT ''::text NOT NULL,
    created_by text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    version_no integer DEFAULT 0 NOT NULL,
    digest text DEFAULT ''::text NOT NULL,
    git_sha text,
    dataset_version text DEFAULT ''::text NOT NULL,
    CONSTRAINT eval_profiles_eval_kind_check CHECK ((eval_kind = ANY (ARRAY['agent'::text, 'rag'::text])))
);
CREATE TABLE public.eval_run_reports (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    object_key text NOT NULL,
    sha256 text NOT NULL,
    byte_size integer NOT NULL,
    content_type text DEFAULT 'application/json'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT eval_run_reports_byte_size_check CHECK ((byte_size >= 0))
);
CREATE TABLE public.eval_runs (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    owner_id text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    mode text NOT NULL,
    git_sha text,
    dataset_sha256 text NOT NULL,
    judges_sha256 text NOT NULL,
    report_sha256 text NOT NULL,
    baseline_sha256 text,
    metrics jsonb NOT NULL,
    gate_passed boolean NOT NULL,
    passed_cases integer NOT NULL,
    failed_cases integer NOT NULL,
    unassessable_cases integer NOT NULL,
    dataset_id text,
    pass_rate double precision,
    mean_score double precision,
    latency_p50_ms integer,
    latency_p95_ms integer,
    total_tokens integer,
    judges jsonb,
    eval_kind text DEFAULT 'agent'::text NOT NULL,
    profile_id text,
    scope text DEFAULT 'full'::text NOT NULL,
    dataset_version text DEFAULT ''::text NOT NULL,
    dataset_snapshot_id text,
    run_seq integer,
    parent_run_id text,
    trigger_note text,
    CONSTRAINT eval_runs_eval_kind_check CHECK ((eval_kind = ANY (ARRAY['agent'::text, 'rag'::text]))),
    CONSTRAINT eval_runs_failed_cases_check CHECK ((failed_cases >= 0)),
    CONSTRAINT eval_runs_mode_check CHECK ((mode = ANY (ARRAY['live'::text, 'synthetic_trace_regrade'::text]))),
    CONSTRAINT eval_runs_passed_cases_check CHECK ((passed_cases >= 0)),
    CONSTRAINT eval_runs_scope_check CHECK ((scope = ANY (ARRAY['full'::text, 'quick'::text, 'retrieval'::text, 'adversarial'::text, 'behavior'::text]))),
    CONSTRAINT eval_runs_unassessable_cases_check CHECK ((unassessable_cases >= 0))
);
CREATE TABLE public.jobs (
    id text NOT NULL,
    tenant_id text NOT NULL,
    owner_id text NOT NULL,
    owner_version bigint NOT NULL,
    node_id text NOT NULL,
    kind text NOT NULL,
    question text DEFAULT ''::text NOT NULL,
    input_level integer DEFAULT 1 NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    state text DEFAULT 'queued'::text NOT NULL,
    result jsonb,
    sources jsonb DEFAULT '[]'::jsonb NOT NULL,
    error text DEFAULT ''::text NOT NULL,
    stage text DEFAULT '等待处理'::text NOT NULL,
    progress integer DEFAULT 0 NOT NULL,
    run_version bigint DEFAULT 0 NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    lease_until timestamp with time zone,
    worker_id text,
    cancel_requested boolean DEFAULT false NOT NULL,
    idempotency_key text,
    fingerprint text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    conversation_id text DEFAULT ''::text NOT NULL,
    CONSTRAINT jobs_bi_requires_metric_source CHECK (((kind <> 'ask'::text) OR (jsonb_typeof((result -> 'data'::text)) IS DISTINCT FROM 'object'::text) OR (sources @> '[{"kind": "metric"}]'::jsonb))),
    CONSTRAINT jobs_input_level_check CHECK (((input_level >= 1) AND (input_level <= 3))),
    CONSTRAINT jobs_kind_check CHECK ((kind = ANY (ARRAY['ask'::text, 'ingest'::text, 'research'::text, 'evaluation'::text]))),
    CONSTRAINT jobs_state_check CHECK ((state = ANY (ARRAY['queued'::text, 'running'::text, 'review'::text, 'completed'::text, 'cancelled'::text, 'failed'::text, 'rejected'::text, 'legacy'::text])))
);
CREATE TABLE public.knowledge_mentions (
    id text NOT NULL,
    tenant_id text NOT NULL,
    document_id text NOT NULL,
    version integer NOT NULL,
    chunk_id text NOT NULL,
    entity text NOT NULL
);
CREATE TABLE public.legacy_archive (
    source text NOT NULL,
    source_id text NOT NULL,
    tenant_id text NOT NULL,
    record jsonb NOT NULL,
    imported_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE public.login_attempts (
    key text NOT NULL,
    count integer DEFAULT 0 NOT NULL,
    locked_until timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE public.memberships (
    tenant_id text NOT NULL,
    user_id text NOT NULL,
    node_id text NOT NULL,
    role text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    CONSTRAINT memberships_role_check CHECK ((role = ANY (ARRAY['employee'::text, 'leader'::text, 'boss'::text])))
);
CREATE TABLE public.metric_grants (
    tenant_id text NOT NULL,
    metric_id text NOT NULL,
    user_id text NOT NULL,
    effect text NOT NULL,
    granted_by text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT metric_grants_effect_check CHECK ((effect = ANY (ARRAY['allow'::text, 'deny'::text])))
);
CREATE TABLE public.metrics (
    id text NOT NULL,
    tenant_id text NOT NULL,
    metric_key text NOT NULL,
    name text NOT NULL,
    aliases text[] DEFAULT '{}'::text[] NOT NULL,
    description text DEFAULT ''::text NOT NULL,
    sql_template text NOT NULL,
    dimensions text[] DEFAULT '{}'::text[] NOT NULL,
    base_table text NOT NULL,
    unit text DEFAULT ''::text NOT NULL,
    format text DEFAULT 'number'::text NOT NULL,
    level integer NOT NULL,
    scope text NOT NULL,
    node_id text NOT NULL,
    owner_id text NOT NULL,
    state text DEFAULT 'draft'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT metrics_level_check CHECK (((level >= 1) AND (level <= 3))),
    CONSTRAINT metrics_scope_check CHECK ((scope = ANY (ARRAY['company'::text, 'org'::text, 'selected'::text]))),
    CONSTRAINT metrics_state_check CHECK ((state = ANY (ARRAY['draft'::text, 'published'::text, 'disabled'::text])))
);
CREATE TABLE public.model_calls (
    id bigint NOT NULL,
    tenant_id text NOT NULL,
    job_id text NOT NULL,
    role text NOT NULL,
    elapsed_ms integer NOT NULL,
    prompt_tokens integer DEFAULT 0 NOT NULL,
    completion_tokens integer DEFAULT 0 NOT NULL,
    outcome text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE SEQUENCE public.model_calls_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.model_calls_id_seq OWNED BY public.model_calls.id;
CREATE TABLE public.orders (
    id text NOT NULL,
    tenant_id text NOT NULL,
    order_no text NOT NULL,
    channel_id text NOT NULL,
    sku_id text NOT NULL,
    qty integer NOT NULL,
    amount_minor bigint NOT NULL,
    cost_minor bigint NOT NULL,
    status text NOT NULL,
    node_id text NOT NULL,
    owner_id text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    paid_at timestamp with time zone,
    CONSTRAINT orders_amount_minor_check CHECK ((amount_minor >= 0)),
    CONSTRAINT orders_cost_minor_check CHECK ((cost_minor >= 0)),
    CONSTRAINT orders_qty_check CHECK ((qty > 0)),
    CONSTRAINT orders_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'paid'::text, 'shipped'::text, 'delivered'::text, 'completed'::text, 'cancelled'::text, 'refunded'::text])))
);
CREATE TABLE public.org_nodes (
    id text NOT NULL,
    tenant_id text NOT NULL,
    parent_id text,
    name text NOT NULL,
    kind text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    version bigint DEFAULT 1 NOT NULL,
    CONSTRAINT org_nodes_kind_check CHECK ((kind = ANY (ARRAY['company'::text, 'department'::text, 'team'::text])))
);
CREATE TABLE public.products (
    id text NOT NULL,
    tenant_id text NOT NULL,
    spu_code text NOT NULL,
    name text NOT NULL,
    category text NOT NULL,
    brand text DEFAULT '膜法实验室'::text NOT NULL,
    cost_minor bigint NOT NULL,
    list_price_minor bigint NOT NULL,
    state text DEFAULT 'active'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT products_cost_minor_check CHECK ((cost_minor >= 0)),
    CONSTRAINT products_list_price_minor_check CHECK ((list_price_minor >= 0)),
    CONSTRAINT products_state_check CHECK ((state = ANY (ARRAY['active'::text, 'disabled'::text])))
);
CREATE TABLE public.research_acceptances (
    id text NOT NULL,
    mission_id text NOT NULL,
    delivery_id text NOT NULL,
    delivery_revision text NOT NULL,
    reviewer_role text DEFAULT 'independent_acceptance'::text NOT NULL,
    outcome text NOT NULL,
    checks jsonb DEFAULT '[]'::jsonb NOT NULL,
    evidence jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT research_acceptances_outcome_check CHECK ((outcome = ANY (ARRAY['pass'::text, 'fail'::text, 'unknown'::text])))
);
CREATE TABLE public.research_checks (
    id text NOT NULL,
    mission_id text NOT NULL,
    run_id text,
    check_type text NOT NULL,
    subject text DEFAULT ''::text NOT NULL,
    outcome text NOT NULL,
    coverage jsonb DEFAULT '{}'::jsonb NOT NULL,
    evidence jsonb DEFAULT '[]'::jsonb NOT NULL,
    measurement_version text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT research_checks_outcome_check CHECK ((outcome = ANY (ARRAY['pass'::text, 'fail'::text, 'unknown'::text])))
);
CREATE TABLE public.research_deliveries (
    id text NOT NULL,
    mission_id text NOT NULL,
    run_id text NOT NULL,
    revision text NOT NULL,
    status text DEFAULT 'progress'::text NOT NULL,
    summary text DEFAULT ''::text NOT NULL,
    report_text text DEFAULT ''::text NOT NULL,
    report_sha256 text DEFAULT ''::text NOT NULL,
    self_check jsonb DEFAULT '[]'::jsonb NOT NULL,
    question_id text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT research_deliveries_status_check CHECK ((status = ANY (ARRAY['progress'::text, 'ready'::text, 'blocked'::text, 'failed'::text])))
);
CREATE TABLE public.research_events (
    id bigint NOT NULL,
    tenant_id text NOT NULL,
    thread_id text NOT NULL,
    run_id text,
    event_type text NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE SEQUENCE public.research_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.research_events_id_seq OWNED BY public.research_events.id;
CREATE TABLE public.research_evidence (
    evidence_id text NOT NULL,
    mission_id text NOT NULL,
    run_id text,
    operation_id text,
    channel text DEFAULT ''::text NOT NULL,
    status text DEFAULT ''::text NOT NULL,
    summary text DEFAULT ''::text NOT NULL,
    key_metrics jsonb DEFAULT '[]'::jsonb NOT NULL,
    gaps jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE public.research_inbox (
    id bigint NOT NULL,
    thread_id text NOT NULL,
    message_id text NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    run_id text,
    claimed_at timestamp with time zone,
    consumed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT research_inbox_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'claimed'::text, 'injected'::text])))
);
CREATE SEQUENCE public.research_inbox_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.research_inbox_id_seq OWNED BY public.research_inbox.id;
CREATE TABLE public.research_input_decisions (
    id text NOT NULL,
    tenant_id text NOT NULL,
    conversation_id text NOT NULL,
    source_message_id text NOT NULL,
    decision text NOT NULL,
    mission_id text,
    scope text DEFAULT ''::text NOT NULL,
    reason text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT research_input_decisions_decision_check CHECK ((decision = ANY (ARRAY['accept'::text, 'ignore'::text, 'stop'::text])))
);
CREATE TABLE public.research_messages (
    id text NOT NULL,
    tenant_id text NOT NULL,
    source text NOT NULL,
    source_event_id text NOT NULL,
    event_version text NOT NULL,
    target_thread_id text NOT NULL,
    target_mission_id text,
    purpose text NOT NULL,
    content text NOT NULL,
    evidence jsonb DEFAULT '[]'::jsonb NOT NULL,
    routing_status text DEFAULT 'routing'::text NOT NULL,
    wakeup_id text,
    wakeup_attempt integer DEFAULT 0 NOT NULL,
    wakeup_finished boolean DEFAULT false NOT NULL,
    wakeup_error text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT research_messages_routing_status_check CHECK ((routing_status = ANY (ARRAY['routing'::text, 'routed'::text])))
);
CREATE TABLE public.research_missions (
    id text NOT NULL,
    router_thread_id text NOT NULL,
    conversation_id text NOT NULL,
    tenant_id text NOT NULL,
    owner_id text NOT NULL,
    title text NOT NULL,
    original_request text DEFAULT ''::text NOT NULL,
    authorization_refs jsonb DEFAULT '{}'::jsonb NOT NULL,
    policy jsonb DEFAULT '{}'::jsonb NOT NULL,
    mandate_scope text DEFAULT ''::text NOT NULL,
    parent_mission_id text,
    status text DEFAULT 'active'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    stopped_at timestamp with time zone,
    CONSTRAINT research_missions_status_check CHECK ((status = ANY (ARRAY['active'::text, 'completed'::text, 'stopped'::text])))
);
CREATE TABLE public.research_operations (
    id text NOT NULL,
    mission_id text NOT NULL,
    run_id text NOT NULL,
    operation_type text DEFAULT 'tool'::text NOT NULL,
    tool_name text NOT NULL,
    request_sha256 text DEFAULT ''::text NOT NULL,
    arguments jsonb DEFAULT '{}'::jsonb NOT NULL,
    outcome text DEFAULT ''::text NOT NULL,
    data_count integer DEFAULT 0 NOT NULL,
    result_ref text DEFAULT ''::text NOT NULL,
    source_urls jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE public.research_runs (
    id text NOT NULL,
    thread_id text NOT NULL,
    mission_id text,
    request jsonb DEFAULT '{}'::jsonb NOT NULL,
    phase text DEFAULT 'queued'::text NOT NULL,
    attempt integer DEFAULT 1 NOT NULL,
    job_id text,
    recovery jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    error text DEFAULT ''::text NOT NULL,
    result jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT research_runs_phase_check CHECK ((phase = ANY (ARRAY['queued'::text, 'submitted'::text, 'running'::text, 'succeeded'::text, 'error'::text, 'timeout'::text, 'cancelled'::text, 'interrupted'::text])))
);
CREATE TABLE public.research_subtasks (
    id text CONSTRAINT research_tasks_id_not_null NOT NULL,
    tenant_id text CONSTRAINT research_tasks_tenant_id_not_null NOT NULL,
    job_id text CONSTRAINT research_tasks_job_id_not_null NOT NULL,
    run_version bigint CONSTRAINT research_tasks_run_version_not_null NOT NULL,
    parent_task_id text,
    task_key text CONSTRAINT research_tasks_task_key_not_null NOT NULL,
    role text CONSTRAINT research_tasks_role_not_null NOT NULL,
    status text DEFAULT 'ready'::text CONSTRAINT research_tasks_status_not_null NOT NULL,
    revision integer DEFAULT 1 CONSTRAINT research_tasks_revision_not_null NOT NULL,
    owner_agent text,
    brief jsonb DEFAULT '{}'::jsonb CONSTRAINT research_tasks_brief_not_null NOT NULL,
    result jsonb,
    error text DEFAULT ''::text CONSTRAINT research_tasks_error_not_null NOT NULL,
    write_scopes jsonb DEFAULT '[]'::jsonb CONSTRAINT research_tasks_write_scopes_not_null NOT NULL,
    created_at timestamp with time zone DEFAULT now() CONSTRAINT research_tasks_created_at_not_null NOT NULL,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    CONSTRAINT research_tasks_status_check CHECK ((status = ANY (ARRAY['ready'::text, 'running'::text, 'done'::text, 'failed'::text, 'blocked'::text, 'cancelled'::text])))
);
CREATE TABLE public.research_threads (
    id text NOT NULL,
    kind text NOT NULL,
    tenant_id text NOT NULL,
    user_id text NOT NULL,
    conversation_id text NOT NULL,
    mission_id text,
    title text DEFAULT ''::text NOT NULL,
    status text DEFAULT 'active'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT research_threads_kind_check CHECK ((kind = ANY (ARRAY['router'::text, 'worker'::text]))),
    CONSTRAINT research_threads_status_check CHECK ((status = ANY (ARRAY['active'::text, 'closed'::text])))
);
CREATE TABLE public.sessions (
    id text NOT NULL,
    tenant_id text NOT NULL,
    user_id text NOT NULL,
    user_version bigint NOT NULL,
    csrf_hash text NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    revoked boolean DEFAULT false NOT NULL
);
CREATE TABLE public.skus (
    id text NOT NULL,
    tenant_id text NOT NULL,
    spu_id text NOT NULL,
    sku_code text NOT NULL,
    spec text NOT NULL,
    price_minor bigint NOT NULL,
    cost_minor bigint NOT NULL,
    state text DEFAULT 'active'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT skus_cost_minor_check CHECK ((cost_minor >= 0)),
    CONSTRAINT skus_price_minor_check CHECK ((price_minor >= 0)),
    CONSTRAINT skus_state_check CHECK ((state = ANY (ARRAY['active'::text, 'disabled'::text])))
);
CREATE TABLE public.stock (
    tenant_id text NOT NULL,
    sku_id text NOT NULL,
    warehouse text NOT NULL,
    qty integer NOT NULL,
    safety_qty integer DEFAULT 0 NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT stock_qty_check CHECK ((qty >= 0))
);
CREATE TABLE public.task_events (
    id bigint NOT NULL,
    tenant_id text NOT NULL,
    job_id text NOT NULL,
    run_version bigint NOT NULL,
    stage text NOT NULL,
    progress integer NOT NULL,
    status text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    event_type text DEFAULT 'stage'::text NOT NULL,
    output_text text,
    CONSTRAINT task_events_output_check CHECK ((((event_type = ANY (ARRAY['stage'::text, 'result_reset'::text])) AND (output_text IS NULL)) OR ((event_type = 'result_delta'::text) AND (output_text IS NOT NULL) AND (output_text <> ''::text))))
);
CREATE SEQUENCE public.task_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.task_events_id_seq OWNED BY public.task_events.id;
CREATE TABLE public.task_outbox (
    id bigint NOT NULL,
    job_id text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE SEQUENCE public.task_outbox_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.task_outbox_id_seq OWNED BY public.task_outbox.id;
CREATE TABLE public.task_reviews (
    id bigint NOT NULL,
    tenant_id text NOT NULL,
    job_id text NOT NULL,
    reviewer_id text NOT NULL,
    decision text NOT NULL,
    comment text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE SEQUENCE public.task_reviews_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.task_reviews_id_seq OWNED BY public.task_reviews.id;
CREATE TABLE public.task_spans (
    id bigint NOT NULL,
    tenant_id text NOT NULL,
    job_id text NOT NULL,
    run_version bigint NOT NULL,
    trace_id character varying(32) NOT NULL,
    span_id character varying(16) NOT NULL,
    parent_span_id character varying(16),
    name text NOT NULL,
    kind text NOT NULL,
    status text NOT NULL,
    started_at timestamp with time zone NOT NULL,
    ended_at timestamp with time zone,
    duration_ms bigint,
    error_type text,
    attributes jsonb DEFAULT '{}'::jsonb NOT NULL,
    diagnostics jsonb DEFAULT '[]'::jsonb NOT NULL,
    CONSTRAINT task_spans_duration_ms_check CHECK ((duration_ms >= 0)),
    CONSTRAINT task_spans_status_check CHECK ((status = ANY (ARRAY['running'::text, 'ok'::text, 'error'::text])))
);
CREATE SEQUENCE public.task_spans_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.task_spans_id_seq OWNED BY public.task_spans.id;
CREATE TABLE public.tenants (
    id text NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    mode text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    epoch bigint DEFAULT 1 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE public.users (
    id text NOT NULL,
    tenant_id text NOT NULL,
    username text NOT NULL,
    display_name text NOT NULL,
    password_hash text NOT NULL,
    system_admin boolean DEFAULT false NOT NULL,
    active boolean DEFAULT true NOT NULL,
    must_change boolean DEFAULT true NOT NULL,
    version bigint DEFAULT 1 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);
CREATE TABLE public.worker_heartbeats (
    id text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);
ALTER TABLE ONLY public.audit_events ALTER COLUMN id SET DEFAULT nextval('public.audit_events_id_seq'::regclass);
ALTER TABLE ONLY public.model_calls ALTER COLUMN id SET DEFAULT nextval('public.model_calls_id_seq'::regclass);
ALTER TABLE ONLY public.research_events ALTER COLUMN id SET DEFAULT nextval('public.research_events_id_seq'::regclass);
ALTER TABLE ONLY public.research_inbox ALTER COLUMN id SET DEFAULT nextval('public.research_inbox_id_seq'::regclass);
ALTER TABLE ONLY public.task_events ALTER COLUMN id SET DEFAULT nextval('public.task_events_id_seq'::regclass);
ALTER TABLE ONLY public.task_outbox ALTER COLUMN id SET DEFAULT nextval('public.task_outbox_id_seq'::regclass);
ALTER TABLE ONLY public.task_reviews ALTER COLUMN id SET DEFAULT nextval('public.task_reviews_id_seq'::regclass);
ALTER TABLE ONLY public.task_spans ALTER COLUMN id SET DEFAULT nextval('public.task_spans_id_seq'::regclass);
ALTER TABLE ONLY public.after_sales
    ADD CONSTRAINT after_sales_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.after_sales
    ADD CONSTRAINT after_sales_tenant_id_id_key UNIQUE (tenant_id, id);
ALTER TABLE ONLY public.approvals
    ADD CONSTRAINT approvals_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.channels
    ADD CONSTRAINT channels_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.channels
    ADD CONSTRAINT channels_tenant_id_code_key UNIQUE (tenant_id, code);
ALTER TABLE ONLY public.channels
    ADD CONSTRAINT channels_tenant_id_id_key UNIQUE (tenant_id, id);
ALTER TABLE ONLY public.checkpoint_blobs
    ADD CONSTRAINT checkpoint_blobs_pkey PRIMARY KEY (thread_id, checkpoint_ns, channel, version);
ALTER TABLE ONLY public.checkpoint_migrations
    ADD CONSTRAINT checkpoint_migrations_pkey PRIMARY KEY (v);
ALTER TABLE ONLY public.checkpoint_writes
    ADD CONSTRAINT checkpoint_writes_pkey PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx);
ALTER TABLE ONLY public.checkpoints
    ADD CONSTRAINT checkpoints_pkey PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id);
ALTER TABLE ONLY public.chunks
    ADD CONSTRAINT chunks_document_id_version_ordinal_key UNIQUE (document_id, version, ordinal);
ALTER TABLE ONLY public.chunks
    ADD CONSTRAINT chunks_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.conversation_digests
    ADD CONSTRAINT conversation_digests_pkey PRIMARY KEY (tenant_id, owner_id, conversation_id);
ALTER TABLE ONLY public.document_grants
    ADD CONSTRAINT document_grants_pkey PRIMARY KEY (document_id, user_id);
ALTER TABLE ONLY public.document_versions
    ADD CONSTRAINT document_versions_pkey PRIMARY KEY (document_id, version);
ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_tenant_id_id_key UNIQUE (tenant_id, id);
ALTER TABLE ONLY public.embedding_cache
    ADD CONSTRAINT embedding_cache_pkey PRIMARY KEY (tenant_id, model_tag, digest);
ALTER TABLE ONLY public.eval_audit_logs
    ADD CONSTRAINT eval_audit_logs_pkey PRIMARY KEY (audit_id);
ALTER TABLE ONLY public.eval_baselines
    ADD CONSTRAINT eval_baselines_pkey PRIMARY KEY (baseline_id);
ALTER TABLE ONLY public.eval_case_results
    ADD CONSTRAINT eval_case_results_pkey PRIMARY KEY (tenant_id, run_id, case_id);
ALTER TABLE ONLY public.eval_dataset_snapshot_cases
    ADD CONSTRAINT eval_dataset_snapshot_cases_pkey PRIMARY KEY (snapshot_id, suite, case_id);
ALTER TABLE ONLY public.eval_dataset_snapshots
    ADD CONSTRAINT eval_dataset_snapshots_pkey PRIMARY KEY (snapshot_id);
ALTER TABLE ONLY public.eval_datasets
    ADD CONSTRAINT eval_datasets_pkey PRIMARY KEY (dataset_id);
ALTER TABLE ONLY public.eval_profiles
    ADD CONSTRAINT eval_profiles_pkey PRIMARY KEY (profile_id);
ALTER TABLE ONLY public.eval_profiles
    ADD CONSTRAINT eval_profiles_tenant_id_eval_kind_version_tag_key UNIQUE (tenant_id, eval_kind, version_tag);
ALTER TABLE ONLY public.eval_run_reports
    ADD CONSTRAINT eval_run_reports_pkey PRIMARY KEY (tenant_id, run_id);
ALTER TABLE ONLY public.eval_runs
    ADD CONSTRAINT eval_runs_pkey PRIMARY KEY (tenant_id, run_id);
ALTER TABLE ONLY public.eval_runs
    ADD CONSTRAINT eval_runs_tenant_id_report_sha256_key UNIQUE (tenant_id, report_sha256);
ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_tenant_id_owner_id_idempotency_key_key UNIQUE (tenant_id, owner_id, idempotency_key);
ALTER TABLE ONLY public.knowledge_mentions
    ADD CONSTRAINT knowledge_mentions_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.legacy_archive
    ADD CONSTRAINT legacy_archive_pkey PRIMARY KEY (source, source_id);
ALTER TABLE ONLY public.login_attempts
    ADD CONSTRAINT login_attempts_pkey PRIMARY KEY (key);
ALTER TABLE ONLY public.memberships
    ADD CONSTRAINT memberships_pkey PRIMARY KEY (user_id, node_id, role);
ALTER TABLE ONLY public.metric_grants
    ADD CONSTRAINT metric_grants_pkey PRIMARY KEY (metric_id, user_id);
ALTER TABLE ONLY public.metrics
    ADD CONSTRAINT metrics_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.metrics
    ADD CONSTRAINT metrics_tenant_id_id_key UNIQUE (tenant_id, id);
ALTER TABLE ONLY public.metrics
    ADD CONSTRAINT metrics_tenant_id_metric_key_key UNIQUE (tenant_id, metric_key);
ALTER TABLE ONLY public.model_calls
    ADD CONSTRAINT model_calls_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.orders
    ADD CONSTRAINT orders_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.orders
    ADD CONSTRAINT orders_tenant_id_id_key UNIQUE (tenant_id, id);
ALTER TABLE ONLY public.orders
    ADD CONSTRAINT orders_tenant_id_order_no_key UNIQUE (tenant_id, order_no);
ALTER TABLE ONLY public.org_nodes
    ADD CONSTRAINT org_nodes_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.org_nodes
    ADD CONSTRAINT org_nodes_tenant_id_id_key UNIQUE (tenant_id, id);
ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_tenant_id_id_key UNIQUE (tenant_id, id);
ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_tenant_id_spu_code_key UNIQUE (tenant_id, spu_code);
ALTER TABLE ONLY public.research_acceptances
    ADD CONSTRAINT research_acceptances_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.research_checks
    ADD CONSTRAINT research_checks_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.research_deliveries
    ADD CONSTRAINT research_deliveries_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.research_events
    ADD CONSTRAINT research_events_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.research_evidence
    ADD CONSTRAINT research_evidence_pkey PRIMARY KEY (evidence_id);
ALTER TABLE ONLY public.research_inbox
    ADD CONSTRAINT research_inbox_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.research_inbox
    ADD CONSTRAINT research_inbox_thread_id_message_id_key UNIQUE (thread_id, message_id);
ALTER TABLE ONLY public.research_input_decisions
    ADD CONSTRAINT research_input_decisions_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.research_messages
    ADD CONSTRAINT research_messages_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.research_missions
    ADD CONSTRAINT research_missions_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.research_operations
    ADD CONSTRAINT research_operations_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.research_runs
    ADD CONSTRAINT research_runs_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.research_subtasks
    ADD CONSTRAINT research_tasks_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.research_subtasks
    ADD CONSTRAINT research_tasks_unique_key UNIQUE (job_id, run_version, task_key);
ALTER TABLE ONLY public.research_threads
    ADD CONSTRAINT research_threads_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.sessions
    ADD CONSTRAINT sessions_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.skus
    ADD CONSTRAINT skus_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.skus
    ADD CONSTRAINT skus_tenant_id_id_key UNIQUE (tenant_id, id);
ALTER TABLE ONLY public.skus
    ADD CONSTRAINT skus_tenant_id_sku_code_key UNIQUE (tenant_id, sku_code);
ALTER TABLE ONLY public.stock
    ADD CONSTRAINT stock_pkey PRIMARY KEY (tenant_id, sku_id, warehouse);
ALTER TABLE ONLY public.task_events
    ADD CONSTRAINT task_events_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.task_outbox
    ADD CONSTRAINT task_outbox_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.task_reviews
    ADD CONSTRAINT task_reviews_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.task_spans
    ADD CONSTRAINT task_spans_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.task_spans
    ADD CONSTRAINT task_spans_trace_id_span_id_key UNIQUE (trace_id, span_id);
ALTER TABLE ONLY public.tenants
    ADD CONSTRAINT tenants_code_key UNIQUE (code);
ALTER TABLE ONLY public.tenants
    ADD CONSTRAINT tenants_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.eval_dataset_snapshots
    ADD CONSTRAINT uq_eval_dataset_snapshot UNIQUE (tenant_id, eval_kind, dataset_version, bundle_sha256);
ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_tenant_id_id_key UNIQUE (tenant_id, id);
ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_tenant_id_username_key UNIQUE (tenant_id, username);
ALTER TABLE ONLY public.worker_heartbeats
    ADD CONSTRAINT worker_heartbeats_pkey PRIMARY KEY (id);
CREATE INDEX checkpoint_blobs_thread_id_idx ON public.checkpoint_blobs USING btree (thread_id);
CREATE INDEX checkpoint_writes_thread_id_idx ON public.checkpoint_writes USING btree (thread_id);
CREATE INDEX checkpoints_thread_id_idx ON public.checkpoints USING btree (thread_id);
CREATE INDEX chunks_embedding_hnsw_idx ON public.chunks USING hnsw (embedding public.vector_cosine_ops) WITH (m='16', ef_construction='100');
CREATE INDEX idx_as_created ON public.after_sales USING btree (tenant_id, created_at);
CREATE INDEX idx_audit_tenant ON public.audit_events USING btree (tenant_id, created_at DESC);
CREATE INDEX idx_chunks_doc ON public.chunks USING btree (tenant_id, document_id, version);
CREATE INDEX idx_docs_visible ON public.documents USING btree (tenant_id, state, node_id, level);
CREATE INDEX idx_documents_doc_kind ON public.documents USING btree (tenant_id, doc_kind);
CREATE INDEX idx_eval_baselines_dataset ON public.eval_baselines USING btree (tenant_id, eval_kind, dataset_version, created_at DESC);
CREATE INDEX idx_eval_case_results_status ON public.eval_case_results USING btree (tenant_id, run_id, status, case_id);
CREATE INDEX idx_eval_runs_dataset ON public.eval_runs USING btree (tenant_id, dataset_id, created_at DESC, run_id DESC);
CREATE INDEX idx_eval_runs_date ON public.eval_runs USING btree (tenant_id, created_at DESC, run_id DESC);
CREATE INDEX idx_eval_runs_kind_profile ON public.eval_runs USING btree (tenant_id, eval_kind, profile_id, created_at DESC, run_id DESC);
CREATE INDEX idx_eval_runs_owner ON public.eval_runs USING btree (tenant_id, owner_id, created_at DESC, run_id DESC);
CREATE INDEX idx_eval_snapshot_cases_case ON public.eval_dataset_snapshot_cases USING btree (case_id);
CREATE INDEX idx_grants_user ON public.document_grants USING btree (tenant_id, user_id, expires_at);
CREATE INDEX idx_jobs_claim ON public.jobs USING btree (state, lease_until, created_at);
CREATE INDEX idx_jobs_conversation ON public.jobs USING btree (tenant_id, owner_id, conversation_id, created_at DESC);
CREATE INDEX idx_jobs_owner ON public.jobs USING btree (tenant_id, owner_id, created_at DESC);
CREATE INDEX idx_jobs_trace_page ON public.jobs USING btree (tenant_id, created_at DESC, id DESC) WHERE (kind = ANY (ARRAY['ask'::text, 'research'::text]));
CREATE INDEX idx_mentions_doc ON public.knowledge_mentions USING btree (tenant_id, document_id, version);
CREATE INDEX idx_metrics_tenant ON public.metrics USING btree (tenant_id, state);
CREATE INDEX idx_model_calls_job ON public.model_calls USING btree (job_id);
CREATE INDEX idx_orders_channel ON public.orders USING btree (tenant_id, channel_id, created_at);
CREATE INDEX idx_orders_created ON public.orders USING btree (tenant_id, created_at);
CREATE INDEX idx_research_acceptances_delivery ON public.research_acceptances USING btree (delivery_id, created_at DESC);
CREATE INDEX idx_research_checks_mission ON public.research_checks USING btree (mission_id, created_at DESC);
CREATE INDEX idx_research_deliveries_mission ON public.research_deliveries USING btree (mission_id, created_at DESC);
CREATE INDEX idx_research_events_run ON public.research_events USING btree (run_id, id);
CREATE INDEX idx_research_events_thread ON public.research_events USING btree (thread_id, id);
CREATE INDEX idx_research_evidence_mission ON public.research_evidence USING btree (mission_id, created_at DESC);
CREATE INDEX idx_research_inbox_pending ON public.research_inbox USING btree (thread_id, status, id);
CREATE INDEX idx_research_input_decisions_conversation ON public.research_input_decisions USING btree (tenant_id, conversation_id, created_at);
CREATE INDEX idx_research_messages_mission ON public.research_messages USING btree (target_mission_id, created_at DESC);
CREATE INDEX idx_research_messages_target ON public.research_messages USING btree (target_thread_id, created_at);
CREATE INDEX idx_research_missions_conversation ON public.research_missions USING btree (tenant_id, owner_id, conversation_id, created_at DESC);
CREATE INDEX idx_research_missions_status ON public.research_missions USING btree (tenant_id, status);
CREATE INDEX idx_research_operations_mission ON public.research_operations USING btree (mission_id, created_at DESC);
CREATE INDEX idx_research_runs_phase ON public.research_runs USING btree (phase, created_at);
CREATE INDEX idx_research_runs_thread ON public.research_runs USING btree (thread_id, created_at DESC);
CREATE INDEX idx_research_subtasks_job ON public.research_subtasks USING btree (tenant_id, job_id, run_version);
CREATE INDEX idx_research_subtasks_status ON public.research_subtasks USING btree (status);
CREATE INDEX idx_research_threads_conversation ON public.research_threads USING btree (tenant_id, user_id, conversation_id);
CREATE INDEX idx_research_threads_mission ON public.research_threads USING btree (mission_id);
CREATE INDEX idx_sessions_expires ON public.sessions USING btree (expires_at);
CREATE INDEX idx_sessions_user ON public.sessions USING btree (tenant_id, user_id);
CREATE INDEX idx_task_events_job_cursor ON public.task_events USING btree (tenant_id, job_id, id);
CREATE INDEX idx_task_spans_activity_time ON public.task_spans USING btree (trace_id, started_at, id);
CREATE INDEX idx_task_spans_job ON public.task_spans USING btree (job_id);
CREATE INDEX idx_task_spans_run ON public.task_spans USING btree (tenant_id, job_id, run_version, trace_id);
CREATE INDEX idx_task_spans_trace_page ON public.task_spans USING btree (trace_id, id);
CREATE INDEX task_outbox_created_idx ON public.task_outbox USING btree (created_at);
CREATE UNIQUE INDEX uq_eval_baselines_active ON public.eval_baselines USING btree (tenant_id, eval_kind, dataset_version, scope, mode) WHERE active;
CREATE UNIQUE INDEX uq_eval_profiles_digest ON public.eval_profiles USING btree (tenant_id, eval_kind, digest) WHERE (digest <> ''::text);
CREATE UNIQUE INDEX uq_eval_profiles_version_no ON public.eval_profiles USING btree (tenant_id, eval_kind, version_no) WHERE (version_no > 0);
CREATE UNIQUE INDEX uq_eval_runs_run_seq ON public.eval_runs USING btree (tenant_id, dataset_id, eval_kind, scope, mode, run_seq) WHERE (run_seq IS NOT NULL);
ALTER TABLE ONLY public.after_sales
    ADD CONSTRAINT after_sales_tenant_id_order_id_fkey FOREIGN KEY (tenant_id, order_id) REFERENCES public.orders(tenant_id, id);
ALTER TABLE ONLY public.approvals
    ADD CONSTRAINT approvals_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);
ALTER TABLE ONLY public.approvals
    ADD CONSTRAINT approvals_tenant_id_node_id_fkey FOREIGN KEY (tenant_id, node_id) REFERENCES public.org_nodes(tenant_id, id);
ALTER TABLE ONLY public.approvals
    ADD CONSTRAINT approvals_tenant_id_requested_by_fkey FOREIGN KEY (tenant_id, requested_by) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);
ALTER TABLE ONLY public.channels
    ADD CONSTRAINT channels_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);
ALTER TABLE ONLY public.chunks
    ADD CONSTRAINT chunks_document_id_version_fkey FOREIGN KEY (document_id, version) REFERENCES public.document_versions(document_id, version);
ALTER TABLE ONLY public.chunks
    ADD CONSTRAINT chunks_tenant_id_document_id_fkey FOREIGN KEY (tenant_id, document_id) REFERENCES public.documents(tenant_id, id);
ALTER TABLE ONLY public.document_grants
    ADD CONSTRAINT document_grants_tenant_id_document_id_fkey FOREIGN KEY (tenant_id, document_id) REFERENCES public.documents(tenant_id, id);
ALTER TABLE ONLY public.document_grants
    ADD CONSTRAINT document_grants_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.document_versions
    ADD CONSTRAINT document_versions_tenant_id_created_by_fkey FOREIGN KEY (tenant_id, created_by) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.document_versions
    ADD CONSTRAINT document_versions_tenant_id_document_id_fkey FOREIGN KEY (tenant_id, document_id) REFERENCES public.documents(tenant_id, id);
ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_tenant_id_creator_id_fkey FOREIGN KEY (tenant_id, creator_id) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_tenant_id_node_id_fkey FOREIGN KEY (tenant_id, node_id) REFERENCES public.org_nodes(tenant_id, id);
ALTER TABLE ONLY public.eval_baselines
    ADD CONSTRAINT eval_baselines_dataset_id_fkey FOREIGN KEY (dataset_id) REFERENCES public.eval_datasets(dataset_id);
ALTER TABLE ONLY public.eval_baselines
    ADD CONSTRAINT eval_baselines_tenant_id_run_id_fkey FOREIGN KEY (tenant_id, run_id) REFERENCES public.eval_runs(tenant_id, run_id);
ALTER TABLE ONLY public.eval_case_results
    ADD CONSTRAINT eval_case_results_tenant_id_run_id_fkey FOREIGN KEY (tenant_id, run_id) REFERENCES public.eval_runs(tenant_id, run_id) ON DELETE CASCADE;
ALTER TABLE ONLY public.eval_dataset_snapshot_cases
    ADD CONSTRAINT eval_dataset_snapshot_cases_snapshot_id_fkey FOREIGN KEY (snapshot_id) REFERENCES public.eval_dataset_snapshots(snapshot_id) ON DELETE RESTRICT;
ALTER TABLE ONLY public.eval_profiles
    ADD CONSTRAINT eval_profiles_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);
ALTER TABLE ONLY public.eval_run_reports
    ADD CONSTRAINT eval_run_reports_tenant_id_run_id_fkey FOREIGN KEY (tenant_id, run_id) REFERENCES public.eval_runs(tenant_id, run_id) ON DELETE CASCADE;
ALTER TABLE ONLY public.eval_runs
    ADD CONSTRAINT eval_runs_dataset_id_fkey FOREIGN KEY (dataset_id) REFERENCES public.eval_datasets(dataset_id);
ALTER TABLE ONLY public.eval_runs
    ADD CONSTRAINT eval_runs_dataset_snapshot_id_fkey FOREIGN KEY (dataset_snapshot_id) REFERENCES public.eval_dataset_snapshots(snapshot_id) ON DELETE RESTRICT;
ALTER TABLE ONLY public.eval_runs
    ADD CONSTRAINT eval_runs_profile_id_fkey FOREIGN KEY (profile_id) REFERENCES public.eval_profiles(profile_id);
ALTER TABLE ONLY public.eval_runs
    ADD CONSTRAINT eval_runs_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_tenant_id_node_id_fkey FOREIGN KEY (tenant_id, node_id) REFERENCES public.org_nodes(tenant_id, id);
ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.knowledge_mentions
    ADD CONSTRAINT knowledge_mentions_chunk_id_fkey FOREIGN KEY (chunk_id) REFERENCES public.chunks(id);
ALTER TABLE ONLY public.knowledge_mentions
    ADD CONSTRAINT knowledge_mentions_document_id_fkey FOREIGN KEY (document_id) REFERENCES public.documents(id);
ALTER TABLE ONLY public.knowledge_mentions
    ADD CONSTRAINT knowledge_mentions_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);
ALTER TABLE ONLY public.legacy_archive
    ADD CONSTRAINT legacy_archive_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);
ALTER TABLE ONLY public.memberships
    ADD CONSTRAINT memberships_tenant_id_node_id_fkey FOREIGN KEY (tenant_id, node_id) REFERENCES public.org_nodes(tenant_id, id);
ALTER TABLE ONLY public.memberships
    ADD CONSTRAINT memberships_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.metric_grants
    ADD CONSTRAINT metric_grants_tenant_id_metric_id_fkey FOREIGN KEY (tenant_id, metric_id) REFERENCES public.metrics(tenant_id, id);
ALTER TABLE ONLY public.metric_grants
    ADD CONSTRAINT metric_grants_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.metrics
    ADD CONSTRAINT metrics_tenant_id_node_id_fkey FOREIGN KEY (tenant_id, node_id) REFERENCES public.org_nodes(tenant_id, id);
ALTER TABLE ONLY public.metrics
    ADD CONSTRAINT metrics_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.model_calls
    ADD CONSTRAINT model_calls_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.orders
    ADD CONSTRAINT orders_tenant_id_channel_id_fkey FOREIGN KEY (tenant_id, channel_id) REFERENCES public.channels(tenant_id, id);
ALTER TABLE ONLY public.orders
    ADD CONSTRAINT orders_tenant_id_node_id_fkey FOREIGN KEY (tenant_id, node_id) REFERENCES public.org_nodes(tenant_id, id);
ALTER TABLE ONLY public.orders
    ADD CONSTRAINT orders_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.orders
    ADD CONSTRAINT orders_tenant_id_sku_id_fkey FOREIGN KEY (tenant_id, sku_id) REFERENCES public.skus(tenant_id, id);
ALTER TABLE ONLY public.org_nodes
    ADD CONSTRAINT org_nodes_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);
ALTER TABLE ONLY public.org_nodes
    ADD CONSTRAINT org_nodes_tenant_id_parent_id_fkey FOREIGN KEY (tenant_id, parent_id) REFERENCES public.org_nodes(tenant_id, id);
ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);
ALTER TABLE ONLY public.research_acceptances
    ADD CONSTRAINT research_acceptances_delivery_id_fkey FOREIGN KEY (delivery_id) REFERENCES public.research_deliveries(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_acceptances
    ADD CONSTRAINT research_acceptances_mission_id_fkey FOREIGN KEY (mission_id) REFERENCES public.research_missions(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_checks
    ADD CONSTRAINT research_checks_mission_id_fkey FOREIGN KEY (mission_id) REFERENCES public.research_missions(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_checks
    ADD CONSTRAINT research_checks_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.research_runs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_deliveries
    ADD CONSTRAINT research_deliveries_mission_id_fkey FOREIGN KEY (mission_id) REFERENCES public.research_missions(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_deliveries
    ADD CONSTRAINT research_deliveries_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.research_runs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_evidence
    ADD CONSTRAINT research_evidence_mission_id_fkey FOREIGN KEY (mission_id) REFERENCES public.research_missions(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_evidence
    ADD CONSTRAINT research_evidence_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.research_runs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_inbox
    ADD CONSTRAINT research_inbox_message_id_fkey FOREIGN KEY (message_id) REFERENCES public.research_messages(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_inbox
    ADD CONSTRAINT research_inbox_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.research_runs(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.research_inbox
    ADD CONSTRAINT research_inbox_thread_id_fkey FOREIGN KEY (thread_id) REFERENCES public.research_threads(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_messages
    ADD CONSTRAINT research_messages_target_mission_id_fkey FOREIGN KEY (target_mission_id) REFERENCES public.research_missions(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_messages
    ADD CONSTRAINT research_messages_target_thread_id_fkey FOREIGN KEY (target_thread_id) REFERENCES public.research_threads(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_messages
    ADD CONSTRAINT research_messages_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);
ALTER TABLE ONLY public.research_missions
    ADD CONSTRAINT research_missions_parent_mission_id_fkey FOREIGN KEY (parent_mission_id) REFERENCES public.research_missions(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.research_missions
    ADD CONSTRAINT research_missions_router_thread_id_fkey FOREIGN KEY (router_thread_id) REFERENCES public.research_threads(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_missions
    ADD CONSTRAINT research_missions_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);
ALTER TABLE ONLY public.research_missions
    ADD CONSTRAINT research_missions_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.research_operations
    ADD CONSTRAINT research_operations_mission_id_fkey FOREIGN KEY (mission_id) REFERENCES public.research_missions(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_operations
    ADD CONSTRAINT research_operations_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.research_runs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_runs
    ADD CONSTRAINT research_runs_mission_id_fkey FOREIGN KEY (mission_id) REFERENCES public.research_missions(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_runs
    ADD CONSTRAINT research_runs_thread_id_fkey FOREIGN KEY (thread_id) REFERENCES public.research_threads(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_subtasks
    ADD CONSTRAINT research_tasks_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.research_subtasks
    ADD CONSTRAINT research_tasks_parent_task_id_fkey FOREIGN KEY (parent_task_id) REFERENCES public.research_subtasks(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.research_threads
    ADD CONSTRAINT research_threads_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);
ALTER TABLE ONLY public.research_threads
    ADD CONSTRAINT research_threads_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.sessions
    ADD CONSTRAINT sessions_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.skus
    ADD CONSTRAINT skus_tenant_id_spu_id_fkey FOREIGN KEY (tenant_id, spu_id) REFERENCES public.products(tenant_id, id);
ALTER TABLE ONLY public.stock
    ADD CONSTRAINT stock_tenant_id_sku_id_fkey FOREIGN KEY (tenant_id, sku_id) REFERENCES public.skus(tenant_id, id);
ALTER TABLE ONLY public.task_events
    ADD CONSTRAINT task_events_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.task_reviews
    ADD CONSTRAINT task_reviews_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.task_reviews
    ADD CONSTRAINT task_reviews_tenant_id_reviewer_id_fkey FOREIGN KEY (tenant_id, reviewer_id) REFERENCES public.users(tenant_id, id);
ALTER TABLE ONLY public.task_spans
    ADD CONSTRAINT task_spans_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);
