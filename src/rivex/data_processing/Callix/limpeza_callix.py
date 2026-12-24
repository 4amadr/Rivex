from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from src.rivex.domain.registros import (
    HORA_FIM_FUNCIONAMENTO,
    HORA_INICIO_FUNCIONAMENTO,
    ChamadaHoraRegistro,
    ClienteRegistro,
    InfoChamadaRegistro,
    OperadorRegistro,
)
from src.rivex.utils.callix_utils.headers_payloads import FUSO_HORARIO_BRT
from src.rivex.utils.infra_utils.parsers import parse_int_seguro
from src.rivex.utils.logging_config import TransformLogger

FAILURE_CAUSE_ABANDONADA_CALLIX = 9


MAPA_ENCERRAMENTO_CALLIX: dict[int, str] = {
    1: "Cliente desligou",
    2: "Operador desligou",
    3: "Sistema desligou",
    4: "Interrupção",
    5: "Callback",
    6: "Limite de tempo",
    7: "Supervisor",
    8: "Transferência para WhatsApp",
}

_MAPA_ENCERRAMENTO_STR_CALLIX: dict[str, tuple[int | None, str]] = {
    "caller_hangup": (1, "Cliente desligou"),
    "customer_hangup": (1, "Cliente desligou"),
    "destination_hangup": (2, "Operador desligou"),
    "agent_hangup": (2, "Operador desligou"),
    "system_hangup": (3, "Sistema desligou"),
    "interruption": (4, "Interrupção"),
    "callback": (5, "Callback"),
    "time_limit": (6, "Limite de tempo"),
    "supervisor": (7, "Supervisor"),
    "whatsapp_transfer": (8, "Transferência para WhatsApp"),
}


def mapear_encerramento_callix(valor: Any) -> tuple[int | None, str]:
    """Mapeia ``hangup_cause`` (inteiro ou string) para ``(codigo, descricao)``."""
    if valor is None or valor == "":
        return None, "Desconhecido"
    if isinstance(valor, int) and not isinstance(valor, bool):
        return valor, MAPA_ENCERRAMENTO_CALLIX.get(valor, f"Código {valor}")
    texto = str(valor).strip()
    if texto.isdigit():
        codigo = parse_int_seguro(texto, default=0)
        return codigo, MAPA_ENCERRAMENTO_CALLIX.get(codigo, f"Código {codigo}")
    chave = texto.lower().replace("-", "_")
    if chave in _MAPA_ENCERRAMENTO_STR_CALLIX:
        return _MAPA_ENCERRAMENTO_STR_CALLIX[chave]
    return None, texto or "Desconhecido"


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

    @staticmethod
    def _normalizar_numero_telefone(valor: Any) -> str:
        if valor is None:
            return ""
        bruto = str(valor).strip()
        if not bruto:
            return ""
        prefixo = "+" if bruto.startswith("+") else ""
        digitos = re.sub(r"\D+", "", bruto)
        return f"{prefixo}{digitos}" if digitos else bruto

    @staticmethod
    def _parse_int_opcional(valor: Any) -> int | None:
        if valor is None or valor == "":
            return None
        inteiro = parse_int_seguro(valor, default=-1)
        return inteiro if inteiro >= 0 else None

    @staticmethod
    def _parse_datetime_iso(valor: Any) -> datetime | None:
        if not valor:
            return None
        if isinstance(valor, datetime):
            return valor
        texto = str(valor).strip()
        if not texto:
            return None
        try:
            return datetime.fromisoformat(texto.replace("Z", "+00:00"))
        except ValueError:
            return None

    def limpar_info_chamadas(
        self,
        chamadas_json: dict[str, Any],
        equipe: str,
        data_ref: date,
        tech: int = 0,
    ) -> tuple[list[InfoChamadaRegistro], list[InfoChamadaRegistro]]:
        """Higieniza chamadas com atendimento < 30s e separa ``has_audio=True`` e ``has_audio=False`` (mudas)."""
        dados = (chamadas_json or {}).get("data") or []
        incluidos = (chamadas_json or {}).get("included") or []

        mapa_usuarios: dict[str, str] = {
            str(u["id"]).strip(): ((u.get("attributes") or {}).get("name") or "Desconhecido").strip()
            or "Desconhecido"
            for u in incluidos
            if isinstance(u, dict)
            and u.get("type") == "users"
            and u.get("id") is not None
            and str(u["id"]).strip()
        }

        equipe_strip = (equipe or "").strip()
        equipe_limpa = equipe_strip.removesuffix("contech").strip() or equipe_strip

        com_audio: list[InfoChamadaRegistro] = []
        mudas: list[InfoChamadaRegistro] = []
        vistos: set[str] = set()
        for item in dados:
            if not isinstance(item, dict):
                continue
            chamada_id = str(item.get("id") or "").strip()
            if not chamada_id or chamada_id in vistos:
                continue
            vistos.add(chamada_id)

            attrs = item.get("attributes") or {}
            duracao_atendimento = self._parse_int_opcional(
                attrs.get("service_duration")
                if attrs.get("service_duration") is not None
                else attrs.get("service-duration")
            )
            if duracao_atendimento is None or duracao_atendimento >= 30:
                continue

            rels = item.get("relationships") or {}
            agent_data = (rels.get("agent") or {}).get("data") or {}
            agent_id = str(agent_data.get("id") or "").strip() if isinstance(agent_data, dict) else ""
            operador = mapa_usuarios.get(agent_id, "Desconhecido")

            encerramento_bruto = attrs.get("hangup_cause")
            if encerramento_bruto is None:
                encerramento_bruto = attrs.get("exit-cause")
            enc_codigo, enc_descricao = mapear_encerramento_callix(encerramento_bruto)

            iniciada_em = self._parse_datetime_iso(attrs.get("started_at") or attrs.get("start-stamp"))
            data_chamada = iniciada_em.date() if iniciada_em is not None else data_ref

            duracao_total = self._parse_int_opcional(attrs.get("duration"))
            numero = self._normalizar_numero_telefone(
                attrs.get("destination_phone") or attrs.get("destination")
            )
            has_audio = bool(attrs.get("has_audio"))
            audio_link = attrs.get("audio_link")

            registro = InfoChamadaRegistro(
                discador="callix",
                tech=tech,
                equipe=equipe_limpa,
                chamada_id=chamada_id,
                data=data_chamada,
                iniciada_em=iniciada_em,
                operador=operador,
                numero=numero,
                duracao_total=duracao_total,
                duracao_atendimento=duracao_atendimento,
                encerramento_codigo=enc_codigo,
                encerramento_descricao=enc_descricao,
                audio_link=audio_link,
            )
            if has_audio:
                com_audio.append(registro)
            else:
                mudas.append(registro)

        return com_audio, mudas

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

    @staticmethod
    def _extrair_hora_local(started_at: Any) -> int | None:
        bruto = str(started_at or "").strip()
        if not bruto:
            return None
        try:
            iso = bruto[:-1] + "+00:00" if bruto.endswith("Z") else bruto
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is not None:
                dt = dt.astimezone(FUSO_HORARIO_BRT)
            return dt.hour
        except ValueError:
            return None

    def limpar_chamadas_por_hora(
        self,
        chamadas_completadas: dict[str, Any] | None,
        chamadas_perdidas: dict[str, Any] | None,
        cliente_reg: ClienteRegistro,
        hora_inicio: int = HORA_INICIO_FUNCIONAMENTO,
        hora_fim: int = HORA_FIM_FUNCIONAMENTO,
    ) -> list[ChamadaHoraRegistro]:
        """Agrega chamadas completadas e perdidas por faixa horária (09h–17h BRT)."""
        buckets: dict[int, dict[str, int]] = {
            h: {"aceitas": 0, "recusadas": 0, "abandonadas": 0}
            for h in range(hora_inicio, hora_fim)
        }

        for item in (chamadas_completadas or {}).get("data") or []:
            attrs = item.get("attributes") or {}
            hora = self._extrair_hora_local(attrs.get("started_at"))
            if hora is not None and hora in buckets:
                buckets[hora]["aceitas"] += 1

        for item in (chamadas_perdidas or {}).get("data") or []:
            attrs = item.get("attributes") or {}
            hora = self._extrair_hora_local(attrs.get("started_at"))
            if hora is None or hora not in buckets:
                continue
            causa = parse_int_seguro(attrs.get("failure_cause"), default=-1)
            if causa == FAILURE_CAUSE_ABANDONADA_CALLIX:
                buckets[hora]["abandonadas"] += 1
            else:
                buckets[hora]["recusadas"] += 1

        registros: list[ChamadaHoraRegistro] = []
        for hora in range(hora_inicio, hora_fim):
            b = buckets[hora]
            total = b["aceitas"] + b["recusadas"] + b["abandonadas"]
            registros.append(
                ChamadaHoraRegistro(
                    id=cliente_reg.id,
                    discador="Callix",
                    tech=cliente_reg.tech,
                    cliente=cliente_reg.cliente,
                    data=cliente_reg.data,
                    hora=hora,
                    chamadas=total,
                    aceitas=b["aceitas"],
                    recusadas=b["recusadas"],
                    abandonadas=b["abandonadas"],
                    rota_cliente=cliente_reg.rota_cliente,
                )
            )
        return registros
