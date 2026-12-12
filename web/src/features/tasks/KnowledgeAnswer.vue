<script setup lang="ts">
import { computed, ref } from 'vue'
import { answerBasisLabel, citationGroups, publicSourceUrl } from './knowledgeAnswers'
import { documentFormat } from '../../shared/documentFormat'
import type { FeedbackPayload, TaskFeedback, TaskResult } from './types'
import MarkdownReport from '../../shared/MarkdownReport.vue'

interface TextSegment {
  text: string
  citation: number
}

interface AnswerBlock {
  text: string
  inlineSegments: TextSegment[] | null
  citations: number[]
}

const props = defineProps<{
  result: TaskResult
  taskId: string
  feedback?: TaskFeedback | null
  canFeedback?: boolean
}>()
const emit = defineEmits<{ openDoc: [id: string]; feedback: [payload: FeedbackPayload] }>()
const groups = computed(() => citationGroups(props.result))
const answerRoot = ref<HTMLElement>()
const feedbackExpanded = ref(false)
const selectedReason = ref('')
const feedbackComment = ref('')
const feedbackReasons = ['缺少资料', '信息过期', '引用不准', '答非所问']

/** 提交有帮助评价或展开未解决原因输入栏。 */
function markHelpful(): void {
  feedbackExpanded.value = false
  emit('feedback', { rating: 'helpful', reason: '', comment: '' })
}

/** 展开未解决反馈细节表单。 */
function startUnhelpful(): void {
  selectedReason.value = props.feedback?.reason || '缺少资料'
  feedbackComment.value = props.feedback?.comment || ''
  feedbackExpanded.value = true
}

/** 提交未解决反馈原因与备注。 */
function submitUnhelpful(): void {
  feedbackExpanded.value = false
  emit('feedback', {
    rating: 'unhelpful',
    reason: selectedReason.value,
    comment: feedbackComment.value.trim(),
  })
}

const markdownBlockOrSyntax = /(^|\n)\s*(?:#{1,6}\s|[-*+]\s|\d+\.\s|\||>|```)|[*_`~[\]]\(/m

/**
 * 解析正文段落中的全部有效引文角标，区分行内角标与块级 Markdown 引用芯片。
 */
const blocks = computed<AnswerBlock[]>(() => {
  const body = props.result.answer || ''
  if (!props.result.citations?.some((source) => source.cited)) {
    return [{ text: body, inlineSegments: null, citations: [] }]
  }
  return body.split(/\n\s*\n/).map((raw) => {
    const validNums: number[] = []
    const seen = new Set<number>()
    for (const match of raw.matchAll(/\[(\d+)\]/g)) {
      const idx = Number(match[1])
      if (props.result.citations?.[idx - 1]?.cited && !seen.has(idx)) {
        seen.add(idx)
        validNums.push(idx)
      }
    }
    const trailingOnly = raw.match(/\s*\[(\d+)\]\s*$/)
    const trailingCitation = Number(trailingOnly?.[1])
    if (
      trailingOnly &&
      validNums.length === 1 &&
      validNums[0] === trailingCitation &&
      raw.indexOf(trailingOnly[0]) === trailingOnly.index
    ) {
      return {
        text: raw.slice(0, trailingOnly.index),
        inlineSegments: null,
        citations: [trailingCitation],
      }
    }
    if (validNums.length > 0 && !markdownBlockOrSyntax.test(raw)) {
      const segments: TextSegment[] = []
      let cursor = 0
      for (const match of raw.matchAll(/\[(\d+)\]/g)) {
        const idx = Number(match[1])
        if (!props.result.citations?.[idx - 1]?.cited) continue
        const pos = match.index ?? 0
        if (pos > cursor) {
          segments.push({ text: raw.slice(cursor, pos), citation: 0 })
        }
        segments.push({ text: match[0], citation: idx })
        cursor = pos + match[0].length
      }
      if (cursor < raw.length) {
        segments.push({ text: raw.slice(cursor), citation: 0 })
      }
      return { text: raw, inlineSegments: segments, citations: [] }
    }
    return { text: raw, inlineSegments: null, citations: validNums }
  })
})

const sources = computed(() =>
  (props.result.public_sources || [])
    .map((source) => ({ title: source.title, url: publicSourceUrl(source.url) }))
    .filter((source) => source.url),
)

/**
 * 打开正文编号对应的引文并将键盘焦点移至其标题。
 * @param number - 正文中的引用编号。
 */
function openCitation(number: number): void {
  const source = answerRoot.value?.querySelector<HTMLDetailsElement>(
    `details[data-citation="${number}"]`,
  )
  if (source) {
    source.open = true
    source.querySelector('summary')?.focus()
  }
}
</script>

<template>
  <section ref="answerRoot" class="knowledge-answer" aria-label="答复与依据">
    <div class="knowledge-answer-heading">
      <h3>
        {{ answerBasisLabel(result.answer_basis) || (result.data ? '经营指标答复' : '问答结果') }}
      </h3>
      <span v-if="result.cache_hit" class="knowledge-meta">复用已核验答复</span>
      <span v-else-if="result.answer_basis === 'general_knowledge'" class="knowledge-meta"
        >与企业知识库无关</span
      >
    </div>
    <p
      v-if="result.answer_basis === 'general_knowledge' && result.guidance"
      class="knowledge-notice"
    >
      {{ result.guidance }}
    </p>
    <template v-for="(block, index) in blocks" :key="index">
      <p v-if="block.inlineSegments" class="knowledge-inline-prose">
        <template v-for="(seg, sIdx) in block.inlineSegments" :key="sIdx">
          <button
            v-if="seg.citation"
            type="button"
            class="knowledge-citation-inline"
            :aria-label="'展开引用 ' + seg.citation"
            @click="openCitation(seg.citation)"
          >
            [{{ seg.citation }}]
          </button>
          <span v-else>{{ seg.text }}</span>
        </template>
      </p>
      <template v-else>
        <MarkdownReport
          v-if="block.text"
          :content="block.text"
          :id-prefix="'answer-' + taskId + '-' + index"
          :show-outline="false"
          compact
        />
        <div v-if="block.citations.length" class="knowledge-citation-row">
          <button
            v-for="cit in block.citations"
            :key="cit"
            type="button"
            class="knowledge-citation-link"
            :aria-label="'展开引用 ' + cit"
            @click="openCitation(cit)"
          >
            [{{ cit }}] 查看引文
          </button>
        </div>
      </template>
    </template>
    <div
      v-if="
        result.missing?.length || (result.guidance && result.answer_basis !== 'general_knowledge')
      "
      class="knowledge-guidance"
    >
      <strong>{{ result.missing?.length ? '待核实事项' : '使用说明' }}</strong>
      <ul v-if="result.missing?.length">
        <li v-for="(item, index) in result.missing" :key="index">{{ item }}</li>
      </ul>
      <p v-if="result.guidance">{{ result.guidance }}</p>
    </div>
    <section v-if="sources.length" class="knowledge-sources" aria-label="公开资料来源">
      <h4>公开资料来源</h4>
      <a
        v-for="source in sources"
        :key="source.url"
        :href="source.url"
        rel="noopener noreferrer"
        target="_blank"
      >
        {{ source.title }} ↗
      </a>
    </section>
    <section v-for="group in groups" :key="group.label" class="knowledge-sources">
      <h4>
        {{ group.label }} <small>{{ group.entries.length }}</small>
      </h4>
      <details
        v-for="{ citation, number } in group.entries"
        :key="citation.chunk_id"
        :data-citation="number"
      >
        <summary>
          <strong>[{{ number }}] {{ citation.title }}</strong>
          <el-tag size="small" :type="documentFormat(citation.mime_type).type">
            {{ documentFormat(citation.mime_type).label }}
          </el-tag>
          <span
            >V{{ citation.version
            }}<template v-if="citation.page"> · 第 {{ citation.page }} 页</template></span
          >
        </summary>
        <blockquote>{{ citation.quote }}</blockquote>
        <el-button link type="primary" @click="emit('openDoc', citation.document_id)"
          >查看原件</el-button
        >
      </details>
    </section>
    <details v-if="result.specialists?.length && !result.cache_hit" class="knowledge-specialists">
      <summary>处理节点</summary>
      <ul>
        <li v-for="expert in result.specialists" :key="expert.name">
          {{ expert.display_name || expert.name }} · {{ expert.count }} 处引用
        </li>
      </ul>
    </details>
    <div v-if="canFeedback" class="knowledge-feedback" aria-label="答复质量反馈">
      <div class="knowledge-feedback-row">
        <span class="knowledge-meta">
          {{
            feedback
              ? feedback.rating === 'helpful'
                ? '已标记：有帮助'
                : `已反馈：没解决${feedback.reason ? '（' + feedback.reason + '）' : ''}`
              : '这份答复是否有帮助？'
          }}
        </span>
        <div class="knowledge-feedback-buttons">
          <el-button
            size="small"
            :type="feedback?.rating === 'helpful' ? 'success' : 'default'"
            plain
            @click="markHelpful"
          >
            有帮助
          </el-button>
          <el-button
            size="small"
            :type="feedback?.rating === 'unhelpful' ? 'warning' : 'default'"
            plain
            @click="startUnhelpful"
          >
            没解决
          </el-button>
        </div>
      </div>
      <div v-if="feedbackExpanded" class="knowledge-feedback-detail">
        <div class="knowledge-feedback-reasons">
          <button
            v-for="item in feedbackReasons"
            :key="item"
            type="button"
            class="feedback-reason-chip"
            :class="{ active: selectedReason === item }"
            @click="selectedReason = item"
          >
            {{ item }}
          </button>
        </div>
        <div class="knowledge-feedback-note">
          <input
            v-model="feedbackComment"
            type="text"
            maxlength="500"
            placeholder="可补充缺少的文档名称或错误之处"
          />
          <el-button size="small" type="primary" @click="submitUnhelpful">提交反馈</el-button>
        </div>
      </div>
    </div>
  </section>
</template>
