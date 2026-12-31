FROM python:3.12-slim
WORKDIR /app
COPY app.py backup.py index.html manifest.json sw.js icon.svg icon-192.png icon-512.png ./
RUN mkdir /data && chown -R 10001:10001 /data /app
USER 10001
ENV NAMAZI_HOST=0.0.0.0 NAMAZI_DB=/data/namazi.db PORT=8080
EXPOSE 8080
CMD ["python","app.py"]
