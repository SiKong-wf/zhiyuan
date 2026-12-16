package com.zhiyuan.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

public final class AuthDtos {
    private AuthDtos() {}

    public record LoginRequest(
            @NotBlank(message = "用户名不能为空")
            @Size(min = 2, max = 64, message = "用户名长度需在 2~64 字符之间")
            String username,

            @NotBlank(message = "密码不能为空")
            @Size(min = 6, max = 64, message = "密码长度需在 6~64 字符之间")
            String password
    ) {}

    public record RegisterRequest(
            @NotBlank(message = "用户名不能为空")
            @Size(min = 3, max = 32, message = "用户名长度需在 3~32 字符之间")
            @Pattern(regexp = "^[a-zA-Z0-9_-]+$", message = "用户名仅支持字母、数字、下划线和连字符")
            String username,

            @NotBlank(message = "密码不能为空")
            @Size(min = 6, max = 64, message = "密码长度需在 6~64 字符之间")
            String password,

            @Size(max = 32, message = "昵称不能超过 32 个字符")
            String displayName
    ) {}

    public record RefreshRequest(
            @NotBlank(message = "refreshToken 不能为空")
            String refreshToken
    ) {}

    public record LogoutRequest(
            String refreshToken
    ) {}
}
