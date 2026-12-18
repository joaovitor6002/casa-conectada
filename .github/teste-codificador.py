"""Confere o codificador de vídeo trocando de tamanho (o que acontece logo que a pessoa entra)."""
import fractions, os, sys
sys.argv = ["x", "--sem-janela"]
sys.path[:0] = ["acesso-pc", "servidor"]
import acesso, av
from aiortc.codecs import h264
enc, total = h264.H264Encoder(), 0
for i, (w, hh) in enumerate([(320, 180)] * 3 + [(1280, 720)] * 10 + [(640, 360)] * 3):
    f = av.VideoFrame(w, hh, "yuv420p")
    for p in f.planes:
        p.update(os.urandom(p.buffer_size))
    f.pts, f.time_base = i * 3000, fractions.Fraction(1, 90000)
    pacotes, _ = enc.encode(f, force_keyframe=(i == 0))
    total += sum(len(x) for x in pacotes)
print("codificador:", acesso.CODIFICADOR["escolhido"], "bytes:", total)
sys.exit(0 if total > 10000 else 1)
