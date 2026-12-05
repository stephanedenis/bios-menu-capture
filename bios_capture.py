#!/usr/bin/env python3
"""bios-capture — capture automatique et sans doublon des écrans d'un BIOS (VGA-USB).

Chaque écran stable et nouveau est archivé sous un nom tiré de son empreinte perceptuelle :
  captures/<hash>.png     image nettoyée (palette réduite, noir sur gris)
  captures/<hash>.txt     texte OCR trié (ligne, colonne, texte)
  captures/<hash>.json    blocs OCR complets (boîtes, textes, scores)
  captures/manifest.json  index cumulatif (hash, date, nb de blocs, texte)

Usage :
  python bios_capture.py --device /dev/video5 --out captures
  python bios_capture.py --device /dev/video5 --out captures --no-ocr

Prérequis :
  pip install rapidocr-onnxruntime pillow numpy
"""
import argparse, ctypes, fcntl, hashlib, json, mmap, os, select, struct, sys, time
import numpy as np
from PIL import Image

# --- V4L2 ---
S_FMT=0xC0D05605; REQBUFS=0xC0145608; QUERYBUF=0xC0585609
QBUF=0xC058560F; DQBUF=0xC0585611; STREAMON=0x40045612; STREAMOFF=0x40045613

class TV(ctypes.Structure): _fields_=[("s",ctypes.c_long),("u",ctypes.c_long)]
class TC(ctypes.Structure):
    _fields_=[("t",ctypes.c_uint32),("f",ctypes.c_uint32),("fr",ctypes.c_uint8),("se",ctypes.c_uint8),
              ("mi",ctypes.c_uint8),("ho",ctypes.c_uint8),("ub",ctypes.c_uint8*4)]
class BUF(ctypes.Structure):
    _fields_=[("i",ctypes.c_uint32),("t",ctypes.c_uint32),("by",ctypes.c_uint32),("fl",ctypes.c_uint32),
              ("fi",ctypes.c_uint32),("ts",TV),("tc",TC),("sq",ctypes.c_uint32),("mem",ctypes.c_uint32),
              ("off",ctypes.c_uint32),("pad",ctypes.c_uint32),("len",ctypes.c_uint32),
              ("r2",ctypes.c_uint32),("fd",ctypes.c_int32)]
class PIX(ctypes.Structure):
    _fields_=[("w",ctypes.c_uint32),("h",ctypes.c_uint32),("pf",ctypes.c_uint32),("fi",ctypes.c_uint32),
              ("bpl",ctypes.c_uint32),("si",ctypes.c_uint32),("cs",ctypes.c_uint32),("pr",ctypes.c_uint32),
              ("fl",ctypes.c_uint32),("yc",ctypes.c_uint32),("qu",ctypes.c_uint32),("xf",ctypes.c_uint32)]
class FMT(ctypes.Structure):
    _fields_=[("t",ctypes.c_uint32),("p",ctypes.c_uint32),("pix",PIX),("raw",ctypes.c_uint8*152)]
class REQ(ctypes.Structure):
    _fields_=[("c",ctypes.c_uint32),("t",ctypes.c_uint32),("m",ctypes.c_uint32),("r",ctypes.c_uint32*2)]

def fourcc(s): return struct.unpack("<I", s.encode())[0]

def open_stream(dev, w, h):
    fd = os.open(dev, os.O_RDWR)
    fmt = FMT(); fmt.t = 1; fmt.pix.w = w; fmt.pix.h = h; fmt.pix.pf = fourcc("YUYV"); fmt.pix.fi = 1
    fcntl.ioctl(fd, S_FMT, fmt)
    req = REQ(1, 1, 1, (0, 0)); fcntl.ioctl(fd, REQBUFS, req)
    buf = BUF(); buf.t = 1; buf.mem = 1; buf.i = 0; fcntl.ioctl(fd, QUERYBUF, buf)
    mm = mmap.mmap(fd, buf.len, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=buf.off)
    fcntl.ioctl(fd, QBUF, buf); fcntl.ioctl(fd, STREAMON, ctypes.c_int(1))
    return fd, mm, buf

def grab(fd, mm, buf, need, timeout=0.5):
    if not select.select([fd], [], [], timeout)[0]:
        return None
    fcntl.ioctl(fd, DQBUF, buf); data = bytes(mm[:buf.by]); fcntl.ioctl(fd, QBUF, buf)
    return data if len(data) >= need else None

def rgb_from(data, w, h):
    a = np.frombuffer(data, np.uint8).reshape(h, w // 2, 4).astype(np.int32)
    def conv(y, u, v):
        c = y - 16; d = u - 128; e = v - 128
        return (np.clip((298*c + 409*e + 128) >> 8, 0, 255),
                np.clip((298*c - 100*d - 208*e + 128) >> 8, 0, 255),
                np.clip((298*c + 516*d + 128) >> 8, 0, 255))
    r0, g0, b0 = conv(a[:, :, 0], a[:, :, 1], a[:, :, 3])
    r1, g1, b1 = conv(a[:, :, 2], a[:, :, 1], a[:, :, 3])
    out = np.empty((h, w, 3), np.uint8)
    out[:, 0::2, 0] = r0; out[:, 0::2, 1] = g0; out[:, 0::2, 2] = b0
    out[:, 1::2, 0] = r1; out[:, 1::2, 1] = g1; out[:, 1::2, 2] = b1
    return out

# Palette VGA/EGA 16 couleurs (couleurs d'origine d'un BIOS texte).
VGA_PALETTE = np.array([
    (0, 0, 0), (0, 0, 170), (0, 170, 0), (0, 170, 170),
    (170, 0, 0), (170, 0, 170), (170, 85, 0), (170, 170, 170),
    (85, 85, 85), (85, 85, 255), (85, 255, 85), (85, 255, 255),
    (255, 85, 85), (255, 85, 255), (255, 255, 85), (255, 255, 255),
], dtype=np.uint8)

def build_vga_lut():
    i = np.arange(32768)
    r = ((i >> 10) & 31) * 8 + 4; g = ((i >> 5) & 31) * 8 + 4; b = (i & 31) * 8 + 4
    cols = np.stack([r, g, b], axis=1).astype(int)
    d = ((cols[:, None, :] - VGA_PALETTE[None, :, :].astype(int)) ** 2).sum(axis=2)
    return VGA_PALETTE[np.argmin(d, axis=1)]

VGA_LUT = build_vga_lut()

def render_image(rgb, mono, threshold, bg):
    """Couleurs VGA 16 par défaut ; noir sur gris 2 niveaux si mono."""
    if mono:
        dark = rgb.astype(int).sum(axis=2) < threshold
        return Image.fromarray(np.where(dark[:, :, None], 0, bg).astype(np.uint8).repeat(3, axis=2))
    idx = (((rgb[:, :, 0].astype(np.uint16)) >> 3) << 10) | \
          (((rgb[:, :, 1].astype(np.uint16)) >> 3) << 5) | \
          ((rgb[:, :, 2].astype(np.uint16)) >> 3)
    return Image.fromarray(VGA_LUT[idx])

def phash(data, w, h, size):
    y = np.frombuffer(data, np.uint8).reshape(h, w // 2, 4)[:, :, 0]
    small = np.asarray(Image.fromarray(y).resize(size, Image.BILINEAR))
    return hashlib.sha256((small < 110).astype(np.uint8).tobytes()).hexdigest()

def main():
    ap = argparse.ArgumentParser(description="Capture automatique des écrans d'un BIOS (VGA-USB).")
    ap.add_argument("--device", default="/dev/video5")
    ap.add_argument("--out", default="captures")
    ap.add_argument("--width", type=int, default=800)
    ap.add_argument("--height", type=int, default=600)
    ap.add_argument("--settle", type=float, default=0.7, help="secondes de stabilité avant OCR")
    ap.add_argument("--warmup", type=int, default=20, help="trames jetées au démarrage")
    ap.add_argument("--hash-size", default="80x60")
    ap.add_argument("--threshold", type=int, default=300, help="somme RGB max du texte sombre")
    ap.add_argument("--bg", type=int, default=158, help="gris de fond de l'image nettoyée")
    ap.add_argument("--mono", action="store_true", help="noir sur gris 2 niveaux au lieu des couleurs VGA")
    ap.add_argument("--no-ocr", action="store_true")
    args = ap.parse_args()
    hw = [int(v) for v in args.hash_size.lower().split("x")]
    size = (hw[0], hw[1])
    W, H = args.width, args.height
    os.makedirs(args.out, exist_ok=True)
    manifest_path = os.path.join(args.out, "manifest.json")
    manifest = json.load(open(manifest_path)) if os.path.exists(manifest_path) else {}
    fd, mm, buf = open_stream(args.device, W, H)
    for _ in range(args.warmup):
        grab(fd, mm, buf, W * H * 2, 2.0)
    engine = None
    if not args.no_ocr:
        from rapidocr_onnxruntime import RapidOCR
        engine = RapidOCR()
    print(f"bios-capture prêt sur {args.device} ({W}x{H}) — capture dans {args.out}/", flush=True)
    stable, since, last, n = None, time.time(), None, 0
    try:
        while True:
            data = grab(fd, mm, buf, W * H * 2)
            if data is None:
                continue
            h = phash(data, W, H, size)
            if h != stable:
                stable, since = h, time.time()
                continue
            if time.time() - since < args.settle or h == last:
                continue
            rgb = rgb_from(data, W, H)
            img = render_image(rgb, args.mono, args.threshold, args.bg)
            blocks = []
            if engine is not None:
                res, _ = engine(np.asarray(img.convert("RGB")), use_det=True, use_cls=False, use_rec=True)
                for box, text, score in (res or []):
                    blocks.append({"box": [[float(p[0]), float(p[1])] for p in box], "text": text, "score": float(score)})
            base = os.path.join(args.out, h)
            img.save(base + ".png")
            lines = []
            if blocks:
                ordered = sorted(blocks, key=lambda b: (round(min(p[1] for p in b["box"]) / 12), min(p[0] for p in b["box"])))
                lines = [f"{int(min(p[1] for p in b['box'])):4d} {int(min(p[0] for p in b['box'])):4d}  {b['text']}" for b in ordered]
                open(base + ".txt", "w").write("\n".join(lines) + "\n")
                json.dump(blocks, open(base + ".json", "w"), ensure_ascii=False, indent=1)
            manifest[h] = {"file": h, "date": time.strftime("%Y-%m-%dT%H:%M:%S"), "blocks": len(blocks),
                           "text": " ".join(b["text"] for b in blocks)[:2000]}
            json.dump(manifest, open(manifest_path, "w"), ensure_ascii=False, indent=1)
            last = h; n += 1
            print(f"\n===== {h} ({len(blocks)} blocs) =====\n" + "\n".join(lines), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        fcntl.ioctl(fd, STREAMOFF, ctypes.c_int(1)); os.close(fd)
        print(f"\n{n} écrans capturés dans {args.out}/", flush=True)

if __name__ == "__main__":
    main()
