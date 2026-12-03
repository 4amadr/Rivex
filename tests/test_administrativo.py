from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from src.rivex.config.settings import CredenciaisTrello
from src.rivex.data_processing.administrativo.administrativo_cleaning import (
    AdministrativoCleaning,
    classificar_status_lista,
    extrair_licencas_best_effort,
    extrair_tech_e_nome,
)
from src.rivex.data_processing.administrativo.equipe_tech_matcher import (
    ClienteCadastradoResumo,
    EquipeDiscadorOrigem,
    extrair_tech_da_equipe,
    normalizar_chave_nome,
    resolver_vinculos_equipe_tech,
)
from src.rivex.database.database_administrativo.database_clientes_cadastrados import (
    DatabaseClientesCadastrados,
)
from src.rivex.database.database_administrativo.database_equipe_tech import (
    DatabaseEquipeTech,
)
from src.rivex.domain.exceptions import ErroConfiguracao
from src.rivex.environments.administrativo.trello import (
    ResultadoColetaTrello,
    validar_credenciais_trello,
)
from src.rivex.pipeline.pipeline_administrativo.pipeline_adm import PipelineAdm


def test_extrair_tech_e_nome_padroes_reais():
    assert extrair_tech_e_nome("1052#01 - LP Intermediações De Negócios") == (
        105201,
        "1052#01",
        "LP Intermediações De Negócios",
    )
    assert extrair_tech_e_nome("2399#01  - Logus Ltda (Facile)") == (
        239901,
        "2399#01",
        "Logus Ltda (Facile)",
    )
    assert extrair_tech_e_nome("1234#03 - Datateck 2") == (
        123403,
        "1234#03",
        "Datateck 2",
    )
    # Cards legados sem tech no título devem retornar None
    assert extrair_tech_e_nome("Empire Miliar Tecnologia e Serviços LTDA") is None
    assert extrair_tech_e_nome("") is None


def test_classificar_status_lista():
    assert classificar_status_lista("Concluído") == "ativo"
    assert classificar_status_lista("Equipes SIMPLES") == "ativo"
    assert classificar_status_lista("Implantação Fazendo - Lucas") == "ativo"
    assert classificar_status_lista("TESTE / LIBERAÇÕES") == "ativo"
    assert classificar_status_lista("Inativado Até o Pagamento") == "inativo"
    assert classificar_status_lista("PENDÊNCIA") == "inativo"
    assert classificar_status_lista("Cancelados") == "cancelado"
    assert classificar_status_lista("Financeiro") is None

    # Lista transitória Feitos Hoje (CONFERENCIA) respeita etiqueta
    assert classificar_status_lista("Feitos Hoje (CONFERENCIA)", ["VANGUARD", "Aumentar"]) == "ativo"
    assert classificar_status_lista("Feitos Hoje (CONFERENCIA)", ["VANGUARD", "Inativar"]) == "inativo"
    assert classificar_status_lista("Feitos Hoje (CONFERENCIA)", ["Cancelar"]) == "cancelado"


def test_extrair_licencas_best_effort():
    card_com_bloco = {
        "comments": [
            {
                "text": (
                    "AUMENTO DE LICENÇAS\nEquipe: 1850#02 - New\n"
                    "TOTAL DE LICENÇAS\nEquipe: 1850#02 - New\nDiscador Callix: 6\nLicenças Vanguard: 6"
                )
            }
        ]
    }
    assert extrair_licencas_best_effort(card_com_bloco) == 6
    assert extrair_licencas_best_effort({"desc": "Total ativo: 5"}) == 5
    assert extrair_licencas_best_effort({"desc": "CNPJ: 07.390.661/0001-10"}) is None


def test_limpar_cards_filtra_cancelados_90_dias_e_ignora_desc_template():
    listas = [
        {"id": "L_CONC", "name": "Concluído"},
        {"id": "L_INAT", "name": "Inativado Até o Pagamento"},
        {"id": "L_CANC", "name": "Cancelados"},
        {"id": "L_FIN", "name": "Financeiro"},
    ]
    cards = [
        {
            "id": "c1",
            "name": "1404#01 - TC Representação Comercial",
            "desc": "### 1010#1 - NOME DA EQUIPE",  # template na descrição não deve sobrescrever o título
            "idList": "L_CONC",
            "labels": [{"name": "VANGUARD"}],
            "dateLastActivity": "2026-11-30T15:00:00.000Z",
            "closed": False,
        },
        {
            "id": "c2",
            "name": "2467#01 - RJ Soluções",
            "desc": "",
            "idList": "L_INAT",
            "labels": [{"name": "Inativar"}],
            "dateLastActivity": "2026-06-01T10:00:00.000Z",  # inativos antigos continuam sendo incluídos
            "closed": False,
        },
        {
            "id": "c3",
            "name": "1030#01 - Castro Consultoria 1",
            "desc": "",
            "idList": "L_CANC",
            "labels": [{"name": "Cancelar"}],
            "dateLastActivity": "2026-10-15T10:00:00.000Z",  # 48 dias antes de 2026-12-02 -> incluir
            "closed": False,
        },
        {
            "id": "c4",
            "name": "1001#01 - Credbi",
            "desc": "",
            "idList": "L_CANC",
            "labels": [{"name": "Cancelar"}],
            "dateLastActivity": "2026-08-01T10:00:00.000Z",  # > 90 dias antes de 2026-12-02 -> excluir
            "closed": False,
        },
        {
            "id": "c5",
            "name": "2564#01 - Equipe Nova",
            "desc": "",
            "idList": "L_FIN",  # lista Financeiro ignorada
            "labels": [],
            "dateLastActivity": "2026-12-01T10:00:00.000Z",
            "closed": False,
        },
        {
            "id": "c6",
            "name": "AG Santos",  # legado sem tech
            "desc": "CNPJ: 426976530001/11",
            "idList": "L_CONC",
            "labels": [],
            "dateLastActivity": "2026-12-01T10:00:00.000Z",
            "closed": False,
        },
    ]

    cleaner = AdministrativoCleaning(dias_cancelamento=90)
    registros = cleaner.limpar_cards(cards=cards, listas=listas, data_ref=date(2026, 12, 2))

    assert [(r.tech, r.cliente_nome, r.status) for r in registros] == [
        (103001, "Castro Consultoria 1", "cancelado"),
        (140401, "TC Representação Comercial", "ativo"),
        (246701, "RJ Soluções", "inativo"),
    ]


def test_deduplicacao_prioriza_ativo_sobre_inativo_e_cancelado():
    listas = [
        {"id": "L_CONC", "name": "Concluído"},
        {"id": "L_CANC", "name": "Cancelados"},
    ]
    cards = [
        {
            "id": "c_canc",
            "name": "1052#01 - LP Antigo",
            "idList": "L_CANC",
            "labels": [],
            "dateLastActivity": "2026-12-01T12:00:00.000Z",
            "closed": False,
        },
        {
            "id": "c_ativo",
            "name": "1052#01 - LP Intermediações",
            "idList": "L_CONC",
            "labels": [],
            "dateLastActivity": "2026-11-01T12:00:00.000Z",
            "closed": False,
        },
    ]

    registros = AdministrativoCleaning().limpar_cards(cards, listas, date(2026, 12, 2))
    assert len(registros) == 1
    assert registros[0].status == "ativo"
    assert registros[0].cliente_nome == "LP Intermediações"


def test_validar_credenciais_trello_falha_sem_chave():
    creds = CredenciaisTrello(api_key="", token="", board_id="WIlXlusn")
    with pytest.raises(ErroConfiguracao):
        validar_credenciais_trello(creds)


def test_database_clientes_cadastrados_executa_upsert():
    fake_conn = MagicMock()
    fake_conn.cursor = MagicMock()
    fake_conn.conexao = MagicMock()

    repo = DatabaseClientesCadastrados(conexao_compartilhada=fake_conn)
    qtd = repo.salvar_registros(
        [
            {
                "tech": 105201,
                "tech_formatada": "1052#01",
                "cliente_nome": "LP Intermediações",
                "licencas": 6,
                "status": "ativo",
                "lista_trello": "Concluído",
                "card_id": "c1",
                "ultima_atividade": None,
            }
        ]
    )

    assert qtd == 1
    assert fake_conn.cursor.executemany.called
    assert fake_conn.conexao.commit.called


def test_pipeline_adm_executar_fluxo_completo():
    coleta_fake = ResultadoColetaTrello(
        data_referencia=date(2026, 12, 2),
        board_id="WIlXlusn",
        listas=[{"id": "L1", "name": "Concluído"}],
        cards=[
            {
                "id": "card1",
                "name": "2561#01 - Slim Saúde",
                "idList": "L1",
                "labels": [{"name": "CALLIX"}],
                "dateLastActivity": "2026-12-01T10:00:00.000Z",
                "closed": False,
            }
        ],
    )
    fake_conn = MagicMock()
    fake_conn.__enter__.return_value = fake_conn
    fake_conn.__exit__.return_value = None

    with (
        patch(
            "src.rivex.pipeline.pipeline_administrativo.pipeline_adm.coletar_dados_trello_administrativo",
            return_value=coleta_fake,
        ),
        patch(
            "src.rivex.pipeline.pipeline_administrativo.pipeline_adm.conexao_rivex",
            return_value=fake_conn,
        ),
        patch(
            "src.rivex.pipeline.pipeline_administrativo.pipeline_adm.DatabaseClientesCadastrados"
        ) as mock_db_cls,
        patch(
            "src.rivex.pipeline.pipeline_administrativo.pipeline_adm.DatabaseEquipeTech"
        ) as mock_equipe_tech_cls,
    ):
        mock_db_cls.return_value.salvar_registros.return_value = 1
        mock_equipe_tech_cls.return_value.sincronizar.return_value = {
            "total": 1,
            "persistidos": 1,
            "vinculados": 1,
            "pendentes": 0,
        }
        resumo = PipelineAdm(
            credenciais=CredenciaisTrello(api_key="k", token="t", board_id="WIlXlusn")
        ).executar(data=date(2026, 12, 2))

    assert resumo.pipeline == "administrativo"
    assert resumo.total == 1
    assert resumo.persistidos == 1
    assert resumo.falhas == []
    assert mock_equipe_tech_cls.return_value.sincronizar.called


def test_normalizar_chave_nome_e_extrair_tech_da_equipe():
    assert normalizar_chave_nome("Águia Ivaneide (Facile)") == "aguiaivaneidefacile"
    assert extrair_tech_da_equipe("2520#01 - Conquista Con") == 252001
    assert extrair_tech_da_equipe("1063#1 - Thiago_236") == 106301
    assert extrair_tech_da_equipe("sem_tech_aqui") is None


def test_resolver_vinculos_equipe_tech_prioridade_e_bloqueio_tech_poluida():
    cadastrados = [
        ClienteCadastradoResumo(tech=114601, tech_formatada="1146#01", cliente_nome="Iron Assessoria"),
        ClienteCadastradoResumo(tech=254301, tech_formatada="2543#01", cliente_nome="Águia Ivaneide"),
        ClienteCadastradoResumo(tech=252001, tech_formatada="2520#01", cliente_nome="Conquista Con"),
        ClienteCadastradoResumo(tech=140401, tech_formatada="1404#01", cliente_nome="TC Representação Comercial"),
        ClienteCadastradoResumo(tech=104201, tech_formatada="1042#01", cliente_nome="One Invest Ltda"),
        ClienteCadastradoResumo(tech=2157, tech_formatada="0002#157", cliente_nome="One Invest"),
        ClienteCadastradoResumo(tech=246701, tech_formatada="2467#01", cliente_nome="RJ Soluções", status="inativo"),
        ClienteCadastradoResumo(tech=252401, tech_formatada="2524#01", cliente_nome="RJ Soluções", status="cancelado"),
    ]
    equipes = [
        # 114601 poluída no Callix (3+ raízes distintas) não deve vincular aguiaivaneide/corplar/credstart
        EquipeDiscadorOrigem(discador="callix", equipe="iron", techs_historicos=(114601,)),
        EquipeDiscadorOrigem(discador="callix", equipe="aguiaivaneide", techs_historicos=(114601,)),
        EquipeDiscadorOrigem(discador="callix", equipe="corplar", techs_historicos=(114601,)),
        # IPBox com tech embutida na equipe
        EquipeDiscadorOrigem(discador="ipbox", equipe=" 2520#01 - Conquista Con ", techs_historicos=()),
        # Vonix com múltiplas filas da mesma raiz compartilhando 140401 (NÃO é poluída)
        EquipeDiscadorOrigem(discador="vonix", equipe="tcrepresentacao", techs_historicos=(140401,)),
        EquipeDiscadorOrigem(discador="vonix", equipe="tcrepresentacao01", techs_historicos=(140401,)),
        EquipeDiscadorOrigem(discador="vonix", equipe="tcrepresentacao02", techs_historicos=(140401,)),
        # Histórico confiável (>=100000) prevalece sobre nome curto legado (<100000)
        EquipeDiscadorOrigem(discador="vonix", equipe="oneinvest", techs_historicos=(104201,)),
        # Ambíguo sem ativo único fica pendente
        EquipeDiscadorOrigem(discador="vonix", equipe="rjsolucoes", techs_historicos=()),
    ]
    vinculos = resolver_vinculos_equipe_tech(
        clientes_cadastrados=cadastrados,
        equipes_discadores=equipes,
        de_para_equipe_tech={"iron": 114601},
    )
    por_chave = {(v.discador, v.equipe): v for v in vinculos}

    assert por_chave[("callix", "iron")].tech == 114601
    assert por_chave[("callix", "iron")].origem_vinculo == "de_para_tech"

    assert por_chave[("callix", "aguiaivaneide")].tech == 254301
    assert por_chave[("callix", "aguiaivaneide")].origem_vinculo == "nome_normalizado"

    assert por_chave[("callix", "corplar")].tech is None
    assert por_chave[("callix", "corplar")].origem_vinculo == "pendente"

    assert por_chave[("ipbox", "2520#01 - Conquista Con")].tech == 252001
    assert por_chave[("ipbox", "2520#01 - Conquista Con")].origem_vinculo == "regex_equipe"

    assert por_chave[("vonix", "tcrepresentacao01")].tech == 140401
    assert por_chave[("vonix", "tcrepresentacao01")].origem_vinculo == "historico_confiavel"

    assert por_chave[("vonix", "oneinvest")].tech == 104201
    assert por_chave[("vonix", "oneinvest")].origem_vinculo == "historico_confiavel"

    assert por_chave[("vonix", "rjsolucoes")].tech is None
    assert por_chave[("vonix", "rjsolucoes")].origem_vinculo == "pendente"


def test_database_equipe_tech_preserva_vinculos_manuais_no_upsert():
    fake_conn = MagicMock()
    fake_conn.cursor = MagicMock()
    fake_conn.conexao = MagicMock()

    repo = DatabaseEquipeTech(conexao_compartilhada=fake_conn)
    assert "validado = FALSE" in repo.query_upsert
    assert "origem_vinculo <> 'manual'" in repo.query_upsert

    qtd = repo.salvar_vinculos(
        [
            {
                "discador": "ipbox",
                "equipe": "2520#01 - Conquista Con",
                "tech": 252001,
                "origem_vinculo": "regex_equipe",
                "confianca": "alta",
            }
        ]
    )
    assert qtd == 1
    assert fake_conn.cursor.executemany.called
    assert fake_conn.conexao.commit.called
