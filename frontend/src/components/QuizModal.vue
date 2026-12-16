<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue';
import {
  X,
  GraduationCap,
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
const gradeError = ref('');
const error = ref('');
const questions = ref<QuizQuestion[]>([]);
const truncationNotice = ref<string | null>(null);
const answers = ref<Record<string, string>>({});
const gradeResult = ref<QuizGradeResult | null>(null);
const savedNoteIds = ref<Set<number>>(new Set());

const loadQuiz = async () => {
  loading.value = true;
  error.value = '';
  gradeResult.value = null;
  truncationNotice.value = null;
  answers.value = {};
  savedNoteIds.value = new Set();
  try {
    const res = await api.generateQuiz(props.userId, props.courseId, props.lessonId);
    questions.value = res.questions;
    truncationNotice.value = res.truncationNotice ?? null;
  } catch (e: any) {
    error.value = e?.message || '生成随堂自测失败';
  } finally {
    loading.value = false;
  }
};

const onKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Escape') emit('close');
};

onMounted(() => {
  loadQuiz();
  document.addEventListener('keydown', onKeydown);
});
onUnmounted(() => {
  document.removeEventListener('keydown', onKeydown);
});

const handleSubmit = async () => {
  gradeError.value = '';
  grading.value = true;
  try {
    gradeResult.value = await api.gradeQuiz(props.userId, questions.value, answers.value);
  } catch (e: any) {
    gradeError.value = e?.message || '批改失败';
  } finally {
    grading.value = false;
  }
};

const saveToWrongBook = async (item: QuizGradeResult['results'][0]) => {
  if (item.pending || item.correct !== false || !item.mistakeNoteTitle || !item.mistakeNoteContent) {
    return;
  }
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
  <div
    class="fixed inset-0 z-60 bg-scrim backdrop-blur-[2px] flex items-center justify-center p-4"
    @click.self="emit('close')"
  >
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="quiz-modal-title"
      class="animate-modal-in w-full max-w-2xl max-h-[86dvh] rounded-xl border border-line border-t-2 border-t-vermilion bg-surface shadow-[0_24px_64px_-20px_rgba(28,26,22,0.45)] flex flex-col overflow-hidden"
    >
      <!-- 抬头 -->
      <div class="px-6 py-4 border-b border-line flex items-center justify-between gap-4">
        <div class="flex items-center gap-3 min-w-0">
          <div
            aria-hidden="true"
            class="w-9 h-9 rounded-lg bg-vermilion-soft border border-vermilion/25 text-vermilion flex items-center justify-center shrink-0"
          >
            <GraduationCap class="w-4 h-4" />
          </div>
          <div class="min-w-0">
            <h3 id="quiz-modal-title" class="font-serif text-[16px] font-bold text-ink truncate">
              随堂自测 · {{ lessonTitle }}
            </h3>
            <p class="text-[11px] text-ink-3 mt-0.5">
              基于本节讲义实时命题，错题可一键沉淀至个人私有向量库
            </p>
          </div>
        </div>
        <button
          type="button"
          @click="emit('close')"
          aria-label="关闭随堂自测"
          class="p-1.5 rounded-md text-ink-3 hover:text-ink hover:bg-paper-2 transition-colors cursor-pointer shrink-0"
        >
          <X class="w-4 h-4" aria-hidden="true" />
        </button>
      </div>

      <!-- 试题主体 -->
      <div class="flex-1 overflow-y-auto px-6 py-5 space-y-5 bg-paper/45">
        <div
          v-if="loading"
          role="status"
          aria-busy="true"
          class="py-16 flex flex-col items-center justify-center gap-3 text-ink-3"
        >
          <Loader2 class="w-6 h-6 animate-spin text-vermilion" aria-hidden="true" />
          <div class="text-xs">正在研读本节讲义并拟定 3 道针对性考题…</div>
        </div>

        <div
          v-else-if="error"
          role="alert"
          class="p-4 rounded-lg border border-crimson/35 bg-crimson-soft text-xs text-crimson space-y-3"
        >
          <div class="leading-relaxed">{{ error }}</div>
          <button
            type="button"
            @click="loadQuiz"
            class="h-8 px-3.5 rounded-md bg-ink text-paper hover:bg-vermilion hover:text-white text-xs font-medium transition-colors cursor-pointer"
          >
            重新生成试题
          </button>
        </div>

        <template v-else>
          <!-- 长文截断提示 -->
          <div
            v-if="truncationNotice"
            role="note"
            class="px-3.5 py-2.5 rounded-lg border border-ochre/35 bg-ochre-soft/55 text-[11.5px] text-ink-2 leading-relaxed"
          >
            {{ truncationNotice }}
          </div>

          <!-- 批改成绩账单 -->
          <div
            v-if="gradeResult"
            class="p-4 rounded-lg border border-line bg-surface flex flex-wrap items-center justify-between gap-4"
            :class="
              (gradeResult.accuracyPercent ?? 0) >= 60
                ? 'border-l-2 border-l-celadon'
                : 'border-l-2 border-l-ochre'
            "
          >
            <div class="space-y-1">
              <div class="flex items-baseline gap-2.5">
                <span class="font-serif text-lg font-bold text-ink tabular-nums">
                  得分 {{ gradeResult.score }} / {{ gradeResult.total }}
                </span>
                <span
                  :class="[
                    'font-mono text-xs font-semibold px-1.5 py-px rounded-[4px] tabular-nums',
                    (gradeResult.accuracyPercent ?? 0) >= 60
                      ? 'bg-celadon-soft text-celadon'
                      : 'bg-ochre-soft text-ochre',
                  ]"
                >
                  {{ gradeResult.total ? '正确率 ' + gradeResult.accuracyPercent + '%' : '暂无评分' }}
                  <span v-if="gradeResult.pendingCount"> · {{ gradeResult.pendingCount }} 题待批改</span>
                </span>
              </div>
              <div class="text-[11px] text-ink-3">
                将薄弱项收入「个人错题本」后，AI 助教下次答疑会自动联动提醒（仅本人可见）
              </div>
            </div>

            <button
              type="button"
              @click="loadQuiz"
              class="h-8 px-3 rounded-md border border-line-strong bg-paper hover:border-vermilion hover:text-vermilion text-xs font-medium text-ink inline-flex items-center gap-1.5 transition-colors cursor-pointer shrink-0"
            >
              <RefreshCw class="w-3.5 h-3.5" aria-hidden="true" />
              再出一套
            </button>
          </div>

          <!-- 题目列表 -->
          <div
            v-for="(q, idx) in questions"
            :key="q.id"
            class="rounded-lg border border-line bg-surface p-4 space-y-3.5"
          >
            <div class="flex items-start justify-between gap-3">
              <div class="text-[13px] font-medium text-ink leading-relaxed">
                <span
                  class="inline-flex items-center gap-1 mr-2 px-1.5 py-0.5 rounded-[4px] border border-vermilion/30 bg-vermilion-soft text-vermilion-ink text-[10.5px] font-mono tabular-nums"
                >
                  {{ String(idx + 1).padStart(2, '0') }} ·
                  {{ q.type === 'SINGLE_CHOICE' ? '单选' : '简答' }}
                </span>
                {{ q.question }}
              </div>
              <span
                class="px-2 py-0.5 rounded-[4px] border border-line bg-paper-2 text-[10.5px] text-ink-3 shrink-0"
              >
                {{ q.knowledgePoint }}
              </span>
            </div>

            <!-- 单选题选项 -->
            <div v-if="q.type === 'SINGLE_CHOICE'" class="space-y-1.5">
              <label
                v-for="opt in q.options"
                :key="opt"
                :class="[
                  'flex items-center gap-2.5 px-3 py-2 rounded-md border text-xs transition-colors cursor-pointer',
                  answers[String(q.id)] === opt.slice(0, 1)
                    ? 'border-vermilion bg-vermilion-soft/70 text-ink font-medium'
                    : 'border-line bg-paper hover:border-line-strong text-ink-2',
                  gradeResult ? 'opacity-90 cursor-default' : '',
                ]"
              >
                <input
                  type="radio"
                  :name="`q-${q.id}`"
                  :value="opt.slice(0, 1)"
                  :disabled="Boolean(gradeResult)"
                  v-model="answers[String(q.id)]"
                  class="accent-[var(--vermilion)]"
                />
                <span class="leading-relaxed">{{ opt }}</span>
              </label>
            </div>

            <!-- 简答题输入 -->
            <textarea
              v-else
              v-model="answers[String(q.id)]"
              :disabled="Boolean(gradeResult)"
              rows="3"
              aria-label="简答题作答"
              placeholder="结合本节讲义写下你的核心思路…"
              class="w-full rounded-md border border-line bg-paper p-3 text-xs text-ink placeholder:text-ink-3 focus:outline-none focus:border-vermilion leading-relaxed resize-y"
            />

            <!-- 逐题解析 -->
            <template v-if="gradeResult">
              <div
                v-for="r in gradeResult.results.filter((x) => x.id === q.id)"
                :key="r.id"
                :class="[
                  'p-3.5 rounded-md border border-l-2 text-xs space-y-2',
                  r.correct
                    ? 'border-celadon/30 border-l-celadon bg-celadon-soft/60'
                    : 'border-ochre/35 border-l-ochre bg-ochre-soft/60',
                ]"
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div
                    :class="[
                      'font-semibold inline-flex items-center gap-1.5',
                      r.correct ? 'text-celadon' : 'text-ochre',
                    ]"
                  >
                    <CheckCircle2 v-if="r.correct" class="w-4 h-4" aria-hidden="true" />
                    <XCircle v-else-if="!r.pending" class="w-4 h-4" aria-hidden="true" />
                    {{ r.pending ? '待批改' : r.correct ? '回答正确' : `参考答案：${r.correctAnswer}` }}
                  </div>
                  <button
                    type="button"
                    v-if="r.correct === false"
                    @click="saveToWrongBook(r)"
                    :disabled="savedNoteIds.has(r.id)"
                    :class="[
                      'h-7 px-2.5 rounded-md text-[11px] font-medium inline-flex items-center gap-1 transition-colors cursor-pointer',
                      savedNoteIds.has(r.id)
                        ? 'border border-mineral/35 bg-mineral-soft text-mineral cursor-default'
                        : 'bg-mineral text-white hover:opacity-90',
                    ]"
                  >
                    <Check v-if="savedNoteIds.has(r.id)" class="w-3 h-3" aria-hidden="true" />
                    <BookmarkPlus v-else class="w-3 h-3" aria-hidden="true" />
                    {{ savedNoteIds.has(r.id) ? '已收入私有错题本' : '收入个人错题本' }}
                  </button>
                </div>
                <p class="text-ink-2 leading-relaxed">{{ r.explanation }}</p>
              </div>
            </template>
          </div>
        </template>
      </div>

      <!-- 底部提交栏 -->
      <div
        v-if="!loading && !error && (!gradeResult || gradeResult.pendingCount)"
        class="px-6 py-3.5 border-t border-line bg-surface flex items-center justify-end gap-2.5"
      >
        <button
          type="button"
          @click="emit('close')"
          class="h-9 px-4 rounded-lg border border-line bg-paper text-xs font-medium text-ink-2 hover:border-line-strong hover:text-ink transition-colors cursor-pointer"
        >
          稍后再测
        </button>
        <span v-if="gradeError" role="alert">{{ gradeError }}</span>
        <button
          type="button"
          @click="handleSubmit"
          :disabled="grading"
          class="h-9 px-5 rounded-lg bg-ink text-paper hover:bg-vermilion hover:text-white disabled:opacity-45 text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer"
        >
          <Loader2 v-if="grading" class="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
          {{ gradeResult ? '重试批改' : '提交并由 AI 批改' }}
        </button>
      </div>
    </div>
  </div>
</template>
