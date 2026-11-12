from db import db
from datetime import datetime
from enums import (
    PerfilUsuario, StatusMatricula, StatusAluno,
    StatusMensalidade, StatusFrequencia, ResultadoNota, StatusCertificado
)

PERFIS_VALIDOS   = PerfilUsuario.valores()
STATUS_MATRICULA = StatusMatricula.valores()


class Usuario(db.Model):
    __tablename__ = "usuarios"
    id              = db.Column(db.Integer, primary_key=True)
    usuario         = db.Column(db.String(80), unique=True, nullable=False)
    senha           = db.Column(db.String(256), nullable=False)
    nome            = db.Column(db.String(120))
    perfil          = db.Column(db.String(40), default=PerfilUsuario.SECRETARIA.value)
    cpf             = db.Column(db.String(14))
    data_nascimento = db.Column(db.String(10))
    status          = db.Column(db.String(20), default=StatusAluno.ATIVO.value)
    telefone        = db.Column(db.String(20))
    email           = db.Column(db.String(120))
    endereco        = db.Column(db.String(200))


class Curso(db.Model):
    __tablename__ = "cursos"
    id              = db.Column(db.Integer, primary_key=True)
    nome            = db.Column(db.String(120), nullable=False)
    valor_mensal    = db.Column(db.Float, default=0)
    valor_matricula = db.Column(db.Float, default=0)
    parcelas        = db.Column(db.Integer, default=1)
    valor_total     = db.Column(db.Float, default=0)
    tipo            = db.Column(db.String(60))
    duracao         = db.Column(db.String(60))
    # Sprint 3: política padrão do curso quando não há override explícito.
    # ``manual`` (default) mantém o comportamento histórico (negado);
    # ``aberta`` libera todo o conteúdo para matrícula ativa.
    politica_acesso = db.Column(
        db.String(20), nullable=False, default="manual",
        server_default="manual",
    )
    alunos          = db.relationship("Aluno",     back_populates="curso_rel", lazy=True)
    matriculas      = db.relationship("Matricula", backref="curso", lazy=True)
    materias        = db.relationship("Materia",   backref="curso", lazy=True)


class Turma(db.Model):
    __tablename__ = "turmas"
    id         = db.Column(db.Integer, primary_key=True)
    nome       = db.Column(db.String(120), nullable=False)
    modalidade = db.Column(db.String(20), nullable=False)
    tipo       = db.Column(db.String(20), nullable=False)
    curso_id   = db.Column(db.Integer, db.ForeignKey("cursos.id"))
    curso      = db.relationship("Curso", backref="turmas")
    alunos_turma = db.relationship("TurmaAluno", backref="turma", lazy=True,
                                   cascade="all, delete-orphan")


class TurmaAluno(db.Model):
    __tablename__ = "turma_alunos"
    __table_args__ = (db.UniqueConstraint("turma_id", "aluno_id"),)
    id       = db.Column(db.Integer, primary_key=True)
    turma_id = db.Column(db.Integer, db.ForeignKey("turmas.id"), nullable=False)
    aluno_id = db.Column(db.Integer, db.ForeignKey("alunos.id"), nullable=False)


class LoginHistoricoAluno(db.Model):
    __tablename__ = "login_historico_aluno"
    __table_args__ = (
        db.Index("ix_login_hist_aluno_id", "aluno_id"),
        db.Index("ix_login_hist_login_em", "login_em"),
    )
    id         = db.Column(db.Integer, primary_key=True)
    aluno_id   = db.Column(db.Integer, db.ForeignKey("alunos.id"), nullable=False)
    login_em   = db.Column(db.String(19), nullable=False)
    ip         = db.Column(db.String(45))
    user_agent = db.Column(db.String(300))


class ContratoAceite(db.Model):
    """Log imutável de cada aceite de contrato pelo aluno.
    Uma linha por aceite — nunca é atualizada, apenas inserida.
    Serve como prova eletrônica (MP 2.200-2/2001, art. 10).
    """
    __tablename__ = "contrato_aceites"
    __table_args__ = (
        db.Index("ix_contrato_aceite_aluno_id", "aluno_id"),
        db.Index("ix_contrato_aceite_aceito_em", "aceito_em"),
    )
    id             = db.Column(db.Integer, primary_key=True)
    aluno_id       = db.Column(db.Integer, db.ForeignKey("alunos.id"), nullable=False)
    versao         = db.Column(db.String(20),  nullable=False, default="v1.0")
    hash_contrato  = db.Column(db.String(64),  nullable=False)   # SHA-256 hex
    aceito_em      = db.Column(db.String(19),  nullable=False)   # YYYY-MM-DD HH:MM:SS
    ip             = db.Column(db.String(45),  nullable=True)    # IPv4 ou IPv6
    user_agent     = db.Column(db.String(500), nullable=True)


class Aluno(db.Model):
    __tablename__ = "alunos"
    id                     = db.Column(db.Integer, primary_key=True)
    nome                   = db.Column(db.String(120), nullable=False)
    cpf                    = db.Column(db.String(14))
    rg                     = db.Column(db.String(20))
    data_nascimento        = db.Column(db.String(10))
    telefone               = db.Column(db.String(20))
    whatsapp               = db.Column(db.String(20))
    telefone_contato       = db.Column(db.String(20))
    email                  = db.Column(db.String(120))
    endereco               = db.Column(db.String(200))
    complemento            = db.Column(db.String(100))
    bairro                 = db.Column(db.String(100))
    cidade                 = db.Column(db.String(100))
    estado                 = db.Column(db.String(2))
    cep                    = db.Column(db.String(9))
    status                 = db.Column(db.String(40), default=StatusAluno.ATIVO.value)
    curso_id               = db.Column(db.Integer, db.ForeignKey("cursos.id"))
    responsavel_nome       = db.Column(db.String(120))
    responsavel_cpf        = db.Column(db.String(14))
    responsavel_telefone   = db.Column(db.String(20))
    responsavel_parentesco = db.Column(db.String(40))
    senha                  = db.Column(db.String(256))
    # NULL  = aluno cadastrado antes da implantacao do contrato digital (isento)
    # False = secretaria solicitou nova assinatura (sera redirecionado)
    # True  = contrato assinado
    contrato_assinado      = db.Column(db.Boolean, default=False, nullable=True)
    contrato_assinado_em   = db.Column(db.String(19), nullable=True)

    curso_rel    = db.relationship("Curso",      back_populates="alunos", lazy=True, foreign_keys=[curso_id])
    mensalidades = db.relationship("Mensalidade", backref="aluno", lazy=True)
    matriculas   = db.relationship("Matricula",   backref="aluno", lazy=True)
    frequencias  = db.relationship("Frequencia",  backref="aluno", lazy=True)
    notas        = db.relationship("Nota",         backref="aluno", lazy=True)
    login_historico = db.relationship(
        "LoginHistoricoAluno", backref="aluno", lazy=True,
        cascade="all, delete-orphan",
        primaryjoin="Aluno.id == LoginHistoricoAluno.aluno_id",
        foreign_keys="[LoginHistoricoAluno.aluno_id]",
    )
    contrato_aceites = db.relationship(
        "ContratoAceite", backref="aluno", lazy=True,
        cascade="all, delete-orphan",
        primaryjoin="Aluno.id == ContratoAceite.aluno_id",
        foreign_keys="[ContratoAceite.aluno_id]",
        order_by="ContratoAceite.aceito_em.desc()",
    )

    @property
    def matricula_ativa(self):
        return next(
            (m for m in self.matriculas
             if (m.status or "").strip().upper() == StatusMatricula.ATIVA.value),
            None
        )

    @property
    def curso_ativo(self):
        m = self.matricula_ativa
        return m.curso if m else None


# ─── Tabelas históricas de liberação (arquivo/rollback) ──────────────────────
# A fonte de verdade a partir do Sprint 3 é ``Liberacao``. Estas classes
# permanecem mapeadas apenas para que a migração consiga copiar os dados
# antigos e para permitir downgrade. Nenhuma rota/serviço novo as consulta.


class AcessoConteudoCurso(db.Model):
    __tablename__ = "acesso_conteudo_curso"
    __table_args__ = (
        db.UniqueConstraint("aluno_id", "curso_id", name="uq_acesso_aluno_curso"),
        db.Index("ix_acesso_cont_aluno", "aluno_id"),
        db.Index("ix_acesso_cont_curso",  "curso_id"),
    )
    id           = db.Column(db.Integer, primary_key=True)
    aluno_id     = db.Column(db.Integer, db.ForeignKey("alunos.id"), nullable=False)
    curso_id     = db.Column(db.Integer, db.ForeignKey("cursos.id"), nullable=False)
    liberado     = db.Column(db.Integer, nullable=False, default=0)
    liberado_por = db.Column(db.String(120))
    liberado_em  = db.Column(db.String(19))


class MateriaLiberada(db.Model):
    """Libera uma materia para um aluno dentro de um curso especifico."""
    __tablename__ = "materias_liberadas"
    __table_args__ = (
        db.UniqueConstraint("aluno_id", "materia_id", "curso_id", name="uq_materia_liberada"),
        db.Index("ix_mat_lib_aluno",   "aluno_id"),
        db.Index("ix_mat_lib_materia", "materia_id"),
        db.Index("ix_mat_lib_curso",   "curso_id"),
    )
    id           = db.Column(db.Integer, primary_key=True)
    aluno_id     = db.Column(db.Integer, db.ForeignKey("alunos.id"), nullable=False)
    materia_id   = db.Column(db.Integer, db.ForeignKey("materias.id"), nullable=False)
    curso_id     = db.Column(db.Integer, db.ForeignKey("cursos.id"), nullable=False)
    liberado     = db.Column(db.Integer, nullable=False, default=1)
    liberado_por = db.Column(db.String(120))
    liberado_em  = db.Column(db.String(19))


class ProvaLiberada(db.Model):
    __tablename__ = "provas_liberadas"
    __table_args__ = (
        db.UniqueConstraint("aluno_id", "prova_id", name="uq_prova_liberada"),
        db.Index("ix_prova_lib_aluno", "aluno_id"),
        db.Index("ix_prova_lib_prova", "prova_id"),
    )
    id           = db.Column(db.Integer, primary_key=True)
    aluno_id     = db.Column(db.Integer, db.ForeignKey("alunos.id"), nullable=False)
    prova_id     = db.Column(db.Integer, db.ForeignKey("provas.id"), nullable=False)
    liberado     = db.Column(db.Integer, nullable=False, default=1)
    liberado_por = db.Column(db.String(120))
    liberado_em  = db.Column(db.String(19))
    extra_tentativas = db.Column(db.Integer, default=0)


class ExercicioLiberado(db.Model):
    """Libera um exercicio para um aluno especifico."""
    __tablename__ = "exercicios_liberados"
    __table_args__ = (
        db.UniqueConstraint("aluno_id", "exercicio_id", name="uq_exercicio_liberado"),
        db.Index("ix_ex_lib_aluno",     "aluno_id"),
        db.Index("ix_ex_lib_exercicio", "exercicio_id"),
    )
    id            = db.Column(db.Integer, primary_key=True)
    aluno_id      = db.Column(db.Integer, db.ForeignKey("alunos.id"), nullable=False)
    exercicio_id  = db.Column(db.Integer, db.ForeignKey("exercicios.id"), nullable=False)
    liberado      = db.Column(db.Integer, nullable=False, default=1)
    liberado_por  = db.Column(db.String(120))
    liberado_em   = db.Column(db.String(19))
    extra_tentativas = db.Column(db.Integer, default=0)


class AtividadeLiberada(db.Model):
    """Controla liberacao e tentativas extras de atividade por aluno."""
    __tablename__ = "atividades_liberadas"
    __table_args__ = (
        db.UniqueConstraint("aluno_id", "atividade_id", name="uq_atividade_liberada"),
        db.Index("ix_atv_lib_aluno",     "aluno_id"),
        db.Index("ix_atv_lib_atividade", "atividade_id"),
    )
    id               = db.Column(db.Integer, primary_key=True)
    aluno_id         = db.Column(db.Integer, db.ForeignKey("alunos.id"),     nullable=False)
    atividade_id     = db.Column(db.Integer, db.ForeignKey("atividades.id"), nullable=False)
    liberado         = db.Column(db.Integer, nullable=False, default=1)
    liberado_por     = db.Column(db.String(120))
    liberado_em      = db.Column(db.String(19))
    extra_tentativas = db.Column(db.Integer, default=0)
    aluno     = db.relationship("Aluno",     backref="atividades_liberadas", lazy=True)
    atividade = db.relationship("Atividade", backref="atv_liberacoes", lazy=True)


class Liberacao(db.Model):
    """Fonte única de liberações a partir do Sprint 3.

    Substitui as tabelas ``acesso_conteudo_curso``, ``materias_liberadas``,
    ``provas_liberadas``, ``exercicios_liberados`` e ``atividades_liberadas``
    como fonte de verdade. As tabelas antigas permanecem apenas como
    arquivo/rollback e são migradas por ``upgrade()``.

    O escopo define o nível da árvore acadêmica:

    * ``curso``      → ``referencia_id`` é o id do curso;
    * ``materia``    → id da matéria;
    * ``modulo``     → id do módulo;
    * ``conteudo``   → id da aula;
    * ``prova``      → id da prova;
    * ``exercicio``  → id do exercício;
    * ``atividade``  → id da atividade.

    ``curso_id`` participa da chave porque a mesma matéria (e o mesmo
    exercício) pode estar vinculada a mais de um curso.
    """

    __tablename__ = "liberacoes"
    __table_args__ = (
        db.UniqueConstraint(
            "aluno_id", "curso_id", "escopo", "referencia_id",
            name="uq_liberacao_aluno_curso_escopo_ref",
        ),
        db.Index("ix_liberacoes_aluno", "aluno_id"),
        db.Index("ix_liberacoes_curso", "curso_id"),
        db.Index("ix_liberacoes_aluno_curso", "aluno_id", "curso_id"),
        db.Index("ix_liberacoes_escopo_ref", "escopo", "referencia_id"),
    )
    id               = db.Column(db.Integer, primary_key=True)
    aluno_id         = db.Column(
        db.Integer, db.ForeignKey("alunos.id", ondelete="CASCADE"),
        nullable=False,
    )
    curso_id         = db.Column(
        db.Integer, db.ForeignKey("cursos.id", ondelete="CASCADE"),
        nullable=False,
    )
    escopo           = db.Column(db.String(20), nullable=False)
    referencia_id    = db.Column(db.Integer, nullable=False)
    liberado         = db.Column(db.Integer, nullable=False, default=1)
    extra_tentativas = db.Column(db.Integer, default=0)
    liberado_por     = db.Column(db.String(120))
    liberado_em      = db.Column(db.String(19))
    aluno            = db.relationship("Aluno", backref="liberacoes", lazy=True)
    curso            = db.relationship("Curso", backref="liberacoes", lazy=True)


class Matricula(db.Model):
    __tablename__ = "matriculas"
    id                  = db.Column(db.Integer, primary_key=True)
    aluno_id            = db.Column(db.Integer, db.ForeignKey("alunos.id"),
                                    nullable=False, index=True)
    curso_id            = db.Column(db.Integer, db.ForeignKey("cursos.id"),
                                    nullable=False)
    tipo_curso          = db.Column(db.String(60), default="")
    data_matricula      = db.Column(db.String(10))
    data_cadastro       = db.Column(db.String(19))
    status              = db.Column(db.String(20), default=StatusMatricula.ATIVA.value)
    valor_matricula     = db.Column(db.Float, default=0)
    valor_mensalidade   = db.Column(db.Float, default=0)
    quantidade_parcelas = db.Column(db.Integer, default=1)
    material_didatico   = db.Column(db.String(20))
    valor_material      = db.Column(db.Float, default=0)
    observacao          = db.Column(db.Text)

    mensalidades_matricula = db.relationship(
        "Mensalidade",
        foreign_keys="[Mensalidade.aluno_id]",
        primaryjoin="Matricula.aluno_id == Mensalidade.aluno_id",
        lazy=True,
        viewonly=True,
        overlaps="aluno,mensalidades",
    )

    def save(self, session):
        valor = (self.status or StatusMatricula.ATIVA.value).upper().strip()
        if valor not in StatusMatricula.valores():
            valor = StatusMatricula.ATIVA.value
        self.status = valor
        if not self.data_cadastro:
            self.data_cadastro = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        session.add(self)


class Mensalidade(db.Model):
    __tablename__ = "mensalidades"
    __table_args__ = (
        db.Index("ix_mensalidades_aluno_id",  "aluno_id"),
        db.Index("ix_mensalidades_vencimento", "vencimento"),
        db.Index("ix_mensalidades_status",     "status"),
    )
    id                = db.Column(db.Integer, primary_key=True)
    aluno_id          = db.Column(db.Integer, db.ForeignKey("alunos.id"), nullable=False)
    curso_id          = db.Column(db.Integer, db.ForeignKey("cursos.id"), nullable=True)
    valor             = db.Column(db.Float, nullable=False)
    vencimento        = db.Column(db.String(10), nullable=False)
    status            = db.Column(db.String(20), default=StatusMensalidade.PENDENTE.value)
    tipo              = db.Column(db.String(40))
    parcela_ref       = db.Column(db.String(20))
    data_pagamento    = db.Column(db.String(10))
    forma_pagamento   = db.Column(db.String(40))
    usuario_pagamento = db.Column(db.String(80))
    curso_rel         = db.relationship("Curso", foreign_keys=[curso_id], lazy=True)


class Despesa(db.Model):
    __tablename__ = "despesas"
    id             = db.Column(db.Integer, primary_key=True)
    descricao      = db.Column(db.String(200))
    valor          = db.Column(db.Float, default=0)
    tipo           = db.Column(db.String(40))
    categoria      = db.Column(db.String(60))
    data           = db.Column(db.String(10))
    observacao     = db.Column(db.Text)
    data_inicio    = db.Column(db.String(7))
    data_fim       = db.Column(db.String(7))
    recorrente     = db.Column(db.Integer, default=0)
    dia_vencimento = db.Column(db.Integer)


class EntradaCaixa(db.Model):
    """Entrada de caixa manual, sem vínculo com aluno ou mensalidade.

    Ex.: venda de apostila avulsa no balcão, taxa extra, recebimento diverso.
    É o espelho de `Despesa` no lado das entradas.

    A exclusão é LÓGICA (`cancelado=1`): o registro nunca é apagado, apenas
    marcado como cancelado, preservando o histórico contábil (ver DT-06/DT-07).
    """
    __tablename__ = "entradas_caixa"
    __table_args__ = (
        db.Index("ix_entradas_caixa_data",      "data"),
        db.Index("ix_entradas_caixa_cancelado", "cancelado"),
    )
    id                  = db.Column(db.Integer, primary_key=True)
    descricao           = db.Column(db.String(200), nullable=False)
    valor               = db.Column(db.Float, nullable=False, default=0)
    data                = db.Column(db.String(10), nullable=False)
    forma               = db.Column(db.String(40))
    categoria           = db.Column(db.String(60))
    observacao          = db.Column(db.Text)
    criado_em           = db.Column(db.String(19))
    criado_por          = db.Column(db.String(80))
    cancelado           = db.Column(db.Integer, default=0, nullable=False)
    cancelado_em        = db.Column(db.String(19))
    cancelado_por       = db.Column(db.String(80))
    motivo_cancelamento = db.Column(db.String(200))


class Relatorio(db.Model):
    __tablename__ = "relatorios"
    id               = db.Column(db.Integer, primary_key=True)
    mes              = db.Column(db.String(7), unique=True)
    meta             = db.Column(db.Integer, default=0)
    realizado        = db.Column(db.Integer, default=0)
    matriculas       = db.Column(db.Integer, default=0)
    matriculas_venda = db.Column(db.Integer, default=0)


class Frequencia(db.Model):
    __tablename__ = "frequencias"
    __table_args__ = (
        db.Index("ix_frequencias_aluno_id", "aluno_id"),
        db.UniqueConstraint("aluno_id", "curso_id", "data",
                            name="uq_frequencias_aluno_curso_data"),
    )
    id       = db.Column(db.Integer, primary_key=True)
    aluno_id = db.Column(db.Integer, db.ForeignKey("alunos.id"), nullable=False)
    curso_id = db.Column(db.Integer, db.ForeignKey("cursos.id"))
    data     = db.Column(db.String(10))
    status   = db.Column(db.String(20), default=StatusFrequencia.PRESENTE.value)


class Materia(db.Model):
    __tablename__ = "materias"
    id        = db.Column(db.Integer, primary_key=True)
    nome      = db.Column(db.String(120), nullable=False)
    ativa     = db.Column(db.Integer, default=1)
    curso_id  = db.Column(db.Integer, db.ForeignKey("cursos.id"))
    conteudos = db.relationship("Conteudo", backref="materia", lazy=True,
                                cascade="all, delete-orphan")
    notas     = db.relationship("Nota", backref="materia", lazy=True)
    exercicios = db.relationship("Exercicio", backref="materia", lazy=True,
                                 cascade="all, delete-orphan",
                                 order_by="Exercicio.ordem")


class Modulo(db.Model):
    """Módulo de uma matéria (Sprint 3).

    Antes o módulo era apenas o texto livre ``Conteudo.modulo``. A entidade
    dá identidade ao agrupamento para que ele possa ser alvo de uma
    liberação própria, sem depender do nome digitado.
    """

    __tablename__ = "modulos"
    __table_args__ = (
        db.UniqueConstraint(
            "materia_id", "nome", name="uq_modulo_materia_nome"
        ),
        db.Index("ix_modulos_materia_id", "materia_id"),
    )
    id         = db.Column(db.Integer, primary_key=True)
    materia_id = db.Column(
        db.Integer,
        db.ForeignKey("materias.id", ondelete="CASCADE"),
        nullable=False,
    )
    nome       = db.Column(db.String(120), nullable=False)
    ordem      = db.Column(db.Integer, default=0, nullable=False)
    ativo      = db.Column(db.Integer, default=1, nullable=False)
    materia    = db.relationship("Materia", backref="modulos", lazy=True)
    # A partir do Sprint 4 o módulo também agrupa avaliações. Os vínculos
    # são opcionais para não quebrar avaliações antigas ou gerais do curso.
    provas     = db.relationship("Prova", backref="modulo_obj", lazy=True)
    exercicios = db.relationship("Exercicio", backref="modulo_obj", lazy=True)
    atividades = db.relationship("Atividade", backref="modulo_obj", lazy=True)


class CursoMateria(db.Model):
    __tablename__ = "cursos_materias"
    __table_args__ = (
        db.UniqueConstraint("curso_id", "materia_id", name="uq_cursos_materias"),
        db.Index("ix_cursos_materias_curso_id",   "curso_id"),
        db.Index("ix_cursos_materias_materia_id", "materia_id"),
    )
    id         = db.Column(db.Integer, primary_key=True)
    curso_id   = db.Column(db.Integer, db.ForeignKey("cursos.id"))
    materia_id = db.Column(db.Integer, db.ForeignKey("materias.id"))


class Conteudo(db.Model):
    __tablename__ = "conteudos"
    id                 = db.Column(db.Integer, primary_key=True)
    titulo             = db.Column(db.String(200))
    materia_id         = db.Column(db.Integer, db.ForeignKey("materias.id"))
    # ``modulo`` permanece por compatibilidade e como fallback histórico.
    # A fonte da verdade a partir do Sprint 3 é ``modulo_id``.
    modulo             = db.Column(db.String(60))
    modulo_id          = db.Column(
        db.Integer, db.ForeignKey("modulos.id", ondelete="SET NULL"),
        nullable=True,
    )
    arquivo            = db.Column(db.String(300))
    arquivo_public_id  = db.Column(db.String(500), nullable=True)  # Cloudinary public_id
    video              = db.Column(db.String(300))
    data               = db.Column(db.String(10))
    modulo_obj         = db.relationship("Modulo", backref="conteudos", lazy=True)


class Exercicio(db.Model):
    """Exercicio vinculado a uma materia. Funciona como mini-prova (questoes + resultado imediato, sem lancar nota no boletim)."""
    __tablename__ = "exercicios"
    __table_args__ = (
        db.Index("ix_exercicios_materia_id", "materia_id"),
        db.Index("ix_exercicios_modulo_id", "modulo_id"),
    )
    id                = db.Column(db.Integer, primary_key=True)
    materia_id        = db.Column(db.Integer, db.ForeignKey("materias.id"), nullable=False)
    modulo_id         = db.Column(
        db.Integer, db.ForeignKey("modulos.id", ondelete="SET NULL"),
        nullable=True,
    )
    titulo            = db.Column(db.String(200), nullable=False)
    descricao         = db.Column(db.Text)
    arquivo           = db.Column(db.String(300))
    arquivo_public_id = db.Column(db.String(500), nullable=True)  # Cloudinary public_id
    ordem             = db.Column(db.Integer, default=1)
    ativo             = db.Column(db.Integer, default=1)
    tentativas        = db.Column(db.Integer, default=1)
    tempo_limite      = db.Column(db.Integer, nullable=True)
    nota_minima       = db.Column(db.Float, default=6.0)
    criado_em         = db.Column(db.String(19))
    criado_por        = db.Column(db.String(80))
    liberacoes   = db.relationship("ExercicioLiberado",
                                   backref="exercicio", lazy=True,
                                   cascade="all, delete-orphan")
    questoes     = db.relationship("ExercicioQuestao", backref="exercicio", lazy=True,
                                   cascade="all, delete-orphan",
                                   order_by="ExercicioQuestao.ordem")
    respostas    = db.relationship("RespostaExercicio", backref="exercicio", lazy=True,
                                   cascade="all, delete-orphan")

    @property
    def total_questoes(self):
        return len(self.questoes)

    @property
    def total_pontos(self):
        return sum(q.pontos for q in self.questoes)


class ExercicioQuestao(db.Model):
    """Questao de um exercicio (mesma estrutura das questoes de prova)."""
    __tablename__ = "exercicio_questoes"
    __table_args__ = (
        db.Index("ix_ex_questao_exercicio_id", "exercicio_id"),
    )
    id           = db.Column(db.Integer, primary_key=True)
    exercicio_id = db.Column(db.Integer, db.ForeignKey("exercicios.id"), nullable=False)
    enunciado    = db.Column(db.Text, nullable=False)
    tipo         = db.Column(db.String(30), nullable=False, default="multipla_escolha")
    ordem        = db.Column(db.Integer, default=1)
    pontos       = db.Column(db.Float, default=1.0)
    alternativas = db.relationship("ExercicioAlternativa", backref="questao", lazy=True,
                                   cascade="all, delete-orphan",
                                   order_by="ExercicioAlternativa.ordem")


class ExercicioAlternativa(db.Model):
    __tablename__ = "exercicio_alternativas"
    __table_args__ = (
        db.Index("ix_ex_alt_questao_id", "questao_id"),
    )
    id         = db.Column(db.Integer, primary_key=True)
    questao_id = db.Column(db.Integer, db.ForeignKey("exercicio_questoes.id"), nullable=False)
    texto      = db.Column(db.Text, nullable=False)
    correta    = db.Column(db.Integer, default=0)
    ordem      = db.Column(db.Integer, default=1)


class RespostaExercicio(db.Model):
    """Resultado de uma tentativa de exercicio por aluno."""
    __tablename__ = "respostas_exercicio"
    __table_args__ = (
        db.Index("ix_resp_ex_aluno_id",    "aluno_id"),
        db.Index("ix_resp_ex_exercicio_id", "exercicio_id"),
    )
    id            = db.Column(db.Integer, primary_key=True)
    aluno_id      = db.Column(db.Integer, db.ForeignKey("alunos.id"),     nullable=False)
    exercicio_id  = db.Column(db.Integer, db.ForeignKey("exercicios.id"), nullable=False)
    tentativa_num = db.Column(db.Integer, default=1)
    iniciado_em   = db.Column(db.String(19))
    finalizado_em = db.Column(db.String(19))
    total_questoes   = db.Column(db.Integer, default=0)
    acertos          = db.Column(db.Integer, default=0)
    percentual       = db.Column(db.Float,   default=0.0)
    nota_obtida          = db.Column(db.Float,   nullable=True)
    aprovado             = db.Column(db.Integer, nullable=True)
    pontos_obtidos_total = db.Column(db.Float,   nullable=True)
    aluno = db.relationship("Aluno", backref="respostas_exercicio", lazy=True)
    respostas_questao = db.relationship(
        "RespostaExercicioQuestao",
        backref="resposta_exercicio",
        lazy=True,
        cascade="all, delete-orphan",
    )


class RespostaExercicioQuestao(db.Model):
    """Resposta individual de uma questao de exercicio."""
    __tablename__ = "respostas_exercicio_questao"
    __table_args__ = (
        db.UniqueConstraint(
            "resposta_exercicio_id", "questao_id",
            name="uq_resp_ex_questao",
        ),
        db.Index("ix_resp_ex_q_resp_id",   "resposta_exercicio_id"),
        db.Index("ix_resp_ex_q_questao_id", "questao_id"),
    )
    id                    = db.Column(db.Integer, primary_key=True)
    resposta_exercicio_id = db.Column(
        db.Integer,
        db.ForeignKey("respostas_exercicio.id"),
        nullable=False,
    )
    questao_id            = db.Column(
        db.Integer,
        db.ForeignKey("exercicio_questoes.id"),
        nullable=False,
    )
    alternativa_id        = db.Column(
        db.Integer,
        db.ForeignKey("exercicio_alternativas.id"),
        nullable=True,
    )
    acertou               = db.Column(db.Integer, default=0)
    texto_resposta = db.Column(db.Text,    nullable=True)
    pontos_obtidos = db.Column(db.Float,   nullable=True)
    corrigida      = db.Column(db.Integer, default=0)
    questao      = db.relationship("ExercicioQuestao",    lazy="joined")
    alternativa  = db.relationship("ExercicioAlternativa", lazy="joined",
                                   foreign_keys=[alternativa_id])


class Nota(db.Model):
    __tablename__ = "notas"
    __table_args__ = (
        db.UniqueConstraint("aluno_id", "materia_id", "curso_id"),
    )
    id         = db.Column(db.Integer, primary_key=True)
    aluno_id   = db.Column(db.Integer, db.ForeignKey("alunos.id"),   nullable=False, index=True)
    materia_id = db.Column(db.Integer, db.ForeignKey("materias.id"), nullable=False)
    curso_id   = db.Column(db.Integer, db.ForeignKey("cursos.id"),   nullable=False)
    nota       = db.Column(db.Float)
    resultado  = db.Column(db.String(40))
    publicada  = db.Column(db.Integer, default=0)


class ProgressoAula(db.Model):
    __tablename__ = "progresso_aulas"
    __table_args__ = (db.UniqueConstraint("aluno_id", "conteudo_id"),)
    id          = db.Column(db.Integer, primary_key=True)
    aluno_id    = db.Column(db.Integer, db.ForeignKey("alunos.id"))
    conteudo_id = db.Column(db.Integer, db.ForeignKey("conteudos.id"))
    concluido   = db.Column(db.Integer, default=0)


class Atividade(db.Model):
    __tablename__ = "atividades"
    __table_args__ = (
        db.Index("ix_atividades_modulo_id", "modulo_id"),
    )
    id         = db.Column(db.Integer, primary_key=True)
    titulo     = db.Column(db.String(200), nullable=False)
    descricao  = db.Column(db.Text)
    curso_id   = db.Column(db.Integer, db.ForeignKey("cursos.id"), nullable=False)
    materia_id = db.Column(db.Integer, db.ForeignKey("materias.id"), nullable=True)
    modulo_id  = db.Column(
        db.Integer, db.ForeignKey("modulos.id", ondelete="SET NULL"),
        nullable=True,
    )
    ativa      = db.Column(db.Integer, default=1)
    criado_em  = db.Column(db.String(19))
    criado_por = db.Column(db.String(80))
    curso      = db.relationship("Curso",   backref="atividades", lazy=True)
    materia    = db.relationship("Materia", backref="atividades", lazy=True)
    questoes   = db.relationship("AtividadeQuestao", backref="atividade", lazy=True,
                                 cascade="all, delete-orphan", order_by="AtividadeQuestao.ordem")
    entregas   = db.relationship("EntregaAtividade", backref="atividade", lazy=True,
                                 cascade="all, delete-orphan")


class AtividadeQuestao(db.Model):
    __tablename__ = "atividade_questoes"
    id           = db.Column(db.Integer, primary_key=True)
    atividade_id = db.Column(db.Integer, db.ForeignKey("atividades.id"), nullable=False)
    enunciado    = db.Column(db.Text, nullable=False)
    ordem        = db.Column(db.Integer, default=1)


class EntregaAtividade(db.Model):
    __tablename__ = "entregas_atividade"
    __table_args__ = (
        db.UniqueConstraint("aluno_id", "atividade_id", name="uq_entrega_atividade"),
        db.Index("ix_entrega_aluno",     "aluno_id"),
        db.Index("ix_entrega_atividade", "atividade_id"),
    )
    id           = db.Column(db.Integer, primary_key=True)
    aluno_id     = db.Column(db.Integer, db.ForeignKey("alunos.id"), nullable=False)
    atividade_id = db.Column(db.Integer, db.ForeignKey("atividades.id"), nullable=False)
    arquivo1     = db.Column(db.String(300))
    arquivo2     = db.Column(db.String(300))
    arquivo3     = db.Column(db.String(300))
    entregue_em  = db.Column(db.String(19))
    status       = db.Column(db.String(20), default="entregue")
    nota         = db.Column(db.Float)
    feedback     = db.Column(db.Text)
    aluno        = db.relationship("Aluno", backref="entregas_atividade", lazy=True)


class EntregaAtividadeTentativa(db.Model):
    """Histórico imutável de cada envio de atividade (Sprint 3 / DT-25).

    ``entregas_atividade`` continua guardando o estado atual (uma linha por
    aluno/atividade). Esta tabela registra cada submissão, permitindo contar
    reenvios e resolver o débito DT-25 sem alterar a leitura atual do admin.
    """

    __tablename__ = "entregas_atividade_tentativas"
    __table_args__ = (
        db.UniqueConstraint(
            "aluno_id", "atividade_id", "tentativa_num",
            name="uq_entrega_atividade_tentativa",
        ),
        db.Index("ix_entrega_tent_aluno", "aluno_id"),
        db.Index("ix_entrega_tent_atividade", "atividade_id"),
    )
    id           = db.Column(db.Integer, primary_key=True)
    aluno_id     = db.Column(db.Integer, db.ForeignKey("alunos.id"), nullable=False)
    atividade_id = db.Column(db.Integer, db.ForeignKey("atividades.id"), nullable=False)
    tentativa_num = db.Column(db.Integer, nullable=False, default=1)
    arquivo1     = db.Column(db.String(300))
    arquivo2     = db.Column(db.String(300))
    arquivo3     = db.Column(db.String(300))
    entregue_em  = db.Column(db.String(19))
    status       = db.Column(db.String(20), default="entregue")
    nota         = db.Column(db.Float)
    feedback     = db.Column(db.Text)
    aluno        = db.relationship(
        "Aluno", backref="entregas_atividade_tentativas", lazy=True
    )
    atividade    = db.relationship(
        "Atividade", backref="entregas_tentativas", lazy=True
    )


class Prova(db.Model):
    __tablename__ = "provas"
    __table_args__ = (
        db.Index("ix_provas_curso_id",   "curso_id"),
        db.Index("ix_provas_materia_id", "materia_id"),
        db.Index("ix_provas_modulo_id", "modulo_id"),
    )
    id           = db.Column(db.Integer, primary_key=True)
    titulo       = db.Column(db.String(200), nullable=False)
    descricao    = db.Column(db.Text)
    curso_id     = db.Column(db.Integer, db.ForeignKey("cursos.id"),   nullable=False)
    materia_id   = db.Column(db.Integer, db.ForeignKey("materias.id"), nullable=True)
    modulo_id    = db.Column(
        db.Integer, db.ForeignKey("modulos.id", ondelete="SET NULL"),
        nullable=True,
    )
    tempo_limite = db.Column(db.Integer)
    tentativas   = db.Column(db.Integer, default=1)
    nota_minima  = db.Column(db.Float,   default=6.0)
    ativa        = db.Column(db.Integer, default=1)
    criado_em    = db.Column(db.String(19))
    criado_por   = db.Column(db.String(80))
    curso        = db.relationship("Curso",   backref="provas",  lazy=True)
    materia      = db.relationship("Materia", backref="provas",  lazy=True)
    questoes     = db.relationship("Questao", backref="prova",   lazy=True,
                                   cascade="all, delete-orphan",
                                   order_by="Questao.ordem")
    respostas    = db.relationship("RespostaProva", backref="prova", lazy=True,
                                   cascade="all, delete-orphan")
    liberacoes   = db.relationship("ProvaLiberada",
                                   primaryjoin="Prova.id == ProvaLiberada.prova_id",
                                   foreign_keys="[ProvaLiberada.prova_id]",
                                   backref="prova", lazy=True,
                                   cascade="all, delete-orphan")

    @property
    def total_questoes(self):
        return len(self.questoes)

    @property
    def total_pontos(self):
        return sum(q.pontos for q in self.questoes)


class Questao(db.Model):
    __tablename__ = "questoes"
    __table_args__ = (
        db.Index("ix_questoes_prova_id", "prova_id"),
    )
    id           = db.Column(db.Integer, primary_key=True)
    prova_id     = db.Column(db.Integer, db.ForeignKey("provas.id"), nullable=False)
    enunciado    = db.Column(db.Text, nullable=False)
    tipo         = db.Column(db.String(30), nullable=False, default="multipla_escolha")
    ordem        = db.Column(db.Integer, default=1)
    pontos       = db.Column(db.Float, default=1.0)
    alternativas = db.relationship("Alternativa", backref="questao", lazy=True,
                                   cascade="all, delete-orphan",
                                   order_by="Alternativa.ordem")


class Alternativa(db.Model):
    __tablename__ = "alternativas"
    __table_args__ = (
        db.Index("ix_alternativas_questao_id", "questao_id"),
    )
    id         = db.Column(db.Integer, primary_key=True)
    questao_id = db.Column(db.Integer, db.ForeignKey("questoes.id"), nullable=False)
    texto      = db.Column(db.Text, nullable=False)
    correta    = db.Column(db.Integer, default=0)
    ordem      = db.Column(db.Integer, default=1)


class RespostaProva(db.Model):
    __tablename__ = "respostas_prova"
    __table_args__ = (
        db.Index("ix_resp_prova_aluno_id", "aluno_id"),
        db.Index("ix_resp_prova_prova_id", "prova_id"),
    )
    id            = db.Column(db.Integer, primary_key=True)
    aluno_id      = db.Column(db.Integer, db.ForeignKey("alunos.id"),  nullable=False)
    prova_id      = db.Column(db.Integer, db.ForeignKey("provas.id"),  nullable=False)
    tentativa_num = db.Column(db.Integer, default=1)
    iniciado_em   = db.Column(db.String(19))
    finalizado_em = db.Column(db.String(19))
    nota_obtida   = db.Column(db.Float)
    aprovado      = db.Column(db.Integer)
    aluno             = db.relationship("Aluno", backref="respostas_prova", lazy=True)
    respostas_questao = db.relationship("RespostaQuestao", backref="resposta_prova",
                                        lazy=True, cascade="all, delete-orphan")


class RespostaQuestao(db.Model):
    __tablename__ = "respostas_questao"
    __table_args__ = (
        db.UniqueConstraint("resposta_prova_id", "questao_id",
                            name="uq_resp_questao"),
        db.Index("ix_resp_questao_rp_id", "resposta_prova_id"),
    )
    id                = db.Column(db.Integer, primary_key=True)
    resposta_prova_id = db.Column(db.Integer, db.ForeignKey("respostas_prova.id"), nullable=False)
    questao_id        = db.Column(db.Integer, db.ForeignKey("questoes.id"),        nullable=False)
    alternativa_id    = db.Column(db.Integer, db.ForeignKey("alternativas.id"),    nullable=True)
    texto_resposta    = db.Column(db.Text,    nullable=True)
    pontos_obtidos    = db.Column(db.Float,   nullable=True)
    corrigida         = db.Column(db.Integer, default=0)


class Certificado(db.Model):
    """Certificado de conclusão emitido — snapshot imutável do que foi impresso.

    Por que snapshot e não apenas FKs: o PDF é um documento probatório. Se o
    aluno mudar de nome, o curso for renomeado ou a carga horária for corrigida
    depois, o certificado já entregue precisa continuar provando exatamente o
    que foi emitido. Por isso nome, CPF, curso, carga horária e aproveitamento
    são copiados para cá no momento da emissão.

    ``hash_sha256`` é o hash do PDF gerado. Como o renderer usa
    ``invariant=1``, a mesma entrada produz sempre os mesmos bytes — o hash
    permite detectar qualquer adulteração do arquivo armazenado.

    Não há exclusão física: emitir por engano significa ``status=CANCELADO``,
    preservando o código de verificação para que a consulta pública continue
    respondendo "cancelado" em vez de "inexistente".
    """
    __tablename__ = "certificados"
    __table_args__ = (
        db.Index("ix_certificados_codigo", "codigo_verificacao"),
        db.UniqueConstraint("codigo_verificacao", name="uq_certificados_codigo"),
    )

    id                 = db.Column(db.Integer, primary_key=True)
    # SET NULL: excluir aluno/matrícula/curso não pode ser bloqueado por um
    # certificado já emitido, nem apagar o registro probatório. O snapshot
    # abaixo é autossuficiente — o certificado continua válido e auditável
    # mesmo sem as linhas originais.
    aluno_id           = db.Column(db.Integer,
                                   db.ForeignKey("alunos.id", ondelete="SET NULL"),
                                   nullable=True, index=True)
    matricula_id       = db.Column(db.Integer,
                                   db.ForeignKey("matriculas.id", ondelete="SET NULL"),
                                   nullable=True)
    curso_id           = db.Column(db.Integer,
                                   db.ForeignKey("cursos.id", ondelete="SET NULL"),
                                   nullable=True)

    # ── Snapshot do conteúdo impresso ──────────────────────────────────
    nome_aluno         = db.Column(db.String(120), nullable=False)
    cpf_aluno          = db.Column(db.String(14))
    nome_curso         = db.Column(db.String(120), nullable=False)
    carga_horaria      = db.Column(db.Integer, nullable=False)
    aproveitamento     = db.Column(db.Float, nullable=False)
    data_inicio        = db.Column(db.String(10))
    data_fim           = db.Column(db.String(10))

    # ── Rastreabilidade ────────────────────────────────────────────────
    codigo_verificacao = db.Column(db.String(20), nullable=False)
    hash_sha256        = db.Column(db.String(64), nullable=False)
    layout_id          = db.Column(db.String(60))
    arquivo_url        = db.Column(db.String(500))
    arquivo_public_id  = db.Column(db.String(500))
    status             = db.Column(db.String(20), nullable=False,
                                   default=StatusCertificado.EMITIDO.value)
    emitido_em         = db.Column(db.String(19), nullable=False)
    emitido_por        = db.Column(db.String(80))
    cancelado_em       = db.Column(db.String(19))
    cancelado_por      = db.Column(db.String(80))
    motivo_cancelamento = db.Column(db.String(200))

    aluno    = db.relationship("Aluno",    backref="certificados", lazy=True)
    curso    = db.relationship("Curso",    lazy=True)
    matricula = db.relationship("Matricula", lazy=True)

    @property
    def cancelado(self) -> bool:
        return (self.status or "").upper() == StatusCertificado.CANCELADO.value

    @property
    def carga_horaria_texto(self) -> str:
        """Carga horária sem casa decimal desnecessária, com vírgula pt-BR."""
        valor = float(self.carga_horaria or 0)
        return f"{valor:g}".replace(".", ",")

    @property
    def aproveitamento_texto(self) -> str:
        """Aproveitamento com vírgula decimal (92,5% em vez de 92.5%)."""
        valor = float(self.aproveitamento or 0)
        return f"{valor:g}".replace(".", ",")
