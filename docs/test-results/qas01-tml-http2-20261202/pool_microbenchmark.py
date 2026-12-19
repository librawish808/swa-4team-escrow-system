"""One synchronous pool sweep on 1000 real idle sockets; no API or network load."""
import cProfile
import io
import json
import pstats
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
import httpcore
from httpcore._async.connection import AsyncHTTPConnection
from httpcore._async.http11 import AsyncHTTP11Connection, HTTPConnectionState
from tools.qas01.pool import RetainedConnectionPool

class Stream:
    def __init__(self,sock):self.sock=sock
    def get_extra_info(self,name):
        if name=='socket':return self.sock
        if name=='is_readable':
            from httpcore._utils import is_socket_readable
            return is_socket_readable(self.sock)
        return None

pairs=[socket.socketpair() for _ in range(1000)]
results={}
try:
    for cls in [httpcore.AsyncConnectionPool,RetainedConnectionPool]:
        pool=cls(max_connections=1000,max_keepalive_connections=1000)
        origin=httpcore.URL('http://localhost').origin
        for sock,_ in pairs:
            outer=AsyncHTTPConnection(origin)
            inner=AsyncHTTP11Connection(origin,Stream(sock))
            inner._state=HTTPConnectionState.IDLE
            inner._expire_at=time.monotonic()+120
            outer._connection=inner
            pool._connections.append(outer)
        profiler=cProfile.Profile();start=time.perf_counter();profiler.enable()
        for _ in range(10):assert pool._assign_requests_to_connections()==[]
        profiler.disable();elapsed=time.perf_counter()-start
        text=io.StringIO();stats=pstats.Stats(profiler,stream=text).sort_stats('tottime');stats.print_stats(20)
        results[cls.__name__]={'ten_sweeps_seconds_with_cprofile':elapsed,'retained':len(pool.connections),'profile':text.getvalue()}
finally:
    for pair in pairs:
        for sock in pair:sock.close()
p=Path(__file__).with_name('pool-microbenchmark.json');p.write_text(json.dumps(results,indent=2));print(json.dumps({k:{a:b for a,b in v.items() if a!='profile'} for k,v in results.items()},indent=2))
