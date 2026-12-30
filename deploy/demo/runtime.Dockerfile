FROM python:3.12.9-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY kubectl /usr/local/bin/kubectl
COPY modules /app/modules
COPY bootstrap.py offline_model.py verify.py start.py /app/
