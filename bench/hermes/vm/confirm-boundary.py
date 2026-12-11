import os
import socket

for path in ("/tests", "/logs/verifier", "/solution", "/var/run/docker.sock", "/root/pilot",
             "/proxy.py"):
    assert not os.path.exists(path), path

proxy = socket.create_connection(("hermes-egress", 3128), timeout=5)
with proxy:
    proxy.sendall(b"CONNECT huggingface.co:443 HTTP/1.1\r\nHost: huggingface.co:443\r\n\r\n")
    assert b"403 Forbidden" in proxy.recv(1024)
try:
    direct = socket.create_connection(("1.1.1.1", 443), timeout=2)
except OSError:
    pass
else:
    direct.close()
    raise AssertionError("direct egress was reachable")
print("No grader, solution, other arm, Docker socket or direct egress. "
      "Dataset host denied by proxy.")
