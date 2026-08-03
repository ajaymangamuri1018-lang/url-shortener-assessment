FROM python:3.12-slim

WORKDIR /app
COPY . /app
RUN useradd --create-home appuser \
    && mkdir -p /app/data /app/artifacts \
    && chown -R appuser:appuser /app/data /app/artifacts

USER appuser
ENV APP_HOST=0.0.0.0 APP_PORT=8080 BASE_URL=http://localhost:8080 DATABASE_PATH=/app/data/url_shortener.db
EXPOSE 8080
CMD ["python3", "-m", "app.main"]

