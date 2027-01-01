# syntax=docker/dockerfile:1

ARG HUS_IMAGE=ghcr.io/bryggers/hus:0.28.2
ARG BUILD_FROM=ghcr.io/home-assistant/base:3.24

FROM ${HUS_IMAGE} AS hus

FROM ${BUILD_FROM}

ARG BUILD_ARCH=amd64
ARG BUILD_VERSION=0.28.2.1

# No TZ: The Supervisor sets the time zone of Home Assistant, and without it Hus asks
# Home Assistant.
ENV NODE_ENV=production

# icu-data-full: Without it, Node only knows English and writes every date the
# American way.
# hadolint ignore=DL3018
RUN apk add --no-cache \
        icu-data-full \
        nodejs-current \
        postgresql18 \
        postgresql18-client \
        su-exec \
        tzdata \
    && addgroup -g 1001 hus \
    && adduser -D -u 1001 -G hus hus \
    && mkdir -p /app /run/postgresql /usr/share/hus/custom_components \
    && chown hus:hus /app \
    && chown postgres:postgres /run/postgresql

WORKDIR /app

COPY --from=hus --chown=hus:hus /app/package.json ./package.json
# The fourth number is an update of the Home Assistant app alone.
RUN node <<'JS'
const expected = process.env.BUILD_VERSION.split(".").slice(0, 3).join(".");
const { version } = require("./package.json");
if (version !== expected) {
    throw new Error(`Expected Hus ${expected}, found ${version}. Check HUS_IMAGE.`);
}
JS

COPY --from=hus --chown=hus:hus /app/build ./build
COPY --from=hus --chown=hus:hus /app/node_modules ./node_modules
COPY --from=hus --chown=hus:hus /app/drizzle ./drizzle
COPY --from=hus --chown=hus:hus /app/src/lib/server/db/migrate.ts ./src/lib/server/db/migrate.ts

# The licenses of everything that is bundled in Hus, and of this app
COPY --from=hus --chown=hus:hus /app/lizenzen ./lizenzen
COPY LICENSE /usr/share/hus/LICENSE

# Bundle the Home Assistant custom integration from this repository for optional installation.
COPY custom_components/hus /usr/share/hus/custom_components/hus

# Install s6-overlay services and helper scripts.
COPY hus/rootfs /

RUN chmod 0755 \
        /usr/local/bin/hus-backup-pre \
        /usr/local/bin/hus-backup-post \
        /usr/local/bin/hus-install-integration \
        /usr/local/bin/hus-ensure-api-key.mjs \
        /etc/s6-overlay/scripts/init-hus.sh \
        /etc/s6-overlay/scripts/init-database.sh \
        /etc/s6-overlay/scripts/discovery.sh \
        /etc/s6-overlay/s6-rc.d/postgres/run \
        /etc/s6-overlay/s6-rc.d/postgres/finish \
        /etc/s6-overlay/s6-rc.d/supervisor/run \
        /etc/s6-overlay/s6-rc.d/hus/run \
        /etc/s6-overlay/s6-rc.d/hus/finish

EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10m --retries=3 \
    CMD ["curl", "--fail", "--silent", "--output", "/dev/null", "http://127.0.0.1:3000/gesundheit"]

LABEL \
    io.hass.name="Hus" \
    io.hass.description="Your home as a floor plan, with lights, covers, doors, and power, through Home Assistant" \
    io.hass.arch="${BUILD_ARCH}" \
    io.hass.type="addon" \
    io.hass.version="${BUILD_VERSION}" \
    org.opencontainers.image.title="Hus Home Assistant App" \
    org.opencontainers.image.description="Your home as a floor plan, with lights, covers, doors, and power, through Home Assistant" \
    org.opencontainers.image.source="https://github.com/bryggers/hus-homeassistant" \
    org.opencontainers.image.licenses="AGPL-3.0-or-later" \
    org.opencontainers.image.version="${BUILD_VERSION}"
