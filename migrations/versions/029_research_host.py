"""调研 Host：Thread/Run、Mission/Worker、消息收件箱、交付验收与操作账本。

迁移说明：
1. 旧子任务任务板改名：research_tasks -> research_subtasks，
   research_task_deps -> research_subtask_deps，
   research_task_comments -> research_subtask_comments（不保留旧名视图）。
2. 新建 Router/Worker Thread、Mission、Run（含 admission）、Message/Inbox、
   Delivery/Check/Acceptance、Operation/Evidence、InputDecision 与事件表。
3. 旧 research jobs 回填为 mission/thread/run/delivery，供历史会话展示；
   历史消息与账本不迁移。
"""
from alembic import op

revision = "029_research_host"
down_revision = "028_document_kind"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """改名旧子任务表并创建调研 Host 表结构。"""
    op.execute("ALTER TABLE research_tasks RENAME TO research_subtasks")
    op.execute("ALTER TABLE research_task_deps RENAME TO research_subtask_deps")
    op.execute("ALTER TABLE research_task_comments RENAME TO research_subtask_comments")
    op.execute("ALTER INDEX IF EXISTS idx_research_tasks_job RENAME TO idx_research_subtasks_job")
    op.execute("ALTER INDEX IF EXISTS idx_research_tasks_status RENAME TO idx_research_subtasks_status")
    op.execute("ALTER INDEX IF EXISTS idx_research_task_comments_task RENAME TO idx_research_subtask_comments_task")

    op.execute("""
        CREATE TABLE IF NOT EXISTS research_threads (
            id text PRIMARY KEY,
            kind text NOT NULL CHECK (kind IN ('router','worker')),
            tenant_id text NOT NULL REFERENCES tenants(id),
            user_id text NOT NULL,
            conversation_id text NOT NULL,
            mission_id text,
            title text NOT NULL DEFAULT '',
            status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','closed')),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (tenant_id, user_id) REFERENCES users(tenant_id, id)
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_threads_conversation "
               "ON research_threads (tenant_id, user_id, conversation_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_threads_mission "
               "ON research_threads (mission_id)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS research_missions (
            id text PRIMARY KEY,
            router_thread_id text NOT NULL REFERENCES research_threads(id) ON DELETE CASCADE,
            conversation_id text NOT NULL,
            tenant_id text NOT NULL REFERENCES tenants(id),
            owner_id text NOT NULL,
            title text NOT NULL,
            original_request text NOT NULL DEFAULT '',
            authorization_refs jsonb NOT NULL DEFAULT '{}'::jsonb,
            policy jsonb NOT NULL DEFAULT '{}'::jsonb,
            mandate_scope text NOT NULL DEFAULT '',
            parent_mission_id text REFERENCES research_missions(id) ON DELETE SET NULL,
            status text NOT NULL DEFAULT 'active'
                CHECK (status IN ('active','completed','stopped')),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            completed_at timestamptz,
            stopped_at timestamptz,
            FOREIGN KEY (tenant_id, owner_id) REFERENCES users(tenant_id, id)
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_missions_conversation "
               "ON research_missions (tenant_id, owner_id, conversation_id, created_at DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_missions_status "
               "ON research_missions (tenant_id, status)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS research_runs (
            id text PRIMARY KEY,
            thread_id text NOT NULL REFERENCES research_threads(id) ON DELETE CASCADE,
            mission_id text REFERENCES research_missions(id) ON DELETE CASCADE,
            request jsonb NOT NULL DEFAULT '{}'::jsonb,
            phase text NOT NULL DEFAULT 'queued'
                CHECK (phase IN ('queued','submitted','running','succeeded','error',
                                 'timeout','cancelled','interrupted')),
            attempt integer NOT NULL DEFAULT 1,
            job_id text,
            recovery jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz,
            finished_at timestamptz,
            error text NOT NULL DEFAULT ''
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_runs_thread "
               "ON research_runs (thread_id, created_at DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_runs_phase "
               "ON research_runs (phase, created_at)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS research_messages (
            id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES tenants(id),
            source text NOT NULL,
            source_event_id text NOT NULL,
            event_version text NOT NULL,
            target_thread_id text NOT NULL REFERENCES research_threads(id) ON DELETE CASCADE,
            target_mission_id text REFERENCES research_missions(id) ON DELETE CASCADE,
            purpose text NOT NULL,
            content text NOT NULL,
            evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
            routing_status text NOT NULL DEFAULT 'routing'
                CHECK (routing_status IN ('routing','routed')),
            wakeup_id text,
            wakeup_attempt integer NOT NULL DEFAULT 0,
            wakeup_finished boolean NOT NULL DEFAULT false,
            wakeup_error text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_messages_target "
               "ON research_messages (target_thread_id, created_at)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_messages_mission "
               "ON research_messages (target_mission_id, created_at DESC)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS research_inbox (
            id bigserial PRIMARY KEY,
            thread_id text NOT NULL REFERENCES research_threads(id) ON DELETE CASCADE,
            message_id text NOT NULL REFERENCES research_messages(id) ON DELETE CASCADE,
            status text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','claimed','injected')),
            run_id text REFERENCES research_runs(id) ON DELETE SET NULL,
            claimed_at timestamptz,
            consumed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (thread_id, message_id)
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_inbox_pending "
               "ON research_inbox (thread_id, status, id)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS research_deliveries (
            id text PRIMARY KEY,
            mission_id text NOT NULL REFERENCES research_missions(id) ON DELETE CASCADE,
            run_id text NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
            revision text NOT NULL,
            status text NOT NULL DEFAULT 'progress'
                CHECK (status IN ('progress','ready','blocked','failed')),
            summary text NOT NULL DEFAULT '',
            report_text text NOT NULL DEFAULT '',
            report_sha256 text NOT NULL DEFAULT '',
            self_check jsonb NOT NULL DEFAULT '[]'::jsonb,
            question_id text,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_deliveries_mission "
               "ON research_deliveries (mission_id, created_at DESC)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS research_checks (
            id text PRIMARY KEY,
            mission_id text NOT NULL REFERENCES research_missions(id) ON DELETE CASCADE,
            run_id text REFERENCES research_runs(id) ON DELETE CASCADE,
            check_type text NOT NULL,
            subject text NOT NULL DEFAULT '',
            outcome text NOT NULL CHECK (outcome IN ('pass','fail','unknown')),
            coverage jsonb NOT NULL DEFAULT '{}'::jsonb,
            evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
            measurement_version text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_checks_mission "
               "ON research_checks (mission_id, created_at DESC)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS research_acceptances (
            id text PRIMARY KEY,
            mission_id text NOT NULL REFERENCES research_missions(id) ON DELETE CASCADE,
            delivery_id text NOT NULL REFERENCES research_deliveries(id) ON DELETE CASCADE,
            delivery_revision text NOT NULL,
            reviewer_role text NOT NULL DEFAULT 'independent_acceptance',
            outcome text NOT NULL CHECK (outcome IN ('pass','fail','unknown')),
            checks jsonb NOT NULL DEFAULT '[]'::jsonb,
            evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_acceptances_delivery "
               "ON research_acceptances (delivery_id, created_at DESC)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS research_operations (
            id text PRIMARY KEY,
            mission_id text NOT NULL REFERENCES research_missions(id) ON DELETE CASCADE,
            run_id text NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
            operation_type text NOT NULL DEFAULT 'tool',
            tool_name text NOT NULL,
            request_sha256 text NOT NULL DEFAULT '',
            arguments jsonb NOT NULL DEFAULT '{}'::jsonb,
            outcome text NOT NULL DEFAULT '',
            data_count integer NOT NULL DEFAULT 0,
            result_ref text NOT NULL DEFAULT '',
            source_urls jsonb NOT NULL DEFAULT '[]'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_operations_mission "
               "ON research_operations (mission_id, created_at DESC)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS research_evidence (
            evidence_id text PRIMARY KEY,
            mission_id text NOT NULL REFERENCES research_missions(id) ON DELETE CASCADE,
            run_id text REFERENCES research_runs(id) ON DELETE CASCADE,
            operation_id text,
            channel text NOT NULL DEFAULT '',
            status text NOT NULL DEFAULT '',
            summary text NOT NULL DEFAULT '',
            key_metrics jsonb NOT NULL DEFAULT '[]'::jsonb,
            gaps jsonb NOT NULL DEFAULT '[]'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_evidence_mission "
               "ON research_evidence (mission_id, created_at DESC)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS research_input_decisions (
            id text PRIMARY KEY,
            tenant_id text NOT NULL,
            conversation_id text NOT NULL,
            source_message_id text NOT NULL,
            decision text NOT NULL CHECK (decision IN ('accept','ignore','stop')),
            mission_id text,
            scope text NOT NULL DEFAULT '',
            reason text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_input_decisions_conversation "
               "ON research_input_decisions (tenant_id, conversation_id, created_at)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS research_events (
            id bigserial PRIMARY KEY,
            tenant_id text NOT NULL,
            thread_id text NOT NULL,
            run_id text,
            event_type text NOT NULL,
            payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_events_thread "
               "ON research_events (thread_id, id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_research_events_run "
               "ON research_events (run_id, id)")


def downgrade() -> None:
    """删除 Host 表并把子任务表名改回旧名。"""
    for table in (
        "research_events", "research_input_decisions", "research_evidence",
        "research_operations", "research_acceptances", "research_checks",
        "research_deliveries", "research_inbox", "research_messages",
        "research_runs", "research_missions", "research_threads",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("ALTER INDEX IF EXISTS idx_research_subtask_comments_task RENAME TO idx_research_task_comments_task")
    op.execute("ALTER INDEX IF EXISTS idx_research_subtasks_status RENAME TO idx_research_tasks_status")
    op.execute("ALTER INDEX IF EXISTS idx_research_subtasks_job RENAME TO idx_research_tasks_job")
    op.execute("ALTER TABLE research_subtask_comments RENAME TO research_task_comments")
    op.execute("ALTER TABLE research_subtask_deps RENAME TO research_task_deps")
    op.execute("ALTER TABLE research_subtasks RENAME TO research_tasks")