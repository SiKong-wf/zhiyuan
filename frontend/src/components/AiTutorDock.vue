<script setup lang="ts">
import { ref, watch, nextTick } from 'vue';
import {
  Sparkles,
  Send,
  X,
  FileText,
  ArrowUpRight,
  ShieldAlert,
  Loader2,
  Plus,
  Zap,
  Quote,
  ChevronDown,
  ChevronUp,
  Search,
  History,
  BookMarked,
  Layers,
  Trash2,
} from 'lucide-vue-next';
import {
  api,
  getAuthHeaders,
  type ChatMode,
  type ChatAction,
  type SourceCitation,
  type RagTrace,
  type ConversationSummary,
  type QuotaSummary,
} from '../api/client';
import { renderChatMarkdown } from '../utils/markdown';

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  rewrittenQuery?: string | null;
  intent?: string;
  selectedText?: string;
  sources?: SourceCitation[];
  trace?: RagTrace | null;
  traceExpanded?: boolean;
  refused?: boolean;
  refusedHasPurchases?: boolean;
  meta?: {
    retrievalMs?: number;
    ttftMs?: number;
    snapshotSource?: string;
    channel?: string;
    cacheHit?: boolean;
    promptCacheHitTokens?: number;
    truncationNotice?: string | null;
  };
  streamStatus?: 'completed' | 'interrupted' | 'failed' | 'cancelled';
  retryPayload?: {
    query: string;
    mode: ChatMode;
    action: ChatAction;
  };
  streaming?: boolean;
}

const props = defineProps<{
  userId: number;
  courseId: number;
  courseTitle: string;
  lessonId: number;
  lessonTitle: string;
  readPercent: number;
  activeHeading: string;
  selectedText: string;
  isCurrentCourseLocked?: boolean;
  showCloseButton?: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'clear-selected-text'): void;
  (e: 'jump-to-citation', source: SourceCitation): void;
  (e: 'jump-to-lesson', courseId: number, lessonId: number): void;
  (e: 'unlock-current-course'): void;
}>();

interface QuickPromptItem {
  label: string;
  tag: string;
  query: string;
  mode: ChatMode;
  action: ChatAction;
}

const QUICK_PROMPTS: QuickPromptItem[] = [
  {
    label: '一键总结本节核心要点与高频考点',
    tag: 'L0 直通',
    query: '请总结本节的核心要点与高频考点',
    mode: 'LESSON_SUMMARY',
    action: 'SUMMARY',
  },
  {
    label: '结合本节内容，面试官最常怎么追问？',
    tag: '面试答法',
    query: '结合本节内容，面试官最常怎么追问？该怎么结构化回答？',
    mode: 'FREE_CHAT',
    action: 'INTERVIEW_QA',
  },
  {
    label: '我之前在本课程记录过哪些相关错题或笔记？',
    tag: '学情联动',
    query: '我之前在本课程记录过哪些相关的笔记或易错点？',
    mode: 'FREE_CHAT',
    action: 'GENERAL',
  },
];

const SELECTION_ACTIONS: { label: string; action: ChatAction; query: string }[] = [
  {
    label: '通俗解释',
    action: 'EXPLAIN_SIMPLE',
    query: '请用通俗易懂的语言结合类比解释这段内容',
  },
  {
    label: '逐行讲代码',
    action: 'CODE_EXPLAIN',
    query: '请逐行拆解这段代码或机制，并指出常见坑点',
  },
  {
    label: '面试怎么答',
    action: 'INTERVIEW_QA',
    query: '结合这段内容，面试官可能会怎么追问？应该如何结构化回答？',
  },
];

const CHANNEL_LABELS: Record<string, string> = {
  L0_CACHE: 'L0 缓存直通',
  L0_DIRECT: 'L0 本节直通',
  L1_SELECTION: 'L1 划词轻量',
  L2_RAG: 'L2 混合检索',
};

const formatChannelLabel = (channel?: string) => (channel ? CHANNEL_LABELS[channel] || channel : '');

const messages = ref<ChatMessage[]>([]);
const conversations = ref<ConversationSummary[]>([]);
const activeConvId = ref<number | null>(null);
const showHistory = ref(false);
const quota = ref<QuotaSummary | null>(null);
const input = ref('');
const loading = ref(false);
const bottomRef = ref<HTMLElement | null>(null);
const inputRef = ref<HTMLTextAreaElement | null>(null);

const loadMeta = async () => {
  try {
    const [convs, q] = await Promise.all([
      api.listConversations(props.userId, props.courseId),
      api.getMyQuota(props.userId),
    ]);
    conversations.value = convs;
    quota.value = q;
  } catch {
    // ignore transient error
  }
};

watch(
  () => [props.userId, props.courseId],
  () => {
    messages.value = [];
    activeConvId.value = null;
    showHistory.value = false;
    loadMeta();
  },
  { immediate: true }
);

watch(
  () => props.selectedText,
  (val) => {
    if (val) nextTick(() => inputRef.value?.focus());
  }
);

const scrollToBottom = () => {
  nextTick(() => bottomRef.value?.scrollIntoView({ behavior: 'smooth' }));
};

const openConversation = async (conv: ConversationSummary) => {
  activeConvId.value = conv.id;
  showHistory.value = false;
  if (
    conv.lessonId != null &&
    (conv.lessonId !== props.lessonId || (conv.courseId != null && conv.courseId !== props.courseId))
  ) {
    emit('jump-to-lesson', conv.courseId ?? props.courseId, conv.lessonId);
  }
  const rows = await api.getConversationMessages(props.userId, conv.id);
  messages.value = rows.map((r) => ({
    ...r,
    traceExpanded: false,
    streaming: false,
  }));
  scrollToBottom();
};

const handleDeleteConversation = async (convId: number) => {
  try {
    await api.deleteConversation(props.userId, convId);
    conversations.value = conversations.value.filter((c) => c.id !== convId);
    if (activeConvId.value === convId) {
      activeConvId.value = null;
      messages.value = [];
    }
  } catch {
    // ignore transient error
  }
};

const startNewChat = () => {
  activeConvId.value = null;
  messages.value = [];
  showHistory.value = false;
};

const sendMessage = async (
  overrideText?: string,
  options?: { mode?: ChatMode; action?: ChatAction }
) => {
  const query = (overrideText ?? input.value).trim();
  if (!query || loading.value) return;

  const mode: ChatMode = options?.mode ?? 'FREE_CHAT';
  const action: ChatAction = options?.action ?? 'AUTO';
  const attachedSelection = mode === 'LESSON_SUMMARY' ? '' : props.selectedText.trim();
  if (!overrideText) input.value = '';
  if (attachedSelection) emit('clear-selected-text');

  const userMsg: ChatMessage = {
    id: `u-${Date.now()}`,
    role: 'user',
    content: query,
    selectedText: attachedSelection || undefined,
  };
  const assistantMsg: ChatMessage = {
    id: `a-${Date.now()}`,
    role: 'assistant',
    content: '',
    traceExpanded: false,
    retryPayload: { query, mode, action },
    streaming: true,
  };

  messages.value.push(userMsg, assistantMsg);
  const target = messages.value[messages.value.length - 1];
  scrollToBottom();
  loading.value = true;

  try {
    const response = await fetch('/ai/tutor/chat/stream', {
      method: 'POST',
      headers: getAuthHeaders({
        'Content-Type': 'application/json',
      }),
      body: JSON.stringify({
        mode,
        action,
        query,
        conversationId: activeConvId.value,
        courseId: props.courseId,
        lessonId: props.lessonId,
        selectedText: attachedSelection || undefined,
      }),
    });

    if (response.status === 401) {
      target.refused = true;
      target.content = '身份令牌已失效，请刷新页面后重新登录。';
      target.streaming = false;
      return;
    }

    if (response.status === 429) {
      const errObj = await response.json().catch(() => ({ detail: '触发限流保护，请稍后再试' }));
      target.refused = true;
      target.content = errObj.detail || '触发限流保护，请稍后再试';
      target.streaming = false;
      return;
    }

    if (!response.ok || !response.body) {
      throw new Error(`请求失败 (${response.status})`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split('\n\n');
      buffer = parts.pop() || '';

      for (const rawEvent of parts) {
        const lines = rawEvent.split('\n');
        let eventType = 'message';
        let dataStr = '';
        for (const line of lines) {
          if (line.startsWith('event:')) eventType = line.slice(6).trim();
          else if (line.startsWith('data:')) dataStr += line.slice(5).trim();
        }
        if (!dataStr) continue;
        const payload = JSON.parse(dataStr);

        if (eventType === 'meta') {
          if (payload.conversationId) activeConvId.value = payload.conversationId;
          target.rewrittenQuery = payload.rewrittenQuery || null;
          target.intent = payload.intent;
          target.meta = {
            ...target.meta,
            retrievalMs: payload.retrievalMs,
            snapshotSource: payload.snapshotSource,
            channel: payload.channel,
            cacheHit: payload.cacheHit,
            truncationNotice: payload.truncationNotice ?? null,
          };
        } else if (eventType === 'trace') {
          target.trace = payload.trace;
        } else if (eventType === 'sources') {
          target.sources = payload.sources;
        } else if (eventType === 'delta') {
          target.content += payload.content;
        } else if (eventType === 'refused') {
          target.refused = true;
          target.refusedHasPurchases = payload.hasPurchases;
          target.content = payload.message;
          target.streaming = false;
        } else if (eventType === 'error') {
          target.streamStatus = payload.status === 'interrupted' ? 'interrupted' : 'failed';
          target.content += `\n\n> ${payload.message}`;
          target.streaming = false;
        } else if (eventType === 'done') {
          target.streamStatus = 'completed';
          target.streaming = false;
          target.meta = {
            ...target.meta,
            retrievalMs: payload.retrievalMs,
            ttftMs: payload.ttftMs,
            channel: payload.channel ?? target.meta?.channel,
            cacheHit: payload.cacheHit ?? target.meta?.cacheHit,
            promptCacheHitTokens: payload.promptCacheHitTokens ?? 0,
          };
          if (target.trace && payload.promptCacheHitTokens != null) {
            target.trace.promptCacheHitTokens = payload.promptCacheHitTokens;
          }
          loadMeta();
        }
        scrollToBottom();
      }
    }
  } catch (err: any) {
    target.content = `连接 AI 助教服务失败：${err?.message || err}`;
    target.streaming = false;
  } finally {
    loading.value = false;
    scrollToBottom();
  }
};

const onKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendMessage();
  }
};
</script>

<template>
  <aside
    aria-label="知源 AI 助教"
    class="flex flex-col h-full bg-paper-2 border-l border-line"
  >
    <!-- 顶栏：印章抬头 + 历史/新对话 -->
    <div class="px-4 py-3.5 border-b border-line bg-surface space-y-2.5 shrink-0">
      <div class="flex items-center justify-between gap-2">
        <div class="flex items-center gap-2.5 min-w-0">
          <div
            aria-hidden="true"
            class="w-7 h-7 rounded-[7px] bg-vermilion-soft border border-vermilion/25 text-vermilion flex items-center justify-center shrink-0"
          >
            <Sparkles class="w-3.5 h-3.5" />
          </div>
          <div class="min-w-0">
            <h2 class="font-serif text-[14.5px] font-bold text-ink leading-none">
              知源 · AI 助教
            </h2>
            <p class="text-[10.5px] text-ink-3 mt-1 truncate">
              多轮改写 · 双层权限隔离 · 动态窗口扩展
            </p>
          </div>
        </div>

        <div class="flex items-center gap-1 shrink-0">
          <button
            type="button"
            :disabled="loading"
            @click="
              sendMessage('请总结本节的核心要点与高频考点', {
                mode: 'LESSON_SUMMARY',
                action: 'SUMMARY',
              })
            "
            title="L0 极速通道：一键总结本节核心要点"
            class="h-7 px-2 rounded-md border border-vermilion/30 bg-vermilion-soft/70 hover:bg-vermilion hover:text-white disabled:opacity-40 text-vermilion-ink text-[11px] font-medium inline-flex items-center gap-1 transition-colors cursor-pointer"
          >
            <Zap class="w-3 h-3" aria-hidden="true" />
            总结本节
          </button>
          <button
            type="button"
            @click="showHistory = !showHistory"
            :aria-expanded="showHistory"
            title="历史会话"
            aria-label="切换历史会话列表"
            :class="[
              'w-7 h-7 rounded-md flex items-center justify-center transition-colors cursor-pointer',
              showHistory
                ? 'bg-vermilion-soft text-vermilion'
                : 'text-ink-3 hover:text-ink hover:bg-paper-2',
            ]"
          >
            <History class="w-3.5 h-3.5" aria-hidden="true" />
          </button>
          <button
            type="button"
            @click="startNewChat"
            title="开启新对话"
            class="h-7 px-2 rounded-md border border-line bg-paper hover:border-vermilion hover:text-vermilion text-ink-2 text-[11px] font-medium inline-flex items-center gap-1 transition-colors cursor-pointer"
          >
            <Plus class="w-3 h-3" aria-hidden="true" />
            新对话
          </button>
          <button
            v-if="showCloseButton"
            type="button"
            @click="emit('close')"
            aria-label="关闭 AI 助教"
            class="w-7 h-7 rounded-md text-ink-3 hover:text-ink hover:bg-paper-2 flex items-center justify-center transition-colors cursor-pointer"
          >
            <X class="w-4 h-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      <!-- 历史会话列表 -->
      <div
        v-if="showHistory"
        class="rounded-lg border border-line bg-paper p-1.5 max-h-44 overflow-y-auto space-y-0.5"
      >
        <div
          v-if="conversations.length === 0"
          class="text-[11px] text-ink-3 text-center py-3"
        >
          本专栏暂无历史会话
        </div>
        <div
          v-for="c in conversations"
          :key="c.id"
          :class="[
            'group flex items-center gap-1 rounded-md transition-colors',
            c.id === activeConvId
              ? 'bg-surface border-l-2 border-l-vermilion'
              : 'hover:bg-paper-2',
          ]"
        >
          <button
            type="button"
            @click="openConversation(c)"
            :class="[
              'flex-1 min-w-0 text-left px-2.5 py-1.5 text-xs truncate cursor-pointer',
              c.id === activeConvId ? 'text-ink font-medium' : 'text-ink-2',
            ]"
          >
            {{ c.title }}
          </button>
          <button
            type="button"
            @click.stop="handleDeleteConversation(c.id)"
            title="删除会话"
            aria-label="删除此历史会话"
            class="p-1.5 mr-0.5 text-ink-3 opacity-0 group-hover:opacity-100 focus:opacity-100 hover:text-crimson transition-all cursor-pointer"
          >
            <Trash2 class="w-3 h-3" aria-hidden="true" />
          </button>
        </div>
      </div>

      <!-- 实时学情联动条 -->
      <div
        class="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-md bg-paper border border-line text-[11px]"
      >
        <div class="flex items-center gap-2 min-w-0">
          <span class="relative flex h-2 w-2 shrink-0" aria-hidden="true">
            <span
              class="animate-ping absolute inline-flex h-full w-full rounded-full bg-celadon opacity-60"
            />
            <span class="relative inline-flex rounded-full h-2 w-2 bg-celadon" />
          </span>
          <span class="text-ink-3 truncate">
            学情联动 ·
            <strong class="font-medium text-ink">{{ lessonTitle }}</strong>
          </span>
        </div>
        <span class="font-mono text-[10.5px] text-ink-3 tabular-nums shrink-0">
          {{ readPercent }}%
        </span>
      </div>
    </div>

    <!-- 消息批注区 -->
    <div class="flex-1 overflow-y-auto px-4 py-4 space-y-5">
      <!-- 空状态引导 -->
      <div v-if="messages.length === 0" class="py-4 space-y-5">
        <div class="p-4 rounded-lg border border-line bg-surface space-y-2">
          <div class="text-[10px] uppercase tracking-[0.18em] text-vermilion font-medium">
            伴读批注模式
          </div>
          <div class="font-serif text-[15px] font-bold text-ink leading-snug">
            边读《{{ courseTitle }}》，随时追问
          </div>
          <p class="text-xs text-ink-3 leading-relaxed">
            支持<strong class="text-ink-2 font-medium">多轮指代改写</strong>、<strong
              class="text-ink-2 font-medium"
              >动态邻居窗口上下文</strong
            >与<strong class="text-ink-2 font-medium">个人私有错题联动</strong>，每次回答均可展开「检索链路透视」。
          </p>
        </div>

        <div class="space-y-2">
          <div class="text-[10.5px] uppercase tracking-[0.14em] text-ink-3 px-0.5">
            快捷试问
          </div>
          <button
            v-for="(item, idx) in QUICK_PROMPTS"
            :key="item.label"
            type="button"
            @click="sendMessage(item.query, { mode: item.mode, action: item.action })"
            class="w-full text-left px-3.5 py-2.5 rounded-lg border border-line bg-surface hover:border-vermilion text-xs text-ink-2 hover:text-ink transition-colors flex items-center justify-between gap-2.5 cursor-pointer group"
          >
            <span class="flex items-start gap-2.5 min-w-0">
              <span class="font-mono text-[10px] text-vermilion/80 mt-0.5 tabular-nums">
                {{ String(idx + 1).padStart(2, '0') }}
              </span>
              <span class="min-w-0">
                <span class="leading-relaxed block">{{ item.label }}</span>
                <span
                  class="inline-block mt-1 px-1.5 py-px rounded-[3px] bg-paper-2 border border-line text-[9.5px] font-mono text-ink-3"
                >
                  {{ item.tag }}
                </span>
              </span>
            </span>
            <ArrowUpRight
              class="w-3.5 h-3.5 text-ink-3 group-hover:text-vermilion transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 shrink-0"
              aria-hidden="true"
            />
          </button>
        </div>
      </div>

      <!-- 对话消息流 -->
      <template v-else>
        <div v-for="msg in messages" :key="msg.id" class="space-y-2.5">
          <!-- 用户提问 -->
          <div v-if="msg.role === 'user'" class="flex flex-col items-end gap-1.5">
            <div
              v-if="msg.selectedText"
              class="max-w-[92%] px-3 py-1.5 rounded-md border-l-2 border-l-vermilion bg-vermilion-soft/75 text-[11px] text-ink-2 flex items-start gap-1.5"
            >
              <Quote class="w-3 h-3 mt-0.5 shrink-0 text-vermilion" aria-hidden="true" />
              <span class="line-clamp-2 leading-relaxed">{{ msg.selectedText }}</span>
            </div>
            <div
              class="max-w-[90%] px-3.5 py-2.5 rounded-xl rounded-tr-xs bg-ink text-paper text-[13px] leading-relaxed"
            >
              {{ msg.content }}
            </div>
          </div>

          <!-- 助教批注回答 -->
          <div v-else class="space-y-2">
            <!-- 多轮检索词改写提示 -->
            <div
              v-if="msg.rewrittenQuery"
              class="px-3 py-1.5 rounded-md border border-mineral/30 bg-mineral-soft text-[11px] text-mineral flex items-center gap-1.5"
            >
              <Search class="w-3 h-3 shrink-0" aria-hidden="true" />
              <span class="truncate" :title="msg.rewrittenQuery">
                检索词改写：<strong class="font-semibold">{{ msg.rewrittenQuery }}</strong>
              </span>
            </div>

            <!-- 拒答 / 权限拦截提示 -->
            <div
              v-if="msg.refused"
              role="status"
              class="rounded-lg border border-ochre/35 border-l-2 border-l-ochre bg-ochre-soft/60 p-3.5 space-y-2.5"
            >
              <div class="flex items-center gap-2 text-ochre text-xs font-semibold">
                <ShieldAlert class="w-4 h-4 shrink-0" aria-hidden="true" />
                安全门禁 / 严谨拒答触发
              </div>
              <p class="text-xs text-ink-2 leading-relaxed">
                {{ msg.content }}
              </p>
              <button
                v-if="!msg.refusedHasPurchases && isCurrentCourseLocked"
                type="button"
                @click="emit('unlock-current-course')"
                class="h-8 px-3 rounded-md bg-ink text-paper hover:bg-vermilion hover:text-white text-xs font-medium transition-colors cursor-pointer"
              >
                模拟解锁当前专栏并重试
              </button>
            </div>

            <!-- 正常流式批注卡片 -->
            <div
              v-else
              class="rounded-xl rounded-tl-xs border border-line bg-surface px-3.5 py-3"
            >
              <div
                v-if="msg.content"
                class="prose-chat"
                v-html="renderChatMarkdown(msg.content)"
              />
              <div v-else class="flex items-center gap-2 text-xs text-ink-3 py-0.5">
                <Loader2 class="w-3.5 h-3.5 animate-spin text-vermilion" aria-hidden="true" />
                正在双路检索并扩展邻居窗口上下文…
              </div>

              <div
                v-if="msg.meta?.truncationNotice"
                class="mt-2.5 px-2.5 py-1.5 rounded border border-ochre/35 bg-ochre-soft/50 text-[10.5px] text-ink-2 leading-relaxed"
              >
                {{ msg.meta.truncationNotice }}
              </div>

              <div
                v-if="!msg.streaming && (msg.streamStatus === 'interrupted' || msg.streamStatus === 'failed') && msg.retryPayload"
                class="mt-2.5 flex items-center justify-between gap-2 px-2.5 py-1.5 rounded border border-crimson/30 bg-crimson-soft/60 text-[11px] text-crimson"
              >
                <span>{{ msg.streamStatus === 'interrupted' ? '生成中途中断（未缓存残片）' : '本次生成失败' }}</span>
                <button
                  type="button"
                  :disabled="loading"
                  @click="sendMessage(msg.retryPayload!.query, { mode: msg.retryPayload!.mode, action: msg.retryPayload!.action })"
                  class="px-2 py-0.5 rounded bg-ink text-paper hover:bg-vermilion hover:text-white text-[10.5px] font-medium cursor-pointer transition-colors"
                >
                  重试生成
                </button>
              </div>

              <!-- 性能遥测与链路透视开关 -->
              <div
                v-if="!msg.streaming && msg.meta"
                class="mt-3 pt-2 border-t border-line flex items-center justify-between gap-2 text-[10.5px] text-ink-3"
              >
                <div class="flex items-center gap-2 font-mono tabular-nums flex-wrap">
                  <span
                    v-if="msg.meta.channel"
                    :class="[
                      'px-1.5 py-px rounded-[3px] font-sans text-[9.5px] font-medium',
                      msg.meta.cacheHit
                        ? 'bg-celadon-soft text-celadon'
                        : 'bg-paper-2 border border-line text-ink-2',
                    ]"
                  >
                    {{ formatChannelLabel(msg.meta.channel) }}
                  </span>
                  <span class="inline-flex items-center gap-1">
                    <Zap class="w-3 h-3 text-vermilion" aria-hidden="true" />
                    {{ msg.meta.retrievalMs ?? 0 }}ms
                  </span>
                  <span v-if="msg.meta.ttftMs">首字 {{ msg.meta.ttftMs }}ms</span>
                  <span
                    v-if="msg.meta.promptCacheHitTokens && msg.meta.promptCacheHitTokens > 0"
                    class="text-celadon"
                    title="DeepSeek 前缀缓存命中 Token 数"
                  >
                    缓存 {{ msg.meta.promptCacheHitTokens }}tok
                  </span>
                </div>
                <button
                  v-if="msg.trace"
                  type="button"
                  @click="msg.traceExpanded = !msg.traceExpanded"
                  :aria-expanded="Boolean(msg.traceExpanded)"
                  class="inline-flex items-center gap-1 text-mineral hover:text-vermilion font-medium transition-colors cursor-pointer"
                >
                  <Layers class="w-3 h-3" aria-hidden="true" />
                  检索透视
                  <ChevronUp v-if="msg.traceExpanded" class="w-3 h-3" aria-hidden="true" />
                  <ChevronDown v-else class="w-3 h-3" aria-hidden="true" />
                </button>
              </div>
            </div>

            <!-- 可折叠 RAG 检索链路透视账册 -->
            <div
              v-if="msg.trace && (msg.traceExpanded || msg.refused)"
              class="rounded-lg border border-mineral/30 bg-surface p-3 text-[11px] space-y-2.5"
            >
              <div class="flex items-center justify-between gap-2 pb-2 border-b border-line">
                <span class="font-semibold text-mineral inline-flex items-center gap-1.5 min-w-0">
                  <Layers class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                  检索链路透视
                  <span class="font-mono text-[10px] font-normal text-ink-3 truncate">
                    ({{ msg.trace.intent || 'GENERAL' }} · {{ msg.trace.intentSource || 'auto' }})
                  </span>
                </span>
                <span class="font-mono text-[10px] text-ink-3 tabular-nums">
                  Vec {{ msg.trace.vectorHitCount }} / KW {{ msg.trace.keywordHitCount }}
                </span>
              </div>

              <div
                class="font-mono text-[10px] px-2.5 py-1.5 rounded bg-paper-2 border border-line text-ink-2 break-words"
              >
                <span class="text-ink-3">SQL 权限下推：</span>{{ msg.trace.sqlPermissionFilter }}
              </div>

              <div class="grid grid-cols-3 gap-2 text-[10px] font-mono tabular-nums">
                <div class="px-2 py-1 rounded bg-paper border border-line">
                  <div class="text-ink-3 font-sans">最高余弦</div>
                  <div class="text-ink font-semibold mt-0.5">{{ msg.trace.maxVecSim }}</div>
                </div>
                <div class="px-2 py-1 rounded bg-paper border border-line">
                  <div class="text-ink-3 font-sans">最高全文</div>
                  <div class="text-ink font-semibold mt-0.5">{{ msg.trace.maxKwScore }}</div>
                </div>
                <div class="px-2 py-1 rounded bg-paper border border-line">
                  <div class="text-ink-3 font-sans">改写耗时</div>
                  <div class="text-ink font-semibold mt-0.5">{{ msg.trace.rewriteMs ?? 0 }}ms</div>
                </div>
              </div>

              <div v-if="msg.trace.candidates?.length" class="space-y-1">
                <div
                  v-for="(c, i) in msg.trace.candidates.slice(0, 4)"
                  :key="i"
                  class="px-2.5 py-1.5 rounded bg-paper border border-line flex items-center justify-between gap-2 text-[10.5px]"
                >
                  <div class="truncate min-w-0">
                    <span class="font-mono text-ink-3 mr-1">#{{ i + 1 }}</span>
                    <span class="font-medium text-ink">{{ c.sectionTitle }}</span>
                    <span
                      v-if="c.windowExpanded"
                      class="ml-1.5 px-1 py-px rounded-[3px] bg-celadon-soft text-celadon text-[9.5px]"
                    >
                      窗口 {{ c.windowRange ? `#${c.windowRange}` : '扩展' }}
                    </span>
                  </div>
                  <div class="font-mono text-[10px] text-ink-3 shrink-0 tabular-nums">
                    V:{{ c.vecRank ?? '-' }} K:{{ c.kwRank ?? '-' }} ×{{ c.boost }}
                  </div>
                </div>
              </div>
            </div>

            <!-- 脚注式引用出处 -->
            <div v-if="msg.sources && msg.sources.length > 0 && !msg.refused" class="space-y-1.5 pt-0.5">
              <div class="text-[10.5px] font-medium text-ink-3 flex items-center gap-1.5 px-0.5">
                <FileText class="w-3 h-3" aria-hidden="true" />
                引用脚注（点击跳转原文并高亮）
              </div>
              <div class="space-y-1.5">
                <button
                  v-for="src in msg.sources.slice(0, 3)"
                  :key="`${src.lessonId}-${src.index}`"
                  type="button"
                  @click="emit('jump-to-citation', src)"
                  :class="[
                    'w-full text-left px-3 py-2 rounded-md border border-line border-l-2 bg-surface hover:border-line-strong transition-colors cursor-pointer group',
                    src.isPrivateNote
                      ? 'border-l-mineral'
                      : src.boosted
                        ? 'border-l-vermilion'
                        : 'border-l-line-strong',
                  ]"
                >
                  <div class="flex items-center justify-between gap-2">
                    <div class="flex items-center gap-1.5 min-w-0">
                      <span
                        :class="[
                          'font-mono text-[10px] font-semibold px-1.5 py-px rounded-[3px] shrink-0 tabular-nums',
                          src.isPrivateNote
                            ? 'bg-mineral-soft text-mineral'
                            : 'bg-vermilion-soft text-vermilion-ink',
                        ]"
                      >
                        [{{ src.index }}]
                      </span>
                      <span
                        class="text-xs font-medium text-ink group-hover:text-vermilion truncate transition-colors"
                      >
                        {{ src.lessonTitle }} · {{ src.sectionTitle }}
                      </span>
                    </div>
                    <div class="flex items-center gap-1 shrink-0">
                      <span
                        v-if="src.isPrivateNote"
                        class="px-1.5 py-px rounded-[3px] text-[10px] font-medium bg-mineral-soft text-mineral inline-flex items-center gap-0.5"
                      >
                        <BookMarked class="w-2.5 h-2.5" aria-hidden="true" /> 私有错题
                      </span>
                      <span
                        v-else-if="src.boosted"
                        class="px-1.5 py-px rounded-[3px] text-[10px] font-medium bg-vermilion-soft text-vermilion-ink"
                      >
                        {{ src.boostReason === 'course' ? '同课提权' : '本节提权' }}
                      </span>
                      <ArrowUpRight
                        class="w-3.5 h-3.5 text-ink-3 group-hover:text-vermilion transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5"
                        aria-hidden="true"
                      />
                    </div>
                  </div>
                  <p class="text-[11px] text-ink-3 line-clamp-2 mt-1 leading-relaxed">
                    {{ src.snippet }}
                  </p>
                </button>
              </div>
            </div>
          </div>
        </div>
      </template>
      <div ref="bottomRef" />
    </div>

    <!-- 底部提问输入与配额状态 -->
    <div class="p-3 border-t border-line bg-surface space-y-2 shrink-0">
      <div
        v-if="selectedText"
        class="px-3 py-2 rounded-md border-l-2 border-l-vermilion border border-line bg-vermilion-soft/50 space-y-2"
      >
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0">
            <div class="text-[10px] font-semibold text-vermilion-ink uppercase tracking-[0.08em]">
              已摘录讲义片段 · L1 划词直通
            </div>
            <div class="text-xs text-ink line-clamp-2 mt-0.5 leading-relaxed">
              {{ selectedText }}
            </div>
          </div>
          <button
            type="button"
            @click="emit('clear-selected-text')"
            aria-label="移除摘录片段"
            class="p-0.5 text-ink-3 hover:text-vermilion transition-colors cursor-pointer"
          >
            <X class="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        </div>
        <div class="flex items-center gap-1.5 flex-wrap">
          <button
            v-for="act in SELECTION_ACTIONS"
            :key="act.action"
            type="button"
            :disabled="loading"
            @click="
              sendMessage(act.query, {
                mode: 'SELECTION_ACTION',
                action: act.action,
              })
            "
            class="h-6 px-2.5 rounded-full border border-vermilion/30 bg-surface hover:bg-vermilion hover:text-white hover:border-vermilion disabled:opacity-40 text-[11px] font-medium text-vermilion-ink transition-colors cursor-pointer"
          >
            {{ act.label }}
          </button>
        </div>
      </div>

      <div
        class="relative flex items-end gap-2 rounded-lg border border-line bg-paper px-3 py-2 focus-within:border-vermilion transition-colors"
      >
        <textarea
          ref="inputRef"
          v-model="input"
          rows="2"
          @keydown="onKeydown"
          aria-label="向知源 AI 助教提问"
          :placeholder="
            selectedText
              ? '针对摘录片段追问，例如：能结合工程场景解释一下吗？'
              : '支持多轮追问，Enter 发送，Shift+Enter 换行…'
          "
          class="flex-1 bg-transparent resize-none text-xs text-ink placeholder:text-ink-3 focus:outline-none leading-relaxed"
        />
        <button
          type="button"
          @click="sendMessage()"
          :disabled="loading || !input.trim()"
          aria-label="发送提问"
          class="w-8 h-8 rounded-md bg-ink hover:bg-vermilion disabled:opacity-35 disabled:hover:bg-ink text-paper hover:text-white flex items-center justify-center shrink-0 transition-colors cursor-pointer"
        >
          <Loader2 v-if="loading" class="w-4 h-4 animate-spin" aria-hidden="true" />
          <Send v-else class="w-3.5 h-3.5" aria-hidden="true" />
        </button>
      </div>

      <div
        v-if="quota"
        class="flex items-center justify-between px-0.5 text-[10px] font-mono text-ink-3 tabular-nums"
      >
        <span>限流：{{ quota.requestsInWindow }}/{{ quota.rateLimitPerMinute }} 次/分</span>
        <span>
          今日 Token：{{ quota.usedTokensToday.toLocaleString() }} /
          {{ quota.dailyTokenLimit.toLocaleString() }}
        </span>
      </div>
    </div>
  </aside>
</template>
