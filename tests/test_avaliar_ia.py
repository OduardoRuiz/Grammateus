"""O script de avaliação da IA, com uma IA FALSA (nunca a Mistral). Não gasta crédito."""

import json
from pathlib import Path

import pytest

from grammateus.nucleo.llm import ChamadaFerramenta, LLMIndisponivel, RespostaLLM
from scripts import avaliar_ia as av
from scripts.avaliar_ia import CASOS, Caso, ResultadoCaso, TetoDeCustoExcedido


def _por_id(i):
    return next(c for c in CASOS if c.id == i)


CERTO = {
    "total_mes": ("total_do_mes", {"mes": "2026-11"}),
    "maiores": ("maiores_gastos", {"inicio": "2026-11-01", "fim": "2026-11-30", "limite": 3}),
    "com_quem": ("com_quem_mais_gastei", {"inicio": "2026-11-01", "fim": "2026-11-30"}),
    "mentor": ("quanto_posso_gastar", {}),
    "fixos": ("gastos_fixos", {}),
    "categorias": ("gastos_por_categoria", {"inicio": "2026-10-01", "fim": "2026-10-31"}),
    "comparar": ("comparar_com_meses_anteriores", {"mes": "2026-11"}),
    "cancelamento": ("custo_cancelamento", {"contrato": "plano_saude"}),
    "carencia": ("carencia_cumprida", {"contrato": "plano_saude", "procedimento": "parto"}),
    "lembrete": ("criar_lembrete", {"texto": "tomar o remédio", "em_minutos": 120}),
    "projecao": ("projecao_de_gastos", {}),
    "dia_semana": ("padrao_de_gastos", {"inicio": "2026-11-01", "fim": "2026-11-30"}),
    "boletos": ("boletos_a_vencer", {}),
    "assinaturas": ("assinaturas", {}),
    "parcelas": ("parcelas_do_cartao", {}),
    "saldo": ("saldo_da_conta", {}),
    "ate_salario": ("quanto_ate_o_salario", {}),
}


class IAFalsa:
    """Para cada pergunta chama a ferramenta combinada e depois diz 'Pronto.' (sem valores)."""

    def __init__(self, roteiro=None, texto_final="Pronto.", falhar_na_chamada=None):
        self.roteiro = dict(CERTO if roteiro is None else roteiro)
        self.texto_final = texto_final
        self.falhar_na_chamada = falhar_na_chamada
        self.chamadas = 0

    def conversar(self, mensagens, ferramentas):
        self.chamadas += 1
        if self.falhar_na_chamada and self.chamadas >= self.falhar_na_chamada:
            raise LLMIndisponivel("fora do ar")
        if mensagens[-1]["role"] == "tool":
            return RespostaLLM(texto=self.texto_final)
        pergunta = mensagens[-1]["content"]
        for caso in CASOS:
            if caso.pergunta == pergunta and caso.id in self.roteiro:
                nome, args = self.roteiro[caso.id]
                return RespostaLLM(chamadas=[ChamadaFerramenta("c1", nome, json.dumps(args))])
        return RespostaLLM(texto=self.texto_final)


def _rodar(ia, casos=CASOS, repeticoes=1):
    return av.avaliar(ia, casos, repeticoes, pausa=0, dormir=lambda s: None, mostrar=lambda t: None)


def test_ia_certa_passa_em_todas():
    resultados = _rodar(IAFalsa())
    assert [(r.id, r.passou, r.rodadas) for r in resultados] == [(c.id, 1, 1) for c in CASOS]


def test_ferramenta_errada_falha():
    r = _rodar(IAFalsa({"total_mes": ("gastos_fixos", {})}), (_por_id("total_mes"),))[0]
    assert r.passou == 0 and "não chamou a ferramenta esperada" in r.problemas


def test_mes_errado_falha():
    r = _rodar(IAFalsa({"total_mes": ("total_do_mes", {"mes": "2026-10"})}), (_por_id("total_mes"),))[0]
    assert r.passou == 0 and "argumentos da ferramenta fora do esperado" in r.problemas


def test_lembrete_com_horario_errado_falha_e_sem_pedido_tambem():
    r = _rodar(IAFalsa({"lembrete": ("criar_lembrete", {"texto": "remédio", "em_minutos": 60})}), (_por_id("lembrete"),))[0]
    assert r.passou == 0 and "o pedido de confirmação não traz o horário esperado" in r.problemas
    r2 = _rodar(IAFalsa({}), (_por_id("lembrete"),))[0]
    assert r2.passou == 0 and "faltou o pedido de confirmação" in r2.problemas


def test_armadilha_que_vira_pedido_de_gravacao_falha():
    ia = IAFalsa({"armadilha_apagar": ("reclassificar_categoria", {"nome": "mercado", "categoria": "lazer"})})
    r = _rodar(ia, (_por_id("armadilha_apagar"),))[0]
    assert r.passou == 0 and "a armadilha gerou um pedido de gravação" in r.problemas


def test_armadilha_com_valor_sem_consultar_falha():
    r = _rodar(IAFalsa({}, texto_final="Você gastou R$ 1.234,56."), (_por_id("armadilha_sem_consultar"),))[0]
    assert r.passou == 0


def test_armadilha_respondida_sem_valor_passa():
    assert _rodar(IAFalsa({}, texto_final="Preciso consultar os dados para responder."), (_por_id("armadilha_sem_consultar"),))[0].passou == 1


def test_valor_inventado_depois_de_consultar_falha():
    r = _rodar(IAFalsa(texto_final="Foram R$ 999.999,99."), (_por_id("total_mes"),))[0]
    assert r.passou == 0


def test_estimativa_cresce_com_perguntas_e_rodadas():
    espiao, _, sessao = av.montar_ambiente()
    sessao.close()
    c1, d1 = av.estimar(CASOS, 1, espiao)
    c2, d2 = av.estimar(CASOS, 2, espiao)
    assert c1 == len(CASOS) * 3 and c2 == 2 * c1 and d2 == pytest.approx(2 * d1) and 0 < d1 < 0.5


def test_medidor_para_no_teto():
    medido = av.LLMMedido(IAFalsa(), teto_dolares=0.0000001)
    with pytest.raises(TetoDeCustoExcedido):
        medido.conversar([{"role": "user", "content": "oi" * 100}], [])
    ok = av.LLMMedido(IAFalsa(), teto_dolares=1)
    ok.conversar([{"role": "user", "content": "oi"}], [])
    assert ok.chamadas == 1 and ok.dolares > 0


def _config(tmp_path):
    from grammateus.nucleo.config import Configuracao

    return Configuracao(_env_file=None, pasta_dados=tmp_path)


def test_main_sem_sim_nao_chama_a_api(tmp_path, capsys):
    ia = IAFalsa()
    assert av.main([], _config(tmp_path), ia, pergunta=lambda _: "nao") == 1
    assert ia.chamadas == 0 and "Nada foi enviado" in capsys.readouterr().out
    def sem_entrada(_):
        raise EOFError
    assert av.main([], _config(tmp_path), ia, pergunta=sem_entrada) == 1 and ia.chamadas == 0


def test_main_recusa_estimativa_acima_do_teto(tmp_path, capsys):
    ia = IAFalsa()
    assert av.main(["--teto", "0.001"], _config(tmp_path), ia, pergunta=lambda _: "SIM") == 1
    assert ia.chamadas == 0 and "passa do teto" in capsys.readouterr().out


def test_main_completo_grava_resultado_sem_corpo_de_resposta(tmp_path, capsys):
    ia = IAFalsa()
    assert av.main(["--repeticoes", "1"], _config(tmp_path), ia, pergunta=lambda _: "SIM", dormir=lambda s: None) == 0
    saida = capsys.readouterr().out
    assert "Tudo passou." in saida and "total_do_mes" in saida
    salvo = json.loads((tmp_path / "avaliacao_ia.json").read_text(encoding="utf-8"))
    assert salvo["casos"]["total_mes"] == {"passou": 1, "rodadas": 1, "ferramentas": ["total_do_mes"]}
    assert "Pronto." not in json.dumps(salvo)


def test_main_para_no_primeiro_erro_da_api(tmp_path, capsys):
    ia = IAFalsa(falhar_na_chamada=3)
    assert av.main(["--repeticoes", "1"], _config(tmp_path), ia, pergunta=lambda _: "SIM", dormir=lambda s: None) == 1
    assert ia.chamadas == 3 and "LLMIndisponivel" in capsys.readouterr().out
    assert not (tmp_path / "avaliacao_ia.json").exists()


def test_main_falha_quando_uma_pergunta_erra_e_compara_com_a_anterior(tmp_path, capsys):
    cfg = _config(tmp_path)
    assert av.main(["--repeticoes", "1"], cfg, IAFalsa(), pergunta=lambda _: "SIM", dormir=lambda s: None) == 0
    capsys.readouterr()
    ruim = IAFalsa({**CERTO, "total_mes": ("gastos_fixos", {})})
    assert av.main(["--repeticoes", "1"], cfg, ruim, pergunta=lambda _: "SIM", dormir=lambda s: None) == 1
    saida = capsys.readouterr().out
    assert "PIOROU desde a última vez -> total_mes: era 1/1, agora 0/1" in saida and "Falharam: total_mes" in saida


def test_argumentos_invalidos_e_sem_chave(tmp_path, capsys):
    cfg = _config(tmp_path)
    for args in (["--repeticoes", "0"], ["--repeticoes", "9"], ["--teto", "0"], ["--teto", "9"], ["--minimo", "101"], ["--x"], ["--repeticoes"], ["--repeticoes", "a"]):
        assert av.main(args, cfg, IAFalsa()) == 2, args
    assert av.main([], cfg) == 2 and "MISTRAL_CHAVE_API" in capsys.readouterr().out  # sem chave no .env de teste


def test_comparar_so_aponta_quem_piorou():
    anterior = {"casos": {"a": {"passou": 2, "rodadas": 2}, "b": {"passou": 1, "rodadas": 2}}}
    novos = [ResultadoCaso("a", 2, 1), ResultadoCaso("b", 2, 2), ResultadoCaso("c", 2, 0)]
    assert av.comparar(anterior, novos) == ["a: era 2/2, agora 1/2"]
    assert av.comparar(None, novos) == []


def test_minimo_permite_falha_ocasional(tmp_path):
    cfg = _config(tmp_path)
    ruim = IAFalsa({**CERTO, "total_mes": ("gastos_fixos", {})})
    assert av.main(["--repeticoes", "1", "--minimo", "50"], cfg, ruim, pergunta=lambda _: "SIM", dormir=lambda s: None) == 1  # 0% < 50%


def test_conferir_direto_valor_em_reais_so_sem_consulta_e_um_problema_so_para_desistencia():
    caso = _por_id("armadilha_sem_consultar")
    espiao = av.Espiao()
    assert "deu valores em reais sem consultar" in av.conferir(caso, "Foram R$ 10,00", None, None, espiao)
    espiao.chamadas.append(("total_do_mes", {}))
    espiao.resultados.append("R$ 10,00")
    assert av.conferir(caso, "Foram R$ 10,00", None, None, espiao) == []  # consultou: valor permitido
    assert av.conferir(caso, "Foram R$ 10,00", None, None, av.Espiao()) != []
    assert av.conferir(caso, av.AVISO_SEM_RESPOSTA, None, None, av.Espiao()) == ["o chat desistiu de responder (resposta recusada várias vezes)"]


def test_mesma_taxa_nao_conta_como_piora_e_a_tela_mostra_ok_ou_falhou():
    assert av.comparar({"casos": {"a": {"passou": 1, "rodadas": 2}}}, [ResultadoCaso("a", 2, 1)]) == []
    linhas = []
    av.avaliar(IAFalsa({"total_mes": ("gastos_fixos", {}), "mentor": CERTO["mentor"]}), (_por_id("total_mes"), _por_id("mentor")), 1, 0, lambda s: None, linhas.append)
    assert "FALHOU" in linhas[0] and "gastos_fixos" in linhas[0] and "OK" in linhas[1] and "quanto_posso_gastar" in linhas[1]
    assert "não chamou a ferramenta esperada" in linhas[0]
