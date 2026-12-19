#!/usr/bin/env bash
# One file with everything that cannot be made again: the database and the uploaded files.
#
#   docker compose run --rm backup
#
# docmind may be running. While the files are copied, nobody can add or delete a document, so the
# database and the files are of the same moment; that takes seconds to minutes, and asking
# questions goes on. It runs in the database's image, see docker-compose.yml.
#
# Not in the file: .env with the keys, the models, and who is logged in, which is stored in clear
# text (DECISIONS D-016): whoever finds an old backup cannot use anybody's login.
set -euo pipefail

FORMAT=1
work=/tmp/docmind-backup

ask() { psql -X -q -A -t -v ON_ERROR_STOP=1 -c "$1"; }

# --- Called by the other half below, with the documents locked ------------------------------------

if [ "${1:-}" = "--locked" ]; then
  pg_dump --format=custom --no-owner --no-privileges --exclude-table-data=user_sessions \
    --file="$work/database.dump"
  ask "SELECT id || '/original.' || kind FROM documents UNION ALL
       SELECT id || '/converted.pdf' FROM documents WHERE kind <> 'pdf' AND status = 'done'" \
    | sed 's#^#documents/#' | sort > "$work/expected"
  mkdir -p "$work/tree"
  cd /uploads
  # Only what the database knows. A file without a document is the rest of something that failed.
  : > "$work/gone"
  while IFS= read -r path; do
    if [ -f "$path" ]; then echo "$path"; else echo "$path" >> "$work/gone"; fi
  done < "$work/expected" > "$work/files"
  tr '\n' '\0' < "$work/files" | xargs -0 -r sha256sum > "$work/tree/SHA256SUMS"
  (cd "$work" && sha256sum database.dump) >> "$work/tree/SHA256SUMS"
  {
    echo "format=$FORMAT"
    echo "made=$(TZ=Asia/Shanghai date '+%Y-%m-%d %H:%M') 北京时间"
    echo "version=$(ask 'SELECT version_num FROM alembic_version')"
    echo "accounts=$(ask 'SELECT count(*) FROM users')"
    echo "groups=$(ask 'SELECT count(*) FROM spaces WHERE personal_user_id IS NULL')"
    echo "documents=$(ask 'SELECT count(*) FROM documents')"
  } > "$work/tree/about.txt"
  tar --create --file="$2" --owner=0 --group=0 \
    -C "$work/tree" about.txt SHA256SUMS -C "$work" database.dump \
    -C /uploads --files-from="$work/files"
  touch "$work/complete"
  exit 0
fi

# --- What is started --------------------------------------------------------------------------------

if [ "$(ask "SELECT to_regclass('alembic_version') IS NOT NULL")" != t ]; then
  echo "这里还没有数据，没有可以备份的。"
  exit 1
fi
mkdir -p "$work" /backups
rm -f /backups/.docmind-*.part # of a backup that was interrupted
name="docmind-$(TZ=Asia/Shanghai date +%Y%m%d-%H%M%S).tar"
part="/backups/.$name.part"
trap 'rm -f "$part"' EXIT

need=$(($(du -sk /uploads | cut -f1) + $(ask 'SELECT pg_database_size(current_database()) / 1024')))
have=$(df -Pk /backups | awk 'NR == 2 {print $4}')
if [ "$have" -lt "$need" ]; then
  echo "硬盘放不下：备份可能要 $((need / 1024)) MB，backups 所在的盘只剩 $((have / 1024)) MB。"
  exit 1
fi

echo "正在备份。这段时间里能提问，不能上传和删除文件……"
export part
# SHARE: others may read the table, nobody may change it. It also makes every change wait that
# would delete a file or put one there (app/documents.py, app/spaces.py, ingest/queue.py).
psql -X -q -v ON_ERROR_STOP=1 <<'SQL'
BEGIN;
SET LOCAL lock_timeout = '2min';
LOCK TABLE documents IN SHARE MODE;
\! bash /scripts/backup.sh --locked "$part"
COMMIT;
SQL
if [ ! -e "$work/complete" ]; then
  echo "没有备份成。上面写了原因；原来的数据没有动。"
  exit 1
fi
tar --list --file="$part" > /dev/null
chmod 600 "$part"
# Not root's, as Docker would leave it on Linux: it belongs to whoever has this folder.
chown --reference=/scripts /backups "$part" 2> /dev/null || true
mv "$part" "/backups/$name"

about() { sed -n "s/^$1=//p" "$work/tree/about.txt"; }
size=$(du -m "/backups/$name" | cut -f1)
echo "备份好了：backups/$name（${size} MB）"
echo "里面有 $(about accounts) 个账号、$(about groups) 个小组、$(about documents) 份文件，以及读出来的文字。"
echo "这是所有人的资料，没有加密，请自己保管好，不要放到公开的地方。"
echo ".env 里的密钥不在里面，要另外保存。"
if [ -s "$work/gone" ]; then
  echo
  echo "注意：有 $(wc -l < "$work/gone") 个文件在数据库里有记录，硬盘上却找不到，备份里也没有。"
  exit 1
fi
