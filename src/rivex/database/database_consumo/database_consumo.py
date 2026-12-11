from __future__ import annotations

from datetime import date, datetime
from typing import Any, Mapping, Optional

import psycopg2

from src.rivex.config.settings import DatabaseSettings
from src.rivex.database.config_database import ConexaoDatabaseRivex, conexao_rivex
from src.rivex.utils.logging_config import LoadLogger

SCHEMA_CONSUMO = "consumo"
TABELA_DESEMPENHO_CLIENTE = "desempenho_cliente"
TABELA_DESEMPENHO_OPERADOR = "desempenho_operador"


def _normalizar_data(valor: Any) -> date:
    if valor is None or valor == "":
        return date.today()
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    return date.fromisoformat(str(valor).strip())


def _extrair_payload_consumo(
    pacote: Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not isinstance(pacote, Mapping):
        raise TypeError("O argumento 'pacote' deve ser um mapeamento (dict).")

    cliente = str(
        pacote.get("cliente")
        or pacote.get("equipe")
        or pacote.get("operacao")
        or ""
    ).strip()
    if not cliente:
        raise ValueError("Campo 'cliente' obrigatório no pacote.")

    discador = str(pacote.get("discador") or "").strip()
    if not discador:
        raise ValueError("Campo 'discador' obrigatório no pacote.")

    tech = int(pacote.get("tech") or 0)
    data_ref = _normalizar_data(pacote.get("data"))

    chamadas_bruto = pacote.get("chamadas")
    if chamadas_bruto is None:
        chamadas_bruto = pacote.get("totais") or 0

    aceitas_bruto = pacote.get("aceitas")
    if aceitas_bruto is None:
        aceitas_bruto = pacote.get("completas") or 0

    operadores_contratados_bruto = pacote.get("operadores_contratados")
    if operadores_contratados_bruto is None:
        operadores_contratados_bruto = len(pacote.get("operadores_ativos") or [])

    rota_cliente = (
        pacote.get("rota_cliente")
        if "rota_cliente" in pacote
        else pacote.get("rota")
    )

    dados_cliente = {
        "tech": tech,
        "cliente": cliente,
        "discador": discador,
        "data": data_ref,
        "chamadas": int(chamadas_bruto),
        "aceitas": int(aceitas_bruto),
        "recusadas": int(pacote.get("recusadas") or 0),
        "abandonadas": int(pacote.get("abandonadas") or 0),
        "agressividade": float(pacote.get("agressividade") or 0.0),
        "operadores_contratados": int(operadores_contratados_bruto),
        "rota_cliente": str(rota_cliente).strip() if rota_cliente else None,
    }

    agentes_brutos = pacote.get("agentes")
    if agentes_brutos is None:
        agentes_brutos = pacote.get("operadores") or []

    dados_operadores: list[dict[str, Any]] = []
    for item in agentes_brutos:
        item_dict = item.model_dump() if hasattr(item, "model_dump") else dict(item)
        nome_operador = str(
            item_dict.get("nome_operador") or item_dict.get("nome_agente") or ""
        ).strip()
        if not nome_operador:
            continue

        chamada_aceita_bruto = item_dict.get("chamada_aceita")
        if chamada_aceita_bruto is None:
            chamada_aceita_bruto = item_dict.get("chamadas_agente") or 0

        operador_id_bruto = item_dict.get("operador_id")
        operador_id = (
            str(operador_id_bruto).strip() if operador_id_bruto is not None else None
        )

        dados_operadores.append(
            {
                "tech": tech,
                "cliente": cliente,
                "discador": discador,
                "data": data_ref,
                "nome_operador": nome_operador,
                "operador_id": operador_id or None,
                "chamada_aceita": int(chamada_aceita_bruto),
            }
        )

    return dados_cliente, dados_operadores


class DatabaseConsumo:
    """Persiste dados consolidados por cliente e operador no schema ``consumo``."""

    def __init__(
        self,
        conexao_compartilhada: Optional[ConexaoDatabaseRivex] = None,
        db_settings: Optional[DatabaseSettings] = None,
    ) -> None:
        self._possui_conexao = conexao_compartilhada is None
        self.db = conexao_compartilhada or ConexaoDatabaseRivex(db_settings=db_settings)
        self.cursor = self.db.cursor
        self.conexao = self.db.conexao
        self.load_log = LoadLogger("consumo")

        self.query_criar_schema = "CREATE SCHEMA IF NOT EXISTS consumo;"
        self.query_criar_tabela_cliente = """
            CREATE TABLE IF NOT EXISTS consumo.desempenho_cliente (
                tech INTEGER NOT NULL DEFAULT 0,
                cliente TEXT NOT NULL,
                discador TEXT NOT NULL,
                data DATE NOT NULL,
                chamadas INTEGER NOT NULL DEFAULT 0,
                aceitas INTEGER NOT NULL DEFAULT 0,
                recusadas INTEGER NOT NULL DEFAULT 0,
                abandonadas INTEGER NOT NULL DEFAULT 0,
                agressividade DOUBLE PRECISION NOT NULL DEFAULT 0.0,
                operadores_contratados INTEGER NOT NULL DEFAULT 0,
                rota_cliente TEXT,
                atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (tech, cliente, discador, data)
            );
        """
        self.query_criar_tabela_operador = """
            CREATE TABLE IF NOT EXISTS consumo.desempenho_operador (
                tech INTEGER NOT NULL DEFAULT 0,
                cliente TEXT NOT NULL,
                discador TEXT NOT NULL,
                data DATE NOT NULL,
                nome_operador TEXT NOT NULL,
                operador_id TEXT,
                chamada_aceita INTEGER NOT NULL DEFAULT 0,
                atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (tech, cliente, discador, data, nome_operador)
            );
        """
        self.query_upsert_cliente = """
            INSERT INTO consumo.desempenho_cliente (
                tech,
                cliente,
                discador,
                data,
                chamadas,
                aceitas,
                recusadas,
                abandonadas,
                agressividade,
                operadores_contratados,
                rota_cliente,
                atualizado_em
            )
            VALUES (
                %(tech)s,
                %(cliente)s,
                %(discador)s,
                %(data)s,
                %(chamadas)s,
                %(aceitas)s,
                %(recusadas)s,
                %(abandonadas)s,
                %(agressividade)s,
                %(operadores_contratados)s,
                %(rota_cliente)s,
                NOW()
            )
            ON CONFLICT (tech, cliente, discador, data) DO UPDATE SET
                chamadas = EXCLUDED.chamadas,
                aceitas = EXCLUDED.aceitas,
                recusadas = EXCLUDED.recusadas,
                abandonadas = EXCLUDED.abandonadas,
                agressividade = EXCLUDED.agressividade,
                operadores_contratados = EXCLUDED.operadores_contratados,
                rota_cliente = EXCLUDED.rota_cliente,
                atualizado_em = NOW();
        """
        self.query_upsert_operador = """
            INSERT INTO consumo.desempenho_operador (
                tech,
                cliente,
                discador,
                data,
                nome_operador,
                operador_id,
                chamada_aceita,
                atualizado_em
            )
            VALUES (
                %(tech)s,
                %(cliente)s,
                %(discador)s,
                %(data)s,
                %(nome_operador)s,
                %(operador_id)s,
                %(chamada_aceita)s,
                NOW()
            )
            ON CONFLICT (tech, cliente, discador, data, nome_operador) DO UPDATE SET
                operador_id = EXCLUDED.operador_id,
                chamada_aceita = EXCLUDED.chamada_aceita,
                atualizado_em = NOW();
        """
        self.garantir_estrutura()

    def garantir_estrutura(self) -> None:
        try:
            self.cursor.execute(self.query_criar_schema)
            self.cursor.execute(self.query_criar_tabela_cliente)
            self.cursor.execute(self.query_criar_tabela_operador)
            self.conexao.commit()
        except psycopg2.Error as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db("garantir_estrutura_consumo", erro)
            raise

    def enviar_dados(self, pacote: Mapping[str, Any]) -> None:
        """Persiste ``pacote`` em ``consumo.desempenho_cliente`` e ``consumo.desempenho_operador``."""
        dados_cliente, dados_operadores = _extrair_payload_consumo(pacote)
        try:
            self.cursor.execute(self.query_upsert_cliente, dados_cliente)
            if dados_operadores:
                self.cursor.executemany(self.query_upsert_operador, dados_operadores)
            self.conexao.commit()
            self.load_log.registrar_envio_db(
                "enviar_dados_consumo",
                total_agentes=len(dados_operadores),
                cliente=dados_cliente["cliente"],
            )
        except Exception as erro:
            self.conexao.rollback()
            self.load_log.registrar_erro_db(
                "enviar_dados_consumo",
                erro,
                cliente=dados_cliente["cliente"],
            )
            raise

    def fechar(self) -> None:
        if self._possui_conexao:
            self.db.fechar_db(self.cursor, self.conexao)

    def __enter__(self) -> "DatabaseConsumo":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.fechar()


def enviar_dados_consumo(pacote: Mapping[str, Any]) -> None:
    """Envia o pacote de dados limpos para ``consumo.desempenho_cliente`` e ``consumo.desempenho_operador``."""
    with conexao_rivex() as conn:
        db = DatabaseConsumo(conexao_compartilhada=conn)
        db.enviar_dados(pacote)
