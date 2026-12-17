FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN groupadd --gid 10001 audacity && useradd --uid 10001 --gid 10001 --no-create-home audacity
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py engine.py intelligence.py research.py analytics.py hosted.py validation.py suite.py world_study.py ./
RUN python -m py_compile app.py engine.py intelligence.py research.py && python -c "from research import index_backtest; assert index_backtest([])['count']==0; assert index_backtest([])['return_pct'] is None"
COPY test_upstox_adapter.py ./test_upstox_adapter.py
COPY test_risk_v5.py ./test_risk_v5.py
COPY test_analytics.py ./test_analytics.py
COPY test_hosted.py ./test_hosted.py
COPY test_validation.py ./test_validation.py
COPY test_suite.py ./test_suite.py
COPY test_world_study.py ./test_world_study.py
RUN python -m py_compile hosted.py analytics.py validation.py suite.py world_study.py && python -m unittest -v test_upstox_adapter test_risk_v5 test_analytics test_hosted test_validation test_suite test_world_study
COPY static ./static
COPY docker-start.sh /usr/local/bin/audacity-start
RUN chmod 755 /usr/local/bin/audacity-start
ENTRYPOINT ["/usr/local/bin/audacity-start"]
