<script setup lang="ts">
import { computed } from 'vue';
import {
  BookOpen,
  Lock,
  ArrowRight,
  Clock,
  Unlock,
  CheckCircle2,
  AlertTriangle,
  RefreshCw,
} from 'lucide-vue-next';
import type { CourseSummary, ProgressSnapshot } from '../api/client';

const props = defineProps<{
  courses: CourseSummary[];
  currentProgress: ProgressSnapshot | null;
  loading?: boolean;
  error?: string | null;
}>();

const emit = defineEmits<{
  (e: 'open-lesson', courseId: number, lessonId: number): void;
  (e: 'toggle-purchase', courseId: number, purchased: boolean): void;
  (e: 'retry'): void;
}>();

/* 每门课只用一个顶部色条区分，不做整块渐变封面；配色由前端按课程 id 轮换，不依赖后端字段 */
const ACCENT_RULES: string[] = ['border-t-vermilion', 'border-t-ochre', 'border-t-celadon'];
const accentOf = (courseId: number): string => ACCENT_RULES[Math.abs(courseId) % ACCENT_RULES.length];

const resumeCourse = computed(() =>
  props.currentProgress?.courseId
    ? props.courses.find((c) => c.id === props.currentProgress?.courseId) || null
    : null
);

const unlockedCoursesCount = computed(
  () => props.courses.filter((c) => c.isFree || c.purchased).length
);
const inProgressCoursesCount = computed(
  () => props.courses.filter((c) => c.completedLessons > 0 || c.lastReadPercent > 0).length
);

const progressPct = (c: CourseSummary) =>
  c.totalLessons > 0 ? Math.round((c.completedLessons / c.totalLessons) * 100) : 0;

const indexLabel = (i: number) => String(i + 1).padStart(2, '0');

const openCourseEntry = (course: CourseSummary) => {
  const targetLesson = course.lastLessonId || course.firstLessonId;
  if (targetLesson) emit('open-lesson', course.id, targetLesson);
};
</script>

<template>
  <main class="max-w-[1240px] mx-auto px-5 lg:px-8 pt-10 sm:pt-12 pb-24">
    <!-- 社论式开篇 -->
    <section
      class="reveal grid lg:grid-cols-12 gap-10 lg:gap-12 items-end pb-12 border-b border-line"
    >
      <div class="lg:col-span-7 space-y-6">
        <div class="flex items-center gap-3 text-[11px] uppercase tracking-[0.2em] text-ink-3">
          <span class="h-px w-8 bg-vermilion" aria-hidden="true" />
          图文专栏 · 权限硬隔离 RAG
        </div>

        <h1
          class="font-serif text-[clamp(2rem,4vw,3.3rem)] font-bold leading-[1.16] tracking-[-0.01em] text-ink text-balance"
        >
          专注阅读每一节讲义，<br class="hidden sm:inline" />AI 助教懂你的进度
        </h1>

        <p class="max-w-[60ch] text-[15px] leading-[1.85] text-ink-2">
          知源实时同步你的阅读位置与已购权限：只在数据库检索层召回已购专栏、免费试读与个人私有错题，支持
          <span
            class="text-ink font-medium underline decoration-vermilion/60 decoration-2 underline-offset-4"
            >划词问助教</span
          >
          与
          <span
            class="text-ink font-medium underline decoration-vermilion/60 decoration-2 underline-offset-4"
            >原文精准溯源高亮</span
          >，告别脱离讲义的泛泛回答。
        </p>

        <!-- 书架维度概览（按卷统计，不跨专栏混算小节） -->
        <div
          v-if="!loading && courses.length > 0"
          class="pt-1 flex flex-wrap items-center gap-x-6 gap-y-2 text-xs text-ink-3"
        >
          <span class="inline-flex items-center gap-2">
            <span class="w-1.5 h-1.5 rounded-full bg-vermilion" aria-hidden="true" />
            在架专栏
            <strong class="font-mono text-ink tabular-nums">{{ courses.length }}</strong> 卷
          </span>
          <span class="inline-flex items-center gap-2">
            <span class="w-1.5 h-1.5 rounded-full bg-celadon" aria-hidden="true" />
            可读专栏
            <strong class="font-mono text-ink tabular-nums">{{ unlockedCoursesCount }}</strong> 卷
          </span>
          <span v-if="inProgressCoursesCount > 0" class="inline-flex items-center gap-2">
            <span class="w-1.5 h-1.5 rounded-full bg-ochre" aria-hidden="true" />
            在读
            <strong class="font-mono text-ink tabular-nums">{{ inProgressCoursesCount }}</strong> 卷
          </span>
        </div>
      </div>

      <!-- 借阅条：继续上次阅读 -->
      <div class="lg:col-span-5 lg:pl-10 lg:border-l lg:border-line">
        <div
          v-if="loading"
          role="status"
          aria-busy="true"
          aria-label="加载阅读记录"
          class="bg-surface border border-line p-6 space-y-4 animate-pulse"
        >
          <div class="h-3 w-28 bg-paper-3 rounded" />
          <div class="h-6 w-3/4 bg-paper-3 rounded" />
          <div class="h-1 w-full bg-paper-3" />
          <div class="h-10 w-full bg-paper-3 rounded-lg" />
        </div>

        <div
          v-else-if="resumeCourse && currentProgress?.lessonId"
          class="reveal reveal-2 relative bg-surface border border-line p-6"
        >
          <span class="absolute left-0 top-0 bottom-0 w-[3px] bg-vermilion" aria-hidden="true" />
          <div
            class="flex items-center justify-between text-[11px] uppercase tracking-[0.18em] text-ink-3"
          >
            <span class="flex items-center gap-1.5">
              <Clock class="w-3 h-3 text-vermilion" aria-hidden="true" />
              继续上次阅读
            </span>
            <span class="font-mono text-ink-2 tabular-nums">
              本节阅读 {{ currentProgress.readPercent ?? 0 }}%
            </span>
          </div>

          <div class="mt-4 font-serif text-xl font-bold leading-snug text-ink">
            {{ resumeCourse.title }}
          </div>
          <div class="mt-1.5 flex items-center justify-between gap-3 text-xs text-ink-3">
            <span
              v-if="currentProgress.activeHeading"
              class="truncate"
              :title="currentProgress.activeHeading"
            >
              上次读到：{{ currentProgress.activeHeading }}
            </span>
            <span class="font-mono tabular-nums shrink-0 text-ink-2">
              本卷 {{ resumeCourse.completedLessons }}/{{ resumeCourse.totalLessons }} 节
            </span>
          </div>

          <div class="mt-5 h-[3px] bg-paper-3 overflow-hidden">
            <div
              class="h-full bg-vermilion transition-all duration-500"
              :style="{ width: `${currentProgress.readPercent ?? 0}%` }"
            />
          </div>

          <button
            type="button"
            @click="emit('open-lesson', resumeCourse.id, currentProgress.lessonId!)"
            class="mt-5 w-full h-11 px-4 rounded-lg bg-ink text-paper hover:bg-vermilion hover:text-white text-[13px] font-medium inline-flex items-center justify-center gap-2 transition-colors cursor-pointer group"
          >
            进入沉浸式阅读
            <ArrowRight
              class="w-3.5 h-3.5 transition-transform duration-200 group-hover:translate-x-0.5"
              aria-hidden="true"
            />
          </button>
        </div>

        <div v-else class="bg-paper-2/60 border border-line p-6 text-sm leading-relaxed text-ink-3">
          <div class="text-[11px] uppercase tracking-[0.18em] text-ink-3 mb-2">借阅签</div>
          还没有阅读记录。任选下方一卷开始阅读，系统会通过高频心跳合并实时记录你的位置与章节进度。
        </div>
      </div>
    </section>

    <!-- 服务连接错误态 -->
    <section
      v-if="error"
      role="alert"
      class="mt-8 p-5 rounded-lg border border-ochre/40 bg-ochre-soft/60 flex flex-wrap items-center justify-between gap-4"
    >
      <div class="flex items-start gap-3">
        <AlertTriangle class="w-4 h-4 text-ochre shrink-0 mt-0.5" aria-hidden="true" />
        <div class="text-xs leading-relaxed text-ink-2">
          <div class="font-semibold text-ink">课程目录加载失败</div>
          <p class="mt-0.5 text-ink-3">{{ error }}</p>
        </div>
      </div>
      <button
        type="button"
        @click="emit('retry')"
        class="h-9 px-3.5 rounded-lg border border-line-strong bg-surface text-xs font-medium text-ink hover:border-vermilion hover:text-vermilion inline-flex items-center gap-1.5 transition-colors cursor-pointer"
      >
        <RefreshCw class="w-3.5 h-3.5" aria-hidden="true" />
        重新加载
      </button>
    </section>

    <!-- 书目 -->
    <section class="pt-12">
      <div class="reveal reveal-1 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 class="font-serif text-2xl font-bold text-ink">全部图文专栏</h2>
          <p class="mt-1.5 text-xs leading-relaxed text-ink-3">
            共 {{ courses.length }} 卷 · 点击右上角读者证可随时切换「已购学员 / 未购试读」验证权限隔离
          </p>
        </div>
        <span class="font-mono text-xs text-ink-3 tabular-nums">
          VOL. {{ String(courses.length).padStart(2, '0') }}
        </span>
      </div>

      <!-- 骨架屏 -->
      <div
        v-if="loading"
        role="status"
        aria-busy="true"
        aria-label="加载专栏列表"
        class="mt-8 grid gap-x-10 gap-y-12 md:grid-cols-2 lg:grid-cols-3"
      >
        <div
          v-for="n in 3"
          :key="n"
          class="pt-6 border-t-2 border-line space-y-4 animate-pulse"
        >
          <div class="flex items-center justify-between">
            <div class="h-10 w-12 bg-paper-3 rounded" />
            <div class="h-5 w-20 bg-paper-3 rounded" />
          </div>
          <div class="h-6 w-4/5 bg-paper-3 rounded" />
          <div class="space-y-2">
            <div class="h-3.5 w-full bg-paper-3 rounded" />
            <div class="h-3.5 w-5/6 bg-paper-3 rounded" />
          </div>
          <div class="pt-6">
            <div class="h-10 w-full bg-paper-3 rounded-lg" />
          </div>
        </div>
      </div>

      <!-- 专栏网格 -->
      <div
        v-else-if="courses.length > 0"
        class="mt-8 grid gap-x-10 gap-y-12 md:grid-cols-2 lg:grid-cols-3"
      >
        <article
          v-for="(course, i) in courses"
          :key="course.id"
          :class="[
            'reveal group relative flex flex-col pt-6 border-t-2 transition-colors',
            accentOf(course.id),
          ]"
          :style="{ animationDelay: `${120 + i * 60}ms` }"
        >
          <div class="flex items-start justify-between gap-4">
            <span
              class="font-serif text-[44px] leading-none text-ink-3/50 group-hover:text-vermilion transition-colors duration-300 tabular-nums select-none"
            >
              {{ indexLabel(i) }}
            </span>

            <span
              v-if="course.isFree"
              class="px-2 py-0.5 rounded-[4px] border border-celadon/40 bg-celadon-soft text-celadon text-[11px] font-medium shrink-0"
            >
              免费公开专栏
            </span>
            <span
              v-else-if="course.purchased"
              class="px-2 py-0.5 rounded-[4px] border border-line-strong bg-surface text-ink-2 text-[11px] font-medium shrink-0 inline-flex items-center gap-1"
            >
              <CheckCircle2 class="w-3 h-3 text-celadon" aria-hidden="true" />
              已购专栏
            </span>
            <span
              v-else
              class="px-2 py-0.5 rounded-[4px] border border-ochre/40 bg-ochre-soft text-ochre text-[11px] font-medium shrink-0 inline-flex items-center gap-1"
            >
              <Lock class="w-3 h-3" aria-hidden="true" />
              付费 · 含试读
            </span>
          </div>

          <h3 class="mt-5 font-serif text-[22px] font-bold leading-snug text-ink">
            <button
              type="button"
              @click="openCourseEntry(course)"
              class="text-left hover:text-vermilion transition-colors duration-200 cursor-pointer"
            >
              {{ course.title }}
            </button>
          </h3>

          <p class="mt-3 text-[13.5px] leading-[1.8] text-ink-2 line-clamp-3">
            {{ course.subtitle }}
          </p>

          <div class="mt-auto pt-6">
            <div
              class="flex items-center justify-between pt-4 border-t border-line text-[11px] text-ink-3"
            >
              <span>{{ course.totalLessons }} 节图文</span>
              <span class="font-mono tabular-nums">
                {{ course.completedLessons }}/{{ course.totalLessons }} · {{ progressPct(course) }}%
              </span>
            </div>
            <div class="mt-2.5 h-[3px] bg-paper-3 overflow-hidden">
              <div
                class="h-full bg-ink group-hover:bg-vermilion transition-all duration-500"
                :style="{ width: `${progressPct(course)}%` }"
              />
            </div>

            <div class="mt-6 flex items-center gap-3">
              <button
                v-if="course.lastLessonId || course.firstLessonId"
                type="button"
                @click="openCourseEntry(course)"
                class="flex-1 h-10 px-4 rounded-lg bg-ink text-paper hover:bg-vermilion hover:text-white text-[13px] font-medium inline-flex items-center justify-center gap-2 transition-colors cursor-pointer"
              >
                <BookOpen class="w-3.5 h-3.5" aria-hidden="true" />
                {{ course.purchased || course.isFree ? '进入学习' : '免费试读' }}
              </button>
              <button
                v-if="!course.isFree"
                type="button"
                @click="emit('toggle-purchase', course.id, !course.purchased)"
                class="h-10 px-4 rounded-lg border border-line-strong bg-surface text-ink-2 hover:border-vermilion hover:text-vermilion text-[13px] font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer shrink-0 tabular-nums"
              >
                <Unlock class="w-3.5 h-3.5" aria-hidden="true" />
                {{ course.purchased ? '退课' : `¥${(course.priceCents / 100).toFixed(0)} 解锁` }}
              </button>
            </div>
          </div>
        </article>
      </div>

      <!-- 空状态 -->
      <div
        v-else-if="!error"
        class="mt-8 py-16 text-center border-t border-line text-sm text-ink-3"
      >
        暂无课程专栏，请稍后刷新重试。
      </div>
    </section>
  </main>
</template>
