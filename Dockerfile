# LearningRouter 本地仪表盘一键部署：docker compose up --build 后打开 http://127.0.0.1:8000/
# 注意：Web 服务无登录鉴权，只绑本机端口，不要直接暴露公网。
FROM python:3.12-slim
WORKDIR /app
COPY learn_signal_hub ./learn_signal_hub
COPY sample_data ./sample_data
COPY config.example.json pyproject.toml README.md ./
RUN mkdir -p data output && useradd --create-home app && chown -R app /app
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/stats', timeout=4)" || exit 1
CMD ["python3", "-m", "learn_signal_hub.cli", "serve", "--host", "0.0.0.0", "--port", "8000"]
