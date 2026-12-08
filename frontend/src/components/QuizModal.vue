<script setup lang="ts">
import { ref, onMounted } from 'vue';
import {
  X,
  Sparkles,
  CheckCircle2,
  XCircle,
  Loader2,
  BookmarkPlus,
  Check,
  RefreshCw,
} from 'lucide-vue-next';
import { api, type QuizQuestion, type QuizGradeResult } from '../api/client';

const props = defineProps<{
  userId: number;
  courseId: number;
  lessonId: number;
  lessonTitle: string;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'note-saved'): void;
}>();

const loading = ref(true);
const grading = ref(false);
const error = ref('');
const questions = ref<QuizQuestion[]>([]);
const answers = ref<Record<string, string>>({});
const gradeResult = ref<QuizGradeResult | null>(null);
const savedNoteIds = ref<Set<number>>(new Set());

const loadQuiz = async () => {
  loading.value = true;
  error.value = '';
  gradeResult.value = null;
  answers.value = {};
  savedNoteIds.value = new Set();
  try {
    const res = await api.generateQuiz(props.userId, props.courseId, props.lessonId);
    questions.value = res.questions;
  } catch (e: any) {
    error.value = e?.message || '生成随堂自测失败';
  } finally {
    loading.value = false;
  }
};

onMounted(() => loadQuiz());

const handleSubmit = async () => {
  grading.value = true;
  try {
    gradeResult.value = await api.gradeQuiz(props.userId, questions.value, answers.value);
  } catch (e: any) {
    error.value = e?.message || '批改失败';
  } finally {
    grading.value = false;
  }
};

const saveToWrongBook = async (item: QuizGradeResult['results'][0]) => {
  await api.createNote(props.userId, {
    courseId: props.courseId,
    lessonId: props.lessonId,
    noteType: 'WRONG_QUESTION',
    title: item.mistakeNoteTitle,
    content: item.mistakeNoteContent,
  });
  savedNoteIds.value = new Set([...savedNoteIds.value, item.id]);
  emit('note-saved');
};
</script>

<template>
  <div class="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-center justify-center p-4">
    <div
      class="w-full max-w-2xl max-h-[86vh] rounded-3xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-950 shadow-2xl flex flex-col overflow-hidden"
    >
      <!-- Header -->
      <div
        class="px-6 py-4 border-b border-[#e6e5e0] dark:border-zinc-800 flex items-center justify-between"
      >
        <div class="flex items-center gap-2.5">
          <div
            class="w-8 h-8 rounded-xl bg-indigo-50 dark:bg-indigo-950 text-indigo-600 dark:text-indigo-400 flex items-center justify-center"
          >
            <Sparkles class="w-4 h-4" />
          </div>
          <div>
            <h3 class="text-sm font-bold text-zinc-900 dark:text-zinc-50">
              AI 随堂自测 · {{ lessonTitle }}
            </h3>
            <p class="text-[11px] text-zinc-400">
              基于本节讲义实时出题，错题可一键沉淀至个人私有向量库
            </p>
          </div>
        </div>
        <button
          @click="emit('close')"
          class="p-1.5 rounded-lg text-zinc-400 hover:text-zinc-800 dark:hover:text-zinc-200 cursor-pointer"
        >
          <X class="w-4 h-4" />
        </button>
      </div>

      <!-- Body -->
      <div class="flex-1 overflow-y-auto p-6 space-y-5">
        <div v-if="loading" class="py-16 flex flex-col items-center justify-center gap-3 text-zinc-500">
          <Loader2 class="w-7 h-7 animate-spin text-indigo-600" />
          <div class="text-xs">DeepSeek 正在研读本节讲义并生成 3 道针对性考题...</div>
        </div>

        <div
          v-else-if="error"
          class="p-4 rounded-2xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-900 text-xs text-rose-700 dark:text-rose-300 space-y-2"
        >
          <div>{{ error }}</div>
          <button
            @click="loadQuiz"
            class="px-3 py-1.5 rounded-lg bg-rose-600 text-white text-xs font-medium cursor-pointer"
          >
            重新生成
          </button>
        </div>

        <template v-else>
          <!-- Score Banner -->
          <div
            v-if="gradeResult"
            class="p-4 rounded-2xl bg-gradient-to-r from-indigo-50 to-violet-50 dark:from-indigo-950/60 dark:to-violet-950/60 border border-indigo-200/70 dark:border-indigo-800 flex items-center justify-between"
          >
            <div>
              <div class="text-xs font-semibold text-indigo-700 dark:text-indigo-300">
                本节自测完成！得分：{{ gradeResult.score }} / {{ gradeResult.total }}（正确率 {{ gradeResult.accuracyPercent }}%）
              </div>
              <div class="text-[11px] text-zinc-500 dark:text-zinc-400 mt-0.5">
                将错题或薄弱点收入「个人错题本」后，AI 助教下次答疑会自动联动提醒（仅本人可见）
              </div>
            </div>
            <button
              @click="loadQuiz"
              class="px-3 py-1.5 rounded-xl bg-white dark:bg-zinc-900 border border-indigo-200 dark:border-indigo-800 text-xs font-medium text-indigo-600 dark:text-indigo-300 flex items-center gap-1 cursor-pointer shrink-0"
            >
              <RefreshCw class="w-3.5 h-3.5" />
              再出一套
            </button>
          </div>

          <!-- Questions -->
          <div
            v-for="(q, idx) in questions"
            :key="q.id"
            class="rounded-2xl border border-[#e6e5e0] dark:border-zinc-800 bg-[#faf9f6] dark:bg-zinc-900/60 p-4 space-y-3"
          >
            <div class="flex items-start justify-between gap-2">
              <div class="text-xs font-semibold text-zinc-900 dark:text-zinc-100 leading-relaxed">
                <span
                  class="inline-block mr-2 px-1.5 py-0.5 rounded bg-indigo-100 dark:bg-indigo-950 text-indigo-700 dark:text-indigo-300 text-[10px]"
                >
                  {{ q.type === 'SINGLE_CHOICE' ? '单选' : '实战简答' }} {{ idx + 1 }}
                </span>
                {{ q.question }}
              </div>
              <span
                class="px-2 py-0.5 rounded-full bg-zinc-200/70 dark:bg-zinc-800 text-[10px] text-zinc-500 shrink-0"
              >
                {{ q.knowledgePoint }}
              </span>
            </div>

            <!-- Options for single choice -->
            <div v-if="q.type === 'SINGLE_CHOICE'" class="space-y-1.5">
              <label
                v-for="opt in q.options"
                :key="opt"
                :class="[
                  'flex items-center gap-2.5 px-3 py-2 rounded-xl border text-xs transition-colors cursor-pointer',
                  answers[String(q.id)] === opt.slice(0, 1)
                    ? 'border-indigo-500 bg-indigo-50/70 dark:bg-indigo-950/60 text-indigo-900 dark:text-indigo-100 font-medium'
                    : 'border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-950 text-zinc-700 dark:text-zinc-300 hover:border-indigo-300',
                ]"
              >
                <input
                  type="radio"
                  :name="`q-${q.id}`"
                  :value="opt.slice(0, 1)"
                  :disabled="Boolean(gradeResult)"
                  v-model="answers[String(q.id)]"
                  class="accent-indigo-600"
                />
                <span>{{ opt }}</span>
              </label>
            </div>

            <!-- Textarea for short answer -->
            <textarea
              v-else
              v-model="answers[String(q.id)]"
              :disabled="Boolean(gradeResult)"
              rows="3"
              placeholder="结合本节讲义写下你的核心思路..."
              class="w-full rounded-xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-950 p-3 text-xs text-zinc-800 dark:text-zinc-100 focus:outline-none focus:border-indigo-400"
            />

            <!-- Per-question grading result -->
            <template v-if="gradeResult">
              <div
                v-for="r in gradeResult.results.filter((x) => x.id === q.id)"
                :key="r.id"
                :class="[
                  'p-3 rounded-xl border text-xs space-y-2',
                  r.correct
                    ? 'bg-emerald-50/70 dark:bg-emerald-950/30 border-emerald-200 dark:border-emerald-900'
                    : 'bg-amber-50/80 dark:bg-amber-950/30 border-amber-200 dark:border-amber-900',
                ]"
              >
                <div class="flex items-center justify-between gap-2">
                  <div
                    :class="[
                      'font-semibold flex items-center gap-1.5',
                      r.correct ? 'text-emerald-700 dark:text-emerald-300' : 'text-amber-800 dark:text-amber-300',
                    ]"
                  >
                    <CheckCircle2 v-if="r.correct" class="w-4 h-4" />
                    <XCircle v-else class="w-4 h-4" />
                    {{ r.correct ? '回答正确！' : `参考答案：${r.correctAnswer}` }}
                  </div>
                  <button
                    @click="saveToWrongBook(r)"
                    :disabled="savedNoteIds.has(r.id)"
                    :class="[
                      'px-2.5 py-1 rounded-lg text-[11px] font-medium flex items-center gap-1 cursor-pointer transition-colors',
                      savedNoteIds.has(r.id)
                        ? 'bg-purple-100 dark:bg-purple-950 text-purple-700 dark:text-purple-300'
                        : 'bg-purple-600 hover:bg-purple-700 text-white',
                    ]"
                  >
                    <Check v-if="savedNoteIds.has(r.id)" class="w-3 h-3" />
                    <BookmarkPlus v-else class="w-3 h-3" />
                    {{ savedNoteIds.has(r.id) ? '已收入私有错题本' : '收入个人错题本' }}
                  </button>
                </div>
                <p class="text-zinc-600 dark:text-zinc-300 leading-relaxed">{{ r.explanation }}</p>
              </div>
            </template>
          </div>
        </template>
      </div>

      <!-- Footer -->
      <div
        v-if="!loading && !error && !gradeResult"
        class="px-6 py-3.5 border-t border-[#e6e5e0] dark:border-zinc-800 flex justify-end gap-2"
      >
        <button
          @click="emit('close')"
          class="px-4 py-2 rounded-xl border border-[#e6e5e0] dark:border-zinc-800 text-xs text-zinc-600 dark:text-zinc-300 cursor-pointer"
        >
          稍后再测
        </button>
        <button
          @click="handleSubmit"
          :disabled="grading"
          class="px-5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold flex items-center gap-1.5 cursor-pointer"
        >
          <Loader2 v-if="grading" class="w-3.5 h-3.5 animate-spin" />
          提交并由 AI 批改
        </button>
      </div>
    </div>
  </div>
</template>
