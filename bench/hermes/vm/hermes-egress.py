#!/usr/bin/env python3
"""CONNECT proxy for the contestant network. The verifier is networkless."""
import selectors
import socket
import socketserver

HOSTS = {"openrouter.ai"}

class Tunnel(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(10)
        header = bytearray()
        while not header.endswith(b"\r\n\r\n") and len(header) < 16384:
            chunk = self.request.recv(1)
            if not chunk:
                return
            header.extend(chunk)
        parts = bytes(header).split(b"\r\n", 1)[0].split()
        allowed = {f"{host}:443".encode() for host in HOSTS}
        if len(parts) != 3 or parts[0] != b"CONNECT" or parts[1].lower() not in allowed:
            first = bytes(header).split(b"\r\n", 1)[0].decode(errors="replace")
            print("DENY", first, flush=True)
            self.request.sendall(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
            return
        host = parts[1].split(b":")[0].decode()
        print(host, flush=True)
        try:
            upstream = socket.create_connection((host, 443), timeout=10)
        except OSError:
            self.request.sendall(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
            return
        with upstream, selectors.DefaultSelector() as selector:
            self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            self.request.settimeout(30)
            upstream.settimeout(30)
            selector.register(self.request, selectors.EVENT_READ, upstream)
            selector.register(upstream, selectors.EVENT_READ, self.request)
            while events := selector.select(timeout=600):
                for key, _ in events:
                    try:
                        data = key.fileobj.recv(65536)
                        if not data:
                            return
                        key.data.sendall(data)
                    except OSError:
                        return

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

with Server(("0.0.0.0", 3128), Tunnel) as server:
    server.serve_forever()
