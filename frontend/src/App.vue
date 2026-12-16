<script setup lang="ts">
import { onMounted, ref, watch } from 'vue';
import {
  api,
  clearAuthTokens,
  getAccessToken,
  setUnauthorizedHandler,
  type AuthUserProfile,
  type CourseSummary,
  type ProgressSnapshot,
} from './api/client';
import Navbar from './components/Navbar.vue';
import LoginPage from './pages/LoginPage.vue';
import CoursesPage from './pages/CoursesPage.vue';
import ReaderWorkspacePage from './pages/ReaderWorkspacePage.vue';
import AdminPage from './pages/AdminPage.vue';

type ViewState =
  | { type: 'courses' }
  | { type: 'reader'; courseId: number; lessonId: number }
  | { type: 'admin' };

const darkMode = ref(document.documentElement.classList.contains('dark'));
const view = ref<ViewState>({ type: 'courses' });
const currentUser = ref<AuthUserProfile | null>(null);
const checkingAuth = ref(true);
const courses = ref<CourseSummary[]>([]);
const currentProgress = ref<ProgressSnapshot | null>(null);
const loadingInitial = ref(true);
const loadError = ref<string | null>(null);
const pendingAnchor = ref<string | null>(null);
const breadcrumb = ref<{ courseTitle: string; lessonTitle: string } | undefined>();

const syncThemeColorMeta = (isDark: boolean) => {
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (meta) meta.content = isDark ? '#131210' : '#F6F3EC';
};

watch(
  darkMode,
  (v) => {
    document.documentElement.classList.toggle('dark', v);
    syncThemeColorMeta(v);
    try {
      localStorage.setItem('zhiyuan-theme', v ? 'dark' : 'light');
    } catch {
      // 隐私模式下 localStorage 不可用时静默降级
    }
  },
  { immediate: true }
);

const resetSessionState = () => {
  currentUser.value = null;
  courses.value = [];
  currentProgress.value = null;
  view.value = { type: 'courses' };
  breadcrumb.value = undefined;
};

setUnauthorizedHandler(() => {
  resetSessionState();
});

const refreshUserState = async () => {
  if (!currentUser.value) return;
  loadingInitial.value = courses.value.length === 0;
  loadError.value = null;
  try {
    const [me, courseList, prog] = await Promise.all([
      api.getMe(),
      api.listCourses(),
      api.getCurrentProgress(),
    ]);
    currentUser.value = me;
    courses.value = courseList;
    currentProgress.value = prog && prog.lessonId ? prog : null;
  } catch (e: any) {
    console.error('Failed to load initial state:', e);
    loadError.value = e?.message || '无法连接后端服务，请确认 Java (:8088) 与 AI (:8008) 服务已启动';
  } finally {
    loadingInitial.value = false;
  }
};

onMounted(async () => {
  const token = getAccessToken();
  if (!token) {
    checkingAuth.value = false;
    return;
  }
  try {
    currentUser.value = await api.getMe();
    await refreshUserState();
  } catch {
    clearAuthTokens();
    resetSessionState();
  } finally {
    checkingAuth.value = false;
  }
});

const handleAuthenticated = async (user: AuthUserProfile) => {
  currentUser.value = user;
  view.value = { type: 'courses' };
  await refreshUserState();
};

const handleLogout = async () => {
  await api.logout();
  resetSessionState();
};

const handleTogglePurchase = async (courseId: number, purchased: boolean) => {
  if (!currentUser.value) return;
  await api.toggleDemoPurchase(currentUser.value.userId, courseId, purchased);
  await refreshUserState();
};

const handleOpenLesson = (courseId: number, lessonId: number, anchor?: string) => {
  if (anchor) pendingAnchor.value = anchor;
  view.value = { type: 'reader', courseId, lessonId };
};

const handleNavigate = (tab: 'courses' | 'admin') => {
  if (tab === 'admin' && currentUser.value?.role !== 'ADMIN') {
    view.value = { type: 'courses' };
    return;
  }
  view.value = { type: tab };
  if (tab === 'courses') refreshUserState();
};
</script>

<template>
  <div v-if="checkingAuth" class="min-h-dvh bg-paper text-ink flex items-center justify-center">
    <div class="text-xs text-ink-3 tracking-wider">正在验证身份令牌…</div>
  </div>

  <LoginPage
    v-else-if="!currentUser"
    :dark-mode="darkMode"
    @authenticated="handleAuthenticated"
    @toggle-dark="darkMode = !darkMode"
  />

  <div v-else class="min-h-dvh bg-paper text-ink transition-colors duration-200">
    <a
      href="#main-content"
      class="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-70 focus:px-3 focus:py-1.5 focus:rounded-md focus:bg-ink focus:text-paper focus:text-xs focus:font-medium"
    >
      跳至主要内容
    </a>

    <Navbar
      :active-tab="view.type"
      :dark-mode="darkMode"
      :current-user="currentUser"
      :courses="courses"
      :breadcrumb="breadcrumb"
      @navigate="handleNavigate"
      @toggle-dark="darkMode = !darkMode"
      @logout="handleLogout"
      @toggle-purchase="handleTogglePurchase"
    />

    <div id="main-content">
      <CoursesPage
        v-if="view.type === 'courses'"
        :courses="courses"
        :current-progress="currentProgress"
        :loading="loadingInitial"
        :error="loadError"
        @open-lesson="handleOpenLesson"
        @toggle-purchase="handleTogglePurchase"
        @retry="refreshUserState()"
      />

      <ReaderWorkspacePage
        v-else-if="view.type === 'reader'"
        :user-id="currentUser.userId"
        :course-id="view.courseId"
        :lesson-id="view.lessonId"
        :pending-anchor="pendingAnchor"
        @clear-pending-anchor="pendingAnchor = null"
        @select-lesson="handleOpenLesson"
        @toggle-purchase="handleTogglePurchase"
        @breadcrumb-change="(b) => (breadcrumb = b)"
        @back-courses="handleNavigate('courses')"
      />

      <AdminPage v-else-if="currentUser.role === 'ADMIN'" />
    </div>
  </div>
</template>
