"""Minimal VNC (RFB) client - stdlib only.

Supports: RFB 3.3 / 3.7 / 3.8 handshake, VNC authentication (DES),
None authentication, Raw encoding, DesktopSize pseudo-encoding,
pointer and keyboard events, PNG capture.

Tested against VMware Fusion's built-in VNC server (RemoteDisplay.vnc.*).
"""

import socket
import struct
import time
import zlib

# ---------------------------------------------------------------- DES (for VNC auth)

_IP = [58, 50, 42, 34, 26, 18, 10, 2, 60, 52, 44, 36, 28, 20, 12, 4,
       62, 54, 46, 38, 30, 22, 14, 6, 64, 56, 48, 40, 32, 24, 16, 8,
       57, 49, 41, 33, 25, 17, 9, 1, 59, 51, 43, 35, 27, 19, 11, 3,
       61, 53, 45, 37, 29, 21, 13, 5, 63, 55, 47, 39, 31, 23, 15, 7]
_FP = [40, 8, 48, 16, 56, 24, 64, 32, 39, 7, 47, 15, 55, 23, 63, 31,
       38, 6, 46, 14, 54, 22, 62, 30, 37, 5, 45, 13, 53, 21, 61, 29,
       36, 4, 44, 12, 52, 20, 60, 28, 35, 3, 43, 11, 51, 19, 59, 27,
       34, 2, 42, 10, 50, 18, 58, 26, 33, 1, 41, 9, 49, 17, 57, 25]
_E = [32, 1, 2, 3, 4, 5, 4, 5, 6, 7, 8, 9, 8, 9, 10, 11, 12, 13,
      12, 13, 14, 15, 16, 17, 16, 17, 18, 19, 20, 21, 20, 21, 22, 23,
      24, 25, 24, 25, 26, 27, 28, 29, 28, 29, 30, 31, 32, 1]
_P = [16, 7, 20, 21, 29, 12, 28, 17, 1, 15, 23, 26, 5, 18, 31, 10,
      2, 8, 24, 14, 32, 27, 3, 9, 19, 13, 30, 6, 22, 11, 4, 25]
_PC1 = [57, 49, 41, 33, 25, 17, 9, 1, 58, 50, 42, 34, 26, 18, 10, 2,
        59, 51, 43, 35, 27, 19, 11, 3, 60, 52, 44, 36, 63, 55, 47, 39,
        31, 23, 15, 7, 62, 54, 46, 38, 30, 22, 14, 6, 61, 53, 45, 37,
        29, 21, 13, 5, 28, 20, 12, 4]
_PC2 = [14, 17, 11, 24, 1, 5, 3, 28, 15, 6, 21, 10, 23, 19, 12, 4,
        26, 8, 16, 7, 27, 20, 13, 2, 41, 52, 31, 37, 47, 55, 30, 40,
        51, 45, 33, 48, 44, 49, 39, 56, 34, 53, 46, 42, 50, 36, 29, 32]
_SHIFTS = [1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1]
_SBOX = [
    [14, 4, 13, 1, 2, 15, 11, 8, 3, 10, 6, 12, 5, 9, 0, 7,
     0, 15, 7, 4, 14, 2, 13, 1, 10, 6, 12, 11, 9, 5, 3, 8,
     4, 1, 14, 8, 13, 6, 2, 11, 15, 12, 9, 7, 3, 10, 5, 0,
     15, 12, 8, 2, 4, 9, 1, 7, 5, 11, 3, 14, 10, 0, 6, 13],
    [15, 1, 8, 14, 6, 11, 3, 4, 9, 7, 2, 13, 12, 0, 5, 10,
     3, 13, 4, 7, 15, 2, 8, 14, 12, 0, 1, 10, 6, 9, 11, 5,
     0, 14, 7, 11, 10, 4, 13, 1, 5, 8, 12, 6, 9, 3, 2, 15,
     13, 8, 10, 1, 3, 15, 4, 2, 11, 6, 7, 12, 0, 5, 14, 9],
    [10, 0, 9, 14, 6, 3, 15, 5, 1, 13, 12, 7, 11, 4, 2, 8,
     13, 7, 0, 9, 3, 4, 6, 10, 2, 8, 5, 14, 12, 11, 15, 1,
     13, 6, 4, 9, 8, 15, 3, 0, 11, 1, 2, 12, 5, 10, 14, 7,
     1, 10, 13, 0, 6, 9, 8, 7, 4, 15, 14, 3, 11, 5, 2, 12],
    [7, 13, 14, 3, 0, 6, 9, 10, 1, 2, 8, 5, 11, 12, 4, 15,
     13, 8, 11, 5, 6, 15, 0, 3, 4, 7, 2, 12, 1, 10, 14, 9,
     10, 6, 9, 0, 12, 11, 7, 13, 15, 1, 3, 14, 5, 2, 8, 4,
     3, 15, 0, 6, 10, 1, 13, 8, 9, 4, 5, 11, 12, 7, 2, 14],
    [2, 12, 4, 1, 7, 10, 11, 6, 8, 5, 3, 15, 13, 0, 14, 9,
     14, 11, 2, 12, 4, 7, 13, 1, 5, 0, 15, 10, 3, 9, 8, 6,
     4, 2, 1, 11, 10, 13, 7, 8, 15, 9, 12, 5, 6, 3, 0, 14,
     11, 8, 12, 7, 1, 14, 2, 13, 6, 15, 0, 9, 10, 4, 5, 3],
    [12, 1, 10, 15, 9, 2, 6, 8, 0, 13, 3, 4, 14, 7, 5, 11,
     10, 15, 4, 2, 7, 12, 9, 5, 6, 1, 13, 14, 0, 11, 3, 8,
     9, 14, 15, 5, 2, 8, 12, 3, 7, 0, 4, 10, 1, 13, 11, 6,
     4, 3, 2, 12, 9, 5, 15, 10, 11, 14, 1, 7, 6, 0, 8, 13],
    [4, 11, 2, 14, 15, 0, 8, 13, 3, 12, 9, 7, 5, 10, 6, 1,
     13, 0, 11, 7, 4, 9, 1, 10, 14, 3, 5, 12, 2, 15, 8, 6,
     1, 4, 11, 13, 12, 3, 7, 14, 10, 15, 6, 8, 0, 5, 9, 2,
     6, 11, 13, 8, 1, 4, 10, 7, 9, 5, 0, 15, 14, 2, 3, 12],
    [13, 2, 8, 4, 6, 15, 11, 1, 10, 9, 3, 14, 5, 0, 12, 7,
     1, 15, 13, 8, 10, 3, 7, 4, 12, 5, 6, 11, 0, 14, 9, 2,
     7, 11, 4, 1, 9, 12, 14, 2, 0, 6, 10, 13, 15, 3, 5, 8,
     2, 1, 14, 7, 4, 10, 8, 13, 15, 12, 9, 0, 3, 5, 6, 11],
]


def _permute(block, table, in_bits):
    out = 0
    for pos in table:
        out = (out << 1) | ((block >> (in_bits - pos)) & 1)
    return out


def _des_key_schedule(key8):
    k = _permute(int.from_bytes(key8, "big"), _PC1, 64)
    c = (k >> 28) & 0xFFFFFFF
    d = k & 0xFFFFFFF
    subkeys = []
    for shift in _SHIFTS:
        c = ((c << shift) | (c >> (28 - shift))) & 0xFFFFFFF
        d = ((d << shift) | (d >> (28 - shift))) & 0xFFFFFFF
        subkeys.append(_permute((c << 28) | d, _PC2, 56))
    return subkeys


def _des_block(block, subkeys):
    b = _permute(block, _IP, 64)
    left = (b >> 32) & 0xFFFFFFFF
    right = b & 0xFFFFFFFF
    for sk in subkeys:
        e = _permute(right, _E, 32) ^ sk
        out = 0
        for i in range(8):
            six = (e >> (42 - 6 * i)) & 0x3F
            row = ((six & 0x20) >> 4) | (six & 1)
            col = (six >> 1) & 0xF
            out = (out << 4) | _SBOX[i][row * 16 + col]
        out = _permute(out, _P, 32)
        left, right = right, left ^ out
    return _permute((right << 32) | left, _FP, 64)


def vnc_auth_response(challenge, password):
    key = (password.encode("latin-1")[:8]).ljust(8, b"\x00")
    # VNC: use each key byte's bits in reverse order
    rev = bytes(int("{:08b}".format(b)[::-1], 2) for b in key)
    subkeys = _des_key_schedule(rev)
    out = b""
    for i in range(0, 16, 8):
        block = int.from_bytes(challenge[i:i + 8], "big")
        out += _des_block(block, subkeys).to_bytes(8, "big")
    return out


# ---------------------------------------------------------------- PNG writer

def write_png(path, width, height, rgb):
    raw = bytearray()
    stride = width * 3
    for y in range(height):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 6))
    png += chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


# ---------------------------------------------------------------- client

class VNCError(Exception):
    pass


class VNC(object):
    def __init__(self, host="127.0.0.1", port=5900, password="", timeout=15.0):
        self.host = host
        self.port = port
        self.password = password
        self.timeout = timeout
        self.width = 0
        self.height = 0
        self.name = ""
        self.sock = None

    # -- low level -------------------------------------------------
    def _recv_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise VNCError("connection closed by server")
            buf += chunk
        return buf

    def _read_u32(self):
        return struct.unpack(">I", self._recv_exact(4))[0]

    def connect(self):
        self.sock = socket.create_connection((self.host, self.port), self.timeout)
        self.sock.settimeout(self.timeout)
        version = self._recv_exact(12)
        if not version.startswith(b"RFB "):
            raise VNCError("not an RFB server: %r" % version)
        server_ver = tuple(int(x) for x in version[4:11].split(b"."))
        # Reply with the highest version we implement, capped to server's
        my_ver = min(server_ver, (3, 8))
        self.sock.sendall(b"RFB %03d.%03d\n" % my_ver)

        if my_ver >= (3, 7):
            n = self._recv_exact(1)[0]
            if n == 0:
                reason_len = self._read_u32()
                raise VNCError("server refused: %s" %
                               self._recv_exact(reason_len).decode("latin-1", "replace"))
            types = self._recv_exact(n)
            if 2 in types:
                sec = 2
            elif 1 in types:
                sec = 1
            else:
                raise VNCError("unsupported security types: %r" % list(types))
            self.sock.sendall(bytes([sec]))
        else:
            sec = self._read_u32()
            if sec == 0:
                reason_len = self._read_u32()
                raise VNCError("server refused: %s" %
                               self._recv_exact(reason_len).decode("latin-1", "replace"))

        if sec == 2:
            challenge = self._recv_exact(16)
            self.sock.sendall(vnc_auth_response(challenge, self.password))
        elif sec != 1:
            raise VNCError("unsupported security type %d" % sec)

        if my_ver >= (3, 8):
            result = self._read_u32()
            if result != 0:
                try:
                    reason_len = self._read_u32()
                    reason = self._recv_exact(reason_len).decode("latin-1", "replace")
                except Exception:
                    reason = "(no reason)"
                raise VNCError("authentication failed: %s" % reason)
        elif sec == 2:
            result = self._read_u32()
            if result != 0:
                raise VNCError("authentication failed")

        self.sock.sendall(b"\x01")  # shared
        self.width = struct.unpack(">H", self._recv_exact(2))[0]
        self.height = struct.unpack(">H", self._recv_exact(2))[0]
        pf = self._recv_exact(16)
        name_len = self._read_u32()
        self.name = self._recv_exact(name_len).decode("latin-1", "replace")
        self.server_pf = pf

        # NOTE: VMware's VNC server rejects SetPixelFormat ("Unsupported VNC
        # message from client"), so we keep the server's native format.
        # Expected: 32bpp, depth 24, little endian, BGRX (rshift 16/8/0).
        bpp, depth, big, true, rmax, gmax, bmax, rs, gs, bs = struct.unpack(
            ">BBBBHHHBBB", pf[:13])
        if (bpp, depth, true, rs, gs, bs) != (32, 24, 1, 16, 8, 0):
            raise VNCError("unexpected server pixel format: %s" % pf.hex())
        # Raw + DesktopSize
        self.sock.sendall(struct.pack(">BxH", 2, 2) + struct.pack(">i", 0) +
                          struct.pack(">i", -223))
        return self

    # -- messages --------------------------------------------------
    def _skip_message(self, mtype):
        if mtype == 1:  # SetColourMapEntries
            self._recv_exact(3)
            n = struct.unpack(">H", self._recv_exact(2))[0]
            self._recv_exact(6 * n)
        elif mtype == 2:  # Bell
            pass
        elif mtype == 3:  # ServerCutText
            self._recv_exact(3)
            n = self._read_u32()
            self._recv_exact(n)
        else:
            raise VNCError("unexpected server message type %d" % mtype)

    def capture_rgb(self, incremental=False):
        """Request a frame and return (w, h, rgb24 bytes). No PNG encoding."""
        req = struct.pack(">BBHHHH", 3, 1 if incremental else 0, 0, 0,
                          self.width, self.height)
        self.sock.sendall(req)
        rgb = bytearray(self.width * self.height * 3)
        updated = False
        while True:
            mtype = self._recv_exact(1)[0]
            if mtype != 0:
                self._skip_message(mtype)
                continue
            self._recv_exact(1)
            nrects = struct.unpack(">H", self._recv_exact(2))[0]
            for _ in range(nrects):
                x, y, w, h = struct.unpack(">HHHH", self._recv_exact(8))
                enc = struct.unpack(">i", self._recv_exact(4))[0]
                if enc == -223:  # DesktopSize
                    self.width, self.height = w, h
                    rgb = bytearray(self.width * self.height * 3)
                    continue
                if enc != 0:
                    raise VNCError("unsupported encoding %d" % enc)
                data = self._recv_exact(w * h * 4)
                if x == 0 and y == 0 and w == self.width and h == self.height:
                    rgb[0::3] = data[2::4]
                    rgb[1::3] = data[1::4]
                    rgb[2::3] = data[0::4]
                else:
                    for row in range(h):
                        src = row * w * 4
                        dst = ((y + row) * self.width + x) * 3
                        seg = data[src:src + w * 4]
                        rgb[dst:dst + w * 3:3] = seg[2::4]
                        rgb[dst + 1:dst + w * 3:3] = seg[1::4]
                        rgb[dst + 2:dst + w * 3:3] = seg[0::4]
                updated = True
            if updated:
                break
        return self.width, self.height, bytes(rgb)

    def capture_png(self, path, incremental=False):
        """Request a full frame, wait for it, write PNG. Returns (w, h, seconds)."""
        t0 = time.time()
        w, h, rgb = self.capture_rgb(incremental)
        write_png(path, w, h, rgb)
        return w, h, time.time() - t0

    # -- input -----------------------------------------------------
    def _pointer(self, mask, x, y):
        self.sock.sendall(struct.pack(">BBHH", 5, mask, x, y))

    def move(self, x, y):
        self._pointer(0, x, y)

    def click(self, x, y, button=1, duration=0.05):
        mask = {1: 1, 2: 2, 3: 4}[button]
        self.move(x, y)
        self._pointer(mask, x, y)
        time.sleep(duration)
        self._pointer(0, x, y)

    def mouse_down(self, x, y, button=1):
        self.move(x, y)
        self._pointer({1: 1, 2: 2, 3: 4}[button], x, y)

    def mouse_up(self, x, y, button=1):
        self._pointer(0, x, y)

    def _key(self, keysym, down):
        self.sock.sendall(struct.pack(">BBxxI", 4, 1 if down else 0, keysym))

    def key_down(self, keysym):
        self._key(keysym, True)

    def key_up(self, keysym):
        self._key(keysym, False)

    def press(self, keysym, delay=0.02):
        self._key(keysym, True)
        time.sleep(delay)
        self._key(keysym, False)

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None

    def __enter__(self):
        return self.connect()

    def __exit__(self, *exc):
        self.close()


# ---------------------------------------------------------------- keymap

NAMES = {
    "enter": 0xFF0D, "return": 0xFF0D, "tab": 0xFF09, "esc": 0xFF1B,
    "escape": 0xFF1B, "space": 0x20, "backspace": 0xFF08,
    "delete": 0xFFFF, "del": 0xFFFF, "insert": 0xFF63,
    "home": 0xFF50, "end": 0xFF57, "pageup": 0xFF55, "pagedown": 0xFF56,
    "left": 0xFF51, "up": 0xFF52, "right": 0xFF53, "down": 0xFF54,
    "shift": 0xFFE1, "ctrl": 0xFFE3, "control": 0xFFE3,
    "alt": 0xFFE9, "win": 0xFFEB, "super": 0xFFEB, "meta": 0xFFEB,
    "menu": 0xFF67, "capslock": 0xFFE5, "numlock": 0xFF7F,
    "print": 0xFF61, "scroll": 0xFF14, "pause": 0xFF13,
}
for _i in range(1, 13):
    NAMES["f%d" % _i] = 0xFFBE + _i - 1
for _c in range(ord("a"), ord("z") + 1):
    NAMES[chr(_c)] = _c
for _c in range(0, 10):
    NAMES[str(_c)] = ord(str(_c))

SHIFTED = {
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6",
    "&": "7", "*": "8", "(": "9", ")": "0",
    "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\",
    ":": ";", '"': "'", "<": ",", ">": ".", "?": "/", "~": "`",
}

SHIFT_L = 0xFFE1


def keysym_for(name):
    low = name.lower()
    if low in NAMES:
        return NAMES[low]
    if len(name) == 1:
        return ord(name)
    raise VNCError("unknown key name: %r" % name)


def press_combo(vnc, spec, delay=0.03):
    """spec like 'ctrl+a', 'alt+f4', 'enter', 'F2'."""
    parts = [p for p in spec.split("+") if p]
    keys = [keysym_for(p) for p in parts]
    for k in keys:
        vnc.key_down(k)
        time.sleep(delay)
    for k in reversed(keys):
        vnc.key_up(k)
        time.sleep(delay)


def type_text(vnc, text, delay=0.02):
    for ch in text:
        if ch == "\n":
            vnc.press(0xFF0D, delay)
            continue
        if ch == "\t":
            vnc.press(0xFF09, delay)
            continue
        if ch in SHIFTED:
            vnc.key_down(SHIFT_L)
            time.sleep(delay / 2)
            vnc.press(ord(SHIFTED[ch]), delay)
            vnc.key_up(SHIFT_L)
            time.sleep(delay / 2)
        elif ch.isalpha() and ch.isupper():
            vnc.key_down(SHIFT_L)
            time.sleep(delay / 2)
            vnc.press(ord(ch.lower()), delay)
            vnc.key_up(SHIFT_L)
            time.sleep(delay / 2)
        else:
            vnc.press(ord(ch), delay)
