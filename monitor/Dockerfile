FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

RUN groupadd --system appgroup && \
    useradd --system --gid appgroup appuser

COPY main.py config.py health_monitor.py \
     failure_detector.py alert_model.py \
     alert_types.py docker_monitor.py \
     docker_models.py crash_detector.py \
     restart_detector.py oom_detector.py \
     gpu_detector.py metrics_monitor.py \
     stall_detector.py failure_correlator.py \
     delivery_config.py alert_delivery.py delivery_control.py smtp_channel.py ./

USER appuser

CMD ["python", "main.py"]