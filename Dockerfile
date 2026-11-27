# 魔搭创空间 Docker 版：构建阶段编译 C 核心，运行阶段只带 .so 与 Python，无需 GCC。
# 基础镜像使用魔搭国内镜像仓库，避免从 Docker Hub 拉取超时。
FROM modelscope-registry.cn-beijing.cr.aliyuncs.com/modelscope-repo/python:3.10 AS builder
# 兼容 Debian / Alpine / RHEL 系基础镜像，避免 apt-get 不存在导致构建失败
RUN set -eux; \
    if command -v apt-get >/dev/null 2>&1; then \
        apt-get update; \
        apt-get install -y --no-install-recommends gcc libc6-dev; \
        rm -rf /var/lib/apt/lists/*; \
    elif command -v apk >/dev/null 2>&1; then \
        apk add --no-cache gcc musl-dev; \
    elif command -v dnf >/dev/null 2>&1; then \
        dnf install -y gcc glibc-devel; \
    elif command -v yum >/dev/null 2>&1; then \
        yum install -y gcc glibc-devel; \
    else \
        echo "未找到可用的包管理器，无法安装 gcc" >&2; exit 1; \
    fi; \
    gcc --version
WORKDIR /build
COPY src/ /build/src/
RUN gcc -std=c11 -Wall -Wextra -O2 -fPIC -shared /build/src/05_*.c \
        -o /build/tree_graph_core.so

FROM modelscope-registry.cn-beijing.cr.aliyuncs.com/modelscope-repo/python:3.10
WORKDIR /home/user/app
# 魔搭要求服务监听 0.0.0.0:7860；程序端口读取顺序为 PORT -> APP_PORT -> 8000
ENV PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=7860 \
    APP_PORT=7860 \
    TREE_CORE_LIBRARY=/home/user/app/tree_graph_core.so

COPY src/web_app.py src/index.html /home/user/app/src/
COPY --from=builder /build/tree_graph_core.so /home/user/app/tree_graph_core.so

EXPOSE 7860
CMD ["python", "-u", "src/web_app.py"]
