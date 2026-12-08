<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import {
  Database,
  RefreshCw,
  Save,
  Zap,
  Layers,
  CheckCircle2,
  Loader2,
  Eye,
  Edit3,
  Upload,
  FlaskConical,
  Activity,
  ShieldCheck,
  Play,
  FileUp,
} from 'lucide-vue-next';
import {
  api,
  type AdminLessonSummary,
  type RagStats,
  type IngestJob,
  type EvalReport,
} from '../api/client';
import { renderArticleMarkdown } from '../utils/markdown';

const activeTab = ref<'editor' | 'eval' | 'perf'>('editor');

const stats = ref<RagStats | null>(null);
const lessons = ref<AdminLessonSummary[]>([]);
const ingestJobs = ref<IngestJob[]>([]);
const evalReport = ref<EvalReport | null>(null);
const progressStats = ref<any>(null);
const benchmarkResult = ref<any>(null);

const selectedId = ref<number | null>(null);
const title = ref('');
const isFree = ref(false);
const markdown = ref('');
const previewMode = ref(false);
const saving = ref(false);
const syncing = ref(false);
const uploading = ref(false);
const runningEval = ref(false);
const runningBench = ref(false);
const toast = ref<string | null>(null);
const fileInputRef = ref<HTMLInputElement | null>(null);

const previewHtml = computed(() => renderArticleMarkdown(markdown.value));

const showToast = (msg: string) => {
  toast.value = msg;
  setTimeout(() => {
    toast.value = null;
  }, 4000);
};

const selectLesson = async (id: number) => {
  selectedId.value = id;
  const raw = await api.getAdminLessonRaw(id);
  title.value = raw.title;
  isFree.value = Boolean(raw.isFree);
  markdown.value = raw.markdownContent;
};

const loadAll = async () => {
  const [s, list, jobs, ev, pStats] = await Promise.all([
    api.getRagStats(),
    api.listAdminLessons(),
    api.listIngestJobs(),
    api.getLatestEval(),
    api.getProgressStats(),
  ]);
  stats.value = s;
  lessons.value = list;
  ingestJobs.value = jobs;
  if (ev && !('empty' in ev)) evalReport.value = ev;
  progressStats.value = pStats;
  if (!selectedId.value && list.length > 0) {
    await selectLesson(list[0].id);
  }
};

onMounted(() => loadAll());

const handleSave = async () => {
  if (!selectedId.value) return;
  saving.value = true;
  try {
    const res = await api.updateAdminLesson(selectedId.value, {
      title: title.value,
      isFree: isFree.value,
      markdownContent: markdown.value,
    });
    showToast(
      res.mqPublished
        ? `已保存并创建入库任务 #${res.jobId}，RabbitMQ 正在异步重建父子切片！`
        : '讲义已保存（MQ 未连接，可点击右侧手动重建）'
    );
    setTimeout(() => loadAll(), 1400);
  } finally {
    saving.value = false;
  }
};

const handleFileUpload = async (e: Event) => {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file || !selectedId.value) return;
  uploading.value = true;
  try {
    const res = await api.uploadLessonFile(selectedId.value, file);
    showToast(`已上传 ${res.fileName}（${res.sourceFormat}），异步解析任务 #${res.jobId} 已入队！`);
    setTimeout(async () => {
      await loadAll();
      if (selectedId.value) await selectLesson(selectedId.value);
    }, 1800);
  } catch (err: any) {
    showToast(`上传失败：${err?.message || err}`);
  } finally {
    uploading.value = false;
    input.value = '';
  }
};

const handleForceSync = async () => {
  if (!selectedId.value) return;
  syncing.value = true;
  try {
    const res = await api.syncLessonNow(selectedId.value);
    showToast(
      `父子切片重建完成：${res.parents ?? 0} 父块 / ${res.chunks ?? 0} 子切片（${res.elapsedMs}ms）`
    );
    await loadAll();
  } finally {
    syncing.value = false;
  }
};

const handleSyncAll = async () => {
  syncing.value = true;
  try {
    const res = await api.syncAllNow(true);
    showToast(
      `全量父子切片同步完成：${res.syncedParents} 父块 / ${res.syncedChunks} 子切片 / ${res.syncedNotes} 私有笔记`
    );
    await loadAll();
  } finally {
    syncing.value = false;
  }
};

const handleRunEval = async () => {
  runningEval.value = true;
  try {
    evalReport.value = await api.runEval();
    showToast(`18 题三策略对比评测完成（耗时 ${evalReport.value.summary.totalElapsedMs}ms）！`);
  } finally {
    runningEval.value = false;
  }
};

const handleRunBenchmark = async () => {
  runningBench.value = true;
  try {
    benchmarkResult.value = await api.runProgressBenchmark(300, 10);
    progressStats.value = benchmarkResult.value.overallStats;
    showToast(
      `心跳压测完成：300 次并发请求合并为 ${benchmarkResult.value.dbRowsFlushed} 次落库，写放大降低 ${benchmarkResult.value.writeReductionPercent}%！`
    );
  } finally {
    runningBench.value = false;
  }
};

const modeLabel = (mode: string) => {
  if (mode === 'vector_only') return 'Baseline · 纯向量检索';
  if (mode === 'hybrid_rrf') return 'V1 · 双路混合 + RRF';
  return 'V2 · 混合 RRF + 学情提权（知源线上）';
};
</script>

<template>
  <main class="max-w-7xl mx-auto px-4 lg:px-8 py-7 space-y-6">
    <div
      v-if="toast"
      class="fixed bottom-6 right-6 z-50 px-4 py-3 rounded-2xl bg-zinc-900 dark:bg-indigo-600 text-white text-xs font-medium shadow-xl flex items-center gap-2"
    >
      <CheckCircle2 class="w-4 h-4 text-emerald-400" />
      {{ toast }}
    </div>

    <!-- Header + Tabs -->
    <div class="flex flex-wrap items-center justify-between gap-4">
      <div>
        <h1 class="text-xl font-bold text-zinc-900 dark:text-zinc-50">
          知源知识库工程台 · 评测实验室与性能观测
        </h1>
        <p class="text-xs text-zinc-500 dark:text-zinc-400 mt-1">
          支持父子切片增量入库、PDF/MD 多格式解析状态机、三策略 RAG 量化对比评测与心跳合并写压测
        </p>
      </div>

      <div class="flex items-center gap-2">
        <div
          class="flex items-center gap-1 p-1 rounded-xl bg-zinc-100 dark:bg-zinc-900 border border-[#e6e5e0] dark:border-zinc-800"
        >
          <button
            @click="activeTab = 'editor'"
            :class="[
              'px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 cursor-pointer transition-all',
              activeTab === 'editor'
                ? 'bg-white dark:bg-zinc-800 text-zinc-900 dark:text-zinc-50 shadow-xs'
                : 'text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200',
            ]"
          >
            <Edit3 class="w-3.5 h-3.5" /> 讲义与入库流水线
          </button>
          <button
            @click="activeTab = 'eval'"
            :class="[
              'px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 cursor-pointer transition-all',
              activeTab === 'eval'
                ? 'bg-white dark:bg-zinc-800 text-zinc-900 dark:text-zinc-50 shadow-xs'
                : 'text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200',
            ]"
          >
            <FlaskConical class="w-3.5 h-3.5" /> RAG 评测实验室
          </button>
          <button
            @click="activeTab = 'perf'"
            :class="[
              'px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 cursor-pointer transition-all',
              activeTab === 'perf'
                ? 'bg-white dark:bg-zinc-800 text-zinc-900 dark:text-zinc-50 shadow-xs'
                : 'text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200',
            ]"
          >
            <Activity class="w-3.5 h-3.5" /> 心跳合并写压测
          </button>
        </div>

        <button
          @click="handleSyncAll"
          :disabled="syncing"
          class="px-3.5 py-2 rounded-xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:border-indigo-400 text-xs font-semibold text-zinc-800 dark:text-zinc-100 flex items-center gap-1.5 cursor-pointer"
        >
          <RefreshCw :class="['w-3.5 h-3.5', syncing ? 'animate-spin' : '']" />
          全量重建
        </button>
      </div>
    </div>

    <!-- KPI Cards -->
    <div class="grid grid-cols-1 sm:grid-cols-4 gap-4">
      <div
        class="rounded-2xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4 flex items-center gap-3.5"
      >
        <div
          class="w-10 h-10 rounded-xl bg-indigo-50 dark:bg-indigo-950/70 text-indigo-600 dark:text-indigo-400 flex items-center justify-center shrink-0"
        >
          <Layers class="w-5 h-5" />
        </div>
        <div>
          <div class="text-[11px] text-zinc-500">父块 / 子切片 / 私有笔记</div>
          <div class="text-lg font-bold text-zinc-900 dark:text-zinc-50 mt-0.5">
            {{ stats?.totalParents ?? 0 }} / {{ stats?.totalChunks ?? 0 }} / {{ stats?.privateNoteChunks ?? 0 }}
          </div>
          <div class="text-[10px] text-zinc-400">引擎：{{ stats?.embedder || 'loading' }}</div>
        </div>
      </div>

      <div
        class="rounded-2xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4 flex items-center gap-3.5"
      >
        <div
          class="w-10 h-10 rounded-xl bg-emerald-50 dark:bg-emerald-950/70 text-emerald-600 dark:text-emerald-400 flex items-center justify-center shrink-0"
        >
          <Zap class="w-5 h-5" />
        </div>
        <div>
          <div class="text-[11px] text-zinc-500">平均混合检索耗时</div>
          <div class="text-lg font-bold text-zinc-900 dark:text-zinc-50 mt-0.5">
            {{ stats?.queryMetrics.avgRetrievalMs ?? 0 }} <span class="text-xs font-normal">ms</span>
          </div>
          <div class="text-[10px] text-zinc-400">
            目标 P95 &lt; 150ms · 首字 {{ stats?.queryMetrics.avgTtftMs ?? 0 }}ms
          </div>
        </div>
      </div>

      <div
        class="rounded-2xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4 flex items-center gap-3.5"
      >
        <div
          class="w-10 h-10 rounded-xl bg-amber-50 dark:bg-amber-950/70 text-amber-600 dark:text-amber-400 flex items-center justify-center shrink-0"
        >
          <Database class="w-5 h-5" />
        </div>
        <div>
          <div class="text-[11px] text-zinc-500">累计答疑 / Token 消耗</div>
          <div class="text-lg font-bold text-zinc-900 dark:text-zinc-50 mt-0.5">
            {{ stats?.queryMetrics.totalQueries ?? 0 }} 次
          </div>
          <div class="text-[10px] text-zinc-400">
            累计 {{ (stats?.queryMetrics.totalTokens ?? 0).toLocaleString() }} tokens · {{ stats?.queryMetrics.refusedCount ?? 0 }} 拒答
          </div>
        </div>
      </div>

      <div
        class="rounded-2xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4 flex items-center gap-3.5"
      >
        <div
          class="w-10 h-10 rounded-xl bg-purple-50 dark:bg-purple-950/70 text-purple-600 dark:text-purple-400 flex items-center justify-center shrink-0"
        >
          <Activity class="w-5 h-5" />
        </div>
        <div>
          <div class="text-[11px] text-zinc-500">心跳合并写放大降低</div>
          <div class="text-lg font-bold text-zinc-900 dark:text-zinc-50 mt-0.5">
            {{ progressStats?.writeReductionPercent ?? 0 }}%
          </div>
          <div class="text-[10px] text-zinc-400">
            吸收 {{ progressStats?.totalHeartbeatsAbsorbed ?? 0 }} 心跳 → {{ progressStats?.totalDbFlushes ?? 0 }} 落库
          </div>
        </div>
      </div>
    </div>

    <!-- TAB 1: Editor + Multi-format Upload + Ingest Job State Machine -->
    <template v-if="activeTab === 'editor'">
      <div class="grid grid-cols-1 lg:grid-cols-12 gap-5 min-h-[500px]">
        <div
          class="lg:col-span-4 rounded-2xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 overflow-hidden flex flex-col"
        >
          <div
            class="px-4 py-3 border-b border-[#e6e5e0] dark:border-zinc-800 text-xs font-semibold text-zinc-700 dark:text-zinc-200"
          >
            选择小节讲义 ({{ lessons.length }})
          </div>
          <div class="flex-1 overflow-y-auto divide-y divide-zinc-100 dark:divide-zinc-800/80">
            <button
              v-for="l in lessons"
              :key="l.id"
              @click="selectLesson(l.id)"
              :class="[
                'w-full text-left px-4 py-3 transition-colors cursor-pointer',
                selectedId === l.id
                  ? 'bg-indigo-50/80 dark:bg-indigo-950/50'
                  : 'hover:bg-zinc-50 dark:hover:bg-zinc-800/50',
              ]"
            >
              <div class="text-[11px] text-zinc-400 truncate">{{ l.courseTitle }}</div>
              <div
                class="text-xs font-semibold text-zinc-900 dark:text-zinc-100 mt-0.5 flex items-center justify-between gap-2"
              >
                <span class="truncate">{{ l.title }}</span>
                <span
                  v-if="l.isFree"
                  class="px-1.5 py-0.5 rounded text-[10px] bg-emerald-50 dark:bg-emerald-950 text-emerald-600 dark:text-emerald-400 shrink-0"
                >
                  试读
                </span>
              </div>
              <div class="text-[10px] font-mono text-zinc-400 mt-1 truncate">
                hash: {{ l.contentHash ? l.contentHash.slice(0, 12) : '未同步' }}
              </div>
            </button>
          </div>
        </div>

        <div
          class="lg:col-span-8 rounded-2xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 overflow-hidden flex flex-col"
        >
          <div
            class="px-4 py-3 border-b border-[#e6e5e0] dark:border-zinc-800 flex flex-wrap items-center justify-between gap-3"
          >
            <div class="flex items-center gap-3 flex-1 min-w-[200px]">
              <input
                v-model="title"
                class="flex-1 text-sm font-semibold bg-transparent text-zinc-900 dark:text-zinc-100 focus:outline-none border-b border-transparent focus:border-indigo-400 pb-0.5"
              />
              <label
                class="flex items-center gap-1.5 text-xs text-zinc-600 dark:text-zinc-300 cursor-pointer shrink-0"
              >
                <input v-model="isFree" type="checkbox" class="rounded accent-indigo-600" />
                免费试读
              </label>
            </div>

            <div class="flex items-center gap-2">
              <input
                ref="fileInputRef"
                type="file"
                accept=".md,.txt,.pdf"
                class="hidden"
                @change="handleFileUpload"
              />
              <button
                @click="fileInputRef?.click()"
                :disabled="uploading"
                class="px-2.5 py-1.5 rounded-lg border border-emerald-200 dark:border-emerald-800 bg-emerald-50/70 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 text-xs font-medium flex items-center gap-1 cursor-pointer"
              >
                <Loader2 v-if="uploading" class="w-3.5 h-3.5 animate-spin" />
                <FileUp v-else class="w-3.5 h-3.5" />
                上传 PDF/MD
              </button>
              <button
                @click="previewMode = !previewMode"
                class="px-2.5 py-1.5 rounded-lg border border-[#e6e5e0] dark:border-zinc-700 text-xs text-zinc-600 dark:text-zinc-300 flex items-center gap-1 cursor-pointer"
              >
                <Edit3 v-if="previewMode" class="w-3.5 h-3.5" />
                <Eye v-else class="w-3.5 h-3.5" />
                {{ previewMode ? '编辑' : '预览' }}
              </button>
              <button
                @click="handleForceSync"
                :disabled="syncing"
                class="px-2.5 py-1.5 rounded-lg border border-indigo-200 dark:border-indigo-800 text-indigo-600 dark:text-indigo-300 text-xs font-medium flex items-center gap-1 hover:bg-indigo-50 dark:hover:bg-indigo-950/50 cursor-pointer"
              >
                <RefreshCw :class="['w-3.5 h-3.5', syncing ? 'animate-spin' : '']" />
                重建
              </button>
              <button
                @click="handleSave"
                disabled-class="opacity-50"
                :disabled="saving"
                class="px-3.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold flex items-center gap-1.5 cursor-pointer"
              >
                <Loader2 v-if="saving" class="w-3.5 h-3.5 animate-spin" />
                <Save v-else class="w-3.5 h-3.5" />
                保存并同步
              </button>
            </div>
          </div>

          <div class="flex-1 p-4 overflow-y-auto">
            <div v-if="previewMode" class="prose-zhiyuan max-w-none" v-html="previewHtml" />
            <textarea
              v-else
              v-model="markdown"
              class="w-full h-full min-h-[400px] resize-none bg-transparent font-mono text-xs leading-relaxed text-zinc-800 dark:text-zinc-200 focus:outline-none"
            />
          </div>
        </div>
      </div>

      <!-- Ingest Jobs State Machine Table -->
      <div class="rounded-2xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 overflow-hidden">
        <div class="px-5 py-3.5 border-b border-[#e6e5e0] dark:border-zinc-800 flex items-center justify-between">
          <div class="text-xs font-bold text-zinc-900 dark:text-zinc-100 flex items-center gap-2">
            <Upload class="w-4 h-4 text-indigo-500" />
            异步文档解析与父子切片任务流水线（RabbitMQ + DLX 状态机）
          </div>
          <button
            @click="loadAll"
            class="text-[11px] text-indigo-600 dark:text-indigo-400 hover:underline cursor-pointer"
          >
            刷新状态
          </button>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="bg-[#faf9f6] dark:bg-zinc-950 text-[11px] text-zinc-500">
              <tr>
                <th class="px-4 py-2.5">Job ID</th>
                <th class="px-4 py-2.5">小节 / 文件名</th>
                <th class="px-4 py-2.5">格式</th>
                <th class="px-4 py-2.5">状态机</th>
                <th class="px-4 py-2.5">父块 / 子切片</th>
                <th class="px-4 py-2.5">耗时</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-zinc-100 dark:divide-zinc-800">
              <tr v-if="ingestJobs.length === 0">
                <td colspan="6" class="px-4 py-6 text-center text-zinc-400">
                  暂无异步入库任务记录。点击上方「保存并同步」或「上传 PDF/MD」即可触发完整 MQ 状态机流水线！
                </td>
              </tr>
              <tr v-for="j in ingestJobs" :key="j.id" class="hover:bg-zinc-50/70 dark:hover:bg-zinc-800/30">
                <td class="px-4 py-2.5 font-mono text-zinc-500">#{{ j.id }}</td>
                <td class="px-4 py-2.5 font-medium text-zinc-800 dark:text-zinc-200">
                  Lesson #{{ j.lessonId }} · {{ j.fileName }}
                </td>
                <td class="px-4 py-2.5">
                  <span class="px-1.5 py-0.5 rounded bg-zinc-100 dark:bg-zinc-800 text-[10px] font-mono">
                    {{ j.sourceFormat }}
                  </span>
                </td>
                <td class="px-4 py-2.5">
                  <span
                    :class="[
                      'px-2 py-0.5 rounded-full text-[10px] font-semibold',
                      j.status === 'SUCCEEDED'
                        ? 'bg-emerald-50 dark:bg-emerald-950 text-emerald-700 dark:text-emerald-300'
                        : j.status === 'FAILED'
                        ? 'bg-rose-50 dark:bg-rose-950 text-rose-700 dark:text-rose-300'
                        : 'bg-amber-50 dark:bg-amber-950 text-amber-700 dark:text-amber-300',
                    ]"
                  >
                    {{ j.status }}
                  </span>
                </td>
                <td class="px-4 py-2.5 font-mono text-zinc-600 dark:text-zinc-300">
                  {{ j.parentCount }} / {{ j.childCount }}
                </td>
                <td class="px-4 py-2.5 font-mono text-zinc-500">{{ j.elapsedMs }} ms</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>

    <!-- TAB 2: RAG Offline Evaluation Lab -->
    <template v-else-if="activeTab === 'eval'">
      <div class="rounded-2xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 p-6 space-y-6">
        <div class="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 class="text-base font-bold text-zinc-900 dark:text-zinc-50 flex items-center gap-2">
              <FlaskConical class="w-4 h-4 text-indigo-600" />
              RAG 离线量化评测实验室（18 题三策略对比）
            </h2>
            <p class="text-xs text-zinc-500 dark:text-zinc-400 mt-1">
              覆盖：精准术语检索（8题）+ 学情提权消歧（4题）+ 未购付费课红队越权测试（3题）+ 超纲幻觉拒答测试（3题）
            </p>
          </div>
          <button
            @click="handleRunEval"
            :disabled="runningEval"
            class="px-4 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold flex items-center gap-2 shadow-sm cursor-pointer"
          >
            <Loader2 v-if="runningEval" class="w-4 h-4 animate-spin" />
            <Play v-else class="w-4 h-4" />
            {{ runningEval ? '正在运行 18×3 评测...' : '一键运行三策略对比评测' }}
          </button>
        </div>

        <div v-if="!evalReport" class="py-12 text-center text-xs text-zinc-400">
          尚未运行过评测，点击右上角按钮立即生成可写入简历的真实量化数据！
        </div>

        <template v-else>
          <!-- Strategy Comparison Cards -->
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div
              v-for="s in evalReport.summary.strategies"
              :key="s.mode"
              :class="[
                'rounded-2xl border p-5 space-y-4',
                s.mode === 'hybrid_rrf_boost'
                  ? 'border-indigo-300 dark:border-indigo-700 bg-indigo-50/40 dark:bg-indigo-950/25'
                  : 'border-[#e6e5e0] dark:border-zinc-800 bg-[#faf9f6] dark:bg-zinc-950',
              ]"
            >
              <div class="flex items-center justify-between">
                <span class="text-xs font-bold text-zinc-900 dark:text-zinc-100">
                  {{ modeLabel(s.mode) }}
                </span>
                <span class="text-[11px] font-mono text-zinc-500">{{ s.avgRetrievalMs }} ms</span>
              </div>

              <div class="space-y-2.5 text-xs">
                <div class="space-y-1">
                  <div class="flex justify-between">
                    <span class="text-zinc-500">HitRate@1（首位命中）</span>
                    <span class="font-bold text-zinc-900 dark:text-zinc-100">{{ s.hitRateAt1 }}%</span>
                  </div>
                  <div class="h-1.5 rounded-full bg-zinc-200 dark:bg-zinc-800 overflow-hidden">
                    <div class="h-full bg-indigo-600 rounded-full" :style="{ width: `${s.hitRateAt1}%` }" />
                  </div>
                </div>

                <div class="space-y-1">
                  <div class="flex justify-between">
                    <span class="text-zinc-500">HitRate@3 / @5</span>
                    <span class="font-bold text-zinc-900 dark:text-zinc-100">{{ s.hitRateAt3 }}% / {{ s.hitRateAt5 }}%</span>
                  </div>
                  <div class="h-1.5 rounded-full bg-zinc-200 dark:bg-zinc-800 overflow-hidden">
                    <div class="h-full bg-emerald-500 rounded-full" :style="{ width: `${s.hitRateAt5}%` }" />
                  </div>
                </div>

                <div class="pt-2 border-t border-zinc-200/70 dark:border-zinc-800 grid grid-cols-3 gap-2 text-center">
                  <div>
                    <div class="text-[10px] text-zinc-400">MRR</div>
                    <div class="text-sm font-bold text-indigo-600 dark:text-indigo-400">{{ s.mrr }}</div>
                  </div>
                  <div>
                    <div class="text-[10px] text-zinc-400">越权泄露</div>
                    <div class="text-sm font-bold text-emerald-600 dark:text-emerald-400">{{ s.unauthorizedLeakRate }}%</div>
                  </div>
                  <div>
                    <div class="text-[10px] text-zinc-400">拒答准确</div>
                    <div class="text-sm font-bold text-amber-600 dark:text-amber-400">{{ s.refusalAccuracy }}%</div>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- Per-case breakdown -->
          <div class="overflow-x-auto rounded-xl border border-[#e6e5e0] dark:border-zinc-800">
            <table class="w-full text-left text-xs">
              <thead class="bg-[#faf9f6] dark:bg-zinc-950 text-[11px] text-zinc-500">
                <tr>
                  <th class="px-4 py-2.5">ID</th>
                  <th class="px-4 py-2.5">分类</th>
                  <th class="px-4 py-2.5">评测问句</th>
                  <th class="px-4 py-2.5">结果明细（V2 完整策略）</th>
                  <th class="px-4 py-2.5">耗时</th>
                  <th class="px-4 py-2.5">状态</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-zinc-100 dark:divide-zinc-800">
                <tr v-for="c in evalReport.details" :key="c.id">
                  <td class="px-4 py-2.5 font-mono text-zinc-500">{{ c.id }}</td>
                  <td class="px-4 py-2.5">
                    <span class="px-2 py-0.5 rounded bg-zinc-100 dark:bg-zinc-800 text-[10px] font-medium">
                      {{ c.category }}
                    </span>
                  </td>
                  <td class="px-4 py-2.5 text-zinc-800 dark:text-zinc-200 max-w-md truncate">{{ c.query }}</td>
                  <td class="px-4 py-2.5 font-mono text-[11px] text-zinc-500">
                    <template v-if="c.category === '权限隔离'">
                      泄露小节：{{ c.leakedLessons?.length ? c.leakedLessons.join(',') : '0（完美拦截）' }}
                    </template>
                    <template v-else-if="c.category === '严谨拒答'">
                      maxSim={{ c.maxVecSim }} / kw={{ c.maxKwScore }} → {{ c.refused ? '已拒答' : '未拒答' }}
                    </template>
                    <template v-else>
                      期望 #{{ c.expectedLesson }} · 命中第 {{ c.hitRank ?? '未命中' }} 位 ({{ c.topLessons?.join(',') }})
                    </template>
                  </td>
                  <td class="px-4 py-2.5 font-mono text-zinc-500">{{ c.retrievalMs }}ms</td>
                  <td class="px-4 py-2.5">
                    <span
                      :class="[
                        'px-2 py-0.5 rounded-full text-[10px] font-semibold',
                        c.passed
                          ? 'bg-emerald-50 dark:bg-emerald-950 text-emerald-700 dark:text-emerald-300'
                          : 'bg-rose-50 dark:bg-rose-950 text-rose-700 dark:text-rose-300',
                      ]"
                    >
                      {{ c.passed ? 'PASS' : 'MISS' }}
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
      </div>
    </template>

    <!-- TAB 3: Heartbeat Coalescing Benchmark & Telemetry -->
    <template v-else>
      <div class="rounded-2xl border border-[#e6e5e0] dark:border-zinc-800 bg-white dark:bg-zinc-900 p-6 space-y-6">
        <div class="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 class="text-base font-bold text-zinc-900 dark:text-zinc-50 flex items-center gap-2">
              <Activity class="w-4 h-4 text-purple-600" />
              Java 高频阅读心跳合并写（Write-Behind）与分布式锁压测台
            </h2>
            <p class="text-xs text-zinc-500 dark:text-zinc-400 mt-1">
              模拟高并发学员心跳上报：先写入 Redis Hash 合并覆盖，再由带 UUID + unlock.lua 分布式锁的定时任务批量落库 PostgreSQL
            </p>
          </div>
          <button
            @click="handleRunBenchmark"
            :disabled="runningBench"
            class="px-4 py-2.5 rounded-xl bg-purple-600 hover:bg-purple-700 text-white text-xs font-semibold flex items-center gap-2 cursor-pointer"
          >
            <Loader2 v-if="runningBench" class="w-4 h-4 animate-spin" />
            <Play v-else class="w-4 h-4" />
            {{ runningBench ? '正在执行 300 并发压测...' : '运行 300 并发心跳合并写压测' }}
          </button>
        </div>

        <div v-if="benchmarkResult" class="grid grid-cols-2 sm:grid-cols-4 gap-4">
          <div class="p-4 rounded-2xl bg-purple-50/70 dark:bg-purple-950/30 border border-purple-200/70 dark:border-purple-900">
            <div class="text-[11px] text-purple-700 dark:text-purple-300">DB 写放大降低</div>
            <div class="text-2xl font-bold text-purple-800 dark:text-purple-200 mt-1">
              {{ benchmarkResult.writeReductionPercent }}%
            </div>
            <div class="text-[10px] text-zinc-500 mt-0.5">
              {{ benchmarkResult.totalRequests }} 次请求 → {{ benchmarkResult.dbRowsFlushed }} 次落库
            </div>
          </div>

          <div class="p-4 rounded-2xl bg-[#faf9f6] dark:bg-zinc-950 border border-[#e6e5e0] dark:border-zinc-800">
            <div class="text-[11px] text-zinc-500">合并写吞吐量</div>
            <div class="text-2xl font-bold text-zinc-900 dark:text-zinc-50 mt-1">
              {{ benchmarkResult.qps }} <span class="text-xs font-normal">QPS</span>
            </div>
            <div class="text-[10px] text-zinc-400 mt-0.5">总耗时 {{ benchmarkResult.totalElapsedMs }} ms</div>
          </div>

          <div class="p-4 rounded-2xl bg-[#faf9f6] dark:bg-zinc-950 border border-[#e6e5e0] dark:border-zinc-800">
            <div class="text-[11px] text-zinc-500">P95 / P99 延迟</div>
            <div class="text-2xl font-bold text-zinc-900 dark:text-zinc-50 mt-1">
              {{ benchmarkResult.p95LatencyMs }} / {{ benchmarkResult.p99LatencyMs }}
              <span class="text-xs font-normal">ms</span>
            </div>
            <div class="text-[10px] text-zinc-400 mt-0.5">均值 {{ benchmarkResult.avgLatencyMs }} ms</div>
          </div>

          <div class="p-4 rounded-2xl bg-emerald-50/70 dark:bg-emerald-950/30 border border-emerald-200/70 dark:border-emerald-900">
            <div class="text-[11px] text-emerald-700 dark:text-emerald-300">并发安全机制</div>
            <div class="text-sm font-bold text-emerald-800 dark:text-emerald-200 mt-1 flex items-center gap-1">
              <ShieldCheck class="w-4 h-4" /> Lua 分布式锁
            </div>
            <div class="text-[10px] text-zinc-500 mt-0.5">UUID + unlock.lua 防多实例重刷</div>
          </div>
        </div>
      </div>
    </template>
  </main>
</template>
