import { computed, onMounted, onScopeDispose, ref, shallowRef, type ComputedRef } from 'vue'
import type { ApiReader, CursorPage } from './apiTypes'
import { errorMessage as extractErrorMessage } from './http'

/**
 * 通用游标分页的行为选项；默认值保持挂载即读取、读取前清空与通用错误提示。
 */
interface CursorPageOptions<T, R> {
  /** 是否在组件挂载时自动读取第一页。 */
  immediate?: boolean
  /** 是否在每次读取开始时清空当前数据与下一页游标。 */
  clearOnLoad?: boolean
  /** 初始游标值，默认为空串。 */
  initialCursor?: string
  /** 读取失败且异常不是 Error 实例时展示的提示文案。 */
  errorMessage?: string
  /** 是否允许发起读取；返回 false 时跳过请求。 */
  canLoad?: () => boolean
  /** 自定义游标查询参数拼接逻辑。 */
  buildPath?: (base: string, cursor: string) => string
  /** 从接口响应中提取当前页记录与下一页游标。 */
  extract?: (response: R) => { items: T[]; nextCursor: string | null }
  /** 成功读取且未过期时的回调，用于同步响应中的附加元信息。 */
  onSuccess?: (response: R) => void
  /** 读取失败且未过期时的回调。 */
  onError?: () => void
}

/**
 * 拼装默认游标查询参数。
 * @param base - 含基础查询参数的接口路径。
 * @param cursor - 当前游标。
 * @returns 带游标参数的完整接口路径。
 */
function defaultBuildPath(base: string, cursor: string): string {
  if (!cursor) return base
  const separator = base.includes('?') ? '&' : '?'
  return base + separator + 'cursor=' + encodeURIComponent(cursor)
}

/**
 * 从标准游标分页响应提取记录列表与下一页游标。
 * @param response - 服务端返回的分页对象。
 * @returns 记录列表与下一页游标。
 */
function defaultExtract<T>(response: unknown): { items: T[]; nextCursor: string | null } {
  const page = response as CursorPage<T>
  return { items: page.items, nextCursor: page.next_cursor }
}

/**
 * 按游标翻页，同时丢弃筛选变化后迟到的响应。
 * @param api - 已绑定账号的读取接口。
 * @param endpoint - 包含当前筛选条件的页面接口路径。
 * @param options - 挂载读取、清空时机、自定义游标与回调选项。
 * @returns 当前数据、分页位置和读取操作。
 */
export function useCursorPage<T, R = CursorPage<T>>(
  api: ApiReader,
  endpoint: ComputedRef<string>,
  options: CursorPageOptions<T, R> = {},
) {
  const {
    immediate = true,
    clearOnLoad = true,
    initialCursor = '',
    errorMessage = '读取列表失败',
    canLoad,
    buildPath = defaultBuildPath,
    extract,
    onSuccess,
    onError,
  } = options
  const rows = shallowRef<T[]>([])
  const cursors = ref([initialCursor])
  const nextCursor = ref<string | null>(null)
  const busy = ref(false)
  const error = ref('')
  let request = 0

  /**
   * 从当前筛选条件和游标读取一页。
   * @returns 当前请求未被覆盖且成功完成时返回 true。
   */
  async function refresh(): Promise<boolean> {
    if (canLoad && !canLoad()) return false
    const version = ++request
    const cursor = cursors.value.at(-1) ?? initialCursor
    const path = buildPath(endpoint.value, cursor)
    busy.value = true
    error.value = ''
    if (clearOnLoad) {
      rows.value = []
      nextCursor.value = null
    }
    try {
      const result = await api<R>(path)
      if (version !== request) return false
      const extracted = extract ? extract(result) : defaultExtract<T>(result)
      rows.value = extracted.items
      nextCursor.value = extracted.nextCursor
      onSuccess?.(result)
      return true
    } catch (cause) {
      if (version === request) {
        error.value = extractErrorMessage(cause, errorMessage)
        onError?.()
      }
      return false
    } finally {
      if (version === request) busy.value = false
    }
  }

  /**
   * 根据当前游标前后翻页。
   * @param forward - 是否读取下一页。
   * @returns 翻页请求的完成状态。
   */
  function turn(forward: boolean): Promise<boolean> {
    if (busy.value) return Promise.resolve(false)
    if (forward && nextCursor.value) cursors.value.push(nextCursor.value)
    else if (!forward && cursors.value.length > 1) cursors.value.pop()
    else return Promise.resolve(false)
    return refresh()
  }

  /**
   * 返回当前筛选条件的第一页。
   * @returns 第一页读取完成的异步结果。
   */
  function reset(): Promise<boolean> {
    cursors.value = [initialCursor]
    return refresh()
  }

  if (immediate) onMounted(refresh)
  onScopeDispose(() => {
    request++
  })
  return {
    rows,
    nextCursor,
    busy,
    error,
    page: computed(() => cursors.value.length),
    refresh,
    reset,
    turn,
  }
}
