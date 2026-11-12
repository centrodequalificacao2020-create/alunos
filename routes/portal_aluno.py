import os
import hashlib
from collections import OrderedDict
from datetime import date, datetime
from flask import Blueprint, render_template, request, redirect, session, flash, abort, Response, current_app, send_file, jsonify
from models import (
    Aluno, Mensalidade, Frequencia, Conteudo, Materia, Matricula,
    ProgressoAula, CursoMateria, Nota, Curso, LoginHistoricoAluno,
    ContratoAceite
)
from security import verificar_senha, aluno_login_required, hash_senha
from db import db
from app import limiter
from flask_wtf.csrf import generate_csrf
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import joinedload
from services.pdf_service import gerar_declaracao_matricula
from services.notas_service import calcular_nota_escala
from services.file_service import serve_local_file, proxy_remote_file
from services import acesso_service

portal_aluno_bp = Blueprint("portal_aluno", __name__)

_STATUS_BLOQUEADOS = {"Trancado", "Cancelado", "Finalizado"}

# MIME types permitidos para anexos de atividade
_MIME_PERMITIDOS = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
}

# Versao atual do contrato — altere ao publicar um novo texto
_VERSAO_CONTRATO = "v1.0"


def _calcular_nota(total_pontos, pontos_max):
    """Nota na escala 0-10. Delega para o serviço centralizado.

    Mantida como wrapper local para retrocompatibilidade com rotas
    internas que ainda chamam _calcular_nota diretamente.

    Como calcular_nota_escala usa ``is None`` / ``<= 0.0``, uma nota
    zero legítima (total_pontos == 0 com pontos_max > 0) retorna 0.0,
    e NÃO é confundida com "não avaliado".
    """
    return calcular_nota_escala(total_pontos, pontos_max)


def _matriculas_ativas(aluno_id):
    return (
        Matricula.query
        .filter(
            Matricula.aluno_id == aluno_id,
            db.func.upper(Matricula.status) == "ATIVA"
        )
        .order_by(Matricula.id.desc())
        .all()
    )


def _matricula_ativa(aluno_id):
    return (
        Matricula.query
        .filter(
            Matricula.aluno_id == aluno_id,
            db.func.upper(Matricula.status) == "ATIVA"
        )
        .order_by(Matricula.id.desc())
        .first()
    )


def _curso_tem_acesso(aluno_id, curso_id):
    # O curso é acessível quando qualquer recurso efetivo está liberado.
    # A regra de herança fica centralizada no acesso_service.
    from services.acesso_service import curso_tem_acesso
    return curso_tem_acesso(aluno_id, curso_id)


def _aluno_pode_acessar_conteudo(aluno_id, conteudo):
    """Autoriza uma aula pela camada única de acesso (herança incluída)."""
    from services.acesso_service import pode_acessar_conteudo
    return pode_acessar_conteudo(aluno_id, conteudo.id)


def _parse_vencimento(vencimento):
    if not vencimento:
        return None
    if isinstance(vencimento, date):
        return vencimento
    try:
        return date.fromisoformat(str(vencimento)[:10])
    except (ValueError, TypeError):
        return None


def _contar_atrasadas(mensalidades):
    hoje = date.today()
    count = 0
    for m in mensalidades:
        if m.status in ("Pago", "Cancelado"):
            continue
        venc = _parse_vencimento(m.vencimento)
        if venc and venc < hoje:
            count += 1
    return count


def _somar_valor_atrasado(mensalidades):
    hoje = date.today()
    total = 0
    for m in mensalidades:
        if m.status in ("Pago", "Cancelado"):
            continue
        venc = _parse_vencimento(m.vencimento)
        if venc and venc < hoje:
            total += float(m.valor or 0)
    return total


def _registrar_login(aluno_id):
    try:
        ip = request.headers.get("X-Forwarded-For", request.remote_addr or "")
        if ip and "," in ip:
            ip = ip.split(",")[0].strip()
        ua = (request.headers.get("User-Agent") or "")[:300]
        db.session.add(LoginHistoricoAluno(
            aluno_id=aluno_id,
            login_em=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ip=ip, user_agent=ua
        ))
        db.session.commit()
    except OperationalError:
        db.session.rollback()
    except Exception as e:
        current_app.logger.error(
            f"[_registrar_login] Erro ao registrar login do aluno_id={aluno_id}: {e}",
            exc_info=True
        )
        db.session.rollback()


def _buscar_aluno_por_login(identificador: str):
    import re
    ident = identificador.strip()
    if not ident:
        return None
    if "@" in ident:
        return Aluno.query.filter(db.func.lower(Aluno.email) == ident.lower()).first()

    aluno = Aluno.query.filter_by(cpf=ident).first()
    if aluno:
        return aluno

    cpf_limpo = re.sub(r"\D", "", ident)
    if not cpf_limpo:
        return None
    sufixo = cpf_limpo[-4:]
    candidatos = Aluno.query.filter(Aluno.cpf.like(f"%{sufixo}")).all()
    for a in candidatos:
        if re.sub(r"\D", "", a.cpf or "") == cpf_limpo:
            return a
    return None


def _cursos_disponiveis(aluno_id):
    """Retorna lista de dicts {curso, matricula} com matriculas ativas, sem duplicar curso."""
    matriculas = _matriculas_ativas(aluno_id)
    resultado  = []
    ids_vistos = set()
    for mat in matriculas:
        if mat.curso_id not in ids_vistos:
            ids_vistos.add(mat.curso_id)
            curso = db.session.get(Curso, mat.curso_id)
            if curso:
                resultado.append({"curso": curso, "matricula": mat})
    return resultado


def verificar_contrato(aluno):
    """Redireciona para /aluno/contrato se o aluno ainda nao assinou E
    foi cadastrado apos a implantacao do sistema de contratos.

    Alunos cadastrados antes da implantacao (contrato_assinado IS NULL/False
    mas sem nenhum reset explicitamente solicitado pela secretaria via
    POST /admin/alunos/<id>/contrato/reset) NAO sao redirecionados.

    A secretaria pode forcar a assinatura de qualquer aluno pelo botao
    'Forcar assinatura' na ficha, que seta contrato_assinado = False.
    Apenas nesse caso (campo explicitamente False, nao NULL) o redirect
    e ativado para alunos pre-existentes.

    Retorna um Response de redirect ou None.
    """
    # NULL = aluno antigo que nunca interagiu com o sistema de contratos.
    # False (booleano ou 0) = secretaria solicitou nova assinatura.
    if aluno.contrato_assinado is False:
        return redirect("/aluno/contrato")
    return None


def _hash_contrato(versao: str) -> str:
    """Calcula o SHA-256 do arquivo de template do contrato.

    Tenta ler o arquivo HTML do contrato em disco para produzir um hash
    deterministico do conteudo exato exibido ao aluno. Se o arquivo nao
    for encontrado (ambiente de testes, path alternativo etc.) usa o
    hash da string de versao como fallback seguro.
    """
    try:
        template_path = os.path.join(
            current_app.root_path, "templates", "aluno", "contrato.html"
        )
        with open(template_path, "rb") as fh:
            conteudo = fh.read()
        return hashlib.sha256(conteudo).hexdigest()
    except Exception:
        return hashlib.sha256(versao.encode()).hexdigest()


# --- LOGIN / LOGOUT -----------------------------------------------------------

@portal_aluno_bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute")
def login_aluno():
    if request.method == "POST":
        identificador = request.form.get("cpf", "").strip()
        senha         = request.form.get("senha", "")
        aluno = _buscar_aluno_por_login(identificador)
        if not aluno:
            flash("Usuário não encontrado. Verifique o CPF ou e-mail digitado.", "erro")
            return redirect("/aluno/login")
        if not aluno.senha:
            flash("Sua senha ainda não foi definida. Entre em contato com a secretaria.", "erro")
            return redirect("/aluno/login")
        if not verificar_senha(senha, aluno.senha):
            flash("Senha incorreta. Tente novamente.", "erro")
            return redirect("/aluno/login")
        if aluno.status in _STATUS_BLOQUEADOS:
            flash(
                f"Acesso bloqueado. Sua situação atual é '{aluno.status}'. "
                "Entre em contato com a secretaria.",
                "erro"
            )
            return redirect("/aluno/login")
        session.clear()
        session.permanent = True
        session["aluno_id"] = aluno.id
        session["perfil"]   = "aluno"
        _registrar_login(aluno.id)
        return redirect("/aluno/dashboard")
    return render_template("aluno/login.html")


@portal_aluno_bp.route("/logout")
def logout_aluno():
    session.clear()
    return redirect("/aluno/login")


@portal_aluno_bp.route("/csrf-token")
@aluno_login_required
def csrf_token_atual():
    """Retorna o token CSRF válido para a sessão atual.

    Usado pelo front (base.html) como heartbeat em páginas longas
    (provas/exercícios/atividades): o request renova o cookie de sessão
    (SESSION_REFRESH_EACH_REQUEST) e o token é atualizado na meta e nos
    campos hidden, evitando CSRFError no envio após longa inatividade.
    """
    return jsonify({"csrf_token": generate_csrf()})


# --- CONTRATO -----------------------------------------------------------------

@portal_aluno_bp.route("/contrato", methods=["GET"])
@aluno_login_required
def contrato_aluno():
    aluno = db.get_or_404(Aluno, session["aluno_id"])
    if aluno.contrato_assinado:
        return redirect("/aluno/dashboard")
    return render_template("aluno/contrato.html", aluno=aluno)


@portal_aluno_bp.route("/contrato/assinar", methods=["POST"])
@aluno_login_required
def assinar_contrato():
    aluno = db.get_or_404(Aluno, session["aluno_id"])
    if aluno.contrato_assinado:
        return redirect("/aluno/dashboard")
    aceite = request.form.get("aceite")
    if aceite != "on":
        flash("Você precisa marcar o checkbox para aceitar o contrato.", "erro")
        return redirect("/aluno/contrato")

    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Captura IP real mesmo atras de proxy
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "")
    if ip and "," in ip:
        ip = ip.split(",")[0].strip()
    ip = (ip or "")[:45]

    ua = (request.headers.get("User-Agent") or "")[:500]

    # Grava log imutavel de auditoria
    db.session.add(ContratoAceite(
        aluno_id      = aluno.id,
        versao        = _VERSAO_CONTRATO,
        hash_contrato = _hash_contrato(_VERSAO_CONTRATO),
        aceito_em     = agora,
        ip            = ip,
        user_agent    = ua,
    ))

    aluno.contrato_assinado    = True
    aluno.contrato_assinado_em = agora
    db.session.commit()
    flash("Contrato aceito com sucesso! Bem-vindo ao portal.", "sucesso")
    return redirect("/aluno/dashboard")


@portal_aluno_bp.route("/contrato/historico", methods=["GET"])
@aluno_login_required
def historico_contrato():
    """Retorna o historico de aceites do contrato do aluno logado (JSON)."""
    aluno_id = session["aluno_id"]
    aceites  = (
        ContratoAceite.query
        .filter_by(aluno_id=aluno_id)
        .order_by(ContratoAceite.aceito_em.desc())
        .all()
    )
    return jsonify({
        "aluno_id": aluno_id,
        "aceites": [
            {
                "id":            a.id,
                "versao":        a.versao,
                "hash_contrato": a.hash_contrato,
                "aceito_em":     a.aceito_em,
                "ip":            a.ip,
            }
            for a in aceites
        ],
    })


# --- DASHBOARD ----------------------------------------------------------------

@portal_aluno_bp.route("/dashboard")
@aluno_login_required
def dashboard_aluno():
    aluno = db.get_or_404(Aluno, session["aluno_id"])
    redir = verificar_contrato(aluno)
    if redir:
        return redir

    matricula    = _matricula_ativa(aluno.id)
    mensalidades = Mensalidade.query.filter_by(aluno_id=aluno.id).order_by(Mensalidade.vencimento).all()
    atrasadas    = _contar_atrasadas(mensalidades)
    val_pend     = sum(m.valor for m in mensalidades if m.status != "Pago")

    ultimo_login = None
    try:
        logins = (
            LoginHistoricoAluno.query
            .filter_by(aluno_id=aluno.id)
            .order_by(LoginHistoricoAluno.login_em.desc())
            .limit(2).all()
        )
        ultimo_login = logins[1] if len(logins) >= 2 else (logins[0] if logins else None)
    except Exception as e:
        current_app.logger.error(
            f"[dashboard_aluno] Erro ao buscar histórico de login aluno_id={aluno.id}: {e}",
            exc_info=True
        )

    return render_template("aluno/dashboard.html", aluno=aluno,
        matricula=matricula, atrasadas=atrasadas, valor_pendente=val_pend,
        ultimo_login=ultimo_login)


# --- FINANCEIRO ---------------------------------------------------------------

@portal_aluno_bp.route("/financeiro")
@aluno_login_required
def financeiro_aluno():
    aluno = db.get_or_404(Aluno, session["aluno_id"])
    redir = verificar_contrato(aluno)
    if redir:
        return redir

    cursos_disponiveis = _cursos_disponiveis(aluno.id)

    curso_id_param = request.args.get("curso_id", type=int)

    if not curso_id_param:
        if len(cursos_disponiveis) == 1:
            curso_id_param = cursos_disponiveis[0]["curso"].id
        else:
            todas = Mensalidade.query.filter_by(aluno_id=aluno.id).all()
            atrasadas_total = _contar_atrasadas(todas)
            return render_template(
                "aluno/financeiro.html",
                aluno=aluno,
                cursos_disponiveis=cursos_disponiveis,
                atrasadas_total=atrasadas_total,
                modo="selecao",
            )

    matricula = Matricula.query.filter(
        Matricula.aluno_id == aluno.id,
        Matricula.curso_id == curso_id_param,
        db.func.upper(Matricula.status) == "ATIVA",
    ).first()

    if not matricula:
        flash("Curso não encontrado ou sem matrícula ativa.", "erro")
        return redirect("/aluno/financeiro")

    curso = db.session.get(Curso, curso_id_param)

    mensalidades = (
        Mensalidade.query
        .filter_by(aluno_id=aluno.id, curso_id=curso_id_param)
        .order_by(Mensalidade.vencimento)
        .all()
    )

    if not mensalidades:
        mensalidades = (
            Mensalidade.query
            .filter(
                Mensalidade.aluno_id == aluno.id,
                Mensalidade.curso_id == None,
            )
            .order_by(Mensalidade.vencimento)
            .all()
        )

    atrasadas = _contar_atrasadas(mensalidades)
    val_pend  = _somar_valor_atrasado(mensalidades)

    return render_template(
        "aluno/financeiro.html",
        aluno=aluno,
        matricula=matricula,
        curso=curso,
        mensalidades=mensalidades,
        atrasadas=atrasadas,
        valor_pendente=val_pend,
        cursos_disponiveis=cursos_disponiveis,
        modo="financeiro",
    )


# --- FREQUENCIA ---------------------------------------------------------------

@portal_aluno_bp.route("/frequencia")
@aluno_login_required
def frequencia_aluno():
    aluno = db.get_or_404(Aluno, session["aluno_id"])
    redir = verificar_contrato(aluno)
    if redir:
        return redir

    cursos_disponiveis = _cursos_disponiveis(aluno.id)

    curso_id_param = request.args.get("curso_id", type=int)

    if not curso_id_param:
        if len(cursos_disponiveis) == 1:
            curso_id_param = cursos_disponiveis[0]["curso"].id
        else:
            return render_template(
                "aluno/frequencia.html",
                aluno=aluno,
                cursos_disponiveis=cursos_disponiveis,
                modo="selecao",
            )

    matricula = Matricula.query.filter(
        Matricula.aluno_id == aluno.id,
        Matricula.curso_id == curso_id_param,
        db.func.upper(Matricula.status) == "ATIVA",
    ).first()

    if not matricula:
        flash("Curso não encontrado ou sem matrícula ativa.", "erro")
        return redirect("/aluno/frequencia")

    curso = db.session.get(Curso, curso_id_param)
    if not curso:
        flash("Curso não encontrado.", "erro")
        return redirect("/aluno/frequencia")

    frequencias = (
        Frequencia.query
        .filter(
            Frequencia.aluno_id == aluno.id,
            Frequencia.curso_id == curso_id_param,
        )
        .order_by(Frequencia.data.desc())
        .all()
    )

    if not frequencias:
        frequencias = (
            Frequencia.query
            .filter(
                Frequencia.aluno_id == aluno.id,
                Frequencia.curso_id == None,
            )
            .order_by(Frequencia.data.desc())
            .all()
        )

    return render_template(
        "aluno/frequencia.html",
        aluno=aluno,
        matricula=matricula,
        curso=curso,
        frequencias=frequencias,
        cursos_disponiveis=cursos_disponiveis,
        modo="frequencia",
    )


# --- NOTAS --------------------------------------------------------------------

@portal_aluno_bp.route("/notas")
@aluno_login_required
def notas_aluno():
    aluno = db.get_or_404(Aluno, session["aluno_id"])
    redir = verificar_contrato(aluno)
    if redir:
        return redir

    matriculas = _matriculas_ativas(aluno.id)

    cursos_disponiveis = []
    for mat in matriculas:
        curso = db.session.get(Curso, mat.curso_id)
        if curso:
            cursos_disponiveis.append({"curso": curso, "matricula": mat})

    curso_id_param = request.args.get("curso_id", type=int)

    if not curso_id_param:
        if len(cursos_disponiveis) == 1:
            curso_id_param = cursos_disponiveis[0]["curso"].id
        else:
            return render_template(
                "aluno/notas.html",
                aluno=aluno,
                cursos_disponiveis=cursos_disponiveis,
                modo="selecao",
            )

    matricula = Matricula.query.filter(
        Matricula.aluno_id == aluno.id,
        Matricula.curso_id == curso_id_param,
        db.func.upper(Matricula.status) == "ATIVA",
    ).first()

    if not matricula:
        flash("Curso não encontrado ou sem matrícula ativa.", "erro")
        return redirect("/aluno/notas")

    curso = db.session.get(Curso, curso_id_param)

    rows = (
        db.session.query(Materia, Nota)
        .join(CursoMateria, CursoMateria.materia_id == Materia.id)
        .outerjoin(
            Nota,
            (Nota.materia_id == Materia.id) &
            (Nota.aluno_id   == aluno.id) &
            (Nota.curso_id   == curso_id_param)
        )
        .filter(CursoMateria.curso_id == curso_id_param, Materia.ativa == 1)
        .order_by(Materia.nome).all()
    )
    notas = [(nota, materia) for materia, nota in rows]
    valores = [n.nota for n, m in notas if n is not None and n.nota is not None]
    media   = round(sum(valores) / len(valores), 1) if valores else None

    provas_realizadas  = []
    melhor_por_prova   = {}
    try:
        from models import RespostaProva
        provas_realizadas = (
            RespostaProva.query
            .join(RespostaProva.prova)
            .filter(
                RespostaProva.aluno_id == aluno.id,
                RespostaProva.prova.has(curso_id=curso_id_param),
            )
            .order_by(RespostaProva.prova_id, RespostaProva.id.desc())
            .all()
        )
        for rp in provas_realizadas:
            if rp.prova_id not in melhor_por_prova:
                melhor_por_prova[rp.prova_id] = rp
    except Exception as e:
        current_app.logger.error(
            f"[notas_aluno] Erro ao carregar provas do aluno_id={aluno.id}: {e}",
            exc_info=True
        )

    exercicios_realizados = []
    melhor_por_exercicio  = {}
    try:
        from models import RespostaExercicio, Exercicio

        ids_materias_do_curso = {
            cm.materia_id
            for cm in CursoMateria.query.filter_by(curso_id=curso_id_param).all()
        }

        ids_exercicios_do_curso = set()
        if ids_materias_do_curso:
            ids_exercicios_do_curso = {
                ex.id
                for ex in Exercicio.query.filter(
                    Exercicio.materia_id.in_(ids_materias_do_curso)
                ).all()
            }

        if ids_exercicios_do_curso:
            exercicios_realizados = (
                RespostaExercicio.query
                .filter(
                    RespostaExercicio.aluno_id == aluno.id,
                    RespostaExercicio.exercicio_id.in_(ids_exercicios_do_curso),
                )
                .order_by(RespostaExercicio.exercicio_id, RespostaExercicio.id.desc())
                .all()
            )

        for re in exercicios_realizados:
            if re.exercicio_id not in melhor_por_exercicio:
                melhor_por_exercicio[re.exercicio_id] = re
    except Exception as e:
        current_app.logger.error(
            f"[notas_aluno] Erro ao carregar exercícios do aluno_id={aluno.id}: {e}",
            exc_info=True
        )

    atividades_entregues = []
    try:
        from models import EntregaAtividade, Atividade
        atividades_entregues = (
            EntregaAtividade.query
            .join(EntregaAtividade.atividade)
            .filter(
                EntregaAtividade.aluno_id == aluno.id,
                EntregaAtividade.atividade.has(curso_id=curso_id_param),
            )
            .order_by(EntregaAtividade.entregue_em.desc())
            .all()
        )
        for ea in atividades_entregues:
            atv = db.session.get(Atividade, ea.atividade_id)
            ea.atividade_titulo = atv.titulo if atv else f"Atividade #{ea.atividade_id}"
    except Exception as e:
        current_app.logger.error(
            f"[notas_aluno] Erro ao carregar atividades do aluno_id={aluno.id}: {e}",
            exc_info=True
        )

    return render_template(
        "aluno/notas.html",
        aluno=aluno,
        matricula=matricula,
        curso=curso,
        notas=notas,
        media=media,
        provas_realizadas=provas_realizadas,
        melhor_por_prova=melhor_por_prova,
        exercicios_realizados=exercicios_realizados,
        melhor_por_exercicio=melhor_por_exercicio,
        atividades_entregues=atividades_entregues,
        cursos_disponiveis=cursos_disponiveis,
        modo="notas",
    )


# --- CURSOS (lista) -----------------------------------------------------------

@portal_aluno_bp.route("/cursos")
@aluno_login_required
def cursos_aluno():
    aluno = db.get_or_404(Aluno, session["aluno_id"])
    redir = verificar_contrato(aluno)
    if redir:
        return redir

    matriculas = _matriculas_ativas(aluno.id)

    cursos_com_acesso = []
    for mat in matriculas:
        curso = db.session.get(Curso, mat.curso_id)
        if not curso:
            continue
        liberado = _curso_tem_acesso(aluno.id, curso.id)
        cursos_com_acesso.append({
            "curso":     curso,
            "matricula": mat,
            "liberado":  liberado,
        })

    return render_template("aluno/cursos.html", aluno=aluno,
                           cursos_com_acesso=cursos_com_acesso)


# --- CURSO DETALHE ------------------------------------------------------------

@portal_aluno_bp.route("/cursos/<int:curso_id>")
@aluno_login_required
def curso_detalhe(curso_id):
    aluno = db.get_or_404(Aluno, session["aluno_id"])
    redir = verificar_contrato(aluno)
    if redir:
        return redir

    matricula = Matricula.query.filter(
        Matricula.aluno_id == aluno.id,
        Matricula.curso_id == curso_id,
        db.func.upper(Matricula.status) == "ATIVA"
    ).first()
    if not matricula:
        abort(403)

    curso = db.get_or_404(Curso, curso_id)
    acesso = acesso_service.resolver_acesso(aluno.id, curso_id)
    if not acesso.tem_acesso:
        flash("O acesso ao conteúdo deste curso ainda não foi liberado. "
              "Entre em contato com a secretaria.", "aviso")
        return redirect("/aluno/cursos")

    # Uma matéria aparece no portal quando ela própria está liberada ou
    # quando algum filho (aula, módulo, prova, exercício ou atividade)
    # está acessível. Sem isso, liberar apenas um módulo deixaria a
    # matéria invisível e o aluno não veria a aula liberada.
    ids_materias_com_acesso = {
        materia.id for materia in acesso.materias_lista
        if acesso.decisao("materia", materia.id).permitido
    }
    listas_por_tipo = {
        "conteudo": acesso.conteudos_lista,
        "prova": acesso.provas_lista,
        "exercicio": acesso.exercicios_lista,
        "atividade": acesso.atividades_lista,
    }
    for tipo, mapa in (
        ("conteudo", acesso.conteudos),
        ("prova", acesso.provas),
        ("exercicio", acesso.exercicios),
        ("atividade", acesso.atividades),
    ):
        itens_por_id = {
            obj.id: obj for obj in listas_por_tipo[tipo]
        }
        for item_id, decisao in mapa.items():
            if not decisao.permitido:
                continue
            materia_id = getattr(
                itens_por_id.get(item_id), "materia_id", None
            )
            if materia_id:
                ids_materias_com_acesso.add(materia_id)

    materias_liberadas = [
        materia for materia in acesso.materias_lista
        if materia.id in ids_materias_com_acesso
    ]

    # Aulas efetivamente acessíveis. O filtro por aula permite que um
    # bloqueio explícito no futuro não vaze pela liberação da matéria.
    conteudos_permitidos = [
        conteudo for conteudo in acesso.conteudos_lista
        if acesso.decisao("conteudo", conteudo.id).permitido
    ]
    progressos = {}
    if conteudos_permitidos:
        progressos = {
            p.conteudo_id: p
            for p in ProgressoAula.query.filter(
                ProgressoAula.aluno_id == aluno.id,
                ProgressoAula.conteudo_id.in_(
                    [c.id for c in conteudos_permitidos]
                ),
            ).all()
        }

    conteudos_por_mat = {}
    for c in conteudos_permitidos:
        conteudos_por_mat.setdefault(c.materia_id, []).append(
            (c, progressos.get(c.id))
        )

    # Agrupamento visual por módulo. A partir do Sprint 3 ``modulo_id`` é a
    # fonte da verdade; aulas legadas sem vínculo caem em "Sem módulo".
    modulos_por_mat = {}
    for mat in materias_liberadas:
        modulos = OrderedDict()
        for c, prog in conteudos_por_mat.get(mat.id, []):
            modulo_obj = c.modulo_obj
            if (
                c.modulo_id
                and modulo_obj is not None
                and modulo_obj.materia_id == mat.id
            ):
                chave = ("modulo", c.modulo_id)
                nome = modulo_obj.nome
            else:
                chave = ("legacy", c.modulo or "Sem módulo")
                nome = c.modulo or "Sem módulo"
            if chave not in modulos:
                modulos[chave] = {"nome": nome, "itens": []}
            modulos[chave]["itens"].append((c, prog))
        modulos_por_mat[mat.id] = list(modulos.values())

    # Matérias sem aula não entram na aba Aulas — o aluno veria uma seção
    # vazia logo depois de o admin liberar a matéria.
    materias_com_aula = [
        m for m in materias_liberadas if conteudos_por_mat.get(m.id)
    ]

    conteudos = []
    for mat in materias_liberadas:
        for item in conteudos_por_mat.get(mat.id, []):
            conteudos.append(item)

    exercicios_por_mat = {}
    try:
        from models import RespostaExercicio

        exercicios_permitidos = [
            exercicio for exercicio in acesso.exercicios_lista
            if acesso.decisao("exercicio", exercicio.id).permitido
        ]
        ids_exercicios = [exercicio.id for exercicio in exercicios_permitidos]

        # Busca única das tentativas para evitar N+1 e obter a última por exercício
        ultima_por_ex, contagem_por_ex = {}, {}
        if ids_exercicios:
            respostas = (
                RespostaExercicio.query
                .filter(
                    RespostaExercicio.aluno_id == aluno.id,
                    RespostaExercicio.exercicio_id.in_(ids_exercicios),
                )
                .order_by(RespostaExercicio.tentativa_num.desc(), RespostaExercicio.id.desc())
                .all()
            )
            for r in respostas:
                if r.exercicio_id not in ultima_por_ex:
                    ultima_por_ex[r.exercicio_id] = r  # maior tentativa = última
                contagem_por_ex[r.exercicio_id] = contagem_por_ex.get(r.exercicio_id, 0) + 1

        for ex in exercicios_permitidos:
            decisao = acesso.decisao("exercicio", ex.id)
            usadas = contagem_por_ex.get(ex.id, 0)
            max_tent = (ex.tentativas or 1) + decisao.extra_tentativas
            exercicios_por_mat.setdefault(ex.materia_id, []).append({
                "exercicio":         ex,
                "tentativas_usadas": usadas,
                "max_tentativas":    max_tent,
                "pode_fazer":        usadas < max_tent,
                "ultima":            ultima_por_ex.get(ex.id),
            })
    except OperationalError as e:
        flash(f"Erro ao carregar exercícios: {e}. Execute a migração pendente.", "erro")

    materias_com_exercicios = [
        materia for materia in acesso.materias_lista
        if exercicios_por_mat.get(materia.id)
    ]

    provas = []
    try:
        from models import RespostaProva

        provas_permitidas = [
            prova for prova in acesso.provas_lista
            if acesso.decisao("prova", prova.id).permitido
        ]
        ids_provas = [prova.id for prova in provas_permitidas]

        # Busca única das tentativas para evitar N+1 e obter a última por prova
        ultima_por_prova, contagem_por_prova = {}, {}
        if ids_provas:
            respostas_prova = (
                RespostaProva.query
                .filter(
                    RespostaProva.aluno_id == aluno.id,
                    RespostaProva.prova_id.in_(ids_provas),
                )
                .order_by(RespostaProva.tentativa_num.desc(), RespostaProva.id.desc())
                .all()
            )
            for r in respostas_prova:
                if r.prova_id not in ultima_por_prova:
                    ultima_por_prova[r.prova_id] = r  # maior tentativa = última
                contagem_por_prova[r.prova_id] = contagem_por_prova.get(r.prova_id, 0) + 1

        for p in provas_permitidas:
            decisao = acesso.decisao("prova", p.id)
            usadas = contagem_por_prova.get(p.id, 0)
            max_tent = (p.tentativas or 1) + decisao.extra_tentativas
            provas.append({
                "prova":             p,
                "tentativas_usadas": usadas,
                "max_tentativas":    max_tent,
                "pode_fazer":        usadas < max_tent,
                "ultima":            ultima_por_prova.get(p.id),
            })
    except Exception as e:
        current_app.logger.error(
            f"[curso_detalhe] Erro ao carregar provas aluno_id={aluno.id} curso_id={curso_id}: {e}",
            exc_info=True
        )

    atividades   = []
    entregas_map = {}
    try:
        from models import (
            Atividade, EntregaAtividade, EntregaAtividadeTentativa,
        )

        atividades_permitidas = [
            atividade for atividade in acesso.atividades_lista
            if acesso.decisao("atividade", atividade.id).permitido
        ]
        ids_atividades = [atividade.id for atividade in atividades_permitidas]
        atividades = (
            Atividade.query
            .options(joinedload(Atividade.questoes))
            .filter(Atividade.id.in_(ids_atividades))
            .all()
        ) if ids_atividades else []
        entregas_map = {
            e.atividade_id: e
            for e in EntregaAtividade.query.filter_by(aluno_id=aluno.id).all()
        }
        tentativas_por_atv = {}
        if ids_atividades:
            tentativas_por_atv = {
                atividade_id: int(ultima or 0)
                for atividade_id, ultima in (
                    db.session.query(
                        EntregaAtividadeTentativa.atividade_id,
                        db.func.max(
                            EntregaAtividadeTentativa.tentativa_num
                        ),
                    )
                    .filter(
                        EntregaAtividadeTentativa.aluno_id == aluno.id,
                        EntregaAtividadeTentativa.atividade_id.in_(
                            ids_atividades
                        ),
                    )
                    .group_by(EntregaAtividadeTentativa.atividade_id)
                    .all()
                )
            }
        for atividade in atividades:
            decisao_atividade = acesso.decisao("atividade", atividade.id)
            atividade.extra_tentativas = decisao_atividade.extra_tentativas
            entrega = entregas_map.get(atividade.id)
            usadas = tentativas_por_atv.get(atividade.id, 0)
            if usadas == 0 and entrega:
                # Entrega legada anterior ao histórico.
                usadas = 1
            limite = 1 + decisao_atividade.extra_tentativas
            atividade.tentativas_usadas = usadas
            atividade.max_tentativas = limite
            atividade.pode_reenviar = bool(
                entrega
                and (entrega.status or "entregue") in ("entregue", "corrigida")
                and usadas < limite
            )
    except Exception as e:
        current_app.logger.error(
            f"[curso_detalhe] Erro ao carregar atividades para aluno_id={aluno.id} "
            f"curso_id={curso_id}: {e}",
            exc_info=True
        )
        atividades   = []
        entregas_map = {}
        flash("Erro ao carregar atividades. Tente novamente.", "error")

    return render_template(
        "aluno/curso_detalhe.html",
        aluno                = aluno,
        curso                = curso,
        materias_liberadas   = materias_liberadas,
        materias_com_aula    = materias_com_aula,
        modulos_por_mat      = modulos_por_mat,
        materias_com_exercicios = materias_com_exercicios,
        conteudos            = conteudos,
        conteudos_por_mat    = conteudos_por_mat,
        exercicios_por_mat   = exercicios_por_mat,
        provas               = provas,
        atividades           = atividades,
        entregas_map         = entregas_map,
    )


# --- REALIZAR EXERCICIO -------------------------------------------------------

@portal_aluno_bp.route("/exercicio/<int:ex_id>")
@aluno_login_required
def realizar_exercicio(ex_id):
    from models import Exercicio, RespostaExercicio
    aluno_id = session["aluno_id"]
    aluno    = db.get_or_404(Aluno, aluno_id)
    redir = verificar_contrato(aluno)
    if redir:
        return redir

    ex = db.get_or_404(Exercicio, ex_id)
    if not acesso_service.pode_realizar_avaliacao(
        aluno_id, "exercicio", ex_id
    ):
        flash("Este exercício não está liberado para você.", "erro")
        return redirect("/aluno/cursos")

    usadas   = RespostaExercicio.query.filter_by(exercicio_id=ex_id, aluno_id=aluno_id).count()
    max_tent = acesso_service.limite_tentativas(
        aluno_id, "exercicio", ex_id
    )
    if usadas >= max_tent:
        flash("Você já esgotou todas as tentativas neste exercício.", "erro")
        return redirect("/aluno/cursos")

    if not ex.questoes:
        flash("Este exercício ainda não possui questões. Aguarde.", "aviso")
        return redirect("/aluno/cursos")

    return render_template(
        "aluno/realizar_exercicio.html",
        aluno          = aluno,
        exercicio      = ex,
        usadas         = usadas,
        max_tentativas = max_tent,
        server_time    = datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    )


# --- RESPONDER EXERCICIO ------------------------------------------------------

@portal_aluno_bp.route("/exercicio/<int:ex_id>/responder", methods=["POST"])
@aluno_login_required
def responder_exercicio(ex_id):
    from models import (
        Exercicio, RespostaExercicio,
        ExercicioAlternativa, RespostaExercicioQuestao,
    )
    aluno_id = session["aluno_id"]
    aluno    = db.get_or_404(Aluno, aluno_id)
    redir = verificar_contrato(aluno)
    if redir:
        return redir

    ex = db.get_or_404(Exercicio, ex_id)
    if not acesso_service.pode_realizar_avaliacao(
        aluno_id, "exercicio", ex_id
    ):
        abort(403)

    max_tent = acesso_service.limite_tentativas(
        aluno_id, "exercicio", ex_id
    )

    # ── Proteção contra race condition em SQLite ───────────────────────
    # SQLite serializa todas as escritas. Dentro de um savepoint aninhado,
    # recontamos as tentativas E criamos o registro de resposta de forma
    # atómica. Se outro request concorrente já tiver consumido a última
    # tentativa, o re-check dentro do savepoint deteta e retorna erro.
    # ─────────────────────────────────────────────────────────────────────
    savepoint = db.session.begin_nested()
    try:
        usadas = (
            RespostaExercicio.query
            .filter_by(exercicio_id=ex_id, aluno_id=aluno_id)
            .count()
        )
        if usadas >= max_tent:
            savepoint.rollback()
            flash("Tentativas esgotadas.", "erro")
            return redirect("/aluno/cursos")

        tentativa_num  = usadas + 1
        agora          = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # ── Validação de tempo limite ──────────────────────────────────
        iniciado_em_str = request.form.get("iniciado_em", "")
        if ex.tempo_limite and iniciado_em_str:
            try:
                iniciado_dt = datetime.strptime(iniciado_em_str, "%Y-%m-%d %H:%M:%S")
                decorrido   = (datetime.now() - iniciado_dt).total_seconds()
                limite_seg  = ex.tempo_limite * 60
                if decorrido > limite_seg:
                    # Regista tentativa como expirada (sem acertos)
                    resp_expirada = RespostaExercicio(
                        aluno_id       = aluno_id,
                        exercicio_id   = ex_id,
                        tentativa_num  = tentativa_num,
                        iniciado_em    = iniciado_em_str,
                        finalizado_em  = agora,
                        total_questoes = len(ex.questoes),
                        acertos        = 0,
                        percentual     = 0.0,
                        nota_obtida    = None,
                        aprovado       = 0,
                    )
                    db.session.add(resp_expirada)
                    savepoint.commit()
                    db.session.commit()
                    flash(
                        f"Tempo limite de {ex.tempo_limite} min excedido. "
                        "Tentativa registada sem pontuação.",
                        "erro",
                    )
                    return redirect("/aluno/cursos")
            except (ValueError, TypeError):
                pass  # timestamp inválido → prossegue sem validação de tempo

        total_questoes = len(ex.questoes)

        resp = RespostaExercicio(
            aluno_id       = aluno_id,
            exercicio_id   = ex_id,
            tentativa_num  = tentativa_num,
            iniciado_em    = iniciado_em_str or agora,
            finalizado_em  = agora,
            total_questoes = total_questoes,
            acertos        = 0,
            percentual     = 0.0,
            nota_obtida    = None,
            aprovado       = None,
        )
        db.session.add(resp)
        db.session.flush()

        acertos       = 0
        total_pontos  = 0.0
        pontos_max    = 0.0

        for q in ex.questoes:
            pts_questao   = max(0.0, float(q.pontos or 0.0))
            pontos_max   += pts_questao
            alt_id_str    = request.form.get(f"questao_{q.id}")
            alt_escolhida = None
            acertou       = False
            pontos_obtidos = 0.0

            if q.tipo in ("multipla_escolha", "verdadeiro_falso"):
                correta_alt = next((a for a in q.alternativas if a.correta), None)
                if alt_id_str:
                    try:
                        alt_escolhida = db.session.get(ExercicioAlternativa, int(alt_id_str))
                    except (ValueError, TypeError):
                        alt_escolhida = None
                if alt_escolhida and correta_alt and alt_escolhida.id == correta_alt.id:
                    acertou        = True
                    acertos       += 1
                    pontos_obtidos = pts_questao
                total_pontos += pontos_obtidos

            elif q.tipo == "dissertativa":
                texto_resp = (request.form.get(f"questao_{q.id}") or "").strip()
                db.session.add(RespostaExercicioQuestao(
                    resposta_exercicio_id = resp.id,
                    questao_id            = q.id,
                    alternativa_id        = None,
                    acertou               = 0,
                    texto_resposta        = texto_resp,
                    pontos_obtidos        = None,
                    corrigida             = 0,
                ))
                continue

            db.session.add(RespostaExercicioQuestao(
                resposta_exercicio_id = resp.id,
                questao_id            = q.id,
                alternativa_id        = alt_escolhida.id if alt_escolhida else None,
                acertou               = 1 if acertou else 0,
                pontos_obtidos        = pontos_obtidos,
                corrigida             = 1,
            ))

        tem_dissertativa = any(q.tipo == "dissertativa" for q in ex.questoes)
        if tem_dissertativa:
            nota_final = None
            aprovado   = None
        else:
            nota_final = calcular_nota_escala(total_pontos, pontos_max)
            # Aprovação baseada nos pontos brutos, convertendo nota_minima (0-10)
            # para o valor mínimo de pontos exigido neste exercício.
            pontos_minimos = round((float(ex.nota_minima or 6.0) / 10.0) * pontos_max, 2)
            aprovado    = 1 if total_pontos >= pontos_minimos else 0

        # percentual de acertos objetivos (não confundir com nota na escala 0-10)
        percentual               = round((acertos / total_questoes * 100), 1) if total_questoes else 0.0
        resp.acertos             = acertos
        resp.percentual          = percentual
        resp.nota_obtida         = nota_final
        resp.aprovado            = aprovado
        resp.pontos_obtidos_total = total_pontos

        savepoint.commit()
        db.session.commit()

    except Exception:
        savepoint.rollback()
        db.session.rollback()
        flash("Erro ao processar suas respostas. Tente novamente.", "erro")
        return redirect(f"/aluno/exercicio/{ex_id}")

    return redirect(f"/aluno/exercicio/{ex_id}/resultado/{resp.id}")


# --- RESULTADO DO EXERCICIO ---------------------------------------------------

@portal_aluno_bp.route("/exercicio/<int:ex_id>/resultado/<int:resp_id>")
@aluno_login_required
def resultado_exercicio(ex_id, resp_id):
    from models import (
        Exercicio, RespostaExercicio,
        RespostaExercicioQuestao, ExercicioQuestao, ExercicioAlternativa,
    )
    aluno_id = session["aluno_id"]
    aluno    = db.get_or_404(Aluno, aluno_id)
    redir = verificar_contrato(aluno)
    if redir:
        return redir

    ex       = db.get_or_404(Exercicio, ex_id)
    resp     = db.get_or_404(RespostaExercicio, resp_id)

    if resp.aluno_id != aluno_id or resp.exercicio_id != ex_id:
        abort(403)
    if not resp.finalizado_em:
        abort(404)

    respostas = (
        db.session.query(RespostaExercicioQuestao, ExercicioQuestao)
        .join(ExercicioQuestao, ExercicioQuestao.id == RespostaExercicioQuestao.questao_id)
        .filter(RespostaExercicioQuestao.resposta_exercicio_id == resp_id)
        .order_by(ExercicioQuestao.ordem)
        .all()
    )

    gabarito = []
    for rq, q in respostas:
        correta_alt = next((a for a in q.alternativas if a.correta), None)
        escolhida   = db.session.get(ExercicioAlternativa, rq.alternativa_id) if rq.alternativa_id else None
        gabarito.append({
            "questao":  q,
            "escolhida": escolhida,
            "correta":   correta_alt,
            "acertou":   bool(rq.acertou),
        })

    return render_template(
        "aluno/resultado_exercicio.html",
        aluno     = aluno,
        exercicio = ex,
        resp      = resp,
        gabarito  = gabarito,
    )


# --- ARQUIVO DE EXERCICIO -----------------------------------------------------

@portal_aluno_bp.route("/exercicio/<int:ex_id>/arquivo")
@aluno_login_required
def arquivo_exercicio_aluno(ex_id):
    """Serve o arquivo PDF (material de apoio) de um exercício ao aluno logado.

    Validação de acesso (IDOR):
        1. O aluno precisa estar na sessão.
        2. O exercício precisa estar efetivamente acessível (herança de
           curso/matéria ou liberação explícita).
        3. A camada única de acesso já valida a matrícula ativa.

    Retorna Response com Content-Disposition: inline compatível com PDF.js.
    """
    from models import Exercicio

    aluno_id = session["aluno_id"]

    try:
        aluno = db.get_or_404(Aluno, aluno_id)
        redir = verificar_contrato(aluno)
        if redir:
            return redir

        ex = db.get_or_404(Exercicio, ex_id)

        if not acesso_service.pode_realizar_avaliacao(
            aluno_id, "exercicio", ex_id
        ):
            abort(403)

        if not ex.arquivo:
            abort(404)

        arquivo = ex.arquivo.strip()

        # ── Proxy remoto (Cloudinary / URL externa) ─────────────────────
        if arquivo.startswith("http://") or arquivo.startswith("https://"):
            try:
                return proxy_remote_file(arquivo)
            except Exception:
                abort(502)

        # ── Arquivo local ───────────────────────────────────────────────
        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        caminho = arquivo.lstrip("/")
        candidatos = [
            os.path.join(base_dir, caminho),
            os.path.join(base_dir, "static", "uploads", arquivo),
        ]
        try:
            return serve_local_file(candidatos)
        except FileNotFoundError:
            abort(404)

    except OperationalError:
        abort(404)


# --- CONTEUDO (retrocompat) ---------------------------------------------------

@portal_aluno_bp.route("/conteudo")
@aluno_login_required
def conteudo_cursos():
    return redirect("/aluno/cursos")


@portal_aluno_bp.route("/conteudo/<int:curso_id>")
@aluno_login_required
def conteudo_aluno(curso_id):
    return redirect(f"/aluno/cursos/{curso_id}")


# --- ARQUIVO ------------------------------------------------------------------

@portal_aluno_bp.route("/arquivo/<int:conteudo_id>")
@aluno_login_required
def abrir_arquivo_conteudo(conteudo_id):
    """Serve o arquivo PDF de um conteúdo (aula) ao aluno logado.

    Validação de acesso (IDOR):
        - Verifica se o aluno tem matrícula ativa vinculada ao curso/matéria
          do conteúdo via _aluno_pode_acessar_conteudo().

    Retorna Response com Content-Disposition: inline compatível com PDF.js.
    O redirect /image/upload/ → /raw/upload/ do Cloudinary é feito
    automaticamente por proxy_remote_file().
    """
    aluno_id = session["aluno_id"]

    try:
        conteudo = db.get_or_404(Conteudo, conteudo_id)

        # Verifica acesso do aluno ao conteúdo (BOLA/IDOR)
        if not _aluno_pode_acessar_conteudo(aluno_id, conteudo):
            abort(403)

        if not conteudo.arquivo:
            abort(404)

        arquivo = conteudo.arquivo.strip()

        # ── Proxy remoto (Cloudinary / URL externa) ─────────────────────
        if arquivo.startswith("http://") or arquivo.startswith("https://"):
            try:
                return proxy_remote_file(arquivo)
            except Exception as e:
                current_app.logger.error(
                    "[Cloudinary Proxy Error] Falha ao servir conteúdo "
                    "ID %s (URL: %s): %s",
                    conteudo_id, arquivo, e,
                    exc_info=True,
                )
                abort(502)

        # ── Arquivo local ───────────────────────────────────────────────
        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        caminho = arquivo.lstrip("/")
        candidatos = [
            os.path.join(base_dir, caminho),
            os.path.join(base_dir, "static", caminho.replace("static/", "", 1)),
            os.path.join(base_dir, "static", "uploads", os.path.basename(caminho)),
            os.path.join(base_dir, "uploads", os.path.basename(caminho)),
        ]
        try:
            return serve_local_file(candidatos)
        except FileNotFoundError:
            abort(404)

    except OperationalError:
        abort(404)

# --- CONCLUIR AULA ------------------------------------------------------------

@portal_aluno_bp.route("/conteudo/concluir/<int:conteudo_id>")
@aluno_login_required
def concluir_aula(conteudo_id):
    aluno_id = session["aluno_id"]
    aluno    = db.get_or_404(Aluno, aluno_id)
    redir = verificar_contrato(aluno)
    if redir:
        return redir

    curso_id = request.args.get("curso_id", type=int)

    conteudo = db.get_or_404(Conteudo, conteudo_id)

    if not acesso_service.pode_acessar_conteudo(aluno_id, conteudo_id):
        abort(403)

    if not curso_id:
        ids_cursos_ativos = {
            m.curso_id for m in _matriculas_ativas(aluno_id)
        }
        materia = db.session.get(Materia, conteudo.materia_id)
        if materia:
            cm = CursoMateria.query.filter(
                CursoMateria.materia_id == materia.id,
                CursoMateria.curso_id.in_(ids_cursos_ativos)
            ).first()
            if cm:
                curso_id = cm.curso_id

    p = ProgressoAula.query.filter_by(
        aluno_id=aluno_id, conteudo_id=conteudo_id
    ).first()
    if not p:
        db.session.add(ProgressoAula(
            aluno_id=aluno_id, conteudo_id=conteudo_id, concluido=1
        ))
    else:
        p.concluido = 1
    db.session.commit()
    return redirect(f"/aluno/cursos/{curso_id}" if curso_id else "/aluno/cursos")


# --- ENTREGAR ATIVIDADE -------------------------------------------------------

@portal_aluno_bp.route("/atividade/<int:atividade_id>/entregar", methods=["POST"])
@aluno_login_required
def entregar_atividade(atividade_id):
    from werkzeug.utils import secure_filename
    aluno = db.get_or_404(Aluno, session["aluno_id"])
    redir = verificar_contrato(aluno)
    if redir:
        return redir

    try:
        from models import Atividade, EntregaAtividade, EntregaAtividadeTentativa
        atividade = db.get_or_404(Atividade, atividade_id)

        # Autorização única: matrícula ativa + herança curso/matéria/item.
        if not acesso_service.pode_realizar_avaliacao(
            aluno.id, "atividade", atividade_id
        ):
            flash("Esta atividade não está liberada para você.", "erro")
            return redirect("/aluno/cursos")

        entrega_existente = EntregaAtividade.query.filter_by(
            aluno_id=aluno.id, atividade_id=atividade_id
        ).first()
        if (
            entrega_existente
            and (entrega_existente.status or "entregue") in ("entregue", "corrigida")
            and acesso_service.tentativas_disponiveis(
                aluno.id, "atividade", atividade_id
            ) <= 0
        ):
            flash(
                "Você já entregou esta atividade. "
                "Solicite tentativas extras à secretaria para reenviar.",
                "erro",
            )
            return redirect(f"/aluno/cursos/{atividade.curso_id}")

        arquivo1 = request.files.get("arquivo1")
        if not arquivo1 or not arquivo1.filename:
            flash("É obrigatório anexar pelo menos um arquivo para entregar a atividade.", "erro")
            return redirect(f"/aluno/cursos/{atividade.curso_id}")

        for campo in ["arquivo1", "arquivo2", "arquivo3"]:
            f = request.files.get(campo)
            if f and f.filename:
                mime = f.mimetype or ""
                if mime not in _MIME_PERMITIDOS:
                    flash(
                        f"Arquivo '{f.filename}' não é permitido. "
                        "Envie somente arquivos PDF (.pdf) ou Excel (.xlsx, .xls).",
                        "erro",
                    )
                    return redirect(f"/aluno/cursos/{atividade.curso_id}")
                # Limite por arquivo — alinhado ao Cloudinary (10 MB)
                max_bytes = current_app.config.get("CLOUDINARY_MAX_FILE_SIZE", 10 * 1024 * 1024)
                f.seek(0, os.SEEK_END)
                tamanho = f.tell()
                f.seek(0)
                if tamanho > max_bytes:
                    flash(
                        f"Arquivo '{f.filename}' excede o limite de "
                        f"{max_bytes // (1024 * 1024)} MB por arquivo.",
                        "erro",
                    )
                    return redirect(f"/aluno/cursos/{atividade.curso_id}")

        entrega = EntregaAtividade.query.filter_by(aluno_id=aluno.id, atividade_id=atividade_id).first()
        if not entrega:
            entrega = EntregaAtividade(
                aluno_id=aluno.id, atividade_id=atividade_id,
                entregue_em=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )
            db.session.add(entrega)

        ultima_tentativa = db.session.query(
            db.func.max(EntregaAtividadeTentativa.tentativa_num)
        ).filter_by(
            aluno_id=aluno.id, atividade_id=atividade_id
        ).scalar()
        if ultima_tentativa:
            tentativa_num = int(ultima_tentativa) + 1
        elif entrega_existente:
            # Entrega legada sem histórico: ela ocupa a tentativa 1.
            tentativa_num = 2
        else:
            tentativa_num = 1

        from services.storage_service import upload_arquivo
        for idx, campo in enumerate(["arquivo1", "arquivo2", "arquivo3"], 1):
            f = request.files.get(campo)
            if f and f.filename:
                try:
                    nome_publico = secure_filename(f"{aluno.id}_atv{atividade_id}_{idx}_{f.filename}")
                    resultado    = upload_arquivo(f, pasta="entregas", nome_publico=nome_publico)
                    setattr(entrega, campo, resultado["url"])
                except RuntimeError as upload_err:
                    db.session.rollback()
                    flash(f"Erro ao enviar arquivo '{f.filename}'. Tente novamente.", "erro")
                    current_app.logger.error(
                        f"[entregar_atividade] Falha no upload Cloudinary aluno_id={aluno.id}: {upload_err}",
                        exc_info=True
                    )
                    return redirect(f"/aluno/cursos/{atividade.curso_id}")

        entrega.status = "entregue"
        entrega.nota = None
        entrega.feedback = None
        entrega.entregue_em = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db.session.add(EntregaAtividadeTentativa(
            aluno_id=aluno.id,
            atividade_id=atividade_id,
            tentativa_num=tentativa_num,
            arquivo1=entrega.arquivo1,
            arquivo2=entrega.arquivo2,
            arquivo3=entrega.arquivo3,
            entregue_em=entrega.entregue_em,
            status="entregue",
        ))
        db.session.commit()
        flash("Atividade entregue com sucesso!", "sucesso")
        return redirect(f"/aluno/cursos/{atividade.curso_id}")
    except OperationalError:
        db.session.rollback()
        flash("Erro ao entregar atividade. Tente novamente.", "erro")
        return redirect("/aluno/cursos")


# --- TROCAR SENHA -------------------------------------------------------------

@portal_aluno_bp.route("/senha", methods=["GET", "POST"])
@aluno_login_required
def trocar_senha():
    aluno = db.get_or_404(Aluno, session["aluno_id"])
    redir = verificar_contrato(aluno)
    if redir:
        return redir

    if request.method == "POST":
        atual    = request.form.get("senha_atual", "")
        nova     = request.form.get("nova_senha", "").strip()
        confirma = request.form.get("confirma_senha", "").strip()
        if not aluno.senha or not verificar_senha(atual, aluno.senha):
            flash("Senha atual incorreta.", "erro")
            return render_template("aluno/trocar_senha.html", aluno=aluno)
        if len(nova) < 6:
            flash("A nova senha deve ter pelo menos 6 caracteres.", "erro")
            return render_template("aluno/trocar_senha.html", aluno=aluno)
        if nova != confirma:
            flash("As senhas não conferem.", "erro")
            return render_template("aluno/trocar_senha.html", aluno=aluno)
        aluno.senha = hash_senha(nova)
        db.session.commit()
        flash("Senha alterada com sucesso!", "sucesso")
        return redirect("/aluno/dashboard")
    return render_template("aluno/trocar_senha.html", aluno=aluno)


# --- DECLARAÇÃO DE MATRÍCULA (portal do aluno) ---------------------------------

@portal_aluno_bp.route("/minha-declaracao-matricula")
@aluno_login_required
def minha_declaracao_matricula():
    """Gera declaração de matrícula para o aluno logado.
    Usa a matrícula ativa mais recente. Redireciona ao dashboard
    com mensagem de erro se não houver matrícula ativa.
    """
    aluno     = db.get_or_404(Aluno, session["aluno_id"])
    matricula = _matricula_ativa(aluno.id)
    if matricula is None:
        flash("Você não possui matrícula ativa no momento.", "erro")
        return redirect("/aluno/dashboard")
    buf = gerar_declaracao_matricula(
        aluno, matricula,
        root_path=current_app.root_path
    )
    nome_arquivo = f"declaracao_matricula_{aluno.nome.split()[0].lower()}_{aluno.id}.pdf"
    return send_file(buf, as_attachment=True,
                     download_name=nome_arquivo,
                     mimetype="application/pdf")
