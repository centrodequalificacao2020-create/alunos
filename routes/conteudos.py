import os

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)

from db import db
from models import Conteudo
from security import login_required
from services import conteudos_service
from services.file_service import proxy_remote_file, serve_local_file

conteudos_bp = Blueprint("conteudos", __name__)


def _filtros() -> dict:
    filtros = {
        "q": (request.args.get("q") or "").strip() or None,
        "curso_id": request.args.get("curso_id", type=int),
        "materia_id": request.args.get("materia_id", type=int),
        "modulo_id": request.args.get("modulo_id", type=int),
    }
    filtros["ativo"] = any(
        filtros[chave]
        for chave in ("q", "curso_id", "materia_id", "modulo_id")
    )
    return filtros


def _destino(curso_id=None, materia_id=None) -> str:
    """Mantém o contexto do curso/matéria depois de salvar ou excluir."""
    parametros = {}
    if curso_id:
        parametros["curso_id"] = curso_id
    if materia_id:
        parametros["materia_id"] = materia_id
    return url_for("conteudos.conteudos", **parametros)


@conteudos_bp.route("/conteudos")
@login_required
def conteudos():
    filtros = _filtros()
    catalogo = conteudos_service.listar_catalogo(
        q=filtros["q"],
        curso_id=filtros["curso_id"],
        materia_id=filtros["materia_id"],
        modulo_id=filtros["modulo_id"],
    )
    opcoes = conteudos_service.opcoes_formulario()
    return render_template(
        "conteudos.html",
        filtros=filtros,
        **catalogo,
        **opcoes,
    )


@conteudos_bp.route("/conteudos", methods=["POST"])
@login_required
def criar_conteudo():
    try:
        conteudo = conteudos_service.criar_conteudo(
            request.form, request.files.get("arquivo")
        )
    except ValueError as erro:
        flash(str(erro), "erro")
        return redirect(
            _destino(
                request.form.get("curso_id", type=int),
                request.form.get("materia_id", type=int),
            )
        )
    except RuntimeError as erro:
        flash(f"Erro ao enviar arquivo: {erro}", "erro")
        return redirect(
            _destino(
                request.form.get("curso_id", type=int),
                request.form.get("materia_id", type=int),
            )
        )

    flash("Conteúdo salvo.", "sucesso")
    curso_id = conteudo.materia.curso_id if conteudo.materia else None
    return redirect(_destino(curso_id, conteudo.materia_id))


@conteudos_bp.route("/conteudos/editar/<int:id>", methods=["POST"])
@login_required
def editar_conteudo(id):
    conteudo = db.get_or_404(Conteudo, id)
    try:
        conteudos_service.atualizar_conteudo(
            conteudo, request.form, request.files.get("arquivo")
        )
    except ValueError as erro:
        flash(str(erro), "erro")
        return redirect(
            _destino(
                conteudo.materia.curso_id if conteudo.materia else None,
                conteudo.materia_id,
            )
        )
    except RuntimeError as erro:
        flash(f"Erro ao enviar arquivo: {erro}", "erro")
        return redirect(
            _destino(
                conteudo.materia.curso_id if conteudo.materia else None,
                conteudo.materia_id,
            )
        )

    flash("Conteúdo atualizado.", "sucesso")
    return redirect(
        _destino(
            conteudo.materia.curso_id if conteudo.materia else None,
            conteudo.materia_id,
        )
    )


@conteudos_bp.route("/conteudos/excluir/<int:id>", methods=["POST"])
@login_required
def excluir_conteudo(id):
    conteudo = db.get_or_404(Conteudo, id)
    curso_id = conteudo.materia.curso_id if conteudo.materia else None
    materia_id = conteudo.materia_id

    conteudos_service.excluir_conteudo(conteudo)

    flash("Conteúdo excluído.", "sucesso")
    return redirect(_destino(curso_id, materia_id))


@conteudos_bp.route("/conteudos/<int:id>/arquivo")
@login_required
def arquivo_conteudo(id):
    """Serve o arquivo da aula para o admin pré-visualizar inline.

    A rota do portal (``/aluno/arquivo/<id>``) exige sessão de aluno e
    valida matrícula; por isso o admin precisa de uma rota própria.
    """
    conteudo = db.get_or_404(Conteudo, id)
    if not conteudo.arquivo:
        abort(404)

    arquivo = conteudo.arquivo.strip()

    if arquivo.startswith(("http://", "https://")):
        try:
            return proxy_remote_file(arquivo)
        except Exception as erro:
            current_app.logger.error(
                "[conteudos] Falha ao servir conteúdo %s (%s): %s",
                id,
                arquivo,
                erro,
                exc_info=True,
            )
            abort(502)

    base_dir = current_app.root_path
    caminho = arquivo.lstrip("/")
    candidatos = [
        os.path.join(base_dir, caminho),
        os.path.join(base_dir, "static", "uploads", os.path.basename(caminho)),
        os.path.join(base_dir, "uploads", os.path.basename(caminho)),
    ]
    try:
        return serve_local_file(candidatos)
    except FileNotFoundError:
        abort(404)
