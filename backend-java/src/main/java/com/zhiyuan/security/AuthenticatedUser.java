package com.zhiyuan.security;

public record AuthenticatedUser(
        Long userId,
        String username,
        String displayName,
        String role
) {
    public boolean isAdmin() {
        return "ADMIN".equalsIgnoreCase(role);
    }
}
