<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted } from 'vue';
import {
  X,
  Plus,
  Trash2,
  ShieldCheck,
  BookMarked,
  AlertCircle,
  Loader2,
} from 'lucide-vue-next';
import { api, type StudyNote } from '../api/client';

const props = defineProps<{
  userId: number;
  courseId: number;
  lessonId: number;
  lessonTitle: string;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
}>();

const notes = ref<StudyNote[]>([]);
const loading = ref(false);
const saving = ref(false);
const noteType = ref<'NOTE' | 'WRONG_QUESTION'>('NOTE');
const filterType = ref<'ALL' | 'NOTE' | 'WRONG_QUESTION'>('ALL');
const title = ref('');
const content = ref('');

const filteredNotes = computed(() => {
  if (filterType.value === 'ALL') return notes.value;
  return notes.value.filter((n) => n.noteType === filterType.value);
});

const noteCount = computed(() => notes.value.filter((n) => n.noteType === 'NOTE').length);
const wrongCount = computed(() => notes.value.filter((n) => n.noteType === 'WRONG_QUESTION').length);

const loadNotes = async () => {
  loading.value = true;
  try {
    notes.value = await api.listNotes(props.userId);
  } finally {
    loading.value = false;
  }
};

watch(
  () => props.userId,
  () => loadNotes(),
  { immediate: true }
);

const onKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Escape') emit('close');
};

onMounted(() => document.addEventListener('keydown', onKeydown));
onUnmounted(() => document.removeEventListener('keydown', onKeydown));

const handleCreate = async () => {
  if (!title.value.trim() || !content.value.trim()) return;
  saving.value = true;
  try {
    await api.createNote(props.userId, {
      courseId: props.courseId,
      lessonId: props.lessonId,
      noteType: noteType.value,
      title: title.value.trim(),
      content: content.value.trim(),
    });
    title.value = '';
    content.value = '';
    setTimeout(() => loadNotes(), 700);
  } finally {
    saving.value = false;
  }
};

const handleDelete = async (id: number) => {
  await api.deleteNote(props.userId, id);
  notes.value = notes.value.filter((n) => n.id !== id);
};
</script>

<template>
  <div
    class="fixed inset-0 z-60 bg-scrim backdrop-blur-[2px] flex justify-end"
    @click.self="emit('close')"
  >
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="notes-drawer-title"
      class="animate-drawer-right w-full max-w-md h-full bg-surface border-l border-line shadow-2xl flex flex-col"
    >
      <!-- 抬头 -->
      <div class="px-5 py-4 border-b border-line flex items-start justify-between gap-3">
        <div class="min-w-0">
          <h3
            id="notes-drawer-title"
            class="font-serif text-[16px] font-bold text-ink flex items-center gap-2"
          >
            <BookMarked class="w-4 h-4 text-mineral shrink-0" aria-hidden="true" />
            个人笔记与错题本
          </h3>
          <p class="text-[11px] text-ink-3 mt-1">
            按
            <code class="px-1 py-px rounded bg-mineral-soft text-mineral font-mono">
              owner_user_id={{ userId }}
            </code>
            私有隔离入库，仅本人提问可召回
          </p>
        </div>
        <button
          type="button"
          @click="emit('close')"
          aria-label="关闭笔记抽屉"
          class="p-1.5 rounded-md text-ink-3 hover:text-ink hover:bg-paper-2 transition-colors cursor-pointer shrink-0"
        >
          <X class="w-4 h-4" aria-hidden="true" />
        </button>
      </div>

      <!-- 新建表单 -->
      <div class="p-4 border-b border-line bg-paper-2/65 space-y-2.5">
        <div class="flex items-center gap-1.5">
          <button
            type="button"
            @click="noteType = 'NOTE'"
            :class="[
              'h-7 px-2.5 rounded-md text-[11px] font-medium cursor-pointer transition-colors border',
              noteType === 'NOTE'
                ? 'border-mineral bg-mineral text-white'
                : 'border-line bg-surface text-ink-2 hover:border-line-strong',
            ]"
          >
            学习笔记
          </button>
          <button
            type="button"
            @click="noteType = 'WRONG_QUESTION'"
            :class="[
              'h-7 px-2.5 rounded-md text-[11px] font-medium cursor-pointer transition-colors border',
              noteType === 'WRONG_QUESTION'
                ? 'border-ochre bg-ochre text-white'
                : 'border-line bg-surface text-ink-2 hover:border-line-strong',
            ]"
          >
            错题复盘
          </button>
          <span
            class="text-[10.5px] text-ink-3 truncate ml-auto max-w-[160px]"
            :title="lessonTitle"
          >
            关联：{{ lessonTitle }}
          </span>
        </div>

        <input
          v-model="title"
          aria-label="笔记标题"
          placeholder="标题（例如：Redisson 看门狗续期易错点）"
          class="w-full px-3 py-2 rounded-md border border-line bg-surface text-xs text-ink placeholder:text-ink-3 focus:outline-none focus:border-vermilion"
        />
        <textarea
          v-model="content"
          rows="3"
          aria-label="笔记内容"
          placeholder="记录你的理解、易错点或面试口述总结，保存后自动异步同步至私有向量库…"
          class="w-full px-3 py-2 rounded-md border border-line bg-surface text-xs text-ink placeholder:text-ink-3 focus:outline-none focus:border-vermilion resize-none leading-relaxed"
        />
        <button
          type="button"
          @click="handleCreate"
          :disabled="saving || !title.trim() || !content.trim()"
          class="w-full h-9 rounded-lg bg-ink text-paper hover:bg-vermilion hover:text-white disabled:opacity-40 disabled:hover:bg-ink text-xs font-medium inline-flex items-center justify-center gap-1.5 transition-colors cursor-pointer"
        >
          <Loader2 v-if="saving" class="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
          <Plus v-else class="w-3.5 h-3.5" aria-hidden="true" />
          保存并同步至个人私有知识库
        </button>
      </div>

      <!-- 筛选栏 -->
      <div class="px-4 py-2 border-b border-line bg-paper flex items-center gap-1 text-[11px]">
        <button
          type="button"
          @click="filterType = 'ALL'"
          :class="[
            'px-2.5 py-1 rounded-md transition-colors cursor-pointer',
            filterType === 'ALL'
              ? 'bg-surface border border-line text-ink font-medium'
              : 'text-ink-3 hover:text-ink',
          ]"
        >
          全部 <span class="font-mono tabular-nums">({{ notes.length }})</span>
        </button>
        <button
          type="button"
          @click="filterType = 'NOTE'"
          :class="[
            'px-2.5 py-1 rounded-md transition-colors cursor-pointer',
            filterType === 'NOTE'
              ? 'bg-surface border border-line text-mineral font-medium'
              : 'text-ink-3 hover:text-ink',
          ]"
        >
          笔记 <span class="font-mono tabular-nums">({{ noteCount }})</span>
        </button>
        <button
          type="button"
          @click="filterType = 'WRONG_QUESTION'"
          :class="[
            'px-2.5 py-1 rounded-md transition-colors cursor-pointer',
            filterType === 'WRONG_QUESTION'
              ? 'bg-surface border border-line text-ochre font-medium'
              : 'text-ink-3 hover:text-ink',
          ]"
        >
          错题本 <span class="font-mono tabular-nums">({{ wrongCount }})</span>
        </button>
      </div>

      <!-- 笔记清单 -->
      <div class="flex-1 overflow-y-auto p-4 space-y-3 bg-paper/55">
        <div v-if="loading" class="text-center py-10 text-xs text-ink-3">加载中…</div>
        <div
          v-else-if="filteredNotes.length === 0"
          class="text-center py-12 text-xs text-ink-3 space-y-2"
        >
          <AlertCircle class="w-5 h-5 mx-auto opacity-60" aria-hidden="true" />
          <div>当前筛选下还没有个人笔记或错题记录</div>
        </div>
        <article
          v-for="n in filteredNotes"
          :key="n.id"
          :class="[
            'rounded-lg border border-line border-l-2 bg-surface p-3.5 space-y-2',
            n.noteType === 'WRONG_QUESTION' ? 'border-l-ochre' : 'border-l-mineral',
          ]"
        >
          <div class="flex items-start justify-between gap-2">
            <div class="flex items-center gap-1.5 min-w-0">
              <span
                :class="[
                  'px-1.5 py-px rounded-[3px] text-[10px] font-medium shrink-0',
                  n.noteType === 'WRONG_QUESTION'
                    ? 'bg-ochre-soft text-ochre'
                    : 'bg-mineral-soft text-mineral',
                ]"
              >
                {{ n.noteType === 'WRONG_QUESTION' ? '错题本' : '笔记' }}
              </span>
              <h4 class="text-xs font-semibold text-ink truncate">{{ n.title }}</h4>
            </div>
            <button
              type="button"
              @click="handleDelete(n.id)"
              class="p-0.5 text-ink-3 hover:text-crimson transition-colors cursor-pointer shrink-0"
              title="删除并同步清理私有向量切片"
              aria-label="删除笔记"
            >
              <Trash2 class="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          </div>
          <p class="text-xs text-ink-2 leading-relaxed whitespace-pre-wrap">
            {{ n.content }}
          </p>
          <div class="flex items-center justify-between text-[10.5px] text-ink-3 pt-1.5 border-t border-line">
            <span
              :class="[
                'inline-flex items-center gap-1',
                n.synced ? 'text-celadon' : 'text-ochre',
              ]"
            >
              <ShieldCheck class="w-3 h-3" aria-hidden="true" />
              {{ n.synced ? '已同步私有向量库' : '异步同步中…' }}
            </span>
            <span class="font-mono tabular-nums">小节 #{{ n.lessonId }}</span>
          </div>
        </article>
      </div>
    </div>
  </div>
</template>
