"""Reintentar solo el lote del 29/12. Los resultados de Drive y del corpus se auditan por separado."""
import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from main import ambiguous_pdf_names, build_pdf_filename, build_pdf_resolver, in_parallel, pdf_site
from pdf_resolver import RetryQueue, PdfResult, DEFERRED_REASONS, DRIVE_FAILED, is_local_pdf
from fuentes_pdf import pdf_corresponde
from vinculos_pdf import PdfsEnDrive, clave

DATA = ROOT / 'data'
LOG = DATA / 'recuperacion_lote.csv'
STATE = DATA / 'recuperacion_estado.json'
QUEUE = DATA / 'pdf_retry_queue.csv'
COLUMNS = ('record_id','run_id','updated_at','result','drive_file_id','reason','source','next_retry')
RESTRICTED = {'http_401','http_403','robots_no_permite','bloqueo_antibot','fuente_excluida'}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def candidates(baseline, master, queue, history, known, extraordinary_sin_url=False):
    ambiguous = ambiguous_pdf_names(master.values())
    selected = []
    for initial in baseline:
        key = initial['record_id']
        if initial['estado'] != 'pendiente' or key not in master or key not in queue.rows:
            continue
        row = queue.rows[key]
        previous = history.get(key, {})
        if previous.get('result') in {'uploaded', 'duplicates', 'review'}:
            continue
        if row['last_reason'] in RESTRICTED | {'otro_documento', 'revisar_identidad'}:
            continue
        if extraordinary_sin_url:
            if row['last_reason'] != 'sin_url' or int(row['attempts']) != 1:
                continue
        elif not queue._ready(row):
            continue
        record = master[key]
        if clave(build_pdf_filename(record)) in ambiguous or known.buscar(record):
            continue
        selected.append((previous.get('updated_at', ''), row['attempts'], key))
    return [master[key] for _,_,key in sorted(selected)]


def download(record, resolver, directory):
    key = hashlib.sha256(record['record_id'].encode()).hexdigest()
    path = directory / key / build_pdf_filename(record)
    try:
        result = resolver.resolve(record, path)
        if result.path:
            if not is_local_pdf(path) or not pdf_corresponde(path, record):
                return PdfResult(reason='otro_documento')
        return result
    except Exception as exc:
        print('Error de resolución:', type(exc).__name__, flush=True)
        return PdfResult(reason='error_inesperado')


def accept(record, result, uploader, queue):
    """Cierra la fila solo si Drive confirma la copia y su contenido."""
    if not result.path:
        reason = result.reason or 'sin_pdf'
        queue.add(record, reason, result.wait, result.asked)
        if reason in DEFERRED_REASONS:  # no se llegó a consultar: no es un fallo
            return 'deferred', '', reason
        return ('review' if reason == 'otro_documento' else 'failed', '', reason)
    try:
        duplicate = uploader.same_content(result.path)
        if not duplicate and uploader.exists(result.path.name):
            queue.add(record, 'revisar_identidad')
            return 'review', '', 'revisar_identidad'
        file_id = duplicate or uploader.upload(result.path)
        if file_id:
            info = uploader.service.files().get(
                fileId=file_id, fields='id,size,md5Checksum,parents,trashed').execute()
            digest = hashlib.md5(result.path.read_bytes(), usedforsecurity=False).hexdigest()
            if (info.get('id') == file_id and info.get('md5Checksum') == digest
                    and uploader.folder_id in info.get('parents', []) and not info.get('trashed')
                    and int(info.get('size', -1)) == result.path.stat().st_size):
                queue.discard(record)
                return ('duplicates' if duplicate else 'uploaded'), file_id, ''
    except Exception as exc:
        print('No se verificó la subida:', type(exc).__name__, flush=True)
    queue.add(record, DRIVE_FAILED)
    return 'failed', '', DRIVE_FAILED


def publish():
    """Solo dentro del checkout descartable del job, con avance lineal y sin sobrescribir main."""
    def git(*args, check=True):
        return subprocess.run(['git', *args], cwd=ROOT, check=check)
    git('add', '--', *(str(p.relative_to(ROOT)) for p in (LOG, STATE, QUEUE)))
    if git('diff','--cached','--quiet',check=False).returncode == 0:
        return
    git('commit','-m','Guardar avance de la recuperación del 29 de diciembre')
    for attempt in range(3):
        git('pull','--rebase','origin','main')
        if not git('push','origin','HEAD:main',check=False).returncode:
            return
        time.sleep(3 * (attempt+1))
    raise RuntimeError('Falló la publicación. El job conserva el avance como artefacto.')


def run(args):
    from drive_uploader import DriveUploader
    uploader = DriveUploader(os.environ['DRIVE_FOLDER_ID'])
    baseline = read(DATA/'conciliacion_2026_12_31.csv')
    ids = {r['record_id'] for r in baseline}
    if len(ids) != 1949 or len(baseline) != len(ids):
        raise ValueError('La conciliación debe contener 1949 registros únicos')
    master = {r['record_id']:r for r in read(DATA/'master_records.csv')}
    history = {r['record_id']:r for r in read(LOG)} if LOG.exists() else {}
    queue = RetryQueue(QUEUE)
    known = PdfsEnDrive(read(DATA/'drive_manifest.csv'), uploader.existing_names())
    jobs = candidates(baseline, master, queue, history, known, args.extraordinary_sin_url)[:min(args.limit, 559) if args.extraordinary_sin_url else args.limit]
    deadline = time.monotonic() + args.minutes*60
    resolver = build_pdf_resolver(deadline)
    run_id = os.getenv('GITHUB_RUN_ID','local')
    counts = Counter(uploaded=0, duplicates=0, review=0, failed=0, deferred=0)
    def checkpoint(phase):
        totals = Counter(r['result'] for r in history.values())
        summary = dict(updated_at=now(), run_id=run_id, phase=phase, extraordinary_sin_url=args.extraordinary_sin_url, eligible=len(jobs),
                       processed=sum(counts.values()), remaining=len(ids.intersection(queue.rows)),
                       total_uploaded=totals['uploaded'], total_duplicates=totals['duplicates'], **counts)
        temporary = LOG.with_suffix('.tmp')
        with temporary.open('w', encoding='utf-8', newline='') as out:
            writer = csv.DictWriter(out, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(history.values())
        temporary.replace(LOG)
        queue.save()
        temp = STATE.with_suffix('.tmp')
        temp.write_text(json.dumps(summary, indent=2)+'\n')
        temp.replace(STATE)
        print(json.dumps(summary), flush=True)
        if args.publish:
            publish()
        return time.monotonic()

    last = checkpoint('running')
    errors = 0
    with tempfile.TemporaryDirectory() as tmp:
        def worker(r):
            return download(r, resolver, Path(tmp))
        def stop():
            return time.monotonic() >= deadline or errors >= 5
        for record, result in in_parallel(jobs, worker, pdf_site, 5, stop):
            if result is None:
                continue
            key = record['record_id']
            outcome, file_id, reason = accept(record, result, uploader, queue)
            if result.path:
                result.path.unlink(missing_ok=True)
            if reason == DRIVE_FAILED:
                errors += 1
            elif file_id:
                errors = 0
            counts[outcome] += 1
            history[key] = dict(record_id=key, run_id=run_id, updated_at=now(), result=outcome,
                                drive_file_id=file_id, reason=reason, source=result.source,
                                next_retry=queue.rows.get(key,{}).get('next_retry',''))
            print(f'{sum(counts.values())}/{len(jobs)} · {outcome} · {reason}', flush=True)
            if sum(counts.values()) % 20 == 0 or time.monotonic()-last >= 60:
                last = checkpoint('running')
    checkpoint('complete' if sum(counts.values()) == len(jobs) else 'interrupted')
    if errors >= 5:
        raise RuntimeError('Cinco fallos de Drive, avance guardado.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--minutes', type=int, default=45, choices=range(1,46))
    parser.add_argument('--limit', type=int, default=1630)
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--extraordinary-sin-url', action='store_true',
                        help='Solo sin_url del lote original con un intento; adelanta la fecha una vez.')
    opts = parser.parse_args()
    if not 1 <= opts.limit <= 1630 or (opts.publish and os.getenv('GITHUB_ACTIONS') != 'true'):
        parser.error('Límite fuera de rango o publicación fuera de Actions')
    run(opts)
