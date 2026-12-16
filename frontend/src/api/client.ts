export interface AuthUserProfile {
  userId: number;
  username: string;
  displayName: string;
  role: 'USER' | 'ADMIN';
  vipLevel: number;
  dailyTokenLimit: number;
  purchasedCourseIds: number[];
}

export interface AuthTokenBundle {
  accessToken: string;
  refreshToken: string;
  tokenType: string;
  expiresIn: number;
  user: AuthUserProfile;
}

export interface CourseSummary {
  id: number;
  title: string;
  subtitle: string;
  isFree: boolean;
  priceCents: number;
  purchased: boolean;
  totalLessons: number;
  completedLessons: number;
  firstLessonId: number | null;
  lastLessonId: number | null;
  lastReadPercent: number;
}

export interface LessonItem {
  id: number;
  courseId: number;
  chapterId: number;
  chapterTitle: string;
  lessonOrder: number;
  title: string;
  isFree: boolean;
  canAccess: boolean;
  estimatedMinutes: number;
  readPercent: number;
  isCompleted: boolean;
}

export interface CourseDetail extends CourseSummary {
  lessons: LessonItem[];
}

export interface LessonDetail {
  id: number;
  courseId: number;
  courseTitle: string;
  chapterId: number;
  chapterTitle: string;
  lessonOrder: number;
  title: string;
  isFree: boolean;
  locked: boolean;
  estimatedMinutes: number;
  markdownContent: string;
  updatedAt: string;
  readPercent: number;
  isCompleted: boolean;
}

export interface ProgressSnapshot {
  source?: string;
  courseId?: number;
  lessonId?: number;
  readPercent?: number;
  activeHeading?: string;
}

export interface SourceCitation {
  index: number;
  courseId: number;
  courseTitle: string;
  lessonId: number;
  lessonTitle: string;
  sectionTitle: string;
  isFree: boolean;
  sourceType?: string;
  isPrivateNote?: boolean;
  windowExpanded?: boolean;
  snippet: string;
  boosted: boolean;
  boostReason?: 'lesson' | 'course' | 'note' | null;
}

export interface RagTraceCandidate {
  lessonId: number;
  lessonTitle: string;
  sectionTitle: string;
  sourceType: string;
  isFree: boolean;
  vecSim: number;
  vecRank: number | null;
  kwScore: number;
  kwRank: number | null;
  rrfScore: number;
  boost: number;
  finalScore: number;
  windowExpanded: boolean;
  windowRange?: string | null;
}

export type ChatMode = 'LESSON_SUMMARY' | 'SELECTION_ACTION' | 'FREE_CHAT';

export type ChatAction =
  | 'SUMMARY'
  | 'EXPLAIN_SIMPLE'
  | 'CODE_EXPLAIN'
  | 'INTERVIEW_QA'
  | 'CHAPTER_REVIEW'
  | 'CONCEPT_QA'
  | 'GENERAL'
  | 'AUTO';

export interface RagTrace {
  mode: string;
  channel?: 'L0_CACHE' | 'L0_DIRECT' | 'L1_SELECTION' | 'L2_RAG' | string;
  cacheHit?: boolean;
  promptCacheHitTokens?: number;
  originalQuery?: string;
  rewrittenQuery?: string;
  didRewrite?: boolean;
  rewriteMs?: number;
  intent?: string;
  intentSource?: 'explicit_action' | 'llm_route' | 'heuristic' | string;
  historyTurns?: number;
  sqlPermissionFilter: string;
  tokenizedKeywords: string[];
  vectorHitCount: number;
  keywordHitCount: number;
  maxVecSim: number;
  maxKwScore: number;
  refusalThreshold: {
    minVecSim: number;
    minKwScore: number;
    triggered: boolean;
  };
  retrievalMs: number;
  candidates: RagTraceCandidate[];
}

export interface ConversationSummary {
  id: number;
  courseId: number | null;
  lessonId: number | null;
  title: string;
  updatedAt: string;
}

export interface StudyNote {
  id: number;
  userId: number;
  courseId: number;
  lessonId: number;
  noteType: 'NOTE' | 'WRONG_QUESTION';
  title: string;
  content: string;
  synced: boolean;
  createdAt: string;
}

export interface QuizQuestion {
  id: number;
  type: 'SINGLE_CHOICE' | 'SHORT_ANSWER';
  question: string;
  options: string[];
  answer: string;
  explanation: string;
  knowledgePoint: string;
}

export interface QuizGenerateResponse {
  courseId?: number;
  lessonId?: number;
  lessonTitle: string;
  questions: QuizQuestion[];
  truncated?: boolean;
  originalChars?: number;
  usedChars?: number;
  truncationNotice?: string | null;
}

export interface QuizGradeResult {
  status?: 'GRADED' | 'PARTIAL_PENDING';
  score: number;
  total: number;
  pendingCount: number;
  accuracyPercent: number | null;
  results: {
    id: number;
    status?: 'GRADED' | 'PENDING_GRADING';
    pending?: boolean;
    correct: boolean | null;
    userAnswer: string;
    correctAnswer: string;
    explanation: string;
    knowledgePoint: string;
    mistakeNoteTitle?: string;
    mistakeNoteContent?: string;
  }[];
}

export interface QuotaSummary {
  userId: number;
  rateLimitPerMinute: number;
  requestsInWindow: number;
  usedTokensToday: number;
  dailyTokenLimit: number;
  remainingTokensToday: number;
}

export interface IngestJob {
  id: number;
  courseId: number;
  lessonId: number | null;
  jobType?: 'BOOK_IMPORT' | 'LESSON_SYNC';
  parentJobId?: number | null;
  totalLessons?: number;
  processedLessons?: number;
  fileName: string;
  status: 'PENDING' | 'PARSING' | 'EMBEDDING' | 'SUCCEEDED' | 'FAILED' | 'PARTIAL_FAILED';
  childCount: number;
  elapsedMs: number;
  errorMessage: string;
  createdAt: string;
  children?: IngestJob[];
}

export interface AdminCourseSummary {
  id: number;
  title: string;
  isFree: boolean;
  status: string;
}

export interface EvalStrategyMetric {
  mode: string;
  hitRateAt1: number;
  hitRateAt3: number;
  hitRateAt5: number;
  mrr: number;
  avgRetrievalMs: number;
  unauthorizedLeakRate: number;
  refusalAccuracy: number;
}

export interface GenerationJudgeSummary {
  enabled: boolean;
  status: string;
  message?: string;
  judgeModel?: string;
  sampleCount?: number;
  avgFaithfulness?: number;
  avgAnswerRelevancy?: number;
  avgCitationAccuracy?: number;
  hallucinationRate?: number;
  elapsedMs?: number;
}

export interface EvalReport {
  id: number;
  runName: string;
  embedder: string;
  caseCount: number;
  createdAt: string;
  summary: {
    strategies: EvalStrategyMetric[];
    totalElapsedMs: number;
    caseCount: number;
    generationJudge?: GenerationJudgeSummary;
  };
  details: any[];
}

export interface RagStats {
  embedder: string;
  totalChunks: number;
  privateNoteChunks?: number;
  courses: {
    courseId: number;
    courseTitle: string;
    lessonCount: number;
    chunkCount: number;
    lastSyncedAt: string | null;
  }[];
  queryMetrics: {
    totalQueries: number;
    avgRetrievalMs: number;
    avgTtftMs: number;
    refusedCount: number;
    totalTokens?: number;
  };
}

export interface AdminLessonSummary {
  id: number;
  courseId: number;
  courseTitle: string;
  chapterId: number;
  chapterTitle: string;
  title: string;
  isFree: boolean;
  contentHash: string;
  updatedAt: string;
}

const ACCESS_TOKEN_KEY = 'zhiyuan_access_token';
const REFRESH_TOKEN_KEY = 'zhiyuan_refresh_token';

let onUnauthorizedCallback: (() => void) | null = null;
let inflightRefresh: Promise<boolean> | null = null;

export function setUnauthorizedHandler(cb: () => void) {
  onUnauthorizedCallback = cb;
}

export function getAccessToken(): string | null {
  try {
    return sessionStorage.getItem(ACCESS_TOKEN_KEY);
  } catch {
    return null;
  }
}

export function getRefreshToken(): string | null {
  try {
    return sessionStorage.getItem(REFRESH_TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setAuthTokens(accessToken: string, refreshToken: string) {
  try {
    sessionStorage.setItem(ACCESS_TOKEN_KEY, accessToken);
    sessionStorage.setItem(REFRESH_TOKEN_KEY, refreshToken);
  } catch {
    // ignore storage errors in private mode
  }
}

export function clearAuthTokens() {
  try {
    sessionStorage.removeItem(ACCESS_TOKEN_KEY);
    sessionStorage.removeItem(REFRESH_TOKEN_KEY);
  } catch {
    // ignore
  }
}

export function createTraceId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID().replace(/-/g, '').slice(0, 16);
  }
  return `${Date.now().toString(16)}${Math.random().toString(16).slice(2, 10)}`.slice(0, 16);
}

export function getAuthHeaders(extra?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = {
    'X-Trace-Id': createTraceId(),
    ...(extra || {}),
  };
  const token = getAccessToken();
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  return headers;
}

async function tryRefreshTokens(): Promise<boolean> {
  const refreshToken = getRefreshToken();
  if (!refreshToken) return false;

  if (!inflightRefresh) {
    inflightRefresh = (async () => {
      try {
        const res = await fetch('/api/auth/refresh', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Trace-Id': createTraceId(),
          },
          body: JSON.stringify({ refreshToken }),
        });
        if (!res.ok) {
          clearAuthTokens();
          return false;
        }
        const data: AuthTokenBundle = await res.json();
        setAuthTokens(data.accessToken, data.refreshToken);
        return true;
      } catch {
        clearAuthTokens();
        return false;
      } finally {
        inflightRefresh = null;
      }
    })();
  }
  return inflightRefresh;
}

async function extractErrorMessage(res: Response): Promise<string> {
  const raw = await res.text();
  try {
    const parsed = JSON.parse(raw);
    if (parsed?.message) return String(parsed.message);
    if (parsed?.detail) return String(parsed.detail);
  } catch {
    // non-json body
  }
  return raw || `HTTP ${res.status}`;
}

async function req<T>(url: string, init?: RequestInit, allowRefresh = true): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...getAuthHeaders(),
    ...((init?.headers as Record<string, string>) || {}),
  };

  const res = await fetch(url, {
    ...init,
    headers,
  });

  if (res.status === 401 && allowRefresh && !url.startsWith('/api/auth/')) {
    const refreshed = await tryRefreshTokens();
    if (refreshed) {
      return req<T>(url, init, false);
    }
    clearAuthTokens();
    onUnauthorizedCallback?.();
    throw new Error('登录状态已失效，请重新登录');
  }

  if (!res.ok) {
    throw new Error(await extractErrorMessage(res));
  }
  return res.json();
}

export const api = {
  // Real JWT Authentication
  login: async (username: string, password: string): Promise<AuthTokenBundle> => {
    const data = await req<AuthTokenBundle>(
      '/api/auth/login',
      {
        method: 'POST',
        body: JSON.stringify({ username, password }),
      },
      false
    );
    setAuthTokens(data.accessToken, data.refreshToken);
    return data;
  },
  register: async (
    username: string,
    password: string,
    displayName?: string
  ): Promise<AuthTokenBundle> => {
    const data = await req<AuthTokenBundle>(
      '/api/auth/register',
      {
        method: 'POST',
        body: JSON.stringify({ username, password, displayName }),
      },
      false
    );
    setAuthTokens(data.accessToken, data.refreshToken);
    return data;
  },
  logout: async () => {
    const refreshToken = getRefreshToken();
    try {
      await req(
        '/api/auth/logout',
        {
          method: 'POST',
          body: JSON.stringify({ refreshToken }),
        },
        false
      );
    } catch {
      // ignore logout transport error
    } finally {
      clearAuthTokens();
    }
  },
  getMe: () => req<AuthUserProfile>('/api/auth/me'),

  // Courses & Entitlement
  listCourses: (_userId?: number) => req<CourseSummary[]>('/api/courses'),
  getCourseDetail: (_userId: number, courseId: number) =>
    req<CourseDetail>(`/api/courses/${courseId}`),
  getLessonDetail: (_userId: number, courseId: number, lessonId: number) =>
    req<LessonDetail>(`/api/courses/${courseId}/lessons/${lessonId}`),
  toggleDemoPurchase: (_userId: number, courseId: number, purchased: boolean) =>
    req('/api/demo/purchase', {
      method: 'POST',
      body: JSON.stringify({ courseId, purchased }),
    }),

  // Reading Progress & Heartbeat
  sendHeartbeat: (
    _userId: number,
    payload: {
      courseId: number;
      lessonId: number;
      readPercent: number;
      activeHeading: string;
      deltaSeconds?: number;
    },
    options?: { keepalive?: boolean }
  ) =>
    req('/api/progress/heartbeat', {
      method: 'POST',
      body: JSON.stringify(payload),
      keepalive: options?.keepalive,
    }),
  markCompleted: (_userId: number, courseId: number, lessonId: number, completed: boolean) =>
    req('/api/progress/complete', {
      method: 'POST',
      body: JSON.stringify({ courseId, lessonId, completed }),
    }),
  getCurrentProgress: (_userId?: number) => req<ProgressSnapshot>('/api/progress/current'),
  getProgressStats: () => req<any>('/api/progress/stats'),
  runProgressBenchmark: (totalRequests = 300, simulatedUsers = 10) =>
    req<any>('/api/progress/benchmark', {
      method: 'POST',
      body: JSON.stringify({ totalRequests, simulatedUsers }),
    }),
  getMyQuota: (_userId?: number) => req<QuotaSummary>('/api/quota/me'),

  // Personal Notes & Wrong-Question Book (Private Isolation)
  listNotes: (_userId: number, lessonId?: number) =>
    req<StudyNote[]>(lessonId ? `/api/notes?lessonId=${lessonId}` : '/api/notes'),
  createNote: (
    _userId: number,
    payload: {
      courseId: number;
      lessonId: number;
      noteType: 'NOTE' | 'WRONG_QUESTION';
      title: string;
      content: string;
    }
  ) =>
    req<StudyNote>('/api/notes', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteNote: (_userId: number, noteId: number) =>
    req(`/api/notes/${noteId}`, { method: 'DELETE' }),

  // Multi-turn Conversations
  listConversations: (_userId: number, courseId?: number) =>
    req<ConversationSummary[]>(
      courseId ? `/ai/tutor/conversations?courseId=${courseId}` : '/ai/tutor/conversations'
    ),
  getConversationMessages: (_userId: number, convId: number) =>
    req<any[]>(`/ai/tutor/conversations/${convId}/messages`),
  deleteConversation: (_userId: number, convId: number) =>
    req(`/ai/tutor/conversations/${convId}`, { method: 'DELETE' }),

  // AI Pop-Quiz
  generateQuiz: (_userId: number, courseId: number, lessonId: number) =>
    req<QuizGenerateResponse>('/ai/tutor/quiz/generate', {
      method: 'POST',
      body: JSON.stringify({ courseId, lessonId }),
    }),
  gradeQuiz: (_userId: number, questions: QuizQuestion[], answers: Record<string, string>) =>
    req<QuizGradeResult>('/ai/tutor/quiz/grade', {
      method: 'POST',
      body: JSON.stringify({ questions, answers }),
    }),

  // Admin & Upload & Eval Lab (ADMIN role required)
  listAdminCourses: () => req<AdminCourseSummary[]>('/api/admin/courses'),
  createAdminCourse: (payload: {
    title: string;
    subtitle?: string;
    isFree: boolean;
    priceCents: number;
  }) =>
    req<AdminCourseSummary>('/api/admin/courses', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listAdminLessons: () => req<AdminLessonSummary[]>('/api/admin/lessons'),
  getAdminLessonRaw: (lessonId: number) => req<any>(`/api/admin/lessons/${lessonId}`),
  updateAdminLesson: (
    lessonId: number,
    payload: { title: string; isFree: boolean; markdownContent: string }
  ) =>
    req<any>(`/api/admin/lessons/${lessonId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  uploadLessonFile: async (lessonId: number, file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch(`/api/admin/lessons/${lessonId}/upload`, {
      method: 'POST',
      headers: getAuthHeaders(),
      body: fd,
    });
    if (!res.ok) throw new Error(await extractErrorMessage(res));
    return res.json();
  },
  importCourseBook: async (
    courseId: number,
    file: File,
    importMode: 'APPEND' | 'REPLACE',
    freeFirstLesson: boolean
  ) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('importMode', importMode);
    fd.append('freeFirstLesson', String(freeFirstLesson));
    const res = await fetch(`/api/admin/courses/${courseId}/import-book`, {
      method: 'POST',
      headers: getAuthHeaders(),
      body: fd,
    });
    if (!res.ok) throw new Error(await extractErrorMessage(res));
    return res.json();
  },
  listIngestJobs: () => req<IngestJob[]>('/api/admin/ingest-jobs'),
  retryIngestJob: (jobId: number) =>
    req<any>(`/api/admin/ingest-jobs/${jobId}/retry`, { method: 'POST' }),
  getRagStats: () => req<RagStats>('/internal/rag/stats'),
  syncLessonNow: (lessonId: number) =>
    req<any>(`/internal/rag/sync/${lessonId}?force=true`, { method: 'POST' }),
  syncAllNow: (force = false) =>
    req<any>(`/internal/rag/sync-all?force=${force}`, { method: 'POST' }),
  runEval: (includeJudge = false) =>
    req<EvalReport>(`/internal/rag/eval/run?includeJudge=${includeJudge}`, { method: 'POST' }),
  getLatestEval: () => req<EvalReport | { empty: true }>('/internal/rag/eval/latest'),
};

export function slugifyHeading(title: string): string {
  const cleaned = title
    .trim()
    .toLowerCase()
    .replace(/[^\w\u4e00-\u9fff\-\s]/g, '')
    .replace(/\s+/g, '-');
  return cleaned || 'section';
}
