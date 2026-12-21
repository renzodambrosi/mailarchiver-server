"""API timings for test archives produced by load_test.py."""
from time import monotonic,sleep
from statistics import median

def measure(api,count):
    queries=[
        ('simple','search',dict(q='invoice')),
        ('boolean','search',dict(q='report & (invoice | missing)')),
        ('regex','search',dict(q='invo[i]ce',q_regex=True)),
        ('addresses','addresses?role=sender',None),
        ('domain','addresses?role=sender&domain=d33.test',None)]
    for label,path,params in queries:
        times=[]
        for _ in range(3):
            start=monotonic()
            data=api(path,params)
            times.append(round((monotonic()-start)*1000,2))
            if path=='search':
                assert data['total']==(count+9)//10,data['total']
            if count>=100:assert data['items'],label
        print(label,times,median(times),flush=True)

def actions(api,sample=lambda:None):
    fid=api("filters",dict(name="Bench",criteria=dict(q="invoice")))["id"]
    api(f"filters/{fid}/actions",dict(type="assign",params=dict(folder="Bench",exclusive=False)))
    for path,body in [(f"filters/{fid}/apply",{}),("export",dict(format="mbox"))]:
        start=monotonic()
        jid=api(path,body)['job_id']
        while True:
            sample()
            job=api(f'jobs/{jid}')
            if job['status']=='done':
                print(path,round(monotonic()-start,2),str(job['result'])[:200],flush=True)
                break
            assert job['status'] in ('queued','running'),job['message']
            sleep(1)
        if path.startswith('filters'):
            print('assigned',api('search',dict(vfolder='Bench'))['total'],flush=True)
