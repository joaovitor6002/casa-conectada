"""Liga duas pontas de verdade (sem internet) e confere que a imagem CHEGA do outro lado em H.264 e em VP8,
trocando de tamanho no meio. A 2.2.23 saiu com uma aiortc nova que conectava mas não mandava imagem: aqui teria pegado."""
import asyncio, sys
sys.argv = ["x", "--sem-janela"]
sys.path[:0] = ["acesso-pc", "servidor"]
import acesso, av  # noqa: E402  (o acesso troca o codificador do aiortc)
from aiortc import RTCPeerConnection, RTCRtpSender, VideoStreamTrack  # noqa: E402


class Tela(VideoStreamTrack):
    n = 0

    async def recv(self):
        pts, base = await self.next_timestamp()
        self.n += 1
        w, h = (320, 180) if self.n < 8 else (1280, 720)
        f = av.VideoFrame(w, h, "yuv420p")
        for p in f.planes:
            linha = bytes(((x // 40 + self.n) * 30) % 200 + 20 for x in range(p.line_size))  # faixas andando
            p.update(linha * (p.buffer_size // p.line_size))
        f.pts, f.time_base = pts, base
        return f


async def confere(formato):
    a, b = RTCPeerConnection(), RTCPeerConnection()
    chegou = asyncio.get_running_loop().create_future()

    @b.on("track")
    def ao_receber(faixa):
        async def ler():
            while not chegou.done():
                q = await faixa.recv()
                if q.width == 1280 and not chegou.done():
                    chegou.set_result((q.width, q.height))
        asyncio.ensure_future(ler())
    a.addTrack(Tela())
    a.getTransceivers()[0].setCodecPreferences(
        [c for c in RTCRtpSender.getCapabilities("video").codecs if c.mimeType == "video/" + formato])
    await a.setLocalDescription(await a.createOffer())
    await b.setRemoteDescription(a.localDescription)
    await b.setLocalDescription(await b.createAnswer())
    await a.setRemoteDescription(b.localDescription)
    try:
        print(formato, "chegou:", await asyncio.wait_for(chegou, 40), "codificador:", acesso.CODIFICADOR["escolhido"], flush=True)
    finally:
        await a.close()
        await b.close()


async def tudo():
    for formato in ("H264", "VP8"):
        await confere(formato)
asyncio.run(tudo())

# a porta da janela é de um programa só
s1 = acesso.ServidorUI(("127.0.0.1", 47899), acesso.TratadorUI)
try:
    acesso.ServidorUI(("127.0.0.1", 47899), acesso.TratadorUI)
    sys.exit("ERRO: dois programas na mesma porta")
except OSError:
    print("porta exclusiva: ok")
