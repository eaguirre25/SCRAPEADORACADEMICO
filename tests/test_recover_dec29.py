from types import SimpleNamespace
from scripts import recover_dec29_pdfs as recover


def record(number):
    return dict(record_id=str(number),title=f"Educación y trabajo docente número {number}",
                authors='Ana Díaz',publication_year='2026',doi=f'10.1234/test{number}')


def test_filter_eligibility_and_scope(tmp_path):
    records = [record(n) for n in range(8)]
    baseline = [dict(record_id=str(n),estado='pendiente') for n in range(6)]
    baseline.append(dict(record_id='6', estado='revisar_identidad'))
    queue = recover.RetryQueue(tmp_path/'q.csv')
    for item in records:
        queue.add(item, 'dominio_pausado')
        queue.rows[item['record_id']]['next_retry'] = '2026-12-31'  # como quedaron grabadas
    queue.rows['2']['next_retry']='2999-01-01'
    queue.rows['3']['last_reason']='robots_no_permite'
    queue.rows['5']['last_reason']='http_403'
    history = {'0':dict(result='uploaded')}
    known = recover.PdfsEnDrive(names=[recover.build_pdf_filename(records[4])])
    assert recover.candidates(baseline,{r['record_id']:r for r in records},queue,history,known)==[records[1]]


def test_title_mismatch_never_reaches_upload(tmp_path,monkeypatch):
    resolver = SimpleNamespace(resolve=lambda record,path:recover.PdfResult(path=path))
    monkeypatch.setattr(recover,'is_local_pdf',lambda path:True)
    monkeypatch.setattr(recover,'pdf_corresponde',lambda path,record:False)
    result = recover.download(record(1),resolver,tmp_path)
    assert result.path is None and result.reason=='otro_documento'


def test_missing_or_mismatched_confirmation_retains_record(tmp_path):
    path = tmp_path/'article.pdf'
    path.write_bytes(b'abc')
    q=recover.RetryQueue(tmp_path/'q.csv')
    q.add(record(1),'dominio_pausado')
    info=dict(parents=['folder'],id='f1',md5Checksum='bad',size=3)
    service=SimpleNamespace(files=lambda:SimpleNamespace(get=lambda **kw:SimpleNamespace(execute=lambda:info)))
    uploader=SimpleNamespace(service=service,folder_id='folder',same_content=lambda path:None,
                             exists=lambda name:False,upload=lambda path:'f1')
    result=recover.PdfResult(path=path)
    assert recover.accept(record(1),result,uploader,q)[0]=='failed'
    assert '1' in q.rows
    info['md5Checksum']='900150983cd24fb0d6963f7d28e17f72'
    assert recover.accept(record(1),result,uploader,q)==('uploaded','f1','')
    assert '1' not in q.rows
    q.add(record(2),'dominio_pausado')
    uploader.same_content=lambda path:'f1'
    uploader.upload=lambda path:(_ for _ in ()).throw(AssertionError('second upload'))
    assert recover.accept(record(2),result,uploader,q)==('duplicates','f1','')
    assert '2' not in q.rows


def test_filename_collision_not_marked_uploaded(tmp_path):
    q=recover.RetryQueue(tmp_path/'q.csv')
    uploader=SimpleNamespace(same_content=lambda path:None,exists=lambda name:True)
    status,_,_=recover.accept(record(1),recover.PdfResult(path=tmp_path/'file'),uploader,q)
    assert status=='review' and q.rows['1']['last_reason']=='revisar_identidad'
