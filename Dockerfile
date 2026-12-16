FROM mcr.microsoft.com/playwright/python:v1.64.1-noble
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 BRIDGE_DATA=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && install -d -o pwuser -g pwuser -m 0700 /data
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
ARG INSTALL_CHROME=0
RUN if [ "$INSTALL_CHROME" = "1" ]; then \
      apt-get update && \
      curl --http1.1 -fSL --retry 3 --retry-all-errors -o /tmp/google-chrome.deb \
        https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb && \
      apt-get install -y --no-install-recommends /tmp/google-chrome.deb && \
      install -d -m 0755 /etc/opt/chrome/policies/managed && \
      printf '%s\n' '{"DefaultNotificationsSetting":2,"DefaultPopupsSetting":2}' > /etc/opt/chrome/policies/managed/walter-windowless.json && \
      rm -f /tmp/google-chrome.deb && rm -rf /var/lib/apt/lists/*; \
    fi
COPY bridge.py browser.py host_browser.py voice_pilot.py admin.html admin.js review.html review.js walter-icon.png API.md test_bridge.py test_dashboard.py unify_chatgpt.py test_unified.py ./
COPY docs/art/Walter-mascot-character-sheet.png ./walter-signin.png
COPY --chown=pwuser:pwuser plugin-relay/worker/ /app/walter-relay/worker/
USER pwuser
RUN python -m unittest -q test_bridge test_unified && python test_dashboard.py
EXPOSE 8790
CMD ["xvfb-run","-a","python","bridge.py"]
