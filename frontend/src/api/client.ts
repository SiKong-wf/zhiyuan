export interface DemoUser {
  userId: number;
  name: string;
  roleLabel: string;
  description: string;
  purchasedCourseIds: number[];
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

export interface RagTrace {
  mode: string;
  originalQuery?: string;
  rewrittenQuery?: string;
  didRewrite?: boolean;
  rewriteMs?: number;
  intent?: string;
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

export interface QuizGradeResult {
  score: number;
  total: number;
  accuracyPercent: number;
  results: {
    id: number;
    correct: boolean;
    userAnswer: string;
    correctAnswer: string;
    explanation: string;
    knowledgePoint: string;
    mistakeNoteTitle: string;
    mistakeNoteContent: string;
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

async function req<T>(url: string, userId: number, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      'X-User-Id': String(userId),
      ...(init?.headers || {}),
    },
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}: ${await res.text()}`);
  }
  return res.json();
}

export const api = {
  getDemoUsers: () => req<DemoUser[]>('/api/demo/users', 1001),
  listCourses: (userId: number) => req<CourseSummary[]>('/api/courses', userId),
  getCourseDetail: (userId: number, courseId: number) =>
    req<CourseDetail>(`/api/courses/${courseId}`, userId),
  getLessonDetail: (userId: number, courseId: number, lessonId: number) =>
    req<LessonDetail>(`/api/courses/${courseId}/lessons/${lessonId}`, userId),
  toggleDemoPurchase: (userId: number, courseId: number, purchased: boolean) =>
    req('/api/demo/purchase', userId, {
      method: 'POST',
      body: JSON.stringify({ courseId, purchased }),
    }),
  sendHeartbeat: (
    userId: number,
    payload: {
      courseId: number;
      lessonId: number;
      readPercent: number;
      activeHeading: string;
      deltaSeconds?: number;
    },
    options?: { keepalive?: boolean }
  ) =>
    req('/api/progress/heartbeat', userId, {
      method: 'POST',
      body: JSON.stringify(payload),
      keepalive: options?.keepalive,
    }),
  markCompleted: (userId: number, courseId: number, lessonId: number, completed: boolean) =>
    req('/api/progress/complete', userId, {
      method: 'POST',
      body: JSON.stringify({ courseId, lessonId, completed }),
    }),
  getCurrentProgress: (userId: number) =>
    req<ProgressSnapshot>('/api/progress/current', userId),
  getProgressStats: () => req<any>('/api/progress/stats', 1001),
  runProgressBenchmark: (totalRequests = 300, simulatedUsers = 10) =>
    req<any>('/api/progress/benchmark', 1001, {
      method: 'POST',
      body: JSON.stringify({ totalRequests, simulatedUsers }),
    }),
  getMyQuota: (userId: number) => req<QuotaSummary>('/api/quota/me', userId),

  // Personal Notes & Wrong-Question Book (Private Isolation)
  listNotes: (userId: number, lessonId?: number) =>
    req<StudyNote[]>(lessonId ? `/api/notes?lessonId=${lessonId}` : '/api/notes', userId),
  createNote: (
    userId: number,
    payload: {
      courseId: number;
      lessonId: number;
      noteType: 'NOTE' | 'WRONG_QUESTION';
      title: string;
      content: string;
    }
  ) =>
    req<StudyNote>('/api/notes', userId, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteNote: (userId: number, noteId: number) =>
    req(`/api/notes/${noteId}`, userId, { method: 'DELETE' }),

  // Multi-turn Conversations
  listConversations: (userId: number, courseId?: number) =>
    req<ConversationSummary[]>(
      courseId ? `/ai/tutor/conversations?courseId=${courseId}` : '/ai/tutor/conversations',
      userId
    ),
  getConversationMessages: (userId: number, convId: number) =>
    req<any[]>(`/ai/tutor/conversations/${convId}/messages`, userId),
  deleteConversation: (userId: number, convId: number) =>
    req(`/ai/tutor/conversations/${convId}`, userId, { method: 'DELETE' }),

  // AI Pop-Quiz
  generateQuiz: (userId: number, courseId: number, lessonId: number) =>
    req<{ lessonTitle: string; questions: QuizQuestion[] }>('/ai/tutor/quiz/generate', userId, {
      method: 'POST',
      body: JSON.stringify({ courseId, lessonId }),
    }),
  gradeQuiz: (userId: number, questions: QuizQuestion[], answers: Record<string, string>) =>
    req<QuizGradeResult>('/ai/tutor/quiz/grade', userId, {
      method: 'POST',
      body: JSON.stringify({ questions, answers }),
    }),

  // Admin & Upload & Eval Lab
  listAdminCourses: () => req<AdminCourseSummary[]>('/api/admin/courses', 1001),
  createAdminCourse: (payload: {
    title: string;
    subtitle?: string;
    isFree: boolean;
    priceCents: number;
  }) =>
    req<AdminCourseSummary>('/api/admin/courses', 1001, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listAdminLessons: () => req<AdminLessonSummary[]>('/api/admin/lessons', 1001),
  getAdminLessonRaw: (lessonId: number) => req<any>(`/api/admin/lessons/${lessonId}`, 1001),
  updateAdminLesson: (
    lessonId: number,
    payload: { title: string; isFree: boolean; markdownContent: string }
  ) =>
    req<any>(`/api/admin/lessons/${lessonId}`, 1001, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  uploadLessonFile: async (lessonId: number, file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch(`/api/admin/lessons/${lessonId}/upload`, {
      method: 'POST',
      body: fd,
    });
    if (!res.ok) throw new Error(await res.text());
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
      body: fd,
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
  listIngestJobs: () => req<IngestJob[]>('/api/admin/ingest-jobs', 1001),
  retryIngestJob: (jobId: number) =>
    req<any>(`/api/admin/ingest-jobs/${jobId}/retry`, 1001, { method: 'POST' }),
  getRagStats: () => req<RagStats>('/internal/rag/stats', 1001),
  syncLessonNow: (lessonId: number) =>
    req<any>(`/internal/rag/sync/${lessonId}?force=true`, 1001, { method: 'POST' }),
  syncAllNow: (force = false) =>
    req<any>(`/internal/rag/sync-all?force=${force}`, 1001, { method: 'POST' }),
  runEval: () => req<EvalReport>('/internal/rag/eval/run', 1001, { method: 'POST' }),
  getLatestEval: () => req<EvalReport | { empty: true }>('/internal/rag/eval/latest', 1001),
};

export function slugifyHeading(title: string): string {
  const cleaned = title
    .trim()
    .toLowerCase()
    .replace(/[^\w\u4e00-\u9fff\-\s]/g, '')
    .replace(/\s+/g, '-');
  return cleaned || 'section';
}
