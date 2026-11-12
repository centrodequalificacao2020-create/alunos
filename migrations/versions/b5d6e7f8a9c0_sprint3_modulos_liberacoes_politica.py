"""Sprint 3: módulos, liberações unificadas e política de acesso.

Revision ID: b5d6e7f8a9c0
Revises: f7a8b9c0d1e2
Create Date: 2026-11-12

A migração é idempotente porque ``db.create_all()`` roda em todo startup:
as tabelas novas normalmente já existem quando o Alembic executa. O que a
migração precisa fazer de fato é:

* adicionar ``cursos.politica_acesso`` e ``conteudos.modulo_id``;
* criar/backfillar ``modulos`` a partir de ``conteudos.modulo``;
* criar ``liberacoes`` e copiar as cinco tabelas históricas;
* criar ``entregas_atividade_tentativas`` e backfillar as entregas (DT-25).
"""
from alembic import op
import sqlalchemy as sa
import unicodedata


revision = "b5d6e7f8a9c0"
down_revision = "f7a8b9c0d1e2"
branch_labels = None
depends_on = None


def _tabelas(conn):
    return set(sa.inspect(conn).get_table_names())


def _colunas(conn, tabela):
    return {c["name"] for c in sa.inspect(conn).get_columns(tabela)}


def _criar_modulos(conn):
    if "modulos" in _tabelas(conn):
        return
    op.create_table(
        "modulos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "materia_id", sa.Integer(),
            sa.ForeignKey("materias.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("nome", sa.String(120), nullable=False),
        sa.Column("ordem", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ativo", sa.Integer(), nullable=False, server_default="1"),
        sa.UniqueConstraint(
            "materia_id", "nome", name="uq_modulo_materia_nome"
        ),
    )
    op.create_index("ix_modulos_materia_id", "modulos", ["materia_id"])


def _criar_liberacoes(conn):
    if "liberacoes" in _tabelas(conn):
        return
    op.create_table(
        "liberacoes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "aluno_id", sa.Integer(),
            sa.ForeignKey("alunos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "curso_id", sa.Integer(),
            sa.ForeignKey("cursos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("escopo", sa.String(20), nullable=False),
        sa.Column("referencia_id", sa.Integer(), nullable=False),
        sa.Column(
            "liberado", sa.Integer(), nullable=False, server_default="1"
        ),
        sa.Column(
            "extra_tentativas", sa.Integer(), server_default="0"
        ),
        sa.Column("liberado_por", sa.String(120)),
        sa.Column("liberado_em", sa.String(19)),
        sa.UniqueConstraint(
            "aluno_id", "curso_id", "escopo", "referencia_id",
            name="uq_liberacao_aluno_curso_escopo_ref",
        ),
    )
    op.create_index("ix_liberacoes_aluno", "liberacoes", ["aluno_id"])
    op.create_index("ix_liberacoes_curso", "liberacoes", ["curso_id"])
    op.create_index(
        "ix_liberacoes_aluno_curso", "liberacoes", ["aluno_id", "curso_id"]
    )
    op.create_index(
        "ix_liberacoes_escopo_ref", "liberacoes",
        ["escopo", "referencia_id"],
    )


def _criar_historico_entregas(conn):
    if "entregas_atividade_tentativas" in _tabelas(conn):
        return
    op.create_table(
        "entregas_atividade_tentativas",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "aluno_id", sa.Integer(),
            sa.ForeignKey("alunos.id"), nullable=False,
        ),
        sa.Column(
            "atividade_id", sa.Integer(),
            sa.ForeignKey("atividades.id"), nullable=False,
        ),
        sa.Column(
            "tentativa_num", sa.Integer(), nullable=False,
            server_default="1",
        ),
        sa.Column("arquivo1", sa.String(300)),
        sa.Column("arquivo2", sa.String(300)),
        sa.Column("arquivo3", sa.String(300)),
        sa.Column("entregue_em", sa.String(19)),
        sa.Column("status", sa.String(20), server_default="entregue"),
        sa.Column("nota", sa.Float()),
        sa.Column("feedback", sa.Text()),
        sa.UniqueConstraint(
            "aluno_id", "atividade_id", "tentativa_num",
            name="uq_entrega_atividade_tentativa",
        ),
    )
    op.create_index(
        "ix_entrega_tent_aluno",
        "entregas_atividade_tentativas", ["aluno_id"],
    )
    op.create_index(
        "ix_entrega_tent_atividade",
        "entregas_atividade_tentativas", ["atividade_id"],
    )


def _adicionar_colunas(conn):
    # SQLite aceita ADD COLUMN sem reconstruir a tabela quando a coluna é
    # nullable (ou tem DEFAULT). Evitamos o batch rebuild para não derrubar
    # as FKs de progresso_aulas/notas durante o DROP TABLE interno.
    if "politica_acesso" not in _colunas(conn, "cursos"):
        conn.exec_driver_sql(
            "ALTER TABLE cursos ADD COLUMN politica_acesso "
            "VARCHAR(20) NOT NULL DEFAULT 'manual'"
        )

    _criar_modulos(conn)
    if "modulo_id" not in _colunas(conn, "conteudos"):
        conn.exec_driver_sql(
            "ALTER TABLE conteudos ADD COLUMN modulo_id INTEGER "
            "REFERENCES modulos(id) ON DELETE SET NULL"
        )


def _chave_modulo(nome):
    """Chave de comparação sem acento, sem caixa e sem espaços externos."""
    texto = unicodedata.normalize("NFKD", (nome or "").strip())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return texto.casefold()


def _backfill_modulos(conn):
    # Módulos que já existem (banco criado pelo ORM ou execução anterior).
    existentes = {}
    for linha in conn.execute(sa.text(
        "SELECT id, materia_id, nome FROM modulos ORDER BY id"
    )).mappings():
        existentes[
            (linha["materia_id"], _chave_modulo(linha["nome"]))
        ] = linha["id"]

    proxima_ordem = {
        linha[0]: int(linha[1] or 0)
        for linha in conn.execute(sa.text(
            "SELECT materia_id, MAX(ordem) FROM modulos GROUP BY materia_id"
        ))
    }

    conteudos = conn.execute(sa.text(
        "SELECT id, materia_id, modulo FROM conteudos "
        "WHERE modulo IS NOT NULL AND TRIM(modulo) <> ''"
    )).mappings().all()

    for conteudo in conteudos:
        materia_id = conteudo["materia_id"]
        nome = (conteudo["modulo"] or "").strip()
        chave = (materia_id, _chave_modulo(nome))
        modulo_id = existentes.get(chave)

        if modulo_id is None:
            ordem = proxima_ordem.get(materia_id, 0) + 1
            proxima_ordem[materia_id] = ordem
            conn.execute(sa.text(
                "INSERT INTO modulos (materia_id, nome, ordem, ativo) "
                "VALUES (:m, :n, :o, 1)"
            ), {"m": materia_id, "n": nome, "o": ordem})
            modulo_id = conn.execute(sa.text(
                "SELECT id FROM modulos WHERE materia_id=:m AND ordem=:o"
            ), {"m": materia_id, "o": ordem}).scalar()
            existentes[chave] = modulo_id

        conn.execute(sa.text(
            "UPDATE conteudos SET modulo_id=:mid, modulo=:n WHERE id=:id"
        ), {"mid": modulo_id, "n": nome, "id": conteudo["id"]})


def _inserir_liberacao(conn, aluno_id, curso_id, escopo, referencia_id,
                       liberado, extras, por, em):
    if not aluno_id or not curso_id or not referencia_id:
        return
    conn.execute(sa.text(
        """
        INSERT OR IGNORE INTO liberacoes
            (aluno_id, curso_id, escopo, referencia_id, liberado,
             extra_tentativas, liberado_por, liberado_em)
        VALUES
            (:aluno_id, :curso_id, :escopo, :referencia_id, :liberado,
             :extras, :por, :em)
        """
    ), {
        "aluno_id": aluno_id,
        "curso_id": curso_id,
        "escopo": escopo,
        "referencia_id": referencia_id,
        "liberado": int(liberado or 0),
        "extras": int(extras or 0),
        "por": por,
        "em": em,
    })


def _backfill_liberacoes(conn):
    tabelas = _tabelas(conn)

    if "acesso_conteudo_curso" in tabelas:
        for r in conn.execute(sa.text(
            "SELECT aluno_id, curso_id, liberado, liberado_por, liberado_em "
            "FROM acesso_conteudo_curso"
        )).mappings():
            _inserir_liberacao(
                conn, r["aluno_id"], r["curso_id"], "curso",
                r["curso_id"], r["liberado"], 0,
                r["liberado_por"], r["liberado_em"],
            )

    if "materias_liberadas" in tabelas:
        for r in conn.execute(sa.text(
            """
            SELECT ml.aluno_id, ml.materia_id, ml.liberado,
                   ml.liberado_por, ml.liberado_em,
                   COALESCE(
                       ml.curso_id,
                       m.curso_id,
                       (SELECT MIN(cm.curso_id) FROM cursos_materias cm
                        WHERE cm.materia_id = ml.materia_id)
                   ) AS curso_id
            FROM materias_liberadas ml
            LEFT JOIN materias m ON m.id = ml.materia_id
            """
        )).mappings():
            _inserir_liberacao(
                conn, r["aluno_id"], r["curso_id"], "materia",
                r["materia_id"], r["liberado"], 0,
                r["liberado_por"], r["liberado_em"],
            )

    if "provas_liberadas" in tabelas:
        for r in conn.execute(sa.text(
            """
            SELECT pl.aluno_id, pl.prova_id, pl.liberado,
                   pl.liberado_por, pl.liberado_em, pl.extra_tentativas,
                   p.curso_id
            FROM provas_liberadas pl
            JOIN provas p ON p.id = pl.prova_id
            """
        )).mappings():
            _inserir_liberacao(
                conn, r["aluno_id"], r["curso_id"], "prova",
                r["prova_id"], r["liberado"], r["extra_tentativas"],
                r["liberado_por"], r["liberado_em"],
            )

    if "exercicios_liberados" in tabelas:
        for r in conn.execute(sa.text(
            """
            SELECT el.aluno_id, el.exercicio_id, el.liberado,
                   el.liberado_por, el.liberado_em, el.extra_tentativas,
                   e.materia_id, m.curso_id AS curso_legado
            FROM exercicios_liberados el
            JOIN exercicios e ON e.id = el.exercicio_id
            LEFT JOIN materias m ON m.id = e.materia_id
            """
        )).mappings():
            cursos = [
                row[0] for row in conn.execute(sa.text(
                    "SELECT curso_id FROM cursos_materias WHERE materia_id=:m"
                ), {"m": r["materia_id"]})
            ]
            if not cursos and r["curso_legado"]:
                cursos = [r["curso_legado"]]
            for curso_id in cursos:
                _inserir_liberacao(
                    conn, r["aluno_id"], curso_id, "exercicio",
                    r["exercicio_id"], r["liberado"],
                    r["extra_tentativas"], r["liberado_por"],
                    r["liberado_em"],
                )

    if "atividades_liberadas" in tabelas:
        for r in conn.execute(sa.text(
            """
            SELECT al.aluno_id, al.atividade_id, al.liberado,
                   al.liberado_por, al.liberado_em, al.extra_tentativas,
                   a.curso_id
            FROM atividades_liberadas al
            JOIN atividades a ON a.id = al.atividade_id
            """
        )).mappings():
            _inserir_liberacao(
                conn, r["aluno_id"], r["curso_id"], "atividade",
                r["atividade_id"], r["liberado"], r["extra_tentativas"],
                r["liberado_por"], r["liberado_em"],
            )


def _backfill_historico_entregas(conn):
    conn.execute(sa.text(
        """
        INSERT OR IGNORE INTO entregas_atividade_tentativas
            (aluno_id, atividade_id, tentativa_num, arquivo1, arquivo2,
             arquivo3, entregue_em, status, nota, feedback)
        SELECT e.aluno_id, e.atividade_id, 1, e.arquivo1, e.arquivo2,
               e.arquivo3, e.entregue_em, e.status, e.nota, e.feedback
        FROM entregas_atividade e
        WHERE NOT EXISTS (
            SELECT 1 FROM entregas_atividade_tentativas t
            WHERE t.aluno_id = e.aluno_id
              AND t.atividade_id = e.atividade_id
              AND t.tentativa_num = 1
        )
        """
    ))


def upgrade():
    conn = op.get_bind()
    _adicionar_colunas(conn)
    _criar_liberacoes(conn)
    _criar_historico_entregas(conn)
    _backfill_modulos(conn)
    _backfill_liberacoes(conn)
    _backfill_historico_entregas(conn)


def _reverter_liberacoes(conn):
    """Copia a tabela única de volta para as tabelas históricas."""
    tabelas = _tabelas(conn)
    if "liberacoes" not in tabelas:
        return

    if "acesso_conteudo_curso" in tabelas:
        conn.execute(sa.text(
            """
            INSERT OR IGNORE INTO acesso_conteudo_curso
                (aluno_id, curso_id, liberado, liberado_por, liberado_em)
            SELECT aluno_id, curso_id, liberado, liberado_por, liberado_em
            FROM liberacoes WHERE escopo='curso'
            """
        ))
    if "materias_liberadas" in tabelas:
        conn.execute(sa.text(
            """
            INSERT OR IGNORE INTO materias_liberadas
                (aluno_id, materia_id, curso_id, liberado,
                 liberado_por, liberado_em)
            SELECT aluno_id, referencia_id, curso_id, liberado,
                   liberado_por, liberado_em
            FROM liberacoes WHERE escopo='materia'
            """
        ))
    if "provas_liberadas" in tabelas:
        conn.execute(sa.text(
            """
            INSERT OR IGNORE INTO provas_liberadas
                (aluno_id, prova_id, liberado, liberado_por,
                 liberado_em, extra_tentativas)
            SELECT aluno_id, referencia_id, liberado, liberado_por,
                   liberado_em, extra_tentativas
            FROM liberacoes WHERE escopo='prova'
            """
        ))
    if "exercicios_liberados" in tabelas:
        conn.execute(sa.text(
            """
            INSERT OR IGNORE INTO exercicios_liberados
                (aluno_id, exercicio_id, liberado, liberado_por,
                 liberado_em, extra_tentativas)
            SELECT aluno_id, referencia_id, liberado, liberado_por,
                   liberado_em, extra_tentativas
            FROM liberacoes WHERE escopo='exercicio'
            """
        ))
    if "atividades_liberadas" in tabelas:
        conn.execute(sa.text(
            """
            INSERT OR IGNORE INTO atividades_liberadas
                (aluno_id, atividade_id, liberado, liberado_por,
                 liberado_em, extra_tentativas)
            SELECT aluno_id, referencia_id, liberado, liberado_por,
                   liberado_em, extra_tentativas
            FROM liberacoes WHERE escopo='atividade'
            """
        ))


def downgrade():
    conn = op.get_bind()
    _reverter_liberacoes(conn)

    tabelas = _tabelas(conn)
    if "entregas_atividade_tentativas" in tabelas:
        op.drop_table("entregas_atividade_tentativas")
    if "liberacoes" in tabelas:
        op.drop_table("liberacoes")

    # SQLite não permite DROP COLUMN com FK em transação e o rebuild de
    # ``conteudos`` derrubaria as FKs de progresso_aulas/notas. O downgrade
    # zera a referência e tenta remover a coluna; se o SQLite recusar, ela
    # permanece vazia (inofensiva para o modelo anterior).
    if "conteudos" in tabelas and "modulo_id" in _colunas(conn, "conteudos"):
        conn.execute(sa.text("UPDATE conteudos SET modulo_id=NULL"))
        try:
            conn.exec_driver_sql(
                "ALTER TABLE conteudos DROP COLUMN modulo_id"
            )
        except Exception:
            pass

    if "modulos" in _tabelas(conn):
        try:
            op.drop_table("modulos")
        except Exception:
            pass

    if (
        "cursos" in _tabelas(conn)
        and "politica_acesso" in _colunas(conn, "cursos")
    ):
        try:
            conn.exec_driver_sql(
                "ALTER TABLE cursos DROP COLUMN politica_acesso"
            )
        except Exception:
            pass
