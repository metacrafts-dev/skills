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
