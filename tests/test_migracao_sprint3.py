"""Testes da migração ``b5d6e7f8a9c0`` (Sprint 3).

Cobre o cenário real: banco antigo com as cinco tabelas de liberação,
``Conteudo.modulo`` em texto livre e entregas de atividade sem histórico.
A migração precisa adicionar as colunas, criar módulos/liberações/histórico
e copiar os dados sem perder linhas.
"""
from __future__ import annotations

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine

from migrations.versions import (
    b5d6e7f8a9c0_sprint3_modulos_liberacoes_politica as migracao,
)


def _conexao(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'sprint3.db'}")
    con = engine.connect()
    for sql in (
        "CREATE TABLE alunos (id INTEGER PRIMARY KEY)",
        "CREATE TABLE cursos (id INTEGER PRIMARY KEY)",
        "CREATE TABLE materias (id INTEGER PRIMARY KEY,"
        " curso_id INTEGER REFERENCES cursos(id))",
        "CREATE TABLE cursos_materias (id INTEGER PRIMARY KEY,"
        " curso_id INTEGER, materia_id INTEGER)",
        "CREATE TABLE conteudos (id INTEGER PRIMARY KEY,"
        " materia_id INTEGER, modulo VARCHAR(60))",
        "CREATE TABLE provas (id INTEGER PRIMARY KEY,"
        " curso_id INTEGER REFERENCES cursos(id))",
        "CREATE TABLE exercicios (id INTEGER PRIMARY KEY,"
        " materia_id INTEGER REFERENCES materias(id))",
        "CREATE TABLE atividades (id INTEGER PRIMARY KEY,"
        " curso_id INTEGER REFERENCES cursos(id))",
        "CREATE TABLE acesso_conteudo_curso (id INTEGER PRIMARY KEY,"
        " aluno_id INTEGER, curso_id INTEGER, liberado INTEGER,"
        " liberado_por TEXT, liberado_em TEXT,"
        " UNIQUE (aluno_id, curso_id))",
        "CREATE TABLE materias_liberadas (id INTEGER PRIMARY KEY,"
        " aluno_id INTEGER, materia_id INTEGER, curso_id INTEGER,"
        " liberado INTEGER, liberado_por TEXT, liberado_em TEXT,"
        " UNIQUE (aluno_id, materia_id))",
        "CREATE TABLE provas_liberadas (id INTEGER PRIMARY KEY,"
        " aluno_id INTEGER, prova_id INTEGER, liberado INTEGER,"
        " liberado_por TEXT, liberado_em TEXT, extra_tentativas INTEGER,"
        " UNIQUE (aluno_id, prova_id))",
        "CREATE TABLE exercicios_liberados (id INTEGER PRIMARY KEY,"
        " aluno_id INTEGER, exercicio_id INTEGER, liberado INTEGER,"
        " liberado_por TEXT, liberado_em TEXT, extra_tentativas INTEGER,"
        " UNIQUE (aluno_id, exercicio_id))",
        "CREATE TABLE atividades_liberadas (id INTEGER PRIMARY KEY,"
        " aluno_id INTEGER, atividade_id INTEGER, liberado INTEGER,"
        " liberado_por TEXT, liberado_em TEXT, extra_tentativas INTEGER,"
        " UNIQUE (aluno_id, atividade_id))",
        "CREATE TABLE entregas_atividade (id INTEGER PRIMARY KEY,"
        " aluno_id INTEGER, atividade_id INTEGER, arquivo1 VARCHAR(300),"
        " arquivo2 VARCHAR(300), arquivo3 VARCHAR(300),"
        " entregue_em VARCHAR(19), status VARCHAR(20), nota FLOAT,"
        " feedback TEXT)",
    ):
        con.exec_driver_sql(sql)

    for sql in (
        "INSERT INTO alunos VALUES (1)",
        "INSERT INTO cursos VALUES (1)",
        "INSERT INTO materias VALUES (1, 1)",
        "INSERT INTO cursos_materias VALUES (1, 1, 1)",
        # Nomes equivalentes após normalização (espaço, caixa e acento)
        # devem virar um único módulo.
        "INSERT INTO conteudos VALUES (1, 1, 'Módulo A')",
        "INSERT INTO conteudos VALUES (2, 1, ' modulo a ')",
        "INSERT INTO provas VALUES (1, 1)",
        "INSERT INTO exercicios VALUES (1, 1)",
        "INSERT INTO atividades VALUES (1, 1)",
        "INSERT INTO acesso_conteudo_curso VALUES "
        "(1, 1, 1, 1, 'Admin', '2026-01-01 10:00:00')",
        "INSERT INTO materias_liberadas VALUES "
        "(1, 1, 1, 1, 0, 'Admin', '2026-01-02 10:00:00')",
        "INSERT INTO provas_liberadas VALUES "
        "(1, 1, 1, 1, 'Admin', '2026-01-03 10:00:00', 2)",
        "INSERT INTO exercicios_liberados VALUES "
        "(1, 1, 1, 1, 'Admin', '2026-01-04 10:00:00', 1)",
        "INSERT INTO atividades_liberadas VALUES "
        "(1, 1, 1, 0, 'Admin', '2026-01-05 10:00:00', 0)",
        "INSERT INTO entregas_atividade VALUES "
        "(1, 1, 1, '/a.pdf', NULL, NULL, '2026-01-06 10:00:00',"
        " 'entregue', 8.5, 'ok')",
    ):
        con.exec_driver_sql(sql)
    con.commit()
    return con


def _rodar(con, funcao):
    contexto = MigrationContext.configure(con)
    with Operations.context(contexto):
        funcao()


def _tabelas(con):
    return {
        linha[0]
        for linha in con.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }


class TestMigracaoSprint3:
    def test_upgrade_cria_estrutura_e_backfill(self, tmp_path):
        con = _conexao(tmp_path)
        _rodar(con, migracao.upgrade)

        tabelas = _tabelas(con)
        assert {
            "modulos", "liberacoes", "entregas_atividade_tentativas"
        } <= tabelas

        politica = con.exec_driver_sql(
            "SELECT politica_acesso FROM cursos WHERE id=1"
        ).fetchone()[0]
        assert politica == "manual"

        modulos = con.exec_driver_sql(
            "SELECT id, nome FROM modulos"
        ).fetchall()
        assert len(modulos) == 1

        conteudos = con.exec_driver_sql(
            "SELECT modulo_id FROM conteudos ORDER BY id"
        ).fetchall()
        assert conteudos[0][0] == conteudos[1][0] == modulos[0][0]

        liberacoes = {
            linha[0]: (linha[1], linha[2])
            for linha in con.exec_driver_sql(
                "SELECT escopo, liberado, extra_tentativas FROM liberacoes"
            )
        }
        assert liberacoes["curso"] == (1, 0)
        assert liberacoes["materia"] == (0, 0)
        assert liberacoes["prova"] == (1, 2)
        assert liberacoes["exercicio"] == (1, 1)
        assert liberacoes["atividade"] == (0, 0)

        entrega = con.exec_driver_sql(
            "SELECT tentativa_num, arquivo1, status, nota "
            "FROM entregas_atividade_tentativas"
        ).fetchone()
        assert entrega == (1, "/a.pdf", "entregue", 8.5)

    def test_upgrade_idempotente(self, tmp_path):
        con = _conexao(tmp_path)
        _rodar(con, migracao.upgrade)
        _rodar(con, migracao.upgrade)

        assert con.exec_driver_sql(
            "SELECT COUNT(*) FROM modulos"
        ).fetchone()[0] == 1
        assert con.exec_driver_sql(
            "SELECT COUNT(*) FROM liberacoes"
        ).fetchone()[0] == 5
        assert con.exec_driver_sql(
            "SELECT COUNT(*) FROM entregas_atividade_tentativas"
        ).fetchone()[0] == 1

    def test_downgrade_volta_para_tabelas_legadas(self, tmp_path):
        con = _conexao(tmp_path)
        _rodar(con, migracao.upgrade)
        _rodar(con, migracao.downgrade)

        assert "liberacoes" not in _tabelas(con)
        assert "modulos" not in _tabelas(con)
        assert "entregas_atividade_tentativas" not in _tabelas(con)

        assert con.exec_driver_sql(
            "SELECT COUNT(*) FROM materias_liberadas"
        ).fetchone()[0] == 1
        assert con.exec_driver_sql(
            "SELECT COUNT(*) FROM provas_liberadas"
        ).fetchone()[0] == 1
        assert con.exec_driver_sql(
            "SELECT COUNT(*) FROM exercicios_liberados"
        ).fetchone()[0] == 1
        assert con.exec_driver_sql(
            "SELECT COUNT(*) FROM atividades_liberadas"
        ).fetchone()[0] == 1
