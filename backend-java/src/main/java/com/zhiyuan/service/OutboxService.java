package com.zhiyuan.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.*;

/**
 * Enterprise Transactional Outbox & Security Audit Service.
 * Guarantees at-least-once event delivery from PostgreSQL to RabbitMQ:
 *   1. Persist PENDING event in outbox_events within caller's local DB transaction.
 *   2. After DB commit, attempt immediate low-latency publish to RabbitMQ.
 *   3. Scheduled relay polls remaining PENDING events with FOR UPDATE SKIP LOCKED and exponential backoff.
 */
@Service
public class OutboxService {
    private static final Logger log = LoggerFactory.getLogger(OutboxService.class);
    private static final int MAX_RETRIES = 5;

    private final JdbcTemplate jdbcTemplate;
    private final RabbitTemplate rabbitTemplate;
    private final ObjectMapper objectMapper;

    public OutboxService(JdbcTemplate jdbcTemplate, RabbitTemplate rabbitTemplate, ObjectMapper objectMapper) {
        this.jdbcTemplate = jdbcTemplate;
        this.rabbitTemplate = rabbitTemplate;
        this.objectMapper = objectMapper;
    }

    /**
     * Must be invoked inside a @Transactional business method.
     * Inserts the outbox record atomically with business state, and schedules immediate post-commit dispatch.
     */
    public String enqueueAndTryPublish(
            String exchange,
            String routingKey,
            String aggregateType,
            Long aggregateId,
            Map<String, Object> payload
    ) {
        String eventId = UUID.randomUUID().toString();
        Map<String, Object> enriched = new LinkedHashMap<>(payload);
        enriched.put("msgId", eventId);

        String payloadJson;
        try {
            payloadJson = objectMapper.writeValueAsString(enriched);
        } catch (Exception e) {
            throw new IllegalStateException("Failed to serialize outbox payload", e);
        }

        jdbcTemplate.update(
                """
                INSERT INTO outbox_events
                    (event_id, exchange_name, routing_key, aggregate_type, aggregate_id, payload, status, retry_count, next_retry_at)
                VALUES (?, ?, ?, ?, ?, CAST(? AS jsonb), 'PENDING', 0, NOW())
                """,
                eventId, exchange, routingKey, aggregateType, aggregateId, payloadJson
        );

        Runnable dispatch = () -> dispatchSingle(eventId, exchange, routingKey, enriched);
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    dispatch.run();
                }
            });
        } else {
            dispatch.run();
        }
        return eventId;
    }

    private void dispatchSingle(String eventId, String exchange, String routingKey, Map<String, Object> payload) {
        try {
            rabbitTemplate.convertAndSend(exchange, routingKey, payload);
            jdbcTemplate.update(
                    "UPDATE outbox_events SET status = 'SENT', sent_at = NOW(), last_error = '' WHERE event_id = ?",
                    eventId
            );
            log.info("Outbox dispatched immediately eventId={} routingKey={}", eventId, routingKey);
        } catch (Exception e) {
            log.warn("Immediate outbox dispatch failed for eventId={}, relay will retry: {}", eventId, e.getMessage());
            jdbcTemplate.update(
                    """
                    UPDATE outbox_events
                    SET retry_count = retry_count + 1,
                        next_retry_at = NOW() + INTERVAL '5 seconds',
                        last_error = ?
                    WHERE event_id = ? AND status = 'PENDING'
                    """,
                    truncate(e.getMessage(), 500),
                    eventId
            );
        }
    }

    /**
     * Multi-instance safe Outbox Relay using PostgreSQL FOR UPDATE SKIP LOCKED.
     */
    @Scheduled(fixedDelay = 3000)
    @Transactional
    public int relayPendingEvents() {
        List<Map<String, Object>> pending;
        try {
            pending = jdbcTemplate.queryForList(
                    """
                    SELECT id, event_id, exchange_name, routing_key, payload::text AS payload_text, retry_count
                    FROM outbox_events
                    WHERE status = 'PENDING' AND next_retry_at <= NOW()
                    ORDER BY id ASC
                    LIMIT 50
                    FOR UPDATE SKIP LOCKED
                    """
            );
        } catch (Exception e) {
            log.debug("Outbox relay skipped: {}", e.getMessage());
            return 0;
        }

        if (pending.isEmpty()) {
            return 0;
        }

        int sent = 0;
        for (Map<String, Object> row : pending) {
            long id = ((Number) row.get("id")).longValue();
            String eventId = String.valueOf(row.get("event_id"));
            String exchange = String.valueOf(row.get("exchange_name"));
            String routingKey = String.valueOf(row.get("routing_key"));
            String payloadText = String.valueOf(row.get("payload_text"));
            int retryCount = ((Number) row.get("retry_count")).intValue();

            try {
                Map<String, Object> payload = objectMapper.readValue(payloadText, new TypeReference<>() {});
                rabbitTemplate.convertAndSend(exchange, routingKey, payload);
                jdbcTemplate.update(
                        "UPDATE outbox_events SET status = 'SENT', sent_at = NOW(), last_error = '' WHERE id = ?",
                        id
                );
                sent++;
            } catch (Exception e) {
                int nextRetry = retryCount + 1;
                if (nextRetry >= MAX_RETRIES) {
                    jdbcTemplate.update(
                            "UPDATE outbox_events SET status = 'FAILED', retry_count = ?, last_error = ? WHERE id = ?",
                            nextRetry, truncate(e.getMessage(), 500), id
                    );
                    log.error("Outbox event permanently FAILED after {} retries eventId={}: {}", nextRetry, eventId, e.getMessage());
                } else {
                    int backoffSec = Math.min(60, (int) Math.pow(2, nextRetry) * 3);
                    jdbcTemplate.update(
                            "UPDATE outbox_events SET retry_count = ?, next_retry_at = NOW() + (? || ' seconds')::interval, last_error = ? WHERE id = ?",
                            nextRetry, backoffSec, truncate(e.getMessage(), 500), id
                    );
                }
            }
        }
        if (sent > 0) {
            log.info("Outbox relay successfully delivered {} pending events", sent);
        }
        return sent;
    }

    public void recordAudit(Long actorUserId, String action, String targetType, Long targetId, Map<String, Object> detail) {
        try {
            String detailJson = objectMapper.writeValueAsString(detail != null ? detail : Collections.emptyMap());
            jdbcTemplate.update(
                    """
                    INSERT INTO audit_logs (actor_user_id, action, target_type, target_id, detail)
                    VALUES (?, ?, ?, ?, CAST(? AS jsonb))
                    """,
                    actorUserId, action, targetType, targetId, detailJson
            );
        } catch (Exception e) {
            log.warn("Audit log insert failed action={}: {}", action, e.getMessage());
        }
    }

    private static String truncate(String s, int maxLen) {
        if (s == null) return "";
        return s.length() <= maxLen ? s : s.substring(0, maxLen);
    }
}
