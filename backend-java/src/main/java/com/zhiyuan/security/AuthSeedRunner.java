package com.zhiyuan.security;

import com.zhiyuan.entity.User;
import com.zhiyuan.repository.UserRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * Ensures seeded accounts (xiaoming/guest/xiaohong/admin) have valid BCrypt hashes
 * on first boot after the v3.4 auth migration. Never overwrites existing passwords.
 */
@Component
public class AuthSeedRunner implements ApplicationRunner {
    private static final Logger log = LoggerFactory.getLogger(AuthSeedRunner.class);

    private static final Map<String, String> DEFAULT_SEED_PASSWORDS = Map.of(
            "xiaoming", "zhiyuan123",
            "guest", "zhiyuan123",
            "xiaohong", "zhiyuan123",
            "admin", "admin123"
    );

    private final UserRepository userRepository;
    private final PasswordEncoder passwordEncoder;

    public AuthSeedRunner(UserRepository userRepository, PasswordEncoder passwordEncoder) {
        this.userRepository = userRepository;
        this.passwordEncoder = passwordEncoder;
    }

    @Override
    public void run(ApplicationArguments args) {
        for (Map.Entry<String, String> entry : DEFAULT_SEED_PASSWORDS.entrySet()) {
            userRepository.findByUsername(entry.getKey()).ifPresent(user -> {
                if (user.getPasswordHash() == null || user.getPasswordHash().isBlank()) {
                    user.setPasswordHash(passwordEncoder.encode(entry.getValue()));
                    userRepository.save(user);
                    log.info("Initialized BCrypt password hash for seeded account '{}'", user.getUsername());
                }
            });
        }
    }
}
