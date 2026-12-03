FROM software-factory-worker:1
USER root
ARG GODOT_VERSION=4.4.1
RUN apt-get update && apt-get install -y --no-install-recommends curl unzip xvfb xauth libgl1-mesa-dri libx11-6 libxcursor1 libxinerama1 libxi6 libxrandr2 libgl1 libasound2 libfontconfig1 && rm -rf /var/lib/apt/lists/* && curl -fsSL "https://github.com/godotengine/godot/releases/download/${GODOT_VERSION}-stable/Godot_v${GODOT_VERSION}-stable_linux.x86_64.zip" -o /tmp/g.zip && unzip -p /tmp/g.zip > /usr/local/bin/godot && chmod 755 /usr/local/bin/godot && rm /tmp/g.zip
USER 65534:65534
