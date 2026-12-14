package com.zhiyuan.config;

import org.springframework.amqp.core.*;
import org.springframework.amqp.support.converter.Jackson2JsonMessageConverter;
import org.springframework.amqp.support.converter.MessageConverter;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class RabbitConfig {

    @Value("${zhiyuan.rabbit.exchange}")
    private String exchangeName;

    @Value("${zhiyuan.rabbit.dlx-exchange}")
    private String dlxExchangeName;

    @Value("${zhiyuan.rabbit.queue}")
    private String queueName;

    @Value("${zhiyuan.rabbit.dlq}")
    private String dlqName;

    @Value("${zhiyuan.rabbit.routing-key-updated}")
    private String updatedRoutingKey;

    @Value("${zhiyuan.rabbit.routing-key-deleted}")
    private String deletedRoutingKey;

    @Value("${zhiyuan.rabbit.routing-key-note-updated}")
    private String noteUpdatedRoutingKey;

    @Value("${zhiyuan.rabbit.routing-key-note-deleted}")
    private String noteDeletedRoutingKey;

    @Value("${zhiyuan.rabbit.routing-key-book-import:course.book.import}")
    private String bookImportRoutingKey;

    @Bean
    public TopicExchange ragExchange() {
        return new TopicExchange(exchangeName, true, false);
    }

    @Bean
    public TopicExchange ragDlxExchange() {
        return new TopicExchange(dlxExchangeName, true, false);
    }

    @Bean
    public Queue ragSyncQueue() {
        return QueueBuilder.durable(queueName)
                .withArgument("x-dead-letter-exchange", dlxExchangeName)
                .withArgument("x-dead-letter-routing-key", "rag.sync.dlq")
                .build();
    }

    @Bean
    public Queue ragSyncDlq() {
        return QueueBuilder.durable(dlqName).build();
    }

    @Bean
    public Binding dlqBinding(Queue ragSyncDlq, TopicExchange ragDlxExchange) {
        return BindingBuilder.bind(ragSyncDlq).to(ragDlxExchange).with("rag.sync.dlq");
    }

    @Bean
    public Binding updatedBinding(Queue ragSyncQueue, TopicExchange ragExchange) {
        return BindingBuilder.bind(ragSyncQueue).to(ragExchange).with(updatedRoutingKey);
    }

    @Bean
    public Binding deletedBinding(Queue ragSyncQueue, TopicExchange ragExchange) {
        return BindingBuilder.bind(ragSyncQueue).to(ragExchange).with(deletedRoutingKey);
    }

    @Bean
    public Binding noteUpdatedBinding(Queue ragSyncQueue, TopicExchange ragExchange) {
        return BindingBuilder.bind(ragSyncQueue).to(ragExchange).with(noteUpdatedRoutingKey);
    }

    @Bean
    public Binding noteDeletedBinding(Queue ragSyncQueue, TopicExchange ragExchange) {
        return BindingBuilder.bind(ragSyncQueue).to(ragExchange).with(noteDeletedRoutingKey);
    }

    @Bean
    public Binding bookImportBinding(Queue ragSyncQueue, TopicExchange ragExchange) {
        return BindingBuilder.bind(ragSyncQueue).to(ragExchange).with(bookImportRoutingKey);
    }

    @Bean
    public MessageConverter jacksonMessageConverter() {
        return new Jackson2JsonMessageConverter();
    }
}
