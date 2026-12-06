"""把历史 research jobs 回填为 Router/Worker Thread、Mission 与 Run。

历史消息、收件箱、操作账本不迁移；仅保证旧会话在调研中心可继续展示。
completed/review 任务映射为 completed；cancelled 映射为 stopped；其余映射为 active。
"""
from alembic import op

revision = "030_research_host_backfill"
down_revision = "029_research_host"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """按 jobs 回填线程、Mission、Run 与已完成报告的交付记录。"""
    op.execute("""
        INSERT INTO research_threads
            (id, kind, tenant_id, user_id, conversation_id, mission_id, title, status,
             created_at, updated_at)
        SELECT 'rthread_' || j.id, 'router', j.tenant_id, j.owner_id,
               COALESCE(NULLIF(j.conversation_id, ''), j.id), NULL,
               LEFT(COALESCE(j.payload->>'keyword', j.question), 60),
               'active', j.created_at, j.created_at
        FROM jobs j WHERE j.kind = 'research'
        ON CONFLICT (id) DO NOTHING
    """)
    op.execute("""
        INSERT INTO research_missions
            (id, router_thread_id, conversation_id, tenant_id, owner_id, title, original_request,
             authorization_refs, policy, status, created_at, updated_at, completed_at, stopped_at)
        SELECT 'mission_' || j.id, 'rthread_' || j.id,
               COALESCE(NULLIF(j.conversation_id, ''), j.id), j.tenant_id, j.owner_id,
               LEFT(COALESCE(j.payload->>'keyword', j.question), 60), j.question,
               jsonb_build_object('legacy_job_id', j.id, 'principal_version', j.owner_version),
               '{"independent_acceptance": false, "required_checks": []}'::jsonb,
               CASE WHEN j.state IN ('completed', 'review') THEN 'completed'
                    WHEN j.state = 'cancelled' THEN 'stopped' ELSE 'active' END,
               j.created_at, COALESCE(j.finished_at, j.created_at),
               CASE WHEN j.state IN ('completed', 'review') THEN COALESCE(j.finished_at, j.created_at) END,
               CASE WHEN j.state = 'cancelled' THEN COALESCE(j.finished_at, j.created_at) END
        FROM jobs j WHERE j.kind = 'research'
        ON CONFLICT (id) DO NOTHING
    """)
    op.execute("""
        INSERT INTO research_threads
            (id, kind, tenant_id, user_id, conversation_id, mission_id, title, status,
             created_at, updated_at)
        SELECT 'wthread_' || j.id, 'worker', j.tenant_id, j.owner_id,
               COALESCE(NULLIF(j.conversation_id, ''), j.id), 'mission_' || j.id,
               LEFT(COALESCE(j.payload->>'keyword', j.question), 60),
               'active', j.created_at, j.created_at
        FROM jobs j WHERE j.kind = 'research'
        ON CONFLICT (id) DO NOTHING
    """)
    op.execute("""
        INSERT INTO research_runs
            (id, thread_id, mission_id, request, phase, attempt, job_id, created_at,
             started_at, finished_at, error)
        SELECT 'run_' || j.id, 'wthread_' || j.id, 'mission_' || j.id,
               jsonb_build_object('legacy_job_id', j.id), 'succeeded', 1, j.id,
               j.created_at, j.started_at, COALESCE(j.finished_at, j.created_at),
               COALESCE(j.error, '')
        FROM jobs j WHERE j.kind = 'research'
        ON CONFLICT (id) DO NOTHING
    """)
    op.execute("""
        INSERT INTO research_deliveries
            (id, mission_id, run_id, revision, status, summary, report_text, report_sha256,
             self_check, created_at)
        SELECT 'delivery_' || j.id, 'mission_' || j.id, 'run_' || j.id,
               md5(COALESCE(j.result->>'report', '')),
               CASE WHEN COALESCE(j.result->>'report', '') <> '' THEN 'ready' ELSE 'failed' END,
               LEFT(COALESCE(j.result->>'report', ''), 4000),
               COALESCE(j.result->>'report', ''),
               encode(sha256(convert_to(COALESCE(j.result->>'report', ''), 'UTF8')), 'hex'),
               '[]'::jsonb, COALESCE(j.finished_at, j.created_at)
        FROM jobs j
        WHERE j.kind = 'research' AND j.result IS NOT NULL AND j.result->>'report' IS NOT NULL
        ON CONFLICT (id) DO NOTHING
    """)


def downgrade() -> None:
    """按依赖倒序删除回填数据（不回滚 jobs）。"""
    op.execute("DELETE FROM research_deliveries WHERE id LIKE 'delivery_%'")
    op.execute("DELETE FROM research_runs WHERE id LIKE 'run_%'")
    op.execute("DELETE FROM research_threads WHERE id LIKE 'wthread_%'")
    op.execute("DELETE FROM research_missions WHERE id LIKE 'mission_%'")
    op.execute("DELETE FROM research_threads WHERE id LIKE 'rthread_%'")