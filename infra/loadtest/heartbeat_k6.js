/**
 * External HTTP load test for Zhiyuan Reading Progress Heartbeat coalescing vs direct write.
 * Supports 3 distinct workload profiles via SCENARIO env var:
 *   - hotspot       : single user, single lesson (high contention on 1 row)
 *   - multi_user    : multiple users across multiple lessons (realistic steady-state concurrency)
 *   - lesson_switch : users rapidly switching courses/lessons with bursty heartbeats
 *
 * Usage:
 *   k6 run -e SCENARIO=hotspot infra/loadtest/heartbeat_k6.js
 *   k6 run -e SCENARIO=multi_user -e BASE_URL=http://localhost:8088 infra/loadtest/heartbeat_k6.js
 *   k6 run -e SCENARIO=lesson_switch infra/loadtest/heartbeat_k6.js
 */
import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter } from 'k6/metrics';

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8088';
const SCENARIO = (__ENV.SCENARIO || 'multi_user').toLowerCase();
const PASSWORD = __ENV.PASSWORD || 'zhiyuan123';
const ACCOUNTS = (__ENV.USERNAMES || 'xiaoming,xiaohong,guest,admin').split(',').map((s) => s.trim()).filter(Boolean);
const LESSONS = [
  { courseId: 1, lessonId: 101, heading: '内存模型与单线程事件循环' },
  { courseId: 1, lessonId: 102, heading: '逻辑过期防缓存击穿' },
  { courseId: 1, lessonId: 103, heading: '延迟队列与宕机兜底设计' },
  { courseId: 1, lessonId: 104, heading: 'Redisson 看门狗自动续期' },
  { courseId: 2, lessonId: 201, heading: '异步解耦与削峰填谷' },
  { courseId: 2, lessonId: 202, heading: '死信队列与消费端幂等去重' },
  { courseId: 2, lessonId: 203, heading: '本地消息表与最终一致性' },
  { courseId: 3, lessonId: 301, heading: '为什么通用大模型需要 RAG' },
  { courseId: 3, lessonId: 302, heading: '双路混合检索与 RRF 融合' },
];

const acceptedHeartbeats = new Counter('zhiyuan_accepted_heartbeats');
const expectedDeltaSeconds = new Counter('zhiyuan_expected_delta_seconds');

export const options = {
  stages: [
    { duration: '10s', target: 20 },
    { duration: '20s', target: 60 },
    { duration: '10s', target: 0 },
  ],
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<200', 'p(99)<400'],
  },
};

export function setup() {
  const users = [];
  for (const username of ACCOUNTS) {
    const loginRes = http.post(
      `${BASE_URL}/api/auth/login`,
      JSON.stringify({ username, password: PASSWORD }),
      { headers: { 'Content-Type': 'application/json' } }
    );
    if (loginRes.status === 200 && loginRes.json('accessToken')) {
      users.push({
        username,
        userId: loginRes.json('user.userId'),
        accessToken: loginRes.json('accessToken'),
      });
    }
  }
  check(users, {
    'at least one account logged in': (u) => u.length > 0,
  });
  return { users, scenario: SCENARIO };
}

export default function (data) {
  const users = data.users;
  let user;
  let target;
  let deltaSec = 5;

  if (data.scenario === 'hotspot') {
    user = users[0];
    target = LESSONS[0];
  } else if (data.scenario === 'lesson_switch') {
    user = users[__VU % users.length];
    // Rapidly switch across lessons every iteration to simulate lesson-switch bursts
    target = LESSONS[(__VU + __ITER) % LESSONS.length];
    deltaSec = 3;
  } else {
    // multi_user: each VU sticks to a user + small set of lessons
    user = users[__VU % users.length];
    target = LESSONS[(__VU * 3 + Math.floor(__ITER / 5)) % LESSONS.length];
  }

  const traceId = `k6_${SCENARIO.slice(0, 4)}_${__VU}_${__ITER}_${Date.now()}`.slice(0, 32);
  const payload = JSON.stringify({
    courseId: target.courseId,
    lessonId: target.lessonId,
    readPercent: ((__ITER * 11) % 95) + 5,
    activeHeading: target.heading,
    deltaSeconds: deltaSec,
    eventTimeMs: Date.now(),
  });

  const res = http.post(`${BASE_URL}/api/progress/heartbeat`, payload, {
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${user.accessToken}`,
      'X-Trace-Id': traceId,
    },
  });

  const ok = check(res, {
    'heartbeat status is 200': (r) => r.status === 200,
    'heartbeat body ok=true': (r) => r.json('ok') === true,
    'response echoes X-Trace-Id': (r) => r.headers['X-Trace-Id'] === traceId,
  });

  if (ok) {
    acceptedHeartbeats.add(1);
    expectedDeltaSeconds.add(deltaSec);
  }

  sleep(data.scenario === 'lesson_switch' ? 0.05 : 0.1);
}
