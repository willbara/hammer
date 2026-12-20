"""Load and cache public Nexus thumbnails without blocking the event loop."""
from hashlib import sha256
from urllib.parse import urlparse
from urllib.request import Request,urlopen
from PySide6.QtCore import QObject,QRunnable,Signal,QThreadPool,QBuffer,QByteArray,QIODevice,Qt
from PySide6.QtGui import QImageReader
from library import atomic,nxid

def source(info):
    n=nxid(info.get("url"))
    url=info.get('nexus_picture_url') or ''
    u=urlparse(url)
    if n and u.hostname in ('staticdelivery.nexusmods.com','images.nexusmods.com') and u.scheme=='https' and '/4943/' in u.path:return url
    return ''

def fetch(url):
    req=Request(url,headers={'User-Agent':'Hammer/1.0','Accept':'image/webp,image/jpeg,image/png'})
    with urlopen(req,timeout=12) as response:
        raw=response.read(10*1024**2+1)
    if len(raw)>10*1024**2:raise ValueError("Image exceeds 10 MiB")
    data=QByteArray(raw);buf=QBuffer(data);buf.open(QIODevice.ReadOnly)
    reader=QImageReader(buf)
    size=reader.size()
    if not size.isValid() or size.width()*size.height()>30000000:raise ValueError("Invalid image size")
    reader.setScaledSize(size.scaled(880,540,Qt.KeepAspectRatio))
    image=reader.read()
    if image.isNull():raise ValueError("Unsupported image")
    out=QByteArray();f=QBuffer(out);f.open(QIODevice.WriteOnly)
    if not image.save(f,"JPEG",90):raise ValueError("Cannot encode thumbnail")
    return bytes(out)

class Download(QRunnable):
    def __init__(self,owner,url,path):
        super().__init__()
        self.owner,self.url,self.path=owner,url,path
    def run(self):
        ok=False
        try:
            atomic(self.path,fetch(self.url));ok=True
        except Exception:pass
        self.owner.result.emit(self.url,ok)

class Thumbnails(QObject):
    result=Signal(str,bool)
    ready=Signal(str)
    def __init__(self,lib):
        super().__init__()
        self.root=lib.root/'thumbnails'
        self.pool=QThreadPool(self);self.pool.setMaxThreadCount(4)
        self.seen=set();self.result.connect(self.finish)
    def finish(self,url,ok):
        if ok:self.ready.emit(url)
    def get(self,info,network=True):
        url=source(info)
        if not url:return None
        path=self.root/(sha256(url.encode()).hexdigest()+'.jpg')
        if path.is_file():return path
        if network and url not in self.seen:
            self.seen.add(url);self.pool.start(Download(self,url,path))
        return None
