class RivexError(Exception):
    """Exceção base de domínio do Rivex."""


class ErroConfiguracao(RivexError):
    """Erro de configuração ou variáveis de ambiente ausentes."""


class ErroAutenticacao(RivexError):
    """Erro de autenticação nos serviços externos."""
