"""Testes da migração ``c6d7e8f9a0b1`` (Sprint 4).

A migração adiciona ``modulo_id`` a provas, exercícios e atividades. O
backfill é conservador: só associa quando a matéria tem um único módulo
ativo, porque nesse caso não há ambiguidade de bloco.
"""
from __future__ import annotations

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

from migrations.versions import (
    c6d7e8f9a0b1_sprint4_modulo_avaliacoes as migracao,
)


def _conexao(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'sprint4.db'}")
    con = engine.connect()
    for sql in (
        "CREATE TABLE cursos (id INTEGER PRIMARY KEY)",
        "CREATE TABLE materias (id INTEGER PRIMARY KEY,"
        " curso_id INTEGER REFERENCES cursos(id))",
        "CREATE TABLE modulos (id INTEGER PRIMARY KEY,"
        " materia_id INTEGER NOT NULL REFERENCES materias(id),"
        " nome VARCHAR(120) NOT NULL, ordem INTEGER NOT NULL DEFAULT 0,"
        " ativo INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE provas (id INTEGER PRIMARY KEY,"
        " curso_id INTEGER REFERENCES cursos(id),"
        " materia_id INTEGER REFERENCES materias(id))",
        "CREATE TABLE exercicios (id INTEGER PRIMARY KEY,"
        " materia_id INTEGER REFERENCES materias(id))",
        "CREATE TABLE atividades (id INTEGER PRIMARY KEY,"
        " curso_id INTEGER REFERENCES cursos(id),"
        " materia_id INTEGER REFERENCES materias(id))",
    ):
        con.exec_driver_sql(sql)

    for sql in (
        "INSERT INTO cursos VALUES (1)",
        "INSERT INTO cursos VALUES (2)",
        "INSERT INTO materias VALUES (1, 1)",
        "INSERT INTO materias VALUES (2, 2)",
        # Matéria 1: um único módulo ativo -> backfill seguro.
        "INSERT INTO modulos VALUES (10, 1, 'Módulo Único', 1, 1)",
        # Matéria 2: dois módulos ativos -> não há como inferir.
        "INSERT INTO modulos VALUES (20, 2, 'Módulo I', 1, 1)",
        "INSERT INTO modulos VALUES (21, 2, 'Módulo II', 2, 1)",
        "INSERT INTO provas VALUES (1, 1, 1)",
        "INSERT INTO provas VALUES (2, 2, 2)",
        "INSERT INTO exercicios VALUES (1, 1)",
        "INSERT INTO exercicios VALUES (2, 2)",
        "INSERT INTO atividades VALUES (1, 1, 1)",
        "INSERT INTO atividades VALUES (2, 2, 2)",
    ):
        con.exec_driver_sql(sql)
    con.commit()
    return con


def _rodar(con, funcao):
    contexto = MigrationContext.configure(con)
    with Operations.context(contexto):
        funcao()


def _colunas(con, tabela):
    return {c["name"] for c in inspect(con).get_columns(tabela)}


class TestMigracaoSprint4:
    def test_upgrade_adiciona_colunas_e_faz_backfill_conservador(
        self, tmp_path
    ):
        con = _conexao(tmp_path)
        _rodar(con, migracao.upgrade)

        for tabela in ("provas", "exercicios", "atividades"):
            assert "modulo_id" in _colunas(con, tabela)

        assert con.exec_driver_sql(
            "SELECT modulo_id FROM provas ORDER BY id"
        ).fetchall() == [(10,), (None,)]
        assert con.exec_driver_sql(
            "SELECT modulo_id FROM exercicios ORDER BY id"
        ).fetchall() == [(10,), (None,)]
        assert con.exec_driver_sql(
            "SELECT modulo_id FROM atividades ORDER BY id"
        ).fetchall() == [(10,), (None,)]

    def test_upgrade_idempotente(self, tmp_path):
        con = _conexao(tmp_path)
        _rodar(con, migracao.upgrade)
        _rodar(con, migracao.upgrade)

        assert con.exec_driver_sql(
            "SELECT modulo_id FROM provas WHERE id=1"
        ).fetchone()[0] == 10
        assert con.exec_driver_sql(
            "SELECT COUNT(*) FROM exercicios WHERE modulo_id IS NULL"
        ).fetchone()[0] == 1

    def test_downgrade_nao_quebra_dados(self, tmp_path):
        con = _conexao(tmp_path)
        _rodar(con, migracao.upgrade)
        _rodar(con, migracao.downgrade)

        for tabela in ("provas", "exercicios", "atividades"):
            colunas = _colunas(con, tabela)
            if "modulo_id" in colunas:
                assert con.exec_driver_sql(
                    f"SELECT COUNT(*) FROM {tabela} WHERE modulo_id IS NOT NULL"
                ).fetchone()[0] == 0
