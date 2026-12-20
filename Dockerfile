FROM python:3.12-slim
WORKDIR /opt/sentinel
RUN useradd -u 10001 -m sentinel && mkdir /data && chown sentinel /data
COPY *.py ./
COPY static/ static/
USER sentinel
VOLUME /data
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=3)"
CMD ["python","app.py","--host","0.0.0.0","--db","/data/sentinel.sqlite3"]
