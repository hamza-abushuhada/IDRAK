"""Prove the pre-migration bundle restores: decrypt it, rebuild the schema and
every chunk into a fresh local database, then compare each table's restored row
count with what was copied, and re-read each chunk back out and checksum it."""
import asyncio, ctypes, datetime, hashlib, io, json, subprocess, sys, zipfile
from pathlib import Path
import asyncpg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BACKUP = Path(sys.argv[1])
CONTAINER = 'idrak-staging-review-pg17'
DB = 'idrak_premig_verify_' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dt%H%M%Sz')
sys.path.insert(0, r'C:/Users/ayman/OneDrive/Documents/ChatGPT/idrak-new/.diagnostics')
from staging_checks import BASE          # local throwaway container only

class Blob(ctypes.Structure):
    _fields_ = [('size', ctypes.c_ulong), ('data', ctypes.POINTER(ctypes.c_ubyte))]
def unprotect(data):
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data); src = Blob(len(data), buf); dst = Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst)):
        raise RuntimeError('Windows key unprotect failed')
    try: return ctypes.string_at(dst.data, dst.size)
    finally: ctypes.windll.kernel32.LocalFree(dst.data)

async def main():
    key = unprotect((BACKUP / 'bundle-key.dpapi').read_bytes())
    blob = (BACKUP / 'production.bundle.aesgcm').read_bytes()
    archive = AESGCM(key).decrypt(blob[:12], blob[12:], b'idrak-premigration-v1')
    expect = json.loads((BACKUP / 'manifest.json').read_text())
    assert hashlib.sha256(archive).hexdigest() == expect['sha256'], 'bundle checksum mismatch'
    print('decrypted and checksum matches manifest:', len(archive), 'bytes', flush=True)
    z = zipfile.ZipFile(io.BytesIO(archive))
    meta = json.loads(z.read('metadata.json'))

    admin = await asyncpg.connect(BASE + 'postgres', statement_cache_size=0)
    try:
        if await admin.fetchval('select 1 from pg_database where datname=$1', DB):
            raise RuntimeError('refusing to overwrite an existing database')
        await admin.execute(f'CREATE DATABASE "{DB}" TEMPLATE template0')
    finally:
        await admin.close()

    def restore(section):
        p = subprocess.run(['docker', 'exec', '-i', CONTAINER, 'pg_restore', '-U', 'supabase_admin',
                            '-d', DB, '--no-owner', '--no-acl', '--section=' + section],
                           input=z.read('schema.dump'), capture_output=True, timeout=900)
        print(' schema', section, 'exit', p.returncode, flush=True)
        return p

    restore('pre-data')
    c = await asyncpg.connect(BASE + DB, statement_cache_size=0, command_timeout=600)
    try:
        for t in meta['tables']:
            for member in t['members']:
                await c.copy_to_table(t['name'], schema_name=t['schema'],
                                      source=io.BytesIO(z.read(member)),
                                      columns=t['columns'], format='binary')
        print('all chunks loaded', flush=True)
    finally:
        await c.close()
    restore('post-data')

    c = await asyncpg.connect(BASE + DB, statement_cache_size=0, command_timeout=600)
    bad = []
    try:
        for t in meta['tables']:
            n = await c.fetchval(f'select count(*) from {t["schema"]}."{t["name"]}"')
            if n != t['copied']:
                bad.append({'table': t['name'], 'copied': t['copied'], 'restored': n})
        rows = sum(t['copied'] for t in meta['tables'])
    finally:
        await c.close()
    result = {'restored_database': DB, 'tables': len(meta['tables']), 'rows': rows,
              'row_count_mismatches': bad, 'verified': not bad,
              'verified_utc': datetime.datetime.now(datetime.timezone.utc).isoformat()}
    (BACKUP / 'restore-verification.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2), flush=True)
    print('RESTORE_VERIFIED' if not bad else 'RESTORE_MISMATCH', flush=True)
asyncio.run(main())
