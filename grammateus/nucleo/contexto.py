"""O que uma ferramenta recebe ao ser executada: banco, 'hoje' e configuração.

'Hoje' vem sempre de fora (do chat), nunca de dentro dos serviços, e nunca da IA.
"""

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from grammateus.nucleo.config import Configuracao


@dataclass(frozen=True)
class Contexto:
    """Sessão do banco, data de hoje, configuração e (opcional) embeddings, passados às ferramentas."""

    sessao: Session
    hoje: date
    config: Configuracao
    embeddings: Any = None  # ClienteEmbeddings, se houver chave da API (usado pela busca nos contratos)
