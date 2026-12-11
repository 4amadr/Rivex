from __future__ import annotations

from unittest.mock import MagicMock, patch

from src.rivex.config.settings import DatabaseSettings, carregar_settings
from src.rivex.database.config_database import ConexaoDatabaseRivex
from src.rivex.database.database_raw.raw_data import _abrir_conexao_raw


class TestCloudDatabaseSslConfig:
    def test_carregar_settings_sslmode_padrao_e_customizado(self, monkeypatch):
        monkeypatch.setattr("src.rivex.config.settings.load_dotenv", lambda *a, **kw: None)
        monkeypatch.setenv("HOST_DB", "aws-0-sa-east-1.pooler.supabase.com")
        monkeypatch.setenv("PORT_DB", "5432")
        monkeypatch.setenv("DATABASE_CONTECH", "postgres")
        monkeypatch.setenv("USER_DB", "postgres.ref")
        monkeypatch.setenv("SENHA_DB", "segredo")
        monkeypatch.delenv("SSLMODE_DB", raising=False)

        settings_padrao = carregar_settings()
        assert settings_padrao.db is not None
        assert settings_padrao.db.sslmode == "prefer"

        monkeypatch.setenv("SSLMODE_DB", "require")
        settings_ssl = carregar_settings()
        assert settings_ssl.db is not None
        assert settings_ssl.db.sslmode == "require"

    def test_conexao_database_rivex_repassa_sslmode_de_settings_e_env(self, monkeypatch):
        db_settings = DatabaseSettings(
            host="aws-0-sa-east-1.pooler.supabase.com",
            port=5432,
            database="postgres",
            user="postgres.ref",
            password="segredo",
            sslmode="require",
        )
        with patch.object(ConexaoDatabaseRivex, "abrir_banco", return_value=(MagicMock(), MagicMock())):
            conn_settings = ConexaoDatabaseRivex(db_settings=db_settings)
            assert conn_settings._config["sslmode"] == "require"

            monkeypatch.setattr("src.rivex.database.config_database.load_dotenv", lambda *a, **kw: None)
            monkeypatch.setenv("HOST_DB", "localhost")
            monkeypatch.setenv("DATABASE_CONTECH", "contech_data")
            monkeypatch.setenv("USER_DB", "postgres")
            monkeypatch.setenv("SENHA_DB", "123")
            monkeypatch.setenv("SSLMODE_DB", "verify-full")

            conn_env = ConexaoDatabaseRivex()
            assert conn_env._config["sslmode"] == "verify-full"

    def test_abrir_conexao_raw_repassa_sslmode_para_psycopg2(self, monkeypatch):
        db_settings = DatabaseSettings(
            host="aws-0-sa-east-1.pooler.supabase.com",
            port=5432,
            database="postgres",
            user="postgres.ref",
            password="segredo",
            sslmode="require",
        )
        with patch("src.rivex.database.database_raw.raw_data.psycopg2.connect") as mock_connect:
            _abrir_conexao_raw(db_settings=db_settings)
            mock_connect.assert_called_once_with(
                host="aws-0-sa-east-1.pooler.supabase.com",
                database="postgres",
                user="postgres.ref",
                password="segredo",
                port=5432,
                sslmode="require",
            )

        monkeypatch.setattr("src.rivex.database.database_raw.raw_data.load_dotenv", lambda *a, **kw: None)
        monkeypatch.setenv("HOST_DB", "localhost")
        monkeypatch.setenv("DATABASE_CONTECH", "contech_data")
        monkeypatch.setenv("USER_DB", "postgres")
        monkeypatch.setenv("SENHA_DB", "123")
        monkeypatch.setenv("PORT_DB", "5432")
        monkeypatch.setenv("SSLMODE_DB", "require")

        with patch("src.rivex.database.database_raw.raw_data.psycopg2.connect") as mock_connect:
            _abrir_conexao_raw()
            mock_connect.assert_called_once_with(
                host="localhost",
                database="contech_data",
                user="postgres",
                password="123",
                port="5432",
                sslmode="require",
            )

    def test_carregar_settings_permite_senha_db_vazia_para_trust_local(self, monkeypatch):
        monkeypatch.setattr("src.rivex.config.settings.load_dotenv", lambda *a, **kw: None)
        monkeypatch.setenv("HOST_DB", "localhost")
        monkeypatch.setenv("PORT_DB", "5432")
        monkeypatch.setenv("DATABASE_CONTECH", "contech_data")
        monkeypatch.setenv("USER_DB", "postgres")
        monkeypatch.setenv("SENHA_DB", "")

        settings = carregar_settings()
        assert settings.db is not None
        assert settings.db.host == "localhost"
        assert settings.db.database == "contech_data"
        assert settings.db.user == "postgres"
        assert settings.db.password == ""
