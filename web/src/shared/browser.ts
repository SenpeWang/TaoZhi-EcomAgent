import { ElMessage } from 'element-plus'
import { errorMessage, fetchSameOriginBlob } from './http.ts'

/**
 * 通过临时 <a> 元素触发浏览器下载并释放对象 URL。
 * @param blob - 文件内容。
 * @param filename - 保存文件名。
 */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.append(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

/**
 * 下载同源接口返回的二进制文件并自动触发保存，失败时弹出错误提示。
 * @param url - 含 /api 前缀的同源请求地址。
 * @param filename - 保存文件名。
 * @param statusErrors - 按 HTTP 状态码定制的错误提示。
 * @param fallbackError - 下载失败时的兜底提示。
 */
export async function downloadSameOriginFile(
  url: string,
  filename: string,
  statusErrors: Record<number, string> = {},
  fallbackError = '下载文件失败',
): Promise<void> {
  try {
    const blob = await fetchSameOriginBlob(url, statusErrors, fallbackError)
    saveBlob(blob, filename)
  } catch (cause) {
    ElMessage.error(errorMessage(cause, fallbackError))
  }
}

/**
 * 将文本写入系统剪贴板并弹出结果反馈。
 * @param text - 待复制文本。
 * @param successMessage - 复制成功提示。
 * @param failureMessage - 复制失败提示。
 */
export async function copyText(
  text: string,
  successMessage = '已复制到剪贴板',
  failureMessage = '复制失败',
): Promise<void> {
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success(successMessage)
  } catch {
    ElMessage.warning(failureMessage)
  }
}
