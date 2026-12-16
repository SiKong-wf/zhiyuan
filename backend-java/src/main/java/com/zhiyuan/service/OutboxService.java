package com.zhiyuan.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.zhiyuan.config.TraceIdFilter;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.amqp.core.MessagePostProcessor;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.*;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Supplier;

/**
 * Multi-instance safe Transactional Outbox Relay.
 *
 * Uses short lease-claim transactions (FOR UPDATE SKIP LOCKED -> PUBLISHING lease),
 * performs RabbitMQ publish + correlated broker confirm/return check OUTSIDE any DB transaction,
 * and commits each event's terminal/retry state in its own independent REQUIRES_NEW transaction.
 */
@Service
public class OutboxService {
    private static final Logger log = LoggerFactory.getLogger(OutboxService.class);
    private static final int MAX_RETRIES = 5;
    private static final long DEFAULT_CONFIRM_TIMEOUT_MS = 5_000L;

    private final JdbcTemplate jdbcTemplate;
    private final RabbitTemplate rabbitTemplate;
    private final ObjectMapper objectMapper;
    private final TransactionTemplate requiresNewTx;
    private final long confirmTimeoutMs;

    @Autowired
    public OutboxService(
            JdbcTemplate jdbcTemplate,
            RabbitTemplate rabbitTemplate,
            ObjectMapper objectMapper,
            PlatformTransactionManager transactionManager
    ) {
        this(jdbcTemplate, rabbitTemplate, objectMapper, transactionManager, DEFAULT_CONFIRM_TIMEOUT_MS);
    }

    public OutboxService(JdbcTemplate jdbcTemplate, RabbitTemplate rabbitTemplate, ObjectMapper objectMapper) {
        this(jdbcTemplate, rabbitTemplate, objectMapper, null, DEFAULT_CONFIRM_TIMEOUT_MS);
    }

    OutboxService(
            JdbcTemplate jdbcTemplate,
            RabbitTemplate rabbitTemplate,
            ObjectMapper objectMapper,
            PlatformTransactionManager transactionManager,
            long confirmTimeoutMs
    ) {
        this.jdbcTemplate = jdbcTemplate;
        this.rabbitTemplate = rabbitTemplate;
        this.objectMapper = objectMapper;
        this.confirmTimeoutMs = Math.max(20L, confirmTimeoutMs);
        if (transactionManager != null) {
            TransactionTemplate tt = new TransactionTemplate(transactionManager);
            tt.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
            this.requiresNewTx = tt;
        } else {
            this.requiresNewTx = null;
        }
    }

    @Transactional
    public String enqueueAndTryPublish(
            String exchange,
            String routingKey,
            Map<String, Object> payload
    ) {
        String eventId = UUID.randomUUID().toString();
        Map<String, Object> enriched = new LinkedHashMap<>(payload);
        enriched.put("msgId", eventId);
        String traceId = MDC.get(TraceIdFilter.MDC_KEY);
        if (traceId != null && !traceId.isBlank()) {
            enriched.putIfAbsent("traceId", traceId);
        }

        String payloadJson;
        try {
            payloadJson = objectMapper.writeValueAsString(enriched);
        } catch (Exception e) {
            throw new IllegalStateException("Failed to serialize outbox payload", e);
        }

        jdbcTemplate.update(
                """
                INSERT INTO outbox_events
                    (event_id, exchange_name, routing_key, payload, status, retry_count, next_retry_at)
                VALUES (?, ?, ?, CAST(? AS jsonb), 'PENDING', 0, NOW())
                """,
                eventId, exchange, routingKey, payloadJson
        );

        return eventId;
    }

    /**
     * Multi-instance safe Outbox Relay:
     *   1. Claim batch in a short REQUIRES_NEW tx (sets PUBLISHING lease for 30s).
     *   2. Publish & await broker confirm/return outside DB transactions.
     *   3. Commit each row's SENT / retry / FAILED state independently.
     */
    @Scheduled(fixedDelay = 500)
    public int relayPendingEvents() {
        List<Map<String, Object>> pending = inIndependentTx(this::claimBatchForPublishing);
        if (pending == null || pending.isEmpty()) {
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
                sendConfirmed(exchange, routingKey, payload, eventId);
                inIndependentTx(() -> {
                    jdbcTemplate.update(
                            "UPDATE outbox_events SET status = 'SENT', sent_at = NOW(), last_error = '' WHERE id = ?",
                            id
                    );
                    return null;
                });
                sent++;
            } catch (Exception e) {
                int nextRetry = retryCount + 1;
                String errSummary = truncate(e.getMessage(), 500);
                inIndependentTx(() -> {
                    if (nextRetry >= MAX_RETRIES) {
                        jdbcTemplate.update(
                                "UPDATE outbox_events SET status = 'FAILED', retry_count = ?, last_error = ? WHERE id = ?",
                                nextRetry, errSummary, id
                        );
                        log.error("Outbox event permanently FAILED after {} retries eventId={}: {}", nextRetry, eventId, errSummary);
                    } else {
                        int backoffSec = Math.min(60, (int) Math.pow(2, nextRetry) * 3);
                        jdbcTemplate.update(
                                "UPDATE outbox_events SET status = 'PENDING', retry_count = ?, next_retry_at = NOW() + (? * INTERVAL '1 second'), last_error = ? WHERE id = ?",
                                nextRetry, backoffSec, errSummary, id
                        );
                    }
                    return null;
                });
            }
        }
        if (sent > 0) {
            log.info("Outbox relay successfully delivered {} pending events", sent);
        }
        return sent;
    }

    private List<Map<String, Object>> claimBatchForPublishing() {
        List<Map<String, Object>> rows;
        try {
            rows = jdbcTemplate.queryForList(
                    """
                    SELECT id, event_id, exchange_name, routing_key, payload::text AS payload_text, retry_count
                    FROM outbox_events
                    WHERE status IN ('PENDING', 'PUBLISHING') AND next_retry_at <= NOW()
                    ORDER BY id ASC
                    LIMIT 10
                    FOR UPDATE SKIP LOCKED
                    """
            );
        } catch (Exception e) {
            log.error("Cannot read outbox", e);
            throw e;
        }
        for (Map<String, Object> row : rows) {
            long id = ((Number) row.get("id")).longValue();
            jdbcTemplate.update(
                    "UPDATE outbox_events SET status = 'PUBLISHING', next_retry_at = NOW() + INTERVAL '30 seconds' WHERE id = ?",
                    id
            );
        }
        return rows;
    }

    private <T> T inIndependentTx(Supplier<T> work) {
        if (requiresNewTx != null) {
            return requiresNewTx.execute(status -> work.get());
        }
        return work.get();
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

    private void sendConfirmed(String exchange, String routingKey, Map<String, Object> payload, String eventId) throws Exception {
        Object traceVal = payload.get("traceId");
        String traceId = traceVal != null ? String.valueOf(traceVal) : MDC.get(TraceIdFilter.MDC_KEY);
        MessagePostProcessor postProcessor = msg -> {
            if (traceId != null && !traceId.isBlank()) {
                msg.getMessageProperties().setHeader(TraceIdFilter.HEADER_NAME, traceId);
            }
            return msg;
        };
        CorrelationData correlation = new CorrelationData(eventId + ":" + UUID.randomUUID());
        rabbitTemplate.convertAndSend(exchange, routingKey, payload, postProcessor, correlation);
        CorrelationData.Confirm confirm;
        try {
            confirm = correlation.getFuture().get(confirmTimeoutMs, TimeUnit.MILLISECONDS);
        } catch (TimeoutException timeout) {
            throw new IllegalStateException("Broker confirm timeout after " + confirmTimeoutMs + "ms", timeout);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw interrupted;
        }
        if (correlation.getReturned() != null) {
            throw new IllegalStateException("Unroutable message: " + correlation.getReturned().getReplyText());
        }
        if (confirm == null || !confirm.isAck()) {
            throw new IllegalStateException("Broker NACK: " + (confirm != null ? confirm.getReason() : "null confirm"));
        }
    }

    private static String truncate(String s, int maxLen) {
        if (s == null) return "";
        return s.length() <= maxLen ? s : s.substring(0, maxLen);
    }
}
