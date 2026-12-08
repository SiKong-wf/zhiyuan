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
} from 'lucide-vue-next';
import {
  api,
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
}>();

const emit = defineEmits<{
  (e: 'clear-selected-text'): void;
  (e: 'jump-to-citation', source: SourceCitation): void;
  (e: 'unlock-current-course'): void;
}>();

const QUICK_PROMPTS = [
  '用通俗语言总结本节的核心要点',
  '这里的延迟队列宕机怎么兜底？',
  '我之前记录过关于 Redisson 续期的错题吗？',
];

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

const openConversation = async (convId: number) => {
  activeConvId.value = convId;
  showHistory.value = false;
  const rows = await api.getConversationMessages(props.userId, convId);
  messages.value = rows.map((r) => ({
    ...r,
    traceExpanded: false,
    streaming: false,
  }));
  scrollToBottom();
};

const startNewChat = () => {
  activeConvId.value = null;
  messages.value = [];
  showHistory.value = false;
};

const sendMessage = async (overrideText?: string) => {
  const query = (overrideText ?? input.value).trim();
  if (!query || loading.value) return;

  const attachedSelection = props.selectedText.trim();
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
    streaming: true,
  };

  messages.value.push(userMsg, assistantMsg);
  const target = messages.value[messages.value.length - 1];
  scrollToBottom();
  loading.value = true;

  try {
    const response = await fetch('/ai/tutor/chat/stream', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-User-Id': String(props.userId),
      },
      body: JSON.stringify({
        query,
        conversationId: activeConvId.value,
        courseId: props.courseId,
        lessonId: props.lessonId,
        selectedText: attachedSelection || undefined,
      }),
    });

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
          target.content += `\n\n> ${payload.message}`;
          target.streaming = false;
        } else if (eventType === 'done') {
          target.streaming = false;
          target.meta = {
            ...target.meta,
            retrievalMs: payload.retrievalMs,
            ttftMs: payload.ttftMs,
          };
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
  <aside class="flex flex-col h-full bg-white dark:bg-zinc-950 border-l border-[#e6e5e0] dark:border-zinc-800">
    <!-- Header + Multi-turn Switcher + Live Learning Context Pill -->
    <div class="px-4 py-3 border-b border-[#e6e5e0] dark:border-zinc-800 space-y-2.5">
      <div class="flex items-center justify-between">
        <div class="flex items-center gap-2">
          <div
            class="w-7 h-7 rounded-lg bg-indigo-50 dark:bg-indigo-950/80 text-indigo-600 dark:text-indigo-400 flex items-center justify-center"
          >
            <Sparkles class="w-4 h-4" />
          </div>
          <div>
            <h2 class="text-sm font-semibold text-zinc-900 dark:text-zinc-100 leading-none">
              知源 AI 助教
            </h2>
            <p class="text-[11px] text-zinc-400 mt-1">
              多轮改写 · 双层隔离 · 父子切片
            </p>
          </div>
        </div>
        <div class="flex items-center gap-1">
          <button
            @click="showHistory = !showHistory"
            title="历史会话"
            class="p-1.5 rounded-lg text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors cursor-pointer"
          >
            <History class="w-3.5 h-3.5" />
          </button>
          <button
            @click="startNewChat"
            title="开启新对话"
            class="px-2 py-1 rounded-lg bg-zinc-100 dark:bg-zinc-900 hover:bg-indigo-50 dark:hover:bg-indigo-950 text-zinc-600 dark:text-zinc-300 hover:text-indigo-600 text-[11px] font-medium flex items-center gap-1 cursor-pointer"
          >
            <Plus class="w-3 h-3" /> 新对话
          </button>
        </div>
      </div>

      <!-- History dropdown -->
      <div
        v-if="showHistory"
        class="rounded-xl border border-[#e6e5e0] dark:border-zinc-800 bg-[#faf9f6] dark:bg-zinc-900 p-2 max-h-40 overflow-y-auto space-y-1"
      >
        <div v-if="conversations.length === 0" class="text-[11px] text-zinc-400 text-center py-2">
          暂无历史会话
        </div>
        <button
          v-for="c in conversations"
          :key="c.id"
          @click="openConversation(c.id)"
          :class="[
            'w-full text-left px-2.5 py-1.5 rounded-lg text-xs truncate cursor-pointer',
            c.id === activeConvId
              ? 'bg-indigo-100 dark:bg-indigo-950 text-indigo-800 dark:text-indigo-200 font-medium'
              : 'hover:bg-white dark:hover:bg-zinc-800 text-zinc-600 dark:text-zinc-300',
          ]"
        >
          {{ c.title }}
        </button>
      </div>

      <!-- Live Context Pill -->
      <div
        class="flex items-center gap-2 px-3 py-1.5 rounded-xl bg-[#faf9f6] dark:bg-zinc-900 border border-[#e6e5e0] dark:border-zinc-800 text-[11px]"
      >
        <span class="relative flex h-2 w-2 shrink-0">
          <span class="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
          <span class="relative inline-flex rounded-full h-2 w-2 bg-emerald-500" />
        </span>
        <span class="text-zinc-600 dark:text-zinc-300 truncate">
          学情已联动：<strong class="font-medium text-zinc-900 dark:text-zinc-100">{{ lessonTitle }}</strong>
          <span class="text-zinc-400 ml-1">· {{ readPercent }}%</span>
        </span>
      </div>
    </div>

    <!-- Messages -->
    <div class="flex-1 overflow-y-auto px-4 py-4 space-y-4">
      <div v-if="messages.length === 0" class="py-5 space-y-5">
        <div class="text-center space-y-2">
          <div
            class="w-11 h-11 mx-auto rounded-2xl bg-gradient-to-br from-indigo-500/15 to-violet-500/15 border border-indigo-200/60 dark:border-indigo-800/60 flex items-center justify-center text-indigo-600 dark:text-indigo-400"
          >
            <Sparkles class="w-5 h-5" />
          </div>
          <div class="text-sm font-semibold text-zinc-800 dark:text-zinc-100">
            边读《{{ courseTitle }}》，随时追问
          </div>
          <p class="text-xs text-zinc-500 dark:text-zinc-400 leading-relaxed max-w-[290px] mx-auto">
            支持<strong>多轮指代改写</strong>、<strong>父子切片完整上下文</strong>、<strong>个人私有错题联动</strong>，每次回答均可展开「检索链路透视」。
          </p>
        </div>

        <div class="space-y-2">
          <div class="text-[11px] font-medium text-zinc-400 px-1">试试这样问：</div>
          <button
            v-for="q in QUICK_PROMPTS"
            :key="q"
            @click="sendMessage(q)"
            class="w-full text-left px-3.5 py-2.5 rounded-xl border border-[#e6e5e0] dark:border-zinc-800 bg-[#faf9f6] dark:bg-zinc-900/70 hover:border-indigo-300 dark:hover:border-indigo-700 hover:bg-indigo-50/40 dark:hover:bg-indigo-950/30 text-xs text-zinc-700 dark:text-zinc-300 transition-all flex items-center justify-between gap-2 cursor-pointer group"
          >
            <span>{{ q }}</span>
            <ArrowUpRight class="w-3.5 h-3.5 text-zinc-400 group-hover:text-indigo-500 shrink-0" />
          </button>
        </div>
      </div>

      <template v-else>
        <div v-for="msg in messages" :key="msg.id" class="space-y-2">
          <!-- User bubble -->
          <div v-if="msg.role === 'user'" class="flex flex-col items-end gap-1.5">
            <div
              v-if="msg.selectedText"
              class="max-w-[90%] px-3 py-1.5 rounded-xl bg-indigo-50/80 dark:bg-indigo-950/40 border border-indigo-100 dark:border-indigo-900/60 text-[11px] text-indigo-800 dark:text-indigo-300 flex items-start gap-1.5"
            >
              <Quote class="w-3 h-3 mt-0.5 shrink-0 opacity-70" />
              <span class="line-clamp-2">{{ msg.selectedText }}</span>
            </div>
            <div
              class="max-w-[88%] px-3.5 py-2.5 rounded-2xl rounded-tr-sm bg-indigo-600 text-white text-[13px] leading-relaxed shadow-xs"
            >
              {{ msg.content }}
            </div>
          </div>

          <!-- Assistant block -->
          <div v-else class="space-y-2">
            <!-- Query Rewrite Pill -->
            <div
              v-if="msg.rewrittenQuery"
              class="px-3 py-1.5 rounded-xl bg-violet-50/80 dark:bg-violet-950/40 border border-violet-200/70 dark:border-violet-900 text-[11px] text-violet-700 dark:text-violet-300 flex items-center gap-1.5"
            >
              <Search class="w-3 h-3 shrink-0" />
              <span class="truncate">检索词改写：<strong>{{ msg.rewrittenQuery }}</strong></span>
            </div>

            <!-- Refused card -->
            <div
              v-if="msg.refused"
              class="rounded-2xl border border-amber-200 dark:border-amber-900/70 bg-amber-50/80 dark:bg-amber-950/30 p-3.5 space-y-2.5"
            >
              <div class="flex items-center gap-2 text-amber-800 dark:text-amber-300 text-xs font-semibold">
                <ShieldAlert class="w-4 h-4 shrink-0" />
                安全门禁 / 严谨拒答触发
              </div>
              <p class="text-xs text-amber-900/80 dark:text-amber-200/80 leading-relaxed">
                {{ msg.content }}
              </p>
              <button
                v-if="!msg.refusedHasPurchases && isCurrentCourseLocked"
                @click="emit('unlock-current-course')"
                class="px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-700 text-white text-xs font-medium transition-colors cursor-pointer"
              >
                模拟解锁当前专栏并重试
              </button>
            </div>

            <!-- Normal streaming answer -->
            <div
              v-else
              class="rounded-2xl rounded-tl-sm border border-[#e6e5e0] dark:border-zinc-800 bg-[#faf9f6] dark:bg-zinc-900/80 px-3.5 py-3 text-[13px] leading-relaxed text-zinc-800 dark:text-zinc-200"
            >
              <div
                v-if="msg.content"
                class="prose-sm max-w-none [&_p]:mb-2 [&_p:last-child]:mb-0 [&_ul]:list-disc [&_ul]:pl-4 [&_ul]:mb-2 [&_ol]:list-decimal [&_ol]:pl-4 [&_ol]:mb-2 [&_code]:bg-zinc-200/70 dark:[&_code]:bg-zinc-800 [&_code]:px-1 [&_code]:py-0.5 [&_code]:rounded [&_code]:text-[12px] [&_pre]:bg-zinc-900 [&_pre]:text-zinc-100 [&_pre]:p-2.5 [&_pre]:rounded-xl [&_pre]:overflow-x-auto [&_pre]:my-2 [&_pre_code]:bg-transparent [&_pre_code]:p-0"
                v-html="renderChatMarkdown(msg.content)"
              />
              <div v-else class="flex items-center gap-2 text-xs text-zinc-400">
                <Loader2 class="w-3.5 h-3.5 animate-spin text-indigo-500" />
                正在双路检索并扩展父块上下文...
              </div>

              <div
                v-if="!msg.streaming && msg.meta"
                class="mt-2.5 pt-2 border-t border-zinc-200/70 dark:border-zinc-800 flex items-center justify-between gap-2 text-[10px] text-zinc-400"
              >
                <div class="flex items-center gap-2.5">
                  <span class="flex items-center gap-1">
                    <Zap class="w-3 h-3 text-indigo-400" />
                    检索 {{ msg.meta.retrievalMs ?? 0 }}ms
                  </span>
                  <span v-if="msg.meta.ttftMs">首字 {{ msg.meta.ttftMs }}ms</span>
                </div>
                <button
                  v-if="msg.trace"
                  @click="msg.traceExpanded = !msg.traceExpanded"
                  class="flex items-center gap-1 text-indigo-600 dark:text-indigo-400 font-medium hover:underline cursor-pointer"
                >
                  <Layers class="w-3 h-3" />
                  检索透视
                  <ChevronUp v-if="msg.traceExpanded" class="w-3 h-3" />
                  <ChevronDown v-else class="w-3 h-3" />
                </button>
              </div>
            </div>

            <!-- Collapsible RAG Retrieval Trace Panel -->
            <div
              v-if="msg.trace && (msg.traceExpanded || msg.refused)"
              class="rounded-xl border border-indigo-200/70 dark:border-indigo-900/70 bg-indigo-50/40 dark:bg-indigo-950/20 p-3 text-[11px] space-y-2"
            >
              <div class="flex items-center justify-between font-semibold text-indigo-800 dark:text-indigo-300">
                <span>🔍 RAG 检索链路透视（{{ msg.trace.intent || 'CONCEPT_QA' }}）</span>
                <span class="font-mono text-[10px]">
                  Vec {{ msg.trace.vectorHitCount }} / KW {{ msg.trace.keywordHitCount }}
                </span>
              </div>
              <div class="font-mono text-[10px] px-2 py-1 rounded bg-white/80 dark:bg-zinc-900 text-zinc-600 dark:text-zinc-400 break-all">
                SQL 下推过滤：{{ msg.trace.sqlPermissionFilter }}
              </div>
              <div class="flex flex-wrap items-center gap-2 text-[10px] text-zinc-500">
                <span>最高余弦：<strong>{{ msg.trace.maxVecSim }}</strong></span>
                <span>最高全文：<strong>{{ msg.trace.maxKwScore }}</strong></span>
                <span>改写耗时：<strong>{{ msg.trace.rewriteMs ?? 0 }}ms</strong></span>
              </div>
              <div v-if="msg.trace.candidates?.length" class="space-y-1 pt-1">
                <div
                  v-for="(c, i) in msg.trace.candidates.slice(0, 4)"
                  :key="i"
                  class="px-2 py-1.5 rounded-lg bg-white dark:bg-zinc-900/90 border border-zinc-200/70 dark:border-zinc-800 flex items-center justify-between gap-2 text-[10px]"
                >
                  <div class="truncate">
                    <span class="font-semibold text-zinc-800 dark:text-zinc-200">#{{ i + 1 }} {{ c.sectionTitle }}</span>
                    <span v-if="c.parentExpanded" class="ml-1 text-emerald-600 dark:text-emerald-400">[父块扩展]</span>
                  </div>
                  <div class="font-mono text-zinc-500 shrink-0">
                    V:{{ c.vecRank ?? '-' }} K:{{ c.kwRank ?? '-' }} ×{{ c.boost }}
                  </div>
                </div>
              </div>
            </div>

            <!-- Citation Source Cards -->
            <div v-if="msg.sources && msg.sources.length > 0 && !msg.refused" class="space-y-1.5">
              <div class="text-[11px] font-medium text-zinc-400 flex items-center gap-1 px-1">
                <FileText class="w-3 h-3" />
                引用出处（点击跳转原文高亮）
              </div>
              <div class="space-y-1.5">
                <button
                  v-for="src in msg.sources.slice(0, 3)"
                  :key="`${src.lessonId}-${src.index}`"
                  @click="emit('jump-to-citation', src)"
                  :class="[
                    'w-full text-left p-2.5 rounded-xl border transition-all cursor-pointer group',
                    src.isPrivateNote
                      ? 'border-purple-200 dark:border-purple-900/80 bg-purple-50/40 dark:bg-purple-950/20 hover:border-purple-400'
                      : 'border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:border-indigo-300 dark:hover:border-indigo-700',
                  ]"
                >
                  <div class="flex items-center justify-between gap-2">
                    <div class="flex items-center gap-1.5 min-w-0">
                      <span
                        :class="[
                          'w-4 h-4 rounded text-[10px] font-bold flex items-center justify-center shrink-0',
                          src.isPrivateNote
                            ? 'bg-purple-100 dark:bg-purple-950 text-purple-700 dark:text-purple-300'
                            : 'bg-indigo-100 dark:bg-indigo-950 text-indigo-700 dark:text-indigo-300',
                        ]"
                      >
                        {{ src.index }}
                      </span>
                      <span class="text-xs font-medium text-zinc-800 dark:text-zinc-200 truncate">
                        {{ src.lessonTitle }} · {{ src.sectionTitle }}
                      </span>
                    </div>
                    <div class="flex items-center gap-1 shrink-0">
                      <span
                        v-if="src.isPrivateNote"
                        class="px-1.5 py-0.5 rounded text-[10px] font-medium bg-purple-100 dark:bg-purple-950 text-purple-700 dark:text-purple-300 flex items-center gap-0.5"
                      >
                        <BookMarked class="w-2.5 h-2.5" /> 私有错题/笔记
                      </span>
                      <span
                        v-else-if="src.boosted"
                        class="px-1.5 py-0.5 rounded text-[10px] font-medium bg-indigo-50 dark:bg-indigo-950/70 text-indigo-600 dark:text-indigo-300"
                      >
                        本节提权
                      </span>
                      <ArrowUpRight class="w-3.5 h-3.5 text-zinc-400 group-hover:text-indigo-500" />
                    </div>
                  </div>
                  <p class="text-[11px] text-zinc-500 dark:text-zinc-400 line-clamp-2 mt-1 leading-relaxed">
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

    <!-- Input Box + Quota Bar -->
    <div class="p-3 border-t border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-950 space-y-2">
      <div
        v-if="selectedText"
        class="px-3 py-2 rounded-xl bg-indigo-50 dark:bg-indigo-950/50 border border-indigo-200/70 dark:border-indigo-800/60 flex items-start justify-between gap-2"
      >
        <div class="min-w-0">
          <div class="text-[10px] font-semibold text-indigo-600 dark:text-indigo-300">
            已引用划词内容
          </div>
          <div class="text-xs text-indigo-900 dark:text-indigo-100 line-clamp-2 mt-0.5">
            {{ selectedText }}
          </div>
        </div>
        <button @click="emit('clear-selected-text')" class="p-0.5 text-indigo-400 hover:text-indigo-700 cursor-pointer">
          <X class="w-3.5 h-3.5" />
        </button>
      </div>

      <div
        class="relative flex items-end gap-2 rounded-2xl border border-[#e6e5e0] dark:border-zinc-800 bg-[#faf9f6] dark:bg-zinc-900 px-3 py-2 focus-within:border-indigo-400 dark:focus-within:border-indigo-600 transition-colors"
      >
        <textarea
          ref="inputRef"
          v-model="input"
          rows="2"
          @keydown="onKeydown"
          :placeholder="
            selectedText
              ? '针对选中的讲义内容提问，例如：能通俗解释一下吗？'
              : '支持多轮追问，Enter 发送，Shift+Enter 换行...'
          "
          class="flex-1 bg-transparent resize-none text-xs text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-none leading-relaxed"
        />
        <button
          @click="sendMessage()"
          :disabled="loading || !input.trim()"
          class="w-8 h-8 rounded-xl bg-indigo-600 hover:bg-indigo-700 disabled:opacity-40 text-white flex items-center justify-center shrink-0 transition-colors cursor-pointer"
        >
          <Loader2 v-if="loading" class="w-4 h-4 animate-spin" />
          <Send v-else class="w-3.5 h-3.5" />
        </button>
      </div>

      <div v-if="quota" class="flex items-center justify-between px-1 text-[10px] text-zinc-400">
        <span>限流窗口：{{ quota.requestsInWindow }}/{{ quota.rateLimitPerMinute }} 次/分</span>
        <span>今日 Token：{{ quota.usedTokensToday.toLocaleString() }} / {{ quota.dailyTokenLimit.toLocaleString() }}</span>
      </div>
    </div>
  </aside>
</template>
