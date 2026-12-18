"""Erros do painel compartilhados pelas rotas que gravam texto digitado ou arquivos."""

from grammateus.nucleo.erros import ErroDeNegocio


class AnonimizacaoIndisponivel(ErroDeNegocio):
    """Sem valores ANON__ no .env não dá para gravar texto digitado nem importar arquivos."""

    status_http = 503


class TextoBloqueado(ErroDeNegocio):
    """A anonimização barrou o conteúdo (falha fechada): nada foi gravado."""
