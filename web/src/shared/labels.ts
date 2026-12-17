/**
 * 将数字密级转为企业标准化中文标签。
 * @param level - 密级编号（1 公开 / 2 内部 / 3 机密）。
 * @returns 企业密级文案。
 */
export function levelText(level?: number): string {
  if (level === 1) return '公开 (L1)'
  if (level === 2) return '内部 (L2)'
  if (level === 3) return '机密 (L3)'
  return '待定'
}

/**
 * 将英文状态编码转为企业规范中文状态名称。
 * @param state - 服务端状态编码。
 * @returns 中文状态文本。
 */
export function stateText(state?: string): string {
  if (!state) return '未知'
  const labels: Record<string, string> = {
    draft: '草稿',
    parsing: '解析中',
    review: '待审核',
    published: '已发布',
    queued: '排队中',
    running: '进行中',
    completed: '已完成',
    failed: '失败',
    cancelled: '已取消',
    rejected: '已驳回',
    approved: '已通过',
    pending: '待审批',
    partial_or_failed: '执行异常',
  }
  return labels[state] || state
}

/**
 * 映射任务或文档状态的 Element Plus 标签色彩。
 * @param state - 服务端状态编码。
 * @returns 标签样式类型。
 */
export function stateTag(state: string): 'primary' | 'success' | 'warning' | 'danger' | 'info' {
  if (['published', 'completed', 'approved'].includes(state)) return 'success'
  if (['review', 'pending', 'running'].includes(state)) return 'warning'
  if (['failed', 'rejected', 'partial_or_failed'].includes(state)) return 'danger'
  return 'info'
}

const traceClock = new Intl.DateTimeFormat('zh-CN', {
  dateStyle: 'short',
  timeStyle: 'medium',
  hour12: false,
})

const preciseClock = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  fractionalSecondDigits: 3,
  hour12: false,
})

/**
 * 显示毫秒级本地时间以定位同一步骤中的多次失败。
 * @param timestamp - 已通过接口边界校验的时间戳。
 * @returns 包含日期的诊断时间。
 */
export function preciseTraceTime(timestamp: string): string {
  return preciseClock.format(new Date(timestamp))
}

/**
 * 将执行记录的时间戳显示为浏览器本地时间。
 * @param value - 服务端时间戳。
 * @returns 时间文本或空值占位。
 */
export function traceTime(value?: string | null): string {
  if (!value) return '—'
  const time = new Date(value)
  return Number.isNaN(time.getTime()) ? '—' : traceClock.format(time)
}

/**
 * 根据任务类别显示入口名称，问答流程同时承载知识与经营提问。
 * @param kind - 任务类别。
 * @returns 入口中文名称。
 */
export function traceKind(kind: string): string {
  return kind === 'research' ? '选品调研' : '知识与经营问答'
}

/**
 * 清洗阶段文本中的机器前缀，仅保留正式可读的执行轨迹说明。
 * @param raw - 原始阶段描述。
 * @returns 格式化后的轨迹说明。
 */
export function formatStage(raw?: string | null): string {
  const txt = (raw || '').trim()
  if (!txt) return '等待处理'
  return txt.replace(/^(\[[a-zA-Z0-9_]+\]\s*)+/, '').trim() || txt
}

const roleLabels: Record<string, string> = {
  employee: '普通员工',
  leader: '部门主管',
  boss: '企业负责人',
  admin: '系统管理员',
}

/**
 * 显示企业岗位的中文称谓。
 * @param role - 岗位代码。
 * @returns 对应的中文岗位名称。
 */
export function roleName(role: string): string {
  return roleLabels[role] ?? role
}

/**
 * 映射文档或审批状态的圆点标签视觉类名。
 * @param state - 状态编码。
 * @returns 样式类名。
 */
export function statePillClass(state: string): string {
  if (state === 'published' || state === 'approved') return 'status-active'
  if (state === 'review' || state === 'pending') return 'status-pending'
  return 'status-disabled'
}

/**
 * 将时间戳格式化为紧凑的本地月-日 时:分（MM-DD HH:mm）。
 * @param value - 服务端 ISO 时间戳。
 * @param fallback - 缺失或无效时的占位文案。
 * @returns 紧凑时间文本。
 */
export function compactTime(value?: string | null, fallback = '—'): string {
  if (!value) return fallback
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return fallback
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  const hour = String(date.getHours()).padStart(2, '0')
  const minute = String(date.getMinutes()).padStart(2, '0')
  return `${month}-${day} ${hour}:${minute}`
}

/**
 * 缩短较长编号用于界面展示；传入 tail 时保留首尾片段。
 * @param value - 原始编号。
 * @param head - 保留前缀长度。
 * @param tail - 可选保留后缀长度。
 * @returns 截断后的编号或占位符。
 */
export function shortId(value?: string | null, head = 12, tail = 0): string {
  if (!value) return '—'
  if (tail > 0) {
    return value.length > head + tail + 1 ? `${value.slice(0, head)}…${value.slice(-tail)}` : value
  }
  return value.length > head + 2 ? `${value.slice(0, head)}…` : value
}

interface RoleIdentity {
  display_name?: string
  username?: string
  is_boss?: boolean
  is_leader?: boolean
  system_admin?: boolean
  role_level?: number
}

/**
 * 提取用户头像的单字大写缩写。
 * @param identity - 含显示名或登录名的用户对象。
 * @returns 大写头像首字。
 */
export function userInitial(identity?: RoleIdentity | null): string {
  const raw = (identity?.display_name || identity?.username || 'U').trim()
  return raw ? raw.slice(0, 1).toUpperCase() : 'U'
}

/**
 * 计算用户头像与身份徽章的语义配色类名。
 * @param identity - 含岗位标记与角色层级的用户对象。
 * @returns 配色样式类名。
 */
export function userTone(identity?: RoleIdentity | null): string {
  if (identity?.is_boss) return 'tone-exec'
  if (identity?.is_leader) return 'tone-lead'
  if (identity?.system_admin || (identity?.role_level ?? 0) >= 4) return 'tone-admin'
  return 'tone-member'
}

/**
 * 构建成员列表与顶部栏使用的规范岗位标签集合。
 * @param identity - 含岗位标记与角色层级的用户对象。
 * @returns 标签文案与 Element Plus 标签类型列表。
 */
export function userRoleTags(
  identity: RoleIdentity,
): { text: string; type: 'primary' | 'success' | 'warning' | 'info' }[] {
  const tags: { text: string; type: 'primary' | 'success' | 'warning' | 'info' }[] = []
  if (identity.is_boss) tags.push({ text: '企业负责人', type: 'primary' })
  else if (identity.is_leader) tags.push({ text: '部门主管', type: 'success' })
  else tags.push({ text: '普通员工', type: 'info' })
  if (identity.system_admin || (identity.role_level ?? 0) >= 4) {
    tags.push({ text: '系统管理员', type: 'warning' })
  }
  return tags
}

/**
 * 将用户的岗位标签拼接为单行摘要文本。
 * @param identity - 含岗位标记与角色层级的用户对象。
 * @returns 以顿点分隔的角色摘要。
 */
export function userRoleSummary(identity: RoleIdentity): string {
  return userRoleTags(identity)
    .map((item) => item.text)
    .join(' · ')
}

/**
 * 将角色代码映射为登录快捷账号徽章的中文岗位名称。
 * @param role - 服务端返回的角色编码串。
 * @returns 中文岗位名称。
 */
export function roleBadgeLabel(role: string): string {
  if (role.includes('boss')) return '企业负责人'
  if (role.includes('leader')) return '部门主管'
  if (role.includes('admin')) return '系统管理员'
  return '普通员工'
}

/**
 * 将角色代码映射为登录快捷账号徽章的配色样式类名。
 * @param role - 服务端返回的角色编码串。
 * @returns 配色样式类名。
 */
export function roleBadgeTone(role: string): string {
  if (role.includes('boss')) return 'tone-exec'
  if (role.includes('leader')) return 'tone-lead'
  if (role.includes('admin')) return 'tone-admin'
  return 'tone-member'
}

/**
 * 将组织节点编号解析为可读部门名称。
 * @param organizations - 组织架构节点列表。
 * @param nodeId - 目标组织节点编号。
 * @returns 部门名称，未命中时回退编号或占位符。
 */
export function orgNodeName(
  organizations: readonly { id: string; name: string }[],
  nodeId?: string | null,
): string {
  if (!nodeId) return '—'
  return organizations.find((organization) => organization.id === nodeId)?.name || nodeId
}

/**
 * 将用户显示名、登录名与可选回退标识格式化为可读人员名称，屏蔽内部 user_<hex> 代号。
 * @param displayName - 用户角色/展示名称。
 * @param username - 用户登录账号。
 * @param fallback - 缺少姓名与登录名时的回退标识。
 * @returns 面向界面展示的可读人员名称。
 */
export function userDisplayLabel(
  displayName?: string | null,
  username?: string | null,
  fallback?: string | null,
): string {
  const name = (displayName || '').trim()
  const handle = (username || '').trim()
  if (name && handle && name !== handle) return `${name}（${handle}）`
  if (name) return name
  if (handle) return handle
  const fb = (fallback || '').trim()
  if (!fb) return '—'
  if (/^user_[0-9a-f]{12,}$/i.test(fb)) return '已注销成员'
  return fb
}
