from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

from src.rivex.data_processing.Callix.limpeza_callix import LimpezaCallix
from src.rivex.data_processing.IPBox.limpeza_ipbox import LimpezaIpbox
from src.rivex.data_processing.Vonix.limpeza_vonix import LimpezaVonix
from src.rivex.database.config_database import (
    QUERY_INSERT_CHAMADAS_HORA,
    ConexaoDatabaseRivex,
    DatabaseBase,
)
from src.rivex.domain.registros import (
    HORA_FIM_FUNCIONAMENTO,
    HORA_INICIO_FUNCIONAMENTO,
    ChamadaHoraRegistro,
    ClienteRegistro,
)
from src.rivex.environments.discadores.Callix.callix import CallixClienteCollector
from src.rivex.environments.discadores.IPBox.colect_ipbox import ColetaApiIpbox
from src.rivex.environments.discadores.IPBox.payloads_ipbox import payload_api_chamadas_hora
from src.rivex.environments.discadores.vonix.fluxo_coleta import GetDadosVonix
from src.rivex.utils.callix_utils import payload_chamadas_campanha_janela


def _cliente_base(discador: str) -> ClienteRegistro:
    return ClienteRegistro(
        id=100001,
        discador=discador,
        tech=42,
        cliente="cliente_teste",
        data=date(2026, 12, 22),
        chamadas=100,
        aceitas=10,
        recusadas=85,
        abandonadas=5,
        agressividade=3.0,
        operadores_contratados=5,
        rota_cliente="Venditore",
    )


class TestDominioHora:
    def test_taxa_completamento_calculada_automaticamente(self):
        reg = ChamadaHoraRegistro(
            id=1,
            discador="Callix",
            tech=10,
            cliente="afsilva",
            data=date(2026, 12, 22),
            hora=14,
            chamadas=200,
            aceitas=15,
            recusadas=180,
            abandonadas=5,
            rota_cliente="Venditore",
        )
        assert reg.taxa_completamento == 7.5

    def test_taxa_completamento_zero_quando_sem_chamadas(self):
        reg = ChamadaHoraRegistro(
            id=1,
            discador="IPBox",
            tech=10,
            cliente="fila1",
            data=date(2026, 12, 22),
            hora=9,
            chamadas=0,
            aceitas=0,
            recusadas=0,
            abandonadas=0,
        )
        assert reg.taxa_completamento == 0.0


class TestCallixHorario:
    def test_payload_janela_brt_para_utc(self):
        params = payload_chamadas_campanha_janela("2026-12-22")
        assert params["filter[started_at]"] == "2026-12-22T12:00:00.000Z,2026-12-22T20:59:59.999Z"
        assert params["page[limit]"] == 2000
        assert params["page[offset]"] == 0

    def test_limpar_chamadas_por_hora_converte_utc_e_separa_abandonadas(self):
        limpeza = LimpezaCallix()
        cli = _cliente_base("Callix")
        completadas = {
            "data": [
                # 12:30 UTC -> 09:30 BRT
                {"attributes": {"started_at": "2026-12-22T12:30:00.000000Z"}},
                # 17:15 UTC -> 14:15 BRT
                {"attributes": {"started_at": "2026-12-22T17:15:00.000000Z"}},
                # 21:05 UTC -> 18:05 BRT (fora da janela 09h..17h)
                {"attributes": {"started_at": "2026-12-22T21:05:00.000000Z"}},
            ]
        }
        perdidas = {
            "data": [
                # 12:40 UTC -> 09:40 BRT, failure_cause=9 -> abandonada
                {"attributes": {"started_at": "2026-12-22T12:40:00.000000Z", "failure_cause": 9}},
                # 12:45 UTC -> 09:45 BRT, failure_cause=1 -> recusada
                {"attributes": {"started_at": "2026-12-22T12:45:00.000000Z", "failure_cause": 1}},
                # 17:20 UTC -> 14:20 BRT, failure_cause=10 -> recusada
                {"attributes": {"started_at": "2026-12-22T17:20:00.000000Z", "failure_cause": 10}},
            ]
        }

        regs = limpeza.limpar_chamadas_por_hora(completadas, perdidas, cli)
        assert len(regs) == HORA_FIM_FUNCIONAMENTO - HORA_INICIO_FUNCIONAMENTO
        por_hora = {r.hora: r for r in regs}

        assert por_hora[9].chamadas == 3
        assert por_hora[9].aceitas == 1
        assert por_hora[9].abandonadas == 1
        assert por_hora[9].recusadas == 1
        assert por_hora[9].taxa_completamento == 33.33

        assert por_hora[14].chamadas == 2
        assert por_hora[14].aceitas == 1
        assert por_hora[14].recusadas == 1
        assert por_hora[14].abandonadas == 0
        assert por_hora[14].taxa_completamento == 50.0

        assert por_hora[17].chamadas == 0

    def test_coletor_pula_horarios_quando_total_dia_zero(self):
        coletor = CallixClienteCollector(data="2026-12-22", retry_429_max=0)
        with patch.object(coletor.hr, "req_get") as mock_get:
            res = coletor.coletar_chamadas_por_hora(
                "https://afsilvacontech.callix.com.br",
                "tok",
                resumo={"data": [{"attributes": {"outgoing_count": 0}}]},
            )
        mock_get.assert_not_called()
        assert res == {"chamadas_completadas": {"data": []}, "chamadas_perdidas": {"data": []}}


class TestIpboxHorario:
    def test_payload_api_chamadas_hora(self):
        assert payload_api_chamadas_hora("20261222", " Op A ", 9) == {
            "de": "20261222090000",
            "ate": "20261222095959",
            "operacao": "Op A",
        }

    def test_coleta_e_limpeza_ipbox_por_hora(self):
        auth = MagicMock()
        auth.urls.api_get_ta1.return_value = "https://ipbox.local/ipbox/api/getTA1"

        def _fake_api(url, payload=None):
            hora = int(payload["de"][8:10])
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {"Content-Type": "application/json"}
            resp.content = b"{}"
            if hora == 10:
                resp.json.return_value = {
                    "data": {
                        "resultado": {
                            "total": {"qtd": 50},
                            "ATENDIDO": {"qtd": 5},
                            "OCUPADO": {"qtd": 10},
                            "SEM_RESPOSTA": {"qtd": 20},
                            "DESCONHECIDO": {"qtd": 10},
                            "CONGESTIONADO": {"qtd": 5},
                        }
                    }
                }
            else:
                resp.json.return_value = {"data": {"resultado": {"total": {"qtd": 0}}}}
            return resp

        auth.req_api.side_effect = _fake_api
        coleta = ColetaApiIpbox(auth, data_yyyymmdd="20261222")
        bruto = coleta.coletar_chamadas_por_hora("Op A")
        assert list(bruto.keys()) == list(range(9, 18))
        assert auth.req_api.call_count == 9

        limpeza = LimpezaIpbox()
        regs = limpeza.extrair_chamadas_por_hora_json(bruto, _cliente_base("IPBox"))
        assert len(regs) == 9
        por_hora = {r.hora: r for r in regs}
        assert por_hora[10].chamadas == 50
        assert por_hora[10].aceitas == 5
        assert por_hora[10].recusadas == 40
        assert por_hora[10].abandonadas == 5
        assert por_hora[10].taxa_completamento == 10.0
        assert por_hora[10].rota_cliente == "Venditore"


class TestVonixHorario:
    def test_get_chamadas_por_hora_envia_payload_de_horario_9h_18h(self):
        gd = GetDadosVonix("http://vonix.local", pausa_requisicoes=0, pausa_entre_filas=0)
        gd.config_vonix._autenticado = True

        resp_csv = MagicMock()
        resp_csv.status_code = 200
        resp_csv.url = "http://vonix.local/calls"
        resp_csv.headers = {"Content-Type": "text/csv; charset=utf-8"}
        resp_csv.text = (
            "Data;Tipo;Numero;Agente;Fila;Duracao;Espera;Posicao;Oferecimentos;Status\n"
            "22/12/2026 09:10:00;Ativa Automática;11999999999;Maria (1);Fila;10;1;1;1;Completada (Agente)\n"
            "22/12/2026 09:11:00;Ativa Automática;11999999998;-;Fila;;5;;0;Serviço Indisponível\n"
            "22/12/2026 09:12:00;Ativa Automática;11999999997;-;Fila;;8;;0;Abandonada (Simples)\n"
            "22/12/2026 14:05:00;Ativa Automática;11999999996;Joao (2);Fila;15;1;1;1;Completada (Chamador)\n"
            "22/12/2026 18:01:00;Ativa Automática;11999999995;-;Fila;;5;;0;Não atendida\n"
        )
        gd.http_requisitions.req_get = MagicMock(return_value=resp_csv)

        resp = gd.get_chamadas_por_hora("realpromotora", data_ref=date(2026, 12, 22))
        payload = gd.http_requisitions.req_get.call_args.kwargs["payload"]
        params = dict(payload)

        assert params["interval[select]"] == "custom"
        assert params["interval[start_date]"] == "22/12/2026"
        assert params["interval[start_time]"] == "09:00:00"
        assert params["interval[end_date]"] == "22/12/2026"
        assert params["interval[end_time]"] == "17:59:59"
        assert params["queue[direction]"] == "realpromotora"
        assert ("directions[]", "AUTO") in payload
        assert params["status[select]"] == ""
        assert params["to_csv"] == "1"

        limpeza = LimpezaVonix()
        regs = limpeza.gerar_silver_chamadas_por_hora(resp, _cliente_base("Vonix"))
        assert len(regs) == 9
        por_hora = {r.hora: r for r in regs}
        assert por_hora[9].chamadas == 3
        assert por_hora[9].aceitas == 1
        assert por_hora[9].recusadas == 1
        assert por_hora[9].abandonadas == 1
        assert por_hora[14].chamadas == 1
        assert por_hora[14].aceitas == 1
        assert por_hora[14].taxa_completamento == 100.0
        assert por_hora[17].chamadas == 0


class TestDatabaseChamadasHora:
    def test_enviar_chamadas_hora_executa_upsert_com_discador_minusculo(self):
        conn = MagicMock(spec=ConexaoDatabaseRivex)
        conn.cursor = MagicMock()
        conn.conexao = MagicMock()
        db = DatabaseBase(
            query_insert_chamada="",
            query_insert_operador="",
            servico="vonix",
            conexao_compartilhada=conn,
        )
        db._mapa_tech_trello = {}

        reg = ChamadaHoraRegistro(
            id=1,
            discador="Vonix",
            tech=7,
            cliente="realpromotora",
            data=date(2026, 12, 22),
            hora=14,
            chamadas=100,
            aceitas=12,
            recusadas=86,
            abandonadas=2,
            rota_cliente="Venditore",
        )
        db.enviar_chamadas_hora([reg], tech_fallback=7)

        conn.cursor.executemany.assert_called_once()
        sql_arg, itens_arg = conn.cursor.executemany.call_args.args
        assert sql_arg == QUERY_INSERT_CHAMADAS_HORA
        assert itens_arg[0]["discador"] == "vonix"
        assert itens_arg[0]["hora"] == 14
        assert itens_arg[0]["taxa_completamento"] == 12.0
        conn.conexao.commit.assert_called_once()
