FROM python:3.12-slim
WORKDIR /app
COPY snapshot.py .
ENTRYPOINT ["python", "snapshot.py"]
CMD ["demo"]
