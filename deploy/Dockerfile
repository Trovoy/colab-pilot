FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY backend/requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
RUN mkdir /data && chown 10001:10001 /data
COPY backend/*.py ./
COPY backend/migrations/ ./migrations/
USER 10001:10001
CMD ["python","-m","uvicorn","main:create_app","--factory","--host","0.0.0.0","--port","8000","--no-access-log"]
