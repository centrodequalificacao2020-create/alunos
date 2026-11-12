"""Sprint 4: módulos passam a agrupar provas, exercícios e atividades.

Revision ID: c6d7e8f9a0b1
Revises: b5d6e7f8a9c0
Create Date: 2026-11-12

A opção 2 do redesenho de liberações permite que um módulo/bloco libere
também as avaliações. Para isso, ``provas``, ``exercicios`` e ``atividades``
recebem uma referência opcional para ``modulos``.

A migração é idempotente porque ``db.create_all()`` roda no startup e pode
já ter criado as colunas em bancos novos. O backfill é conservador: só
associa avaliações quando a matéria possui **exatamente um módulo ativo**.
Matérias com mais de um módulo permanecem sem associação para que o vínculo
seja escolhido explicitamente no formulário de edição.
"""
from alembic import op
import sqlalchemy as sa


revision = "c6d7e8f9a0b1"
down_revision = "b5d6e7f8a9c0"
branch_labels = None
depends_on = None

_TABELAS = ("provas", "exercicios", "atividades")
_INDICES = {
    "provas": "ix_provas_modulo_id",
    "exercicios": "ix_exercicios_modulo_id",
    "atividades": "ix_atividades_modulo_id",
}


def _tabelas(conn):
    return set(sa.inspect(conn).get_table_names())


def _colunas(conn, tabela):
    return {c["name"] for c in sa.inspect(conn).get_columns(tabela)}


def _adicionar_colunas(conn):
    tabelas = _tabelas(conn)
    for tabela in _TABELAS:
        if tabela not in tabelas:
            continue
        if "modulo_id" not in _colunas(conn, tabela):
            conn.exec_driver_sql(
                f"ALTER TABLE {tabela} ADD COLUMN modulo_id INTEGER "
                "REFERENCES modulos(id) ON DELETE SET NULL"
            )


def _criar_indices(conn):
    tabelas = _tabelas(conn)
    for tabela, indice in _INDICES.items():
        if tabela not in tabelas:
            continue
        conn.exec_driver_sql(
            f"CREATE INDEX IF NOT EXISTS {indice} "
            f"ON {tabela} (modulo_id)"
        )


def _associar_modulo_unico(conn):
    """Backfill conservador para matérias com um único módulo ativo.

    Avaliações já associadas são preservadas. A associação só ocorre quando
    existe um único módulo ativo da matéria; qualquer ambiguidade fica para
    o formulário de edição.
    """
    tabelas = _tabelas(conn)
    if "modulos" not in tabelas:
        return

    modulos_unicos = {
        linha[0]: linha[1]
        for linha in conn.execute(sa.text(
            """
            SELECT materia_id, MIN(id)
            FROM modulos
            WHERE ativo = 1
            GROUP BY materia_id
            HAVING COUNT(*) = 1
            """
        ))
    }
    if not modulos_unicos:
        return

    for tabela in _TABELAS:
        if tabela not in tabelas:
            continue
        if "modulo_id" not in _colunas(conn, tabela):
            continue
        if "materia_id" not in _colunas(conn, tabela):
            continue
        for materia_id, modulo_id in modulos_unicos.items():
            conn.execute(sa.text(
                f"""
                UPDATE {tabela}
                SET modulo_id = :modulo_id
                WHERE materia_id = :materia_id AND modulo_id IS NULL
                """
            ), {"modulo_id": modulo_id, "materia_id": materia_id})


def upgrade():
    conn = op.get_bind()
    _adicionar_colunas(conn)
    _criar_indices(conn)
    _associar_modulo_unico(conn)


def downgrade():
    conn = op.get_bind()
    tabelas = _tabelas(conn)

    for tabela, indice in _INDICES.items():
        if tabela in tabelas:
            conn.exec_driver_sql(f"DROP INDEX IF EXISTS {indice}")

    for tabela in _TABELAS:
        if tabela not in tabelas or "modulo_id" not in _colunas(conn, tabela):
            continue
        try:
            conn.exec_driver_sql(
                f"ALTER TABLE {tabela} DROP COLUMN modulo_id"
            )
        except Exception:
            # SQLite antigo ou FK em uso: manter a coluna vazia é inofensivo.
            conn.execute(sa.text(
                f"UPDATE {tabela} SET modulo_id = NULL"
            ))
