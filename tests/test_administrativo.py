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
from src.rivex.database.database_administrativo.database_clientes_cadastrados import (
    DatabaseClientesCadastrados,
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
    ):
        mock_db_cls.return_value.salvar_registros.return_value = 1
        resumo = PipelineAdm(
            credenciais=CredenciaisTrello(api_key="k", token="t", board_id="WIlXlusn")
        ).executar(data=date(2026, 12, 2))

    assert resumo.pipeline == "administrativo"
    assert resumo.total == 1
    assert resumo.persistidos == 1
    assert resumo.falhas == []
