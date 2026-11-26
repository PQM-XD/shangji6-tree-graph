# 多阶段构建：编译 C 核心后只保留运行所需文件，线上主机不需要 GCC。
FROM python:3.12-slim AS builder
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY src/ /build/src/
RUN gcc -std=c11 -Wall -Wextra -O2 -fPIC -shared /build/src/05_*.c \
        -o /build/tree_graph_core.so

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    APP_PORT=8000 \
    TREE_CORE_LIBRARY=/app/tree_graph_core.so

COPY src/web_app.py src/index.html /app/src/
COPY --from=builder /build/tree_graph_core.so /app/tree_graph_core.so

RUN useradd --create-home appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000
CMD ["python", "-u", "src/web_app.py"]
