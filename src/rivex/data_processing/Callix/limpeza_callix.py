from __future__ import annotations

import re
from datetime import date
from typing import Any

from src.rivex.domain.registros import ClienteRegistro, OperadorRegistro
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
                    "operadores_contratados": int(attrs.get("max_simultaneous_web_access") or 0),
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
            total += int(attrs.get("outgoing_count") or 0)
            aceitas += int(attrs.get("outgoing_completed_count") or 0)
            recusadas_brutas += int(attrs.get("outgoing_missed_count") or 0)
            abandonadas += int(attrs.get("outgoing_missed_agents_count") or 0)

        recusadas = max(0, recusadas_brutas - abandonadas)
        return {
            "chamadas": total,
            "aceitas": aceitas,
            "recusadas": recusadas,
            "abandonadas": abandonadas,
        }

    def limpar_operadores(self, operadores_json: dict[str, Any]) -> list[dict[str, Any]]:
        """Extrai e agrega chamadas de campanha atendidas por operador via ``user_performance_reports``."""
        dados = (operadores_json or {}).get("data") or []
        incluidos = (operadores_json or {}).get("included") or []

        mapa_usuarios = {
            str(u["id"]): (u.get("attributes") or {}).get("name") or "Desconhecido"
            for u in incluidos
            if u.get("type") == "users" and "id" in u
        }

        totais_por_operador: dict[str, int] = {}
        for item in dados:
            user_data = ((item.get("relationships") or {}).get("user") or {}).get("data") or {}
            user_id = str(user_data.get("id") or "")
            nome = (mapa_usuarios.get(user_id) or "Desconhecido").strip() or "Desconhecido"
            attrs = item.get("attributes") or {}
            # Usa campaign_calls para manter paridade exata com campaign_call_summaries
            valor_bruto = attrs.get("campaign_calls")
            if valor_bruto is None:
                valor_bruto = attrs.get("answered_count")
            atendidas = int(valor_bruto or 0)
            totais_por_operador[nome] = totais_por_operador.get(nome, 0) + atendidas

        return [
            {"nome_operador": nome, "chamada_aceita": qtd}
            for nome, qtd in totais_por_operador.items()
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

        equipe_limpa = equipe.removesuffix("contech").strip() or equipe.strip()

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
            operadores_contratados=operadores_contratados,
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
                )
                for op in operadores_limpos
            ]

        self.log.registrar_limpeza_agente([a.model_dump() for a in agentes_reg])
        return cliente_reg, agentes_reg
