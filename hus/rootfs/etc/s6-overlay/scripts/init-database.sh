#!/command/with-contenv bashio
# Waits for PostgreSQL, ensures role/database, restores backup dump if present,
# runs Hus Drizzle migrations, and ensures the Supervisor discovery API key exists.
set -euo pipefail

# shellcheck source=/dev/null
source /usr/local/lib/hus/common.sh
hus_set_log_level

PGDATA="/data/postgres"
BACKUP_DIR="/data/backup"
DUMP_FILE="${BACKUP_DIR}/hus.dump"
just_restored=0

bashio::log.info "Waiting for PostgreSQL 18 to accept connections..."
ready=0
# After a power failure this takes minutes on a slow SD card
for _ in $(seq 1 600); do
    # The finish script of PostgreSQL leaves this. The container only halts once we are done here
    if [[ -e /run/postgres-exited ]]; then
        bashio::log.fatal "PostgreSQL 18 does not start. The lines above say why."
        exit 1
    fi
    if su-exec postgres pg_isready -q -h /run/postgresql -U postgres; then
        ready=1
        break
    fi
    sleep 1
done

if [[ "${ready}" -ne 1 ]]; then
    bashio::log.fatal "PostgreSQL 18 did not become ready within 10 minutes."
    exit 1
fi

db_password="$(tr -d '\r\n' < /data/secrets/db_password)"

# Ensure the hus role exists with the password stored in /data/secrets/db_password.
su-exec postgres psql -v ON_ERROR_STOP=1 -h /run/postgresql -U postgres -d postgres \
    --set=pw="${db_password}" <<'SQL'
SELECT CASE
    WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hus')
    THEN format('ALTER ROLE hus WITH LOGIN PASSWORD %L', :'pw')
    ELSE format('CREATE ROLE hus WITH LOGIN PASSWORD %L', :'pw')
END
\gexec
SQL

# Ensure the hus database exists and is owned by hus.
su-exec postgres psql -v ON_ERROR_STOP=1 -h /run/postgresql -U postgres -d postgres <<'SQL'
SELECT 'CREATE DATABASE hus OWNER hus'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'hus')
\gexec
ALTER DATABASE hus OWNER TO hus;
SQL

# Restoring a backup must not let a lost phone back in.
end_sessions() {
    su-exec postgres psql --single-transaction -v ON_ERROR_STOP=1 -h /run/postgresql -U postgres -d hus -f - <<'SQL'
DELETE FROM sitzung;
DELETE FROM einladung WHERE eingeloest_am IS NULL;
DELETE FROM passwort_link WHERE eingeloest_am IS NULL;
SQL
}

if [[ -s "${DUMP_FILE}" ]]; then
    bashio::log.notice "Restoring Hus database from ${DUMP_FILE}..."
    # A dump somebody copied here by hand may belong to root
    chown postgres:postgres "${DUMP_FILE}"
    if ! su-exec postgres pg_restore \
        --single-transaction \
        --clean \
        --if-exists \
        --no-owner \
        --no-privileges \
        --role=hus \
        -h /run/postgresql \
        -U postgres \
        -d hus \
        "${DUMP_FILE}" ||
        ! end_sessions
    then
        bashio::log.fatal "The backup could not be loaded. The database that came with it is kept in ${PGDATA}.pre-restore, and the next start tries again. If that keeps failing, restore another backup of this app."
        exit 1
    fi
    mv -f "${BACKUP_DIR}/restoring" "${BACKUP_DIR}/restored"
    rm -f "${DUMP_FILE}" "${DUMP_FILE}.time"
    just_restored=1
    bashio::log.notice "Hus database restore completed successfully."
elif [[ -e "${BACKUP_DIR}/hus-managed" && ! -e "${BACKUP_DIR}/hus-local" ]]; then
    # A stopped app has no backup hook. Supervisor replaces /data and excludes hus-local.
    if ! end_sessions; then
        bashio::log.fatal "Could not end sessions after restoring a cold backup. Check the database error above and restart the app to retry."
        exit 1
    fi
    bashio::log.notice "Restored cold backup. Ended sessions and revoked open invitations and password links."
fi

# On first start or upgrade neither marker exists. Persist the excluded one first:
# a power cut between writes must never look like a restore.
if [[ ! -e "${BACKUP_DIR}/hus-local" ]]; then
    touch "${BACKUP_DIR}/hus-local"
    sync
fi
if [[ ! -e "${BACKUP_DIR}/hus-managed" ]]; then
    touch "${BACKUP_DIR}/hus-managed"
    sync
fi

DATABASE_URL="$(hus_database_url)"
export DATABASE_URL

bashio::log.info "Running Hus database migrations..."
(
    cd /app
    su-exec hus node --experimental-strip-types /app/src/lib/server/db/migrate.ts
)

bashio::log.info "Ensuring Home Assistant discovery API key..."
node /usr/local/bin/hus-ensure-api-key.mjs

# The restored database has now survived a restart: The one from before can go.
if [[ -e "${BACKUP_DIR}/restored" ]] && [[ "${just_restored}" -eq 0 ]]; then
    rm -rf "${PGDATA}.pre-restore"
    rm -f "${BACKUP_DIR}/restored"
fi
