#!/usr/bin/env bash
# Puts a backup back, in place of everything that is there now.
#
#   docker compose run --rm restore                  # which ones there are
#   docker compose run --rm restore FILE             # looks at it, asks, then does it
#   docker compose run --rm restore FILE --yes       # does not ask
#
# The application has to be stopped: it would go on with what it remembers. The backup is looked at
# first, all of it. Then the files are put in place, and last the database, which changes all at
# once or not at all. So if anything goes wrong, what was there before is still there.
set -euo pipefail

FORMAT=1

ask() { psql -X -q -A -t -v ON_ERROR_STOP=1 -c "$1"; }
stop() {
  echo "$1"
  echo "没有恢复，现在的数据没有动。"
  exit 1
}

file="${1:-}"
if [ -z "$file" ]; then
  echo "要恢复哪一份？在后面写上文件名："
  found=$(cd /backups && ls -1 docmind-*.tar 2> /dev/null || true)
  if [ -n "$found" ]; then
    echo "$found" | sed 's/^/  docker compose run --rm restore /'
  else
    echo "  backups 文件夹里还没有备份。"
  fi
  exit 1
fi
# People also write backups/FILE or drag it into the window.
file="/backups/$(basename "${file//\\//}")"
[ -f "$file" ] || stop "backups 文件夹里没有 $(basename "$file")。"

# --- Look at it -----------------------------------------------------------------------------------

# In the folder that the worker empties of what is older than a day, on the same disk as the rest.
mkdir -p /uploads/incoming /uploads/documents
work=$(mktemp -d /uploads/incoming/restore-XXXXXX)
trap 'rm -rf "$work"' EXIT
need=$(du -k "$file" | cut -f1)
have=$(df -Pk /uploads | awk 'NR == 2 {print $4}')
[ "$have" -ge $((need * 2)) ] || stop "Docker 的硬盘放不下：要 $((need * 2 / 1024)) MB，只剩 $((have / 1024)) MB。"

echo "正在核对 $(basename "$file")……"
tar --extract --file="$file" --directory="$work" --no-same-owner 2> /dev/null \
  || stop "这个文件打不开，可能没有复制完整。"
[ -f "$work/about.txt" ] && [ -f "$work/SHA256SUMS" ] || stop "这不是 docmind 的备份。"
(cd "$work" && sha256sum --check --quiet --strict SHA256SUMS > /dev/null 2>&1) \
  || stop "这份备份坏了：里面的内容和备份时记下的不一样。换一份试试。"
about() { sed -n "s/^$1=//p" "$work/about.txt"; }
[ "$(about format)" = "$FORMAT" ] || stop "这份备份的格式来自更新的 docmind，请先升级。"
grep -qsE "^revision(: str)? = \"$(about version)\"" /versions/*.py \
  || stop "这份备份来自更新的 docmind，这个版本读不了。请先升级，再恢复。"

others=$(ask "SELECT count(*) FROM pg_stat_activity
              WHERE datname = current_database() AND pid <> pg_backend_pid()
                AND backend_type = 'client backend'")
[ "$others" = 0 ] || stop "docmind 还开着。先停掉：docker compose stop backend worker"

# --- Ask ------------------------------------------------------------------------------------------

echo "备份：$(about made)，$(about accounts) 个账号、$(about groups) 个小组、$(about documents) 份文件。"
if [ "$(ask "SELECT to_regclass('users') IS NOT NULL")" = t ]; then
  now=$(ask "SELECT (SELECT count(*) FROM users) || ' 个账号、' ||
                    (SELECT count(*) FROM spaces WHERE personal_user_id IS NULL) || ' 个小组、' ||
                    (SELECT count(*) FROM documents) || ' 份文件'")
  echo "现在：$now。恢复以后，这些会换成备份里的，不能撤销。"
  if [ "${2:-}" != "--yes" ] && [ "$now" != "0 个账号、0 个小组、0 份文件" ]; then
    [ -t 0 ] || stop "没有人能回答要不要恢复。确定的话，在命令最后加上 --yes。"
    read -r -p "确定就输入 yes，按回车：" answer
    [ "$answer" = yes ] || stop "没有输入 yes。"
  fi
fi

# --- Do it ----------------------------------------------------------------------------------------

mkdir -p "$work/documents"
chown -R 1000:1000 "$work/documents"
# A document's files never change, so a folder that is there already is replaced by its like.
for folder in "$work"/documents/*/; do
  [ -d "$folder" ] || continue
  rm -rf "/uploads/documents/$(basename "$folder")"
  mv "$folder" /uploads/documents/
done
chown 1000:1000 /uploads /uploads/documents /uploads/incoming

# Without the last line nothing of this counts, and it is only written if all of it was read.
{
  echo 'SET client_min_messages = warning;'
  echo 'BEGIN;'
  echo 'DROP SCHEMA public CASCADE;'
  # As Postgres makes it itself. Otherwise the next backup would hold a schema that is in the way.
  echo 'CREATE SCHEMA public AUTHORIZATION pg_database_owner;'
  echo 'GRANT USAGE ON SCHEMA public TO PUBLIC;'
  pg_restore --no-owner --no-privileges --file=- "$work/database.dump" && echo 'COMMIT;'
} 2> "$work/errors" | psql -X -q -v ON_ERROR_STOP=1 > /dev/null 2>> "$work/errors" || {
  # Not all of it: it may quote a whole document.
  grep -i 'error' "$work/errors" | cut -c 1-200 | head -3
  stop "数据库没有恢复成，上面写了原因。"
}
[ "$(ask 'SELECT count(*) FROM documents')" = "$(about documents)" ] \
  || stop "数据库没有恢复成：文件的数目对不上。"

# What only the old data knew.
ask 'SELECT id FROM documents' | sort > "$work/ids"
ls -1 /uploads/documents | sort | comm -23 - "$work/ids" | while IFS= read -r id; do
  rm -rf "/uploads/documents/${id:?}"
done
gone=$(ask "SELECT id || '/original.' || kind FROM documents" | while IFS= read -r path; do
  [ -f "/uploads/documents/$path" ] || echo "$path"
done | wc -l)

echo "恢复好了。现在启动：docker compose up -d --wait"
echo "所有人要重新登录，密码还是备份那时的。"
[ "$gone" = 0 ] || echo "注意：有 $gone 份文件找不到原文，备份的时候就已经没有了。"
