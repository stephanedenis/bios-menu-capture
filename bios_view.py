#!/usr/bin/env python3
"""bios_view — visionneuse web du BIOS (VGA-USB) : image live + OCR, sans écran local.

Usage :
  python bios_view.py --device /dev/video5 --port 8080
  puis ouvrir http://<machine>:8080/ depuis n'importe quel navigateur.

Options : --mono (noir sur gris), --out captures (archive des écrans), --host 0.0.0.0.
"""
import argparse, io, os, threading, time
import numpy as np
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from PIL import Image
from bios_capture import open_stream, grab, rgb_from, render_image, phash

STATE = {"jpeg": None, "text": "OCR en attente…", "hash": None, "n": 0}
HERE = os.path.dirname(os.path.abspath(__file__))


def capture_loop(args):
    from rapidocr_onnxruntime import RapidOCR
    fd, mm, buf = open_stream(args.device, args.width, args.height)
    need = args.width * args.height * 2
    for _ in range(args.warmup):
        grab(fd, mm, buf, need, 2.0)
    engine = RapidOCR()
    hs = [int(v) for v in args.hash_size.lower().split("x")]
    size = (hs[0], hs[1])
    os.makedirs(args.out, exist_ok=True)
    stable, since, last = None, time.time(), None
    while True:
        data = grab(fd, mm, buf, need)
        if data is None:
            continue
        rgb = rgb_from(data, args.width, args.height)
        img = render_image(rgb, args.mono, args.threshold, args.bg)
        b = io.BytesIO(); img.save(b, "JPEG", quality=85)
        STATE["jpeg"] = b.getvalue()
        h = phash(data, args.width, args.height, size)
        if h != stable:
            stable, since = h, time.time()
            continue
        if time.time() - since < args.settle or h == last:
            continue
        res, _ = engine(np.asarray(img.convert("RGB")), use_det=True, use_cls=False, use_rec=True)
        blocks = sorted(((min(p[1] for p in bb), min(p[0] for p in bb), t) for bb, t, c in (res or [])),
                        key=lambda r: (round(r[0] / 12), r[1]))
        txt = "\n".join(f"{int(y):4d} {int(x):4d}  {t}" for y, x, t in blocks)
        if not txt:
            continue
        STATE["text"] = txt; STATE["hash"] = h; STATE["n"] += 1; last = h
        img.save(os.path.join(args.out, h + ".png"))
        open(os.path.join(args.out, h + ".txt"), "w").write(txt + "\n")
        print(f"[{time.strftime('%H:%M:%S')}] écran {h[:12]} ({len(blocks)} blocs)", flush=True)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/frame.jpg"):
            j = STATE["jpeg"]
            if not j:
                self.send_error(503, "pas encore d'image"); return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(j)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers(); self.wfile.write(j)
        elif self.path.startswith("/text"):
            t = STATE["text"].encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(t)))
            self.end_headers(); self.wfile.write(t)
        else:
            html = open(os.path.join(HERE, "view.html"), "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers(); self.wfile.write(html)

    def log_message(self, *a):
        pass


def main():
    ap = argparse.ArgumentParser(description="Visionneuse web du BIOS (VGA-USB) : image live + OCR.")
    ap.add_argument("--device", default="/dev/video5")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--width", type=int, default=800)
    ap.add_argument("--height", type=int, default=600)
    ap.add_argument("--settle", type=float, default=0.7)
    ap.add_argument("--warmup", type=int, default=20)
    ap.add_argument("--hash-size", default="80x60")
    ap.add_argument("--threshold", type=int, default=300)
    ap.add_argument("--bg", type=int, default=158)
    ap.add_argument("--out", default="captures")
    ap.add_argument("--mono", action="store_true")
    args = ap.parse_args()
    threading.Thread(target=capture_loop, args=(args,), daemon=True).start()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"visionneuse web sur http://{args.host}:{args.port}/ (device {args.device})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
