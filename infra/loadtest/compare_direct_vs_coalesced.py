"""Reproducible Direct-Write vs Coalesced-Write load comparison harness for Zhiyuan.

Runs 3 identical workload profiles (hotspot, multi_user, lesson_switch) against an isolated
test database or live test target, waits for Redis drain, verifies DB stay_seconds drift == 0,
and outputs a verifiable Markdown/JSON report distinguishing:
  - successful requests & error rate
  - unique (user_id, lesson_id) pairs
  - HTTP P95 / P99 latency
  - written DB rows, SQL batch calls, DB transactions
  - drain time & final duration drift
  - verified write reduction ratio (only computed when drain is complete and drift == 0)

Usage:
  python infra/loadtest/compare_direct_vs_coalesced.py --base-url http://localhost:8088 --mode coalesced --requests 300
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import statistics
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Tuple

import psycopg
import redis


LESSONS: List[Tuple[int, int, str]] = [
    (1, 101, "内存模型与单线程事件循环"),
    (1, 102, "逻辑过期防缓存击穿"),
    (1, 103, "延迟队列与宕机兜底设计"),
    (1, 104, "Redisson 看门狗自动续期"),
    (2, 201, "异步解耦与削峰填谷"),
    (2, 202, "死信队列与消费端幂等去重"),
    (2, 203, "本地消息表与最终一致性"),
    (3, 301, "为什么通用大模型需要 RAG"),
    (3, 302, "双路混合检索与 RRF 融合"),
]


def _http_json(url: str, payload: Dict[str, Any] | None = None, headers: Dict[str, str] | None = None, timeout: float = 10.0) -> Tuple[int, Dict[str, Any], float]:
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST" if data is not None else "GET")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return resp.status, body, (time.perf_counter() - t0) * 1000.0
    except urllib.error.HTTPError as exc:
        return exc.code, {}, (time.perf_counter() - t0) * 1000.0
    except Exception:
        return 0, {}, (time.perf_counter() - t0) * 1000.0


def _percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * p) - 1))
    return round(ordered[idx], 2)


def _login_accounts(base_url: str, usernames: List[str], password: str) -> List[Dict[str, Any]]:
    tokens = []
    for u in usernames:
        status, body, _ = _http_json(f"{base_url}/api/auth/login", {"username": u, "password": password})
        if status == 200 and body.get("accessToken"):
            tokens.append({"username": u, "userId": int(body["user"]["userId"]), "token": body["accessToken"]})
    if not tokens:
        raise RuntimeError(f"Failed to authenticate any loadtest account against {base_url}")
    return tokens


def _sum_stay_seconds(pg_dsn: str, user_ids: List[int]) -> int:
    with psycopg.connect(pg_dsn) as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(stay_seconds), 0) FROM user_lesson_progress WHERE user_id = ANY(%s)",
            (user_ids,),
        ).fetchone()
        return int(row[0])


def _read_redis_metrics(r: redis.Redis) -> Dict[str, int]:
    return {
        "heartbeats": int(r.get("zhiyuan:metrics:heartbeat:v2:total") or 0),
        "db_flushes": int(r.get("zhiyuan:metrics:heartbeat:v2:db_flushes") or 0),
        "sql_calls": int(r.get("zhiyuan:metrics:heartbeat:v2:sql_calls") or 0),
        "transactions": int(r.get("zhiyuan:metrics:heartbeat:v2:db_transactions") or 0),
        "pending": int(r.hlen("progress:v2:pending") + r.hlen("progress:v2:processing")),
    }


def run_profile(
    base_url: str,
    pg_dsn: str,
    r: redis.Redis,
    accounts: List[Dict[str, Any]],
    scenario: str,
    total_requests: int,
    concurrency: int,
    drain_timeout_sec: float,
) -> Dict[str, Any]:
    user_ids = [a["userId"] for a in accounts]
    before_seconds = _sum_stay_seconds(pg_dsn, user_ids)
    before_metrics = _read_redis_metrics(r)

    work_items: List[Tuple[Dict[str, Any], Tuple[int, int, str], int, int]] = []
    unique_pairs = set()
    for i in range(total_requests):
        if scenario == "hotspot":
            acct = accounts[0]
            lesson = LESSONS[0]
            delta = 5
        elif scenario == "lesson_switch":
            acct = accounts[i % len(accounts)]
            lesson = LESSONS[i % len(LESSONS)]
            delta = 3
        else:
            acct = accounts[i % len(accounts)]
            lesson = LESSONS[(i // max(1, len(accounts))) % 4]
            delta = 5
        unique_pairs.add((acct["userId"], lesson[1]))
        work_items.append((acct, lesson, delta, ((i * 7) % 95) + 5))

    def send_one(item: Tuple[Dict[str, Any], Tuple[int, int, str], int, int]) -> Tuple[bool, float, int]:
        acct, (cid, lid, heading), delta, pct = item
        status, body, ms = _http_json(
            f"{base_url}/api/progress/heartbeat",
            {
                "courseId": cid,
                "lessonId": lid,
                "readPercent": pct,
                "activeHeading": heading,
                "deltaSeconds": delta,
                "eventTimeMs": int(time.time() * 1000),
            },
            headers={"Authorization": f"Bearer {acct['token']}"},
        )
        return (status == 200 and body.get("ok") is True), ms, delta

    t0 = time.perf_counter()
    latencies: List[float] = []
    ok_count = 0
    expected_added = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        for ok, ms, delta in pool.map(send_one, work_items):
            latencies.append(ms)
            if ok:
                ok_count += 1
                expected_added += delta
    send_elapsed_ms = int((time.perf_counter() - t0) * 1000)

    # Wait for Redis dirty buffers to drain completely
    t_drain = time.perf_counter()
    drained = False
    while (time.perf_counter() - t_drain) <= drain_timeout_sec:
        cur = _read_redis_metrics(r)
        if cur["pending"] == 0:
            drained = True
            break
        time.sleep(0.25)
    drain_elapsed_ms = int((time.perf_counter() - t_drain) * 1000)

    after_metrics = _read_redis_metrics(r)
    after_seconds = _sum_stay_seconds(pg_dsn, user_ids)
    actual_added = after_seconds - before_seconds
    drift = abs(actual_added - expected_added)

    rows_flushed = max(0, after_metrics["db_flushes"] - before_metrics["db_flushes"])
    sql_calls = max(0, after_metrics["sql_calls"] - before_metrics["sql_calls"])
    transactions = max(0, after_metrics["transactions"] - before_metrics["transactions"])
    complete = drained and drift == 0 and ok_count > 0

    return {
        "scenario": scenario,
        "status": "COMPLETED" if complete else "INCOMPLETE",
        "totalRequests": total_requests,
        "successfulRequests": ok_count,
        "errorRatePct": round((1.0 - ok_count / max(1, total_requests)) * 100.0, 2),
        "uniqueUserLessonPairs": len(unique_pairs),
        "httpAvgMs": round(statistics.mean(latencies), 2) if latencies else 0.0,
        "httpP95Ms": _percentile(latencies, 0.95),
        "httpP99Ms": _percentile(latencies, 0.99),
        "sendElapsedMs": send_elapsed_ms,
        "drainElapsedMs": drain_elapsed_ms,
        "dbRowsFlushed": rows_flushed,
        "sqlBatchCalls": sql_calls,
        "dbTransactions": transactions,
        "expectedAddedSeconds": expected_added,
        "actualAddedSeconds": actual_added,
        "durationDriftSeconds": drift,
        "writeReductionPct": (
            round((1.0 - rows_flushed / ok_count) * 100.0, 2)
            if complete and rows_flushed > 0
            else None
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 3-profile heartbeat load comparison with drain verification.")
    parser.add_argument("--base-url", default="http://localhost:8088")
    parser.add_argument("--pg-dsn", default="postgresql://zhiyuan:zhiyuan_password@localhost:5433/zhiyuan_rag")
    parser.add_argument("--redis-host", default="localhost")
    parser.add_argument("--redis-port", type=int, default=6380)
    parser.add_argument("--usernames", default="xiaoming,xiaohong,guest,admin")
    parser.add_argument("--password", default="zhiyuan123")
    parser.add_argument("--requests", type=int, default=240)
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--drain-timeout", type=float, default=45.0)
    args = parser.parse_args()

    r = redis.Redis(host=args.redis_host, port=args.redis_port, decode_responses=True, socket_timeout=3)
    accounts = _login_accounts(args.base_url, [u.strip() for u in args.usernames.split(",") if u.strip()], args.password)

    reports = []
    for scenario in ("hotspot", "multi_user", "lesson_switch"):
        rep = run_profile(
            base_url=args.base_url,
            pg_dsn=args.pg_dsn,
            r=r,
            accounts=accounts,
            scenario=scenario,
            total_requests=args.requests,
            concurrency=args.concurrency,
            drain_timeout_sec=args.drain_timeout,
        )
        reports.append(rep)
    print(json.dumps({"baseUrl": args.base_url, "profiles": reports}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
