"""Pre-migration backup of production, chunked and retrying.

The Supabase pooler closes a long COPY stream from this machine (pg_dump died on
sale_items with "SSL connection has been closed unexpectedly"), and the project
has no Supabase-side backup and no PITR. So the data is taken in small keyset
chunks, each its own short COPY on a fresh connection, retried on failure. Every
chunk is a self-contained binary COPY stream, so the restore replays them in
order. Read-only throughout; no credential is printed.
"""
import asyncio, ctypes, datetime, hashlib, io, json, os, secrets, socket, subprocess, zipfile
from pathlib import Path
from urllib.parse import urlsplit, unquote, quote
from dotenv import dotenv_values
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import asyncpg

ROOT = Path(r'C:/Users/ayman/OneDrive/Documents/ChatGPT/idrak-new')
STAMP = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
# The tag names the occasion: pass one as argv[1] for a recurring backup,
# e.g. 'nightly'. It only decides the folder name.
import sys as _sys
TAG = (_sys.argv[1] if len(_sys.argv) > 1 else 'backup')
OUT = ROOT / '.diagnostics' / (TAG + '-' + STAMP)
CHUNK = 20000

E = dotenv_values(r'C:\Users\ayman\Downloads\env')
U = urlsplit(E['DATABASE_URL'].replace('[YOUR-PASSWORD]', quote(E['SUPABASE_DB_PASSWORD'], safe='')))

class Blob(ctypes.Structure):
    _fields_ = [('size', ctypes.c_ulong), ('data', ctypes.POINTER(ctypes.c_ubyte))]
def protect(data):
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data); src = Blob(len(data), buf); dst = Blob()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst)):
        raise RuntimeError('Windows key protection failed')
    try: return ctypes.string_at(dst.data, dst.size)
    finally: ctypes.windll.kernel32.LocalFree(dst.data)

async def connect():
    return await asyncpg.connect(
        host=U.hostname, port=U.port or 5432, user=unquote(U.username), password=unquote(U.password),
        database=U.path.lstrip('/'), ssl='require', statement_cache_size=0, command_timeout=180,
        server_settings={'default_transaction_read_only': 'on', 'application_name': 'idrak-premigration-backup'})

async def with_retry(fn, what, attempts=5):
    for i in range(attempts):
        c = None
        try:
            c = await connect()
            return await fn(c)
        except Exception as exc:
            if i == attempts - 1:
                raise RuntimeError(f'{what} failed after {attempts} tries: {type(exc).__name__}') from exc
            print(f'   retry {i+1} for {what}: {type(exc).__name__}', flush=True)
            await asyncio.sleep(2 + 3 * i)
        finally:
            if c is not None:
                try: await c.close()
                except Exception: pass

def schema_dump():
    env = os.environ.copy()
    env.update(PGHOST=U.hostname, PGPORT=str(U.port or 5432), PGUSER=unquote(U.username),
               PGPASSWORD=unquote(U.password), PGDATABASE=U.path.lstrip('/'), PGSSLMODE='require',
               PGAPPNAME='idrak-premigration-schema')
    env['PGHOSTADDR'] = socket.gethostbyname(U.hostname); env['PGCONNECT_TIMEOUT'] = '15'
    args = ['docker', 'run', '--rm', '--name', 'idrak-premigration-schema']
    for k in ('PGHOST','PGHOSTADDR','PGCONNECT_TIMEOUT','PGPORT','PGUSER','PGPASSWORD','PGDATABASE','PGSSLMODE','PGAPPNAME'):
        args += ['--env', k]
    args += ['postgres:17', 'pg_dump', '--schema-only', '--format=custom', '--lock-wait-timeout=10000']
    p = subprocess.run(args, env=env, capture_output=True, timeout=600)
    if p.returncode:
        raise RuntimeError('schema dump failed exit=' + str(p.returncode))
    return p.stdout

async def main():
    OUT.mkdir(parents=True)
    print('schema...', flush=True)
    schema = schema_dump()
    print('   schema bytes', len(schema), flush=True)

    async def plan(c):
        tables = [(r['nspname'], r['relname']) for r in await c.fetch(
            """select n.nspname, c.relname from pg_class c join pg_namespace n on n.oid=c.relnamespace
                where c.relkind='r' and n.nspname='public' order by 2""")]
        out = []
        for schema_name, name in tables:
            cols = [r['column_name'] for r in await c.fetch(
                """select column_name from information_schema.columns
                    where table_schema=$1 and table_name=$2 and is_generated='NEVER'
                    order by ordinal_position""", schema_name, name)]
            pk = [r['attname'] for r in await c.fetch(
                """select a.attname from pg_index i
                     join pg_attribute a on a.attrelid=i.indrelid and a.attnum = any(i.indkey)
                    where i.indrelid = ($1||'.'||quote_ident($2))::regclass and i.indisprimary""",
                schema_name, name)]
            n = await c.fetchval(f'select count(*) from {schema_name}."{name}"')
            out.append({'schema': schema_name, 'name': name, 'columns': cols,
                        'pk': pk[0] if len(pk) == 1 else None, 'rows': n})
        return out
    tables = await with_retry(plan, 'planning')
    print('   tables', len(tables), 'rows', sum(t['rows'] for t in tables), flush=True)

    stream = io.BytesIO()
    meta = {'tables': [], 'taken_utc': STAMP}
    with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr('schema.dump', schema)
        for t in tables:
            cols = ', '.join(f'"{c}"' for c in t['columns'])
            members, got = [], 0
            if t['rows'] <= CHUNK or not t['pk']:
                async def one(c, t=t, cols=cols):
                    buf = io.BytesIO()
                    done = await c.copy_from_query(f'select {cols} from {t["schema"]}."{t["name"]}"',
                                                   output=buf, format='binary')
                    return buf.getvalue(), int(done.split()[-1])
                # What was really copied: a live table can grow after it was counted.
                data, got = await with_retry(one, t['name'])
                member = f'data/{t["schema"]}.{t["name"]}.0.bin'
                z.writestr(member, data); members.append(member)
            else:
                pk, last, i = t['pk'], None, 0
                while True:
                    async def page(c, last=last, t=t, cols=cols, pk=pk):
                        where = '' if last is None else f'where "{pk}" > $1'
                        q = (f'select {cols} from {t["schema"]}."{t["name"]}" {where} '
                             f'order by "{pk}" limit {CHUNK}')
                        buf = io.BytesIO()
                        args = () if last is None else (last,)
                        await c.copy_from_query(q, *args, output=buf, format='binary')
                        keys = await c.fetch(
                            f'select "{pk}" as k from {t["schema"]}."{t["name"]}" {where} '
                            f'order by "{pk}" limit {CHUNK}', *args)
                        return buf.getvalue(), [r['k'] for r in keys]
                    data, keys = await with_retry(page, f'{t["name"]} chunk {i}')
                    if not keys:
                        break
                    member = f'data/{t["schema"]}.{t["name"]}.{i}.bin'
                    z.writestr(member, data); members.append(member)
                    got += len(keys); last = keys[-1]; i += 1
                    print(f'   {t["name"]}: {got}/{t["rows"]}', flush=True)
                    if len(keys) < CHUNK:
                        break
            meta['tables'].append({**t, 'members': members, 'copied': got})
            print(f'  done {t["name"]}: {got} rows in {len(members)} chunk(s)', flush=True)
        z.writestr('metadata.json', json.dumps(meta, default=str))

    archive = stream.getvalue()
    key = AESGCM.generate_key(bit_length=256); nonce = secrets.token_bytes(12)
    (OUT / 'production.bundle.aesgcm').write_bytes(nonce + AESGCM(key).encrypt(nonce, archive, b'idrak-premigration-v1'))
    (OUT / 'bundle-key.dpapi').write_bytes(protect(key))
    manifest = {'taken_utc': STAMP, 'bytes': len(archive), 'sha256': hashlib.sha256(archive).hexdigest(),
                'tables': len(meta['tables']), 'rows': sum(t['copied'] for t in meta['tables']),
                'encrypted': True, 'purpose': 'rollback point: ' + TAG}
    (OUT / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    print('BACKUP_DIR', OUT, flush=True)
    print('BACKUP_OK', json.dumps(manifest), flush=True)

asyncio.run(main())
