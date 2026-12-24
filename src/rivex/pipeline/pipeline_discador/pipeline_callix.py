from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from typing import Any, Optional

from src.rivex.config.settings import CredenciaisCallix, Settings
from src.rivex.data_processing.Callix.limpeza_callix import LimpezaCallix
from src.rivex.database.config_database import conexao_rivex
from src.rivex.database.database_callix.database_callix import DatabaseCallix
from src.rivex.database.database_callix.database_callix_clientes import DatabaseClientesCallix
from src.rivex.database.database_raw.raw_data import raw_json_callix
from src.rivex.domain.registros import ResultadoExtracao, ResumoExecucao
from src.rivex.environments.discadores.Callix.callix import (
    CallixCentralClient,
    CallixChamadasCollector,
    CallixClienteCollector,
)
from src.rivex.utils.infra_utils.date_config import DateConfig
from src.rivex.utils.logging_config import PipelineLogger


class PipelineCallix:
    nome = "callix"

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings
        self.log = PipelineLogger("callix")
        self.limpeza = LimpezaCallix()
        callix_cfg = settings.callix if settings is not None else None
        self.max_workers = callix_cfg.max_workers if callix_cfg else 5
        self.retry_429_wait = float(callix_cfg.retry_429_wait) if callix_cfg else 60.0
        self.retry_429_max = callix_cfg.retry_429_max if callix_cfg else 5
        self.data_selecionada: date = DateConfig.ontem()

    def _sincronizar_ambiente_central(self, db_clientes: DatabaseClientesCallix) -> None:
        credenciais = CredenciaisCallix()
        if not credenciais.token:
            self.log.aviso(
                "TOKEN_CALLIX ausente no ambiente; sincronização central ignorada, usando contas do banco"
            )
            return

        central = CallixCentralClient(
            credenciais=credenciais,
            retry_429_wait=self.retry_429_wait,
            retry_429_max=self.retry_429_max,
        )
        try:
            contas_brutas = central.coletar_contas()
            contas_limpas = self.limpeza.limpar_contas_centrais(contas_brutas)
            db_clientes.sincronizar_contas(contas_limpas)
            self.log.etapa("Contas centrais sincronizadas", total_contas=len(contas_limpas))
        finally:
            central.session.close()

    def coletar_cliente(self, cliente_info: dict[str, Any]) -> dict[str, Any]:
        """Coleta dados operacionais de uma instância Callix a partir da URL e token do DB."""
        data_str = self.data_selecionada.strftime("%Y-%m-%d")
        coletor = CallixClienteCollector(
            data=data_str,
            retry_429_wait=self.retry_429_wait,
            retry_429_max=self.retry_429_max,
        )
        try:
            alvo = cliente_info.get("url") or cliente_info["cliente"]
            dados_brutos = coletor.coletar_cliente(alvo, cliente_info["token"])
            chamadas_detalhadas: dict[str, Any] | None = None
            try:
                coletor_chamadas = CallixChamadasCollector(
                    data=data_str,
                    session=coletor.session,
                    retry_429_wait=self.retry_429_wait,
                    retry_429_max=self.retry_429_max,
                )
                chamadas_detalhadas = coletor_chamadas.coletar_chamadas(
                    alvo, cliente_info["token"]
                )
            except Exception as erro_chamadas:
                self.log.aviso(
                    "Falha isolada na coleta de chamadas detalhadas Callix; resumo/operadores preservados",
                    cliente=cliente_info["cliente"],
                    erro=str(erro_chamadas),
                )

            if hasattr(coletor, "coletar_chamadas_por_hora"):
                try:
                    dados_horarios = coletor.coletar_chamadas_por_hora(
                        alvo,
                        cliente_info["token"],
                        resumo=dados_brutos.get("resumo"),
                    )
                    dados_brutos.update(dados_horarios)
                except Exception as erro_hora:
                    self.log.aviso(
                        "Falha ao coletar chamadas horárias do Callix; seguindo com consolidado diário",
                        erro=str(erro_hora),
                        cliente=cliente_info["cliente"],
                    )
            return {
                "cliente_info": cliente_info,
                "dados_brutos": dados_brutos,
                "chamadas_detalhadas": chamadas_detalhadas,
                "erro": None,
            }
        except Exception as erro:
            self.log.erro(
                "Falha na extração do cliente Callix",
                erro=erro,
                cliente=cliente_info["cliente"],
            )
            return {
                "cliente_info": cliente_info,
                "dados_brutos": None,
                "erro": erro,
            }
        finally:
            coletor.session.close()

    def coletar_clientes_paralelo(
        self, clientes_db: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Executa extração paralela apenas para clientes válidos (com URL e token)."""
        resultados: list[dict[str, Any]] = []
        falhas: list[str] = []
        validos: list[dict[str, Any]] = []

        for item in clientes_db:
            if not item.get("token"):
                nome_cli = item.get("cliente") or "desconhecido"
                self.log.aviso("Cliente ignorado por ausência de token", cliente=nome_cli)
                falhas.append(f"{nome_cli}: sem token")
                continue
            validos.append(item)

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            tarefas = {
                executor.submit(self.coletar_cliente, item): item["cliente"]
                for item in validos
            }
            for future in as_completed(tarefas):
                nome_cli = tarefas[future]
                try:
                    res = future.result()
                    if res["erro"] is not None:
                        falhas.append(f"{nome_cli}: {res['erro']}")
                        continue
                    resultados.append(res)
                    self.log.etapa("Extração concluída", cliente=nome_cli)
                except Exception as erro:
                    falhas.append(f"{nome_cli}: {erro}")
                    self.log.erro("Erro inesperado na coleta Callix", erro=erro, cliente=nome_cli)

        return resultados, falhas

    def extrair(self, data: date) -> ResultadoExtracao:
        """Executa a camada de extração do Callix isolando falhas por cliente."""
        self.data_selecionada = data
        db_settings = self.settings.db if self.settings is not None else None

        with conexao_rivex(db_settings) as conn:
            db_clientes = DatabaseClientesCallix(conexao_compartilhada=conn)
            self._sincronizar_ambiente_central(db_clientes)

            for sem_token in db_clientes.listar_ativos_sem_token():
                self.log.aviso("Cliente ativo ignorado por ausência de token", cliente=sem_token)

            clientes_ativos = db_clientes.consultar_view()

        if not clientes_ativos:
            raise RuntimeError("Nenhum cliente ativo com token encontrado na view do Callix.")

        self.log.inicio(
            "Iniciando coleta de clientes ativos Callix",
            total_clientes=len(clientes_ativos),
            data=str(self.data_selecionada),
        )

        resultados, falhas = self.coletar_clientes_paralelo(clientes_ativos)
        return ResultadoExtracao(
            dados_brutos={
                "clientes_ativos": clientes_ativos,
                "resultados": resultados,
            },
            falhas_extracao=falhas,
        )

    def executar(self, data: Optional[date] = None) -> ResumoExecucao:
        data_ref = data or DateConfig.ontem()
        extracao = self.extrair(data_ref)
        clientes_ativos: list[dict[str, Any]] = extracao.dados_brutos["clientes_ativos"]
        resultados: list[dict[str, Any]] = extracao.dados_brutos["resultados"]
        falhas: list[str] = list(extracao.falhas_extracao)

        db_settings = self.settings.db if self.settings is not None else None
        persistidos = 0
        with conexao_rivex(db_settings) as conn:
            db_callix = DatabaseCallix(conexao_compartilhada=conn)
            db_raw_callix = raw_json_callix(conexao_compartilhada=conn)
            for item in resultados:
                info = item["cliente_info"]
                equipe = info["cliente"]
                try:
                    cliente_reg, agentes_reg = self.limpeza.transformar(
                        {
                            "cliente_id": info["id"],
                            "equipe": equipe,
                            "operadores_contratados": info.get("operadores_contratados", 0),
                            **item["dados_brutos"],
                        },
                        data_ref=self.data_selecionada,
                    )
                    chamadas_hora = (
                        self.limpeza.limpar_chamadas_por_hora(
                            chamadas_completadas=item["dados_brutos"].get("chamadas_completadas"),
                            chamadas_perdidas=item["dados_brutos"].get("chamadas_perdidas"),
                            cliente_reg=cliente_reg,
                        )
                        if "chamadas_completadas" in item["dados_brutos"]
                        or "chamadas_perdidas" in item["dados_brutos"]
                        else []
                    )
                    db_callix.db_callix(cliente_reg, agentes_reg, chamadas_hora=chamadas_hora)
                    persistidos += 1
                    self.log.etapa("Cliente processado e persistido", cliente=equipe)
                except Exception as erro:
                    falhas.append(f"{equipe}: {erro}")
                    self.log.erro("Erro ao limpar/persistir cliente Callix", erro=erro, cliente=equipe)

                chamadas_brutas = item.get("chamadas_detalhadas")
                if chamadas_brutas is not None:
                    try:
                        db_raw_callix.enviar_json_callix(
                            equipe=equipe,
                            payload=chamadas_brutas,
                            endpoint="campaign_completed_calls",
                            status_code=200,
                            data_coleta=self.data_selecionada,
                        )
                        chamadas_com_audio, chamadas_mudas = self.limpeza.limpar_info_chamadas(
                            chamadas_json=chamadas_brutas,
                            equipe=equipe,
                            data_ref=self.data_selecionada,
                            tech=int(info.get("id") or 0),
                        )
                        qtd_salvas = db_callix.salvar_info_chamadas(chamadas_com_audio)
                        qtd_mudas = db_callix.salvar_chamadas_mudas(chamadas_mudas)
                        self.log.etapa(
                            "Chamadas (< 30s) persistidas em raw, core.info_chamadas e core.chamadas_mudas",
                            cliente=equipe,
                            total_chamadas=qtd_salvas,
                            total_mudas=qtd_mudas,
                        )
                    except Exception as erro_info:
                        self.log.aviso(
                            "Falha isolada ao persistir info_chamadas Callix",
                            cliente=equipe,
                            erro=str(erro_info),
                        )

        resumo = ResumoExecucao(
            pipeline=self.nome,
            data=data_ref,
            total=len(clientes_ativos),
            persistidos=persistidos,
            falhas=falhas,
        )
        self.log.fim(
            "Pipeline Callix finalizada",
            total=resumo.total,
            persistidos=resumo.persistidos,
            falhas=len(resumo.falhas),
        )
        return resumo
