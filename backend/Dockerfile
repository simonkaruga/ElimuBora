FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
RUN useradd --system --no-create-home app
USER app
ARG RELEASE=""
ENV ELIMU_RELEASE=$RELEASE
EXPOSE 8000
# The API is only reachable through nginx, so its forwarded headers can be trusted.
# WEB_CONCURRENCY sets the number of processes. nginx writes the access log, without query strings.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", \
     "--no-access-log"]
