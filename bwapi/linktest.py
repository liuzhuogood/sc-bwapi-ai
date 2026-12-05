import socket, json, time, traceback, sys

port = int(sys.argv[1])
srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("0.0.0.0", port))
srv.listen(1)
print("listening", flush=True)
conn, addr = srv.accept()
print("accepted", addr, "conn fd", conn.fileno(), "srv fd", srv.fileno(), flush=True)
conn.setblocking(False)
srv.close()
print("closed listener", flush=True)
try:
    payload = "".join(json.dumps(c) + "\n" for c in [
        {"cmd": "command", "type": 3, "value1": 1},
        {"cmd": "command", "type": 3, "value1": 0}])
    conn.sendall(payload.encode())
    print("sent flags", flush=True)
except Exception:
    traceback.print_exc()
buf = b""
last = None
t0 = time.time()
n = 0
while time.time() - t0 < 60:
    try:
        chunk = conn.recv(1 << 20)
        if not chunk:
            print("EOF after %.1fs" % (time.time() - t0), flush=True)
            break
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            if line.strip():
                st = json.loads(line.decode("ascii", "replace"))
                last = st
                n += 1
                if n % 20 == 0:
                    print("state#%d frame=%s inGame=%s" % (n, st.get("frame"), st.get("inGame")), flush=True)
    except BlockingIOError:
        time.sleep(0.05)
    except OSError as e:
        print("OSError", e, flush=True)
        time.sleep(0.2)
print("done; states=%d last_frame=%s" % (n, last and last.get("frame")), flush=True)
