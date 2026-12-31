# pc-runner: the ephemeral test container for the PC (DESIGN.md). Tools are NOT baked in — they come from the
# pctools/pctoolsbos volumes (read-only), so SDK bumps never rebuild this image over the PC's metered internet.
FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      git ca-certificates util-linux procps python3 curl tar xz-utils openssh-client \
      libicu72 tzdata \
    && rm -rf /var/lib/apt/lists/*
# Static docker CLI only (no engine): the runner talks to the mounted host socket to spawn/reap Testcontainers siblings.
# Any modern CLI works against Desktop's engine; this pin is arbitrary — bump it deliberately with the image rebuild.
ADD https://download.docker.com/linux/static/stable/x86_64/docker-29.9.0.tgz /tmp/cli.tgz
RUN tar -xzf /tmp/cli.tgz -C /usr/local/bin --strip-components=1 docker/docker && rm /tmp/cli.tgz
RUN git config --global --add safe.directory '*' \
    && mkdir -p /root/.config/pnpm && printf 'store-dir=/pnpm-store\n' > /root/.config/pnpm/rc
ENV CI=1 DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
# The Business OS tests load the system libvips, as the app's own image does. Its own layer, last, so that adding it re-downloads nothing else.
RUN apt-get update && apt-get install -y --no-install-recommends libvips42 && rm -rf /var/lib/apt/lists/*
# zooland tests: gpg (backup encryption) and `docker compose config` (tests/limits.test.mjs). Own layers, last, so nothing above re-downloads.
RUN apt-get update && apt-get install -y --no-install-recommends gnupg && rm -rf /var/lib/apt/lists/*
RUN mkdir -p /usr/local/lib/docker/cli-plugins && cd /usr/local/lib/docker/cli-plugins \
    && curl -fsSL -o docker-compose https://github.com/docker/compose/releases/download/v2.40.3/docker-compose-linux-x86_64 \
    && echo "dba9d98e1ba5bfe11d88c99b9bd32fc4a0624a30fafe68eea34d61a3e42fd372  docker-compose" | sha256sum -c - && chmod +x docker-compose

# pnpm >= 12 ignores ~/.config/pnpm/rc and reads ~/.config/pnpm/config.yaml; without this the runner's pnpm installs into
# container scratch and re-downloads every dependency set on metered internet. Last layer on purpose: adding it re-downloads nothing.
RUN mkdir -p /root/.config/pnpm && printf 'storeDir: /pnpm-store\n' > /root/.config/pnpm/config.yaml
