FROM python:3.12-slim
WORKDIR /app
COPY src/ src/
COPY policies/ policies/
USER 65532:65532
ENTRYPOINT ["python", "-B", "-m", "src"]
CMD ["demo"]
