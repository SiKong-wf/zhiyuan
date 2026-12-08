<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue';
import {
  BookOpen,
  SlidersHorizontal,
  Sun,
  Moon,
  ChevronDown,
  Check,
  ShieldCheck,
  Lock,
  UserCheck,
} from 'lucide-vue-next';
import type { DemoUser, CourseSummary } from '../api/client';

const props = defineProps<{
  activeTab: 'courses' | 'reader' | 'admin';
  darkMode: boolean;
  demoUsers: DemoUser[];
  currentUserId: number;
  courses: CourseSummary[];
  breadcrumb?: { courseTitle: string; lessonTitle: string };
}>();

const emit = defineEmits<{
  (e: 'navigate', tab: 'courses' | 'admin'): void;
  (e: 'toggle-dark'): void;
  (e: 'select-user', userId: number): void;
  (e: 'toggle-purchase', courseId: number, purchased: boolean): void;
}>();

const menuOpen = ref(false);
const menuRef = ref<HTMLElement | null>(null);
const triggerRef = ref<HTMLButtonElement | null>(null);

const currentUser = computed(
  () => props.demoUsers.find((u) => u.userId === props.currentUserId) || props.demoUsers[0]
);
const paidCourses = computed(() => props.courses.filter((c) => !c.isFree));

const closeMenu = (restoreFocus = false) => {
  if (!menuOpen.value) return;
  menuOpen.value = false;
  if (restoreFocus) triggerRef.value?.focus();
};

const onClickOutside = (e: MouseEvent) => {
  if (menuRef.value && !menuRef.value.contains(e.target as Node)) closeMenu(false);
};

const onKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Escape') closeMenu(true);
};

onMounted(() => {
  document.addEventListener('mousedown', onClickOutside);
  document.addEventListener('keydown', onKeydown);
});
onUnmounted(() => {
  document.removeEventListener('mousedown', onClickOutside);
  document.removeEventListener('keydown', onKeydown);
});
</script>

<template>
  <header
    class="sticky top-0 z-30 h-16 border-b border-line bg-paper/90 backdrop-blur-md transition-colors"
  >
    <div
      class="h-full max-w-[1680px] mx-auto px-4 sm:px-6 lg:px-8 flex items-center justify-between gap-3 sm:gap-6"
    >
      <!-- 左：朱砂印章标识 + 下划线式导航 + 阅读面包屑 -->
      <div class="flex items-center gap-4 sm:gap-7 min-w-0 h-full">
        <button
          type="button"
          @click="emit('navigate', 'courses')"
          aria-label="返回知源课程广场"
          class="group flex items-center gap-3 shrink-0 cursor-pointer"
        >
          <span
            aria-hidden="true"
            class="w-8 h-8 rounded-[8px] bg-vermilion text-white font-serif text-[17px] font-bold flex items-center justify-center shadow-[inset_0_1px_0_rgba(255,255,255,0.28)] transition-transform duration-200 group-hover:-translate-y-0.5"
          >
            知
          </span>
          <span class="flex flex-col text-left leading-none">
            <span class="font-serif text-[19px] font-bold tracking-tight text-ink">知源</span>
            <span class="hidden sm:block mt-1 text-[10px] uppercase tracking-[0.22em] text-ink-3">
              Zhiyuan · 书房
            </span>
          </span>
        </button>

        <nav class="flex items-center gap-1 h-full" aria-label="主导航">
          <button
            type="button"
            @click="emit('navigate', 'courses')"
            :aria-current="activeTab !== 'admin' ? 'page' : undefined"
            :class="[
              'h-full px-2 sm:px-3 text-xs sm:text-[13px] whitespace-nowrap shrink-0 flex items-center gap-1.5 border-b-2 -mb-px transition-colors cursor-pointer',
              activeTab === 'courses' || activeTab === 'reader'
                ? 'border-vermilion text-ink font-medium'
                : 'border-transparent text-ink-3 hover:text-ink',
            ]"
          >
            <BookOpen class="hidden sm:block w-3.5 h-3.5" aria-hidden="true" />
            课程广场
          </button>
          <button
            type="button"
            @click="emit('navigate', 'admin')"
            :aria-current="activeTab === 'admin' ? 'page' : undefined"
            :class="[
              'h-full px-2 sm:px-3 text-xs sm:text-[13px] whitespace-nowrap shrink-0 flex items-center gap-1.5 border-b-2 -mb-px transition-colors cursor-pointer',
              activeTab === 'admin'
                ? 'border-vermilion text-ink font-medium'
                : 'border-transparent text-ink-3 hover:text-ink',
            ]"
          >
            <SlidersHorizontal class="hidden sm:block w-3.5 h-3.5" aria-hidden="true" />
            知识库后台
          </button>
        </nav>

        <div
          v-if="breadcrumb && activeTab === 'reader'"
          class="hidden xl:flex items-center gap-2 text-xs text-ink-3 min-w-0"
        >
          <span class="h-3.5 w-px bg-line-strong shrink-0" aria-hidden="true" />
          <button
            type="button"
            @click="emit('navigate', 'courses')"
            class="truncate max-w-[200px] text-ink-2 hover:text-vermilion transition-colors cursor-pointer"
          >
            {{ breadcrumb.courseTitle }}
          </button>
          <span aria-hidden="true" class="text-ink-3/60">/</span>
          <span class="truncate max-w-[280px] text-ink-3">{{ breadcrumb.lessonTitle }}</span>
        </div>
      </div>

      <!-- 右：读者证身份切换 + 浅深切换 -->
      <div class="flex items-center gap-2.5 shrink-0">
        <div class="relative" ref="menuRef">
          <button
            ref="triggerRef"
            type="button"
            @click="menuOpen = !menuOpen"
            :aria-expanded="menuOpen"
            aria-haspopup="dialog"
            class="flex items-center gap-2.5 h-9 pl-1.5 pr-3 rounded-full border border-line bg-surface hover:border-line-strong transition-colors cursor-pointer"
          >
            <span
              aria-hidden="true"
              class="w-6 h-6 rounded-full bg-vermilion text-white font-serif text-xs font-bold flex items-center justify-center"
            >
              {{ currentUser?.name?.slice(0, 1) || '学' }}
            </span>
            <span class="hidden sm:flex items-center gap-2 text-xs">
              <span class="font-medium text-ink">{{ currentUser?.name || '演示学员' }}</span>
              <span class="px-1.5 py-0.5 rounded-[4px] border border-line text-[11px] text-ink-3">
                {{ currentUser?.roleLabel || '已购学员' }}
              </span>
            </span>
            <ChevronDown
              aria-hidden="true"
              :class="[
                'w-3.5 h-3.5 text-ink-3 transition-transform duration-200',
                menuOpen ? 'rotate-180' : '',
              ]"
            />
          </button>

          <div
            v-if="menuOpen"
            role="dialog"
            aria-label="切换演示身份"
            class="animate-modal-in absolute right-0 mt-2 w-[320px] max-w-[calc(100vw-2rem)] rounded-xl border border-line bg-surface shadow-[0_18px_50px_-18px_rgba(28,26,22,0.35)] p-3 z-50"
          >
            <div class="px-2 pt-1 pb-3 border-b border-line">
              <div class="text-xs font-semibold text-ink flex items-center gap-1.5">
                <UserCheck class="w-3.5 h-3.5 text-vermilion" aria-hidden="true" />
                读者证 · 切换演示身份
              </div>
              <p class="text-[11px] leading-relaxed text-ink-3 mt-1">
                不同身份的已购课程与私有笔记严格隔离，AI 助教仅在数据库层召回已授权内容。
              </p>
            </div>

            <div class="py-2 space-y-0.5">
              <button
                v-for="u in demoUsers"
                :key="u.userId"
                type="button"
                @click="
                  emit('select-user', u.userId);
                  closeMenu(true);
                "
                :class="[
                  'w-full text-left px-2.5 py-2 rounded-lg flex items-center justify-between gap-3 transition-colors cursor-pointer',
                  u.userId === currentUserId
                    ? 'bg-vermilion-soft text-ink'
                    : 'hover:bg-paper-2 text-ink-2',
                ]"
              >
                <div class="min-w-0">
                  <div class="text-xs font-semibold text-ink flex items-center gap-1.5">
                    <span>{{ u.name }}</span>
                    <span class="text-[10px] font-normal text-ink-3">{{ u.roleLabel }}</span>
                  </div>
                  <div class="text-[11px] text-ink-3 mt-0.5 line-clamp-2">
                    {{ u.description }}
                  </div>
                </div>
                <Check
                  v-if="u.userId === currentUserId"
                  class="w-4 h-4 text-vermilion shrink-0"
                  aria-hidden="true"
                />
              </button>
            </div>

            <div v-if="paidCourses.length > 0" class="pt-2.5 border-t border-line">
              <div class="px-2 mb-1.5 text-[11px] font-semibold text-ink-3 flex items-center gap-1.5">
                <ShieldCheck class="w-3.5 h-3.5 text-celadon" aria-hidden="true" />
                当前账号付费课权限
              </div>
              <div class="space-y-0.5">
                <div
                  v-for="c in paidCourses"
                  :key="c.id"
                  class="flex items-center justify-between gap-2 px-2 py-1.5 rounded-lg hover:bg-paper-2 transition-colors"
                >
                  <span class="text-xs text-ink-2 truncate">{{ c.title }}</span>
                  <button
                    type="button"
                    @click="emit('toggle-purchase', c.id, !c.purchased)"
                    :class="[
                      'px-2 py-0.5 rounded-[4px] text-[11px] font-medium shrink-0 flex items-center gap-1 border transition-colors cursor-pointer',
                      c.purchased
                        ? 'border-celadon/40 bg-celadon-soft text-celadon hover:border-celadon'
                        : 'border-ochre/40 bg-ochre-soft text-ochre hover:border-ochre',
                    ]"
                  >
                    <Check v-if="c.purchased" class="w-3 h-3" aria-hidden="true" />
                    <Lock v-else class="w-3 h-3" aria-hidden="true" />
                    {{ c.purchased ? '已购' : '未购' }}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>

        <button
          type="button"
          @click="emit('toggle-dark')"
          :title="darkMode ? '切换浅色宣纸书房' : '切换深色松烟护眼'"
          :aria-label="darkMode ? '切换浅色宣纸书房' : '切换深色松烟护眼'"
          class="w-9 h-9 rounded-full border border-line bg-surface flex items-center justify-center text-ink-2 hover:text-vermilion hover:border-line-strong transition-colors cursor-pointer"
        >
          <Sun v-if="darkMode" class="w-4 h-4" aria-hidden="true" />
          <Moon v-else class="w-4 h-4" aria-hidden="true" />
        </button>
      </div>
    </div>
  </header>
</template>
