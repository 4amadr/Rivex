class RivexError(Exception):
    """Exceção base de domínio do Rivex."""


class ErroConfiguracao(RivexError):
    """Erro de configuração ou variáveis de ambiente ausentes."""


class ErroAutenticacao(RivexError):
    """Erro de autenticação nos serviços externos."""


class ErroValidacaoResposta(RivexError):
    """Erro da camada anti-corrupção ao validar resposta HTTP de serviços externos."""
