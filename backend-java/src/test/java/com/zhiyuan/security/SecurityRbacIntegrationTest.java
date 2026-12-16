package com.zhiyuan.security;

import com.zhiyuan.config.TraceIdFilter;
import com.zhiyuan.controller.AdminLessonController;
import com.zhiyuan.controller.CourseController;
import com.zhiyuan.controller.ProgressController;
import com.zhiyuan.exception.GlobalExceptionHandler;
import com.zhiyuan.service.CourseService;
import com.zhiyuan.service.ProgressHeartbeatService;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.context.annotation.Import;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.MockMvc;

import java.util.List;
import java.util.Map;

import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@WebMvcTest(controllers = {CourseController.class, AdminLessonController.class, ProgressController.class})
@Import({SecurityConfig.class, JwtTokenProvider.class, JwtAuthenticationFilter.class, TraceIdFilter.class, GlobalExceptionHandler.class})
@TestPropertySource(properties = {
        "zhiyuan.security.jwt-secret=test-security-rbac-jwt-secret-key-minimum-32-bytes!!"
})
class SecurityRbacIntegrationTest {

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private JwtTokenProvider jwtTokenProvider;

    @MockBean
    private StringRedisTemplate redisTemplate;

    @MockBean
    private CourseService courseService;

    @MockBean
    private ProgressHeartbeatService progressHeartbeatService;

    @Test
    void unauthenticatedAndSpoofedXUserId_returns401AndTraceId() throws Exception {
        mockMvc.perform(get("/api/courses")
                        .header("X-User-Id", "1004")
                        .header("X-Trace-Id", "trace_abc12345"))
                .andExpect(status().isUnauthorized())
                .andExpect(header().string("X-Trace-Id", "trace_abc12345"))
                .andExpect(jsonPath("$.code").value("UNAUTHORIZED"));

        verifyNoInteractions(courseService);
    }

    @Test
    void learnerJwt_canAccessCourses_andIgnoresSpoofedXUserId() throws Exception {
        String userToken = jwtTokenProvider.createAccessToken(new AuthenticatedUser(1001L, "xiaoming", "小明", "USER"));
        when(redisTemplate.hasKey(anyString())).thenReturn(false);
        when(courseService.listCoursesForUser(1001L)).thenReturn(List.of(Map.of("id", 1L, "title", "Redis 实战")));

        mockMvc.perform(get("/api/courses")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + userToken)
                        .header("X-User-Id", "1004"))
                .andExpect(status().isOk())
                .andExpect(header().exists("X-Trace-Id"))
                .andExpect(jsonPath("$[0].title").value("Redis 实战"));

        verify(courseService).listCoursesForUser(1001L);
        verify(courseService, never()).listCoursesForUser(1004L);
    }

    @Test
    void learnerJwt_forbiddenOnAdminEndpointsAndBenchmark() throws Exception {
        String userToken = jwtTokenProvider.createAccessToken(new AuthenticatedUser(1001L, "xiaoming", "小明", "USER"));
        when(redisTemplate.hasKey(anyString())).thenReturn(false);

        mockMvc.perform(get("/api/admin/courses")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + userToken))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));

        mockMvc.perform(post("/api/progress/benchmark")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + userToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{}"))
                .andExpect(status().isForbidden());
    }

    @Test
    void adminJwt_allowedOnAdminEndpoints_andDtoValidationReturns422() throws Exception {
        String adminToken = jwtTokenProvider.createAccessToken(new AuthenticatedUser(1004L, "admin", "管理员", "ADMIN"));
        when(redisTemplate.hasKey(anyString())).thenReturn(false);
        when(courseService.listAllCoursesForAdmin()).thenReturn(List.of(Map.of("id", 1L, "title", "Redis 实战")));

        mockMvc.perform(get("/api/admin/courses")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + adminToken))
                .andExpect(status().isOk());

        // Blank title + negative price triggers @Valid -> 422 VALIDATION_ERROR
        mockMvc.perform(post("/api/admin/courses")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + adminToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"\",\"isFree\":false,\"priceCents\":-50}"))
                .andExpect(status().isUnprocessableEntity())
                .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"))
                .andExpect(jsonPath("$.fieldErrors.title").exists())
                .andExpect(jsonPath("$.fieldErrors.priceCents").exists());
    }

    @Test
    void blacklistedJwt_rejectedWith401() throws Exception {
        String userToken = jwtTokenProvider.createAccessToken(new AuthenticatedUser(1001L, "xiaoming", "小明", "USER"));
        when(redisTemplate.hasKey(anyString())).thenReturn(true);

        mockMvc.perform(get("/api/courses")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + userToken))
                .andExpect(status().isUnauthorized());
    }
}
