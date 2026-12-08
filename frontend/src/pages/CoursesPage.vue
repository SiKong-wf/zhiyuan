<script setup lang="ts">
import { computed } from 'vue';
import { BookOpen, Lock, ArrowRight, Clock, Unlock, CheckCircle2 } from 'lucide-vue-next';
import type { CourseSummary, ProgressSnapshot } from '../api/client';

const props = defineProps<{
  courses: CourseSummary[];
  currentProgress: ProgressSnapshot | null;
}>();

const emit = defineEmits<{
  (e: 'open-lesson', courseId: number, lessonId: number): void;
  (e: 'toggle-purchase', courseId: number, purchased: boolean): void;
}>();

/* 每门课只用一个顶部色条区分，不做整块渐变封面 */
const THEME_RULE: Record<string, string> = {
  indigo: 'border-t-vermilion',
  amber: 'border-t-ochre',
  emerald: 'border-t-celadon',
};

const resumeCourse = computed(() =>
  props.currentProgress?.courseId
    ? props.courses.find((c) => c.id === props.currentProgress?.courseId) || null
    : null
);

const progressPct = (c: CourseSummary) =>
  c.totalLessons > 0 ? Math.round((c.completedLessons / c.totalLessons) * 100) : 0;

const indexLabel = (i: number) => String(i + 1).padStart(2, '0');
</script>

<template>
  <main class="max-w-[1240px] mx-auto px-5 lg:px-8 pt-12 pb-24">
    <!-- 社论式开篇 -->
    <section class="reveal grid lg:grid-cols-12 gap-10 lg:gap-12 items-end pb-12 border-b border-line">
      <div class="lg:col-span-7 space-y-6">
        <div class="flex items-center gap-3 text-[11px] uppercase tracking-[0.2em] text-ink-3">
          <span class="h-px w-8 bg-vermilion" />
          图文专栏 · 权限硬隔离 RAG
        </div>

        <h1
          class="font-serif text-[clamp(2.1rem,4.2vw,3.4rem)] font-bold leading-[1.16] tracking-[-0.01em] text-ink text-balance"
        >
          专注阅读每一节讲义，<br class="hidden sm:inline" />AI 助教懂你的进度
        </h1>

        <p class="max-w-[62ch] text-[15px] leading-[1.85] text-ink-2">
          知源实时同步你的阅读位置与已购权限：只检索你已购课程与免费试读讲义，支持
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
      </div>

      <!-- 借阅条：继续上次阅读 -->
      <div class="lg:col-span-5 lg:pl-10 lg:border-l lg:border-line">
        <div
          v-if="resumeCourse && currentProgress?.lessonId"
          class="reveal reveal-2 relative bg-surface border border-line p-6"
        >
          <span class="absolute left-0 top-0 bottom-0 w-[3px] bg-vermilion" />
          <div
            class="flex items-center justify-between text-[11px] uppercase tracking-[0.18em] text-ink-3"
          >
            <span class="flex items-center gap-1.5">
              <Clock class="w-3 h-3 text-vermilion" />
              继续上次阅读
            </span>
            <span class="font-mono text-ink-2">{{ currentProgress.readPercent ?? 0 }}%</span>
          </div>

          <div class="mt-4 font-serif text-xl font-bold leading-snug text-ink">
            {{ resumeCourse.title }}
          </div>
          <div v-if="currentProgress.activeHeading" class="mt-1.5 text-xs text-ink-3 truncate">
            上次读到：{{ currentProgress.activeHeading }}
          </div>

          <div class="mt-5 h-[3px] bg-paper-3 overflow-hidden">
            <div
              class="h-full bg-vermilion transition-all duration-500"
              :style="{ width: `${currentProgress.readPercent ?? 0}%` }"
            />
          </div>

          <button
            @click="emit('open-lesson', resumeCourse.id, currentProgress.lessonId!)"
            class="mt-5 w-full h-11 px-4 rounded-lg bg-ink text-paper hover:bg-vermilion hover:text-white text-[13px] font-medium inline-flex items-center justify-center gap-2 transition-colors cursor-pointer"
          >
            进入沉浸式阅读
            <ArrowRight class="w-3.5 h-3.5" />
          </button>
        </div>

        <div v-else class="text-sm leading-relaxed text-ink-3">
          还没有阅读记录。任选下方一卷开始阅读，系统会实时记录你的阅读位置与章节进度。
        </div>
      </div>
    </section>

    <!-- 书目 -->
    <section class="pt-12">
      <div class="reveal reveal-1 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 class="font-serif text-2xl font-bold text-ink">全部图文专栏</h2>
          <p class="mt-1.5 text-xs leading-relaxed text-ink-3">
            共 {{ courses.length }} 卷 · 点击右上角读者证可切换「已购学员 ／ 未购试读」验证权限隔离
          </p>
        </div>
        <span class="font-mono text-xs text-ink-3">VOL. {{ String(courses.length).padStart(2, '0') }}</span>
      </div>

      <div class="mt-8 grid gap-x-10 gap-y-12 md:grid-cols-2 lg:grid-cols-3">
        <article
          v-for="(course, i) in courses"
          :key="course.id"
          :class="[
            'reveal group relative flex flex-col pt-6 border-t-2 transition-colors',
            THEME_RULE[course.coverTheme] || THEME_RULE.indigo,
          ]"
          :style="{ animationDelay: `${140 + i * 70}ms` }"
        >
          <div class="flex items-start justify-between gap-4">
            <span
              class="font-serif text-[44px] leading-none text-ink-3/55 group-hover:text-vermilion transition-colors duration-300"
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
              class="px-2 py-0.5 rounded-[4px] border border-line-strong text-ink-2 text-[11px] font-medium shrink-0 inline-flex items-center gap-1"
            >
              <CheckCircle2 class="w-3 h-3 text-celadon" />
              已购专栏
            </span>
            <span
              v-else
              class="px-2 py-0.5 rounded-[4px] border border-ochre/40 bg-ochre-soft text-ochre text-[11px] font-medium shrink-0 inline-flex items-center gap-1"
            >
              <Lock class="w-3 h-3" />
              付费 · 含免费试读
            </span>
          </div>

          <h3
            class="mt-5 font-serif text-[22px] font-bold leading-snug text-ink group-hover:text-vermilion transition-colors duration-300"
          >
            {{ course.title }}
          </h3>

          <p class="mt-3 text-[13px] leading-[1.8] text-ink-2 line-clamp-3">
            {{ course.subtitle }}
          </p>

          <div class="mt-auto pt-6">
            <div
              class="flex items-center justify-between pt-4 border-t border-line text-[11px] text-ink-3"
            >
              <span>{{ course.totalLessons }} 节图文</span>
              <span class="font-mono">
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
                @click="
                  emit('open-lesson', course.id, (course.lastLessonId || course.firstLessonId)!)
                "
                class="flex-1 h-10 px-4 rounded-lg bg-ink text-paper hover:bg-vermilion hover:text-white text-[13px] font-medium inline-flex items-center justify-center gap-2 transition-colors cursor-pointer"
              >
                <BookOpen class="w-3.5 h-3.5" />
                {{ course.purchased ? '进入学习' : '免费试读' }}
              </button>
              <button
                v-if="!course.isFree"
                @click="emit('toggle-purchase', course.id, !course.purchased)"
                class="h-10 px-4 rounded-lg border border-line-strong text-ink-2 hover:border-vermilion hover:text-vermilion text-[13px] font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer shrink-0"
              >
                <Unlock class="w-3.5 h-3.5" />
                {{ course.purchased ? '退课' : `¥${(course.priceCents / 100).toFixed(0)} 解锁` }}
              </button>
            </div>
          </div>
        </article>
      </div>

      <!-- 空状态 -->
      <div
        v-if="courses.length === 0"
        class="mt-8 py-16 text-center border-t border-line text-sm text-ink-3"
      >
        暂无课程专栏，请稍后刷新重试。
      </div>
    </section>
  </main>
</template>
