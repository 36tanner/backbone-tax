# syntax=docker/dockerfile:1
# Headless agent runner for Backbone: Claude Code (and optionally Grok Build) in a sandboxed container.
FROM node:22-slim
ARG INSTALL_GROK=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates curl python3 make openssh-client \
    && rm -rf /var/lib/apt/lists/*
RUN npm install -g @anthropic-ai/claude-code && npm cache clean --force
# The node user owns its home (CLI logins and settings persist in a volume) and the work tree.
RUN mkdir -p /work /config && chown node:node /work /config
USER node
ENV HOME=/home/node PATH=/home/node/.local/bin:/home/node/.grok/bin:$PATH
RUN if [ "$INSTALL_GROK" = "1" ]; then \
      curl -fsSL https://x.ai/cli/unified/install.sh | bash || echo "Grok CLI install failed; Claude Code still works"; \
    fi
COPY --chown=node:node runner.py /opt/runner/runner.py
WORKDIR /work
EXPOSE 8100
HEALTHCHECK --interval=30s --timeout=5s CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/healthz', timeout=4)"]
CMD ["python3", "-u", "/opt/runner/runner.py"]
