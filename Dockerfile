# ---- Build stage: Gradle로 bootJar 빌드 ----
FROM gradle:8.11-jdk17 AS build
WORKDIR /app
COPY . .
RUN gradle bootJar --no-daemon -x test

# ---- Runtime stage: JRE + Python(venv) 동시 포함 ----
# DataCollectionService/ModelTrainingService가 ProcessBuilder로
# python-collector/.venv 안의 python을 직접 실행하므로, 같은 컨테이너에
# 두 런타임을 함께 둔다 (PythonEnvironment.pythonExecutable()가 Linux 기준
# ".venv/bin/python" 경로를 계산함).
FROM eclipse-temurin:17-jre-jammy
WORKDIR /app

# 스케줄(08:30·18:30)과 "오늘" 계산이 KST 기준이라 컨테이너 시간대를 맞춘다 (기본 UTC면 9시간 어긋남)
ENV TZ=Asia/Seoul
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv python3-pip tzdata \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

COPY python-collector/ ./python-collector/
RUN python3 -m venv python-collector/.venv \
    && python-collector/.venv/bin/pip install --no-cache-dir -r python-collector/requirements.txt

COPY --from=build /app/build/libs/*.jar app.jar

EXPOSE 8080
# 힙을 고정값 대신 컨테이너가 볼 수 있는 메모리 비율로 잡는다 - PC 메모리가 작으면 작게, 크면 크게.
# 웹 컨테이너와 예약 실행(run-once) 컨테이너가 같은 VM에서 동시에 뜰 수 있어 상한은 35%.
# G1PeriodicGCInterval: 한가할 때 30초마다 GC해서 안 쓰는 힙을 OS에 돌려준다(분석 끝난 뒤 메모리를 계속 쥐고 있지 않게).
# 바꾸려면 compose의 environment에 JAVA_TOOL_OPTIONS를 적으면 이 값을 덮어쓴다.
ENV JAVA_TOOL_OPTIONS="-XX:+UseG1GC -XX:InitialRAMPercentage=2 -XX:MaxRAMPercentage=35 -XX:G1PeriodicGCInterval=30000"
ENTRYPOINT ["java", "-jar", "app.jar"]
