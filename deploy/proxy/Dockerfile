FROM caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0

# Apply available security updates and remove unused curl dependencies.
RUN apk upgrade --no-cache \
    && apk del curl \
    && ! command -v curl \
    && caddy version
