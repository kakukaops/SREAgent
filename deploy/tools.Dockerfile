FROM python:3.12.9-slim
COPY kubectl /usr/local/bin/kubectl
COPY modules /opt/sreagent/modules
WORKDIR /opt/sreagent
ENTRYPOINT ["python", "-m", "modules.assistant.src.tools"]
