"""Confere o controle virtual num Windows de verdade: pluga, aperta A e lê pelo XInput (como um jogo leria)."""
import ctypes, sys, time
sys.path.insert(0, "acesso-pc")
import controle

ok, motivo = controle.disponivel()
print("disponível:", ok, motivo)
if not ok:
    sys.exit(0 if "driver" in motivo.lower() else 1)  # sem driver o programa avisa direitinho: tudo bem


class Estado(ctypes.Structure):
    _fields_ = [("pacote", ctypes.c_uint), ("botoes", ctypes.c_ushort), ("lt", ctypes.c_ubyte), ("rt", ctypes.c_ubyte),
                ("lx", ctypes.c_short), ("ly", ctypes.c_short), ("rx", ctypes.c_short), ("ry", ctypes.c_short)]


xinput = ctypes.WinDLL("xinput1_4")
c = controle.ControleVirtual()
time.sleep(1.5)
c.atualizar({"b": 0x1000, "rt": 1, "lx": -1, "ly": 0.5})
time.sleep(0.5)
achou = False
for i in range(4):
    e = Estado()
    if xinput.XInputGetState(i, ctypes.byref(e)) == 0:
        print(f"controle {i}: botões=0x{e.botoes:04X} rt={e.rt} lx={e.lx} ly={e.ly}")
        achou = achou or (e.botoes & 0x1000 and e.rt == 255 and e.lx == -32767)
c.fechar()
print("RESULTADO:", "ok" if achou else "falhou")
sys.exit(0 if achou else 1)
