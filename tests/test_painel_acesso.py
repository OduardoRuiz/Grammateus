"""Testes do login no painel e dos scripts de acesso. Tudo FALSO."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from grammateus.modulos.acesso.servicos import login, senha_e_totp
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.painel.acesso import COOKIE, pedido_suspeito
from grammateus.painel.app import criar_app
from scripts import configurar_acesso, redefinir_acesso
from scripts.popular_demo import popular

SENHA = "senha-falsa-de-teste-1"
SEGREDO = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
HOJE = date(2026, 12, 13)
JSON = {"Content-Type": "application/json"}


class Relogio:
    """Hora e epoch controlados pelo teste."""

    def __init__(self) -> None:
        self.agora = datetime(2026, 12, 13, 10, 0, 0)
        self.epoch = 1_800_000_000.0

    def avancar(self, segundos: float) -> None:
        self.agora += timedelta(seconds=segundos)
        self.epoch += segundos

    def codigo(self) -> str:
        return senha_e_totp.codigo_totp(SEGREDO, int(self.epoch // 30))


def _montar(configurar: bool = True, exigir: bool = True):
    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    with fabrica() as sessao:
        popular(sessao, HOJE)
        sessao.commit()
    relogio = Relogio()
    if configurar:
        with fabrica() as sessao:
            login.configurar(sessao, SENHA, SEGREDO, relogio.codigo(), relogio.agora, relogio.epoch)
            sessao.commit()
        relogio.avancar(30)  # o código do cadastro já foi usado
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"), limite_mensal=Decimal("7000"))
    app = criar_app(
        config, fabrica, hoje=lambda: HOJE, hosts_extras=["testserver"], exigir_acesso=exigir,
        agora=lambda: relogio.agora, epoch=lambda: relogio.epoch,
    )  # fmt: skip
    return TestClient(app, follow_redirects=False), relogio, fabrica


def _entrar(c, relogio, senha=SENHA, codigo=None):
    return c.post("/api/acesso/entrar", json={"senha": senha, "codigo": codigo or relogio.codigo()})


# ---------- fechado sem login ----------


@pytest.mark.parametrize("caminho", ["/api/mes", "/api/historico", "/api/categorias", "/api/chat/status", "/estaticos/painel.js", "/qualquer", "/api/acesso/sair-de-todas"])
def test_sem_login_tudo_responde_401(caminho):
    c, _, _ = _montar()
    r = c.get(caminho) if caminho != "/api/acesso/sair-de-todas" else c.post(caminho, json={})
    assert r.status_code == 401 and r.json() == {"erro": "não autenticado"}


def test_sem_login_a_pagina_inicial_manda_para_a_entrada():
    c, _, _ = _montar()
    r = c.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/entrar"


def test_sem_login_as_rotas_que_gravam_tambem_dao_401():
    c, _, _ = _montar()
    assert c.post("/api/reclassificar", json={"nome": "x", "categoria": "y", "confirmado": True}).status_code == 401
    assert c.post("/api/chat", json={"pergunta": "oi", "historico": []}).status_code == 401
    assert c.post("/api/chat/confirmar", json={"token": "x"}).status_code == 401


def test_sem_acesso_configurado_o_painel_continua_fechado_e_diz_como_configurar():
    c, _, _ = _montar(configurar=False)
    assert c.get("/api/mes").status_code == 401
    assert c.get("/api/acesso/estado").json() == {"exigido": True, "passkey": False, "configurado": False, "autenticado": False}
    r = c.post("/api/acesso/entrar", json={"senha": SENHA, "codigo": "123456"})
    assert r.status_code == 503 and "configurado" in r.json()["erro"]


def test_paginas_publicas_abrem_sem_login():
    c, _, _ = _montar()
    pagina = c.get("/entrar")
    assert pagina.status_code == 200 and "Código do app autenticador" in pagina.text
    for estatico in ("/estaticos/entrar.js", "/estaticos/painel.css", "/estaticos/logo.svg"):
        assert c.get(estatico).status_code == 200
    assert c.get("/estaticos/vendor/echarts.min.js").status_code == 401  # o resto continua fechado


def test_pagina_de_entrada_tem_cabecalhos_de_seguranca():
    c, _, _ = _montar()
    r = c.get("/entrar")
    assert r.headers["content-security-policy"].startswith("default-src 'self'") and r.headers["cache-control"] == "no-store"
    assert c.get("/api/mes").headers["x-frame-options"] == "DENY"  # também na resposta 401


# ---------- entrar ----------


def test_entrar_certo_abre_o_painel_e_o_cookie_e_seguro():
    c, relogio, _ = _montar()
    r = _entrar(c, relogio)
    assert r.status_code == 200 and r.json() == {"ok": True}
    cookie = r.headers["set-cookie"].lower()
    assert COOKIE in cookie and "httponly" in cookie and "samesite=strict" in cookie and "max-age=43200" in cookie
    assert "secure" not in cookie  # http local: sem Secure, senão o navegador não devolve
    assert c.get("/api/mes").status_code == 200 and c.get("/").status_code == 200


def test_cookie_ganha_secure_atras_do_https_do_tailscale():
    c, relogio, _ = _montar()
    r = c.post("/api/acesso/entrar", json={"senha": SENHA, "codigo": relogio.codigo()}, headers={"X-Forwarded-Proto": "https"})
    assert "secure" in r.headers["set-cookie"].lower()


def test_senha_errada_e_codigo_errado_dao_401_com_a_mesma_mensagem():
    c, relogio, _ = _montar()
    a = _entrar(c, relogio, senha=SENHA + "x")
    b = _entrar(c, relogio, codigo="000000")
    assert a.status_code == b.status_code == 401 and a.json() == b.json() == {"erro": "Credenciais inválidas."}
    assert "set-cookie" not in a.headers and c.get("/api/mes").status_code == 401


def test_codigo_reutilizado_e_recusado():
    c, relogio, _ = _montar()
    codigo = relogio.codigo()
    assert _entrar(c, relogio, codigo=codigo).status_code == 200
    outro = TestClient(c.app, follow_redirects=False)
    assert _entrar(outro, relogio, codigo=codigo).status_code == 401


def test_bloqueio_devolve_429_com_os_segundos():
    c, relogio, _ = _montar()
    for _ in range(5):
        assert _entrar(c, relogio, senha="errada-errada-1").status_code == 401
    r = _entrar(c, relogio)
    assert r.status_code == 429 and 1 <= r.json()["segundos"] <= 31 and "Muitas tentativas" in r.json()["erro"]
    relogio.avancar(40)
    assert _entrar(c, relogio).status_code == 200


def test_entrada_invalida_da_422_sem_repetir_o_valor():
    c, _, _ = _montar()
    for corpo in ({"senha": SENHA, "codigo": "12"}, {"senha": "", "codigo": "123456"}, {"senha": SENHA}, {"senha": SENHA, "codigo": "123456", "extra": 1}):
        r = c.post("/api/acesso/entrar", json=corpo)
        assert r.status_code == 422 and SENHA not in r.text


def test_cookie_adulterado_ou_inventado_nao_abre():
    c, relogio, _ = _montar()
    _entrar(c, relogio)
    valido = c.cookies.get(COOKIE)
    for ruim in (valido + "x", valido[:-2], "inventado", ""):
        c.cookies.clear()
        c.cookies.set(COOKIE, ruim)
        assert c.get("/api/mes").status_code == 401


def test_sessao_vence_em_12_horas():
    c, relogio, _ = _montar()
    _entrar(c, relogio)
    relogio.avancar(12 * 3600 - 5)
    assert c.get("/api/mes").status_code == 200
    relogio.avancar(10)
    assert c.get("/api/mes").status_code == 401
    assert c.get("/").status_code == 303


def test_sair_encerra_a_sessao_e_limpa_o_cookie():
    c, relogio, _ = _montar()
    _entrar(c, relogio)
    r = c.post("/api/acesso/sair", json={})
    assert r.status_code == 200 and COOKIE in r.headers["set-cookie"]
    assert c.get("/api/mes").status_code == 401


def test_sair_de_todas_derruba_os_outros_aparelhos():
    c, relogio, _ = _montar()
    _entrar(c, relogio)
    outro = TestClient(c.app, follow_redirects=False)
    relogio.avancar(30)
    _entrar(outro, relogio)
    assert outro.get("/api/mes").status_code == 200
    assert c.post("/api/acesso/sair-de-todas", json={}).json() == {"encerradas": 2}
    assert c.get("/api/mes").status_code == 401 and outro.get("/api/mes").status_code == 401


def test_estado_conta_a_historia_certa():
    c, relogio, _ = _montar()
    assert c.get("/api/acesso/estado").json() == {"exigido": True, "passkey": False, "configurado": True, "autenticado": False}
    _entrar(c, relogio)
    assert c.get("/api/acesso/estado").json()["autenticado"] is True


def test_sem_exigir_acesso_o_painel_abre_como_antes_mas_o_estado_avisa():
    c, _, _ = _montar(configurar=False, exigir=False)
    assert c.get("/api/mes").status_code == 200
    assert c.get("/api/acesso/estado").json() == {"exigido": False, "passkey": False, "configurado": False, "autenticado": True}


def test_nada_sensivel_aparece_nos_logs(caplog):
    c, relogio, _ = _montar()
    with caplog.at_level("DEBUG"):
        _entrar(c, relogio, senha="uma-senha-errada-xyz")
        _entrar(c, relogio)
        c.post("/api/acesso/sair", json={})
    texto = caplog.text
    assert "uma-senha-errada-xyz" not in texto and SENHA not in texto and SEGREDO not in texto


# ---------- pedidos que gravam (outro site, formato) ----------


def test_post_sem_json_e_recusado_mesmo_logado():
    c, relogio, _ = _montar()
    _entrar(c, relogio)
    r = c.post("/api/reclassificar", content="nome=x", headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 403 and r.json() == {"erro": "pedido recusado"}
    assert c.post("/api/acesso/sair", content="{}").status_code == 403  # sem Content-Type JSON


def test_post_de_outro_site_e_recusado_mesmo_logado():
    c, relogio, _ = _montar()
    _entrar(c, relogio)
    corpo = {"nome": "x", "categoria": "mercado", "confirmado": True}
    assert c.post("/api/reclassificar", json=corpo, headers={"Origin": "https://site-malicioso.example"}).status_code == 403
    assert c.post("/api/reclassificar", json=corpo, headers={"Origin": "null"}).status_code == 403
    assert c.post("/api/reclassificar", json=corpo, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.post("/api/reclassificar", json=corpo, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert c.post("/api/reclassificar", json=corpo, headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"}).status_code != 403
    assert c.post("/api/reclassificar", json=corpo, headers={"Origin": "http://localhost:8000"}).status_code != 403


def test_login_tambem_recusa_outro_site():
    c, relogio, _ = _montar()
    r = c.post("/api/acesso/entrar", json={"senha": SENHA, "codigo": relogio.codigo()}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and "set-cookie" not in r.headers


def test_leitura_nao_sofre_a_checagem_de_origem():
    c, relogio, _ = _montar()
    _entrar(c, relogio)
    assert c.get("/api/mes", headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}).status_code == 200


def test_pedido_suspeito_direto():
    class Url:
        def __init__(self, caminho):
            self.path = caminho

    class Req:
        def __init__(self, metodo, cab, caminho="/api/x"):
            self.method, self.headers, self.url = metodo, cab, Url(caminho)

    ok = {"content-type": "application/json; charset=utf-8"}
    assert not pedido_suspeito(Req("GET", {}), ["localhost"])
    assert not pedido_suspeito(Req("POST", ok), ["localhost"])
    assert not pedido_suspeito(Req("POST", {**ok, "origin": "http://localhost:1"}), ["localhost"])
    assert pedido_suspeito(Req("POST", {}), ["localhost"])
    assert pedido_suspeito(Req("DELETE", {"content-type": "text/plain"}), ["localhost"])
    assert pedido_suspeito(Req("PUT", {**ok, "origin": "http://outro"}), ["localhost"])
    assert pedido_suspeito(Req("POST", {**ok, "sec-fetch-site": "cross-site"}), ["localhost"])
    assert not pedido_suspeito(Req("POST", {**ok, "sec-fetch-site": "none"}), ["localhost"])
    binario = {"content-type": "application/octet-stream"}  # só o envio de arquivo pode ir assim
    assert not pedido_suspeito(Req("POST", binario, "/api/upload/previa"), ["localhost"])
    assert pedido_suspeito(Req("POST", binario, "/api/tarefas"), ["localhost"])
    assert pedido_suspeito(Req("POST", {"content-type": "text/plain"}, "/api/upload/previa"), ["localhost"])
    assert pedido_suspeito(Req("POST", {**binario, "origin": "http://outro"}, "/api/upload/previa"), ["localhost"])


def test_host_nao_permitido_continua_sendo_recusado_antes_do_login():
    c, _, _ = _montar()
    assert c.get("/api/mes", headers={"Host": "intruso.example"}).status_code == 400


# ---------- scripts ----------


def _cfg(tmp_path):
    return Configuracao(_env_file=None, pasta_dados=tmp_path)


def _script_configurar(cfg, senhas, codigos, epoch=1_800_000_000.0):
    fila = list(senhas)
    return configurar_acesso.main([], cfg, pedir_senha=lambda _: fila.pop(0), pedir_texto=lambda _: codigos.pop(0), epoch=lambda: epoch)


def test_script_configura_e_o_login_funciona(tmp_path, capsys, monkeypatch):
    cfg = _cfg(tmp_path)
    segredos = []
    real = senha_e_totp.gerar_segredo_totp
    monkeypatch.setattr(senha_e_totp, "gerar_segredo_totp", lambda: segredos.append(SEGREDO) or SEGREDO)
    epoch = 1_800_000_000.0
    codigo = senha_e_totp.codigo_totp(SEGREDO, int(epoch // 30))
    assert _script_configurar(cfg, [SENHA, SENHA], [codigo], epoch) == 0
    saida = capsys.readouterr().out
    assert SEGREDO in saida and "otpauth://" in saida and "Acesso criado" in saida and SENHA not in saida
    motor = criar_motor(cfg.caminho_banco)
    with criar_fabrica_sessao(motor)() as s:
        assert login.configurado(s)
        assert login.entrar(s, SENHA, senha_e_totp.codigo_totp(SEGREDO, int(epoch // 30) + 1), datetime(2026, 12, 18), epoch + 30)
    assert real  # o gerador verdadeiro não foi alterado fora do teste


def test_script_recusa_senhas_diferentes_senha_fraca_e_codigo_errado(tmp_path, capsys, monkeypatch):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(senha_e_totp, "gerar_segredo_totp", lambda: SEGREDO)
    assert _script_configurar(cfg, [SENHA, SENHA + "x"], []) == 1 and "diferentes" in capsys.readouterr().out
    assert _script_configurar(cfg, ["curta"], []) == 1 and "12" in capsys.readouterr().out
    assert _script_configurar(cfg, [SENHA, SENHA], ["000000"]) == 1 and "autenticador" in capsys.readouterr().out
    with criar_fabrica_sessao(criar_motor(cfg.caminho_banco))() as s:
        assert not login.configurado(s)


def test_script_nao_configura_duas_vezes(tmp_path, capsys, monkeypatch):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(senha_e_totp, "gerar_segredo_totp", lambda: SEGREDO)
    epoch = 1_800_000_000.0
    codigo = senha_e_totp.codigo_totp(SEGREDO, int(epoch // 30))
    assert _script_configurar(cfg, [SENHA, SENHA], [codigo], epoch) == 0
    capsys.readouterr()
    assert _script_configurar(cfg, [SENHA, SENHA], [codigo], epoch) == 1 and "já está configurado" in capsys.readouterr().out


def test_script_configurar_uso_errado_cancelamento_e_erro_inesperado(tmp_path, capsys):
    cfg = _cfg(tmp_path)
    assert configurar_acesso.main(["x"], cfg) == 2

    def cancela(_):
        raise EOFError

    assert configurar_acesso.main([], cfg, pedir_senha=cancela) == 1 and "cancelado" in capsys.readouterr().out

    def quebra(_):
        raise RuntimeError("detalhe-secreto")

    assert configurar_acesso.main([], cfg, pedir_senha=quebra) == 1
    saida = capsys.readouterr().out
    assert "RuntimeError" in saida and "detalhe-secreto" not in saida


def test_script_redefinir_pede_confirmacao_e_apaga(tmp_path, capsys, monkeypatch):
    cfg = _cfg(tmp_path)
    assert redefinir_acesso.main([], cfg, pedir_texto=lambda _: "x") == 0 and "nada a apagar" in capsys.readouterr().out
    monkeypatch.setattr(senha_e_totp, "gerar_segredo_totp", lambda: SEGREDO)
    epoch = 1_800_000_000.0
    assert _script_configurar(cfg, [SENHA, SENHA], [senha_e_totp.codigo_totp(SEGREDO, int(epoch // 30))], epoch) == 0
    capsys.readouterr()
    assert redefinir_acesso.main([], cfg, pedir_texto=lambda _: "redefinir") == 1  # tem de ser exatamente REDEFINIR
    assert "Não apaguei nada" in capsys.readouterr().out
    with criar_fabrica_sessao(criar_motor(cfg.caminho_banco))() as s:
        assert login.configurado(s)
    assert redefinir_acesso.main([], cfg, pedir_texto=lambda _: " REDEFINIR ") == 0
    with criar_fabrica_sessao(criar_motor(cfg.caminho_banco))() as s:
        assert not login.configurado(s)


def test_script_redefinir_uso_errado_e_cancelamento(tmp_path, capsys):
    cfg = _cfg(tmp_path)
    assert redefinir_acesso.main(["x"], cfg) == 2

    def cancela(_):
        raise KeyboardInterrupt

    epoch = 1_800_000_000.0
    import grammateus.modulos.acesso.servicos.senha_e_totp as m

    m_gerar = m.gerar_segredo_totp
    m.gerar_segredo_totp = lambda: SEGREDO
    try:
        _script_configurar(cfg, [SENHA, SENHA], [m.codigo_totp(SEGREDO, int(epoch // 30))], epoch)
    finally:
        m.gerar_segredo_totp = m_gerar
    capsys.readouterr()
    assert redefinir_acesso.main([], cfg, pedir_texto=cancela) == 1 and "cancelado" in capsys.readouterr().out


def test_o_script_do_painel_exige_acesso_no_banco_real_e_nao_na_demo(tmp_path):
    from scripts import painel as cmd_painel

    cfg = Configuracao(_env_file=None, pasta_dados=tmp_path)
    motor = criar_motor(cfg.caminho_banco)
    criar_tabelas(motor)
    app, _ = cmd_painel.preparar([], cfg)
    assert TestClient(app, base_url="http://localhost").get("/api/mes").status_code == 401  # banco real: fechado sem login
    demo = tmp_path / "demo"
    demo.mkdir()
    motor_demo = criar_motor(demo / "banco_demo.sqlite")
    criar_tabelas(motor_demo)
    app_demo, _ = cmd_painel.preparar(["--demo"], cfg)
    assert TestClient(app_demo, base_url="http://localhost").get("/api/acesso/estado").json()["exigido"] is False


# ---------- reforço pós-mutação ----------


def test_senha_de_um_caractere_chega_ate_a_conferencia_e_da_401():
    c, relogio, _ = _montar()
    r = _entrar(c, relogio, senha="x")
    assert r.status_code == 401  # o formato aceita; quem recusa é a conferência da senha


def test_sair_responde_ok():
    c, relogio, _ = _montar()
    _entrar(c, relogio)
    assert c.post("/api/acesso/sair", json={"x": 1}).status_code == 422  # corpo sem campos: nada extra
    assert c.post("/api/acesso/sair", json={}).json() == {"ok": True}
