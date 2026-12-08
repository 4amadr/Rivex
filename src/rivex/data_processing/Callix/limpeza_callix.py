from __future__ import annotations

import re
from datetime import date
from typing import Any

from src.rivex.domain.registros import ClienteRegistro, OperadorRegistro
from src.rivex.utils.infra_utils.parsers import parse_int_seguro
from src.rivex.utils.logging_config import TransformLogger


class LimpezaCallix:
    """Higieniza e empacota dados coletados do ambiente central e das instâncias Callix."""

    def __init__(self) -> None:
        self.log = TransformLogger("callix")

    @staticmethod
    def _normalizar_subdominio(valor: str) -> str:
        bruto = (valor or "").strip().lower()
        bruto = bruto.removesuffix(".callix.com.br")
        return re.sub(r"\s+", "", bruto)

    def limpar_contas_centrais(self, contas_brutas: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Normaliza o retorno de ``/api/v1/sub_accounts`` para persistência em ``clientes.clientes_callix``."""
        contas_limpas: list[dict[str, Any]] = []
        for item in contas_brutas or []:
            attrs = item.get("attributes") or {}
            subdominio = self._normalizar_subdominio(attrs.get("subdomain") or "")
            nome = (attrs.get("name") or subdominio).strip()
            equipe = subdominio or self._normalizar_subdominio(nome)
            if not equipe:
                continue

            status_bruto = attrs.get("status")
            ativo = (
                status_bruto.strip().lower() == "active"
                if isinstance(status_bruto, str)
                else status_bruto == 3
            )

            contas_limpas.append(
                {
                    "equipe": equipe,
                    "url": f"https://{equipe}.callix.com.br",
                    "nome_conta": nome,
                    "ativo": ativo,
                    "operadores_contratados": parse_int_seguro(
                        attrs.get("max_simultaneous_web_access"), default=0
                    ),
                }
            )
        return contas_limpas

    def limpar_chamadas(self, resumo_json: dict[str, Any]) -> dict[str, int]:
        """Consolida os contadores de chamadas de campanha de ``campaign_call_summaries``."""
        dados = (resumo_json or {}).get("data") or []
        total = 0
        aceitas = 0
        recusadas_brutas = 0
        abandonadas = 0

        for item in dados:
            attrs = item.get("attributes") or {}
            total += parse_int_seguro(attrs.get("outgoing_count"), default=0)
            aceitas += parse_int_seguro(attrs.get("outgoing_completed_count"), default=0)
            recusadas_brutas += parse_int_seguro(attrs.get("outgoing_missed_count"), default=0)
            abandonadas += parse_int_seguro(attrs.get("outgoing_missed_agents_count"), default=0)

        recusadas = max(0, recusadas_brutas - abandonadas)
        return {
            "chamadas": total,
            "aceitas": aceitas,
            "recusadas": recusadas,
            "abandonadas": abandonadas,
        }

    def limpar_operadores(self, operadores_json: dict[str, Any]) -> list[dict[str, Any]]:
        """Extrai e agrega chamadas de campanha atendidas por ``user_id`` via ``user_performance_reports``."""
        dados = (operadores_json or {}).get("data") or []
        incluidos = (operadores_json or {}).get("included") or []

        mapa_usuarios: dict[str, str] = {
            str(u["id"]).strip(): ((u.get("attributes") or {}).get("name") or "Desconhecido").strip()
            or "Desconhecido"
            for u in incluidos
            if u.get("type") == "users" and u.get("id") is not None and str(u["id"]).strip()
        }

        totais_por_user_id: dict[str, int] = {}
        for item in dados:
            user_data = ((item.get("relationships") or {}).get("user") or {}).get("data") or {}
            raw_uid = user_data.get("id")
            user_id = str(raw_uid).strip() if raw_uid is not None else ""
            attrs = item.get("attributes") or {}
            # Usa campaign_calls para manter paridade exata com campaign_call_summaries
            valor_bruto = attrs.get("campaign_calls")
            if valor_bruto is None:
                valor_bruto = attrs.get("answered_count")
            atendidas = parse_int_seguro(valor_bruto, default=0)
            totais_por_user_id[user_id] = totais_por_user_id.get(user_id, 0) + atendidas

        return [
            {
                "operador_id": uid or None,
                "nome_operador": mapa_usuarios.get(uid, "Desconhecido"),
                "chamada_aceita": qtd,
            }
            for uid, qtd in totais_por_user_id.items()
        ]

    def empacotar_cliente(
        self,
        cliente_id: int,
        equipe: str,
        data_ref: date,
        dados_brutos: dict[str, Any],
        operadores_contratados: int = 0,
    ) -> tuple[ClienteRegistro, list[OperadorRegistro]]:
        """Empacota chamadas e operadores nos contratos Pydantic canônicos."""
        metricas = self.limpar_chamadas(dados_brutos.get("resumo") or {})
        operadores_limpos = self.limpar_operadores(dados_brutos.get("operadores") or {})

        equipe_strip = equipe.strip()
        equipe_limpa = equipe_strip.removesuffix("contech").strip() or equipe_strip

        cliente_reg = ClienteRegistro(
            id=cliente_id,
            discador="Callix",
            tech=0,
            cliente=equipe_limpa,
            data=data_ref,
            chamadas=metricas["chamadas"],
            aceitas=metricas["aceitas"],
            recusadas=metricas["recusadas"],
            abandonadas=metricas["abandonadas"],
            agressividade=0.0,
            operadores_contratados=parse_int_seguro(operadores_contratados, default=0),
        )
        self.log.registrar_limpeza_chamadas(cliente_reg)

        if not operadores_limpos:
            agentes_reg = [
                OperadorRegistro(
                    id=cliente_reg.id,
                    discador="Callix",
                    tech=cliente_reg.tech,
                    cliente=cliente_reg.cliente,
                    data=data_ref,
                    nome_operador="sem agente",
                    chamada_aceita=0,
                    operador_id=None,
                )
            ]
        else:
            agentes_reg = [
                OperadorRegistro(
                    id=cliente_reg.id,
                    discador="Callix",
                    tech=cliente_reg.tech,
                    cliente=cliente_reg.cliente,
                    data=data_ref,
                    nome_operador=op["nome_operador"],
                    chamada_aceita=op["chamada_aceita"],
                    operador_id=op["operador_id"],
                )
                for op in operadores_limpos
            ]

        self.log.registrar_limpeza_agente([a.model_dump() for a in agentes_reg])
        return cliente_reg, agentes_reg

    def transformar(
        self,
        dados_brutos: dict[str, Any],
        data_ref: date,
    ) -> tuple[ClienteRegistro, list[OperadorRegistro]]:
        """Contrato canônico ``TransformerProtocol`` para o discador Callix."""
        return self.empacotar_cliente(
            cliente_id=dados_brutos["cliente_id"],
            equipe=dados_brutos["equipe"],
            data_ref=data_ref,
            dados_brutos=dados_brutos,
            operadores_contratados=parse_int_seguro(
                dados_brutos.get("operadores_contratados"), default=0
            ),
        )
