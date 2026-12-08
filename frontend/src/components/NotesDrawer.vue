<script setup lang="ts">
import { ref, watch } from 'vue';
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
const title = ref('');
const content = ref('');

const loadNotes = async () => {
  loading.value = true;
  try {
    notes.value = await api.listNotes(props.userId);
  } finally {
    loading.value = false;
  }
};

watch(() => props.userId, () => loadNotes(), { immediate: true });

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
  <div class="fixed inset-0 z-50 bg-black/35 backdrop-blur-xs flex justify-end">
    <div
      class="w-full max-w-md h-full bg-white dark:bg-zinc-950 border-l border-[#e6e5e0] dark:border-zinc-800 shadow-2xl flex flex-col"
    >
      <div class="px-5 py-4 border-b border-[#e6e5e0] dark:border-zinc-800 flex items-center justify-between">
        <div>
          <h3 class="text-sm font-bold text-zinc-900 dark:text-zinc-50 flex items-center gap-1.5">
            <BookMarked class="w-4 h-4 text-purple-600" />
            个人笔记与错题本（私有隔离）
          </h3>
          <p class="text-[11px] text-zinc-400 mt-0.5">
            按 <code class="text-purple-500">owner_user_id={{ userId }}</code> 隔离入库，仅本人提问可召回
          </p>
        </div>
        <button
          @click="emit('close')"
          class="p-1.5 rounded-lg text-zinc-400 hover:text-zinc-800 dark:hover:text-zinc-200 cursor-pointer"
        >
          <X class="w-4 h-4" />
        </button>
      </div>

      <!-- Add Form -->
      <div class="p-4 border-b border-[#e6e5e0] dark:border-zinc-800 bg-[#faf9f6] dark:bg-zinc-900/60 space-y-2.5">
        <div class="flex items-center gap-2">
          <button
            @click="noteType = 'NOTE'"
            :class="[
              'px-2.5 py-1 rounded-lg text-[11px] font-medium cursor-pointer transition-colors',
              noteType === 'NOTE'
                ? 'bg-indigo-600 text-white'
                : 'bg-white dark:bg-zinc-900 border border-[#e6e5e0] dark:border-zinc-800 text-zinc-600 dark:text-zinc-300',
            ]"
          >
            学习笔记
          </button>
          <button
            @click="noteType = 'WRONG_QUESTION'"
            :class="[
              'px-2.5 py-1 rounded-lg text-[11px] font-medium cursor-pointer transition-colors',
              noteType === 'WRONG_QUESTION'
                ? 'bg-purple-600 text-white'
                : 'bg-white dark:bg-zinc-900 border border-[#e6e5e0] dark:border-zinc-800 text-zinc-600 dark:text-zinc-300',
            ]"
          >
            错题复盘
          </button>
          <span class="text-[10px] text-zinc-400 truncate ml-auto">关联：{{ lessonTitle }}</span>
        </div>

        <input
          v-model="title"
          placeholder="标题（例如：Redisson 看门狗易错点）"
          class="w-full px-3 py-2 rounded-xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-950 text-xs focus:outline-none focus:border-purple-400"
        />
        <textarea
          v-model="content"
          rows="3"
          placeholder="记录你的理解、易错点或面试口述总结，保存后自动异步同步到私有向量库..."
          class="w-full px-3 py-2 rounded-xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-950 text-xs focus:outline-none focus:border-purple-400 resize-none"
        />
        <button
          @click="handleCreate"
          :disabled="saving || !title.trim() || !content.trim()"
          class="w-full py-2 rounded-xl bg-purple-600 hover:bg-purple-700 disabled:opacity-40 text-white text-xs font-semibold flex items-center justify-center gap-1.5 cursor-pointer"
        >
          <Loader2 v-if="saving" class="w-3.5 h-3.5 animate-spin" />
          <Plus v-else class="w-3.5 h-3.5" />
          保存并同步至个人私有知识库
        </button>
      </div>

      <!-- List -->
      <div class="flex-1 overflow-y-auto p-4 space-y-3">
        <div v-if="loading" class="text-center py-8 text-xs text-zinc-400">加载中...</div>
        <div v-else-if="notes.length === 0" class="text-center py-10 text-xs text-zinc-400 space-y-1">
          <AlertCircle class="w-6 h-6 mx-auto opacity-50" />
          <div>当前账号还没有个人笔记或错题记录</div>
        </div>
        <div
          v-for="n in notes"
          :key="n.id"
          class="rounded-2xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 p-3.5 space-y-2"
        >
          <div class="flex items-start justify-between gap-2">
            <div class="flex items-center gap-1.5 min-w-0">
              <span
                :class="[
                  'px-1.5 py-0.5 rounded text-[10px] font-semibold shrink-0',
                  n.noteType === 'WRONG_QUESTION'
                    ? 'bg-purple-50 dark:bg-purple-950 text-purple-700 dark:text-purple-300'
                    : 'bg-indigo-50 dark:bg-indigo-950 text-indigo-700 dark:text-indigo-300',
                ]"
              >
                {{ n.noteType === 'WRONG_QUESTION' ? '错题本' : '笔记' }}
              </span>
              <span class="text-xs font-semibold text-zinc-900 dark:text-zinc-100 truncate">
                {{ n.title }}
              </span>
            </div>
            <button
              @click="handleDelete(n.id)"
              class="text-zinc-400 hover:text-rose-500 cursor-pointer shrink-0"
              title="删除并同步清理私有向量切片"
            >
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
          <p class="text-xs text-zinc-600 dark:text-zinc-400 leading-relaxed whitespace-pre-wrap">
            {{ n.content }}
          </p>
          <div class="flex items-center justify-between text-[10px] text-zinc-400 pt-1">
            <span class="flex items-center gap-1 text-emerald-600 dark:text-emerald-400">
              <ShieldCheck class="w-3 h-3" />
              {{ n.synced ? '已同步私有向量库' : '异步同步中...' }}
            </span>
            <span>小节 #{{ n.lessonId }}</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
