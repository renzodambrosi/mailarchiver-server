"""Simultaneous imports and cross-profile isolation in a disposable Compose stack."""
from concurrent.futures import ThreadPoolExecutor

import statistics,threading
import time
from load_profile import fresh,disable,base
barrier=threading.Barrier(3,timeout=90)
def client(pair):
    i,c=pair
    def call(path,payload=None):
        response=c.request("POST" if payload is not None else "GET",base+"/api/"+path,json=payload,timeout=60)
        response.raise_for_status()
        return response.json()
    marker=f'profile{i}'
    data=b''.join(f'From a Sat Jan 01 00:00:00 2022\nSubject: {marker}\nMessage-ID: <{n}@bench.test>\n\nSynthetic\n\n'.encode() for n in range(1000))
    key="uploads/"+call("uploads",dict(name="same.mbox",stamp=time.time(),size=len(data),sample="shared"))["id"]
    c.put(base+"/api/"+key+"?offset=0",data=data,timeout=20).raise_for_status()
    path=call(key+"/finish",{})["path"]
    barrier.wait()
    start=time.monotonic()
    job=call("import/path",dict(root="1",path=path))['job_id']
    for _ in range(300):
        row=call("jobs/"+str(job))
        if row["status"]=="done":break
        assert row["status"]!="error"
        time.sleep(.5)
    assert row['result']['new']==1000
    elapsed=time.monotonic()-start
    barrier.wait()
    times=[]
    for n in range(20):
        t=time.monotonic()
        result=call('search',dict(q=marker if n%2 else f'profile{(i+1)%3}'))
        assert result["total"]==(1000 if n%2 else 0)
        times.append(round(1000*(time.monotonic()-t),2))
    print(i,round(elapsed,2),statistics.median(times),max(times))
try:
    clients=[fresh() for _ in range(3)]
    with ThreadPoolExecutor(3) as pool:list(pool.map(client,enumerate(clients)))
finally:
    disable()
