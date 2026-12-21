package com.project.Chok;

import com.project.Chok.service.AnalysisScheduler;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.WebApplicationType;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.scheduling.annotation.EnableScheduling;

import javax.sql.DataSource;
import java.sql.Connection;
import java.sql.ResultSet;
import java.util.Arrays;

@SpringBootApplication
@EnableScheduling
public class ChokApplication {
    public static void main(String[] args) {
        // --run-once: 웹 서버 없이 수집+분석 한 번 하고 종료 (Windows 작업 스케줄러가 하루 두 번 실행)
        if (Arrays.asList(args).contains("--run-once")) {
            // 명령행 인자로 넘겨야 application.properties 값을 이긴다 (.properties() 기본값은 진다)
            // scheduler.enabled=false: 같은 JVM의 @Scheduled runDaily가 겹쳐 돌지 않게 (runNow는 이 값을 안 본다)
            String[] runArgs = Arrays.copyOf(args, args.length + 2);
            runArgs[args.length] = "--chok.scheduler.catch-up-on-startup=false";
            runArgs[args.length + 1] = "--chok.scheduler.enabled=false";
            int exitCode = 1;
            try {
                ConfigurableApplicationContext ctx = new SpringApplicationBuilder(ChokApplication.class)
                        .web(WebApplicationType.NONE)
                        .run(runArgs);
                // 노트북도 같은 DB(Tailscale)로 수집할 수 있어서 DB 잠금으로 동시에 한 곳만 돌린다.
                // 연결을 닫으면(프로세스 종료 포함) MySQL이 잠금을 푼다. 3 = 다른 곳에서 수집 중이라 건너뜀
                int code;
                try (Connection lock = ctx.getBean(DataSource.class).getConnection();
                     ResultSet rs = lock.createStatement().executeQuery("SELECT GET_LOCK('chok-run-once', 0)")) {
                    boolean got = rs.next() && rs.getInt(1) == 1;
                    if (!got) System.err.println("다른 PC가 수집 중 - 이번 실행은 건너뜀");
                    code = !got ? 3 : ctx.getBean(AnalysisScheduler.class).runNow() ? 0 : 1;
                }
                exitCode = SpringApplication.exit(ctx, () -> code);
            } catch (Throwable t) {
                t.printStackTrace(); // Error까지 잡아 무인 실행이 멈추거나 0으로 끝나지 않게
            } finally {
                System.exit(exitCode);
            }
        }
        SpringApplication.run(ChokApplication.class, args);
    }
}
