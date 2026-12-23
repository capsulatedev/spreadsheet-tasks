# The spreadsheet taskset outside Capsulate: a plain Ubuntu 22.04 desktop (the release the Capsulate Linux desktop
# runs), LibreOffice Calc from Ubuntu's archive, Xvfb, a window manager and a VNC server. One container is one task
# run: start it, start a task, let an agent work through VNC (or xdotool), then run the verifier.
#
#   docker build --target desktop -t spreadsheet-tasks .             (in this folder)
#   docker run -d --name t1 -p 127.0.0.1:5900:5900 spreadsheet-tasks
#   docker exec t1 start-task demo-margin-percent   # resets Documents, opens Calc, prints the instruction
#   ... the agent works on display :1, VNC on port 5900 ...
#   docker exec t1 verify demo-margin-percent       # JSON result; exit 0 passed, 1 failed, 2 could not run
#
# The verifiers live in /opt/tasks, readable by root only: the desktop user (the agent's side) cannot read them.
#
# Stages: `desktop` (the plain image above), `test` (the same plus the reference solutions and the tests, what CI runs)
# and `hud`, the last and so the default, which HUD's `hud deploy` builds: the desktop plus a HUD environment server.

FROM ubuntu:22.04 AS desktop

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    TZ=UTC \
    DISPLAY=:1 \
    SCREEN=1280x800x24

# LibreOffice is installed unmodified from Ubuntu's archive (MPL 2.0 with LGPL parts; licence texts under
# /usr/share/doc/libreoffice*). No Microsoft core fonts: Liberation and DejaVu cover the workbook. Writer is there for
# tasks that read or write a Writer document (the same packages as the Capsulate desktop).
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libreoffice-calc libreoffice-writer libreoffice-gtk3 libreoffice-style-breeze \
      xvfb x11vnc openbox xdotool wmctrl x11-utils dbus-x11 at-spi2-core \
      fonts-liberation2 fonts-dejavu-core \
      python3 ca-certificates procps \
 && rm -rf /var/lib/apt/lists/*

# The same first-start settings as the Capsulate desktop image (tools/desktop-look/desktop-v2.sh): no tip of the day,
# no what's-new bar, no keep-format question when a file is saved as .xlsx.
COPY docker/capsulate.xcd /usr/lib/libreoffice/share/registry/capsulate.xcd

RUN useradd --create-home --shell /bin/bash capsulate \
 && install -d -o capsulate -g capsulate /home/capsulate/Documents

COPY --chmod=0755 docker/start-desktop docker/start-task docker/verify docker/macro-watch /usr/local/bin/
COPY --chmod=0700 calcverify /opt/tasks/calcverify
RUN chmod -R go-rwx /opt/tasks && python3 -m compileall -q /opt/tasks/calcverify \
 && cd /opt/tasks && python3 -m calcverify --list > /dev/null

EXPOSE 5900
CMD ["start-desktop"]

# ---- the image CI tests in: the same desktop plus the reference solutions and the tests ----
FROM desktop AS test
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3-uno python3-pytest \
 && rm -rf /var/lib/apt/lists/*
COPY . /src
WORKDIR /src
CMD ["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]

# ---- the HUD environment: hud 0.6.27 serves hud/env.py on port 8765 (HUD's default), the desktop as `rfb` ----
FROM desktop AS hud
# HUD needs Python 3.11 or 3.12; Ubuntu 22.04 has 3.10, so uv brings its own 3.12 for the server alone.
# Behind a TLS-inspecting proxy, pass its CA bundle as an optional build secret:
#   docker build --secret id=extra_ca,src=/path/to/ca-bundle.crt .
# It is used for these downloads only and never lands in a layer.
WORKDIR /opt/hud
ENV UV_PYTHON_INSTALL_DIR=/opt/hud/python
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -s /run/secrets/extra_ca ]; then \
      export SSL_CERT_FILE=/run/secrets/extra_ca PIP_CERT=/run/secrets/extra_ca UV_NATIVE_TLS=0; \
    fi \
 && apt-get update \
 && apt-get install -y --no-install-recommends python3-pip \
 && rm -rf /var/lib/apt/lists/* \
 && pip3 install --no-cache-dir uv==0.14.0 \
 && uv venv --python 3.12 .venv \
 && uv pip install --python .venv/bin/python --no-cache "hud==0.6.27" \
 && pip3 uninstall -y uv
COPY hud/env.py hud/tasks.py ./
RUN .venv/bin/python -c "import env; assert len(env.env.tasks) >= 2, env.env.tasks"
EXPOSE 8765
CMD [".venv/bin/hud", "serve", "env.py", "--host", "0.0.0.0", "--port", "8765"]
