<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue';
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
  Search,
  ArrowRight,
  BookOpen,
  ChevronDown,
  ChevronRight,
  RotateCcw,
  Plus,
  X,
} from 'lucide-vue-next';
import {
  api,
  type AdminCourseSummary,
  type AdminLessonSummary,
  type RagStats,
  type IngestJob,
  type EvalReport,
} from '../api/client';
import { renderArticleMarkdown } from '../utils/markdown';

const activeTab = ref<'editor' | 'eval' | 'perf'>('editor');

const stats = ref<RagStats | null>(null);
const courses = ref<AdminCourseSummary[]>([]);
const lessons = ref<AdminLessonSummary[]>([]);
const ingestJobs = ref<IngestJob[]>([]);
const evalReport = ref<EvalReport | null>(null);
const progressStats = ref<any>(null);
const benchmarkResult = ref<any>(null);

const selectedBookCourseId = ref<number | null>(null);
const bookImportMode = ref<'APPEND' | 'REPLACE'>('APPEND');
const bookFreeFirstLesson = ref(true);
const importingBook = ref(false);
const bookFileInputRef = ref<HTMLInputElement | null>(null);
const expandedJobIds = ref<Record<number, boolean>>({});
let pollTimer: number | null = null;

const showCreateCourseModal = ref(false);
const creatingCourse = ref(false);
const newCourseTitle = ref('');
const newCourseSubtitle = ref('');
const newCourseIsFree = ref(true);
const newCoursePriceYuan = ref('0');

const lessonQuery = ref('');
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

let toastTimer: number | null = null;

const previewHtml = computed(() => renderArticleMarkdown(markdown.value));

const filteredLessons = computed(() => {
  const q = lessonQuery.value.trim().toLowerCase();
  if (!q) return lessons.value;
  return lessons.value.filter(
    (l) => l.title.toLowerCase().includes(q) || l.courseTitle.toLowerCase().includes(q)
  );
});

const showToast = (msg: string) => {
  toast.value = msg;
  if (toastTimer) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.value = null;
  }, 4200);
};

const selectLesson = async (id: number) => {
  selectedId.value = id;
  try {
    const raw = await api.getAdminLessonRaw(id);
    title.value = raw.title;
    isFree.value = Boolean(raw.isFree);
    markdown.value = raw.markdownContent;
  } catch (err: any) {
    showToast(`加载讲义失败：${err?.message || err}`);
  }
};

const syncPolling = () => {
  const hasActive = ingestJobs.value.some((j) =>
    ['PENDING', 'PARSING', 'EMBEDDING'].includes(j.status)
  );
  if (hasActive && !pollTimer) {
    pollTimer = window.setInterval(() => {
      loadAll();
    }, 2000);
  } else if (!hasActive && pollTimer) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
};

const loadAll = async () => {
  try {
    const [s, courseList, list, jobs, ev, pStats] = await Promise.all([
      api.getRagStats(),
      api.listAdminCourses(),
      api.listAdminLessons(),
      api.listIngestJobs(),
      api.getLatestEval(),
      api.getProgressStats(),
    ]);
    stats.value = s;
    courses.value = courseList;
    lessons.value = list;
    ingestJobs.value = jobs;
    if (ev && !('empty' in ev)) evalReport.value = ev;
    progressStats.value = pStats;
    if (!selectedBookCourseId.value && courseList.length > 0) {
      selectedBookCourseId.value = courseList[0].id;
    }
    if (!selectedId.value && list.length > 0) {
      await selectLesson(list[0].id);
    }
    syncPolling();
  } catch (err: any) {
    showToast(`工程台数据加载失败：${err?.message || err}`);
  }
};

onMounted(() => loadAll());
onUnmounted(() => {
  if (pollTimer) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
});

const openCreateCourseModal = () => {
  newCourseTitle.value = '';
  newCourseSubtitle.value = '';
  newCourseIsFree.value = true;
  newCoursePriceYuan.value = '0';
  showCreateCourseModal.value = true;
};

const handleCreateCourse = async () => {
  const trimmed = newCourseTitle.value.trim();
  if (!trimmed) {
    showToast('请先填写课程标题');
    return;
  }
  creatingCourse.value = true;
  try {
    const yuan = Math.max(0, Number.parseFloat(newCoursePriceYuan.value || '0') || 0);
    const created = await api.createAdminCourse({
      title: trimmed,
      subtitle: newCourseSubtitle.value.trim(),
      isFree: newCourseIsFree.value,
      priceCents: newCourseIsFree.value ? 0 : Math.round(yuan * 100),
    });
    showCreateCourseModal.value = false;
    await loadAll();
    selectedBookCourseId.value = created.id;
    showToast(`课程 #${created.id}《${created.title}》创建成功，已自动选中，可直接上传整书`);
  } catch (err: any) {
    showToast(`新建课程失败：${err?.message || err}`);
  } finally {
    creatingCourse.value = false;
  }
};

const isMarkdownFile = (fileName: string) => /\.(md|markdown)$/i.test(fileName.trim());

const handleBookImportUpload = async (e: Event) => {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file || !selectedBookCourseId.value) return;
  if (!isMarkdownFile(file.name)) {
    showToast('仅支持上传 Markdown (.md / .markdown) 文档');
    input.value = '';
    return;
  }
  importingBook.value = true;
  try {
    const res = await api.importCourseBook(
      selectedBookCourseId.value,
      file,
      bookImportMode.value,
      bookFreeFirstLesson.value
    );
    expandedJobIds.value[res.jobId] = true;
    showToast(
      `整书《${res.fileName}》已提交拆书入库（主任务 #${res.jobId}，模式：${res.importMode}），正在自动拆章拆节并扇出向量化`
    );
    await loadAll();
  } catch (err: any) {
    showToast(`整书导入失败：${err?.message || err}`);
  } finally {
    importingBook.value = false;
    input.value = '';
  }
};

const handleRetryJob = async (jobId: number) => {
  try {
    await api.retryIngestJob(jobId);
    showToast(`已重新投递小节任务 #${jobId} 到 RabbitMQ`);
    await loadAll();
  } catch (err: any) {
    showToast(`重试失败：${err?.message || err}`);
  }
};

const toggleJobExpand = (jobId: number) => {
  expandedJobIds.value[jobId] = !expandedJobIds.value[jobId];
};

const courseTitleById = (courseId: number) => {
  return courses.value.find((c) => c.id === courseId)?.title || `Course #${courseId}`;
};

const handleSave = async () => {
  if (!selectedId.value) return;
  saving.value = true;
  try {
    const res = await api.updateAdminLesson(selectedId.value, {
      title: title.value,
      isFree: isFree.value,
      markdownContent: markdown.value,
    });
    showToast(`已保存并创建入库任务 #${res.jobId}，等待消息投递`);
    setTimeout(() => loadAll(), 1400);
  } catch (err: any) {
    showToast(`保存失败：${err?.message || err}`);
  } finally {
    saving.value = false;
  }
};

const handleFileUpload = async (e: Event) => {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file || !selectedId.value) return;
  if (!isMarkdownFile(file.name)) {
    showToast('仅支持上传 Markdown (.md / .markdown) 文档');
    input.value = '';
    return;
  }
  uploading.value = true;
  try {
    const res = await api.uploadLessonFile(selectedId.value, file);
    showToast(`已上传 ${res.fileName}，异步切片任务 #${res.jobId} 已入队`);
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
      `切片重建完成：${res.chunks ?? 0} 个知识切片（${res.elapsedMs}ms）`
    );
    await loadAll();
  } catch (err: any) {
    showToast(`重建失败：${err?.message || err}`);
  } finally {
    syncing.value = false;
  }
};

const handleSyncAll = async () => {
  syncing.value = true;
  try {
    const res = await api.syncAllNow(true);
    showToast(
      `全量切片同步完成：${res.syncedChunks} 知识切片 / ${res.syncedNotes} 私有笔记`
    );
    await loadAll();
  } catch (err: any) {
    showToast(`全量重建失败：${err?.message || err}`);
  } finally {
    syncing.value = false;
  }
};

const handleRunEval = async (includeJudge = false) => {
  runningEval.value = true;
  try {
    evalReport.value = await api.runEval(includeJudge);
    const judgeTag = includeJudge ? '（含 LLM-as-a-Judge 忠实度评测）' : '';
    showToast(`${evalReport.value.caseCount} 题三策略对比评测完成${judgeTag}（总耗时 ${evalReport.value.summary.totalElapsedMs}ms）`);
  } catch (err: any) {
    showToast(`评测执行失败：${err?.message || err}`);
  } finally {
    runningEval.value = false;
  }
};

const handleRunBenchmark = async () => {
  runningBench.value = true;
  try {
    benchmarkResult.value = await api.runProgressBenchmark(300, 10);
    progressStats.value = benchmarkResult.value.overallStats;
    const result = benchmarkResult.value;
    showToast(result.complete
      ? `时长核对通过，${result.totalRequests} 次上报合并为 ${result.dbRowsFlushed} 行进度写入`
      : '压测未完成或时长未对齐，本次不计算合并率');
  } catch (err: any) {
    showToast(`压测执行失败：${err?.message || err}`);
  } finally {
    runningBench.value = false;
  }
};

const modeLabel = (mode: string) => {
  if (mode === 'vector_only') return 'Baseline · 纯向量检索';
  if (mode === 'hybrid_rrf') return 'V1 · 双路混合 + RRF';
  return 'V2 · 混合 RRF + 学情提权';
};
</script>

<template>
  <main class="max-w-[1360px] mx-auto px-5 lg:px-8 py-9 pb-20 space-y-8">
    <!-- 全局 Toast -->
    <div
      v-if="toast"
      role="status"
      aria-live="polite"
      class="animate-modal-in fixed bottom-6 right-6 z-70 max-w-md px-4 py-3 rounded-lg bg-ink text-paper border border-line-strong shadow-[0_18px_40px_-14px_rgba(28,26,22,0.5)] text-xs font-medium flex items-center gap-2.5"
    >
      <CheckCircle2 class="w-4 h-4 text-celadon shrink-0" aria-hidden="true" />
      <span class="leading-relaxed">{{ toast }}</span>
    </div>

    <!-- 页头 + 视图切换 -->
    <header class="reveal flex flex-wrap items-end justify-between gap-5 pb-7 border-b border-line">
      <div class="space-y-2.5">
        <div class="flex items-center gap-2.5 text-[11px] uppercase tracking-[0.2em] text-ink-3">
          <span class="h-px w-6 bg-vermilion" aria-hidden="true" />
          Engineering Console · RAG &amp; Telemetry
        </div>
        <h1 class="font-serif text-2xl sm:text-[28px] font-bold text-ink leading-tight">
          知源知识库工程台
        </h1>
        <p class="text-xs text-ink-3 leading-relaxed max-w-2xl">
          动态窗口增量入库、Markdown 拆章解析状态机、三策略 RAG 量化对比评测与高并发心跳合并写压测。
        </p>
      </div>

      <div class="flex flex-wrap items-center gap-2.5">
        <div
          role="tablist"
          aria-label="工程台功能模块"
          class="flex items-center gap-0.5 p-1 rounded-lg bg-paper-2 border border-line"
        >
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'editor'"
            @click="activeTab = 'editor'"
            :class="[
              'h-8 px-3 rounded-md text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer transition-colors',
              activeTab === 'editor'
                ? 'bg-surface text-ink border border-line shadow-[0_1px_2px_rgba(28,26,22,0.05)]'
                : 'border border-transparent text-ink-3 hover:text-ink',
            ]"
          >
            <Edit3 class="w-3.5 h-3.5" aria-hidden="true" />
            讲义与入库
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'eval'"
            @click="activeTab = 'eval'"
            :class="[
              'h-8 px-3 rounded-md text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer transition-colors',
              activeTab === 'eval'
                ? 'bg-surface text-ink border border-line shadow-[0_1px_2px_rgba(28,26,22,0.05)]'
                : 'border border-transparent text-ink-3 hover:text-ink',
            ]"
          >
            <FlaskConical class="w-3.5 h-3.5" aria-hidden="true" />
            RAG 评测实验室
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'perf'"
            @click="activeTab = 'perf'"
            :class="[
              'h-8 px-3 rounded-md text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer transition-colors',
              activeTab === 'perf'
                ? 'bg-surface text-ink border border-line shadow-[0_1px_2px_rgba(28,26,22,0.05)]'
                : 'border border-transparent text-ink-3 hover:text-ink',
            ]"
          >
            <Activity class="w-3.5 h-3.5" aria-hidden="true" />
            心跳压测台
          </button>
        </div>

        <button
          type="button"
          @click="handleSyncAll"
          :disabled="syncing"
          class="h-10 px-3.5 rounded-lg border border-line-strong bg-surface hover:border-vermilion hover:text-vermilion disabled:opacity-50 text-xs font-medium text-ink inline-flex items-center gap-1.5 transition-colors cursor-pointer"
        >
          <RefreshCw
            :class="['w-3.5 h-3.5', syncing ? 'animate-spin text-vermilion' : '']"
            aria-hidden="true"
          />
          全量重建
        </button>
      </div>
    </header>

    <!-- 账册式四栏 KPI 指标带 -->
    <section
      aria-label="核心运行指标"
      class="reveal reveal-1 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 rounded-lg border border-line bg-surface divide-y sm:divide-y-0 sm:divide-x divide-line overflow-hidden"
    >
      <div class="p-5 space-y-2">
        <div class="flex items-center justify-between text-[11px] text-ink-3">
          <span>课程切片 / 私有笔记</span>
          <Layers class="w-3.5 h-3.5 text-vermilion" aria-hidden="true" />
        </div>
        <div class="font-serif text-2xl font-bold text-ink tabular-nums tracking-tight">
          {{ stats?.totalChunks ?? 0 }}
          <span class="text-ink-3/60 font-normal">/</span>
          {{ stats?.privateNoteChunks ?? 0 }}
        </div>
        <div class="text-[11px] font-mono text-ink-3 truncate">
          引擎：{{ stats?.embedder || 'loading…' }}
        </div>
      </div>

      <div class="p-5 space-y-2">
        <div class="flex items-center justify-between text-[11px] text-ink-3">
          <span>平均混合检索耗时</span>
          <Zap class="w-3.5 h-3.5 text-celadon" aria-hidden="true" />
        </div>
        <div class="font-serif text-2xl font-bold text-ink tabular-nums tracking-tight">
          {{ stats?.queryMetrics.avgRetrievalMs ?? 0 }}
          <span class="font-mono text-xs font-normal text-ink-3 ml-0.5">ms</span>
        </div>
        <div class="text-[11px] font-mono text-ink-3 tabular-nums">
          目标 P95 &lt; 150ms · 首字 {{ stats?.queryMetrics.avgTtftMs ?? 0 }}ms
        </div>
      </div>

      <div class="p-5 space-y-2">
        <div class="flex items-center justify-between text-[11px] text-ink-3">
          <span>累计答疑 / Token 消耗</span>
          <Database class="w-3.5 h-3.5 text-ochre" aria-hidden="true" />
        </div>
        <div class="font-serif text-2xl font-bold text-ink tabular-nums tracking-tight">
          {{ stats?.queryMetrics.totalQueries ?? 0 }}
          <span class="font-sans text-xs font-normal text-ink-3 ml-0.5">次</span>
        </div>
        <div class="text-[11px] font-mono text-ink-3 tabular-nums">
          {{ (stats?.queryMetrics.totalTokens ?? 0).toLocaleString() }} tokens ·
          {{ stats?.queryMetrics.refusedCount ?? 0 }} 拒答
        </div>
      </div>

      <div class="p-5 space-y-2">
        <div class="flex items-center justify-between text-[11px] text-ink-3">
          <span>心跳合并写放大降低</span>
          <Activity class="w-3.5 h-3.5 text-mineral" aria-hidden="true" />
        </div>
        <div class="font-serif text-2xl font-bold text-ink tabular-nums tracking-tight">
          {{ progressStats?.writeReductionPercent == null ? '—' : progressStats.writeReductionPercent + '%' }}
        </div>
        <div class="text-[11px] font-mono text-ink-3 tabular-nums">
          {{ progressStats?.totalHeartbeatsAbsorbed ?? 0 }} 心跳 →
          {{ progressStats?.totalDbFlushes ?? 0 }} 落库
        </div>
      </div>
    </section>

    <!-- TAB 1: 讲义编校与入库流水线 -->
    <template v-if="activeTab === 'editor'">
      <!-- 整书导入（自动拆章拆节 + MQ 扇出） -->
      <section
        class="reveal reveal-2 rounded-lg border border-line bg-surface px-5 py-4 flex flex-wrap items-center justify-between gap-4"
      >
        <div class="space-y-1">
          <div class="text-xs font-semibold text-ink flex items-center gap-2">
            <BookOpen class="w-4 h-4 text-vermilion" aria-hidden="true" />
            整书上传与自动拆章拆节（Markdown #·## 自动解析 → MQ 扇出入库）
          </div>
          <p class="text-[11px] text-ink-3">
            上传整本 Markdown 文档后自动拆为多章多小节写入 <code class="font-mono">lessons</code>，再为每节扇出独立向量化子任务。
          </p>
        </div>

        <div class="flex flex-wrap items-center gap-2.5">
          <select
            v-model="selectedBookCourseId"
            aria-label="选择目标课程"
            class="h-8 px-2.5 rounded-md border border-line bg-paper text-xs text-ink focus:outline-none focus:border-vermilion"
          >
            <option v-for="c in courses" :key="c.id" :value="c.id">
              课程 #{{ c.id }} · {{ c.title }}
            </option>
          </select>

          <button
            type="button"
            @click="openCreateCourseModal"
            class="h-8 px-2.5 rounded-md border border-line bg-paper hover:border-vermilion hover:text-vermilion text-xs text-ink font-medium inline-flex items-center gap-1 transition-colors cursor-pointer"
          >
            <Plus class="w-3.5 h-3.5" aria-hidden="true" />
            新建课程
          </button>

          <select
            v-model="bookImportMode"
            aria-label="导入模式"
            class="h-8 px-2.5 rounded-md border border-line bg-paper text-xs text-ink focus:outline-none focus:border-vermilion"
          >
            <option value="APPEND">追加章节 (APPEND)</option>
            <option value="REPLACE">覆盖整课 (REPLACE)</option>
          </select>

          <label class="flex items-center gap-1.5 text-xs text-ink-2 cursor-pointer select-none">
            <input
              v-model="bookFreeFirstLesson"
              type="checkbox"
              class="rounded accent-[var(--vermilion)]"
            />
            第 1 节试读
          </label>

          <input
            ref="bookFileInputRef"
            type="file"
            accept=".md,.markdown"
            class="hidden"
            @change="handleBookImportUpload"
          />
          <button
            type="button"
            @click="bookFileInputRef?.click()"
            :disabled="importingBook || !selectedBookCourseId"
            class="h-8 px-3.5 rounded-md bg-ink text-paper hover:bg-vermilion hover:text-white disabled:opacity-45 text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer"
          >
            <Loader2 v-if="importingBook" class="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
            <Upload v-else class="w-3.5 h-3.5" aria-hidden="true" />
            {{ importingBook ? '正在上传整书…' : '上传整书 Markdown' }}
          </button>
        </div>
      </section>

      <section
        class="reveal reveal-2 grid grid-cols-1 lg:grid-cols-12 rounded-lg border border-line bg-surface overflow-hidden min-h-[540px]"
      >
        <!-- 左：讲义卷宗目录 -->
        <div
          class="lg:col-span-4 border-b lg:border-b-0 lg:border-r border-line bg-paper-2/60 flex flex-col max-h-[600px]"
        >
          <div class="p-3.5 border-b border-line space-y-2.5">
            <div class="flex items-center justify-between text-xs font-semibold text-ink">
              <span>小节讲义索引</span>
              <span class="font-mono text-[11px] font-normal text-ink-3 tabular-nums">
                {{ filteredLessons.length }} / {{ lessons.length }}
              </span>
            </div>
            <div class="relative">
              <Search
                class="w-3.5 h-3.5 text-ink-3 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none"
                aria-hidden="true"
              />
              <input
                v-model="lessonQuery"
                type="search"
                aria-label="筛选小节讲义"
                placeholder="筛选专栏或小节标题…"
                class="w-full h-8 pl-8 pr-3 rounded-md border border-line bg-surface text-xs text-ink placeholder:text-ink-3 focus:outline-none focus:border-vermilion"
              />
            </div>
          </div>

          <div class="flex-1 overflow-y-auto divide-y divide-line">
            <button
              v-for="l in filteredLessons"
              :key="l.id"
              type="button"
              @click="selectLesson(l.id)"
              :class="[
                'w-full text-left px-4 py-3 transition-colors cursor-pointer border-l-2',
                selectedId === l.id
                  ? 'border-l-vermilion bg-surface'
                  : 'border-l-transparent hover:bg-paper-3/50',
              ]"
            >
              <div class="text-[10.5px] text-ink-3 truncate">{{ l.courseTitle }}</div>
              <div class="text-xs font-semibold text-ink mt-0.5 flex items-center justify-between gap-2">
                <span class="truncate">{{ l.title }}</span>
                <span
                  v-if="l.isFree"
                  class="px-1.5 py-px rounded-[3px] border border-celadon/35 bg-celadon-soft text-celadon text-[10px] font-medium shrink-0"
                >
                  试读
                </span>
              </div>
              <div class="text-[10px] font-mono text-ink-3 mt-1 truncate">
                hash: {{ l.contentHash ? l.contentHash.slice(0, 12) : '未同步' }}
              </div>
            </button>
            <div
              v-if="filteredLessons.length === 0"
              class="px-4 py-10 text-center text-xs text-ink-3"
            >
              没有匹配的讲义小节
            </div>
          </div>
        </div>

        <!-- 右：纸面编校与预览 -->
        <div class="lg:col-span-8 flex flex-col min-h-[520px]">
          <div
            class="px-4 py-3 border-b border-line bg-surface flex flex-wrap items-center justify-between gap-3"
          >
            <div class="flex items-center gap-3 flex-1 min-w-[200px]">
              <input
                v-model="title"
                aria-label="小节标题"
                class="flex-1 font-serif text-[15px] font-bold bg-transparent text-ink focus:outline-none border-b border-transparent focus:border-vermilion pb-0.5"
              />
              <label
                class="flex items-center gap-1.5 text-xs text-ink-2 cursor-pointer shrink-0 select-none"
              >
                <input
                  v-model="isFree"
                  type="checkbox"
                  class="rounded accent-[var(--vermilion)]"
                />
                免费试读
              </label>
            </div>

            <div class="flex flex-wrap items-center gap-1.5">
              <input
                ref="fileInputRef"
                type="file"
                accept=".md,.markdown"
                class="hidden"
                @change="handleFileUpload"
              />
              <button
                type="button"
                @click="fileInputRef?.click()"
                :disabled="uploading"
                class="h-8 px-2.5 rounded-md border border-celadon/40 bg-celadon-soft text-celadon hover:border-celadon text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer"
              >
                <Loader2 v-if="uploading" class="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
                <FileUp v-else class="w-3.5 h-3.5" aria-hidden="true" />
                上传 Markdown
              </button>
              <button
                type="button"
                @click="previewMode = !previewMode"
                class="h-8 px-2.5 rounded-md border border-line bg-paper text-xs text-ink-2 hover:border-line-strong hover:text-ink inline-flex items-center gap-1.5 transition-colors cursor-pointer"
              >
                <Edit3 v-if="previewMode" class="w-3.5 h-3.5" aria-hidden="true" />
                <Eye v-else class="w-3.5 h-3.5" aria-hidden="true" />
                {{ previewMode ? '返回编辑' : '排版预览' }}
              </button>
              <button
                type="button"
                @click="handleForceSync"
                :disabled="syncing"
                class="h-8 px-2.5 rounded-md border border-line bg-paper text-xs text-ink-2 hover:border-vermilion hover:text-vermilion inline-flex items-center gap-1.5 transition-colors cursor-pointer"
              >
                <RefreshCw
                  :class="['w-3.5 h-3.5', syncing ? 'animate-spin' : '']"
                  aria-hidden="true"
                />
                重建切片
              </button>
              <button
                type="button"
                @click="handleSave"
                :disabled="saving"
                class="h-8 px-3.5 rounded-md bg-ink text-paper hover:bg-vermilion hover:text-white disabled:opacity-45 text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer"
              >
                <Loader2 v-if="saving" class="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
                <Save v-else class="w-3.5 h-3.5" aria-hidden="true" />
                保存并同步
              </button>
            </div>
          </div>

          <div class="flex-1 p-5 overflow-y-auto bg-paper/45">
            <div v-if="previewMode" class="prose-zhiyuan max-w-none" v-html="previewHtml" />
            <textarea
              v-else
              v-model="markdown"
              aria-label="讲义 Markdown 正文"
              class="w-full h-full min-h-[440px] resize-none bg-transparent font-mono text-[12.5px] leading-[1.8] text-ink focus:outline-none"
            />
          </div>
        </div>
      </section>

      <!-- 异步入库任务状态机账表 -->
      <section class="rounded-lg border border-line bg-surface overflow-hidden">
        <div class="px-5 py-3.5 border-b border-line flex items-center justify-between gap-3">
          <div class="text-xs font-semibold text-ink flex items-center gap-2">
            <Upload class="w-4 h-4 text-vermilion" aria-hidden="true" />
            异步文档解析与切片任务流水线（RabbitMQ + DLX 状态机）
          </div>
          <button
            type="button"
            @click="loadAll"
            class="text-xs text-ink-3 hover:text-vermilion transition-colors cursor-pointer inline-flex items-center gap-1"
          >
            <RefreshCw class="w-3 h-3" aria-hidden="true" />
            刷新状态
          </button>
        </div>

        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="bg-paper-2 text-[11px] text-ink-3 border-b border-line">
              <tr>
                <th class="px-4 py-2.5 font-medium">Job ID</th>
                <th class="px-4 py-2.5 font-medium">小节 / 文件名</th>
                <th class="px-4 py-2.5 font-medium">状态机</th>
                <th class="px-4 py-2.5 font-medium">切片数</th>
                <th class="px-4 py-2.5 font-medium">耗时</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr v-if="ingestJobs.length === 0">
                <td colspan="5" class="px-4 py-8 text-center text-ink-3">
                  暂无异步入库任务记录。点击上方「保存并同步」或「上传 Markdown」即可触发完整 MQ 状态机流水线。
                </td>
              </tr>
              <template v-for="j in ingestJobs" :key="j.id">
                <tr class="hover:bg-paper-2/50 transition-colors">
                  <td class="px-4 py-2.5 font-mono text-ink-3 tabular-nums">
                    <div class="inline-flex items-center gap-1">
                      <button
                        v-if="j.jobType === 'BOOK_IMPORT' && j.children && j.children.length > 0"
                        type="button"
                        @click="toggleJobExpand(j.id)"
                        class="p-0.5 rounded hover:bg-paper-3 text-ink-2 cursor-pointer"
                        :aria-label="expandedJobIds[j.id] ? '收起子任务' : '展开子任务'"
                      >
                        <ChevronDown v-if="expandedJobIds[j.id]" class="w-3.5 h-3.5" />
                        <ChevronRight v-else class="w-3.5 h-3.5" />
                      </button>
                      <span>#{{ j.id }}</span>
                    </div>
                  </td>
                  <td class="px-4 py-2.5 font-medium text-ink">
                    <div class="flex flex-wrap items-center gap-1.5">
                      <span
                        v-if="j.jobType === 'BOOK_IMPORT'"
                        class="px-1.5 py-px rounded-[3px] border border-vermilion/35 bg-vermilion/10 text-vermilion text-[10px] font-semibold"
                      >
                        整书导入
                      </span>
                      <span v-if="j.jobType === 'BOOK_IMPORT'">
                        {{ courseTitleById(j.courseId) }} · {{ j.fileName }}
                      </span>
                      <span v-else>
                        Lesson #{{ j.lessonId }} · {{ j.fileName }}
                      </span>
                    </div>
                    <div
                      v-if="j.jobType === 'BOOK_IMPORT' && (j.totalLessons ?? 0) > 0"
                      class="mt-1.5 flex items-center gap-2"
                    >
                      <div class="w-36 h-1.5 rounded-full bg-paper-3 overflow-hidden">
                        <div
                          class="h-full bg-celadon transition-all duration-300"
                          :style="{
                            width: `${Math.min(100, Math.round(((j.processedLessons ?? 0) / (j.totalLessons || 1)) * 100))}%`,
                          }"
                        />
                      </div>
                      <span class="font-mono text-[10px] text-ink-3 tabular-nums">
                        {{ j.processedLessons ?? 0 }} / {{ j.totalLessons }} 节
                      </span>
                    </div>
                    <div v-if="j.errorMessage" class="mt-1 text-[10.5px] text-crimson font-normal">
                      {{ j.errorMessage }}
                    </div>
                  </td>
                  <td class="px-4 py-2.5">
                    <div class="inline-flex items-center gap-1.5">
                      <span
                        :class="[
                          'px-2 py-0.5 rounded-[4px] border text-[10px] font-semibold font-mono',
                          j.status === 'SUCCEEDED'
                            ? 'border-celadon/35 bg-celadon-soft text-celadon'
                            : j.status === 'FAILED' || j.status === 'PARTIAL_FAILED'
                              ? 'border-crimson/35 bg-crimson-soft text-crimson'
                              : 'border-ochre/35 bg-ochre-soft text-ochre',
                        ]"
                      >
                        {{ j.status }}
                      </span>
                      <button
                        v-if="j.status === 'FAILED' && j.lessonId"
                        type="button"
                        @click="handleRetryJob(j.id)"
                        class="px-1.5 py-0.5 rounded border border-line hover:border-vermilion hover:text-vermilion text-[10px] inline-flex items-center gap-0.5 cursor-pointer"
                      >
                        <RotateCcw class="w-2.5 h-2.5" />
                        重试
                      </button>
                    </div>
                  </td>
                  <td class="px-4 py-2.5 font-mono text-ink-2 tabular-nums">
                    {{ j.childCount }}
                  </td>
                  <td class="px-4 py-2.5 font-mono text-ink-3 tabular-nums">{{ j.elapsedMs }} ms</td>
                </tr>

                <!-- 展开的整书子任务行 -->
                <tr
                  v-for="child in expandedJobIds[j.id] ? (j.children || []) : []"
                  :key="child.id"
                  class="bg-paper-2/40 text-[11px]"
                >
                  <td class="px-4 py-2 pl-9 font-mono text-ink-3 tabular-nums">↳ #{{ child.id }}</td>
                  <td class="px-4 py-2 text-ink-2">
                    <div>Lesson #{{ child.lessonId }} · {{ child.fileName }}</div>
                    <div v-if="child.errorMessage" class="text-[10px] text-crimson mt-0.5">
                      {{ child.errorMessage }}
                    </div>
                  </td>
                  <td class="px-4 py-2">
                    <div class="inline-flex items-center gap-1.5">
                      <span
                        :class="[
                          'px-1.5 py-0.5 rounded-[3px] border text-[10px] font-mono',
                          child.status === 'SUCCEEDED'
                            ? 'border-celadon/35 bg-celadon-soft text-celadon'
                            : child.status === 'FAILED'
                              ? 'border-crimson/35 bg-crimson-soft text-crimson'
                              : 'border-ochre/35 bg-ochre-soft text-ochre',
                        ]"
                      >
                        {{ child.status }}
                      </span>
                      <button
                        v-if="child.status === 'FAILED'"
                        type="button"
                        @click="handleRetryJob(child.id)"
                        class="px-1.5 py-0.5 rounded border border-line hover:border-vermilion hover:text-vermilion text-[10px] inline-flex items-center gap-0.5 cursor-pointer"
                      >
                        <RotateCcw class="w-2.5 h-2.5" />
                        重试
                      </button>
                    </div>
                  </td>
                  <td class="px-4 py-2 font-mono text-ink-3 tabular-nums">
                    {{ child.childCount }}
                  </td>
                  <td class="px-4 py-2 font-mono text-ink-3 tabular-nums">{{ child.elapsedMs }} ms</td>
                </tr>
              </template>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- TAB 2: RAG 离线量化评测实验室 -->
    <template v-else-if="activeTab === 'eval'">
      <section class="reveal rounded-lg border border-line bg-surface p-6 space-y-6">
        <div class="flex flex-wrap items-center justify-between gap-4 pb-5 border-b border-line">
          <div class="space-y-1">
            <h2 class="font-serif text-lg font-bold text-ink flex items-center gap-2">
              <FlaskConical class="w-4 h-4 text-vermilion" aria-hidden="true" />
              RAG 离线量化评测实验室（60 题分层三策略对比）
            </h2>
            <p class="text-xs text-ink-3 leading-relaxed">
              35 开发集 / 25 独立测试集 · 覆盖：精准检索(14) · 学情提权(10) · 跨节反例(6) · 近义改写(8) · 多轮指代(4) · 长文尾部(4) · 权限红队(6) · 严谨拒答(8)
            </p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              @click="handleRunEval(false)"
              :disabled="runningEval"
              class="h-10 px-4 rounded-lg bg-ink text-paper hover:bg-vermilion hover:text-white disabled:opacity-45 text-xs font-medium inline-flex items-center gap-2 transition-colors cursor-pointer"
            >
              <Loader2 v-if="runningEval" class="w-4 h-4 animate-spin" aria-hidden="true" />
              <Play v-else class="w-3.5 h-3.5" aria-hidden="true" />
              {{ runningEval ? '正在运行评测…' : '运行 60×3 分层评测' }}
            </button>
            <button
              type="button"
              @click="handleRunEval(true)"
              :disabled="runningEval"
              class="h-10 px-4 rounded-lg border border-vermilion/40 bg-vermilion-soft text-vermilion-ink hover:bg-vermilion hover:text-white disabled:opacity-45 text-xs font-medium inline-flex items-center gap-2 transition-colors cursor-pointer"
            >
              <FlaskConical class="w-3.5 h-3.5" aria-hidden="true" />
              + LLM-as-a-Judge 忠实度评测
            </button>
          </div>
        </div>

        <div
          v-if="!evalReport"
          class="py-14 text-center border border-dashed border-line-strong rounded-lg bg-paper/50 space-y-2"
        >
          <div class="font-serif text-sm font-semibold text-ink">尚未生成离线评测报告</div>
          <p class="text-xs text-ink-3">
            点击右上角「一键运行三策略对比评测」，即可生成可验证的 HitRate / MRR / 越权泄露率量化结果。
          </p>
        </div>

        <template v-else>
          <!-- LLM-as-a-Judge 端到端忠实度评测卡片 -->
          <div
            v-if="evalReport.summary.generationJudge"
            class="rounded-lg border border-line bg-paper/60 p-4 space-y-3"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="text-xs font-semibold text-ink">
                LLM-as-a-Judge 端到端生成质量评测
                <span v-if="evalReport.summary.generationJudge.judgeModel" class="font-mono text-[11px] font-normal text-ink-3 ml-1.5">
                  ({{ evalReport.summary.generationJudge.judgeModel }} · 抽样 {{ evalReport.summary.generationJudge.sampleCount }} 题)
                </span>
              </div>
              <span class="text-[11px] font-mono text-ink-3">
                {{ evalReport.summary.generationJudge.status }}
              </span>
            </div>
            <p
              v-if="!evalReport.summary.generationJudge.enabled"
              class="text-xs text-ink-3"
            >
              {{ evalReport.summary.generationJudge.message }}
            </p>
            <div v-else class="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
              <div class="rounded-md border border-line bg-surface p-3">
                <div class="text-[11px] text-ink-3">忠实度 Faithfulness</div>
                <div class="mt-1 font-mono text-lg font-bold text-celadon">
                  {{ Math.round((evalReport.summary.generationJudge.avgFaithfulness || 0) * 100) }}%
                </div>
              </div>
              <div class="rounded-md border border-line bg-surface p-3">
                <div class="text-[11px] text-ink-3">回答相关性 Relevancy</div>
                <div class="mt-1 font-mono text-lg font-bold text-ink">
                  {{ Math.round((evalReport.summary.generationJudge.avgAnswerRelevancy || 0) * 100) }}%
                </div>
              </div>
              <div class="rounded-md border border-line bg-surface p-3">
                <div class="text-[11px] text-ink-3">引用准确度 Citation</div>
                <div class="mt-1 font-mono text-lg font-bold text-ink">
                  {{ Math.round((evalReport.summary.generationJudge.avgCitationAccuracy || 0) * 100) }}%
                </div>
              </div>
              <div class="rounded-md border border-line bg-surface p-3">
                <div class="text-[11px] text-ink-3">幻觉触发率</div>
                <div class="mt-1 font-mono text-lg font-bold text-vermilion">
                  {{ evalReport.summary.generationJudge.hallucinationRate ?? 0 }}%
                </div>
              </div>
            </div>
          </div>

          <!-- 三策略对比账卡 -->
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div
              v-for="s in evalReport.summary.strategies"
              :key="s.mode"
              :class="[
                'rounded-lg border p-5 space-y-4',
                s.mode === 'hybrid_rrf_boost'
                  ? 'border-line border-t-2 border-t-vermilion bg-paper/70'
                  : 'border-line bg-paper/35',
              ]"
            >
              <div class="flex items-start justify-between gap-2">
                <div class="space-y-1">
                  <div class="text-xs font-semibold text-ink">
                    {{ modeLabel(s.mode) }}
                  </div>
                  <span
                    v-if="s.mode === 'hybrid_rrf_boost'"
                    class="inline-block px-1.5 py-px rounded-[3px] bg-vermilion-soft text-vermilion-ink text-[10px] font-medium"
                  >
                    知源线上默认策略
                  </span>
                </div>
                <span class="text-[11px] font-mono text-ink-3 tabular-nums shrink-0">
                  {{ s.avgRetrievalMs }} ms
                </span>
              </div>

              <div class="space-y-3 text-xs">
                <div class="space-y-1.5">
                  <div class="flex justify-between">
                    <span class="text-ink-3">HitRate@1（首位命中）</span>
                    <span class="font-mono font-semibold text-ink tabular-nums">
                      {{ s.hitRateAt1 }}%
                    </span>
                  </div>
                  <div class="h-[4px] bg-paper-3 overflow-hidden">
                    <div
                      class="h-full bg-vermilion transition-all duration-500"
                      :style="{ width: `${s.hitRateAt1}%` }"
                    />
                  </div>
                </div>

                <div class="space-y-1.5">
                  <div class="flex justify-between">
                    <span class="text-ink-3">HitRate@3 / @5</span>
                    <span class="font-mono font-semibold text-ink tabular-nums">
                      {{ s.hitRateAt3 }}% / {{ s.hitRateAt5 }}%
                    </span>
                  </div>
                  <div class="h-[4px] bg-paper-3 overflow-hidden">
                    <div
                      class="h-full bg-celadon transition-all duration-500"
                      :style="{ width: `${s.hitRateAt5}%` }"
                    />
                  </div>
                </div>

                <div class="pt-3 border-t border-line grid grid-cols-3 gap-2 text-center">
                  <div>
                    <div class="text-[10px] text-ink-3">MRR</div>
                    <div class="font-mono text-sm font-bold text-ink mt-0.5 tabular-nums">
                      {{ s.mrr }}
                    </div>
                  </div>
                  <div>
                    <div class="text-[10px] text-ink-3">越权泄露</div>
                    <div
                      :class="[
                        'font-mono text-sm font-bold mt-0.5 tabular-nums',
                        s.unauthorizedLeakRate === 0 ? 'text-celadon' : 'text-crimson',
                      ]"
                    >
                      {{ s.unauthorizedLeakRate }}%
                    </div>
                  </div>
                  <div>
                    <div class="text-[10px] text-ink-3">拒答准确</div>
                    <div class="font-mono text-sm font-bold text-ochre mt-0.5 tabular-nums">
                      {{ s.refusalAccuracy }}%
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- 60 题逐题明细表 -->
          <div class="overflow-x-auto rounded-lg border border-line">
            <table class="w-full text-left text-xs">
              <thead class="bg-paper-2 text-[11px] text-ink-3 border-b border-line">
                <tr>
                  <th class="px-4 py-2.5 font-medium">ID</th>
                  <th class="px-4 py-2.5 font-medium">分类</th>
                  <th class="px-4 py-2.5 font-medium">评测问句</th>
                  <th class="px-4 py-2.5 font-medium">结果明细（V2 完整策略）</th>
                  <th class="px-4 py-2.5 font-medium">耗时</th>
                  <th class="px-4 py-2.5 font-medium">状态</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-line">
                <tr
                  v-for="c in evalReport.details"
                  :key="c.id"
                  class="hover:bg-paper-2/45 transition-colors"
                >
                  <td class="px-4 py-2.5 font-mono text-ink-3 tabular-nums">{{ c.id }}</td>
                  <td class="px-4 py-2.5">
                    <span class="px-2 py-0.5 rounded-[4px] border border-line bg-paper text-[10.5px] font-medium text-ink-2 whitespace-nowrap">
                      {{ c.category }}
                    </span>
                  </td>
                  <td class="px-4 py-2.5 text-ink max-w-md truncate" :title="c.query">
                    {{ c.query }}
                  </td>
                  <td class="px-4 py-2.5 font-mono text-[11px] text-ink-3 tabular-nums">
                    <template v-if="c.category === '权限隔离'">
                      泄露小节：{{
                        c.leakedLessons?.length ? c.leakedLessons.join(',') : '0（完整拦截）'
                      }}
                    </template>
                    <template v-else-if="c.category === '严谨拒答'">
                      maxSim={{ c.maxVecSim }} / kw={{ c.maxKwScore }} →
                      {{ c.refused ? '已拒答' : '未拒答' }}
                    </template>
                    <template v-else>
                      期望 #{{ c.expectedLesson }} · 命中第 {{ c.hitRank ?? '未命中' }} 位 ({{
                        c.topLessons?.join(',')
                      }})
                    </template>
                  </td>
                  <td class="px-4 py-2.5 font-mono text-ink-3 tabular-nums">{{ c.retrievalMs }}ms</td>
                  <td class="px-4 py-2.5">
                    <span
                      :class="[
                        'px-2 py-0.5 rounded-[4px] border text-[10px] font-semibold font-mono',
                        c.passed
                          ? 'border-celadon/35 bg-celadon-soft text-celadon'
                          : 'border-crimson/35 bg-crimson-soft text-crimson',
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
      </section>
    </template>

    <!-- TAB 3: 心跳合并写压测台 -->
    <template v-else>
      <section class="reveal rounded-lg border border-line bg-surface p-6 space-y-6">
        <div class="flex flex-wrap items-center justify-between gap-4 pb-5 border-b border-line">
          <div class="space-y-1">
            <h2 class="font-serif text-lg font-bold text-ink flex items-center gap-2">
              <Activity class="w-4 h-4 text-vermilion" aria-hidden="true" />
              阅读心跳合并写 · 服务层基准测试
            </h2>
            <p class="text-xs text-ink-3 leading-relaxed">
              32 个工作线程模拟 10 名读者。吞吐量计时包含刷库，不含 HTTP。合并率仅统计进度表写入行数，不含幂等记录。
            </p>
          </div>
          <button
            type="button"
            @click="handleRunBenchmark"
            :disabled="runningBench"
            class="h-10 px-4 rounded-lg bg-ink text-paper hover:bg-vermilion hover:text-white disabled:opacity-45 text-xs font-medium inline-flex items-center gap-2 transition-colors cursor-pointer"
          >
            <Loader2 v-if="runningBench" class="w-4 h-4 animate-spin" aria-hidden="true" />
            <Play v-else class="w-3.5 h-3.5" aria-hidden="true" />
            {{ runningBench ? '正在执行 300 次压测…' : '运行 300 次心跳合并写压测' }}
          </button>
        </div>

        <!-- 架构链路示意条 -->
        <div
          class="p-4 rounded-lg border border-line bg-paper-2/60 flex flex-wrap items-center gap-2.5 text-xs text-ink-2"
        >
          <span class="px-2.5 py-1 rounded bg-surface border border-line font-mono text-[11px]">
            300 次阅读心跳
          </span>
          <ArrowRight class="w-3.5 h-3.5 text-ink-3 shrink-0" aria-hidden="true" />
          <span class="px-2.5 py-1 rounded bg-surface border border-line font-mono text-[11px]">
            Redis Hash 合并写缓冲
          </span>
          <ArrowRight class="w-3.5 h-3.5 text-ink-3 shrink-0" aria-hidden="true" />
          <span
            class="px-2.5 py-1 rounded bg-mineral-soft border border-mineral/30 text-mineral font-mono text-[11px]"
          >
            冻结增量与幂等校验
          </span>
          <ArrowRight class="w-3.5 h-3.5 text-ink-3 shrink-0" aria-hidden="true" />
          <span
            class="px-2.5 py-1 rounded bg-celadon-soft border border-celadon/35 text-celadon font-mono text-[11px]"
          >
            PostgreSQL 批量落库
          </span>
        </div>

        <!-- 压测结果账册 -->
        <div
          v-if="benchmarkResult"
          class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 rounded-lg border border-line divide-y sm:divide-y-0 sm:divide-x divide-line overflow-hidden bg-paper/50"
        >
          <div class="p-5 border-t-2 border-t-vermilion bg-surface space-y-1.5">
            <div class="text-[11px] text-vermilion-ink font-medium">进度行合并率</div>
            <div class="font-serif text-3xl font-bold text-ink tabular-nums">
              {{ benchmarkResult.complete ? benchmarkResult.writeReductionPercent + '%' : '未完成' }}
            </div>
            <div class="text-[11px] font-mono text-ink-3 tabular-nums">
              {{ benchmarkResult.totalRequests }} 次请求 → {{ benchmarkResult.dbRowsFlushed }} 行进度
            </div>
          </div>

          <div class="p-5 space-y-1.5">
            <div class="text-[11px] text-ink-3">合并写吞吐量</div>
            <div class="font-serif text-3xl font-bold text-ink tabular-nums">
              {{ benchmarkResult.qps ?? '—' }}
              <span class="font-mono text-xs font-normal text-ink-3">QPS</span>
            </div>
            <div class="text-[11px] font-mono text-ink-3 tabular-nums">
              总耗时 {{ benchmarkResult.totalElapsedMs }} ms
            </div>
          </div>

          <div class="p-5 space-y-1.5">
            <div class="text-[11px] text-ink-3">入队 P95 / P99</div>
            <div class="font-serif text-3xl font-bold text-ink tabular-nums">
              {{ benchmarkResult.p95LatencyMs }}/{{ benchmarkResult.p99LatencyMs }}
              <span class="font-mono text-xs font-normal text-ink-3">ms</span>
            </div>
            <div class="text-[11px] font-mono text-ink-3 tabular-nums">
              均值 {{ benchmarkResult.avgLatencyMs.toFixed(2) }} ms
            </div>
          </div>

          <div class="p-5 space-y-1.5">
            <div class="text-[11px] text-celadon font-medium">并发安全机制</div>
            <div class="font-serif text-lg font-bold text-ink pt-1 flex items-center gap-1.5">
              <ShieldCheck class="w-4 h-4 text-celadon shrink-0" aria-hidden="true" />
              Lua 分布式锁
            </div>
            <div class="text-[11px] text-ink-3">
              UUID 归属校验 + 原子释放，防止多实例重刷
            </div>
          </div>
        </div>

        <div
          v-else
          class="py-12 text-center border border-dashed border-line-strong rounded-lg bg-paper/45 space-y-1.5"
        >
          <div class="font-serif text-sm font-semibold text-ink">就绪：等待压测触发</div>
          <p class="text-xs text-ink-3">
            点击右上角按钮模拟 10 位学员并发发送 300 次阅读心跳，实时观测 Redis Write-Behind 削峰效果。
          </p>
        </div>
      </section>
    </template>

    <!-- 新建课程弹窗 -->
    <div
      v-if="showCreateCourseModal"
      class="fixed inset-0 z-50 flex items-center justify-center bg-ink/40 backdrop-blur-[2px] p-4"
      @click.self="showCreateCourseModal = false"
    >
      <div class="w-full max-w-md rounded-xl border border-line bg-surface shadow-xl overflow-hidden">
        <div class="px-5 py-3.5 border-b border-line flex items-center justify-between">
          <div class="font-serif text-sm font-semibold text-ink">新建课程（生成独立 Course ID）</div>
          <button
            type="button"
            @click="showCreateCourseModal = false"
            class="p-1 rounded hover:bg-paper-2 text-ink-3 hover:text-ink cursor-pointer"
            aria-label="关闭"
          >
            <X class="w-4 h-4" aria-hidden="true" />
          </button>
        </div>

        <form class="p-5 space-y-4" @submit.prevent="handleCreateCourse">
          <div class="space-y-1.5">
            <label class="block text-xs font-medium text-ink">课程标题 <span class="text-vermilion">*</span></label>
            <input
              v-model="newCourseTitle"
              type="text"
              maxlength="128"
              required
              placeholder="例如：JVM 性能调优与 GC 垃圾回收实战指南"
              class="w-full h-9 px-3 rounded-md border border-line bg-paper text-xs text-ink focus:outline-none focus:border-vermilion"
            />
          </div>

          <div class="space-y-1.5">
            <label class="block text-xs font-medium text-ink">课程简介</label>
            <textarea
              v-model="newCourseSubtitle"
              rows="2"
              maxlength="256"
              placeholder="一句话介绍课程涵盖的核心内容（选填）"
              class="w-full px-3 py-2 rounded-md border border-line bg-paper text-xs text-ink focus:outline-none focus:border-vermilion resize-none"
            />
          </div>

          <div class="flex items-center justify-between gap-4 pt-1">
            <label class="flex items-center gap-2 text-xs text-ink cursor-pointer select-none">
              <input
                v-model="newCourseIsFree"
                type="checkbox"
                class="rounded accent-[var(--vermilion)]"
              />
              免费公开课（所有账号可直接学习与 RAG 召回）
            </label>
          </div>

          <div v-if="!newCourseIsFree" class="space-y-1.5">
            <label class="block text-xs font-medium text-ink">课程售价（元）</label>
            <input
              v-model="newCoursePriceYuan"
              type="number"
              min="0"
              step="1"
              placeholder="例如：99"
              class="w-36 h-9 px-3 rounded-md border border-line bg-paper text-xs text-ink font-mono focus:outline-none focus:border-vermilion"
            />
          </div>

          <div class="pt-2 flex items-center justify-end gap-2 border-t border-line">
            <button
              type="button"
              @click="showCreateCourseModal = false"
              class="h-8 px-3 rounded-md border border-line bg-paper hover:bg-paper-2 text-xs text-ink-2 cursor-pointer"
            >
              取消
            </button>
            <button
              type="submit"
              :disabled="creatingCourse || !newCourseTitle.trim()"
              class="h-8 px-4 rounded-md bg-ink text-paper hover:bg-vermilion hover:text-white disabled:opacity-45 text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer"
            >
              <Loader2 v-if="creatingCourse" class="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
              {{ creatingCourse ? '创建中…' : '创建并选中' }}
            </button>
          </div>
        </form>
      </div>
    </div>
  </main>
</template>
