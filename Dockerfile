FROM python:3.12-slim
WORKDIR /app
COPY server.py store.py recur.py ./
COPY static ./static
ENV KANBAN_HOST=0.0.0.0 KANBAN_DB=/data/kanban.db
VOLUME /data
EXPOSE 8766
CMD ["python3", "server.py"]
