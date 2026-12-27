"""Testa por dentro as funções que não dá pra ver só abrindo as telas: código no login, lembretes, visita, conta de luz, modo jogo."""
import json, os, sys, tempfile, time
from datetime import datetime, timedelta
from pathlib import Path
from werkzeug.security import generate_password_hash
dados = Path(tempfile.mkdtemp())
os.environ["CASA_DADOS"] = str(dados)
h = generate_password_hash("abc12345", method="pbkdf2:sha256:1000")
(dados / "usuarios.json").write_text(json.dumps({"ana": {"hash": h, "papel": "admin"}, "bia": {"hash": h, "papel": "usuario"}, "caio": {"hash": h, "papel": "admin"}}))
(dados / "dispositivos.json").write_text(json.dumps([{"id": "tv1", "nome": "TV", "ip": "127.0.0.1", "tipo": "tv"}, {"id": "tv2", "nome": "TV 2", "ip": "127.0.0.2", "tipo": "tv"},
                                                     {"id": "pc1", "nome": "PC", "ip": "127.0.0.3", "tipo": "notebook"}]))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "servidor"))
import servidor as S
S.notificar = lambda *a, **k: avisos.append(a)
avisos, c = [], S.app.test_client()


def entrar(u="ana", **k):
    r = c.post("/api/login", json=dict(usuario=u, senha="abc12345", **k))
    S.tentativas_login.clear()
    return r


def como(u):
    return {"Authorization": "Bearer " + S.serializador.dumps({"u": u})}


# --- código de 6 dígitos
A, B = como("ana"), como("bia")
assert entrar().get_json()["token"]
assert c.post("/api/eu/codigo", json={"acao": "novo", "senha": "errada"}, headers=A).status_code == 400
seg = c.post("/api/eu/codigo", json={"acao": "novo", "senha": "abc12345"}, headers=A).get_json()["segredo"]
assert S.codigo_do_momento("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 1) == "287082"  # vetor oficial (RFC 6238)
assert entrar().get_json().get("token"), "sem confirmar, ainda não pode exigir o código"
agora = int(time.time() // 30)
r = c.post("/api/eu/codigo", json={"acao": "confirmar", "codigo": S.codigo_do_momento(seg, agora)}, headers=A).get_json()
reservas = r["reservas"]
assert len(reservas) == 8 and seg not in (dados / "usuarios.json").read_text()
assert entrar().get_json() == {"precisa_codigo": True}
assert entrar(codigo=S.codigo_do_momento(seg, agora)).status_code == 401, "o mesmo código não pode valer duas vezes"
r = entrar(codigo=S.codigo_do_momento(seg, int(time.time() // 30) + 1), confiar=True).get_json()
assert r["token"] and r["confianca"]
assert entrar(confianca=r["confianca"]).get_json().get("token")
assert entrar("caio", confianca=r["confianca"]).get_json().get("token")
assert entrar(confianca="mentira").get_json() == {"precisa_codigo": True}
assert entrar(codigo=reservas[0]).get_json().get("token") and entrar(codigo=reservas[0]).status_code == 401
for _ in range(12):
    ultimo = entrar(codigo="000000").status_code
assert ultimo == 429, "muitos códigos errados têm que travar, mesmo trocando de IP"
S._codigo_errado.clear()
S.mesclar_estado({"usuarios": {}, "apagados": {}}, False)
assert S.usuarios_brutos()["ana"]["dois_fatores"], "a sincronização não pode apagar o código"
assert c.put("/api/usuarios/ana", json={"tirar_codigo": True}, headers=A).status_code == 200 and S.ler_usuarios()["ana"].get("dois_fatores")
assert c.put("/api/usuarios/ana", json={"tirar_codigo": True}, headers=como("caio")).status_code == 200 and not S.ler_usuarios()["ana"].get("dois_fatores")

# --- lembretes
def t(txt):
    return datetime.strptime(txt, "%Y-%m-%d %H:%M").timestamp()


def prox(rep, de, agora, dia=None):
    return datetime.fromtimestamp(S.proxima_vez({"quando": t(de), "repetir": rep, "dia": dia}, t(agora))).strftime("%Y-%m-%d %H:%M")


assert prox("uteis", "2026-12-25 07:00", "2026-12-25 07:01") == "2026-12-28 07:00"
assert prox("mensal", "2027-01-31 08:00", "2027-01-31 08:00", 31) == "2027-02-28 08:00"
assert prox("mensal", "2027-02-28 08:00", "2027-02-28 08:00", 31) == "2027-03-31 08:00"
assert prox("mensal", "2026-12-10 08:00", "2026-12-10 08:00", 10) == "2027-01-10 08:00"
assert prox("anual", "2028-02-29 08:00", "2028-02-29 08:00", 29) == "2029-02-28 08:00"
assert prox("semanal", "2026-12-01 08:00", "2026-12-26 08:00") == "2026-12-29 08:00"
assert S.proxima_vez({"quando": 1, "repetir": ""}, 2) is None
q = datetime.now() + timedelta(hours=30)
r = c.post("/api/lembretes", json={"texto": "prova", "quando": q.strftime("%Y-%m-%d %H:%M"), "antes": 1440, "todos": True, "repetir": "semanal"}, headers=A).get_json()
assert r["itens"][0]["texto"] == "prova"
assert c.get("/api/lembretes", headers=B).get_json()["itens"][0]["meu"] is False
c.post("/api/lembretes", json={"acao": "apagar", "id": r["itens"][0]["id"]}, headers=B)
assert S.verificar_lembretes(time.time()) == []
assert c.get("/api/resumo", headers=B).get_json()["lembretes"][0]["texto"] == "prova"
adiantado = S.verificar_lembretes(q.timestamp() - 86000)
assert [x[1] for x in adiantado] == [True] and S.verificar_lembretes(q.timestamp() - 85000) == []
assert [x[1] for x in S.verificar_lembretes(q.timestamp() + 1)] == [False]
assert len(S.ler_json(S.ARQ_LEMBRETES, [])) == 1, "o que repete continua na lista"
S.disparar_lembrete(adiantado[0][0], True)
assert "Amanhã: prova" in avisos[-1][0] and avisos[-1][2] == "todos"

# --- visita
feitos = []
S.executar_passo = lambda p, *a: (feitos.append(p), (True, "", "", 200))[1]
assert c.post("/api/visitas", json={"tvs": ["tv1"], "horas": 3}, headers=B).status_code == 403
assert c.post("/api/visitas", json={"tvs": ["pc1"], "horas": 3}, headers=A).status_code == 400
v = c.post("/api/visitas", json={"nome": "Pedro<b>", "tvs": ["tv1"], "horas": 3}, headers=A).get_json()["itens"][0]
V = {"X-Visita": v["caminho"].split("#")[1]}
assert c.get("/api/visita", headers=V).get_json()["tvs"] == [{"id": "tv1", "nome": "TV"}]
cmd = lambda **k: c.post("/api/visita/comando", json=k, headers=V).status_code
assert cmd(tv="tv1", comando="HOME") == 200 and cmd(tv="tv2", comando="HOME") == 404 and cmd(tv="tv1", comando="SETTINGS") == 403
assert cmd(tv="tv1", pacote="com.android.tv.settings") == 403 and cmd(tv="tv1", pacote="com.netflix.ninja") == 200 and len(feitos) == 2
assert c.get("/api/dispositivos", headers={"Authorization": "Bearer " + V["X-Visita"]}).status_code == 401, "visita não entra no site"
assert c.get("/api/visita", headers={"X-Visita": "x"}).status_code == 401
c.delete("/api/visitas/" + v["id"], headers=A)
assert c.get("/api/visita", headers=V).status_code == 401
assert c.get("/visita").status_code == 200

# --- conta de luz
S.aparelho_respondendo = lambda d: d["id"] == "pc1"
S.estado_uso_tv["agora"]["tv1"] = {"ligada": True}
S.contar_energia()
S._ultima_conta[0] -= 180
S.contar_energia()
e = c.post("/api/energia", json={"tarifa": "1,00"}, headers=A).get_json()
assert {i["id"]: i["horas"] for i in e["itens"]} == {"tv1": 0.1, "pc1": 0.1, "tv2": 0.0}, e
assert c.post("/api/energia", json={"tarifa": "nan"}, headers=A).status_code == 400
assert c.post("/api/energia", json={"aparelho": "tv1", "watts": "150"}, headers=A).get_json()["itens"][0]["watts"] == 150
assert c.post("/api/energia", json={"tarifa": 1}, headers=B).status_code == 403

# --- modo jogo
pedidos = []
S.pedir_acao_pc = lambda a, acao, *r: (pedidos.append(acao), (True, "ok"))[1]
S.time.sleep = lambda s: None
assert c.post("/api/jogo", json={"acao": "ligar"}, headers=A).status_code == 502
assert c.post("/api/jogo", json={"acao": "salvar", "pc": "pc1", "tv": "tv1", "hdmi": 2, "tela_cheia": True}, headers=A).status_code == 200
assert c.post("/api/jogo", json={"acao": "ligar"}, headers=A).get_json()["ligado"] and S.jogando("ana") and not S.jogando("bia")
assert not c.post("/api/jogo", json={"acao": "parar"}, headers=A).get_json()["ligado"] and pedidos == ["steam", "steam_sair"]
assert c.get("/api/jogo", headers=A).get_json()["config"]["hdmi"] == 2 and S.TECLAS["TV_INPUT_HDMI_2"] == 244
# --- TVs que mudam de IP (o caso real: Smart TV Pro = quarto, Smart TV = sala)
rede, S.fechar_shell, S.ip_da_rede = {}, lambda a: None, lambda: "192.168.0.5"
S.porta_aberta = lambda ip, porta, limite=0.7: porta == 5555 and ip in rede
S.conectar = lambda alvo: (True, "")
S.ler_identidade = lambda alvo: rede.get(alvo.split(":")[0]) and dict(rede[alvo.split(":")[0]], mac="")
S.tabela_arp = lambda: {ip: "AA:AA:AA:AA:AA:" + i["serial"][-2:].upper() for ip, i in rede.items()}
PRO, SALA = {"serial": "PRO01", "modelo": "Smart TV Pro"}, {"serial": "SALA02", "modelo": "Smart TV"}
def montar(q, s, rg=True):
    S._ja_vistos.clear()
    S.conexoes.clear()
    S.salvar_json(S.ARQ_DISPOSITIVOS, [dict(q, id="q", nome="Quarto", tipo="tv"), dict(s, id="s", nome="Sala", tipo="tv"), {"id": "n", "nome": "PC", "tipo": "notebook", "ip": "192.168.0.9"}])
    S.salvar_json(S.ARQ_RG_TVS, [dict(PRO, id="q"), dict(SALA, id="s")] if rg else [])
ip_de = lambda i: S.achar_dispositivo(i)["ip"]
montar(dict(SALA, ip="192.168.0.8"), dict(SALA, ip="192.168.0.8"))  # cadastro estragado como estava no PC dele
rede["192.168.0.9"] = PRO
assert S.achar_tvs_perdidas() == ["Quarto: 192.168.0.8 → 192.168.0.9"], "a Smart TV Pro tem que virar a do quarto sozinha"
assert S.achar_dispositivo("q")["serial"] == "PRO01" and S.achar_dispositivo("q")["mac"] and ip_de("n") == "192.168.0.9"
rede["192.168.0.3"] = SALA
S.achar_tvs_perdidas()
assert (ip_de("q"), ip_de("s")) == ("192.168.0.9", "192.168.0.3")
rede.clear(); rede.update({"192.168.0.3": PRO, "192.168.0.9": SALA})  # o roteador trocou uma pela outra
S.identificar_aparelho("192.168.0.3:5555"); S.identificar_aparelho("192.168.0.9:5555")
assert (ip_de("q"), ip_de("s")) == ("192.168.0.3", "192.168.0.9")
montar(dict(ip="192.168.0.20", modelo="Smart TV Pro"), dict(ip="192.168.0.21", modelo="Smart TV"), rg=False)  # sem número nenhum: vai pelo modelo
rede.clear(); rede["192.168.0.30"] = PRO
assert S.achar_tvs_perdidas() and ip_de("q") == "192.168.0.30" and ip_de("s") == "192.168.0.21"
montar(dict(PRO, ip="192.168.0.20"), dict(SALA, ip="192.168.0.21"))
rede.clear(); rede["192.168.0.40"] = {"serial": "OUTRA", "modelo": "Smart TV"}  # TV nova, mesmo modelo: não pode roubar o lugar da sala
assert S.achar_tvs_perdidas() == [] and ip_de("s") == "192.168.0.21"
r = c.post("/api/procurar", headers=A).get_json()
assert r["encontrados"][0]["cadastrado"] is None and {x["id"] for x in r["sem_par"]} == {"q", "s"}
assert c.post("/api/procurar/vincular", json={"ip": "192.168.0.40", "id": "s"}, headers=A).status_code == 200  # a pessoa mandou: vale
assert {x["id"]: x["serial"] for x in S.ler_json(S.ARQ_RG_TVS, [])} == {"q": "PRO01", "s": "OUTRA"}
assert c.get("/api/dispositivos/status", headers=A).get_json()["ips"]["s"] == "192.168.0.40"
print("FUNÇÕES OK")
os._exit(0)
