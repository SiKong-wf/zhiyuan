<script setup lang="ts">
import { ref } from 'vue';
import { Lock, User, UserPlus, LogIn, ShieldCheck, Loader2, Sun, Moon, AlertCircle } from 'lucide-vue-next';
import { api, type AuthUserProfile } from '../api/client';

defineProps<{
  darkMode: boolean;
}>();

const emit = defineEmits<{
  (e: 'authenticated', user: AuthUserProfile): void;
  (e: 'toggle-dark'): void;
}>();

const mode = ref<'login' | 'register'>('login');
const username = ref('');
const password = ref('');
const displayName = ref('');
const submitting = ref(false);
const errorMsg = ref<string | null>(null);

const switchMode = (next: 'login' | 'register') => {
  mode.value = next;
  errorMsg.value = null;
};

const handleSubmit = async () => {
  errorMsg.value = null;
  const u = username.value.trim();
  const p = password.value;

  if (u.length < (mode.value === 'register' ? 3 : 2)) {
    errorMsg.value = mode.value === 'register' ? '用户名至少需要 3 个字符' : '请输入有效的用户名';
    return;
  }
  if (p.length < 6) {
    errorMsg.value = '密码长度至少为 6 位';
    return;
  }

  submitting.value = true;
  try {
    const bundle =
      mode.value === 'login'
        ? await api.login(u, p)
        : await api.register(u, p, displayName.value.trim() || undefined);
    emit('authenticated', bundle.user);
  } catch (err: any) {
    errorMsg.value = err?.message || (mode.value === 'login' ? '登录失败，请检查账号和密码' : '注册失败，请稍后重试');
  } finally {
    submitting.value = false;
  }
};
</script>

<template>
  <div class="min-h-dvh bg-paper text-ink flex flex-col justify-between transition-colors duration-200">
    <!-- Top minimal bar -->
    <header class="h-16 max-w-5xl w-full mx-auto px-6 flex items-center justify-between">
      <div class="flex items-center gap-3">
        <span
          aria-hidden="true"
          class="w-8 h-8 rounded-[8px] bg-vermilion text-white font-serif text-[17px] font-bold flex items-center justify-center shadow-[inset_0_1px_0_rgba(255,255,255,0.28)]"
        >
          知
        </span>
        <div class="flex flex-col leading-none">
          <span class="font-serif text-[19px] font-bold tracking-tight text-ink">知源</span>
          <span class="mt-1 text-[10px] uppercase tracking-[0.22em] text-ink-3">Zhiyuan · 书房</span>
        </div>
      </div>

      <button
        type="button"
        @click="emit('toggle-dark')"
        :title="darkMode ? '切换浅色宣纸书房' : '切换深色松烟护眼'"
        class="w-9 h-9 rounded-full border border-line bg-surface flex items-center justify-center text-ink-2 hover:text-vermilion hover:border-line-strong transition-colors cursor-pointer"
      >
        <Sun v-if="darkMode" class="w-4 h-4" aria-hidden="true" />
        <Moon v-else class="w-4 h-4" aria-hidden="true" />
      </button>
    </header>

    <!-- Main auth container -->
    <main class="flex-1 flex items-center justify-center px-4 py-8">
      <div class="w-full max-w-[440px] space-y-6">
        <div class="text-center space-y-2">
          <h1 class="font-serif text-2xl sm:text-[28px] font-bold tracking-tight text-ink">
            {{ mode === 'login' ? '欢迎回到知源书房' : '创建你的知源账号' }}
          </h1>
          <p class="text-xs sm:text-[13px] text-ink-3 leading-relaxed">
            基于 JWT + RBAC 的生产级课程知识库与学情联动 AI 助教平台
          </p>
        </div>

        <div class="rounded-2xl border border-line bg-surface p-6 sm:p-7 shadow-[0_18px_50px_-24px_rgba(28,26,22,0.25)] space-y-5">
          <!-- Mode tabs -->
          <div class="grid grid-cols-2 p-1 rounded-xl bg-paper-2 border border-line">
            <button
              type="button"
              @click="switchMode('login')"
              :class="[
                'h-9 rounded-lg text-xs font-medium flex items-center justify-center gap-1.5 transition-colors cursor-pointer',
                mode === 'login'
                  ? 'bg-surface text-ink shadow-xs border border-line'
                  : 'text-ink-3 hover:text-ink',
              ]"
            >
              <LogIn class="w-3.5 h-3.5" aria-hidden="true" />
              账号登录
            </button>
            <button
              type="button"
              @click="switchMode('register')"
              :class="[
                'h-9 rounded-lg text-xs font-medium flex items-center justify-center gap-1.5 transition-colors cursor-pointer',
                mode === 'register'
                  ? 'bg-surface text-ink shadow-xs border border-line'
                  : 'text-ink-3 hover:text-ink',
              ]"
            >
              <UserPlus class="w-3.5 h-3.5" aria-hidden="true" />
              注册账号
            </button>
          </div>

          <form @submit.prevent="handleSubmit" class="space-y-4">
            <div class="space-y-1.5">
              <label for="auth-username" class="block text-xs font-medium text-ink-2">
                用户名
              </label>
              <div class="relative">
                <User
                  class="w-4 h-4 text-ink-3 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                  aria-hidden="true"
                />
                <input
                  id="auth-username"
                  v-model="username"
                  type="text"
                  autocomplete="username"
                  required
                  placeholder="例如：xiaoming 或 admin"
                  class="w-full h-10 pl-9 pr-3 rounded-lg border border-line bg-paper text-sm text-ink placeholder:text-ink-3/60 focus:outline-none focus:border-vermilion transition-colors"
                />
              </div>
            </div>

            <div v-if="mode === 'register'" class="space-y-1.5">
              <label for="auth-display-name" class="block text-xs font-medium text-ink-2">
                显示昵称（可选）
              </label>
              <input
                id="auth-display-name"
                v-model="displayName"
                type="text"
                maxlength="32"
                placeholder="例如：林深"
                class="w-full h-10 px-3 rounded-lg border border-line bg-paper text-sm text-ink placeholder:text-ink-3/60 focus:outline-none focus:border-vermilion transition-colors"
              />
            </div>

            <div class="space-y-1.5">
              <label for="auth-password" class="block text-xs font-medium text-ink-2">
                密码
              </label>
              <div class="relative">
                <Lock
                  class="w-4 h-4 text-ink-3 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                  aria-hidden="true"
                />
                <input
                  id="auth-password"
                  v-model="password"
                  type="password"
                  :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"
                  required
                  minlength="6"
                  placeholder="至少 6 位字符"
                  class="w-full h-10 pl-9 pr-3 rounded-lg border border-line bg-paper text-sm text-ink placeholder:text-ink-3/60 focus:outline-none focus:border-vermilion transition-colors"
                />
              </div>
            </div>

            <div
              v-if="errorMsg"
              role="alert"
              class="rounded-lg border border-vermilion/30 bg-vermilion-soft px-3 py-2.5 text-xs text-vermilion-ink flex items-start gap-2"
            >
              <AlertCircle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <span>{{ errorMsg }}</span>
            </div>

            <button
              type="submit"
              :disabled="submitting"
              class="w-full h-10 rounded-lg bg-ink text-paper hover:bg-vermilion hover:text-white disabled:opacity-50 text-xs font-medium flex items-center justify-center gap-2 transition-colors cursor-pointer"
            >
              <Loader2 v-if="submitting" class="w-4 h-4 animate-spin" aria-hidden="true" />
              <span>{{ submitting ? '正在验证…' : mode === 'login' ? '登录进入书房' : '完成注册并登录' }}</span>
            </button>
          </form>

          <div class="pt-4 border-t border-line space-y-2">
            <div class="text-[11px] font-semibold text-ink-2 flex items-center gap-1.5">
              <ShieldCheck class="w-3.5 h-3.5 text-celadon" aria-hidden="true" />
              本地开发内置测试账号（均走 BCrypt + JWT 真实鉴权）
            </div>
            <div class="grid grid-cols-2 gap-1.5 text-[11px] font-mono text-ink-3">
              <div class="px-2.5 py-1.5 rounded-md bg-paper border border-line">
                <div class="text-ink font-sans font-medium">管理员 (ADMIN)</div>
                <div>admin / admin123</div>
              </div>
              <div class="px-2.5 py-1.5 rounded-md bg-paper border border-line">
                <div class="text-ink font-sans font-medium">已购学员 (USER)</div>
                <div>xiaoming / zhiyuan123</div>
              </div>
              <div class="px-2.5 py-1.5 rounded-md bg-paper border border-line">
                <div class="text-ink font-sans font-medium">未购试读 (USER)</div>
                <div>guest / zhiyuan123</div>
              </div>
              <div class="px-2.5 py-1.5 rounded-md bg-paper border border-line">
                <div class="text-ink font-sans font-medium">全课 VIP (USER)</div>
                <div>xiaohong / zhiyuan123</div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </main>

    <footer class="py-5 text-center text-[11px] text-ink-3">
      Zhiyuan · 双向 JWT 鉴权 · SQL 权限硬过滤 · 全链路 TraceID
    </footer>
  </div>
</template>
