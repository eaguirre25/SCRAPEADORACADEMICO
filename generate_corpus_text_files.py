#!/usr/bin/env python3
"""Publica el texto extraído del corpus como archivos individuales y vincula library_articles.json.

Los textos van completos y comprimidos (.txt.gz): GitHub Pages admite sitios de hasta 1 GB. El
lector de la biblioteca los descomprime en el navegador."""
from pathlib import Path
import csv, gzip, json, hashlib

import licencias_textos as lic

CORPUS=Path('data/corpus.csv.gz'); LIB=Path('docs/library_articles.json'); OUT=Path('docs/textos')
OUT.mkdir(parents=True, exist_ok=True)

def normdoi(v):
    return str(v or '').strip().lower().replace('https://doi.org/','').replace('http://doi.org/','')

def clave(a):
    """DOI o, si el trabajo no tiene, identificador del registro: la misma que pone corpus_partes.vincular."""
    return normdoi(a.get('doi')) or normdoi(a.get('record_id'))

def slug(ident):
    return hashlib.sha1(ident.encode('utf-8','ignore')).hexdigest()+'.txt.gz'

if not CORPUS.exists() or not LIB.exists():
    raise SystemExit('Falta data/corpus.csv.gz o docs/library_articles.json')

csv.field_size_limit(250_000_000)
arts=json.loads(LIB.read_text(encoding='utf-8'))
# Solo se publican textos de trabajos que siguen en la biblioteca (maestro
# vigente); los de registros descartados o unificados no deben quedar en línea.
wanted={clave(a):a for a in arts if clave(a)}
idx={}
# config/publicacion_textos.json decide si se publica el texto completo o un extracto.
config=lic.leer_config(); licencias=lic.licencias_del_maestro(); extractos=set()
with gzip.open(CORPUS, 'rt', encoding='utf-8-sig', newline='', errors='replace') as f:
    for r in csv.DictReader(f):
        doi=normdoi(r.get('doi'))
        text=str(r.get('texto') or '').strip()
        status=str(r.get('status') or '').strip().lower()
        if not doi or doi not in wanted or status!='ok' or len(text)<120:
            continue
        name=slug(doi)
        completo=lic.permite_completo(text,doi,licencias.get(doi,''),config)
        if completo:
            extractos.discard(doi)
        else:
            extractos.add(doi)
            text=f"{lic.extracto(text,config)}\n\n[Extracto. Texto completo en la fuente: {wanted[doi].get('url') or 'https://doi.org/'+doi}]"
        (OUT/name).write_bytes(gzip.compress(text.encode('utf-8'),mtime=0))
        idx[doi]={'text_file':'textos/'+name,'text_chars':len(text),'text_pages':str(r.get('paginas') or ''),**({} if completo else {'text_partial':True})}

current={x['text_file'].split('/',1)[1] for x in idx.values()}
stale=[p for p in OUT.glob('*.txt*') if p.name not in current]
for p in stale:
    p.unlink()

count=0
for a in arts:
    x=idx.get(clave(a))
    if x:
        a.update(x); count+=1
LIB.write_text(json.dumps(arts,ensure_ascii=False),encoding='utf-8')
print(f'Textos publicados: {count} ({len(extractos)} como extracto); archivos viejos eliminados: {len(stale)}')
