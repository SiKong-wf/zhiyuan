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
  ArrowLeft,
  ArrowRight,
  Unlock,
  GraduationCap,
  BookMarked,
  X,
} from 'lucide-vue-next';
import {
  api,
  slugifyHeading,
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
  (e: 'back-courses'): void;
}>();

const isDesktop = ref(typeof window !== 'undefined' ? window.innerWidth >= 1024 : true);
const leftOpen = ref(isDesktop.value);
const rightOpen = ref(isDesktop.value);

const course = ref<CourseDetail | null>(null);
const lesson = ref<LessonDetail | null>(null);
const loadingData = ref(true);
const quizOpen = ref(false);
const notesOpen = ref(false);
const readPercent = ref(0);
const activeHeading = ref('');
const selectedText = ref('');
const selectionBubble = ref<{ text: string; x: number; y: number } | null>(null);

const HEARTBEAT_INTERVAL_MS = 15000;

interface ActiveReadingSession {
  userId: number;
  courseId: number;
  lessonId: number;
  lessonTitle: string;
}

const scrollContainerRef = ref<HTMLElement | null>(null);
const articleRef = ref<HTMLElement | null>(null);
let heartbeatTimer: number | null = null;
let mediaQuery: MediaQueryList | null = null;
let activeSession: ActiveReadingSession | null = null;
let lastHeartbeatAt = 0;
let lastSentPercent = -1;
let lastSentHeading = '';
let loadSeq = 0;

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

const currentLessonIndex = computed(() =>
  course.value ? course.value.lessons.findIndex((l) => l.id === props.lessonId) : -1
);

const prevLesson = computed(() =>
  course.value && currentLessonIndex.value > 0
    ? course.value.lessons[currentLessonIndex.value - 1]
    : null
);

const nextLesson = computed(() =>
  course.value &&
  currentLessonIndex.value >= 0 &&
  currentLessonIndex.value < course.value.lessons.length - 1
    ? course.value.lessons[currentLessonIndex.value + 1]
    : null
);

const coursePct = computed(() =>
  course.value && course.value.totalLessons > 0
    ? Math.round((course.value.completedLessons / course.value.totalLessons) * 100)
    : 0
);

const toggleLeft = () => {
  leftOpen.value = !leftOpen.value;
  if (!isDesktop.value && leftOpen.value) rightOpen.value = false;
};

const toggleRight = () => {
  rightOpen.value = !rightOpen.value;
  if (!isDesktop.value && rightOpen.value) leftOpen.value = false;
};

const handleSelectLesson = (targetLessonId: number) => {
  emit('select-lesson', props.courseId, targetLessonId);
  if (!isDesktop.value) leftOpen.value = false;
};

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

const stopHeartbeatTimer = () => {
  if (heartbeatTimer) {
    window.clearInterval(heartbeatTimer);
    heartbeatTimer = null;
  }
};

const sendSessionHeartbeat = (
  session: ActiveReadingSession,
  deltaSeconds: number,
  keepalive = false
) => {
  const currentPercent = readPercent.value;
  const currentHeading = activeHeading.value || session.lessonTitle;
  lastHeartbeatAt = Date.now();
  lastSentPercent = currentPercent;
  lastSentHeading = currentHeading;

  api
    .sendHeartbeat(
      session.userId,
      {
        courseId: session.courseId,
        lessonId: session.lessonId,
        readPercent: currentPercent,
        activeHeading: currentHeading,
        deltaSeconds,
      },
      { keepalive }
    )
    .catch(() => {});
};

const flushPendingHeartbeat = (keepalive = false) => {
  if (!activeSession) return;
  const now = Date.now();
  const elapsedSeconds =
    lastHeartbeatAt > 0
      ? Math.max(0, Math.min(15, Math.floor((now - lastHeartbeatAt) / 1000)))
      : 0;
  const currentPercent = readPercent.value;
  const currentHeading = activeHeading.value || activeSession.lessonTitle;
  const hasProgressChange =
    currentPercent !== lastSentPercent || currentHeading !== lastSentHeading;

  if (elapsedSeconds > 0 || hasProgressChange) {
    sendSessionHeartbeat(activeSession, elapsedSeconds, keepalive);
  }
};

const startHeartbeatInterval = () => {
  stopHeartbeatTimer();
  if (!activeSession || document.visibilityState === 'hidden') return;
  heartbeatTimer = window.setInterval(() => {
    if (!activeSession || document.visibilityState === 'hidden') return;
    const elapsedSeconds =
      lastHeartbeatAt > 0
        ? Math.max(1, Math.min(15, Math.round((Date.now() - lastHeartbeatAt) / 1000)))
        : 15;
    sendSessionHeartbeat(activeSession, elapsedSeconds, false);
  }, HEARTBEAT_INTERVAL_MS);
};

const setupHeartbeat = (session: ActiveReadingSession | null) => {
  stopHeartbeatTimer();
  activeSession = session;
  lastHeartbeatAt = 0;
  lastSentPercent = -1;
  lastSentHeading = '';
  if (!session) return;
  sendSessionHeartbeat(session, 2, false);
  startHeartbeatInterval();
};

const loadData = async () => {
  const seq = ++loadSeq;
  const reqUserId = props.userId;
  const reqCourseId = props.courseId;
  const reqLessonId = props.lessonId;

  // Flush the previous lesson's final <15s progress & stay time before switching
  flushPendingHeartbeat(false);
  stopHeartbeatTimer();
  activeSession = null;

  loadingData.value = true;
  selectionBubble.value = null;
  try {
    const [c, l] = await Promise.all([
      api.getCourseDetail(reqUserId, reqCourseId),
      api.getLessonDetail(reqUserId, reqCourseId, reqLessonId),
    ]);
    if (seq !== loadSeq) return;
    course.value = c;
    lesson.value = l;
    readPercent.value = l.readPercent || 0;
    activeHeading.value = l.title;
    emit('breadcrumb-change', { courseTitle: c.title, lessonTitle: l.title });
    setupHeartbeat(
      l.locked
        ? null
        : {
            userId: reqUserId,
            courseId: reqCourseId,
            lessonId: reqLessonId,
            lessonTitle: l.title,
          }
    );

    await nextTick();
    if (seq !== loadSeq) return;
    if (props.pendingAnchor && !l.locked) {
      setTimeout(() => {
        if (props.pendingAnchor) highlightAnchor(props.pendingAnchor);
        emit('clear-pending-anchor');
      }, 180);
    } else {
      scrollContainerRef.value?.scrollTo({ top: 0 });
    }
  } finally {
    if (seq === loadSeq) loadingData.value = false;
  }
};

watch(
  () => [props.userId, props.courseId, props.lessonId],
  () => {
    loadData();
  },
  { immediate: true }
);

const onMediaChange = (e: MediaQueryListEvent) => {
  isDesktop.value = e.matches;
  if (!e.matches) {
    leftOpen.value = false;
    rightOpen.value = false;
  }
};

const onGlobalKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Escape' && !isDesktop.value && !quizOpen.value && !notesOpen.value) {
    leftOpen.value = false;
    rightOpen.value = false;
  }
};

const onVisibilityChange = () => {
  if (document.visibilityState === 'hidden') {
    flushPendingHeartbeat(true);
    stopHeartbeatTimer();
  } else if (activeSession) {
    lastHeartbeatAt = Date.now();
    startHeartbeatInterval();
  }
};

const onPageHide = () => {
  flushPendingHeartbeat(true);
  stopHeartbeatTimer();
};

onMounted(() => {
  mediaQuery = window.matchMedia('(min-width: 1024px)');
  mediaQuery.addEventListener('change', onMediaChange);
  document.addEventListener('keydown', onGlobalKeydown);
  document.addEventListener('visibilitychange', onVisibilityChange);
  window.addEventListener('pagehide', onPageHide);
});

onUnmounted(() => {
  flushPendingHeartbeat(true);
  stopHeartbeatTimer();
  activeSession = null;
  mediaQuery?.removeEventListener('change', onMediaChange);
  document.removeEventListener('keydown', onGlobalKeydown);
  document.removeEventListener('visibilitychange', onVisibilityChange);
  window.removeEventListener('pagehide', onPageHide);
});

const handleScroll = () => {
  if (selectionBubble.value) selectionBubble.value = null;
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
    const rawX = rect.left + rect.width / 2;
    const clampedX = Math.min(Math.max(rawX, 90), window.innerWidth - 90);
    selectionBubble.value = {
      text: text.slice(0, 320),
      x: clampedX,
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
  btn.textContent = '已复制';
  btn.classList.add('text-celadon');
  setTimeout(() => {
    btn.textContent = old;
    btn.classList.remove('text-celadon');
  }, 1600);
};

const pickSelectionForAi = () => {
  if (!selectionBubble.value) return;
  selectedText.value = selectionBubble.value.text;
  rightOpen.value = true;
  if (!isDesktop.value) leftOpen.value = false;
  selectionBubble.value = null;
  window.getSelection()?.removeAllRanges();
};

const handleToggleComplete = async () => {
  if (!lesson.value) return;
  await api.markCompleted(props.userId, props.courseId, props.lessonId, !lesson.value.isCompleted);
  await loadData();
};

const handleJumpToCitation = (src: SourceCitation) => {
  if (!isDesktop.value) rightOpen.value = false;
  if (src.courseId === props.courseId && src.lessonId === props.lessonId) {
    highlightAnchor(slugifyHeading(src.sectionTitle));
  } else {
    emit('select-lesson', src.courseId, src.lessonId, slugifyHeading(src.sectionTitle));
  }
};

const handleJumpToConversationLesson = (targetCourseId: number, targetLessonId: number) => {
  if (targetCourseId === props.courseId && targetLessonId === props.lessonId) return;
  if (
    targetCourseId === props.courseId &&
    course.value &&
    !course.value.lessons.some((l) => l.id === targetLessonId)
  ) {
    return;
  }
  emit('select-lesson', targetCourseId, targetLessonId);
};

const handleUnlockCurrent = async () => {
  emit('toggle-purchase', props.courseId, true);
  setTimeout(() => loadData(), 350);
};
</script>

<template>
  <div class="h-[calc(100dvh-4rem)] flex overflow-hidden relative bg-paper">
    <!-- 移动端/窄屏浮层遮罩 -->
    <div
      v-if="!isDesktop && (leftOpen || rightOpen)"
      @click="
        leftOpen = false;
        rightOpen = false;
      "
      aria-hidden="true"
      class="fixed inset-0 top-16 z-30 bg-scrim backdrop-blur-[2px]"
    />

    <!-- 左侧：课程书目侧栏（窄屏自动转为左滑抽屉） -->
    <aside
      v-if="leftOpen"
      aria-label="课程目录"
      :class="[
        'shrink-0 border-r border-line bg-paper-2 flex flex-col',
        isDesktop
          ? 'w-[276px]'
          : 'animate-drawer-left fixed left-0 top-16 bottom-0 z-40 w-[290px] max-w-[85vw] shadow-2xl',
      ]"
    >
      <div class="px-4 py-4 border-b border-line space-y-3">
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0">
            <button
              type="button"
              @click="emit('back-courses')"
              class="inline-flex items-center gap-1 text-[11px] text-ink-3 hover:text-vermilion transition-colors cursor-pointer mb-1.5"
            >
              <ArrowLeft class="w-3 h-3" aria-hidden="true" />
              返回专栏书架
            </button>
            <h2 class="font-serif text-[15px] font-bold text-ink leading-snug">
              {{ course?.title || '加载目录中…' }}
            </h2>
          </div>
          <button
            type="button"
            @click="leftOpen = false"
            title="收起目录"
            aria-label="收起目录"
            class="p-1.5 rounded-md text-ink-3 hover:text-ink hover:bg-paper-3 transition-colors cursor-pointer shrink-0"
          >
            <PanelLeftClose v-if="isDesktop" class="w-4 h-4" aria-hidden="true" />
            <X v-else class="w-4 h-4" aria-hidden="true" />
          </button>
        </div>

        <div class="space-y-1.5">
          <div class="flex items-center justify-between text-[11px] text-ink-3">
            <span>专栏阅读进度</span>
            <span class="font-mono text-ink-2 tabular-nums">
              {{ course?.completedLessons ?? 0 }}/{{ course?.totalLessons ?? 0 }} · {{ coursePct }}%
            </span>
          </div>
          <div class="h-[3px] bg-paper-3 overflow-hidden">
            <div
              class="h-full bg-vermilion transition-all duration-300"
              :style="{ width: `${coursePct}%` }"
            />
          </div>
        </div>
      </div>

      <nav class="flex-1 overflow-y-auto px-2.5 py-3 space-y-5" aria-label="章节与小节">
        <div v-for="(ch, chIdx) in chapters" :key="ch.chapterId" class="space-y-1">
          <div
            class="px-2.5 py-1 flex items-center gap-2 text-[10px] font-semibold text-ink-3 uppercase tracking-[0.14em]"
          >
            <span class="font-mono tabular-nums text-vermilion/80">
              {{ String(chIdx + 1).padStart(2, '0') }}
            </span>
            <span class="truncate">{{ ch.chapterTitle }}</span>
          </div>

          <button
            v-for="item in ch.lessons"
            :key="item.id"
            type="button"
            @click="handleSelectLesson(item.id)"
            :aria-current="item.id === lessonId ? 'page' : undefined"
            :class="[
              'w-full text-left px-2.5 py-2 rounded-md flex items-start gap-2.5 transition-colors cursor-pointer border-l-2',
              item.id === lessonId
                ? 'border-l-vermilion bg-surface text-ink font-medium shadow-[0_1px_2px_rgba(28,26,22,0.04)]'
                : 'border-l-transparent hover:bg-paper-3/60 text-ink-2',
            ]"
          >
            <span class="mt-0.5 shrink-0" aria-hidden="true">
              <Lock v-if="!item.canAccess" class="w-3.5 h-3.5 text-ochre" />
              <CheckCircle2 v-else-if="item.isCompleted" class="w-3.5 h-3.5 text-celadon" />
              <span
                v-else-if="item.id === lessonId"
                class="block w-3.5 h-3.5 rounded-full border-[3px] border-vermilion bg-surface"
              />
              <Circle v-else class="w-3.5 h-3.5 text-line-strong" />
            </span>

            <div class="min-w-0 flex-1">
              <div class="text-[12.5px] leading-snug">{{ item.title }}</div>
              <div class="flex items-center gap-2 mt-1 text-[10px] text-ink-3 font-mono tabular-nums">
                <span>{{ item.estimatedMinutes }} min</span>
                <span
                  v-if="item.isFree"
                  class="px-1.5 py-px rounded-[3px] border border-celadon/35 bg-celadon-soft text-celadon font-sans font-medium"
                >
                  试读
                </span>
              </div>
            </div>
          </button>
        </div>
      </nav>
    </aside>

    <!-- 中栏：宣纸沉浸阅读主画布 -->
    <main class="flex-1 flex flex-col min-w-0 bg-paper relative">
      <!-- 顶部阅读进度发丝线 -->
      <div class="h-[2px] w-full bg-paper-3 shrink-0" aria-hidden="true">
        <div
          class="h-full bg-vermilion transition-all duration-150"
          :style="{ width: `${readPercent}%` }"
        />
      </div>

      <!-- 克制的阅读工具栏 -->
      <div
        class="h-11 px-3 sm:px-5 flex items-center justify-between gap-2 border-b border-line bg-paper/92 backdrop-blur-sm shrink-0"
      >
        <div class="flex items-center gap-2 min-w-0">
          <button
            v-if="!leftOpen"
            type="button"
            @click="toggleLeft"
            class="h-7 px-2.5 rounded-md border border-line bg-surface text-xs text-ink-2 hover:border-line-strong hover:text-ink inline-flex items-center gap-1.5 transition-colors cursor-pointer shrink-0"
          >
            <PanelLeftOpen class="w-3.5 h-3.5" aria-hidden="true" />
            <span>目录</span>
          </button>
          <span class="text-xs text-ink-3 truncate">
            {{ lesson?.chapterTitle }}
          </span>
        </div>

        <div class="flex items-center gap-1.5 sm:gap-2 shrink-0">
          <button
            v-if="lesson && !lesson.locked"
            type="button"
            @click="quizOpen = true"
            class="h-7 px-2.5 rounded-md border border-line bg-surface text-ink-2 hover:border-vermilion hover:text-vermilion text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer"
          >
            <GraduationCap class="w-3.5 h-3.5" aria-hidden="true" />
            <span class="hidden sm:inline">随堂自测</span>
            <span class="sm:hidden">自测</span>
          </button>
          <button
            v-if="lesson"
            type="button"
            @click="notesOpen = true"
            class="h-7 px-2.5 rounded-md border border-line bg-surface text-ink-2 hover:border-mineral hover:text-mineral text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer"
          >
            <BookMarked class="w-3.5 h-3.5" aria-hidden="true" />
            <span class="hidden sm:inline">笔记/错题本</span>
            <span class="sm:hidden">笔记</span>
          </button>
          <button
            v-if="!rightOpen"
            type="button"
            @click="toggleRight"
            class="h-7 px-2.5 rounded-md bg-ink text-paper hover:bg-vermilion hover:text-white text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer"
          >
            <PanelRightOpen class="w-3.5 h-3.5" aria-hidden="true" />
            <span>AI 助教</span>
          </button>
        </div>
      </div>

      <!-- 正文滚动区 -->
      <div
        ref="scrollContainerRef"
        @scroll="handleScroll"
        @mouseup="handleMouseUp"
        class="flex-1 overflow-y-auto px-5 sm:px-10 lg:px-12 py-8 sm:py-10"
      >
        <!-- 加载骨架 -->
        <div
          v-if="loadingData && !lesson"
          role="status"
          aria-busy="true"
          aria-label="加载讲义内容"
          class="max-w-[700px] mx-auto space-y-5 animate-pulse"
        >
          <div class="h-4 w-48 bg-paper-3 rounded" />
          <div class="h-9 w-3/4 bg-paper-3 rounded" />
          <div class="space-y-3 pt-4">
            <div class="h-4 w-full bg-paper-3 rounded" />
            <div class="h-4 w-11/12 bg-paper-3 rounded" />
            <div class="h-4 w-4/5 bg-paper-3 rounded" />
          </div>
        </div>

        <article v-else-if="lesson" ref="articleRef" class="max-w-[700px] mx-auto pb-20">
          <!-- 讲义元信息抬头 -->
          <header
            class="mb-8 pb-5 border-b border-line flex flex-wrap items-center justify-between gap-3"
          >
            <div class="flex flex-wrap items-center gap-2.5 text-xs text-ink-3">
              <span
                v-if="lesson.isFree"
                class="px-2 py-0.5 rounded-[4px] border border-celadon/40 bg-celadon-soft text-celadon font-medium"
              >
                免费试读
              </span>
              <span
                v-else
                class="px-2 py-0.5 rounded-[4px] border border-vermilion/35 bg-vermilion-soft text-vermilion-ink font-medium"
              >
                专栏正课
              </span>
              <span class="inline-flex items-center gap-1">
                <Clock class="w-3.5 h-3.5" aria-hidden="true" />
                约 {{ lesson.estimatedMinutes }} 分钟
              </span>
              <span aria-hidden="true">·</span>
              <span class="font-mono tabular-nums">已读 {{ readPercent }}%</span>
            </div>

            <button
              v-if="!lesson.locked"
              type="button"
              @click="handleToggleComplete"
              :class="[
                'h-8 px-3 rounded-full text-xs font-medium inline-flex items-center gap-1.5 border transition-colors cursor-pointer',
                lesson.isCompleted
                  ? 'border-celadon/40 bg-celadon-soft text-celadon'
                  : 'border-line bg-surface text-ink-2 hover:border-vermilion hover:text-vermilion',
              ]"
            >
              <CheckCircle2 class="w-3.5 h-3.5" aria-hidden="true" />
              {{ lesson.isCompleted ? '已学完本节' : '标记已学完' }}
            </button>
          </header>

          <!-- 讲义 Markdown 渲染区 -->
          <div class="prose-zhiyuan" @click="handleArticleClick" v-html="renderedHtml" />

          <!-- 付费封缄卡片 -->
          <div
            v-if="lesson.locked"
            class="mt-8 rounded-lg border border-line border-t-2 border-t-ochre bg-surface p-7 sm:p-9 text-center space-y-4"
          >
            <div
              class="w-11 h-11 mx-auto rounded-lg bg-ochre-soft text-ochre flex items-center justify-center"
            >
              <Lock class="w-5 h-5" aria-hidden="true" />
            </div>
            <div class="space-y-2">
              <div class="text-[11px] uppercase tracking-[0.2em] text-ochre font-medium">
                已封缄 · 付费专栏内容
              </div>
              <h3 class="font-serif text-lg font-bold text-ink">
                解锁完整讲义与 AI 助教深度检索权限
              </h3>
              <p class="text-xs text-ink-3 max-w-md mx-auto leading-relaxed">
                为保障专栏版权，未购课账号在数据库检索层对本节切片严格硬隔离（0 召回）。演示环境下可一键模拟购课并即时解除封缄。
              </p>
            </div>
            <button
              type="button"
              @click="handleUnlockCurrent"
              class="inline-flex items-center gap-2 h-10 px-5 rounded-lg bg-ink text-paper hover:bg-vermilion hover:text-white text-xs font-medium transition-colors cursor-pointer"
            >
              <Unlock class="w-3.5 h-3.5" aria-hidden="true" />
              演示：一键模拟购课并立即解锁
            </button>
          </div>

          <!-- 文末操作与上下节切换 -->
          <footer
            v-if="!lesson.locked"
            class="mt-14 pt-6 border-t border-line space-y-6"
          >
            <div class="flex flex-wrap items-center justify-between gap-3">
              <div class="flex flex-wrap items-center gap-2.5">
                <button
                  type="button"
                  @click="handleToggleComplete"
                  :class="[
                    'h-9 px-4 rounded-lg text-xs font-medium inline-flex items-center gap-2 border transition-colors cursor-pointer',
                    lesson.isCompleted
                      ? 'border-celadon/40 bg-celadon-soft text-celadon'
                      : 'border-line-strong bg-surface text-ink hover:border-vermilion hover:text-vermilion',
                  ]"
                >
                  <CheckCircle2 class="w-3.5 h-3.5" aria-hidden="true" />
                  {{ lesson.isCompleted ? '已完成本节学习' : '标记本节已学完' }}
                </button>
                <button
                  type="button"
                  @click="quizOpen = true"
                  class="h-9 px-4 rounded-lg border border-vermilion/35 bg-vermilion-soft text-vermilion-ink hover:bg-vermilion hover:text-white text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer"
                >
                  <GraduationCap class="w-3.5 h-3.5" aria-hidden="true" />
                  做套 3 题随堂自测
                </button>
              </div>
            </div>

            <div
              v-if="prevLesson || nextLesson"
              class="grid sm:grid-cols-2 gap-3 pt-4 border-t border-line"
            >
              <button
                v-if="prevLesson"
                type="button"
                @click="handleSelectLesson(prevLesson.id)"
                class="group p-3.5 rounded-lg border border-line bg-surface hover:border-line-strong text-left transition-colors cursor-pointer"
              >
                <div class="text-[10px] uppercase tracking-[0.14em] text-ink-3 flex items-center gap-1">
                  <ArrowLeft
                    class="w-3 h-3 transition-transform group-hover:-translate-x-0.5"
                    aria-hidden="true"
                  />
                  上一节
                </div>
                <div class="mt-1 text-xs font-medium text-ink group-hover:text-vermilion truncate transition-colors">
                  {{ prevLesson.title }}
                </div>
              </button>
              <div v-else class="hidden sm:block" />

              <button
                v-if="nextLesson"
                type="button"
                @click="handleSelectLesson(nextLesson.id)"
                class="group p-3.5 rounded-lg border border-line bg-surface hover:border-vermilion text-right transition-colors cursor-pointer"
              >
                <div class="text-[10px] uppercase tracking-[0.14em] text-ink-3 flex items-center justify-end gap-1">
                  下一节
                  <ArrowRight
                    class="w-3 h-3 transition-transform group-hover:translate-x-0.5"
                    aria-hidden="true"
                  />
                </div>
                <div class="mt-1 text-xs font-medium text-ink group-hover:text-vermilion truncate transition-colors">
                  {{ nextLesson.title }}
                </div>
              </button>
            </div>
          </footer>
        </article>
      </div>

      <!-- 划词问助教浮窗 -->
      <div
        v-if="selectionBubble"
        :style="{
          position: 'fixed',
          left: `${selectionBubble.x}px`,
          top: `${Math.max(72, selectionBubble.y)}px`,
          transform: 'translate(-50%, -100%)',
        }"
        class="z-50"
      >
        <button
          type="button"
          @mousedown.prevent="pickSelectionForAi"
          class="group h-8 px-3.5 rounded-full bg-ink text-paper hover:bg-vermilion hover:text-white text-xs font-medium shadow-[0_10px_28px_-8px_rgba(28,26,22,0.45)] flex items-center gap-1.5 transition-colors cursor-pointer"
        >
          <Sparkles class="w-3.5 h-3.5 text-vermilion group-hover:text-white" aria-hidden="true" />
          划词问助教
        </button>
      </div>
    </main>

    <!-- 右侧：批注式 AI 助教（窄屏自动转为右滑抽屉） -->
    <div
      v-if="rightOpen && lesson"
      :class="[
        'shrink-0 relative',
        isDesktop
          ? 'w-[400px] xl:w-[440px]'
          : 'animate-drawer-right fixed right-0 top-16 bottom-0 z-40 w-full max-w-[420px] shadow-2xl',
      ]"
    >
      <button
        v-if="isDesktop"
        type="button"
        @click="rightOpen = false"
        title="收起 AI 助教"
        aria-label="收起 AI 助教"
        class="absolute -left-3.5 top-3.5 z-20 w-7 h-7 rounded-full border border-line bg-surface flex items-center justify-center text-ink-3 hover:text-ink hover:border-line-strong shadow-xs transition-colors cursor-pointer"
      >
        <PanelRightClose class="w-3.5 h-3.5" aria-hidden="true" />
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
        :show-close-button="!isDesktop"
        @close="rightOpen = false"
        @clear-selected-text="selectedText = ''"
        @jump-to-citation="handleJumpToCitation"
        @jump-to-lesson="handleJumpToConversationLesson"
        @unlock-current-course="handleUnlockCurrent"
      />
    </div>

    <!-- AI 随堂自测弹窗 -->
    <QuizModal
      v-if="quizOpen && lesson"
      :user-id="userId"
      :course-id="courseId"
      :lesson-id="lessonId"
      :lesson-title="lesson.title"
      @close="quizOpen = false"
      @note-saved="() => {}"
    />

    <!-- 个人笔记与错题本抽屉 -->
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
