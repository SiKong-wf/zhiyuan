package com.zhiyuan.config;

import org.springframework.context.annotation.Configuration;

/**
 * CORS policy is centrally configured via SecurityConfig#corsConfigurationSource
 * so Spring Security handles preflight OPTIONS and credentialed origins consistently.
 */
@Configuration
public class CorsConfig {
}
