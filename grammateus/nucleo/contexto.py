"""O que uma ferramenta recebe ao ser executada: banco, 'hoje' e configuração.

'Hoje' vem sempre de fora (do chat), nunca de dentro dos serviços, e nunca da IA.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from grammateus.nucleo.config import Configuracao


@dataclass(frozen=True)
class Contexto:
    """Sessão do banco, data de hoje e configuração, passados às ferramentas."""

    sessao: Session
    hoje: date
    config: Configuracao
