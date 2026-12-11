FROM iaso-audit-forgekit:fixture
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git tar xz-utils python3-pytest && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL https://hermes-agent.nousresearch.com/install.sh -o /tmp/hermes-install.sh && sha256sum /tmp/hermes-install.sh && bash /tmp/hermes-install.sh --non-interactive --skip-browser --skip-computer-use && rm /tmp/hermes-install.sh
ENV PATH=/root/.local/bin:/opt/iaso/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN hermes --version
