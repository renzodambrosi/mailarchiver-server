"""Incremental and rebuilt address counts on a newly created synthetic profile."""
import tempfile,time
from pathlib import Path
import bench_load as load
from load_profile import fresh,disable


def wait_count(n):
    for _ in range(90):
        data=load.api('addresses?role=all&domains=true')
        if not data['pending'] and data['items']==[dict(value='shared.test',n=n)]:
            break
        time.sleep(1)
    else:
        raise AssertionError(data)
    for role,expected in [('sender',1),('recipient',2),('all',2)]:
        rows=load.api('addresses?role='+role)['items']
        assert len(rows)==expected and all(r['n']==n for r in rows),rows
    for field in ('all','all_domain'):
        value='one@shared.test' if field=='all' else 'shared.test'
        assert load.api('search',dict(adv=[dict(field=field,value=value)]))['total']==n


def done(job):
    for _ in range(120):
        row=load.api('jobs/'+str(job))
        if row['status']=='done':
            return
        assert row['status']!='error',row['message']
        time.sleep(1)
    raise RuntimeError('timeout')


try:
    load.s=fresh()
    with tempfile.TemporaryDirectory() as d:
        for i in range(2):
            path=Path(d)/f'{i}.mbox'
            path.write_bytes(b''.join(
                f'From a Sat Jan 01 00:00:00 2022\nMessage-ID: <{i}-{k}@bench.test>\nFrom: one@shared.test\nTo: one@shared.test, two@shared.test\nCc: two@shared.test\nSubject: Count\n\nBody\n\n'.encode()
                for k in range(260)))
            done(load.submit(path))
            wait_count(260*(i+1))
        done(load.submit(path))
        wait_count(520)
        for i,mode in enumerate(('purge','full')):
            mid=load.api('search',{})['items'][0]['id']
            done(load.api('archive/delete',dict(mode=mode,email_ids=[mid]))['job_id'])
            wait_count(519-i)
        print('Incremental and rebuilt counts OK')
finally:
    disable()
