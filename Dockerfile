# one image for the simulator, the chat agents and the setup. docker-compose.yml says which one a container runs
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY simulator/requirements.txt simulator/requirements.txt
COPY chat_agents/requirements.txt chat_agents/requirements.txt
RUN pip install --no-cache-dir -r simulator/requirements.txt -r chat_agents/requirements.txt
RUN useradd --create-home app
COPY --chown=app simulator simulator
COPY --chown=app chat_agents chat_agents
RUN mkdir -p chat_agents/dashboards && chown app simulator chat_agents chat_agents/catalog chat_agents/dashboards
USER app
