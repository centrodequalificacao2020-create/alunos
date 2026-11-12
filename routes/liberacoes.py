"""Painel de liberação de conteúdo do aluno.

Sprint 4: a árvore curso → matéria → módulo → aula/avaliação usa a entidade
``Modulo`` e a tabela única ``Liberacao``. A decisão continua vindo de
``services.acesso_service``. A partir desta sprint, provas, exercícios e
atividades podem pertencer a um módulo e são liberados/bloqueados junto
com ele.

A UI é orientada a seleção: cada linha tem um checkbox e a barra inferior
aplica **Liberar**, **Bloquear** ou **Voltar ao padrão** a todos os itens
selecionados em uma única requisição. O estado efetivo continua visível
por um indicador discreto (verde = liberado, vermelho = bloqueado, aro
vazado = segue o padrão). Tentativas extras saem da linha e passam para um
modal acionado pela barra.

As ações em lote passam pelo endpoint ``POST /liberacoes/lote``, que aceita
JSON (resposta JSON) ou formulário (redirect + flash). Selecionar uma
matéria ou módulo envia ``recursivo=True`` para que os overrides dos filhos
sejam neutralizados junto com o nível superior. As rotas antigas continuam
existindo como compatibilidade e delegam ao mesmo serviço.
"""
from __future__ import annotations

import json

from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
)

from db import db
from models import (
    Aluno,
    Atividade,
    Curso,
    CursoMateria,
    Exercicio,
    Materia,
    Matricula,
    Prova,
)
from security import academico_required
from services import acesso_service

liberacoes_bp = Blueprint("liberacoes", __name__)

# Rótulos usados na interface.
_STATUS_LABEL = {
    acesso_service.STATUS_BLOQUEADO: "Bloqueado",
    acesso_service.STATUS_PARCIAL: "Parcial",
    acesso_service.STATUS_LIBERADO: "Liberado",
    acesso_service.STATUS_SEM_CONTEUDO: "Sem conteúdo",
}

_ESCOPOS_TIPO = (
    "materia", "modulo", "conteudo", "prova", "exercicio", "atividade",
)


def _operador():
    return (
        session.get("usuario_nome")
        or session.get("usuario")
        or session.get("nome")
        or "sistema"
    )


def _int_form(nome, default=0):
    try:
        return int(request.form.get(nome, default) or default)
    except (TypeError, ValueError):
        return default


def _int_valor(valor, default=0):
    try:
        return int(valor)
    except (TypeError, ValueError):
        return default


def _matricula_existe(aluno_id, curso_id):
    return (
        Matricula.query.filter_by(aluno_id=aluno_id, curso_id=curso_id).first()
        is not None
    )


def _redirecionar_painel(aluno_id, curso_id=None):
    if curso_id:
        return redirect(f"/liberacoes/aluno/{aluno_id}?curso_id={curso_id}")
    return redirect(f"/liberacoes/aluno/{aluno_id}")


def _status_label(status):
    return _STATUS_LABEL.get(status, status)


def _mensagem_lote_tipo(rotulo, acao):
    acao_label = {
        "liberar": "Liberação",
        "bloquear": "Bloqueio",
        "herdar": "Remoção de ajustes",
    }.get(acao, acao)
    return f"{acao_label} aplicada a {rotulo}."


def _quer_json():
    return (
        request.is_json
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.accept_mimetypes.best == "application/json"
        or request.form.get("formato") == "json"
    )


def _serializar_decisao(decisao):
    return {
        "permitido": decisao.permitido,
        "origem": decisao.origem,
        "rotulo_origem": decisao.rotulo_origem,
        "explicito": decisao.explicito,
        "nivel": decisao.nivel,
        "item_id": decisao.item_id,
        "extra_tentativas": decisao.extra_tentativas,
    }


def _serializar_acesso(acesso):
    return {
        "aluno_id": acesso.aluno_id,
        "curso_id": acesso.curso_id,
        "ativo": acesso.ativo,
        "motivo": acesso.motivo,
        "tem_acesso": acesso.tem_acesso,
        "curso": _serializar_decisao(acesso.curso),
        "materias": {
            str(chave): _serializar_decisao(decisao)
            for chave, decisao in acesso.materias.items()
        },
        "modulos": {
            str(chave): _serializar_decisao(decisao)
            for chave, decisao in acesso.modulos.items()
        },
        "conteudos": {
            str(chave): _serializar_decisao(decisao)
            for chave, decisao in acesso.conteudos.items()
        },
        "provas": {
            str(chave): _serializar_decisao(decisao)
            for chave, decisao in acesso.provas.items()
        },
        "exercicios": {
            str(chave): _serializar_decisao(decisao)
            for chave, decisao in acesso.exercicios.items()
        },
        "atividades": {
            str(chave): _serializar_decisao(decisao)
            for chave, decisao in acesso.atividades.items()
        },
        "resumo": acesso.resumo(),
    }


# ─── Ações de escopo ────────────────────────────────────────────────────────


def _alteracoes_curso(aluno_id, curso_id, acao):
    return acesso_service.alteracoes_curso(aluno_id, curso_id, acao)


def _alteracoes_tipo(aluno_id, curso_id, escopo, acao):
    return acesso_service.alteracoes_tipo(
        aluno_id, curso_id, escopo, acao
    )


# ─── Montagem da árvore ─────────────────────────────────────────────────────


def _montar_arvore_curso(aluno_id, matricula):
    curso = db.session.get(Curso, matricula.curso_id)
    if not curso:
        return None

    acesso = acesso_service.resolver_acesso(aluno_id, curso.id)
    resumo = acesso.resumo()

    modulos_por_id = {modulo.id: modulo for modulo in acesso.modulos_lista}
    materias_por_id = {materia.id: materia for materia in acesso.materias_lista}

    def modulo_da_avaliacao(item):
        """Módulo coerente de uma avaliação, ou ``None``.

        O vínculo só é considerado quando o módulo está ativo e pertence à
        mesma matéria da avaliação. Provas e atividades gerais (sem
        matéria) também podem usar um módulo do curso.
        """
        modulo = modulos_por_id.get(getattr(item, "modulo_id", None))
        if modulo is None or not modulo.ativo:
            return None
        materia_id = getattr(item, "materia_id", None)
        if materia_id and modulo.materia_id != materia_id:
            return None
        if modulo.materia_id not in materias_por_id:
            return None
        return modulo

    # Aulas: a fonte da verdade é ``modulo_id``; o campo legado ``modulo``
    # só aparece no agrupamento "Sem módulo" quando não há vínculo novo.
    conteudos_por_modulo: dict[int, list] = {}
    conteudos_orfaos_por_materia: dict[int, list] = {}
    for conteudo in acesso.conteudos_lista:
        modulo = modulos_por_id.get(conteudo.modulo_id)
        if (
            modulo is not None
            and modulo.ativo
            and modulo.materia_id == conteudo.materia_id
        ):
            conteudos_por_modulo.setdefault(modulo.id, []).append(conteudo)
        else:
            conteudos_orfaos_por_materia.setdefault(
                conteudo.materia_id, []
            ).append(conteudo)

    def _dados_avaliacao(item, tipo):
        return {
            tipo: item,
            "decisao": acesso.decisao(tipo, item.id),
        }

    # Avaliações: separa as que têm módulo das que ainda pertencem apenas
    # à matéria (ou ao curso, quando não há matéria vinculada).
    avaliacoes_por_modulo: dict[tuple[str, int], list] = {}
    provas_por_mat, provas_sem_mat = {}, []
    exercicios_por_mat = {}
    atividades_por_mat, atividades_sem_mat = {}, []

    for tipo, itens in (
        ("prova", acesso.provas_lista),
        ("exercicio", acesso.exercicios_lista),
        ("atividade", acesso.atividades_lista),
    ):
        for item in itens:
            modulo = modulo_da_avaliacao(item)
            if modulo is not None:
                avaliacoes_por_modulo.setdefault(
                    (tipo, modulo.id), []
                ).append(item)
                continue

            materia_id = getattr(item, "materia_id", None)
            if materia_id not in materias_por_id:
                materia_id = None

            if tipo == "prova":
                if materia_id:
                    provas_por_mat.setdefault(materia_id, []).append(item)
                else:
                    provas_sem_mat.append(item)
            elif tipo == "exercicio":
                if materia_id:
                    exercicios_por_mat.setdefault(materia_id, []).append(item)
            else:
                if materia_id:
                    atividades_por_mat.setdefault(materia_id, []).append(item)
                else:
                    atividades_sem_mat.append(item)

    materias_data = []
    for materia in acesso.materias_lista:
        decisao_materia = acesso.decisao("materia", materia.id)
        conteudos_mat = [
            conteudo for conteudo in acesso.conteudos_lista
            if conteudo.materia_id == materia.id
        ]
        modulos_mat = [
            modulo for modulo in acesso.modulos_lista
            if modulo.materia_id == materia.id
        ]

        modulos_data = []
        for modulo in modulos_mat:
            provas_mod = avaliacoes_por_modulo.get(("prova", modulo.id), [])
            exercicios_mod = avaliacoes_por_modulo.get(
                ("exercicio", modulo.id), []
            )
            atividades_mod = avaliacoes_por_modulo.get(
                ("atividade", modulo.id), []
            )
            modulos_data.append({
                "modulo": modulo,
                "nome": modulo.nome,
                "decisao": acesso.decisao("modulo", modulo.id),
                "conteudos": [
                    {
                        "conteudo": conteudo,
                        "decisao": acesso.decisao(
                            "conteudo", conteudo.id
                        ),
                    }
                    for conteudo in conteudos_por_modulo.get(modulo.id, [])
                ],
                "provas": [
                    _dados_avaliacao(prova, "prova")
                    for prova in provas_mod
                ],
                "exercicios": [
                    _dados_avaliacao(exercicio, "exercicio")
                    for exercicio in exercicios_mod
                ],
                "atividades": [
                    _dados_avaliacao(atividade, "atividade")
                    for atividade in atividades_mod
                ],
                "total_itens": (
                    len(conteudos_por_modulo.get(modulo.id, []))
                    + len(provas_mod) + len(exercicios_mod)
                    + len(atividades_mod)
                ),
            })

        # Aulas legadas sem módulo (ou vinculadas a módulo inativo) aparecem
        # em um agrupamento visual que herda a matéria.
        conteudos_orfaos = conteudos_orfaos_por_materia.get(materia.id, [])
        if conteudos_orfaos:
            modulos_data.append({
                "modulo": None,
                "nome": "Sem módulo",
                "decisao": decisao_materia,
                "conteudos": [
                    {
                        "conteudo": conteudo,
                        "decisao": acesso.decisao(
                            "conteudo", conteudo.id
                        ),
                    }
                    for conteudo in conteudos_orfaos
                ],
                "provas": [],
                "exercicios": [],
                "atividades": [],
                "total_itens": len(conteudos_orfaos),
            })

        exercicios_data = [
            _dados_avaliacao(exercicio, "exercicio")
            for exercicio in exercicios_por_mat.get(materia.id, [])
        ]
        provas_data = [
            _dados_avaliacao(prova, "prova")
            for prova in provas_por_mat.get(materia.id, [])
        ]
        atividades_data = [
            _dados_avaliacao(atividade, "atividade")
            for atividade in atividades_por_mat.get(materia.id, [])
        ]

        total_provas = len(provas_data) + sum(
            len(modulo["provas"]) for modulo in modulos_data
        )
        total_exercicios = len(exercicios_data) + sum(
            len(modulo["exercicios"]) for modulo in modulos_data
        )
        total_atividades = len(atividades_data) + sum(
            len(modulo["atividades"]) for modulo in modulos_data
        )

        filhos_permitidos = any(
            dados["decisao"].permitido
            for dados in exercicios_data + provas_data + atividades_data
        ) or any(
            dados["decisao"].permitido
            for modulo in modulos_data
            for dados in (
                modulo["conteudos"] + modulo["provas"]
                + modulo["exercicios"] + modulo["atividades"]
            )
        )
        if decisao_materia.permitido:
            status_filtro = "liberada"
        elif filhos_permitidos:
            status_filtro = "parcial"
        else:
            status_filtro = "bloqueada"

        partes_busca = [materia.nome]
        partes_busca.extend(modulo.nome or "" for modulo in modulos_mat)
        partes_busca.extend(c.titulo or "" for c in conteudos_mat)
        for modulo in modulos_data:
            for dados in (
                modulo["provas"] + modulo["exercicios"]
                + modulo["atividades"]
            ):
                item = dados.get("prova") or dados.get("exercicio") or dados.get("atividade")
                partes_busca.append(item.titulo or "")
        for dados in provas_data + exercicios_data + atividades_data:
            item = dados.get("prova") or dados.get("exercicio") or dados.get("atividade")
            partes_busca.append(item.titulo or "")

        materias_data.append({
            "materia": materia,
            "decisao": decisao_materia,
            "status_filtro": status_filtro,
            "conteudos": conteudos_mat,
            "modulos": modulos_data,
            "exercicios": exercicios_data,
            "provas": provas_data,
            "atividades": atividades_data,
            "total_aulas": len(conteudos_mat),
            "total_provas": total_provas,
            "total_exercicios": total_exercicios,
            "total_atividades": total_atividades,
            "total_itens": (
                len(conteudos_mat) + total_provas
                + total_exercicios + total_atividades
            ),
            "sem_conteudo": not conteudos_mat,
            "busca": " ".join(partes_busca).lower(),
        })

    provas_curso_data = [
        _dados_avaliacao(prova, "prova") for prova in provas_sem_mat
    ]
    atividades_curso_data = [
        _dados_avaliacao(atividade, "atividade")
        for atividade in atividades_sem_mat
    ]

    busca_curso = " ".join(
        [curso.nome]
        + [pv.titulo or "" for pv in provas_sem_mat]
        + [atv.titulo or "" for atv in atividades_sem_mat]
    ).lower()

    curso_tem_item_liberado = any(
        decisao.permitido
        for decisao in list(acesso.provas.values())
        + list(acesso.conteudos.values())
        + list(acesso.exercicios.values())
        + list(acesso.atividades.values())
        + list(acesso.materias.values())
    )

    return {
        "curso": curso,
        "matricula": matricula,
        "acesso": acesso,
        "decisao_curso": acesso.curso,
        "resumo": resumo,
        "status_label": _status_label(resumo["status"]),
        "materias_data": materias_data,
        "provas_curso": provas_curso_data,
        "atividades_curso": atividades_curso_data,
        "busca_curso": busca_curso,
        "curso_status_filtro": "liberada" if curso_tem_item_liberado else "bloqueada",
    }


# ─── Painel ─────────────────────────────────────────────────────────────────


@liberacoes_bp.route("/liberacoes/aluno/<int:aluno_id>")
@academico_required
def painel_liberacoes(aluno_id):
    aluno = db.get_or_404(Aluno, aluno_id)

    curso_id_filtro = request.args.get("curso_id", type=int)
    curso_filtrado = db.session.get(Curso, curso_id_filtro) if curso_id_filtro else None

    matriculas = (
        Matricula.query
        .filter_by(aluno_id=aluno_id)
        .order_by(Matricula.id.desc())
        .all()
    )
    matriculas_disponiveis = []
    for matricula in matriculas:
        curso = db.session.get(Curso, matricula.curso_id)
        if curso:
            matriculas_disponiveis.append(
                {"matricula": matricula, "curso": curso}
            )

    if curso_id_filtro:
        matriculas = [m for m in matriculas if m.curso_id == curso_id_filtro]

    cursos_data = []
    for matricula in matriculas:
        dados = _montar_arvore_curso(aluno_id, matricula)
        if dados:
            cursos_data.append(dados)

    return render_template(
        "liberacoes.html",
        aluno=aluno,
        cursos_data=cursos_data,
        curso_filtrado=curso_filtrado,
        curso_id_filtro=curso_id_filtro,
        matriculas_disponiveis=matriculas_disponiveis,
    )


# ─── Endpoint em lote ───────────────────────────────────────────────────────


def _alteracoes_do_formulario():
    """Interpreta o formulário do painel (item, tipo ou curso inteiro)."""
    aluno_id = _int_form("aluno_id")
    curso_id = _int_form("curso_id")

    if request.form.get("alteracoes"):
        try:
            alteracoes = json.loads(request.form["alteracoes"])
        except (TypeError, ValueError):
            return aluno_id, curso_id, None, "Lista de alterações inválida."
        return aluno_id, curso_id, alteracoes, None

    acao = (request.form.get("acao") or "liberar").strip().lower()
    alvo = (request.form.get("alvo") or "item").strip().lower()

    if not aluno_id or not curso_id:
        return aluno_id, curso_id, None, "Aluno ou curso inválido."
    if acao not in {"liberar", "bloquear", "herdar"}:
        return aluno_id, curso_id, None, f"Ação inválida: {acao}."
    if not _matricula_existe(aluno_id, curso_id):
        return aluno_id, curso_id, None, "Aluno não possui matrícula neste curso."

    if alvo == "curso":
        return aluno_id, curso_id, _alteracoes_curso(aluno_id, curso_id, acao), None

    if alvo == "tipo":
        escopo = (request.form.get("escopo") or "").strip().lower()
        if escopo not in _ESCOPOS_TIPO:
            return aluno_id, curso_id, None, "Escopo inválido."
        alteracoes = _alteracoes_tipo(aluno_id, curso_id, escopo, acao)
        return aluno_id, curso_id, alteracoes, None

    escopo = (request.form.get("escopo") or "").strip().lower()
    item_id = _int_form("item_id")
    if escopo not in {
        "curso", "materia", "modulo", "conteudo",
        "prova", "exercicio", "atividade",
    }:
        return aluno_id, curso_id, None, "Escopo inválido."
    if not item_id:
        return aluno_id, curso_id, None, "Item inválido."

    alteracao = {"escopo": escopo, "id": item_id, "acao": acao}
    if request.form.get("extra_tentativas") not in (None, ""):
        alteracao["extra_tentativas"] = _int_form("extra_tentativas", 0)
    return aluno_id, curso_id, [alteracao], None


def _alteracoes_do_json(dados):
    aluno_id = _int_valor(dados.get("aluno_id"))
    curso_id = _int_valor(dados.get("curso_id"))
    if not aluno_id or not curso_id:
        return aluno_id, curso_id, None, "Aluno ou curso inválido."
    if not _matricula_existe(aluno_id, curso_id):
        return aluno_id, curso_id, None, "Aluno não possui matrícula neste curso."

    alteracoes = dados.get("alteracoes")
    if alteracoes is None and dados.get("escopo"):
        alteracoes = [{
            "escopo": dados.get("escopo"),
            "id": dados.get("item_id") or dados.get("id"),
            "acao": dados.get("acao"),
            "extra_tentativas": dados.get("extra_tentativas"),
        }]
    if not isinstance(alteracoes, list):
        return aluno_id, curso_id, None, "Lista de alterações inválida."
    return aluno_id, curso_id, alteracoes, None


@liberacoes_bp.route("/liberacoes/lote", methods=["POST"])
@academico_required
def aplicar_lote():
    """Aplica uma ou várias alterações de acesso.

    JSON::

        {"aluno_id": 1, "curso_id": 2, "alteracoes": [
            {"escopo": "materia", "id": 10, "acao": "liberar"},
            {"escopo": "prova", "id": 5, "acao": "bloquear"},
            {"escopo": "prova", "id": 6, "acao": "liberar",
             "extra_tentativas": 2}
        ]}

    Formulário: campos ``alvo`` = ``item`` | ``tipo`` | ``curso``, mais
    ``escopo``, ``item_id``, ``acao``. Também aceita ``alteracoes`` com
    JSON serializado.
    """
    responde_json = _quer_json()

    if responde_json:
        dados = request.get_json(silent=True) or {}
        aluno_id, curso_id, alteracoes, erro = _alteracoes_do_json(dados)
    else:
        aluno_id, curso_id, alteracoes, erro = _alteracoes_do_formulario()

    if erro:
        if responde_json:
            return jsonify({"ok": False, "aplicadas": 0, "erros": [erro]}), 400
        flash(erro, "erro")
        if aluno_id and curso_id:
            return _redirecionar_painel(aluno_id, curso_id)
        return redirect(request.referrer or "/dashboard")

    resultado = acesso_service.aplicar_lote(
        aluno_id, curso_id, alteracoes or [], operador=_operador()
    )

    if responde_json:
        corpo = {
            "ok": resultado.ok,
            "aplicadas": resultado.aplicadas,
            "erros": resultado.erros,
        }
        if resultado.ok and resultado.acesso is not None:
            corpo["acesso"] = _serializar_acesso(resultado.acesso)
        return jsonify(corpo), (200 if resultado.ok else 400)

    if not resultado.ok:
        for mensagem in resultado.erros or ["Não foi possível aplicar as alterações."]:
            flash(mensagem, "erro")
        return _redirecionar_painel(aluno_id, curso_id)

    if resultado.aplicadas:
        alvo = (request.form.get("alvo") or "").strip().lower()
        acao = (request.form.get("acao") or "").strip().lower()
        escopo = (request.form.get("escopo") or "").strip().lower()
        if request.form.get("alteracoes"):
            if alvo == "tentativas":
                mensagem = "Tentativas extras atualizadas."
                categoria = "sucesso"
            else:
                mensagem = {
                    "liberar": "Liberação aplicada.",
                    "bloquear": "Bloqueio aplicado.",
                    "herdar": "Itens voltaram ao padrão.",
                }.get(acao, "Acesso atualizado.")
                categoria = "aviso" if acao == "bloquear" else "sucesso"
        elif alvo == "curso":
            mensagem = {
                "liberar": "Todo o conteúdo do curso foi liberado.",
                "bloquear": "Acesso ao curso bloqueado.",
                "herdar": "Todos os ajustes do curso foram removidos.",
            }.get(acao, "Acesso do curso atualizado.")
            categoria = "aviso" if acao == "bloquear" else "sucesso"
        elif alvo == "tipo":
            rotulos = {
                "materia": "matérias",
                "modulo": "módulos",
                "conteudo": "aulas",
                "prova": "provas",
                "exercicio": "exercícios",
                "atividade": "atividades",
            }
            mensagem = _mensagem_lote_tipo(
                rotulos.get(escopo, escopo), acao
            )
            categoria = "aviso" if acao == "bloquear" else "sucesso"
        else:
            mensagem = "Acesso atualizado."
            categoria = "sucesso"
        if request.form.get("alteracoes"):
            flash(mensagem, categoria)
        else:
            flash(
                f"{mensagem} ({resultado.aplicadas} alteração(ões).)",
                categoria,
            )
    else:
        flash("Nenhuma alteração necessária.", "aviso")
    return _redirecionar_painel(aluno_id, curso_id)


# ─── Ações em lote (compatibilidade) ────────────────────────────────────────


def _executar_lote(aluno_id, curso_id, alteracoes, mensagem_sucesso,
                   mensagem_vazio="Nenhuma alteração necessária.",
                   categoria="sucesso"):
    if not aluno_id or not curso_id or not _matricula_existe(aluno_id, curso_id):
        flash("Dados inválidos.", "erro")
        return redirect(request.referrer or "/dashboard")

    resultado = acesso_service.aplicar_lote(
        aluno_id, curso_id, alteracoes, operador=_operador()
    )
    if not resultado.ok:
        for erro in resultado.erros or ["Não foi possível aplicar as alterações."]:
            flash(erro, "erro")
    elif resultado.aplicadas:
        flash(mensagem_sucesso, categoria)
    else:
        flash(mensagem_vazio, "aviso")
    return _redirecionar_painel(aluno_id, curso_id)


@liberacoes_bp.route("/liberacoes/curso/liberar", methods=["POST"])
@academico_required
def liberar_curso():
    aluno_id = _int_form("aluno_id")
    curso_id = _int_form("curso_id")
    alteracoes = _alteracoes_curso(aluno_id, curso_id, "liberar") if aluno_id and curso_id else []
    return _executar_lote(
        aluno_id, curso_id, alteracoes,
        "Todo o conteúdo do curso foi liberado.",
    )


@liberacoes_bp.route("/liberacoes/curso/bloquear", methods=["POST"])
@academico_required
def bloquear_curso():
    aluno_id = _int_form("aluno_id")
    curso_id = _int_form("curso_id")
    alteracoes = _alteracoes_curso(aluno_id, curso_id, "bloquear") if aluno_id and curso_id else []
    return _executar_lote(
        aluno_id, curso_id, alteracoes,
        "Acesso ao curso bloqueado.",
        mensagem_vazio="Não havia acesso liberado para bloquear.",
        categoria="aviso",
    )


@liberacoes_bp.route("/liberacoes/curso/herdar", methods=["POST"])
@academico_required
def herdar_curso():
    aluno_id = _int_form("aluno_id")
    curso_id = _int_form("curso_id")
    alteracoes = _alteracoes_curso(aluno_id, curso_id, "herdar") if aluno_id and curso_id else []
    return _executar_lote(
        aluno_id, curso_id, alteracoes,
        "Todos os ajustes foram removidos. O curso voltou ao padrão.",
        mensagem_vazio="Não havia ajustes para remover.",
        categoria="aviso",
    )


# ─── Toggle matéria ─────────────────────────────────────────────────────────


@liberacoes_bp.route("/liberacoes/materia", methods=["POST"])
@academico_required
def toggle_materia():
    aluno_id = _int_form("aluno_id")
    materia_id = _int_form("materia_id")
    curso_id = _int_form("curso_id")
    acao = request.form.get("acao", "liberar")

    if (
        not aluno_id or not materia_id or not curso_id
        or not _matricula_existe(aluno_id, curso_id)
    ):
        flash("Dados inválidos.", "erro")
        return redirect(request.referrer or "/dashboard")

    materia = db.session.get(Materia, materia_id)
    if not materia:
        flash("Matéria não encontrada.", "erro")
        return _redirecionar_painel(aluno_id, curso_id)

    # A matéria precisa estar vinculada ao curso via CursoMateria.
    vinculo = CursoMateria.query.filter_by(
        curso_id=curso_id, materia_id=materia_id
    ).first()
    if not vinculo:
        flash("Matéria não pertence ao curso informado.", "erro")
        return _redirecionar_painel(aluno_id, curso_id)

    alteracoes = [{
        "escopo": "materia", "id": materia_id, "acao": acao,
    }]
    verbos = {"liberar": "liberada", "bloquear": "bloqueada", "herdar": "herdada"}
    return _executar_lote(
        aluno_id, curso_id, alteracoes,
        f"Matéria '{materia.nome}' {verbos.get(acao, 'atualizada')}.",
        categoria="aviso" if acao == "bloquear" else "sucesso",
    )


@liberacoes_bp.route("/liberacoes/materia/todas", methods=["POST"])
@academico_required
def toggle_todas_materias():
    aluno_id = _int_form("aluno_id")
    curso_id = _int_form("curso_id")
    acao = request.form.get("acao", "liberar")
    alteracoes = _alteracoes_tipo(aluno_id, curso_id, "materia", acao) if aluno_id and curso_id else []
    return _executar_lote(
        aluno_id, curso_id, alteracoes,
        _mensagem_lote_tipo("matérias", acao),
        mensagem_vazio="Nenhuma matéria precisava de alteração.",
        categoria="aviso" if acao == "bloquear" else "sucesso",
    )


# ─── Toggle prova ───────────────────────────────────────────────────────────


@liberacoes_bp.route("/liberacoes/prova", methods=["POST"])
@academico_required
def toggle_prova():
    aluno_id = _int_form("aluno_id")
    prova_id = _int_form("prova_id")
    acao = request.form.get("acao", "liberar")

    prova = db.session.get(Prova, prova_id)
    if not aluno_id or not prova or not _matricula_existe(aluno_id, prova.curso_id):
        flash("Dados inválidos.", "erro")
        return redirect(request.referrer or "/dashboard")

    alteracoes = [{"escopo": "prova", "id": prova_id, "acao": acao}]
    verbos = {"liberar": "liberada", "bloquear": "bloqueada", "herdar": "herdada"}
    return _executar_lote(
        aluno_id, prova.curso_id, alteracoes,
        f"Prova '{prova.titulo}' {verbos.get(acao, 'atualizada')}.",
        categoria="aviso" if acao == "bloquear" else "sucesso",
    )


@liberacoes_bp.route("/liberacoes/prova/todas", methods=["POST"])
@academico_required
def toggle_todas_provas():
    aluno_id = _int_form("aluno_id")
    curso_id = _int_form("curso_id")
    acao = request.form.get("acao", "liberar")
    alteracoes = _alteracoes_tipo(aluno_id, curso_id, "prova", acao) if aluno_id and curso_id else []
    return _executar_lote(
        aluno_id, curso_id, alteracoes,
        _mensagem_lote_tipo("provas", acao),
        mensagem_vazio="Nenhuma prova precisava de alteração.",
        categoria="aviso" if acao == "bloquear" else "sucesso",
    )


# ─── Toggle exercício ───────────────────────────────────────────────────────


@liberacoes_bp.route("/liberacoes/exercicio", methods=["POST"])
@academico_required
def toggle_exercicio():
    aluno_id = _int_form("aluno_id")
    exercicio_id = _int_form("exercicio_id")
    curso_id = _int_form("curso_id")
    acao = request.form.get("acao", "liberar")

    exercicio = db.session.get(Exercicio, exercicio_id)
    if not exercicio:
        flash("Exercício não encontrado.", "erro")
        return redirect(request.referrer or "/dashboard")

    # O vínculo correto é CursoMateria (Materia.curso_id é legado).
    vinculos = {
        cm.curso_id
        for cm in CursoMateria.query.filter_by(
            materia_id=exercicio.materia_id
        ).all()
    }
    if curso_id not in vinculos:
        curso_id = next(iter(vinculos), 0)

    if not aluno_id or not curso_id or not _matricula_existe(aluno_id, curso_id):
        flash("Dados inválidos.", "erro")
        return redirect(request.referrer or "/dashboard")

    alteracoes = [{"escopo": "exercicio", "id": exercicio_id, "acao": acao}]
    verbos = {"liberar": "liberado", "bloquear": "bloqueado", "herdar": "herdado"}
    return _executar_lote(
        aluno_id, curso_id, alteracoes,
        f"Exercício '{exercicio.titulo}' {verbos.get(acao, 'atualizado')}.",
        categoria="aviso" if acao == "bloquear" else "sucesso",
    )


@liberacoes_bp.route("/liberacoes/exercicio/todos", methods=["POST"])
@academico_required
def toggle_todos_exercicios():
    aluno_id = _int_form("aluno_id")
    curso_id = _int_form("curso_id")
    acao = request.form.get("acao", "liberar")
    alteracoes = _alteracoes_tipo(aluno_id, curso_id, "exercicio", acao) if aluno_id and curso_id else []
    return _executar_lote(
        aluno_id, curso_id, alteracoes,
        _mensagem_lote_tipo("exercícios", acao),
        mensagem_vazio="Nenhum exercício precisava de alteração.",
        categoria="aviso" if acao == "bloquear" else "sucesso",
    )


# ─── Toggle atividade ───────────────────────────────────────────────────────


@liberacoes_bp.route("/liberacoes/atividade", methods=["POST"])
@academico_required
def toggle_atividade():
    aluno_id = _int_form("aluno_id")
    atividade_id = _int_form("atividade_id")
    acao = request.form.get("acao", "liberar")

    atividade = db.session.get(Atividade, atividade_id)
    if (
        not aluno_id or not atividade
        or not _matricula_existe(aluno_id, atividade.curso_id)
    ):
        flash("Dados inválidos.", "erro")
        return redirect(request.referrer or "/dashboard")

    alteracoes = [{"escopo": "atividade", "id": atividade_id, "acao": acao}]
    verbos = {"liberar": "liberada", "bloquear": "bloqueada", "herdar": "herdada"}
    return _executar_lote(
        aluno_id, atividade.curso_id, alteracoes,
        f"Atividade '{atividade.titulo}' {verbos.get(acao, 'atualizada')}.",
        categoria="aviso" if acao == "bloquear" else "sucesso",
    )


@liberacoes_bp.route("/liberacoes/atividade/todas", methods=["POST"])
@academico_required
def toggle_todas_atividades():
    aluno_id = _int_form("aluno_id")
    curso_id = _int_form("curso_id")
    acao = request.form.get("acao", "liberar")
    alteracoes = _alteracoes_tipo(aluno_id, curso_id, "atividade", acao) if aluno_id and curso_id else []
    return _executar_lote(
        aluno_id, curso_id, alteracoes,
        _mensagem_lote_tipo("atividades", acao),
        mensagem_vazio="Nenhuma atividade precisava de alteração.",
        categoria="aviso" if acao == "bloquear" else "sucesso",
    )


# ─── Tentativas extras ──────────────────────────────────────────────────────


@liberacoes_bp.route("/liberacoes/extra_tentativas", methods=["POST"])
@academico_required
def salvar_extra_tentativas():
    aluno_id = _int_form("aluno_id")
    item_id = _int_form("item_id")
    curso_id = _int_form("curso_id")
    tipo = (request.form.get("tipo") or "").strip().lower()
    valor = _int_form("valor", -1)

    if not aluno_id or not item_id or tipo not in acesso_service.TIPOS_AVALIACAO:
        flash("Dados inválidos.", "erro")
        return redirect(request.referrer or "/dashboard")

    if tipo == "prova":
        item = db.session.get(Prova, item_id)
        curso_item = item.curso_id if item else 0
    elif tipo == "exercicio":
        item = db.session.get(Exercicio, item_id)
        vinculos = {
            cm.curso_id
            for cm in CursoMateria.query.filter_by(
                materia_id=item.materia_id
            ).all()
        } if item else set()
        if curso_id in vinculos:
            curso_item = curso_id
        else:
            curso_item = next(iter(vinculos), 0)
    else:
        item = db.session.get(Atividade, item_id)
        curso_item = item.curso_id if item else 0

    if not item or not curso_item or not _matricula_existe(aluno_id, curso_item):
        flash("Item não encontrado para este aluno.", "erro")
        return _redirecionar_painel(aluno_id, curso_id or curso_item)

    registro = acesso_service.definir_extra_tentativas(
        aluno_id, tipo, item_id, valor, operador=_operador(),
        curso_id=curso_item,
    )
    if registro is None:
        flash("Libere o item antes de conceder tentativas extras.", "erro")
    else:
        flash(
            f"Tentativas extras de '{getattr(item, 'titulo', 'item')}' "
            f"atualizadas para {registro.extra_tentativas}.",
            "sucesso",
        )
    return _redirecionar_painel(aluno_id, curso_id or curso_item)
