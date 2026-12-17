"""Base dos erros de negócio: o chat devolve a mensagem deles à IA para ela explicar ao dono."""


class ErroDeNegocio(Exception):
    """Erro esperado de uma regra de negócio (período inválido, nome não achado...)."""
