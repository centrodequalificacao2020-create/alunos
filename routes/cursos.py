from flask import Blueprint, render_template, request, redirect, flash, jsonify
from db import db
from models import Curso, Matricula, Aluno
from security import login_required, admin_required, academico_required
from sqlalchemy import distinct

cursos_bp = Blueprint("cursos", __name__)


def _calcular_total(valor_mensal, parcelas, valor_matricula):
    return round(
        float(valor_matricula or 0) + float(valor_mensal or 0) * int(parcelas or 1), 2
    )


def _politica_acesso(valor):
    """Normaliza a política padrão do curso (Sprint 3)."""
    valor = (valor or "manual").strip().lower()
    return valor if valor in {"manual", "aberta"} else "manual"


@cursos_bp.route("/cursos")
@login_required
def listar_cursos():
    cursos = Curso.query.order_by(Curso.nome).all()
    # lista de tipos que realmente têm cursos cadastrados
    tipos = [
        r[0] for r in
        db.session.query(distinct(Curso.tipo))
        .filter(Curso.tipo != None, Curso.tipo != "")
        .order_by(Curso.tipo).all()
    ]
    return render_template("cursos.html", cursos=cursos, tipos=tipos)


@cursos_bp.route("/salvar_curso", methods=["POST"])
@academico_required
def salvar_curso():
    f = request.form
    valor_mensal    = float(f.get("valor_mensal")    or 0)
    valor_matricula = float(f.get("valor_matricula") or 0)
    parcelas        = int(f.get("parcelas")          or 1)
    curso = Curso(
        nome            = f["nome"],
        valor_mensal    = valor_mensal,
        valor_matricula = valor_matricula,
        parcelas        = parcelas,
        valor_total     = _calcular_total(valor_mensal, parcelas, valor_matricula),
        tipo            = f.get("tipo", ""),
        politica_acesso = _politica_acesso(f.get("politica_acesso")),
    )
    db.session.add(curso)
    db.session.commit()
    flash("Curso salvo com sucesso.", "sucesso")
    return redirect("/cursos")


@cursos_bp.route("/editar_curso/<int:id>", methods=["GET", "POST"])
@academico_required
def editar_curso(id):
    curso = Curso.query.get_or_404(id)
    if request.method == "POST":
        f = request.form
        curso.nome            = f["nome"]
        curso.valor_mensal    = float(f.get("valor_mensal")    or 0)
        curso.valor_matricula = float(f.get("valor_matricula") or 0)
        curso.parcelas        = int(f.get("parcelas")          or 1)
        curso.tipo            = f.get("tipo", curso.tipo or "")
        curso.politica_acesso = _politica_acesso(
            f.get("politica_acesso", curso.politica_acesso)
        )
        curso.valor_total     = _calcular_total(
            curso.valor_mensal, curso.parcelas, curso.valor_matricula
        )
        db.session.commit()
        flash("Curso atualizado.", "sucesso")
        return redirect("/cursos")
    return render_template("editar_curso.html", curso=curso)


@cursos_bp.route("/excluir_curso/<int:id>", methods=["POST"])
@admin_required
def excluir_curso(id):
    curso = Curso.query.get_or_404(id)
    db.session.delete(curso)
    db.session.commit()
    flash("Curso excluído.", "sucesso")
    return redirect("/cursos")


# ── API JSON ─────────────────────────────────────────────────────

@cursos_bp.route("/cursos/<int:curso_id>/alunos")
@login_required
def alunos_por_curso(curso_id):
    """Retorna JSON com alunos de um curso, separados em ativos e demais.

    A separação usa o status do ALUNO (Aluno.status == 'Ativo'), não o
    status da matrícula. Inclui contagem de alunos ativos.
    """
    rows = (
        db.session.query(Aluno, Matricula.status)
        .join(Matricula, Matricula.aluno_id == Aluno.id)
        .filter(Matricula.curso_id == curso_id)
        .order_by(Aluno.nome)
        .all()
    )
    ativos, outros = [], []
    for a, m_status in rows:
        item = {
            "id": a.id,
            "nome": a.nome,
            "status_aluno": a.status or "—",
            "status_matricula": m_status or "—",
        }
        if (a.status or "").strip().lower() == "ativo":
            ativos.append(item)
        else:
            outros.append(item)

    return jsonify({
        "total":       len(rows),
        "total_ativos": len(ativos),
        "total_outros": len(outros),
        "ativos":      ativos,
        "outros":      outros,
    })


@cursos_bp.route("/cursos/tipo/<path:tipo>/alunos")
@login_required
def alunos_por_tipo(tipo):
    """Retorna JSON agrupado por curso para um tipo de curso."""
    cursos_do_tipo = Curso.query.filter_by(tipo=tipo).order_by(Curso.nome).all()
    resultado = []
    for curso in cursos_do_tipo:
        rows = (
            db.session.query(Aluno, Matricula.status)
            .join(Matricula, Matricula.aluno_id == Aluno.id)
            .filter(Matricula.curso_id == curso.id)
            .order_by(Aluno.nome)
            .all()
        )
        resultado.append({
            "curso_id":   curso.id,
            "curso_nome": curso.nome,
            "total":      len(rows),
            "alunos": [
                {
                    "id": a.id,
                    "nome": a.nome,
                    "status_aluno": a.status or "—",
                    "status_matricula": m_status or "—",
                }
                for a, m_status in rows
            ],
        })
    return jsonify(resultado)
