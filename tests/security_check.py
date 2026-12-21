"""Integration check. Only for a fresh local disposable stack."""
import secrets,time,hmac,base64,requests
from instance import base,origin
from load_profile import admin,users,disable,fresh

def token(key,step):
    data=hmac.digest(base64.b32decode(key),step.to_bytes(8,"big"),"sha1")
    offset=data[-1]&15
    return f"{(int.from_bytes(data[offset:offset+4],'big')&0x7fffffff)%1000000:06}"

try:
    s=fresh()
    who=s.get(base+"/auth/me").json()
    pw=secrets.token_urlsafe(24)
    def change(**kw):
        admin.post(base+"/manage/users",json=dict(id=who["id"],enabled=True,**kw)).raise_for_status()
    change(password=pw,quota_mib=1)
    credentials=dict(login=who["login"],password=pw)
    def login(code=""):
        return s.post(base+"/auth/local",json=dict(**credentials,code=code),allow_redirects=False)
    assert login().status_code==303
    time.sleep(4)
    assert s.post(base+"/api/uploads",json=dict(size=32,name="mail.eml",stamp=1,sample="fixture")).status_code==413
    change(quota_mib=0)
    assert login().status_code==303
    time.sleep(4)
    s.post(base+"/api/uploads",json=dict(size=32,name="mail.eml",stamp=1,sample="fixture")).raise_for_status()
    def factor(action,**kw):
        r=s.post(base+"/auth/totp",json=dict(action=action,password=pw,**kw))
        r.raise_for_status()
        return r.json()
    setup=factor("start")
    step=int(time.time())//30
    code=token(setup["key"],step)
    factor("enable",ticket=setup["ticket"],code=code)
    assert login().status_code==401 and login(code).status_code==401
    new=token(setup["key"],step+1)
    assert login(new).status_code==303 and login(new).status_code==401
    change(reset_totp=True)
    assert login().status_code==303
    print("Upload quota, enrollment, TOTP requirement, replay and reset OK")
finally:
    disable()
