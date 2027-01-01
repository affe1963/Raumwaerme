FROM python:3.13-alpine
WORKDIR /app
RUN pip install --no-cache-dir websockets==16.0
COPY resources.py core.py web.py /app/
CMD ["python", "-u", "/app/web.py"]
