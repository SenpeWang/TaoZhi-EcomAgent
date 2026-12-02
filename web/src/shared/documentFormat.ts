/**
 * 文档原件格式标签与样式映射。
 * mime_type 为当前版本原件的 MIME；未知格式返回“文件”标签。
 */
export interface DocumentFormatTag {
  label: string
  type: 'danger' | 'primary' | 'success' | 'info'
}

const FORMAT_MAP: Record<string, DocumentFormatTag> = {
  'application/pdf': { label: 'PDF', type: 'danger' },
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': {
    label: 'Word',
    type: 'primary',
  },
  'text/markdown': { label: 'Markdown', type: 'success' },
}

/**
 * 根据 MIME 返回原件格式标签。
 * @param mime - 文档当前版本 MIME 类型。
 * @returns 显示标签与 Element Plus 标签颜色。
 */
export function documentFormat(mime?: string | null): DocumentFormatTag {
  return (mime && FORMAT_MAP[mime]) || { label: '文件', type: 'info' }
}
