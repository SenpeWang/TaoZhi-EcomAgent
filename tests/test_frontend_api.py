"""同源 API 边界验收，使用真实 TS 请求模块和 Node 24；无网络或真实账号。"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


def _node() -> str:
    """返回可用的 Node 可执行文件路径，缺省回退为 node。"""
    return shutil.which("node") or "node"


def test_session_csrf_and_unknown_response_contracts():
    """验证写请求、畸形身份、失效会话和网络失败的可观察行为。"""
    executable = _node()
    module = (PROJECT / "web/src/app/workspaceApi.ts").as_uri()
    source = """
import assert from 'node:assert/strict'
import { requestApi } from MODULE
globalThis.document = { cookie: 'ecom_csrf_demo=example%20csrf; ecom_csrf_production=other' }
let cleared = 0
const clear = () => { cleared += 1 }
const calls = []
globalThis.fetch = async (url, options) => {
  calls.push({ url, options })
  return new Response(JSON.stringify({ items: [] }), { status: 200 })
}
await requestApi('/documents', 'demo', clear)
assert.equal(calls[0].url, '/api/documents')
assert.equal(calls[0].options.credentials, 'same-origin')
assert.equal(calls[0].options.headers['X-CSRF-Token'], undefined)
await requestApi('/documents', 'demo', clear, 'POST', { title: '合成资料' })
assert.equal(calls[1].options.headers['X-CSRF-Token'], 'example csrf')
assert.equal(calls[1].options.headers['Content-Type'], 'application/json')
assert.equal(JSON.parse(calls[1].options.body).title, '合成资料')
globalThis.fetch = async () => new Response(JSON.stringify({ id: 'created_task' }), { status: 201 })
assert.deepEqual(await requestApi('/tasks', 'demo', clear, 'POST', { question: '合成问题' }), { id: 'created_task' })
globalThis.fetch = async (url, options) => {
  calls.push({ url, options })
  return new Response(JSON.stringify({ items: [] }), { status: 200 })
}
const form = new FormData()
form.append('title', '合成附件')
await requestApi('/documents/upload', 'demo', clear, 'POST', form)
assert.equal(calls[2].options.body, form)
assert.equal(calls[2].options.headers['Content-Type'], undefined)
globalThis.fetch = async () => new Response('invalid-json', { status: 401 })
await assert.rejects(requestApi('/auth/me', 'demo', clear), /服务响应异常/)
assert.equal(cleared, 1)
globalThis.fetch = async () => new Response(JSON.stringify({ message: '无权读取' }), { status: 403 })
await assert.rejects(requestApi('/documents/unknown', 'demo', clear), /无权读取/)
assert.equal(cleared, 1)
for (const data of [{}, { user: null }, { user: { id: 'fake', roles: ['老板'], capabilities: {} } }]) {
  globalThis.fetch = async () => new Response(JSON.stringify(data), { status: 200 })
  await assert.rejects(requestApi('/auth/login', 'demo', clear), /登录身份响应异常/)
}
const ownerPath = '/admin/traces/owners?q=demo'
const owner = { id: 'user_demo', username: 'demo', display_name: '示例用户' }
const ownerPage = { items: [owner], next_cursor: 'user_demo' }
globalThis.fetch = async () => Response.json(ownerPage)
assert.deepEqual(await requestApi(ownerPath, 'demo', clear), ownerPage)
for (const malformed of [
  { items: [owner], next_cursor: 1 },
  { items: [{ id: 'user_demo', display_name: '示例用户' }], next_cursor: null },
]) {
  globalThis.fetch = async () => Response.json(malformed)
  await assert.rejects(requestApi(ownerPath, 'demo', clear), /响应异常/)
}
const traceId = 'a'.repeat(32)
const timestamp = '2026-01-01T08:00:00Z'
const run = { trace_id: traceId, run_version: 1, status: 'ok', started_at: timestamp,
  ended_at: timestamp, kind_counts: { LLM: 2 }, category_counts: { LLM: 2 }, diagnostic_counts: { model_api: 2 }, span_count: 2, failed_count: 0, input_tokens: 10, output_tokens: 5 }
const runPath = '/admin/traces/task/runs?trace_id=' + traceId
globalThis.fetch = async () => Response.json({ items: [run], next_cursor: null })
assert.deepEqual((await requestApi(runPath, 'demo', clear)).items, [run])
for (const kindCounts of [undefined, { UNKNOWN: 2 }, { LLM: -1 }]) {
  globalThis.fetch = async () => Response.json({ items: [{ ...run, kind_counts: kindCounts }], next_cursor: null })
  await assert.rejects(requestApi(runPath, 'demo', clear), /响应异常/)
}
const spanPath = '/admin/traces/task/runs/' + traceId + '/spans?kind=LLM'
const span = { trace_id: traceId, span_id: '1'.repeat(16), parent_span_id: null, name: 'llm.chat',
  display_name: '模型调用', started_at: timestamp, ended_at: timestamp, status: 'ok', kind: 'LLM', category: 'LLM',
  duration_ms: 0, error_type: null, diagnostics: [], attributes: { 'llm.model_name': 'demo-1' } }
globalThis.fetch = async () => Response.json({ items: [span], next_cursor: '2', observed_at: timestamp })
assert.deepEqual((await requestApi(spanPath, 'demo', clear)).items, [span])
for (const invalid of [{ trace_id: 'b'.repeat(32) }, { kind: 'TOOL' }, { kind: 'MODEL' }, { display_name: null }]) {
  globalThis.fetch = async () => Response.json({ items: [{ ...span, ...invalid }], next_cursor: null, observed_at: timestamp })
  await assert.rejects(requestApi(spanPath, 'demo', clear), /响应异常/)
}
const activityPath = '/admin/traces/task/runs/' + traceId + '/activities?category=LLM'
const actor = { kind: 'agent', span_id: '2'.repeat(16), display_name: '采购分析师' }
for (const source of [actor, { ...actor, kind: 'workflow' }, null]) {
  const item = { ...span, actor: source }
  globalThis.fetch = async (url) => {
    assert.equal(url, '/api' + activityPath)
    return Response.json({ items: [item], next_cursor: 'cursor', observed_at: timestamp })
  }
  assert.deepEqual((await requestApi(activityPath, 'demo', clear)).items, [item])
}
for (const invalid of [{ actor: undefined }, { actor: { ...actor, span_id: 'broken' } },
                       { actor: { ...actor, kind: 'machine' } }, { kind: 'TOOL' }, { category: 'TOOL' }, { category: 'UNKNOWN' }, { trace_id: 'b'.repeat(32) }]) {
  globalThis.fetch = async () => Response.json({ items: [{ ...span, actor, ...invalid }], next_cursor: null, observed_at: timestamp })
  await assert.rejects(requestApi(activityPath, 'demo', clear), /响应异常/)
}
const diagnosticPath = '/admin/traces/task/runs/' + traceId + '/activities?diagnostic=model_api'
const diagnostic = {timestamp, category: 'model_api', code: 'rate_limit', message: '模型 API 限流',
  outcome: 'retry', level: 'warning', exception_type: 'RateLimitError', http_status: 429}
const logPage = (diagnostics) => ({items:[{...span, actor, diagnostics}], next_cursor:'next', observed_at:timestamp})
globalThis.fetch = async () => Response.json(logPage([diagnostic]))
assert.deepEqual((await requestApi(diagnosticPath, 'demo', clear)).items[0].diagnostics, [diagnostic])
for (const entries of [[], [{...diagnostic, outcome:['retry']}], [{...diagnostic, category:'tool'}], [{...diagnostic, http_status:1}],
                       [{...diagnostic, timestamp:'invalid'}], [{...diagnostic, outcome:'unknown'}]]) {
  globalThis.fetch = async () => Response.json(logPage(entries))
  await assert.rejects(requestApi(diagnosticPath, 'demo', clear), /响应异常/)
}
for (const diagnostic_counts of [undefined, {unknown: 2}, {storage: -1}]) {
  globalThis.fetch = async () => Response.json({items: [{...run, diagnostic_counts}], next_cursor:null})
  await assert.rejects(requestApi(runPath, 'demo', clear), /响应异常/)
}
const previousSession = new AbortController()
globalThis.fetch = async () => {
  previousSession.abort()
  return Response.json({message:'旧会话的拒绝响应'}, {status:401})
}
await assert.rejects(requestApi('/documents', 'demo', clear, 'GET', undefined, previousSession.signal), {name:'AbortError'})
assert.equal(cleared, 1)
for (const data of [{}, { items: [null] }, { items: [1] }, [], null]) {
  globalThis.fetch = async () => new Response(JSON.stringify(data), { status: 200 })
  await assert.rejects(requestApi('/documents', 'demo', clear), /响应异常/)
}
globalThis.fetch = async () => { throw new Error('private transport detail') }
await assert.rejects(requestApi('/documents', 'demo', clear), /暂时无法连接工作台/)
assert.equal(cleared, 1)
"""
    source = source.replace("MODULE", json.dumps(module))
    result = subprocess.run(
        [executable, "--experimental-strip-types", "--input-type=module"],
        input=source,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_markdown_report_rendering_and_xss_safety():
    """验证调研报告 Markdown 渲染器支持标题目录、表格、提示块与 XSS 防护。"""
    executable = _node()
    module = (PROJECT / "web/src/shared/markdown.ts").as_uri()
    source = """
import assert from 'node:assert/strict'
import { renderMarkdownReport } from MODULE

const sample = `# 无线充电器调研报告

## 核心结论速览
主力零售价格带集中在 **69-129 元**，建议优先切入磁吸桌面款。

| 渠道 | 主流售价 | 起订量 |
| --- | :---: | ---: |
| 1688 源头厂 | 28.5 元 | 50 |
| 全网零售 | 89 元 | 1 |

> ⚠️ 数据缺口与风险提示：暂无线下商超进货折扣样本，参考 [行业报告](https://example.com/report) 与 [危险链接](javascript:alert(1))。

<script>alert('xss')</script>
`

const res = renderMarkdownReport(sample, 'test-sec')
assert.equal(res.headings.length, 2)
assert.equal(res.headings[0].id, 'test-sec-0')
assert.equal(res.headings[1].text, '核心结论速览')
assert.ok(res.html.includes('<h1 id="test-sec-0"'))
assert.ok(res.html.includes('<h2 id="test-sec-1"'))
assert.ok(res.html.includes('<strong>69-129 元</strong>'))
assert.ok(res.html.includes('<table class="md-table">'))
assert.ok(res.html.includes('text-align:center'))
assert.ok(res.html.includes('text-align:right'))
assert.ok(res.html.includes('md-callout--warn'))
assert.ok(res.html.includes('href="https://example.com/report"'))
assert.ok(!res.html.includes('javascript:'))
assert.ok(!res.html.includes('<script>'))
assert.ok(res.html.includes('&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;'))
"""
    source = source.replace("MODULE", json.dumps(module))
    result = subprocess.run(
        [executable, "--experimental-strip-types", "--input-type=module"],
        input=source,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_trace_navigation_and_retry_analysis():
    """验证成员的轨迹入口、强制改密限制及成功执行中的异常子调用定位。"""
    source = """
import assert from 'node:assert/strict'
import { workspaceNavigation } from './web/src/app/workspaceNavigation.ts'
import { analysisRows, buildWaterfall, runDuration, spanFields, spanSecondaryName } from './web/src/features/observability/traceWaterfall.ts'

const capabilities = { system: true, permissions: true, review: true, write: true }
function pages(user) {
  return workspaceNavigation(user, capabilities, 0, 0)
    .flatMap(group => group.items.map(item => item.page))
}
assert.ok(pages({ role_level: 4 }).includes('轨迹中心'))
assert.ok(pages({ role_level: 3, is_boss: true }).includes('轨迹中心'))
const memberCapabilities = { system: false, permissions: false, review: false, write: false }
const memberNavigation = workspaceNavigation({ role_level: 1 }, memberCapabilities, 0, 0)
assert.ok(memberNavigation.some(group => group.items.some(item => item.page === '轨迹中心')))
assert.deepEqual(pages(null), [])
assert.deepEqual(pages({ role_level: 4, must_change: true }), ['个人中心'])

const started = '2026-01-01T08:00:00Z'
const ended = '2026-01-01T08:00:01Z'
const run = { started_at: started, ended_at: ended, status: 'ok' }
const root = { span_id: 'root', parent_span_id: null, status: 'ok',
  started_at: started, ended_at: ended, duration_ms: 1000 }
const failed = { ...root, span_id: 'failed', parent_span_id: 'root', status: 'error',
  ended_at: '2026-01-01T08:00:00.300Z', duration_ms: 300 }
const recovered = { ...root, span_id: 'recovered', parent_span_id: 'root',
  started_at: failed.ended_at, duration_ms: 700 }
const interrupted = { ...root, span_id: 'interrupted', parent_span_id: 'root',
  status: 'interrupted', ended_at: null, duration_ms: null }
const { rows } = buildWaterfall(run, [root, failed, interrupted, recovered], new Set(), Date.parse(ended))
assert.deepEqual(analysisRows(rows, 'latency').map(row => row.span.span_id), ['recovered', 'failed'])
assert.deepEqual(analysisRows(rows, 'issues').map(row => row.span.span_id), ['failed', 'interrupted'])
const observed = Date.parse(ended) + 1000
const flat = buildWaterfall({ ...run, status: 'running', ended_at: null }, [failed, recovered], new Set(), observed, true)
assert.equal(flat.total, 2000)
assert.ok(flat.rows.every(row => !row.hasChildren && row.depth === 0))
assert.equal(flat.rows[0].span.parent_span_id, 'root')
const llm = { kind: 'LLM', attributes: { 'llm.model_name': 'demo-2', 'llm.endpoint_id': 'secondary',
  'llm.token_count.prompt': 0, 'llm.token_count.completion': 3, 'llm.token_count.total': 3 } }
assert.equal(spanSecondaryName(llm), 'demo-2')
assert.equal(spanSecondaryName({ ...llm, display_name: 'demo-2' }), '')
assert.deepEqual(spanFields(llm).map(({ value }) => value), ['demo-2', 'secondary', 0, 3, 3])
for (const [kind, key, value] of [
  ['TOOL', 'tool.name', 'search'], ['RETRIEVER', 'retrieval.result_count', 0], ['AGENT', 'agent.name', 'research'],
  ['EMBEDDING', 'embedding.model_name', 'embed'], ['RERANKER', 'reranker.model_name', 'rank'],
]) {
  const fields = spanFields({ kind, attributes: { [key]: value } })
  assert.equal(fields.length, 1)
  assert.equal(fields[0].value, value)
}
assert.equal(runDuration({ ...run, status: 'interrupted', ended_at: null }, Date.parse(ended)), null)
"""
    result = subprocess.run(
        [_node(), "--experimental-strip-types", "--input-type=module"],
        input=source,
        cwd=PROJECT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_evaluation_center_contracts_and_baseline_scope():
    """通过实际请求函数检验评测详情标识、回放缺测、受控轨迹链接和基线范围。"""
    source = """
import assert from 'node:assert/strict'
import { requestApi } from './web/src/app/workspaceApi.ts'
import { workspaceNavigation } from './web/src/app/workspaceNavigation.ts'
import { dashboardHeadline, formatPassRate, formatPointDelta, trendWindowItems } from './web/src/features/observability/evaluationDashboard.ts'

const pages = workspaceNavigation({id:'member'}, {}, 0, 0).flatMap(group => group.items)
assert.ok(pages.find(item => item.page === '测评启动'))
assert.ok(pages.find(item => item.page === '测评结果'))
assert.deepEqual(workspaceNavigation({must_change:true}, {}, 0, 0)
  .flatMap(group => group.items.map(item => item.page)), ['个人中心'])
const run = {run_id:'test-a', mode:'live',dataset_sha256:'1'.repeat(64),judges_sha256:'2'.repeat(64),
  git_sha:null,transcript_sha256:null,counterexamples_sha256:null,model_config_sha256:null}
assert.equal(formatPassRate(0.8), '80.0%')
assert.equal(formatPassRate(null), '—')
assert.equal(formatPointDelta(-0.1), '-10.0pp')
assert.equal(formatPointDelta(null), '—')
const trendItems = [
  {run_id:'a',created_at:'2026-01-01T00:00:00Z',mode:'live',scope:'full',dataset_version:'v1',
   algorithm_version:null,gate_passed:true,pass_rate:0.8,mean_score:null,latency_p50_ms:null,
   latency_p95_ms:null,total_tokens:null,is_baseline:false,comparable:true,pass_rate_delta:null,summary:null},
  {run_id:'b',created_at:'2026-01-02T00:00:00Z',mode:'live',scope:'full',dataset_version:'v1',
   algorithm_version:null,gate_passed:false,pass_rate:0.7,mean_score:null,latency_p50_ms:null,
   latency_p95_ms:null,total_tokens:null,is_baseline:false,comparable:true,pass_rate_delta:-0.1,summary:null},
]
assert.equal(trendWindowItems(trendItems, 1).length, 1)
assert.equal(trendWindowItems(trendItems, 1)[0].run_id, 'b')
assert.equal(dashboardHeadline(null).tone, 'neutral')
assert.equal(dashboardHeadline(trendItems[1]).tone, 'danger')
assert.equal(dashboardHeadline(trendItems[0]).tone, 'success')
assert.equal(dashboardHeadline({...trendItems[0], pass_rate_delta:-0.2}).tone, 'warning')
const item = {case_id:'SYN-X', status:'unassessable',score:null}
const path = '/evaluations/runs/' + encodeURIComponent(run.run_id)
async function load(resource, data) {
  globalThis.fetch = async url => {
    assert.equal(url,'/api' + resource)
    return Response.json(data)
  }
  return requestApi(resource,'demo',() => {})
}
assert.deepEqual((await load('/evaluations/runs?owner_id=all',{items:[run],next_cursor:'next'})).items,[run])
await assert.rejects(load('/evaluations/runs', {items:[run]}), /评测记录响应异常/)
await assert.rejects(load('/evaluations/runs', {items:[{...run,transcript_sha256:123}],next_cursor:null}), /评测记录响应异常/)
const metrics = { task_completion: 0.75, measured_prompt_tokens: 120 }
const detail = {run,metrics,comparison:null}
assert.equal((await load(path, detail)).comparison,null)
await assert.rejects(load(path, {...detail,run:{...run,run_id:'other'}}), /评测记录响应异常/)
for (const invalidMetrics of [null, [], 'invalid']) {
  await assert.rejects(load(path, {...detail,metrics:invalidMetrics}), /评测记录响应异常/)
}
const profile = {
  profile_id:'p1', eval_kind:'agent', version_no:1, version_tag:'v1', digest:'d',
  prompt_sha256:'s', notes:'', created_by:'u', created_by_name:'公司老板', created_by_username:'owner',
  created_at:'2026-01-01T00:00:00Z',
  tech_stack:{}, retrieval_params:{}, prompt_snapshots:{},
}
assert.deepEqual((await load('/evaluations/profiles', {items:[profile]})).items, [profile])
await assert.rejects(load('/evaluations/profiles', {}), /评测记录响应异常/)
await assert.rejects(load('/evaluations/profiles', {items:[{...profile, created_by_name:123}]}), /评测记录响应异常/)
const baseline = {
  baseline_id:'b1', eval_kind:'agent', dataset_id:'ds1', dataset_version:'v1',
  scope:'full', mode:'live', run_id:'test-a', note:'ok', created_by:'u',
  created_by_name:'系统管理员', created_by_username:'admin',
  created_at:'2026-01-01T00:00:00Z', active:true,
}
assert.deepEqual((await load('/evaluations/baselines', {items:[baseline]})).items, [baseline])
await assert.rejects(load('/evaluations/baselines', {items:[{...baseline,mode:'synthetic_trace_regrade'}]}), /评测记录响应异常/)
const audit = {
  audit_id:'a1', tenant_id:'t1', actor_id:'u1', actor_name:'运营组长', actor_username:'leader',
  action:'set_baseline', target_id:'test-a', summary:{}, created_at:'2026-01-01T00:00:00Z',
}
assert.deepEqual((await load('/evaluations/audit-logs', {items:[audit], next_cursor:null})).items, [audit])
await assert.rejects(load('/evaluations/audit-logs', {items:[audit]}), /评测记录响应异常/)
await assert.rejects(load('/evaluations/audit-logs', {items:[{...audit, actor_name:99}], next_cursor:null}), /评测记录响应异常/)
const job = {job_id:'j1', state:'running', stage:'run', progress:20, error:'', created_at:'2026-01-01T00:00:00Z', result:null}
assert.equal((await load('/evaluations/jobs/j1', job)).state, 'running')
await assert.rejects(load('/evaluations/jobs/j1', {...job, state:'legacy'}), /评测记录响应异常/)
const dataset = {dataset_id:'ds1', name:'核心集', version:'v1', status:'frozen', case_count:10, metadata:{}}
globalThis.document = { cookie: 'ecom_csrf_demo=csrf-token' }
globalThis.fetch = async () => Response.json(dataset)
assert.equal((await requestApi('/evaluations/datasets/ds1/status', 'demo', () => {}, 'PATCH', {status:'frozen'})).status, 'frozen')
globalThis.fetch = async () => Response.json({...dataset, status:'unknown'})
await assert.rejects(requestApi('/evaluations/datasets/ds1/status', 'demo', () => {}, 'PATCH', {status:'frozen'}), /评测记录响应异常/)
const diff = {base_dataset_id:'ds0', target_dataset_id:'ds1', added:[], removed:[], modified:[], unchanged_count:5}
assert.equal((await load('/evaluations/datasets/diff?base_dataset_id=ds0&target_dataset_id=ds1', diff)).unchanged_count, 5)
await assert.rejects(load('/evaluations/datasets/diff?base_dataset_id=ds0&target_dataset_id=ds1', {added:[]}), /评测记录响应异常/)
const matrix = {runs:[{run_id:'test-a'}], cases:[{case_id:'c1', cells:{'test-a':{status:'passed', score:1}}}]}
assert.equal((await load('/evaluations/runs/matrix', matrix)).cases.length, 1)
await assert.rejects(load('/evaluations/runs/matrix', {runs:[]}), /评测记录响应异常/)
const bucket = {key:'retrieval', total:2, passed:1, failed:1, unassessable:0}
const facets = {run_id:'test-a', total_cases:2, capability:[bucket], difficulty:[], track:[], error_kind:[]}
assert.equal((await load(path + '/facets', facets)).total_cases, 2)
await assert.rejects(load(path + '/facets', {...facets, run_id:'other'}), /评测记录响应异常/)
await assert.rejects(load('/research/conversations', {}), /资料列表响应异常/)
const details = {case:item,expected:[],observed:null,steps_complete:null,verdicts:[],trace_link:null}
const casePath = path + '/cases/SYN-X'
assert.deepEqual(await load(casePath, details),details)
await assert.rejects(load(path + '/cases', {items:[{...item,score:'1'}],next_cursor:null}), /评测记录响应异常/)
for (const fields of [
  {expected:null}, {observed:[{tool_name:'search_web',parameter_keys:'query'}]},
  {verdicts:[{issues:[null]}]}, {verdicts:[{issues:[{reason:12}]}]},
]) await assert.rejects(load(casePath, {...details,...fields}), /评测记录响应异常/)

await assert.rejects(load(casePath, {...details,case:{...item,case_id:'OTHER'}}), /评测记录响应异常/)
await assert.rejects(load(casePath, {...details,trace_link:{task_id:'task',trace_id:'invalid'}}), /评测记录响应异常/)
await assert.rejects(load(path+'/comparison?baseline_id=test-b',{ changes:{} }), /评测记录响应异常/)
"""
    result = subprocess.run(
        [_node(), "--experimental-strip-types", "--input-type=module"],
        input=source,
        cwd=PROJECT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_research_sse_stream_cursor_and_event_mapping():
    """验证调研 SSE 按事件编号去重、断线游标续读与事件类型映射。"""
    executable = _node()
    module = (PROJECT / "web/src/shared/researchStream.ts").as_uri()
    source = """
import assert from 'node:assert/strict'

class FakeEventSource {
  static instances = []
  constructor(url) {
    this.url = url
    this.listeners = new Map()
    this.closed = false
    FakeEventSource.instances.push(this)
  }
  addEventListener(name, handler) {
    this.listeners.set(name, handler)
  }
  close() {
    this.closed = true
  }
  emit(name, data, lastEventId = '') {
    const handler = this.listeners.get(name)
    if (handler) handler({ data: JSON.stringify(data), lastEventId, type: name })
  }
}
globalThis.EventSource = FakeEventSource
const { openResearchThreadStream } = await import(MODULE)
const events = []
const handle = openResearchThreadStream('thread-a', {
  after: 5,
  onEvent: (event) => events.push(event),
})
const source = FakeEventSource.instances[0]
assert.ok(source.url.startsWith('/api/research/threads/thread-a/events?after=5'))
source.emit('stage', { stage: '正在调研', progress: 30, event_id: 6 })
assert.deepEqual(events.map((event) => [event.type, event.eventId]), [['stage', 6]])
source.emit('stage', { stage: '重复事件', progress: 31, event_id: 6 })
assert.equal(events.length, 1)
source.emit('result_delta', { text: '正文', event_id: 7 })
source.emit('result_delta', { text: '', event_id: 8 })
source.emit('delivery', { mission_id: 'mission-1', status: 'blocked', question_id: 'question-1', event_id: 9 })
assert.deepEqual(
  events.slice(1).map((event) => event.type),
  ['result_delta', 'result_delta', 'delivery'],
)
assert.equal(events[2].data.text, '')
assert.equal(handle.cursor(), 9)
source.emit('message', { mission_id: 'mission-1' })
assert.equal(events.length, 4)
source.listeners.get('stage')({ data: 'not-json', lastEventId: '', type: 'stage' })
assert.equal(events.length, 4)
assert.equal(handle.close(), 9)
source.emit('stage', { stage: '关闭后忽略', progress: 99, event_id: 10 })
assert.equal(events.length, 4)
const reopened = openResearchThreadStream('thread-a', {
  after: handle.cursor(),
  onEvent: () => {},
})
assert.ok(FakeEventSource.instances[1].url.endsWith('after=9'))
reopened.close()
let opens = 0
let errors = 0
const connected = openResearchThreadStream('thread-b', {
  onEvent: () => {},
  onOpen: () => {
    opens += 1
  },
  onError: () => {
    errors += 1
  },
})
const second = FakeEventSource.instances[2]
second.onopen()
second.onerror()
second.onerror()
assert.equal(opens, 1)
assert.equal(errors, 1)
connected.close()
"""
    source = source.replace("MODULE", json.dumps(module))
    result = subprocess.run(
        [executable, "--experimental-strip-types", "--input-type=module"],
        input=source,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_user_display_label_masks_internal_user_ids():
    """验证前端统一人员格式化函数对各正式角色、同名去重与内部代号兜底屏蔽。"""
    executable = _node()
    module = (PROJECT / "web/src/shared/labels.ts").as_uri()
    source = """
import assert from 'node:assert/strict'
const { userDisplayLabel } = await import(MODULE)
assert.equal(userDisplayLabel('公司老板', 'owner', 'user_9a563e883fec73fbc602a807'), '公司老板（owner）')
assert.equal(userDisplayLabel('系统管理员', 'admin', 'user_d745b57ecfc5625d545e9cb0'), '系统管理员（admin）')
assert.equal(userDisplayLabel('运营组长', 'leader', 'user_e52950093e4b76e71fecb930'), '运营组长（leader）')
assert.equal(userDisplayLabel('运营员工', 'staff', 'user_8419b90c0b794016e58c13b0'), '运营员工（staff）')
assert.equal(userDisplayLabel('张三', '张三', 'user_1234567890abcdef'), '张三')
assert.equal(userDisplayLabel('公司老板', '', 'user_9a563e883fec73fbc602a807'), '公司老板')
assert.equal(userDisplayLabel('', 'leader', 'user_e52950093e4b76e71fecb930'), 'leader')
assert.equal(userDisplayLabel('', '', 'user_9a563e883fec73fbc602a807'), '已注销成员')
assert.equal(userDisplayLabel('', '', 'system'), 'system')
assert.equal(userDisplayLabel('', '', ''), '—')
"""
    source = source.replace("MODULE", json.dumps(module))
    result = subprocess.run(
        [executable, "--experimental-strip-types", "--input-type=module"],
        input=source,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
