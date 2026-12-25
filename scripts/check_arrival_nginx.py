"""Test the actual anonymous timing locations in a disposable loopback-only Nginx.

No system configuration, live ports, resolver, existing logs or certificates
are used. Run as the unprivileged web-service user, without sudo.
"""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime,timezone,timedelta
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
import time


def block(text,label):
    return text.split("# Begin arrival "+label+".",1)[1].split("\n",1)[1].split("# End arrival "+label+".",1)[0]


def test(binary,source,root):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1",0))
        port=probe.getsockname()[1]
    (root/"public").mkdir()
    (root/"arrivals").mkdir(mode=0o700)
    text=source.read_text()
    maps=block(text,"maps")
    locations=block(text,"locations").replace("/var/lib/ashare-radar-preview-nginx/",str(root)+"/")
    assert "/var/lib/" not in locations and "proxy_pass" not in locations
    assert "visitor-access.log visitor if=$record_visit;" in text
    # A constant sentinel verifies the normal log is active and stays untouched
    # for all timing requests, even those rejected during server rewrite.
    cfg=root/"test.conf"
    cfg.write_text("""
worker_processes 1;
pid test.pid;
env TZ;
error_log /dev/null crit;
events { worker_connections 64; }
http {
    access_log off;
    log_format sentinel 'ordinary';
    limit_req_status 429;
    client_body_temp_path body;
    proxy_temp_path proxy;
    fastcgi_temp_path fastcgi;
    uwsgi_temp_path uwsgi;
    scgi_temp_path scgi;
    """+maps+"""
    server {
        listen 127.0.0.1:"""+str(port)+""";
        server_name mystockmarket.online www.mystockmarket.online;
        if ($request_method !~ ^(GET|HEAD|POST)$) { return 405; }
        access_log ordinary.log sentinel if=$record_visit;
        root """+str(root)+"""/public;
        location = /check { return 204; }
        """+locations+"""
    }
}
""")
    command=[binary,"-p",str(root)+"/","-c",str(cfg),"-g","daemon off; master_process off;"]
    env=dict(os.environ,TZ="Asia/Shanghai")
    subprocess.run(command+["-t"],env=env,check=True,timeout=10)
    server=subprocess.Popen(command,env=env)
    try:
        def hit(sample="qi.5.3.15.2",path="/api/arrival-time",method="POST",extra=None,body=None):
            with closing(HTTPConnection("127.0.0.1",port,timeout=3)) as client:
                attrs={"X-Arrival-Time":sample}
                attrs.update(extra or {})
                client.request(method,path,body=body,headers=attrs)
                response=client.getresponse()
                response.read()
                return response.status
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError("test server exited")
            try:
                assert hit(path="/check",method="GET")==204
                break
            except ConnectionRefusedError:
                time.sleep(.02)
        else:
            raise RuntimeError("test server did not start")
        for sample in ("bad","qi.5.3.15.2.extra","ni.8640.4.2.3","qo.0.360.0.0","ni.x.90.0.0",
                       "qi.1.60.2.2","qi.001.0.1.1","qo.x.0.0.0","ni.1.0.600.0","ni.2.0.0.300"):
            assert hit(sample)==400
        assert hit(path="/api/arrival-time?test=1")==400
        assert hit(method="GET")==400
        assert hit(method="PATCH")==405
        assert hit(body=b"x")==400
        for name in ("DNT","Sec-GPC","Cookie","Authorization","Referer"):
            assert hit(extra={name:"1"})==400
        accepted=[]
        rejected=0
        for sample in ("qi.599.59.599.299","qo.0.359.0.0","ni.8639.89.0.0","no.x.0.0.1")+("qi.5.3.15.2",)*16:
            status=hit(sample)
            if status==204:
                accepted.append(sample)
            else:
                assert status==429,status
                rejected+=1
        assert len(set(accepted))>=4 and rejected>0
    finally:
        server.terminate()
        server.wait(timeout=4)
    files=list((root/"arrivals").iterdir())
    dates=[(datetime.now(timezone(timedelta(hours=8)))-timedelta(days=i)).date() for i in range(2)]
    assert files and all(f.name in {f"arrival-{d}.bins" for d in dates} for f in files),"daily log missing"
    assert Counter(row for file in files for row in file.read_text().splitlines())==Counter(accepted)
    assert (root/"ordinary.log").read_text().splitlines()==["ordinary"],"timing leaked into normal log"
    print(json.dumps({"accepted":len(accepted),"rate_limited":rejected,"daily_files":len(files),
                      "normal_log_timing_entries":0}))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config",type=Path,default=Path(__file__).resolve().parents[1]/"deploy/tencent-preview/nginx.conf")
    opts=ap.parse_args()
    binary=shutil.which("nginx") or "/usr/sbin/nginx"
    if not Path(binary).is_file():
        raise SystemExit("Nginx executable unavailable")
    if os.geteuid()==0:
        raise SystemExit("Use the unprivileged service user")
    with TemporaryDirectory(prefix="arrival-check-") as directory:
        test(binary,opts.config,Path(directory))


if __name__=="__main__":
    main()
