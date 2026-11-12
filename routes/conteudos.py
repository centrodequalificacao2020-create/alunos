import os
import unicodedata
from flask import Blueprint, render_template, request, redirect, flash, current_app
from db import db
from models import Conteudo, Materia, CursoMateria, Curso, Modulo, ProgressoAula
from security import login_required, extensao_permitida


conteudos_bp = Blueprint("conteudos", __name__)


def _chave_modulo(nome):
    texto = unicodedata.normalize("NFKD", (nome or "").strip())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return texto.casefold()


def _resolver_modulo(materia_id, nome, criar=True):
    """Resolve/cria o ``Modulo`` a partir do nome digitado no formulário.

    O texto ``Conteudo.modulo`` continua sendo gravado em paralelo para
    compatibilidade com telas antigas, mas ``modulo_id`` é a fonte da
    verdade a partir do Sprint 3.
    """
    nome = (nome or "").strip()
    if not nome or not materia_id:
        return None
    try:
        materia_id = int(materia_id)
    except (TypeError, ValueError):
        return None
    chave = _chave_modulo(nome)
    modulo = next(
        (
            registro for registro in Modulo.query.filter_by(
                materia_id=materia_id
            ).all()
            if _chave_modulo(registro.nome) == chave
        ),
        None,
    )
    if modulo is None and criar:
        ultima = db.session.query(
            db.func.max(Modulo.ordem)
        ).filter_by(materia_id=materia_id).scalar()
        modulo = Modulo(
            materia_id=materia_id, nome=nome,
            ordem=(int(ultima) + 1) if ultima is not None else 1,
        )
        db.session.add(modulo)
        db.session.flush()
    return modulo


@conteudos_bp.route("/conteudos", methods=["GET", "POST"])
@login_required
def conteudos():
    cursos   = Curso.query.order_by(Curso.nome).all()
    materias = Materia.query.order_by(Materia.nome).all()
    lista    = (Conteudo.query
                .outerjoin(Materia, Conteudo.materia_id == Materia.id)
                .order_by(Materia.nome, Conteudo.id)
                .all())

    if request.method == "POST":
        titulo     = request.form.get("titulo")
        materia_id = request.form.get("materia_id")
        modulo     = request.form.get("modulo")
        video      = request.form.get("video", "").strip() or None
        arquivo    = request.files.get("arquivo")
        caminho_db = None
        public_id  = None

        if arquivo and arquivo.filename:
            if not extensao_permitida(arquivo.filename):
                flash("Tipo de arquivo não permitido.", "erro")
                return redirect("/conteudos")
            from services.storage_service import upload_arquivo
            try:
                resultado  = upload_arquivo(arquivo, pasta="conteudos")
                caminho_db = resultado["url"]
                public_id  = resultado["public_id"]
            except RuntimeError as e:
                flash(f"Erro ao enviar arquivo: {e}", "erro")
                return redirect("/conteudos")

        modulo_obj = _resolver_modulo(materia_id, modulo)
        c = Conteudo(
            titulo            = titulo,
            materia_id        = materia_id,
            modulo            = modulo or None,
            modulo_id         = modulo_obj.id if modulo_obj else None,
            arquivo           = caminho_db,
            arquivo_public_id = public_id,
            video             = video,
        )
        db.session.add(c)
        db.session.commit()
        flash("Conteúdo salvo.", "sucesso")
        return redirect("/conteudos")

    materias_json = [{"id": m.id, "nome": m.nome, "curso_id": m.curso_id} for m in materias]

    # --- Agrupa conteúdos por matéria (evita duplicação de accordions) ---
    grupos = []
    for c in lista:
        nome_mat   = c.materia.nome if c.materia else "Sem matéria"
        nome_curso = c.materia.curso.nome if (c.materia and c.materia.curso) else None
        materia_id = c.materia_id
        # usa (materia_id ou nome) como chave para diferenciar matérias com mesmo nome
        chave = materia_id if materia_id else nome_mat

        if grupos and grupos[-1]["chave"] == chave:
            grupos[-1]["conteudos"].append(c)
        else:
            grupos.append({
                "chave":        chave,
                "materia_nome": nome_mat,
                "curso_nome":   nome_curso,
                "conteudos":    [c],
            })

    return render_template("conteudos.html", cursos=cursos, materias=materias,
                           materias_json=materias_json, grupos=grupos)


@conteudos_bp.route("/conteudos/excluir/<int:id>", methods=["POST"])
@login_required
def excluir_conteudo(id):
    from services import acesso_service
    c = Conteudo.query.get_or_404(id)
    acesso_service.remover_liberacoes_item("conteudo", id)

    ProgressoAula.query.filter_by(conteudo_id=id).delete()

    if c.arquivo:
        if c.arquivo_public_id:
            from services.storage_service import deletar_arquivo
            deletar_arquivo(c.arquivo_public_id)
        elif not (c.arquivo.startswith("http://") or c.arquivo.startswith("https://")):
            # arquivo local legado
            caminho_abs = os.path.join(current_app.root_path, c.arquivo)
            if os.path.isfile(caminho_abs):
                os.remove(caminho_abs)

    db.session.delete(c)
    db.session.commit()
    flash("Conteúdo excluído.", "sucesso")
    return redirect("/conteudos")


@conteudos_bp.route("/conteudos/editar/<int:id>", methods=["POST"])
@login_required
def editar_conteudo(id):
    c      = Conteudo.query.get_or_404(id)
    f      = request.form
    titulo = f.get("titulo", "").strip()
    modulo = f.get("modulo", "").strip()
    video  = f.get("video",  "").strip()

    if titulo:
        c.titulo = titulo
    modulo_obj = _resolver_modulo(c.materia_id, modulo)
    c.modulo = modulo or None
    c.modulo_id = modulo_obj.id if modulo_obj else None
    c.video  = video  or None

    arquivo = request.files.get("arquivo")
    if arquivo and arquivo.filename:
        if not extensao_permitida(arquivo.filename):
            flash("Tipo de arquivo não permitido.", "erro")
            return redirect("/conteudos")
        from services.storage_service import upload_arquivo, deletar_arquivo
        # remove arquivo anterior do Cloudinary se houver public_id
        if c.arquivo_public_id:
            deletar_arquivo(c.arquivo_public_id)
        try:
            resultado         = upload_arquivo(arquivo, pasta="conteudos")
            c.arquivo         = resultado["url"]
            c.arquivo_public_id = resultado["public_id"]
        except RuntimeError as e:
            flash(f"Erro ao enviar arquivo: {e}", "erro")
            return redirect("/conteudos")

    db.session.commit()
    flash("Conteúdo atualizado.", "sucesso")
    return redirect("/conteudos")
