package com.zhiyuan;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

@SpringBootApplication
@EnableScheduling
public class ZhiyuanApplication {
    public static void main(String[] args) {
        SpringApplication.run(ZhiyuanApplication.class, args);
    }
}
