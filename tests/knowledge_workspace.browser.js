const makeTask = (id, question, result, state = 'completed') => ({
  id, question, result, state, kind: 'ask', owner_id: 'reader', restricted: false,
  can_review: false, can_cancel: false, input_level: 1, stage: '', progress: 0,
  created_at: '2026-01-10T08:00:00Z',
})
const cited = (id, title, used) => ({
  chunk_id: id, document_id: id, title, quote: title, page: 1, version: 2, cited: used,
})
const internal = {answer_basis: 'internal_evidence', answer: '测试已核验正文 [2]，补充说明 [1]。', citations: [
  cited('c1', '测试依据文件甲', true), cited('c2', '测试依据文件乙', true), cited('c3', '测试相关文件', false),
]}
const sources = [
  {title: 'USB-IF 原文', url: 'https://www.usb.org/usb-charger-pd'},
  {title: '无效链接不应显示', url: 'data:text/plain,not-a-source'},
]
const tasks = [
  makeTask('internal', '合成内部问题', internal),
  makeTask('excerpt', '合成原文问题', {answer_basis: 'source_excerpt', answer: '可人工核实的摘录', missing: ['合成缺口']}),
  makeTask('public', '合成通用问题', {answer_basis: 'public_reference', answer: '通用释义', public_sources: sources}),
  makeTask('gap', '合成待补资料问题', {answer_basis: 'insufficient_evidence', answer: '请补充依据', guidance: '请确认政策版本'}),
  makeTask('review', '合成待审问题', {answer: '不得展示的审核草稿'}, 'review'),
  {...makeTask('restricted', '不得展示的受限题名', internal), restricted: true},
  {...makeTask('other', '其他人的合成提问', null), owner_id: 'other'},
  makeTask('running', '合成流式问题', null, 'running'),
]
const user = {
  id: 'reader', username: 'reader', display_name: '合成员工', role_level: 1, roles: ['员工'],
  memberships: [], is_boss: false, is_leader: false, must_change: false,
  capabilities: {system: false, write: false, review: false, permissions: false},
}
let selectedStream
let submitted
let releaseOldDetail
let delayInternal = false
window.EventSource = class extends EventTarget {
  constructor() { super(); selectedStream = this }
  close() { this.closed = true }
}
const originalFetch = window.fetch.bind(window)
window.fetch = async (url, init = {}) => {
  if (typeof url !== 'string' || !url.startsWith('/api/')) return originalFetch(url, init)
  if (url === '/api/auth/me') return Response.json(user)
  if (url === '/api/info') return Response.json({mode: 'test', name: '合成工作区', tenant_code: 'test'})
  if (url === '/api/dashboard') return Response.json({teams: [], documents: 0, tasks: tasks.length, review: 0, completed: 4})
  if (url === '/api/tasks' && init.method === 'POST') {
    submitted = JSON.parse(init.body)
    if (submitted.question.includes('补充渠道')) {
      tasks.push(makeTask('followup', submitted.question, {answer_basis: 'insufficient_evidence', answer: '新增条件已提交'}))
      return Response.json({id: 'followup'}, {status: 201})
    }
    if (submitted.question.includes('追问线上渠道')) {
      tasks.push({...makeTask('conv_turn_2', submitted.question, internal), conversation_id: submitted.conversation_id})
      return Response.json({id: 'conv_turn_2'}, {status: 201})
    }
    return Response.json({id: 'running'}, {status: 201})
  }
  if (url === '/api/tasks') return Response.json({items: tasks})
  if (url.endsWith('/thread') && url.startsWith('/api/tasks/')) {
    const id = url.slice('/api/tasks/'.length, -'/thread'.length)
    if (id === 'conv_turn_2') {
      return Response.json({items: [tasks.find(t => t.id === 'internal'), tasks.find(t => t.id === 'conv_turn_2')].filter(Boolean)})
    }
    const single = tasks.find(task => task.id === id)
    return Response.json({items: single ? [single] : []})
  }
  if (url.endsWith('/feedback') && url.startsWith('/api/tasks/') && init.method === 'POST') {
    const id = url.slice('/api/tasks/'.length, -'/feedback'.length)
    const body = JSON.parse(init.body)
    const target = tasks.find(t => t.id === id)
    const saved = {id: 'fb_' + id, job_id: id, rating: body.rating, reason: body.reason || '', comment: body.comment || ''}
    if (target) target.feedback = saved
    return Response.json(saved)
  }
  if (url.startsWith('/api/tasks/')) {
    if (url === '/api/tasks/internal' && delayInternal) await new Promise(resolve => { releaseOldDetail = resolve })
    return Response.json(tasks.find(task => url.endsWith('/' + task.id)))
  }
  return Response.json({items: []})
}

const button = (label) => [...document.querySelectorAll('button')].find(b => b.textContent.trim() === label)
const main = () => document.querySelector('.knowledge-main')
const visible = (text) => main()?.textContent.includes(text)
const assert = (ok, message) => { if (!ok) throw new Error(message) }
function enterText(control, value) {
  control.value = value
  control.dispatchEvent(new Event('input', {bubbles: true}))
}
async function until(predicate, message) {
  for (let attempt = 0; attempt < 80; attempt++) {
    const value = predicate()
    if (value) return value
    await new Promise(resolve => setTimeout(resolve, 20))
  }
  throw new Error(message)
}
function openHistory(title) {
  const item = [...document.querySelectorAll('.knowledge-history-list button')].find(b => b.textContent.includes(title))
  assert(item, '找不到历史条目 ' + title)
  item.click()
}
async function selectQuestion(title, expected) {
  openHistory(title)
  await until(() => visible(expected), '没有打开 ' + title)
}

async function exerciseWorkspace() {
  const enter = await until(() => button('发起知识问答'), '主页问答入口不可用')
  enter.click()
  await until(() => main() && button('提交提问') && document.querySelector('.knowledge-history-list'), '提问区未加载')
  const history = document.querySelector('.knowledge-history-list')
  assert(!history.textContent.includes('其他人的合成提问') && !history.textContent.includes('不得展示的受限题名'), '历史范围错误')
  const form = document.querySelector('.knowledge-form')
  button('什么是 USB PD？').click()
  form.querySelector('input[type=radio][value=false]').click()
  const external = form.querySelector('input[type=checkbox]')
  assert(external.checked, '员工默认外部处理选项不正确')
  await until(() => !button('提交提问').disabled, '提问按钮不可用')
  button('提交提问').click()
  await until(() => submitted && selectedStream, '提问未提交或未开启任务流')
  assert(submitted.question === '什么是 USB PD？' && !submitted.allow_public_reference && submitted.allow_external,
         '公开来源与外部处理授权没有独立提交')
  assert(submitted.conversation_id === '', '独立首轮提问不得提前绑定旧会话')
  selectedStream.dispatchEvent(new MessageEvent('result_delta', {data: JSON.stringify({id: 1, run_version: 1, text: '合成的流式段落'})}))
  await until(() => visible('合成的流式段落'), '流式段落未显示')
  await selectQuestion('合成内部问题', '内部资料答复')
  assert(selectedStream.closed && !visible('合成的流式段落'), '切换后仍显示上个任务的草稿')
  const groups = [...main().querySelectorAll('.knowledge-sources')]
  assert(groups.some(g => g.textContent.includes('答复引用') && g.textContent.includes('[2] 测试依据文件乙') && g.textContent.includes('[1] 测试依据文件甲') && !g.textContent.includes('测试相关文件')), '正文引用编号错误')
  assert(groups.some(g => g.textContent.includes('相关资料') && g.textContent.includes('[3] 测试相关文件')), '候选文件未区分')
  main().querySelector('button[aria-label="展开引用 2"]').click()
  assert(main().querySelector('details[data-citation="2"]').open &&
         !main().querySelector('details[data-citation="3"]').open, '正文编号未展开对应原文')
  main().querySelector('button[aria-label="展开引用 1"]').click()
  assert(main().querySelector('details[data-citation="1"]').open, '行内首角标未展开对应原文')

  const followupInput = main().querySelector('.knowledge-followup input')
  assert(followupInput, '已完成问答未显示多轮追问输入框')
  enterText(followupInput, '追问线上渠道支持吗？')
  await until(() => !button('继续追问').disabled, '追问按钮不可用')
  button('继续追问').click()
  await until(() => submitted.question === '追问线上渠道支持吗？', '未发送多轮追问')
  assert(submitted.conversation_id === 'internal', '多轮追问未携带原任务会话标识')
  await until(() => visible('共 2 轮对话') && visible('第 1 轮') && visible('第 2 轮'), '未渲染连续多轮对话时间线')
  const helpfulBtn = main().querySelector('.knowledge-turn.is-active .knowledge-feedback button')
  assert(helpfulBtn && helpfulBtn.textContent.includes('有帮助'), '当前问答未展示满意反馈按钮')
  helpfulBtn.click()
  await until(() => visible('已标记：有帮助'), '提交答案反馈后未更新状态')

  await selectQuestion('合成原文问题', '授权原文摘录')
  assert(button('补充条件再问'), '有待核实事项的原文不能补问')
  await selectQuestion('合成通用问题', '官方公开参考')
  const links = [...main().querySelectorAll('.knowledge-sources a')]
  assert(links.length === 1 && links[0].href === sources[0].url && links[0].rel.includes('noopener'), '公开出处链接异常')
  await selectQuestion('合成待补资料问题', '依据不足')
  assert(visible('请确认政策版本') && button('查看知识文档'), '缺少补充资料指引')
  button('补充条件再问').click()
  const retry = await until(() => button('提交为新任务'), '未回到补充条件编辑框')
  const edit = retry.closest('form')
  const question = edit.querySelector('textarea')
  assert(question.value === '合成待补资料问题', '未回填原问题')
  assert(edit.querySelector('input[type=radio][value=false]').checked && !edit.querySelector('input[type=checkbox]').checked,
         '新任务应仅用内部资料并关闭外部处理')
  enterText(question, question.value + '，补充渠道为线下门店')
  retry.click()
  await until(() => visible('新增条件已提交'), '未展示补问的新任务')
  assert(submitted.question === '合成待补资料问题，补充渠道为线下门店' && !submitted.allow_public_reference && !submitted.allow_external,
         '补充条件或来源选择未提交')
  assert(!submitted.conversation_id, '独立补充条件任务继承了旧会话')
  delayInternal = true
  openHistory('合成内部问题')
  await until(() => releaseOldDetail, '未发起旧任务的详情请求')
  await selectQuestion('合成待审问题', '等待负责人审核')
  releaseOldDetail()
  await new Promise(resolve => setTimeout(resolve, 40))
  assert(visible('等待负责人审核') && !visible('测试已核验正文'), '迟到的历史详情覆盖了当前任务')
  assert(!visible('不得展示的审核草稿') && !main().querySelector('.knowledge-answer'), '显示了未获授权的审核结果')
  await selectQuestion('受限提问', '当前无权阅读')
  assert(!visible('测试已核验正文') && !visible('不得展示的受限题名') && !button('补充条件再问') && !main().querySelector('.knowledge-followup'), '受限快照仍保留正文、原题、追问或补问入口')
  document.body.dataset.knowledgeTest = 'passed'
}
window.addEventListener('load', () => exerciseWorkspace().catch(error => {
  const failure = document.createElement('pre')
  failure.textContent = String(error)
  document.body.append(failure)
}))
