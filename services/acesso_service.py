"""Serviço de acesso ao conteúdo — camada única de decisão.

Sprint 3: a árvore acadêmica passa a ter uma entidade própria para o módulo
(``Modulo``) e uma **fonte única** de liberações (``Liberacao``). As cinco
tabelas históricas (``acesso_conteudo_curso``, ``materias_liberadas``,
``provas_liberadas``, ``exercicios_liberados`` e ``atividades_liberadas``)
continuam no banco apenas como arquivo/rollback; a migração copia os dados
para ``liberacoes`` e o serviço não as consulta mais.

Regra de precedência (do mais específico para o mais genérico):

1. **Item** — aula, prova, exercício ou atividade com registro próprio.
2. **Módulo** — ``Liberacao(escopo="modulo")``. No Sprint 4 o módulo
   também alcança provas, exercícios e atividades associados a ele.
3. **Matéria** — ``Liberacao(escopo="materia")``.
4. **Curso** — ``Liberacao(escopo="curso")``.
5. **Política do curso** — ``Curso.politica_acesso`` (``manual`` nega,
   ``aberta`` libera) quando nenhum nível anterior possui registro.
6. **Padrão** — negado.

O primeiro nível que possui registro decide. Empatou no mesmo nível,
``liberado=0`` vence. Um bloqueio específico vence uma liberação ampla, e
uma liberação específica vence um bloqueio amplo. Matrícula ativa é
pré-condição absoluta: sem ela, tudo é negado, mesmo que exista registro.

Todos os acessos diretos por URL devem usar ``pode_acessar_conteudo`` ou
``pode_realizar_avaliacao``; o portal e o painel não devem recalcular a
regra.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime

from sqlalchemy.orm import joinedload

from db import db
from models import (
    Atividade,
    Conteudo,
    Curso,
    CursoMateria,
    EntregaAtividade,
    EntregaAtividadeTentativa,
    Exercicio,
    Liberacao,
    Materia,
    Matricula,
    Modulo,
    Prova,
    RespostaExercicio,
    RespostaProva,
)

# Status do resumo de acesso de uma matrícula.
STATUS_BLOQUEADO = "bloqueado"
STATUS_PARCIAL = "parcial"
STATUS_LIBERADO = "liberado"
STATUS_SEM_CONTEUDO = "sem_conteudo"

# Tipos aceitos pelo endpoint de tentativas extras.
TIPOS_AVALIACAO = {"prova", "exercicio", "atividade"}

# Escopos aceitos em uma liberação.
ESCOPOS_LIBERACAO = {
    "curso", "materia", "modulo", "conteudo",
    "prova", "exercicio", "atividade",
}

# Limite defensivo para o campo de tentativas extras.
MAX_EXTRA_TENTATIVAS = 99

# Origens possíveis de uma decisão de acesso.
ORIGEM_PADRAO = "padrao"
ORIGEM_MATRICULA = "matricula"
ORIGEM_POLITICA = "politica"
ORIGEM_CURSO = "curso"
ORIGEM_MATERIA = "materia"
ORIGEM_MODULO = "modulo"
ORIGEM_ITEM = "item"

_ACOES_LOTE = {"liberar", "bloquear", "herdar"}
_ESCOPOS_LOTE = ESCOPOS_LIBERACAO
_ESCOPOS_ALTERACAO = (
    "materia", "modulo", "conteudo", "prova", "exercicio", "atividade",
)


@dataclass(frozen=True)
class DecisaoAcesso:
    """Decisão efetiva sobre um nível da árvore acadêmica.

    ``explicito`` indica que existe um registro próprio naquele nível.
    ``origem`` indica de onde veio a decisão efetiva (política, curso,
    matéria, módulo, item ou padrão). A UI usa os dois para mostrar o
    tri-estado Herdado / Liberado / Bloqueado.
    """

    permitido: bool
    origem: str
    nivel: str
    item_id: int | None = None
    registro_id: int | None = None
    explicito: bool = False
    extra_tentativas: int = 0
    motivo: str = ""

    @property
    def rotulo_origem(self) -> str:
        if self.origem == ORIGEM_MATRICULA:
            return "Matrícula inativa"
        if self.explicito:
            return "Manual"
        if self.origem == ORIGEM_POLITICA:
            return "Política do curso"
        if self.origem == ORIGEM_MODULO:
            return "Herdado do módulo"
        if self.origem == ORIGEM_MATERIA:
            return "Herdado da matéria"
        if self.origem == ORIGEM_CURSO:
            return "Herdado do curso"
        return "Padrão"


def _herdar(
    base: DecisaoAcesso, nivel: str, item_id: int | None = None
) -> DecisaoAcesso:
    """Cria uma decisão herdada, sem registro próprio no nível."""
    return DecisaoAcesso(
        permitido=base.permitido,
        origem=base.origem,
        nivel=nivel,
        item_id=item_id,
        explicito=False,
        extra_tentativas=0,
        motivo=base.motivo,
    )


def _decisao_explicita(
    registro: Liberacao, nivel: str, item_id: int | None = None
) -> DecisaoAcesso:
    return DecisaoAcesso(
        permitido=bool(registro.liberado),
        origem=ORIGEM_ITEM if nivel in TIPOS_AVALIACAO else (
            ORIGEM_MODULO if nivel == "modulo" else (
                ORIGEM_MATERIA if nivel == "materia" else (
                    ORIGEM_CURSO if nivel == "curso" else ORIGEM_ITEM
                )
            )
        ),
        nivel=nivel,
        item_id=item_id,
        registro_id=registro.id,
        explicito=True,
        extra_tentativas=(registro.extra_tentativas or 0),
    )


def _negar_por_matricula(
    decisao: DecisaoAcesso, motivo: str
) -> DecisaoAcesso:
    return replace(
        decisao,
        permitido=False,
        origem=ORIGEM_MATRICULA,
        extra_tentativas=0,
        motivo=motivo,
    )


@dataclass
class AcessoEfetivo:
    """Resultado completo de ``resolver_acesso`` para um aluno/curso."""

    aluno_id: int
    curso_id: int
    matricula: Matricula | None
    ativo: bool
    motivo: str
    curso: DecisaoAcesso
    materias: dict[int, DecisaoAcesso] = field(default_factory=dict)
    modulos: dict[int, DecisaoAcesso] = field(default_factory=dict)
    conteudos: dict[int, DecisaoAcesso] = field(default_factory=dict)
    provas: dict[int, DecisaoAcesso] = field(default_factory=dict)
    exercicios: dict[int, DecisaoAcesso] = field(default_factory=dict)
    atividades: dict[int, DecisaoAcesso] = field(default_factory=dict)
    materias_lista: list = field(default_factory=list)
    modulos_lista: list = field(default_factory=list)
    conteudos_lista: list = field(default_factory=list)
    provas_lista: list = field(default_factory=list)
    exercicios_lista: list = field(default_factory=list)
    atividades_lista: list = field(default_factory=list)
    ultima_alteracao_em: str | None = None
    ultima_alteracao_por: str | None = None

    @property
    def tem_acesso(self) -> bool:
        """True se ao menos um recurso efetivo está acessível."""
        if not self.ativo:
            return False
        mapas = (
            self.materias,
            self.conteudos,
            self.provas,
            self.exercicios,
            self.atividades,
        )
        return any(
            decisao.permitido
            for mapa in mapas
            for decisao in mapa.values()
        )

    def decisao(self, tipo: str, item_id: int | None = None) -> DecisaoAcesso:
        if tipo == "curso":
            return self.curso
        mapa = {
            "materia": self.materias,
            "modulo": self.modulos,
            "conteudo": self.conteudos,
            "prova": self.provas,
            "exercicio": self.exercicios,
            "atividade": self.atividades,
        }.get(tipo)
        if mapa is not None and item_id is not None:
            encontrada = mapa.get(item_id)
            if encontrada is not None:
                return encontrada
        return DecisaoAcesso(False, ORIGEM_PADRAO, tipo, item_id=item_id)

    def permite_conteudo(self, conteudo_id: int) -> bool:
        return self.decisao("conteudo", conteudo_id).permitido

    def permite_avaliacao(self, tipo: str, item_id: int) -> bool:
        return self.decisao(tipo, item_id).permitido

    def resumo(self) -> dict:
        """Resumo efetivo, pronto para a ficha e o painel."""
        def _liberados(mapa, lista):
            return sum(
                1 for item in lista
                if mapa.get(
                    item.id, DecisaoAcesso(False, ORIGEM_PADRAO, "")
                ).permitido
            )

        materias_total = len(self.materias_lista)
        materias_liberadas = _liberados(self.materias, self.materias_lista)
        aulas_total = len(self.conteudos_lista)
        aulas_liberadas = _liberados(self.conteudos, self.conteudos_lista)
        provas_total = len(self.provas_lista)
        provas_liberadas = _liberados(self.provas, self.provas_lista)
        exercicios_total = len(self.exercicios_lista)
        exercicios_liberados = _liberados(
            self.exercicios, self.exercicios_lista
        )
        atividades_total = len(self.atividades_lista)
        atividades_liberadas = _liberados(
            self.atividades, self.atividades_lista
        )

        conteudos_por_materia: dict[int, int] = {}
        for conteudo in self.conteudos_lista:
            mid = conteudo.materia_id
            conteudos_por_materia[mid] = (
                conteudos_por_materia.get(mid, 0) + 1
            )
        materias_com_conteudo = sum(
            1 for materia in self.materias_lista
            if conteudos_por_materia.get(materia.id, 0) > 0
        )

        total_recursos = (
            materias_total + provas_total + exercicios_total + atividades_total
        )
        liberados = (
            materias_liberadas + provas_liberadas
            + exercicios_liberados + atividades_liberadas
        )

        if total_recursos == 0 and aulas_total == 0:
            status = STATUS_SEM_CONTEUDO
        elif not self.ativo or (liberados == 0 and aulas_liberadas == 0):
            status = STATUS_BLOQUEADO
        elif (
            liberados >= total_recursos
            and aulas_liberadas >= aulas_total
        ):
            status = STATUS_LIBERADO
        else:
            status = STATUS_PARCIAL

        return {
            "curso_id": self.curso_id,
            "status": status,
            "tem_acesso": (
                self.tem_acesso
                and (liberados > 0 or aulas_liberadas > 0)
            ),
            "matricula_ativa": self.ativo,
            "motivo": self.motivo,
            "materias_total": materias_total,
            "materias_liberadas": materias_liberadas,
            "materias_com_conteudo": materias_com_conteudo,
            "aulas_total": aulas_total,
            "aulas_liberadas": aulas_liberadas,
            "provas_total": provas_total,
            "provas_liberadas": provas_liberadas,
            "exercicios_total": exercicios_total,
            "exercicios_liberados": exercicios_liberados,
            "atividades_total": atividades_total,
            "atividades_liberadas": atividades_liberadas,
            "total_recursos": total_recursos,
            "liberados": liberados,
            "ultima_alteracao_em": self.ultima_alteracao_em,
            "ultima_alteracao_por": self.ultima_alteracao_por,
        }


@dataclass
class ResultadoLote:
    ok: bool
    aplicadas: int
    erros: list[str] = field(default_factory=list)
    acesso: AcessoEfetivo | None = None


# ─── Consultas básicas ────────────────────────────────────────────────────────


def materias_do_curso(curso_id: int):
    """Matérias ativas do curso, usando ``CursoMateria`` como fonte da verdade."""
    return (
        Materia.query
        .join(CursoMateria, CursoMateria.materia_id == Materia.id)
        .filter(CursoMateria.curso_id == curso_id, Materia.ativa == 1)
        .order_by(Materia.nome)
        .all()
    )


def ids_materias_do_curso(curso_id: int) -> list[int]:
    return [
        cm.materia_id
        for cm in CursoMateria.query.filter_by(curso_id=curso_id).all()
    ]


def modulo_da_materia(materia_id: int, modulo_id: int | None):
    """Valida um módulo quando a avaliação só tem matéria (exercícios)."""
    if not modulo_id:
        return None, None
    modulo = db.session.get(Modulo, modulo_id)
    if (
        modulo is None
        or not modulo.ativo
        or modulo.materia_id != materia_id
    ):
        return None, "Módulo inválido para a matéria escolhida."
    return modulo, None


def modulo_de_avaliacao(
    curso_id: int, materia_id: int | None, modulo_id: int | None
):
    """Valida o módulo escolhido para uma prova/exercício/atividade.

    Devolve ``(modulo, erro)``. Quando ``modulo_id`` está vazio, devolve
    ``(None, None)``: o vínculo é opcional. Quando informado, o módulo
    precisa estar ativo e pertencer a uma matéria do curso. Se a avaliação
    já tem matéria, o módulo precisa ser da mesma matéria.
    """
    if not modulo_id:
        return None, None

    modulo = db.session.get(Modulo, modulo_id)
    if modulo is None or not modulo.ativo:
        return None, "Módulo não encontrado ou inativo."

    vinculo = CursoMateria.query.filter_by(
        curso_id=curso_id, materia_id=modulo.materia_id
    ).first()
    if vinculo is None:
        return None, "Módulo não pertence a este curso."

    if materia_id and modulo.materia_id != materia_id:
        return None, "O módulo escolhido pertence a outra matéria."

    return modulo, None


def modulos_do_curso(curso_id: int, somente_ativos: bool = True):
    materia_ids = ids_materias_do_curso(curso_id)
    if not materia_ids:
        return []
    q = Modulo.query.filter(Modulo.materia_id.in_(materia_ids))
    if somente_ativos:
        q = q.filter(Modulo.ativo == 1)
    return q.order_by(
        Modulo.materia_id, Modulo.ordem, Modulo.nome, Modulo.id
    ).all()


def provas_do_curso(curso_id: int, somente_ativas: bool = True):
    q = Prova.query.filter_by(curso_id=curso_id)
    if somente_ativas:
        q = q.filter(Prova.ativa == 1)
    return q.order_by(Prova.titulo).all()


def exercicios_do_curso(curso_id: int, somente_ativos: bool = True):
    materia_ids = (
        [materia.id for materia in materias_do_curso(curso_id)]
        if somente_ativos else ids_materias_do_curso(curso_id)
    )
    if not materia_ids:
        return []
    q = Exercicio.query.filter(Exercicio.materia_id.in_(materia_ids))
    if somente_ativos:
        q = q.filter(Exercicio.ativo == 1)
    return q.order_by(
        Exercicio.materia_id, Exercicio.ordem, Exercicio.id
    ).all()


def atividades_do_curso(curso_id: int, somente_ativas: bool = True):
    q = Atividade.query.filter_by(curso_id=curso_id)
    if somente_ativas:
        q = q.filter(Atividade.ativa == 1)
    return q.order_by(Atividade.titulo).all()


def conteudos_do_curso(curso_id: int):
    materia_ids = [materia.id for materia in materias_do_curso(curso_id)]
    if not materia_ids:
        return []
    return (
        Conteudo.query
        .options(joinedload(Conteudo.modulo_obj))
        .filter(Conteudo.materia_id.in_(materia_ids))
        .order_by(
            Conteudo.materia_id, Conteudo.modulo_id, Conteudo.modulo,
            Conteudo.data, Conteudo.id,
        )
        .all()
    )


# ─── Liberações explícitas ────────────────────────────────────────────────────


def _mapa_liberacoes(aluno_id: int, curso_id: int) -> dict:
    return {
        (registro.escopo, registro.referencia_id): registro
        for registro in Liberacao.query.filter_by(
            aluno_id=aluno_id, curso_id=curso_id
        ).all()
    }


def ids_materias_liberadas(aluno_id: int, curso_id: int) -> set[int]:
    """IDs de matérias com registro explícito ``liberado=1``."""
    return {
        registro.referencia_id
        for registro in Liberacao.query.filter_by(
            aluno_id=aluno_id, curso_id=curso_id,
            escopo="materia", liberado=1,
        ).all()
    }


def ids_provas_liberadas(aluno_id: int, curso_id: int) -> set[int]:
    return {
        registro.referencia_id
        for registro in Liberacao.query.filter_by(
            aluno_id=aluno_id, curso_id=curso_id,
            escopo="prova", liberado=1,
        ).all()
    }


def ids_exercicios_liberados(aluno_id: int, curso_id: int) -> set[int]:
    return {
        registro.referencia_id
        for registro in Liberacao.query.filter_by(
            aluno_id=aluno_id, curso_id=curso_id,
            escopo="exercicio", liberado=1,
        ).all()
    }


def ids_atividades_liberadas(aluno_id: int, curso_id: int) -> set[int]:
    return {
        registro.referencia_id
        for registro in Liberacao.query.filter_by(
            aluno_id=aluno_id, curso_id=curso_id,
            escopo="atividade", liberado=1,
        ).all()
    }


def mapa_liberacoes(aluno_id: int, curso_id: int) -> dict:
    """Mapas de registros explícitos por tipo (para tri-estado e extras)."""
    mapa = {"provas": {}, "exercicios": {}, "atividades": {}}
    for registro in Liberacao.query.filter_by(
        aluno_id=aluno_id, curso_id=curso_id
    ).all():
        if registro.escopo == "prova":
            mapa["provas"][registro.referencia_id] = registro
        elif registro.escopo == "exercicio":
            mapa["exercicios"][registro.referencia_id] = registro
        elif registro.escopo == "atividade":
            mapa["atividades"][registro.referencia_id] = registro
    return mapa


# ─── Resolução da árvore de acesso ───────────────────────────────────────────


def _matricula_do_curso(aluno_id: int, curso_id: int) -> Matricula | None:
    return (
        Matricula.query
        .filter(Matricula.aluno_id == aluno_id, Matricula.curso_id == curso_id)
        .order_by(Matricula.id.desc())
        .first()
    )


def _ultima_alteracao(registros) -> tuple[str | None, str | None]:
    ultima_em = None
    ultima_por = None
    for registro in registros:
        em = getattr(registro, "liberado_em", None)
        if em and (ultima_em is None or em > ultima_em):
            ultima_em = em
            ultima_por = getattr(registro, "liberado_por", None) or "—"
    return ultima_em, ultima_por


def resolver_acesso(aluno_id: int, curso_id: int) -> AcessoEfetivo:
    """Resolve a árvore completa de acesso de um aluno em um curso.

    A decisão é tomada do nível mais específico para o mais genérico:
    item → módulo → matéria → curso → política. O módulo só existe para
    aulas; provas, exercícios e atividades herdam da matéria/curso.
    """
    matricula = _matricula_do_curso(aluno_id, curso_id)
    ativo = bool(
        matricula
        and (matricula.status or "").strip().upper() == "ATIVA"
    )
    if matricula is None:
        motivo = "Aluno sem matrícula neste curso."
    elif not ativo:
        motivo = "Matrícula inativa neste curso."
    else:
        motivo = ""

    curso = db.session.get(Curso, curso_id)
    materias = materias_do_curso(curso_id)
    modulos = modulos_do_curso(curso_id)
    conteudos = conteudos_do_curso(curso_id)
    provas = provas_do_curso(curso_id)
    exercicios = exercicios_do_curso(curso_id)
    atividades = atividades_do_curso(curso_id)

    registros = _mapa_liberacoes(aluno_id, curso_id)

    curso_reg = registros.get(("curso", curso_id))
    politica = (
        ((curso.politica_acesso if curso else None) or "manual")
        .strip().lower()
    )
    if curso_reg is not None:
        decisao_curso = _decisao_explicita(curso_reg, "curso", curso_id)
    elif politica == "aberta":
        decisao_curso = DecisaoAcesso(
            permitido=True,
            origem=ORIGEM_POLITICA,
            nivel="curso",
            item_id=curso_id,
            explicito=False,
        )
    else:
        decisao_curso = DecisaoAcesso(
            permitido=False,
            origem=ORIGEM_PADRAO,
            nivel="curso",
            item_id=curso_id,
            explicito=False,
        )

    materias_map: dict[int, DecisaoAcesso] = {}
    modulos_map: dict[int, DecisaoAcesso] = {}
    conteudos_map: dict[int, DecisaoAcesso] = {}

    modulos_por_materia: dict[int, list[Modulo]] = {}
    for modulo in modulos:
        modulos_por_materia.setdefault(modulo.materia_id, []).append(modulo)

    conteudos_por_modulo: dict[int, list[Conteudo]] = {}
    conteudos_sem_modulo: dict[int, list[Conteudo]] = {}
    modulos_por_id = {modulo.id: modulo for modulo in modulos}
    for conteudo in conteudos:
        modulo = modulos_por_id.get(conteudo.modulo_id)
        if modulo is not None and modulo.materia_id == conteudo.materia_id:
            conteudos_por_modulo.setdefault(
                conteudo.modulo_id, []
            ).append(conteudo)
        else:
            conteudos_sem_modulo.setdefault(
                conteudo.materia_id, []
            ).append(conteudo)

    for materia in materias:
        registro = registros.get(("materia", materia.id))
        if registro is not None:
            decisao_materia = _decisao_explicita(
                registro, "materia", materia.id
            )
        else:
            decisao_materia = _herdar(
                decisao_curso, "materia", materia.id
            )
        materias_map[materia.id] = decisao_materia

        for modulo in modulos_por_materia.get(materia.id, []):
            registro_modulo = registros.get(("modulo", modulo.id))
            if registro_modulo is not None:
                decisao_modulo = _decisao_explicita(
                    registro_modulo, "modulo", modulo.id
                )
            else:
                decisao_modulo = _herdar(
                    decisao_materia, "modulo", modulo.id
                )
            modulos_map[modulo.id] = decisao_modulo

            for conteudo in conteudos_por_modulo.get(modulo.id, []):
                registro_conteudo = registros.get(
                    ("conteudo", conteudo.id)
                )
                if registro_conteudo is not None:
                    decisao_conteudo = _decisao_explicita(
                        registro_conteudo, "conteudo", conteudo.id
                    )
                else:
                    decisao_conteudo = _herdar(
                        decisao_modulo, "conteudo", conteudo.id
                    )
                conteudos_map[conteudo.id] = decisao_conteudo

        # Aulas legadas sem módulo (ou com módulo inativo) herdam a matéria.
        for conteudo in conteudos_sem_modulo.get(materia.id, []):
            registro_conteudo = registros.get(("conteudo", conteudo.id))
            if registro_conteudo is not None:
                decisao_conteudo = _decisao_explicita(
                    registro_conteudo, "conteudo", conteudo.id
                )
            else:
                decisao_conteudo = _herdar(
                    decisao_materia, "conteudo", conteudo.id
                )
            conteudos_map[conteudo.id] = decisao_conteudo

    def _modulo_da_avaliacao(item):
        """Módulo efetivo de uma avaliação, se o vínculo for coerente.

        O vínculo é opcional e pode ter sido criado antes da entidade
        ``Modulo``. Ignoramos módulos inativos, de outra matéria ou que não
        pertençam ao curso resolvido.
        """
        modulo_id = getattr(item, "modulo_id", None)
        if not modulo_id:
            return None
        modulo = modulos_por_id.get(modulo_id)
        if modulo is None or not modulo.ativo:
            return None
        materia_id = getattr(item, "materia_id", None)
        if materia_id and modulo.materia_id != materia_id:
            return None
        if modulo.materia_id not in materias_map:
            return None
        return modulo

    def _decidir_avaliacao(item, tipo: str) -> DecisaoAcesso:
        registro = registros.get((tipo, item.id))
        if registro is not None:
            return _decisao_explicita(registro, tipo, item.id)

        modulo = _modulo_da_avaliacao(item)
        if modulo is not None:
            base = modulos_map.get(modulo.id)
            if base is not None:
                return _herdar(base, tipo, item.id)

        materia_id = getattr(item, "materia_id", None)
        base = (
            materias_map.get(materia_id, decisao_curso)
            if materia_id else decisao_curso
        )
        return _herdar(base, tipo, item.id)

    provas_map = {
        prova.id: _decidir_avaliacao(prova, "prova")
        for prova in provas
    }
    exercicios_map = {
        exercicio.id: _decidir_avaliacao(exercicio, "exercicio")
        for exercicio in exercicios
    }
    atividades_map = {
        atividade.id: _decidir_avaliacao(atividade, "atividade")
        for atividade in atividades
    }

    ultima_em, ultima_por = _ultima_alteracao(registros.values())

    if not ativo:
        decisao_curso = _negar_por_matricula(decisao_curso, motivo)
        materias_map = {
            chave: _negar_por_matricula(decisao, motivo)
            for chave, decisao in materias_map.items()
        }
        modulos_map = {
            chave: _negar_por_matricula(decisao, motivo)
            for chave, decisao in modulos_map.items()
        }
        conteudos_map = {
            chave: _negar_por_matricula(decisao, motivo)
            for chave, decisao in conteudos_map.items()
        }
        provas_map = {
            chave: _negar_por_matricula(decisao, motivo)
            for chave, decisao in provas_map.items()
        }
        exercicios_map = {
            chave: _negar_por_matricula(decisao, motivo)
            for chave, decisao in exercicios_map.items()
        }
        atividades_map = {
            chave: _negar_por_matricula(decisao, motivo)
            for chave, decisao in atividades_map.items()
        }

    return AcessoEfetivo(
        aluno_id=aluno_id,
        curso_id=curso_id,
        matricula=matricula,
        ativo=ativo,
        motivo=motivo,
        curso=decisao_curso,
        materias=materias_map,
        modulos=modulos_map,
        conteudos=conteudos_map,
        provas=provas_map,
        exercicios=exercicios_map,
        atividades=atividades_map,
        materias_lista=materias,
        modulos_lista=modulos,
        conteudos_lista=conteudos,
        provas_lista=provas,
        exercicios_lista=exercicios,
        atividades_lista=atividades,
        ultima_alteracao_em=ultima_em,
        ultima_alteracao_por=ultima_por,
    )


def curso_tem_acesso(aluno_id: int, curso_id: int) -> bool:
    """True se a matrícula está ativa e ao menos um recurso é acessível.

    A regra considera a herança: liberar o curso, a política aberta, uma
    matéria ou um módulo pode tornar aulas e avaliações acessíveis.
    """
    return resolver_acesso(aluno_id, curso_id).tem_acesso


# ─── Acesso direto (URL / autorização) ───────────────────────────────────────


def cursos_ativos_do_aluno(aluno_id: int) -> set[int]:
    return {
        m.curso_id
        for m in Matricula.query.filter_by(aluno_id=aluno_id).all()
        if (m.status or "").strip().upper() == "ATIVA" and m.curso_id
    }


def aluno_tem_matricula_no_curso(aluno_id: int, curso_id: int) -> bool:
    return curso_id in cursos_ativos_do_aluno(aluno_id)


def aluno_tem_matricula_na_materia(aluno_id: int, materia_id: int) -> bool:
    """True se a matéria pertence a algum curso com matrícula ativa."""
    cursos_da_materia = {
        cm.curso_id
        for cm in CursoMateria.query.filter_by(materia_id=materia_id).all()
    }
    return bool(cursos_da_materia & cursos_ativos_do_aluno(aluno_id))


def _cursos_do_conteudo(conteudo: Conteudo) -> set[int]:
    return {
        cm.curso_id
        for cm in CursoMateria.query.filter_by(
            materia_id=conteudo.materia_id
        ).all()
    }


def _cursos_da_avaliacao(tipo: str, item) -> set[int]:
    if tipo in ("prova", "atividade"):
        return {item.curso_id} if item.curso_id else set()
    if tipo == "exercicio":
        return {
            cm.curso_id
            for cm in CursoMateria.query.filter_by(
                materia_id=item.materia_id
            ).all()
        }
    return set()


def pode_acessar_conteudo(aluno_id: int, conteudo_id: int) -> bool:
    """Autoriza o acesso direto a uma aula (inclusive por URL)."""
    conteudo = db.session.get(Conteudo, conteudo_id)
    if conteudo is None:
        return False
    cursos = _cursos_do_conteudo(conteudo) & cursos_ativos_do_aluno(aluno_id)
    for curso_id in cursos:
        if resolver_acesso(
            aluno_id, curso_id
        ).permite_conteudo(conteudo.id):
            return True
    return False


def pode_realizar_avaliacao(
    aluno_id: int, tipo: str, avaliacao_id: int
) -> bool:
    """Autoriza o acesso direto a prova, exercício ou atividade."""
    tipo = (tipo or "").strip().lower()
    if tipo not in TIPOS_AVALIACAO:
        return False

    if tipo == "prova":
        item = db.session.get(Prova, avaliacao_id)
    elif tipo == "exercicio":
        item = db.session.get(Exercicio, avaliacao_id)
    else:
        item = db.session.get(Atividade, avaliacao_id)
    if item is None:
        return False

    # Item inativo não é acessível nem por URL direta. Campos legados com
    # NULL são tratados como ativos (compatibilidade com o default dos models).
    ativo = getattr(item, "ativo", None)
    if ativo is None:
        ativo = getattr(item, "ativa", None)
    if ativo is not None and int(ativo) == 0:
        return False

    cursos = _cursos_da_avaliacao(
        tipo, item
    ) & cursos_ativos_do_aluno(aluno_id)
    for curso_id in cursos:
        if resolver_acesso(aluno_id, curso_id).permite_avaliacao(
            tipo, item.id
        ):
            return True
    return False


# ─── Tentativas ──────────────────────────────────────────────────────────────


def _cursos_do_item_avaliacao(tipo: str, item) -> list[int]:
    """Cursos candidatos para uma avaliação, na ordem de preferência."""
    if tipo in ("prova", "atividade"):
        return [item.curso_id] if item.curso_id else []
    if tipo == "exercicio":
        return [
            cm.curso_id
            for cm in CursoMateria.query.filter_by(
                materia_id=item.materia_id
            ).order_by(CursoMateria.curso_id).all()
        ]
    return []


def _registro_liberacao(
    aluno_id: int, tipo: str, item_id: int, curso_id: int | None = None
):
    q = Liberacao.query.filter_by(
        aluno_id=aluno_id, escopo=tipo, referencia_id=item_id
    )
    if curso_id is not None:
        return q.filter_by(curso_id=curso_id).first()
    return q.order_by(Liberacao.id).first()


def _item_e_base_tentativas(tipo: str, item_id: int):
    if tipo == "prova":
        item = db.session.get(Prova, item_id)
        return item, (item.tentativas or 1) if item else 1
    if tipo == "exercicio":
        item = db.session.get(Exercicio, item_id)
        return item, (item.tentativas or 1) if item else 1
    if tipo == "atividade":
        item = db.session.get(Atividade, item_id)
        return item, 1
    return None, 0


def _registro_liberacao_efetivo(
    aluno_id: int, tipo: str, item_id: int, item, curso_id: int | None = None
):
    """Escolhe o override do curso efetivamente acessível.

    Exercícios podem pertencer a mais de uma matéria/curso; sem isso, o
    limite de tentativas poderia ler o extra de um curso onde o item está
    bloqueado.
    """
    if curso_id is not None:
        return _registro_liberacao(aluno_id, tipo, item_id, curso_id)
    if tipo == "exercicio":
        ativos = cursos_ativos_do_aluno(aluno_id)
        for candidato in _cursos_do_item_avaliacao(tipo, item):
            if candidato not in ativos:
                continue
            registro = _registro_liberacao(
                aluno_id, tipo, item_id, candidato
            )
            if registro is None:
                continue
            if resolver_acesso(
                aluno_id, candidato
            ).permite_avaliacao(tipo, item_id):
                return registro
    return _registro_liberacao(aluno_id, tipo, item_id)


def limite_tentativas(
    aluno_id: int, tipo: str, avaliacao_id: int,
    curso_id: int | None = None,
) -> int:
    """Limite total de tentativas (base + extras), independente do uso."""
    tipo = (tipo or "").strip().lower()
    if tipo not in TIPOS_AVALIACAO:
        return 0
    item, base = _item_e_base_tentativas(tipo, avaliacao_id)
    if item is None:
        return 0
    registro = _registro_liberacao_efetivo(
        aluno_id, tipo, avaliacao_id, item, curso_id
    )
    extras = (registro.extra_tentativas or 0) if registro else 0
    return base + extras


def _tentativas_usadas(tipo: str, avaliacao_id: int, aluno_id: int) -> int:
    if tipo == "prova":
        return RespostaProva.query.filter_by(
            prova_id=avaliacao_id, aluno_id=aluno_id
        ).count()
    if tipo == "exercicio":
        return RespostaExercicio.query.filter_by(
            exercicio_id=avaliacao_id, aluno_id=aluno_id
        ).count()
    if tipo == "atividade":
        ultima = db.session.query(
            db.func.max(EntregaAtividadeTentativa.tentativa_num)
        ).filter_by(
            atividade_id=avaliacao_id, aluno_id=aluno_id
        ).scalar()
        if ultima:
            return int(ultima)
        # Compatibilidade com entregas antigas, anteriores ao histórico.
        return 1 if EntregaAtividade.query.filter_by(
            atividade_id=avaliacao_id, aluno_id=aluno_id
        ).first() else 0
    return 0


def tentativas_disponiveis(
    aluno_id: int, tipo: str, avaliacao_id: int,
    curso_id: int | None = None,
) -> int:
    """Tentativas restantes para o aluno no item.

    Para atividades, a base é 1 entrega e ``extra_tentativas`` libera
    reenvios adicionais. O contador usa o histórico de tentativas (DT-25).
    Se o aluno não tem acesso efetivo, retorna 0.
    """
    tipo = (tipo or "").strip().lower()
    if tipo not in TIPOS_AVALIACAO:
        return 0
    if not pode_realizar_avaliacao(aluno_id, tipo, avaliacao_id):
        return 0
    limite = limite_tentativas(
        aluno_id, tipo, avaliacao_id, curso_id
    )
    usadas = _tentativas_usadas(tipo, avaliacao_id, aluno_id)
    return max(0, limite - usadas)


# ─── Tentativas extras ───────────────────────────────────────────────────────


def _curso_para_extra(
    aluno_id: int, tipo: str, item, curso_id: int | None
) -> int | None:
    """Escolhe o curso do override de tentativas extras."""
    candidatos = _cursos_do_item_avaliacao(tipo, item)
    if curso_id is not None:
        if curso_id in candidatos or not candidatos:
            return curso_id
        return None

    ativos = cursos_ativos_do_aluno(aluno_id)
    for candidato in candidatos:
        if candidato not in ativos:
            continue
        if tipo == "exercicio":
            if resolver_acesso(
                aluno_id, candidato
            ).permite_avaliacao(tipo, item.id):
                return candidato
        else:
            return candidato
    return next((c for c in candidatos if c in ativos), None)


def definir_extra_tentativas(
    aluno_id: int, tipo: str, item_id: int, valor: int,
    operador: str = "sistema", curso_id: int | None = None,
):
    """Atualiza ``extra_tentativas`` de um item efetivamente acessível.

    Se o acesso vem por herança (curso/matéria/módulo), cria um registro
    explícito com ``liberado=1`` para guardar as tentativas extras. Se o
    item está bloqueado, retorna ``None``.
    """
    tipo = (tipo or "").strip().lower()
    if tipo not in TIPOS_AVALIACAO:
        return None
    try:
        valor = int(valor)
    except (TypeError, ValueError):
        return None
    valor = max(0, min(MAX_EXTRA_TENTATIVAS, valor))

    if not pode_realizar_avaliacao(aluno_id, tipo, item_id):
        return None

    item, _base = _item_e_base_tentativas(tipo, item_id)
    if item is None:
        return None
    curso_escolhido = _curso_para_extra(aluno_id, tipo, item, curso_id)
    if not curso_escolhido:
        return None

    registro = _registro_liberacao(
        aluno_id, tipo, item_id, curso_escolhido
    )
    if registro is None:
        registro = Liberacao(
            aluno_id=aluno_id,
            curso_id=curso_escolhido,
            escopo=tipo,
            referencia_id=item_id,
        )
        db.session.add(registro)

    registro.liberado = 1
    registro.liberado_por = operador
    registro.liberado_em = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    registro.extra_tentativas = valor
    db.session.commit()
    return registro


# ─── Aplicação em lote ───────────────────────────────────────────────────────


def _int_ou_none(valor):
    if valor is None or valor == "":
        return None
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


def _ids_avaliacoes_da_materia(materia_id: int, modulo_ids: set[int]):
    """IDs de avaliações ligadas à matéria por matéria ou por módulo."""
    grupos = {}
    consultas = (
        ("prova", Prova),
        ("exercicio", Exercicio),
        ("atividade", Atividade),
    )
    for escopo, model in consultas:
        ids = {
            item.id for item in model.query.filter_by(
                materia_id=materia_id
            ).all()
        }
        if modulo_ids:
            ids.update(
                item.id for item in model.query.filter(
                    model.modulo_id.in_(modulo_ids)
                ).all()
            )
        grupos[escopo] = ids
    return grupos


def _referencias_descendentes(
    curso_id: int, escopo: str, referencia_id: int
) -> dict[str, set[int]] | None:
    """Referências que ficam abaixo de um nó da árvore.

    Devolve ``None`` para o escopo de curso, que é tratado como "todas as
    linhas do curso". Para folhas devolve um dicionário vazio.
    """
    if escopo == "curso":
        return None

    if escopo == "materia":
        modulos = Modulo.query.filter_by(materia_id=referencia_id).all()
        modulo_ids = {modulo.id for modulo in modulos}
        grupos = _ids_avaliacoes_da_materia(referencia_id, modulo_ids)
        grupos["modulo"] = modulo_ids
        grupos["conteudo"] = {
            conteudo.id for conteudo in Conteudo.query.filter_by(
                materia_id=referencia_id
            ).all()
        }
        return grupos

    if escopo == "modulo":
        grupos = {
            "conteudo": {
                conteudo.id for conteudo in Conteudo.query.filter_by(
                    modulo_id=referencia_id
                ).all()
            },
        }
        for nome, model in (
            ("prova", Prova),
            ("exercicio", Exercicio),
            ("atividade", Atividade),
        ):
            grupos[nome] = {
                item.id for item in model.query.filter_by(
                    modulo_id=referencia_id
                ).all()
            }
        return grupos

    return {}


def _registros_descendentes(
    aluno_id: int, curso_id: int, escopo: str, referencia_id: int
):
    """Overrides existentes abaixo do nó, na mesma matrícula/curso.

    Usado pela seleção em lote para que liberar/bloquear um módulo também
    neutralize exceções dos filhos e para que "voltar ao padrão" limpe a
    subárvore. A operação preserva tentativas extras dos filhos.
    """
    referencias = _referencias_descendentes(curso_id, escopo, referencia_id)
    registros = Liberacao.query.filter_by(
        aluno_id=aluno_id, curso_id=curso_id
    ).all()

    if referencias is None:
        return [
            registro for registro in registros
            if not (
                registro.escopo == "curso"
                and registro.referencia_id == referencia_id
            )
        ]

    return [
        registro for registro in registros
        if registro.escopo in referencias
        and registro.referencia_id in referencias[registro.escopo]
    ]


def _validar_alteracao(aluno_id: int, curso_id: int, alteracao: dict):
    """Valida uma alteração e devolve (escopo, referência, curso, ação...)."""
    if not isinstance(alteracao, dict):
        return None, "Alteração inválida."

    escopo = str(alteracao.get("escopo") or "").strip().lower()
    acao = str(alteracao.get("acao") or "").strip().lower()
    if escopo not in _ESCOPOS_LOTE:
        return None, f"Escopo inválido: {escopo or '(vazio)'}."
    if acao not in _ACOES_LOTE:
        return None, f"Ação inválida: {acao or '(vazia)'}."

    item_id = _int_ou_none(
        alteracao.get("id") or alteracao.get("item_id")
    )
    extras = _int_ou_none(alteracao.get("extra_tentativas"))
    if extras is not None:
        extras = max(0, min(MAX_EXTRA_TENTATIVAS, extras))
    # Selecionar uma matéria/módulo na nova UI significa aplicar a mesma
    # decisão aos filhos existentes, senão um override filho contrariaria
    # a ação do nível superior.
    recursivo = bool(alteracao.get("recursivo"))

    if escopo == "curso":
        curso = db.session.get(Curso, curso_id)
        if curso is None:
            return None, "Curso não encontrado."
        if item_id is not None and item_id != curso_id:
            return None, "Curso da alteração não confere."
        return {
            "escopo": escopo,
            "referencia_id": curso_id,
            "curso_id": curso_id,
            "acao": acao,
            "extra_tentativas": None,
            "recursivo": recursivo,
        }, None

    if escopo == "materia":
        materia = db.session.get(Materia, item_id) if item_id else None
        vinculo = (
            CursoMateria.query.filter_by(
                curso_id=curso_id, materia_id=item_id
            ).first()
            if materia else None
        )
        if materia is None or vinculo is None:
            return None, "Matéria não encontrada ou não vinculada ao curso."
        return {
            "escopo": escopo,
            "referencia_id": materia.id,
            "curso_id": curso_id,
            "acao": acao,
            "extra_tentativas": None,
            "recursivo": recursivo,
        }, None

    if escopo == "modulo":
        modulo = db.session.get(Modulo, item_id) if item_id else None
        vinculo = (
            CursoMateria.query.filter_by(
                curso_id=curso_id, materia_id=modulo.materia_id
            ).first()
            if modulo else None
        )
        if modulo is None or vinculo is None:
            return None, "Módulo não encontrado neste curso."
        return {
            "escopo": escopo,
            "referencia_id": modulo.id,
            "curso_id": curso_id,
            "acao": acao,
            "extra_tentativas": None,
            "recursivo": recursivo,
        }, None

    if escopo == "conteudo":
        conteudo = db.session.get(Conteudo, item_id) if item_id else None
        vinculo = (
            CursoMateria.query.filter_by(
                curso_id=curso_id, materia_id=conteudo.materia_id
            ).first()
            if conteudo else None
        )
        if conteudo is None or vinculo is None:
            return None, "Aula não encontrada neste curso."
        return {
            "escopo": escopo,
            "referencia_id": conteudo.id,
            "curso_id": curso_id,
            "acao": acao,
            "extra_tentativas": None,
            "recursivo": recursivo,
        }, None

    if escopo == "prova":
        prova = db.session.get(Prova, item_id) if item_id else None
        if prova is None or prova.curso_id != curso_id:
            return None, "Prova não encontrada neste curso."
        return {
            "escopo": escopo,
            "referencia_id": prova.id,
            "curso_id": curso_id,
            "acao": acao,
            "extra_tentativas": extras,
            "recursivo": recursivo,
        }, None

    if escopo == "exercicio":
        exercicio = db.session.get(Exercicio, item_id) if item_id else None
        vinculo = (
            CursoMateria.query.filter_by(
                curso_id=curso_id, materia_id=exercicio.materia_id
            ).first()
            if exercicio else None
        )
        if exercicio is None or vinculo is None:
            return None, "Exercício não encontrado neste curso."
        return {
            "escopo": escopo,
            "referencia_id": exercicio.id,
            "curso_id": curso_id,
            "acao": acao,
            "extra_tentativas": extras,
            "recursivo": recursivo,
        }, None

    atividade = db.session.get(Atividade, item_id) if item_id else None
    if atividade is None or atividade.curso_id != curso_id:
        return None, "Atividade não encontrada neste curso."
    return {
        "escopo": escopo,
        "referencia_id": atividade.id,
        "curso_id": curso_id,
        "acao": acao,
        "extra_tentativas": extras,
        "recursivo": recursivo,
    }, None


def aplicar_lote(
    aluno_id: int,
    curso_id: int,
    alteracoes: list[dict],
    operador: str = "sistema",
) -> ResultadoLote:
    """Aplica várias alterações de acesso em uma única transação.

    Formatos aceitos por item::

        {"escopo": "materia", "id": 10, "acao": "liberar"}
        {"escopo": "modulo", "id": 4, "acao": "bloquear",
         "recursivo": True}
        {"escopo": "prova", "id": 5, "acao": "liberar",
         "extra_tentativas": 2}
        {"escopo": "curso", "id": 3, "acao": "herdar"}

    ``herdar`` remove o registro do nível e devolve a decisão ao nível
    superior. Com ``recursivo=True``, a ação também neutraliza os overrides
    dos filhos: liberar/bloquear aplica o mesmo valor a eles e ``herdar``
    remove todos. Se qualquer alteração for inválida, nada é aplicado.
    """
    if not aluno_id or not curso_id:
        return ResultadoLote(False, 0, ["Aluno ou curso inválido."])
    if db.session.get(Curso, curso_id) is None:
        return ResultadoLote(False, 0, ["Curso não encontrado."])
    if _matricula_do_curso(aluno_id, curso_id) is None:
        return ResultadoLote(
            False, 0, ["Aluno não possui matrícula neste curso."]
        )
    if not isinstance(alteracoes, list):
        return ResultadoLote(False, 0, ["Lista de alterações inválida."])

    validas = []
    erros = []
    for indice, alteracao in enumerate(alteracoes, 1):
        dados, erro = _validar_alteracao(aluno_id, curso_id, alteracao)
        if erro:
            erros.append(f"Item {indice}: {erro}")
        else:
            validas.append(dados)
    if erros:
        return ResultadoLote(False, 0, erros)

    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        for dados in validas:
            descendentes = (
                _registros_descendentes(
                    aluno_id, dados["curso_id"],
                    dados["escopo"], dados["referencia_id"],
                )
                if dados.get("recursivo") else []
            )

            registro = Liberacao.query.filter_by(
                aluno_id=aluno_id,
                curso_id=dados["curso_id"],
                escopo=dados["escopo"],
                referencia_id=dados["referencia_id"],
            ).first()
            if dados["acao"] == "herdar":
                if registro is not None:
                    db.session.delete(registro)
                for filho in descendentes:
                    db.session.delete(filho)
                continue

            liberado = 1 if dados["acao"] == "liberar" else 0

            # A seleção de um nó pai também neutraliza overrides dos filhos.
            # Preservamos ``extra_tentativas`` porque a ação é de acesso,
            # não de tentativas.
            for filho in descendentes:
                filho.liberado = liberado
                filho.liberado_por = operador
                filho.liberado_em = agora

            if registro is None:
                registro = Liberacao(
                    aluno_id=aluno_id,
                    curso_id=dados["curso_id"],
                    escopo=dados["escopo"],
                    referencia_id=dados["referencia_id"],
                    extra_tentativas=0,
                )
                db.session.add(registro)

            registro.liberado = liberado
            registro.liberado_por = operador
            registro.liberado_em = agora
            if (
                dados["extra_tentativas"] is not None
                and dados["escopo"] in TIPOS_AVALIACAO
            ):
                registro.extra_tentativas = dados["extra_tentativas"]

        db.session.commit()
    except Exception as exc:  # pragma: no cover - caminho defensivo
        db.session.rollback()
        return ResultadoLote(False, 0, [f"Erro ao aplicar alterações: {exc}"])

    return ResultadoLote(
        True,
        len(validas),
        [],
        resolver_acesso(aluno_id, curso_id),
    )


# ─── Ações de escopo (curso, tipo e item) ────────────────────────────────────


def _ids_ativos_por_escopo(curso_id: int, escopo: str) -> list[int]:
    if escopo == "materia":
        return [materia.id for materia in materias_do_curso(curso_id)]
    if escopo == "modulo":
        return [modulo.id for modulo in modulos_do_curso(curso_id, True)]
    if escopo == "conteudo":
        return [
            conteudo.id
            for conteudo in conteudos_do_curso(curso_id)
        ]
    if escopo == "prova":
        return [prova.id for prova in provas_do_curso(curso_id, True)]
    if escopo == "exercicio":
        return [
            exercicio.id
            for exercicio in exercicios_do_curso(curso_id, True)
        ]
    if escopo == "atividade":
        return [
            atividade.id
            for atividade in atividades_do_curso(curso_id, True)
        ]
    return []


def _ids_todos_por_escopo(curso_id: int, escopo: str) -> list[int]:
    if escopo == "materia":
        return ids_materias_do_curso(curso_id)
    if escopo == "modulo":
        return [modulo.id for modulo in modulos_do_curso(curso_id, False)]
    if escopo == "conteudo":
        materia_ids = ids_materias_do_curso(curso_id)
        if not materia_ids:
            return []
        return [
            conteudo.id
            for conteudo in Conteudo.query.filter(
                Conteudo.materia_id.in_(materia_ids)
            ).all()
        ]
    if escopo == "prova":
        return [prova.id for prova in provas_do_curso(curso_id, False)]
    if escopo == "exercicio":
        return [
            exercicio.id
            for exercicio in exercicios_do_curso(curso_id, False)
        ]
    if escopo == "atividade":
        return [
            atividade.id
            for atividade in atividades_do_curso(curso_id, False)
        ]
    return []


def registros_existentes(aluno_id: int, curso_id: int) -> list[dict]:
    """Lista de ``{escopo, id}`` com override próprio para o aluno/curso."""
    return [
        {"escopo": registro.escopo, "id": registro.referencia_id}
        for registro in Liberacao.query.filter_by(
            aluno_id=aluno_id, curso_id=curso_id
        ).all()
    ]


def alteracoes_curso(aluno_id: int, curso_id: int, acao: str) -> list[dict]:
    """Monta as alterações do escopo de curso.

    ``liberar`` grava **apenas** o override do curso e remove os overrides
    dos filhos, para que tudo herde do nível superior. ``bloquear`` nega o
    curso e também os overrides existentes, senão um item liberado furaria
    o bloqueio geral. ``herdar`` remove todos os overrides do curso.
    """
    if acao == "liberar":
        alteracoes = [
            {"escopo": "curso", "acao": "liberar", "id": curso_id}
        ]
        alteracoes.extend(
            {
                "escopo": registro["escopo"],
                "acao": "herdar",
                "id": registro["id"],
            }
            for registro in registros_existentes(aluno_id, curso_id)
            if registro["escopo"] != "curso"
        )
        return alteracoes

    if acao == "bloquear":
        alteracoes = [
            {"escopo": "curso", "acao": "bloquear", "id": curso_id}
        ]
        alteracoes.extend(
            {
                "escopo": registro["escopo"],
                "acao": "bloquear",
                "id": registro["id"],
            }
            for registro in registros_existentes(aluno_id, curso_id)
            if registro["escopo"] != "curso"
        )
        return alteracoes

    return [
        {
            "escopo": registro["escopo"],
            "acao": acao,
            "id": registro["id"],
        }
        for registro in registros_existentes(aluno_id, curso_id)
    ]


def alteracoes_tipo(
    aluno_id: int, curso_id: int, escopo: str, acao: str
) -> list[dict]:
    """Monta as alterações de um tipo (matéria/módulo/aula/avaliação)."""
    if escopo not in _ESCOPOS_ALTERACAO:
        return []
    if acao in {"liberar", "bloquear"}:
        ids = _ids_ativos_por_escopo(curso_id, escopo)
    else:
        ids = [
            registro["id"]
            for registro in registros_existentes(aluno_id, curso_id)
            if registro["escopo"] == escopo
        ]
    return [
        {"escopo": escopo, "acao": acao, "id": item_id}
        for item_id in ids
    ]


def aplicar_curso(
    aluno_id: int, curso_id: int, acao: str, operador: str = "sistema"
) -> ResultadoLote:
    """Aplica uma ação no escopo do curso (usado também pela ficha do aluno)."""
    return aplicar_lote(
        aluno_id,
        curso_id,
        alteracoes_curso(aluno_id, curso_id, acao),
        operador,
    )


# ─── Limpeza de liberações ───────────────────────────────────────────────────


def remover_liberacoes_curso(aluno_id: int, curso_id: int) -> None:
    """Remove todas as liberações do aluno para o curso (qualquer tipo).

    Como ``Liberacao`` tem ``curso_id`` na chave, não há mais o caso
    especial de exercício compartilhado: a linha do outro curso permanece.
    """
    Liberacao.query.filter_by(
        aluno_id=aluno_id, curso_id=curso_id
    ).delete(synchronize_session=False)


def remover_liberacoes_aluno(aluno_id: int) -> None:
    """Remove todas as liberações de um aluno (exclusão definitiva)."""
    Liberacao.query.filter_by(aluno_id=aluno_id).delete(
        synchronize_session=False
    )


def remover_liberacoes_item(escopo: str, referencia_id: int) -> None:
    """Remove liberações de um item excluído, em todos os cursos."""
    Liberacao.query.filter_by(
        escopo=escopo, referencia_id=referencia_id
    ).delete(synchronize_session=False)


def remover_liberacoes_materia(materia_id: int) -> None:
    """Remove a liberação da matéria e de tudo que pertence a ela."""
    provas = [
        p.id for p in Prova.query.filter_by(materia_id=materia_id).all()
    ]
    exercicios = [
        e.id for e in Exercicio.query.filter_by(materia_id=materia_id).all()
    ]
    atividades = [
        a.id for a in Atividade.query.filter_by(materia_id=materia_id).all()
    ]
    conteudos = [
        c.id for c in Conteudo.query.filter_by(materia_id=materia_id).all()
    ]
    modulos = [
        m.id for m in Modulo.query.filter_by(materia_id=materia_id).all()
    ]

    Liberacao.query.filter_by(
        escopo="materia", referencia_id=materia_id
    ).delete(synchronize_session=False)
    for escopo, ids in (
        ("prova", provas), ("exercicio", exercicios),
        ("atividade", atividades), ("conteudo", conteudos),
        ("modulo", modulos),
    ):
        if ids:
            Liberacao.query.filter(
                Liberacao.escopo == escopo,
                Liberacao.referencia_id.in_(ids),
            ).delete(synchronize_session=False)


def resumo_matricula(aluno_id: int, curso_id: int) -> dict:
    """Resumo efetivo de uma matrícula (herança incluída)."""
    return resolver_acesso(aluno_id, curso_id).resumo()
