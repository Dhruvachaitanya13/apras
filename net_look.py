import subprocess, sys, time, threading
sys.path[:0]=["tests"]
import Quartz
def d(label):
    time.sleep(4)
    n=[i["kCGWindowNumber"] for i in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly,0) if i.get("kCGWindowOwnerName")=="UserNotificationCenter"]
    print("@@",label,n,flush=True)
which=sys.argv[1]
from PySide6.QtWidgets import QApplication, QWidget
qapp=QApplication([]); w=QWidget(); w.show()
_sleep=time.sleep
def pump(t):
    end=time.monotonic()+t
    while time.monotonic()<end: qapp.processEvents(); _sleep(0.01)
time.sleep=pump
d(which+" before")
if which=="google":
    import httpx2 as httpx
    try: print("@@", httpx.get("https://generativelanguage.googleapis.com/v1/models", timeout=8).status_code)
    except Exception as e: print("@@",type(e).__name__)
elif which=="router":
    from apras.core.router import Router
    from apras.core.net import Net
    r=Router({"google":"bad"}); r.warm()
elif which=="app":
    import os; os.environ["GEMINI_API_KEY"]="bad"; os.environ["APRAS_CONFIG"]="/tmp/x.toml"
    from apras.app import Apras
    from apras.config import Settings
    Apras._download=lambda self,*a: None
    a=Apras(qapp, Settings(reduce_motion=True)); a.start()
elif which=="fake":
    from fake_gemini import FakeGemini
    with FakeGemini([]) as s:
        d("fake listening")
        import urllib.request
        import httpx2 as httpx
        print("@@",httpx.get(s.url+"/x").status_code)
d(which+" after")
