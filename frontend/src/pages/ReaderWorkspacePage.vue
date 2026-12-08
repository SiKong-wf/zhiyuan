<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from 'vue';
import {
  CheckCircle2,
  Circle,
  Lock,
  Clock,
  Sparkles,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  ArrowRight,
  Unlock,
  GraduationCap,
  BookMarked,
} from 'lucide-vue-next';
import {
  api,
  type CourseDetail,
  type LessonDetail,
  type SourceCitation,
} from '../api/client';
import { renderArticleMarkdown } from '../utils/markdown';
import AiTutorDock from '../components/AiTutorDock.vue';
import QuizModal from '../components/QuizModal.vue';
import NotesDrawer from '../components/NotesDrawer.vue';

const props = defineProps<{
  userId: number;
  courseId: number;
  lessonId: number;
  pendingAnchor: string | null;
}>();

const emit = defineEmits<{
  (e: 'clear-pending-anchor'): void;
  (e: 'select-lesson', courseId: number, lessonId: number, anchor?: string): void;
  (e: 'toggle-purchase', courseId: number, purchased: boolean): void;
  (e: 'breadcrumb-change', b: { courseTitle: string; lessonTitle: string }): void;
}>();

const course = ref<CourseDetail | null>(null);
const lesson = ref<LessonDetail | null>(null);
const leftOpen = ref(true);
const rightOpen = ref(true);
const quizOpen = ref(false);
const notesOpen = ref(false);
const readPercent = ref(0);
const activeHeading = ref('');
const selectedText = ref('');
const selectionBubble = ref<{ text: string; x: number; y: number } | null>(null);

const scrollContainerRef = ref<HTMLElement | null>(null);
const articleRef = ref<HTMLElement | null>(null);
let heartbeatTimer: number | null = null;

const renderedHtml = computed(() => renderArticleMarkdown(lesson.value?.markdownContent || ''));

const chapters = computed(() => {
  if (!course.value) return [];
  const map = new Map<
    number,
    { chapterId: number; chapterTitle: string; lessons: CourseDetail['lessons'] }
  >();
  for (const l of course.value.lessons) {
    if (!map.has(l.chapterId)) {
      map.set(l.chapterId, { chapterId: l.chapterId, chapterTitle: l.chapterTitle, lessons: [] });
    }
    map.get(l.chapterId)!.lessons.push(l);
  }
  return Array.from(map.values());
});

const nextLesson = computed(() => {
  if (!course.value) return null;
  const idx = course.value.lessons.findIndex((l) => l.id === props.lessonId);
  return idx >= 0 && idx < course.value.lessons.length - 1 ? course.value.lessons[idx + 1] : null;
});

const coursePct = computed(() =>
  course.value && course.value.totalLessons > 0
    ? Math.round((course.value.completedLessons / course.value.totalLessons) * 100)
    : 0
);

const highlightAnchor = (anchorId: string) => {
  const container = articleRef.value;
  if (!container) return;
  const target = container.querySelector<HTMLElement>(`[id="${CSS.escape(anchorId)}"]`);
  if (target) {
    target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    target.classList.remove('cite-highlight');
    void target.offsetWidth;
    target.classList.add('cite-highlight');
  }
};

const fireHeartbeat = (deltaSeconds: number) => {
  if (!lesson.value || lesson.value.locked) return;
  api
    .sendHeartbeat(props.userId, {
      courseId: props.courseId,
      lessonId: props.lessonId,
      readPercent: readPercent.value,
      activeHeading: activeHeading.value || lesson.value.title,
      deltaSeconds,
    })
    .catch(() => {});
};

const setupHeartbeat = () => {
  if (heartbeatTimer) window.clearInterval(heartbeatTimer);
  if (!lesson.value || lesson.value.locked) return;
  fireHeartbeat(2);
  heartbeatTimer = window.setInterval(() => fireHeartbeat(15), 15000);
};

const loadData = async () => {
  const [c, l] = await Promise.all([
    api.getCourseDetail(props.userId, props.courseId),
    api.getLessonDetail(props.userId, props.courseId, props.lessonId),
  ]);
  course.value = c;
  lesson.value = l;
  readPercent.value = l.readPercent || 0;
  activeHeading.value = l.title;
  emit('breadcrumb-change', { courseTitle: c.title, lessonTitle: l.title });
  setupHeartbeat();

  await nextTick();
  if (props.pendingAnchor && !l.locked) {
    setTimeout(() => {
      if (props.pendingAnchor) highlightAnchor(props.pendingAnchor);
      emit('clear-pending-anchor');
    }, 180);
  } else {
    scrollContainerRef.value?.scrollTo({ top: 0 });
  }
};

watch(
  () => [props.userId, props.courseId, props.lessonId],
  () => {
    loadData();
  },
  { immediate: true }
);

onUnmounted(() => {
  if (heartbeatTimer) window.clearInterval(heartbeatTimer);
});

const handleScroll = () => {
  const el = scrollContainerRef.value;
  if (!el || !lesson.value || lesson.value.locked) return;
  const scrollable = el.scrollHeight - el.clientHeight;
  readPercent.value =
    scrollable > 0 ? Math.min(100, Math.round((el.scrollTop / scrollable) * 100)) : 100;

  let currentHead = lesson.value.title;
  if (articleRef.value) {
    const headings = articleRef.value.querySelectorAll<HTMLElement>('h1, h2, h3');
    const containerTop = el.getBoundingClientRect().top;
    headings.forEach((h) => {
      if (h.getBoundingClientRect().top - containerTop <= 130) {
        currentHead = h.textContent || currentHead;
      }
    });
  }
  activeHeading.value = currentHead;
};

const handleMouseUp = () => {
  if (!lesson.value || lesson.value.locked) return;
  const sel = window.getSelection();
  const text = sel?.toString().trim() || '';
  if (text.length >= 4 && sel && sel.rangeCount > 0) {
    const rect = sel.getRangeAt(0).getBoundingClientRect();
    selectionBubble.value = {
      text: text.slice(0, 320),
      x: rect.left + rect.width / 2,
      y: rect.top - 10,
    };
  } else {
    selectionBubble.value = null;
  }
};

const handleArticleClick = (e: MouseEvent) => {
  const btn = (e.target as HTMLElement).closest<HTMLButtonElement>('[data-copy-code]');
  if (!btn) return;
  const code = btn.parentElement?.nextElementSibling?.textContent || '';
  navigator.clipboard.writeText(code);
  const old = btn.textContent;
  btn.textContent = '已复制 ✓';
  setTimeout(() => (btn.textContent = old), 1600);
};

const pickSelectionForAi = () => {
  if (!selectionBubble.value) return;
  selectedText.value = selectionBubble.value.text;
  rightOpen.value = true;
  selectionBubble.value = null;
  window.getSelection()?.removeAllRanges();
};

const handleToggleComplete = async () => {
  if (!lesson.value) return;
  await api.markCompleted(props.userId, props.courseId, props.lessonId, !lesson.value.isCompleted);
  await loadData();
};

const handleJumpToCitation = (src: SourceCitation) => {
  if (src.courseId === props.courseId && src.lessonId === props.lessonId) {
    highlightAnchor(src.anchorId);
  } else {
    emit('select-lesson', src.courseId, src.lessonId, src.anchorId);
  }
};

const handleUnlockCurrent = async () => {
  emit('toggle-purchase', props.courseId, true);
  setTimeout(() => loadData(), 350);
};

onMounted(() => {});
</script>

<template>
  <div class="h-[calc(100vh-3.5rem)] flex overflow-hidden relative">
    <!-- Left Course Tree Sidebar -->
    <aside
      v-if="leftOpen"
      class="w-[272px] shrink-0 border-r border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-950 flex flex-col"
    >
      <div class="p-4 border-b border-[#e6e5e0] dark:border-zinc-800 space-y-3">
        <div class="flex items-start justify-between gap-2">
          <h2 class="text-sm font-bold text-zinc-900 dark:text-zinc-100 leading-snug">
            {{ course?.title }}
          </h2>
          <button
            @click="leftOpen = false"
            class="p-1 rounded-lg text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200 cursor-pointer"
            title="收起目录"
          >
            <PanelLeftClose class="w-4 h-4" />
          </button>
        </div>
        <div class="space-y-1.5">
          <div class="flex items-center justify-between text-[11px] text-zinc-500">
            <span>课程掌握度</span>
            <span class="font-semibold text-indigo-600 dark:text-indigo-400">
              {{ course?.completedLessons ?? 0 }}/{{ course?.totalLessons ?? 0 }} ({{ coursePct }}%)
            </span>
          </div>
          <div class="h-1.5 rounded-full bg-zinc-100 dark:bg-zinc-800 overflow-hidden">
            <div
              class="h-full rounded-full bg-indigo-600 transition-all duration-300"
              :style="{ width: `${coursePct}%` }"
            />
          </div>
        </div>
      </div>

      <div class="flex-1 overflow-y-auto p-3 space-y-4">
        <div v-for="ch in chapters" :key="ch.chapterId" class="space-y-1">
          <div class="px-2 py-1 text-[11px] font-semibold text-zinc-400 uppercase tracking-wide">
            {{ ch.chapterTitle }}
          </div>
          <button
            v-for="item in ch.lessons"
            :key="item.id"
            @click="emit('select-lesson', courseId, item.id)"
            :class="[
              'w-full text-left px-2.5 py-2 rounded-xl flex items-start gap-2.5 transition-all cursor-pointer',
              item.id === lessonId
                ? 'bg-indigo-50 dark:bg-indigo-950/70 text-indigo-900 dark:text-indigo-100 font-medium'
                : 'hover:bg-zinc-50 dark:hover:bg-zinc-900 text-zinc-700 dark:text-zinc-300',
            ]"
          >
            <span class="mt-0.5 shrink-0">
              <Lock v-if="!item.canAccess" class="w-3.5 h-3.5 text-amber-500" />
              <CheckCircle2 v-else-if="item.isCompleted" class="w-3.5 h-3.5 text-emerald-500" />
              <span
                v-else-if="item.id === lessonId"
                class="block w-3.5 h-3.5 rounded-full border-4 border-indigo-500 bg-white"
              />
              <Circle v-else class="w-3.5 h-3.5 text-zinc-300 dark:text-zinc-700" />
            </span>
            <div class="min-w-0 flex-1">
              <div class="text-xs leading-snug">{{ item.title }}</div>
              <div class="flex items-center gap-2 mt-1 text-[10px] text-zinc-400">
                <span>{{ item.estimatedMinutes }} 分钟</span>
                <span
                  v-if="item.isFree"
                  class="px-1.5 py-0.5 rounded bg-emerald-50 dark:bg-emerald-950/60 text-emerald-600 dark:text-emerald-400 font-medium"
                >
                  试读
                </span>
              </div>
            </div>
          </button>
        </div>
      </div>
    </aside>

    <!-- Center Editorial Reading Canvas -->
    <section class="flex-1 flex flex-col min-w-0 bg-[#faf9f6] dark:bg-[#111114] relative">
      <div class="h-[2.5px] w-full bg-zinc-200/70 dark:bg-zinc-800 shrink-0">
        <div
          class="h-full bg-gradient-to-r from-indigo-500 to-violet-500 transition-all duration-200"
          :style="{ width: `${readPercent}%` }"
        />
      </div>

      <!-- Toolbar with Quiz & Private Notes triggers -->
      <div
        class="px-4 py-2 flex items-center justify-between gap-2 border-b border-[#e6e5e0]/70 dark:border-zinc-800/70 bg-[#faf9f6]/90 dark:bg-[#111114]/90 backdrop-blur-xs"
      >
        <div class="flex items-center gap-2 min-w-0">
          <button
            v-if="!leftOpen"
            @click="leftOpen = true"
            class="px-2.5 py-1 rounded-lg border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 text-xs text-zinc-600 dark:text-zinc-300 flex items-center gap-1.5 hover:border-indigo-300 cursor-pointer shrink-0"
          >
            <PanelLeftOpen class="w-3.5 h-3.5" />
            目录
          </button>
          <span class="text-xs text-zinc-500 dark:text-zinc-400 truncate">
            {{ lesson?.chapterTitle }}
          </span>
        </div>

        <div class="flex items-center gap-2 shrink-0">
          <button
            v-if="lesson && !lesson.locked"
            @click="quizOpen = true"
            class="px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/70 border border-indigo-200/70 dark:border-indigo-800 text-indigo-700 dark:text-indigo-300 hover:bg-indigo-100 text-xs font-medium flex items-center gap-1.5 transition-colors cursor-pointer"
          >
            <GraduationCap class="w-3.5 h-3.5" />
            AI 随堂自测
          </button>
          <button
            v-if="lesson"
            @click="notesOpen = true"
            class="px-2.5 py-1 rounded-lg bg-purple-50 dark:bg-purple-950/60 border border-purple-200/70 dark:border-purple-800 text-purple-700 dark:text-purple-300 hover:bg-purple-100 text-xs font-medium flex items-center gap-1.5 transition-colors cursor-pointer"
          >
            <BookMarked class="w-3.5 h-3.5" />
            笔记/错题本
          </button>
          <button
            v-if="!rightOpen"
            @click="rightOpen = true"
            class="px-2.5 py-1 rounded-lg bg-indigo-600 text-white text-xs font-medium flex items-center gap-1.5 hover:bg-indigo-700 cursor-pointer"
          >
            <PanelRightOpen class="w-3.5 h-3.5" />
            AI 助教
          </button>
        </div>
      </div>

      <!-- Scrollable Article -->
      <div
        ref="scrollContainerRef"
        @scroll="handleScroll"
        @mouseup="handleMouseUp"
        class="flex-1 overflow-y-auto px-5 sm:px-10 py-8"
      >
        <article v-if="lesson" ref="articleRef" class="max-w-[740px] mx-auto pb-16">
          <div
            class="mb-7 pb-5 border-b border-[#e6e5e0] dark:border-zinc-800 flex flex-wrap items-center justify-between gap-3"
          >
            <div class="flex items-center gap-2.5 text-xs text-zinc-500 dark:text-zinc-400">
              <span
                v-if="lesson.isFree"
                class="px-2 py-0.5 rounded-md bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 font-medium"
              >
                免费试读
              </span>
              <span
                v-else
                class="px-2 py-0.5 rounded-md bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 font-medium"
              >
                专栏正课
              </span>
              <span class="flex items-center gap-1">
                <Clock class="w-3.5 h-3.5" />
                预计阅读 {{ lesson.estimatedMinutes }} 分钟
              </span>
              <span>· 当前阅读 {{ readPercent }}%</span>
            </div>

            <button
              v-if="!lesson.locked"
              @click="handleToggleComplete"
              :class="[
                'px-3 py-1 rounded-full text-xs font-medium flex items-center gap-1.5 transition-colors cursor-pointer',
                lesson.isCompleted
                  ? 'bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800'
                  : 'bg-white dark:bg-zinc-900 text-zinc-600 dark:text-zinc-300 border border-[#e6e5e0] dark:border-zinc-800 hover:border-indigo-400',
              ]"
            >
              <CheckCircle2 class="w-3.5 h-3.5" />
              {{ lesson.isCompleted ? '已学完本节' : '标记已学完' }}
            </button>
          </div>

          <div class="prose-zhiyuan" @click="handleArticleClick" v-html="renderedHtml" />

          <!-- Paywall Lock Card -->
          <div
            v-if="lesson.locked"
            class="mt-6 rounded-3xl border border-amber-200 dark:border-amber-900/70 bg-gradient-to-b from-amber-50/70 to-white dark:from-amber-950/30 dark:to-zinc-900 p-8 text-center space-y-4 shadow-sm"
          >
            <div
              class="w-12 h-12 mx-auto rounded-2xl bg-amber-100 dark:bg-amber-900/50 text-amber-600 dark:text-amber-300 flex items-center justify-center"
            >
              <Lock class="w-6 h-6" />
            </div>
            <div class="space-y-1.5">
              <h3 class="text-base font-bold text-zinc-900 dark:text-zinc-100">
                本小节为付费专栏内容
              </h3>
              <p class="text-xs text-zinc-500 dark:text-zinc-400 max-w-md mx-auto leading-relaxed">
                为保护课程版权，未购课账号无法查看完整讲义，右侧 AI 助教也会同步在数据库检索层屏蔽本课付费切片（0 召回）。
              </p>
            </div>
            <button
              @click="handleUnlockCurrent"
              class="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-amber-500 hover:bg-amber-600 text-white text-xs font-semibold shadow-sm transition-colors cursor-pointer"
            >
              <Unlock class="w-4 h-4" />
              演示：一键模拟购课并立即解锁
            </button>
          </div>

          <!-- Footer Actions -->
          <div
            v-if="!lesson.locked"
            class="mt-12 pt-6 border-t border-[#e6e5e0] dark:border-zinc-800 flex flex-wrap items-center justify-between gap-3"
          >
            <div class="flex items-center gap-2">
              <button
                @click="handleToggleComplete"
                :class="[
                  'px-4 py-2.5 rounded-xl text-xs font-semibold flex items-center gap-2 transition-colors cursor-pointer',
                  lesson.isCompleted
                    ? 'bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800'
                    : 'bg-white dark:bg-zinc-900 text-zinc-700 dark:text-zinc-200 border border-[#e6e5e0] dark:border-zinc-800 hover:border-indigo-400',
                ]"
              >
                <CheckCircle2 class="w-4 h-4" />
                {{ lesson.isCompleted ? '已完成本节学习' : '标记本节已学完' }}
              </button>
              <button
                @click="quizOpen = true"
                class="px-4 py-2.5 rounded-xl bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-800 text-xs font-semibold flex items-center gap-1.5 hover:bg-indigo-100 cursor-pointer"
              >
                <GraduationCap class="w-4 h-4" />
                做套 3 题随堂自测
              </button>
            </div>

            <button
              v-if="nextLesson"
              @click="emit('select-lesson', courseId, nextLesson.id)"
              class="px-4 py-2.5 rounded-xl bg-zinc-900 dark:bg-zinc-100 hover:bg-indigo-600 dark:hover:bg-indigo-500 text-white dark:text-zinc-900 dark:hover:text-white text-xs font-semibold flex items-center gap-2 transition-colors cursor-pointer"
            >
              下一节：{{ nextLesson.title }}
              <ArrowRight class="w-4 h-4" />
            </button>
          </div>
        </article>
      </div>

      <!-- Floating Selection Popover -->
      <div
        v-if="selectionBubble"
        :style="{
          position: 'fixed',
          left: `${selectionBubble.x}px`,
          top: `${Math.max(64, selectionBubble.y)}px`,
          transform: 'translate(-50%, -100%)',
        }"
        class="z-50"
      >
        <button
          @mousedown.prevent="pickSelectionForAi"
          class="px-3.5 py-1.5 rounded-full bg-zinc-900 dark:bg-indigo-600 text-white text-xs font-medium shadow-lg flex items-center gap-1.5 hover:scale-105 transition-transform cursor-pointer"
        >
          <Sparkles class="w-3.5 h-3.5 text-amber-300" />
          划词问助教
        </button>
      </div>
    </section>

    <!-- Right AI Tutor Dock -->
    <div v-if="rightOpen && lesson" class="w-[400px] xl:w-[430px] shrink-0 relative">
      <button
        @click="rightOpen = false"
        title="收起 AI 助教"
        class="absolute -left-3.5 top-3.5 z-20 w-7 h-7 rounded-full border border-[#e6e5e0] dark:border-zinc-700 bg-white dark:bg-zinc-900 flex items-center justify-center text-zinc-400 hover:text-zinc-800 dark:hover:text-zinc-100 shadow-xs cursor-pointer"
      >
        <PanelRightClose class="w-3.5 h-3.5" />
      </button>
      <AiTutorDock
        :user-id="userId"
        :course-id="courseId"
        :course-title="lesson.courseTitle"
        :lesson-id="lessonId"
        :lesson-title="lesson.title"
        :read-percent="readPercent"
        :active-heading="activeHeading"
        :selected-text="selectedText"
        :is-current-course-locked="lesson.locked"
        @clear-selected-text="selectedText = ''"
        @jump-to-citation="handleJumpToCitation"
        @unlock-current-course="handleUnlockCurrent"
      />
    </div>

    <!-- AI Quiz Modal -->
    <QuizModal
      v-if="quizOpen && lesson"
      :user-id="userId"
      :course-id="courseId"
      :lesson-id="lessonId"
      :lesson-title="lesson.title"
      @close="quizOpen = false"
      @note-saved="() => {}"
    />

    <!-- Private Notes / Wrong-Question Book Drawer -->
    <NotesDrawer
      v-if="notesOpen && lesson"
      :user-id="userId"
      :course-id="courseId"
      :lesson-id="lessonId"
      :lesson-title="lesson.title"
      @close="notesOpen = false"
    />
  </div>
</template>
