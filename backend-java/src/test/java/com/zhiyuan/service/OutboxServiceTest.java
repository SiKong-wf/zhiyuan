package com.zhiyuan.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.zhiyuan.config.TraceIdFilter;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.slf4j.MDC;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.core.MessagePostProcessor;
import org.springframework.amqp.core.MessageProperties;
import org.springframework.amqp.core.ReturnedMessage;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionStatus;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class OutboxServiceTest {

    @Mock
    private JdbcTemplate jdbcTemplate;
    @Mock
    private RabbitTemplate rabbitTemplate;
    @Mock
    private PlatformTransactionManager txManager;
    @Mock
    private TransactionStatus txStatus;

    private OutboxService outboxService;

    @BeforeEach
    void setUp() {
        lenient().when(txManager.getTransaction(any())).thenReturn(txStatus);
        outboxService = new OutboxService(jdbcTemplate, rabbitTemplate, new ObjectMapper(), txManager, 80L);
    }

    @AfterEach
    void tearDown() {
        MDC.clear();
    }

    @Test
    void enqueueAndRelay_commitsIndependentlyOnBrokerAckAndAttachesTraceHeader() {
        MDC.put(TraceIdFilter.MDC_KEY, "trace_outbox_001");

        String eventId = outboxService.enqueueAndTryPublish(
                "zhiyuan.rag.exchange",
                "course.doc.updated",
                Map.of("event", "course.doc.updated", "lessonId", 101L)
        );

        assertNotNull(eventId);
        ArgumentCaptor<String> jsonCaptor = ArgumentCaptor.forClass(String.class);
        verify(jdbcTemplate).update(
                contains("INSERT INTO outbox_events"),
                eq(eventId), eq("zhiyuan.rag.exchange"), eq("course.doc.updated"), jsonCaptor.capture()
        );
        assertTrue(jsonCaptor.getValue().contains("trace_outbox_001"));
        verifyNoInteractions(rabbitTemplate);

        when(jdbcTemplate.queryForList(contains("FOR UPDATE SKIP LOCKED"))).thenReturn(List.of(
                Map.of("id", 2L, "event_id", eventId, "exchange_name", "zhiyuan.rag.exchange",
                        "routing_key", "course.doc.updated", "payload_text", jsonCaptor.getValue(), "retry_count", 0)));
        doAnswer(inv -> {
            CorrelationData data = inv.getArgument(4);
            data.getFuture().complete(new CorrelationData.Confirm(true, null));
            return null;
        }).when(rabbitTemplate).convertAndSend(anyString(), anyString(), any(Object.class),
                any(MessagePostProcessor.class), any(CorrelationData.class));

        assertEquals(1, outboxService.relayPendingEvents());

        // Claim lease + independent SENT commit
        verify(jdbcTemplate).update(contains("status = 'PUBLISHING'"), eq(2L));
        verify(jdbcTemplate).update(contains("status = 'SENT'"), eq(2L));
        verify(txManager, times(2)).commit(txStatus);

        ArgumentCaptor<MessagePostProcessor> mppCaptor = ArgumentCaptor.forClass(MessagePostProcessor.class);
        verify(rabbitTemplate).convertAndSend(
                eq("zhiyuan.rag.exchange"), eq("course.doc.updated"), any(Map.class), mppCaptor.capture(), any(CorrelationData.class)
        );
        Message msg = new Message(new byte[0], new MessageProperties());
        mppCaptor.getValue().postProcessMessage(msg);
        assertEquals("trace_outbox_001", msg.getMessageProperties().getHeader(TraceIdFilter.HEADER_NAME));
    }

    @Test
    void relayPendingEvents_retriesOnBrokerNack() {
        when(jdbcTemplate.queryForList(contains("FOR UPDATE SKIP LOCKED"))).thenReturn(List.of(
                Map.of("id", 10L, "event_id", "evt-nack", "exchange_name", "zhiyuan.rag.exchange",
                        "routing_key", "course.doc.updated", "payload_text", "{\"event\":\"course.doc.updated\"}", "retry_count", 0)));
        doAnswer(inv -> {
            CorrelationData data = inv.getArgument(4);
            data.getFuture().complete(new CorrelationData.Confirm(false, "disk alarm"));
            return null;
        }).when(rabbitTemplate).convertAndSend(anyString(), anyString(), any(Object.class),
                any(MessagePostProcessor.class), any(CorrelationData.class));

        assertEquals(0, outboxService.relayPendingEvents());

        verify(jdbcTemplate, never()).update(contains("status = 'SENT'"), anyLong());
        verify(jdbcTemplate).update(
                contains("status = 'PENDING'"),
                eq(1), anyInt(), contains("Broker NACK: disk alarm"), eq(10L)
        );
    }

    @Test
    void relayPendingEvents_retriesOnUnroutableReturn() {
        when(jdbcTemplate.queryForList(contains("FOR UPDATE SKIP LOCKED"))).thenReturn(List.of(
                Map.of("id", 11L, "event_id", "evt-unroutable", "exchange_name", "zhiyuan.rag.exchange",
                        "routing_key", "bad.key", "payload_text", "{\"event\":\"bad.key\"}", "retry_count", 1)));
        doAnswer(inv -> {
            CorrelationData data = inv.getArgument(4);
            data.setReturned(new ReturnedMessage(new Message(new byte[0], new MessageProperties()), 312, "NO_ROUTE", "zhiyuan.rag.exchange", "bad.key"));
            data.getFuture().complete(new CorrelationData.Confirm(true, null));
            return null;
        }).when(rabbitTemplate).convertAndSend(anyString(), anyString(), any(Object.class),
                any(MessagePostProcessor.class), any(CorrelationData.class));

        assertEquals(0, outboxService.relayPendingEvents());

        verify(jdbcTemplate, never()).update(contains("status = 'SENT'"), anyLong());
        verify(jdbcTemplate).update(
                contains("status = 'PENDING'"),
                eq(2), anyInt(), contains("Unroutable message: NO_ROUTE"), eq(11L)
        );
    }

    @Test
    void relayPendingEvents_retriesOnConfirmTimeout() {
        when(jdbcTemplate.queryForList(contains("FOR UPDATE SKIP LOCKED"))).thenReturn(List.of(
                Map.of("id", 12L, "event_id", "evt-timeout", "exchange_name", "zhiyuan.rag.exchange",
                        "routing_key", "course.doc.updated", "payload_text", "{\"event\":\"course.doc.updated\"}", "retry_count", 0)));
        // Never complete correlation future -> triggers confirm timeout in 80ms
        doNothing().when(rabbitTemplate).convertAndSend(anyString(), anyString(), any(Object.class),
                any(MessagePostProcessor.class), any(CorrelationData.class));

        assertEquals(0, outboxService.relayPendingEvents());

        verify(jdbcTemplate, never()).update(contains("status = 'SENT'"), anyLong());
        verify(jdbcTemplate).update(
                contains("status = 'PENDING'"),
                eq(1), anyInt(), contains("Broker confirm timeout"), eq(12L)
        );
    }

    @Test
    void relayPendingEvents_marksFailedAfterMaxRetries() {
        when(jdbcTemplate.queryForList(contains("FOR UPDATE SKIP LOCKED"))).thenReturn(List.of(
                Map.of(
                        "id", 42L,
                        "event_id", "evt-42",
                        "exchange_name", "zhiyuan.rag.exchange",
                        "routing_key", "course.doc.updated",
                        "payload_text", "{\"event\":\"course.doc.updated\",\"lessonId\":101,\"traceId\":\"tr-42\"}",
                        "retry_count", 4
                )
        ));
        doThrow(new RuntimeException("RabbitMQ broker unreachable"))
                .when(rabbitTemplate).convertAndSend(anyString(), anyString(), any(Object.class), any(MessagePostProcessor.class), any(CorrelationData.class));

        int sent = outboxService.relayPendingEvents();

        assertEquals(0, sent);
        verify(jdbcTemplate).update(
                contains("status = 'FAILED'"),
                eq(5), contains("RabbitMQ broker unreachable"), eq(42L)
        );
    }
}
