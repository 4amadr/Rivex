from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest

from src.rivex.domain.exceptions import ErroAutenticacao
from src.rivex.environments.discadores.Callix.token_manager import GerenciadorTokensCallix


@contextmanager
def _fake_conn(_settings=None):
    yield MagicMock()


class TestGerenciadorTokensCallix:
    def test_listar_pendentes_retorna_clientes_sem_expor_tokens(self):
        mock_cat = MagicMock()
        mock_cat.listar_pendentes_sem_token.return_value = [
            {
                "id": 100042,
                "equipe": "datateck2contech",
                "url": "https://datateck2contech.callix.com.br",
                "token_status": "missing",
            }
        ]
        gestor = GerenciadorTokensCallix()

        with (
            patch("src.rivex.environments.discadores.Callix.token_manager.conexao_rivex", _fake_conn),
            patch(
                "src.rivex.environments.discadores.Callix.token_manager.DatabaseClientesCallix",
                return_value=mock_cat,
            ),
        ):
            pendentes = gestor.listar_pendentes()

        assert len(pendentes) == 1
        assert pendentes[0]["equipe"] == "datateck2contech"
        assert pendentes[0]["token_status"] == "missing"
        assert "token" not in pendentes[0]

    def test_cadastrar_token_rejeita_token_invalido_sem_gravar_no_banco(self):
        mock_cat = MagicMock()
        mock_cat.obter_cliente_por_equipe.return_value = {
            "id": 100042,
            "equipe": "datateck2contech",
            "url": "https://datateck2contech.callix.com.br",
            "ativo": True,
            "token_status": "missing",
        }
        validador = MagicMock(side_effect=ErroAutenticacao("HTTP 401"))
        gestor = GerenciadorTokensCallix(validador_token=validador)

        with (
            patch("src.rivex.environments.discadores.Callix.token_manager.conexao_rivex", _fake_conn),
            patch(
                "src.rivex.environments.discadores.Callix.token_manager.DatabaseClientesCallix",
                return_value=mock_cat,
            ),
            pytest.raises(ErroAutenticacao, match="401"),
        ):
            gestor.cadastrar_token("datateck2contech", "tok-invalido")

        validador.assert_called_once_with("https://datateck2contech.callix.com.br", "tok-invalido")
        mock_cat.atualizar_token_cliente.assert_not_called()

    def test_cadastrar_token_valido_persiste_e_nao_retorna_segredo(self):
        mock_cat = MagicMock()
        mock_cat.obter_cliente_por_equipe.return_value = {
            "id": 100042,
            "equipe": "datateck2contech",
            "url": "https://datateck2contech.callix.com.br",
            "ativo": True,
            "token_status": "missing",
        }
        mock_cat.atualizar_token_cliente.return_value = True
        validador = MagicMock(return_value=True)
        gestor = GerenciadorTokensCallix(validador_token=validador)

        with (
            patch("src.rivex.environments.discadores.Callix.token_manager.conexao_rivex", _fake_conn),
            patch(
                "src.rivex.environments.discadores.Callix.token_manager.DatabaseClientesCallix",
                return_value=mock_cat,
            ),
        ):
            res = gestor.cadastrar_token("datateck2contech", "tok-valido-123")

        validador.assert_called_once_with("https://datateck2contech.callix.com.br", "tok-valido-123")
        mock_cat.atualizar_token_cliente.assert_called_once_with("datateck2contech", "tok-valido-123")
        assert res["equipe"] == "datateck2contech"
        assert res["token_status"] == "valid"
        assert res["verified_at"] is not None
        assert "token" not in res

    def test_cadastrar_token_levanta_erro_para_equipe_inexistente(self):
        mock_cat = MagicMock()
        mock_cat.obter_cliente_por_equipe.return_value = None
        gestor = GerenciadorTokensCallix(validador_token=MagicMock())

        with (
            patch("src.rivex.environments.discadores.Callix.token_manager.conexao_rivex", _fake_conn),
            patch(
                "src.rivex.environments.discadores.Callix.token_manager.DatabaseClientesCallix",
                return_value=mock_cat,
            ),
            pytest.raises(ValueError, match="não encontrada"),
        ):
            gestor.cadastrar_token("equipe_desconhecida", "tok-123")

    def test_auditar_tokens_ativos_classifica_validos_invalidos_e_erros(self):
        mock_cat = MagicMock()
        mock_cat.consultar_view.return_value = [
            {"id": 1, "cliente": "cli_ok", "url": "https://cliok.callix.com.br", "token": "t1"},
            {"id": 2, "cliente": "cli_401", "url": "https://cli401.callix.com.br", "token": "t2"},
            {"id": 3, "cliente": "cli_err", "url": "https://clierr.callix.com.br", "token": "t3"},
        ]

        def _fake_validador(url, _tok):
            if "cli401" in url:
                raise ErroAutenticacao("HTTP 401")
            if "clierr" in url:
                raise RuntimeError("timeout")
            return True

        gestor = GerenciadorTokensCallix(validador_token=_fake_validador)
        with (
            patch("src.rivex.environments.discadores.Callix.token_manager.conexao_rivex", _fake_conn),
            patch(
                "src.rivex.environments.discadores.Callix.token_manager.DatabaseClientesCallix",
                return_value=mock_cat,
            ),
        ):
            rel = gestor.auditar_tokens_ativos()

        assert [c["equipe"] for c in rel["validos"]] == ["cli_ok"]
        assert [c["equipe"] for c in rel["invalidos"]] == ["cli_401"]
        assert [c["equipe"] for c in rel["erros"]] == ["cli_err"]
