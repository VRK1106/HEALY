FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
ARG SERVICE
COPY demo_app/common ./common
COPY demo_app/${SERVICE}/app.py ./app.py
COPY loadgen/loadgen.py ./loadgen.py
ENV PYTHONUNBUFFERED=1
HEALTHCHECK --interval=5s --timeout=3s --retries=3 CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:'+os.getenv('PORT','8000')+'/healthz',timeout=2)"
CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log"]
